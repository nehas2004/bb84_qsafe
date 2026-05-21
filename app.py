
from flask import Flask, render_template, request, jsonify, send_file
from flask_cors import CORS
from alice import Alice
from bob import Bob
from cascade import run_cascade_with_trace
import numpy as np
import os
import random
import socket
from qiskit import QuantumCircuit
import uuid
import time
import hashlib
from scipy.stats import entropy as scipy_entropy
from privacy import amplify, binary_entropy
import io
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

# Set template_folder to current directory to find ui.html
app = Flask(__name__, template_folder=os.getcwd())
CORS(app)  # Enable CORS for all routes (Dev mode)

alice = Alice()
bob = Bob()

# ---------------------------------------------------------------------------
# Global noise configuration — updated by /api/set_noise_config
# ---------------------------------------------------------------------------
noise_config = {
    "interception_density": 0.0,    # 'p' - Probability [0,1] Eve intercepts each qubit
    "use_hardware_noise":  False,   # Toggles GenericBackendV2 (simulates hardware)
    "qber_sn":             0.0,     # Baseline QBER of the hardware noise (used for p_hat estimation)
    "network_noise_rate":  0.0,     # Probability of bit-flip in the JSON stream (0–1)
    "channel_noise_rate":  0.0,     # Depolarizing error rate in AerSimulator (0–1)
    "t1_us":               50.0,    # Thermal T1 in microseconds
    "t2_us":               30.0,    # Thermal T2 in microseconds
    "packet_loss_rate":    0.0,     # Probability each qubit is dropped (0–1)
    "attack_mode":         "none",  # "none" | "eavesdrop" | "mitm" | "dos"
}

# ---------------------------------------------------------------------------
# Noise & Attack API Routes
# ---------------------------------------------------------------------------

@app.route('/api/set_attack_mode', methods=['POST'])
def update_attack_mode():
    data = request.json or {}
    mode = data.get("mode", "none")
    global noise_config
    noise_config["attack_mode"] = mode
    
    # Auto-configure based on attack mode
    if mode == "none":
        noise_config["interception_density"] = 0.0
        noise_config["network_noise_rate"]   = 0.0
        noise_config["packet_loss_rate"]     = 0.0
    elif mode == "eavesdrop":
        noise_config["interception_density"] = 0.5  # 50% tap
        noise_config["network_noise_rate"]   = 0.0
        noise_config["packet_loss_rate"]     = 0.0
    elif mode == "mitm":
        noise_config["interception_density"] = 1.0  # full intercept
        noise_config["network_noise_rate"]   = 0.2  # 20% classical flip
        noise_config["packet_loss_rate"]     = 0.0
    elif mode == "dos":
        noise_config["interception_density"] = 0.0  # irrelevant because high loss
        noise_config["network_noise_rate"]   = 0.5  # high channel noise 
        noise_config["packet_loss_rate"]     = 0.4  # 40% loss
        
    print(f"[Attack Mode] Changed to '{mode}'. Config updated automatically.")
    return jsonify({"status": "success", "config": noise_config})

# ---------------------------------------------------------------------------
# Helper utilities
# ---------------------------------------------------------------------------

def get_local_ip():
    # Method 1: UDP socket trick (most reliable on open networks)
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('8.8.8.8', 80))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith('127.'):
            return ip
    except Exception:
        pass

    # Method 2: getaddrinfo — scan all addresses, pick first real LAN IP
    try:
        addrs = socket.getaddrinfo(socket.gethostname(), None)
        for addr in addrs:
            ip = addr[4][0]
            if ':' not in ip and not ip.startswith('127.'):  # skip IPv6 and loopback
                return ip
    except Exception:
        pass

    # Method 3: gethostbyname
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith('127.'):
            return ip
    except Exception:
        pass

    return '127.0.0.1'


def _apply_network_noise(qubit_data, rate):
    """
    Network Noise: randomly flip some decoded bit values in the qubit data list.
    Simulates classical-channel corruption (bit errors in the photon metadata).
    """
    if rate <= 0:
        return qubit_data, 0
    noisy = []
    flips = 0
    for q in qubit_data:
        entry = dict(q)
        if random.random() < rate:
            entry['bit'] = 1 - entry['bit']  # flip bit
            flips += 1
        noisy.append(entry)
    print(f"[Network Noise] Flipped {flips}/{len(qubit_data)} qubit descriptions.")
    return noisy, flips


def _apply_packet_loss(qubit_data, rate):
    """
    Packet Loss: randomly drop some qubits before Bob receives them.
    Simulates photon loss in fiber-optic cable.
    Returns the surviving qubits and corresponding Alice-side bit/basis lists.
    """
    if rate <= 0:
        return qubit_data, 0
    surviving = []
    dropped = 0
    for q in qubit_data:
        if random.random() < rate:
            dropped += 1
        else:
            surviving.append(q)
    print(f"[Packet Loss] Dropped {dropped}/{len(qubit_data)} qubits.")
    return surviving, dropped


def _apply_eve(qubit_data):
    """
    Eavesdropping (Eve): Partial Intercept-and-Resend Attack.
    Based on 'interception_density' (p). Eve randomly intercepts each qubit with probability p.
    If intercepted, she measures in a random basis and re-encodes it.
    """
    p = float(noise_config.get("interception_density", 0.0))
    if p <= 0:
        return qubit_data

    tapped = []
    intercepts = 0
    for q in qubit_data:
        entry = dict(q)
        # Does Eve intercept this specific qubit?
        if random.random() < p:
            eve_basis = random.randint(0, 1)
            # If she guesses the wrong basis, she fundamentally disturbs the qubit bit
            if eve_basis != q['basis']:
                entry['bit'] = random.randint(0, 1)
            intercepts += 1
        tapped.append(entry)
        
    print(f"[Eve] Partial Intercept-Resend (p={p:.2f}). Intercepted: {intercepts}/{len(qubit_data)}")
    return tapped


def _build_circuits_from_qubit_data(qubit_data):
    """Reconstruct QuantumCircuits from serialised qubit_data dicts."""
    received_qubits = []
    for q in qubit_data:
        qc = QuantumCircuit(1)
        bit   = q['bit']
        basis = q['basis']
        if basis == 0:  # Rectilinear
            if bit == 1:
                qc.x(0)
        else:  # Diagonal
            if bit == 0:
                qc.h(0)
            else:
                qc.x(0)
                qc.h(0)
        received_qubits.append(qc)
    return received_qubits


# ============================================================
# IoT Security Paper (Guitouni et al. 2024) — Key Quality Metrics
# ============================================================

def compute_key_entropy(key_bits: list) -> float:
    """
    Shannon entropy of the key bit distribution.
    Paper benchmark: 0.93 (small keys) to 1.00 (large keys).
    Formula: H = -Σ p_i * log2(p_i)
    """
    if not key_bits or len(key_bits) < 2:
        return 0.0
    arr = np.array(key_bits)
    counts = np.bincount(arr, minlength=2)
    probs = counts / len(arr)
    probs = probs[probs > 0]
    return float(-np.sum(probs * np.log2(probs)))


def compute_adjacent_correlation(key_bits: list) -> float:
    """
    Pearson correlation between adjacent bits.
    Paper benchmark: average ≈ -0.01 (ideal near zero).
    High positive correlation = predictable key = weak.
    """
    if not key_bits or len(key_bits) < 3:
        return 0.0
    arr = np.array(key_bits, dtype=float)
    std_a = np.std(arr[:-1])
    std_b = np.std(arr[1:])
    if std_a == 0 or std_b == 0:
        return 1.0 if len(set(key_bits)) == 1 else 0.0
    return float(np.corrcoef(arr[:-1], arr[1:])[0, 1])


def compute_key_efficiency(key_length: int, bits_used: int) -> float:
    """
    Protocol efficiency = useful key bits / total bits transmitted.
    Paper benchmark: average 50.00%, range 48.62%–50.75%.
    Formula (Eq. 2): E = (key_length / bits_used) * 100
    """
    if bits_used == 0:
        return 0.0
    return round((key_length / bits_used) * 100, 2)


def compute_all_key_metrics(key_bits: list, bits_used: int) -> dict:
    """Compute all 4 IoT paper metrics for a given key."""
    return {
        "entropy":     round(compute_key_entropy(key_bits), 4),
        "correlation": round(compute_adjacent_correlation(key_bits), 4),
        "efficiency":  compute_key_efficiency(len(key_bits), bits_used),
        "key_length":  len(key_bits),
        "bits_used":   bits_used,
    }


def _verification_math_payload(qber_percent: float) -> dict:
    qber_decimal = max(0.0, min(1.0, float(qber_percent) / 100.0))
    h2_qber = float(binary_entropy(qber_decimal))
    secret_key_rate_r = float(1.0 - (2.0 * h2_qber))
    return {
        "qber_percent": round(float(qber_percent), 4),
        "qber_decimal": round(qber_decimal, 6),
        "h2_qber": round(h2_qber, 6),
        "secret_key_rate_r": round(secret_key_rate_r, 6),
        "secure_rate": secret_key_rate_r > 0.0,
        "formula": "r = 1 - 2H2(QBER)",
    }


def _basis_alignment_score(alice_bases: list, bob_bases: list) -> float:
    if not alice_bases or not bob_bases:
        return 0.0
    min_len = min(len(alice_bases), len(bob_bases))
    if min_len == 0:
        return 0.0
    a = alice_bases[:min_len]
    b = bob_bases[:min_len]
    alice_diag_ratio = sum(1 for x in a if x == 1) / min_len
    bob_diag_ratio = sum(1 for x in b if x == 1) / min_len
    return round(max(0.0, (1.0 - abs(alice_diag_ratio - bob_diag_ratio)) * 100.0), 2)


def _apply_flip_log_to_key(key_bits: list, flip_log: list) -> list:
    updated = list(key_bits)
    for idx in flip_log:
        if isinstance(idx, int) and 0 <= idx < len(updated):
            updated[idx] = 1 - updated[idx]
    return updated


def _compute_key_hash(key_bits: list) -> str:
    bit_string = "".join(str(int(b)) for b in key_bits)
    return hashlib.sha256(bit_string.encode("utf-8")).hexdigest()


def _apply_attack_mode_preset(mode: str):
    """
    IoT paper Section 4.1 — Threats and Attack Vectors.
    Maps named attack types to noise_config parameter presets.
    """
    if mode == "eavesdrop":
        noise_config["eve_active"] = True
        noise_config["packet_loss_rate"]     = 0.0
        noise_config["network_noise_rate"]   = 0.0
    elif mode == "mitm":
        noise_config["eve_active"] = True
        noise_config["network_noise_rate"]   = 0.05
        noise_config["packet_loss_rate"]     = 0.0
    elif mode == "dos":
        noise_config["eve_active"] = False
        noise_config["packet_loss_rate"]     = 0.40
        noise_config["network_noise_rate"]   = 0.10
    elif mode == "none":
        noise_config["eve_active"] = False
        noise_config["packet_loss_rate"]     = 0.0
        noise_config["network_noise_rate"]   = 0.0


# ---------------------------------------------------------------------------
# Live Comparative Metrics Store
# ---------------------------------------------------------------------------

# Stores the last completed recursive round's security_analysis bundle
_last_recursive_analysis: dict = {}
# Stores the last completed standard BB84 verification's key metrics
_last_standard_analysis: dict = {}

# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route('/')
def index():
    return render_template('backend_landing.html')


@app.route('/api/config', methods=['GET'])
def get_config():
    return jsonify({"local_ip": get_local_ip()})


# ─── Noise Configuration ────────────────────────────────────────────────────

@app.route('/api/set_noise_config', methods=['POST'])
def set_noise_config():
    """
    Frontend sends the current noise settings here.
    Accepted keys (all optional — only provided keys are updated):
        interception_density : float 0-1 (p)
        use_hardware_noise   : bool
        qber_sn              : float 0-100
        network_noise_rate   : float 0-1
        channel_noise_rate   : float 0-1
        t1_us                : float (microseconds)
        t2_us                : float (microseconds)
        packet_loss_rate     : float 0-1
    """
    data = request.json or {}
    _from_peer = data.pop('_from_peer', False)  # prevent sync loops
    for key in noise_config:
        if key in data:
            noise_config[key] = data[key]
    print(f"[Noise Config] Updated: {noise_config}")

    # Auto-sync Eve/attack settings to peer so both devices stay aligned.
    # Eve only takes effect on Alice's machine (qubit sender). If the user
    # enables it on Bob's machine, we push it to Alice automatically.
    peer_ip = noise_config.get('connected_peer_ip', '')
    if peer_ip and not _from_peer:
        sync_keys = ['interception_density', 'eve_active', 'network_noise_rate',
                     'packet_loss_rate', 'channel_noise_rate', 'attack_mode']
        payload = {k: noise_config[k] for k in sync_keys if k in noise_config}
        payload['_from_peer'] = True  # mark to prevent echo loop
        try:
            import requests as req_lib
            req_lib.post(f"http://{peer_ip}:5000/api/set_noise_config",
                         json=payload, timeout=2)
            print(f"[Noise Config] Auto-synced to peer {peer_ip}")
        except Exception as e:
            print(f"[Noise Config] Peer sync failed (non-fatal): {e}")

    return jsonify({"status": "ok", "noise_config": noise_config})


@app.route('/api/get_noise_config', methods=['GET'])
def get_noise_config():
    """Return current noise configuration to the frontend."""
    return jsonify(noise_config)


@app.route('/api/set_attack_mode', methods=['POST'])
def set_attack_mode():
    """
    IoT paper Section 4.1: Threats and Attack Vectors in IoT Networks.
    Accepts: { "mode": "none" | "eavesdrop" | "mitm" | "dos" }
    """
    data = request.json or {}
    mode = data.get("mode", "none")
    if mode not in ("none", "eavesdrop", "mitm", "dos"):
        return jsonify({"error": "Invalid mode"}), 400

    noise_config["attack_mode"] = mode
    _apply_attack_mode_preset(mode)
    print(f"[Attack Mode] Set to: {mode}. Config: {noise_config}")
    return jsonify({"status": "ok", "attack_mode": mode, "noise_config": noise_config})


@app.route('/api/key_metrics', methods=['GET'])
def get_key_metrics():
    """
    Returns IoT paper security metrics for the most recently established key.
    """
    key = alice.shared_key
    if not key:
        return jsonify({"error": "No key established yet"}), 404

    bits_used = len(alice.raw_bits) if alice.raw_bits else len(key)
    metrics = compute_all_key_metrics(key, bits_used)
    metrics["qber_sn"] = noise_config.get("qber_sn", 0.0)

    return jsonify(metrics)


# ─── Alice: Generate Keys ────────────────────────────────────────────────────

@app.route('/api/generate_keys', methods=['POST'])
def generate_keys():
    data   = request.json
    length = int(data.get('length', 5))

    alice.prepare_quantum_states(length)
    alice.shared_key = None  # CLEAR PREVIOUS KEY
    alice.pa_stats = None
    alice.sifted_key = None
    alice.protocol_round_id = str(uuid.uuid4())
    alice.generate_sacrifice_indices(length)
    alice.pending_raw_remaining_key = None
    alice.pending_qber = None
    alice.pending_leaked_bits = 0
    alice.pending_flip_log = []
    alice.peer_corrected_remaining_key = None
    alice.hash_check_passed = None
    alice.final_key_hash = None
    bob.peer_sacrifice_raw_indices = []
    bob.peer_round_id = None
    bob.last_sample_indices = []
    bob.last_flip_log = []
    bob.hash_check_passed = None

    raw_bits = alice.raw_bits
    bases    = alice.bases

    symbols = []
    for i in range(length):
        if bases[i] == 0:
            symbols.append("|0⟩" if raw_bits[i] == 0 else "|1⟩")
        else:
            symbols.append("|+⟩" if raw_bits[i] == 0 else "|-⟩")

    print(f"[Backend] Generated {length} qubits. Symbols: {symbols}")

    return jsonify({
        "aliceBits":    raw_bits,
        "aliceBases":   bases,
        "qubitSymbols": symbols,
    })


# ─── Quantum Channel: Get Data (with packet loss + network noise + eve) ─────

@app.route('/api/get_quantum_data', methods=['GET'])
def get_quantum_data():
    """
    Alice exposes her qubit stream.
    Packet loss and network noise (and Eve) are applied here — before Bob sees anything.
    """
    if not alice.encoded_qubits:
        return jsonify({"error": "No keys generated yet"}), 404

    qubit_data = []
    for bit, basis in zip(alice.raw_bits, alice.bases):
        qubit_data.append({"bit": int(bit), "basis": int(basis)})

    original_count = len(qubit_data)

    # 1. Eve intercepts (Partial Intercept-and-Resend p-density)
    if noise_config.get("interception_density", 0.0) > 0:
        qubit_data = _apply_eve(qubit_data)

    # 2. Packet loss
    qubit_data, dropped = _apply_packet_loss(qubit_data, noise_config.get("packet_loss_rate", 0))

    # 3. Network noise (bit-level corruption in the classical description)
    qubit_data, flips = _apply_network_noise(qubit_data, noise_config.get("network_noise_rate", 0))

    return jsonify({
        "qubit_data":     qubit_data,
        "original_count": original_count,
        "dropped":        dropped,
        "flips":          flips,
        "eve_active":     noise_config.get("interception_density", 0.0) > 0,
        "sacrifice_indices": alice.sacrifice_indices,
        "round_id": alice.protocol_round_id,
    })


# ─── Bob: Measure ────────────────────────────────────────────────────────────

@app.route('/api/bob_measure', methods=['POST'])
def bob_measure():
    data       = request.json
    qubit_data = data.get('qubit_data')

    noise_stats = {"dropped": 0, "flips": 0}

    if not qubit_data:
        # Fallback for local mode — get data directly from global alice
        if alice.encoded_qubits:
            # Build qubit_data list first so we can apply noise uniformly
            qubit_data = [{"bit": int(b), "basis": int(bs)}
                          for b, bs in zip(alice.raw_bits, alice.bases)]
        else:
            return jsonify({"error": "No qubit data received and no local state"}), 400

    original_count = len(qubit_data)

    # Apply noise pipeline
    if noise_config.get("interception_density", 0.0) > 0:
        qubit_data = _apply_eve(qubit_data)

    qubit_data, dropped = _apply_packet_loss(qubit_data, noise_config.get("packet_loss_rate", 0))
    qubit_data, flips   = _apply_network_noise(qubit_data, noise_config.get("network_noise_rate", 0))

    noise_stats = {"dropped": dropped, "flips": flips,
                   "original_count": original_count}

    received_qubits = _build_circuits_from_qubit_data(qubit_data)
    bob_bases, measured_bits = bob.measure_qubits(received_qubits, noise_config=noise_config)

    return jsonify({
        "bobBases":       bob_bases,
        "measuredBits":   measured_bits,
        "noiseStats":     noise_stats,
    })


# ─── Sifting ─────────────────────────────────────────────────────────────────

@app.route('/api/sift_keys', methods=['POST'])
def sift_keys():
    data        = request.json
    alice_bases = data.get('aliceBases')
    bob_bases   = data.get('bobBases')
    bob_bits    = data.get('bobBits')

    if not alice_bases:
        if alice.bases:
            alice_bases = alice.bases
        else:
            return jsonify({"error": "Missing Alice bases and no local state"}), 400

    if not (bob_bases and bob_bits):
        return jsonify({"error": "Missing Bob data for sifting"}), 400

    # Handle mismatched lengths caused by packet loss:
    # Only compare up to min(len(alice_bases), len(bob_bases), len(bob_bits))
    min_len = min(len(alice_bases), len(bob_bases), len(bob_bits))
    alice_bases_trimmed = alice_bases[:min_len]
    bob_bases_trimmed   = bob_bases[:min_len]
    bob_bits_trimmed    = bob_bits[:min_len]

    sifted_key, matches = bob.sift_keys(alice_bases_trimmed, bob_bases_trimmed, bob_bits_trimmed)
    basis_sync_level = round((len(sifted_key) / min_len) * 100.0, 2) if min_len > 0 else 0.0
    bias_alignment_score = _basis_alignment_score(alice_bases_trimmed, bob_bases_trimmed)

    return jsonify({
        "siftedKey": sifted_key,
        "matches":   matches,
        "basisSyncLevel": basis_sync_level,
        "biasAlignmentScore": bias_alignment_score,
        "rawBitsCompared": min_len,
        "bitsDiscarded": max(0, min_len - len(sifted_key)),
    })


# ─── Verification ────────────────────────────────────────────────────────────

@app.route('/api/verify_key', methods=['POST'])
def verify_key():
    data    = request.json
    matches = data.get('matches')

    if not matches:
        return jsonify({"error": "Missing matches"}), 400

    if not alice.raw_bits:
        return jsonify({"error": "Alice has no bits"}), 400

    alice_key = [alice.raw_bits[i] for i in matches if i < len(alice.raw_bits)]

    return jsonify({"aliceKey": alice_key})


@app.route('/api/sample_key', methods=['POST'])
def sample_key():
    data       = request.json
    sifted_key = data.get('siftedKey')

    if not sifted_key:
        return jsonify({"error": "Missing sifted key"}), 400

    indices, bits, remaining = bob.sample_for_verification(sifted_key)

    return jsonify({
        "sampleIndices": indices,
        "sampleBits":    bits,
        "remainingKey":  remaining,
    })


@app.route('/api/compare_sample', methods=['POST'])
def compare_sample():
    data             = request.json
    sample_indices   = data.get('sampleIndices', [])
    bob_sample_bits  = data.get('bobSampleBits', [])
    bob_remaining_key = data.get('bobRemainingKey', [])
    matches          = data.get('originalMatches')
    manual_noise_enabled = bool(data.get('manual_noise_enabled', False))
    manual_noise_rate = float(data.get('manual_noise_rate', 0.0) or 0.0)
    noise_tolerance_enabled = bool(data.get('noise_tolerance_enabled', False))
    network_mode = bool(data.get('network_mode', False))
    round_id = data.get('round_id')

    if not matches:
        return jsonify({"error": "Missing original match indices"}), 400

    if not alice.raw_bits:
        print("[Backend Error] compare_sample called but alice.raw_bits is None!")
        return jsonify({"error": "Alice has no raw bits. Did she generate them?"}), 400

    # Alice's sifted key — only use indices within bounds
    alice_sifted = [alice.raw_bits[i] for i in matches if i < len(alice.raw_bits)]
    alice.sifted_key = list(alice_sifted)

    # Validate sampled positions in sifted-key index space to prevent off-by-one drift.
    sample_indices_sorted = sorted(set(int(i) for i in sample_indices if isinstance(i, int)))
    if len(sample_indices_sorted) != len(sample_indices):
        return jsonify({"error": "Sample indices must be unique integers."}), 400
    if any(i < 0 or i >= len(alice_sifted) for i in sample_indices_sorted):
        return jsonify({"error": "Sample indices out of bounds for sifted key."}), 400

    alice_sample_bits = []
    try:
        alice_sample_bits = [alice_sifted[i] for i in sample_indices_sorted]
    except IndexError as e:
        print(f"[Backend Error] Index out of bounds in sample: {e}. Sifted len: {len(alice_sifted)}")
        return jsonify({"error": "Invalid sample indices"}), 400

    if len(bob_sample_bits) != len(alice_sample_bits):
        return jsonify({"error": "Sample length mismatch between Alice and Bob."}), 400

    # Compare
    error_count = 0
    total = len(sample_indices_sorted)

    for a, b in zip(alice_sample_bits, bob_sample_bits):
        if a != b:
            error_count += 1

    qber = (error_count / total) * 100 if total > 0 else 0
    qber_decimal = qber / 100.0
    qber_sn_decimal = float(noise_config.get("qber_sn", 0.0)) / 100.0
    manual_noise_rate = max(0.0, min(1.0, manual_noise_rate))

    p_hat = max(0.0, 4.0 * (qber_decimal - qber_sn_decimal))

    math_payload = _verification_math_payload(qber)
    base_qber_threshold = 0.11
    base_p_hat_threshold = 0.11
    tolerance_override_active = manual_noise_enabled and noise_tolerance_enabled
    effective_qber_threshold = max(base_qber_threshold, manual_noise_rate + 0.02) if tolerance_override_active else base_qber_threshold
    verified = qber_decimal <= effective_qber_threshold
    status = "success" if verified else "aborted"
    abort_reason = None
    abort_classification = None

    alice_remaining = None
    cascade_stats = None
    cascade_trace = None
    corrected_bob_key = None
    pa_stats = None
    residual_errors = None
    raw_remaining_key = None
    cascade_flip_log = []
    bits_recovered = 0
    fast_success = False
    
    if verified:
        sample_index_set = set(sample_indices_sorted)
        alice_remaining = [alice_sifted[i] for i in range(len(alice_sifted)) if i not in sample_index_set]

        if len(bob_remaining_key) != len(alice_remaining):
            print("[Backend Error] Bob remaining key length mismatch during verification.")
            return jsonify({"error": "Invalid or missing bobRemainingKey for Cascade."}), 400

        raw_remaining_key = list(bob_remaining_key)

        corrected_bob_key = list(bob_remaining_key)

        print(f"[Cascade] QBER is {qber:.2f}%, running error correction...")
        try:
            # FIX (3-part): When QBER=0 the Cascade protocol skips correction entirely
            # ("qber_zero"). The QBER sample only covers a subset of the sifted key so
            # remaining bits can still have real mismatches — especially in network/Eve
            # mode where Eve-flipped bits can fall entirely outside the sample window.
            #
            # Part A: detect actual mismatches before calling Cascade.
            # Part B: estimate QBER using the TOTAL sifted length (sample + remaining)
            #         for a more accurate rate than using only the remaining portion.
            # Part C: ALWAYS cap at 0.10 — Cascade aborts with ValueError above 0.11,
            #         and with k=4 small blocks it can still find all errors at 0.10.
            effective_qber_for_cascade = qber_decimal
            if qber_decimal == 0.0:
                actual_errors = sum(1 for a, b in zip(alice_remaining, bob_remaining_key) if a != b)
                if actual_errors > 0:
                    total_sifted_len = len(alice_remaining) + len(sample_indices_sorted)
                    estimated_rate = actual_errors / max(total_sifted_len, 1)
                    # Hard-cap at 0.10 to stay below Cascade's 0.11 abort threshold
                    effective_qber_for_cascade = min(0.10, max(0.02, estimated_rate))
                    print(f"[Cascade] QBER=0 but {actual_errors} real mismatch(es) detected "
                          f"(estimated rate {estimated_rate:.4f}, capped at {effective_qber_for_cascade:.4f}). "
                          f"Running Cascade to correct.")
            cascade_result = run_cascade_with_trace(alice_remaining, bob_remaining_key, effective_qber_for_cascade)
            corrected_bob_key = cascade_result['corrected_key']
            cascade_stats = cascade_result['stats']
            cascade_trace = cascade_result.get('trace')
            cascade_flip_log = cascade_result.get('flip_log', [])
            print(f"[Cascade] Correction complete. Found {cascade_stats.get('errors_found', 0)} errors.")
        except Exception as e:
            print(f"[Cascade ERROR] {e}")
            verified = False
            status = "aborted"
            abort_reason = f"cascade_error: {str(e)}"
            abort_classification = "software_error"

        if verified and corrected_bob_key is not None:
            residual_errors = sum(1 for a, b in zip(alice_remaining, corrected_bob_key) if a != b)
            if cascade_stats is None:
                cascade_stats = {}
            cascade_stats['residual_errors'] = residual_errors
            cascade_stats['converged'] = residual_errors == 0
            cascade_errors_found = cascade_stats.get("errors_found", 0)
            # fast_success ONLY if sample QBER is 0 AND Cascade found literally zero hidden errors.
            # If cascade found errors it means Eve slipped past the sample window — not truly fast.
            fast_success = (qber_decimal == 0.0 and residual_errors == 0 and cascade_errors_found == 0)

            bits_recovered = int(cascade_stats.get("errors_found", 0))
            # FIX 1: Don't abort on residual errors if tolerance mode is active
            if residual_errors != 0 and not tolerance_override_active:
                verified = False
                status = "aborted"
                abort_reason = f"residual_errors_{residual_errors}"
                abort_classification = "software_error"
            elif residual_errors != 0:
                print(f"[Cascade] Residual errors: {residual_errors} (tolerance mode — continuing).")

        if verified and corrected_bob_key is not None:
            leaked_bits = int(cascade_stats.get("parities_exchanged", 0)) if cascade_stats else 0
            final_key, pa_stats = amplify(corrected_bob_key, leaked_bits=leaked_bits, qber=qber_decimal)
            if final_key is None:
                # Environmental/manual-noise workflows should remain interactive even
                # when privacy amplification cannot safely compress this round.
                if tolerance_override_active:
                    pa_stats = pa_stats or {}
                    pa_stats["warning"] = pa_stats.get("error", "Privacy amplification skipped in tolerance mode.")
                    final_key = list(corrected_bob_key)
                    print("[PA] Tolerance mode active. Using corrected key without abort.")
                else:
                    verified = False
                    status = "aborted"
                    abort_reason = f"privacy_amplification_failed: {pa_stats.get('error', 'unknown')}"
                    abort_classification = "software_error"
            else:
                corrected_bob_key = final_key
                alice_remaining = final_key
                alice.pa_stats = pa_stats

            if verified and pa_stats and pa_stats.get("warning"):
                print(f"[PA WARNING] {pa_stats.get('warning')}")

            if verified and network_mode:
                alice.pending_raw_remaining_key = list(raw_remaining_key or [])
                alice.pending_qber = qber_decimal
                alice.pending_leaked_bits = leaked_bits
                alice.pending_flip_log = list(cascade_flip_log)
                alice.peer_corrected_remaining_key = None
                alice.final_key_hash = None
                alice.hash_check_passed = None
                alice.protocol_round_id = round_id or alice.protocol_round_id

        # FIX 3: Set key regardless of strict verification — enables tolerance mode workflows
        if corrected_bob_key is not None and not network_mode:
            alice.shared_key = corrected_bob_key
            bob.shared_key = corrected_bob_key

        if not verified:
            alice.pa_stats = None

        if verified and not network_mode:
            # Reset the Standard BB84 OTP state so the new key is used from bit 0
            global standard_bb84_key_store, standard_bb84_key_offset
            standard_bb84_key_store  = list(corrected_bob_key)
            standard_bb84_key_offset = 0
            print(f"[OTP] Key store refreshed with {len(corrected_bob_key)}-bit key after verification.")
            print(f"[Alice] Verified Phase: Key established: {len(alice.shared_key)} bits. (QBER: {qber:.2f}%)")
        elif verified and network_mode:
            print("[Alice] Verification succeeded in network mode. Awaiting peer trace/hash checks.")
        else:
             print(f"[Alice] Verification failed post-Cascade. QBER: {qber:.2f}%, p_hat: {p_hat:.3f}")

    else:
        print(f"[Alice] Verification failed. QBER: {qber:.2f}%, p_hat: {p_hat:.3f}")
        if qber_decimal > effective_qber_threshold:
            abort_reason = "qber_threshold_exceeded"
            if tolerance_override_active and manual_noise_enabled:
                abort_classification = "environmental_noise"
            else:
                abort_classification = "security_threat"
        else:
            abort_reason = "verification_failed"
            abort_classification = "software_error"

    key_metrics = {}
    if verified and alice_remaining is not None:
        start_metrics = time.time()
        key_metrics = compute_all_key_metrics(alice_remaining, len(alice_sifted))
        key_metrics["execution_time_ms"] = round((time.time() - start_metrics) * 1000, 3)

    if not verified:
        status = "aborted"

    if cascade_stats is None:
        cascade_stats = {
            "errors_found": 0,
            "rounds_run": 0,
            "parities_exchanged": 0,
            "converged": False,
            "iterations_used": 0,
            "max_iterations": 0,
            "residual_errors": residual_errors,
        }

    if abort_classification is None and not verified:
        abort_classification = "software_error"

    # ── Store for comparative dashboard ──────────────────────────────────────
    if verified:
        total_qubits_sent = len(alice.raw_bits) if alice.raw_bits else 1
        true_qber_val = ((error_count + cascade_stats.get("errors_found", 0)) / max(1, len(alice_sifted))) * 100
        true_qber_decimal = true_qber_val / 100.0
        qber_sn_dec = float(noise_config.get("qber_sn", 0.0)) / 100.0
        true_p_hat = max(0.0, 4.0 * (true_qber_decimal - qber_sn_dec))
        true_math = _verification_math_payload(true_qber_val)

        # OVERWRITE THE PAYLOAD METRICS with True QBER for accurate UI display at all layers
        qber = max(qber, true_qber_val)
        qber_decimal = true_qber_decimal
        p_hat = true_p_hat
        math_payload = true_math

        global _last_standard_analysis
        _last_standard_analysis = {
            "qber":             round(qber, 4),
            "true_qber":        round(true_qber_val, 4),
            "p_hat":            round(true_p_hat, 6),
            "sifted_len":       len(alice_sifted),
            "sample_len":       len(sample_indices_sorted),
            "sift_efficiency":  round(len(alice_sifted) / max(1, total_qubits_sent) * 100, 2),
            "cascade_errors":   cascade_stats.get("errors_found", 0),
            "cascade_rounds":   cascade_stats.get("rounds_run", 0),
            "cascade_parities": cascade_stats.get("parities_exchanged", 0),
            "pa_input":         pa_stats.get("input_length", 0) if pa_stats else 0,
            "pa_final":         pa_stats.get("final_length", 0) if pa_stats else 0,
            "pa_compression":   pa_stats.get("compression_ratio", 100.0) if pa_stats else 100.0,
            "entropy":          key_metrics.get("entropy") if key_metrics else None,
            "correlation":      key_metrics.get("correlation") if key_metrics else None,
            "h2_qber":          true_math.get("h2_qber", 0),
            "secret_key_rate":  true_math.get("secret_key_rate_r", 0),
            "basis_bias":       50.0,
            "protocol":         "standard",
        }

    return jsonify({
        "status":          status,
        "abort_reason":    abort_reason,
        "abort_classification": abort_classification,
        "aliceSampleBits": alice_sample_bits,
        "errorCount":      error_count,
        "true_qber":       ((error_count + cascade_stats.get("errors_found", 0)) / max(1, len(alice_sifted))) * 100 if verified else None,
        "qber":            qber,
        "p_hat":           p_hat,
        "qber_sn":         noise_config.get("qber_sn", 0.0),
        "verified":        verified,
        "fast_success":    fast_success,
        "verification": {
            "threshold_qber": round(effective_qber_threshold, 6),
            "threshold_p_hat": base_p_hat_threshold,
            "base_threshold_qber": base_qber_threshold,
            "base_threshold_p_hat": base_p_hat_threshold,
            "qber_decimal": round(qber_decimal, 6),
            "p_hat": round(p_hat, 6),
            "p_hat_advisory_only": True,
            "math": math_payload,
            "secure": verified,
            "manual_noise_enabled": manual_noise_enabled,
            "noise_tolerance_enabled": noise_tolerance_enabled,
            "manual_noise_rate": round(manual_noise_rate, 6),
            "tolerance_override_active": tolerance_override_active,
        },
        "abort_context": {
            "qber_percent": round(qber, 4),
            "threshold_qber": round(effective_qber_threshold * 100.0, 4),
            "qber_delta_percent": round((qber_decimal - effective_qber_threshold) * 100.0, 4),
            "p_hat": round(p_hat, 6),
            "residual_errors": residual_errors,
            "noise_tolerance_active": tolerance_override_active,
            "manual_noise_rate": round(manual_noise_rate, 6),
        },
        "math":            math_payload,
        "noiseConfig":     noise_config,
        "keyMetrics":      key_metrics,
        "cascade_stats":   cascade_stats,
        "cascade_trace":   cascade_trace,
        "cascade_flip_log": cascade_flip_log,
        "remainingKey":    corrected_bob_key if verified else None,
        "corrected_bob_key": corrected_bob_key if verified else None,
        "raw_remaining_key": raw_remaining_key,
        "residual_errors": residual_errors,
        "pa_stats": pa_stats,
        "round_id": round_id or alice.protocol_round_id,
        "hash_pending": bool(network_mode and verified),
        "pa_warning": pa_stats.get("warning") if isinstance(pa_stats, dict) else None,
        "efficiency_tags": {
            "bits_recovered": bits_recovered,
            "bits_discarded_sampling": len(sample_indices_sorted),
            "bits_discarded_privacy": int(pa_stats.get("input_length", 0) - pa_stats.get("final_length", 0)) if pa_stats else 0,
            "final_secret_entropy": key_metrics.get("entropy") if key_metrics else None,
        },
    })


# ─── Alice Key Status ────────────────────────────────────────────────────────

@app.route('/api/alice/key_status', methods=['GET'])
def get_alice_key():
    if alice.shared_key:
        return jsonify({
            "sharedKey": alice.shared_key,
            "paStats": alice.pa_stats,
            "siftedKeyLength": len(alice.sifted_key) if alice.sifted_key else 0,
        })
    return jsonify({"sharedKey": None, "paStats": None, "siftedKeyLength": 0})


@app.route('/api/finalize_key', methods=['POST'])
def finalize_key():
    data       = request.json
    sifted_key = data.get('siftedKey')

    if not sifted_key:
        return jsonify({"error": "Missing data for key finalization"}), 400

    final_key = bob.finalize_key(sifted_key)

    return jsonify({"finalKey": final_key})


# ─── Network Mode: Peer-to-Peer ──────────────────────────────────────────────

@app.route('/api/network/initiate', methods=['POST'])
def network_initiate():
    """
    Frontend calls this to initiate a connection to a peer.
    It tells the backend to reach out to the peer's /api/network/connect endpoint,
    passing our own IP address so the peer knows who we are.
    """
    import requests
    data = request.json or {}
    target_ip = data.get('target_ip')

    if not target_ip:
        return jsonify({"error": "Target IP required"}), 400

    local_ip = get_local_ip()
    target_url = f"http://{target_ip}:5000/api/network/connect"

    try:
        print(f"[Network] Initiating connection to {target_ip}...")
        resp = requests.post(target_url, json={"peer_ip": local_ip}, timeout=3)
        
        if resp.status_code == 200:
            global noise_config
            noise_config['connected_peer_ip'] = target_ip
            return jsonify({
                "status": "success", 
                "message": f"Successfully connected to {target_ip}",
                "peer_ip": target_ip
            })
        else:
            return jsonify({"error": f"Peer rejected connection: {resp.text}"}), 500
            
    except Exception as e:
        print(f"[Network ERROR] Failed to connect to {target_ip}: {e}")
        return jsonify({"error": f"Could not reach {target_ip}: {str(e)}"}), 500

@app.route('/api/network/connect', methods=['POST'])
def network_connect():
    """
    Called by the peer to initiate a connection.
    Bob receives this from Alice, stores her IP, and responds with success.
    """
    data = request.json or {}
    peer_ip = data.get('peer_ip')

    if not peer_ip:
        return jsonify({"error": "Peer IP required"}), 400

    global noise_config
    noise_config['connected_peer_ip'] = peer_ip
    print(f"[Network] Connection established with peer: {peer_ip}")
    
    return jsonify({"status": "success", "message": f"Connected to {peer_ip}"})


@app.route('/api/network/sync_noise', methods=['POST'])
def network_sync_noise():
    """
    Sync noise/Eve config to the peer device.
    In 2-device mode, Eve must be active on ALICE's machine (the qubit sender)
    because _apply_eve() runs inside get_quantum_data() on Alice's side.
    Calling this endpoint on the PEER ensures Eve is mirrored there.
    The frontend should call this whenever interception_density changes.
    """
    import requests as req_lib
    data = request.json or {}
    peer_ip = data.get('peer_ip') or noise_config.get('connected_peer_ip', '')
    if not peer_ip:
        return jsonify({"error": "No peer connected"}), 400

    # Keys to sync to peer
    sync_keys = ['interception_density', 'eve_active', 'network_noise_rate',
                 'packet_loss_rate', 'channel_noise_rate', 'attack_mode']
    payload = {k: noise_config[k] for k in sync_keys if k in noise_config}

    try:
        resp = req_lib.post(f"http://{peer_ip}:5000/api/set_noise_config",
                            json=payload, timeout=3)
        if resp.status_code == 200:
            print(f"[Network] Noise config synced to peer {peer_ip}: {payload}")
            return jsonify({"status": "ok", "synced": payload})
        return jsonify({"error": f"Peer rejected sync: {resp.text}"}), 500
    except Exception as e:
        print(f"[Network] Noise sync failed: {e}")
        return jsonify({"error": str(e)}), 500

@app.route('/api/network/status', methods=['GET'])
def network_status():
    """
    Frontend polls this to see if a peer has connected to us.
    """
    peer_ip = noise_config.get('connected_peer_ip', '')
    return jsonify({
        "connected": bool(peer_ip),
        "peer_ip": peer_ip
    })

@app.route('/api/network/disconnect', methods=['POST'])
def network_disconnect():
    """
    Frontend calls this to sever the connection, and optionally notifies the peer.
    """
    global noise_config
    peer_ip = noise_config.get('connected_peer_ip', '')
    noise_config['connected_peer_ip'] = ''
    
    # Notify peer if possible
    data = request.json or {}
    notify = data.get('notify_peer', True)
    if notify and peer_ip:
        try:
            import requests
            requests.post(f"http://{peer_ip}:5000/api/network/disconnect", json={"notify_peer": False}, timeout=2)
        except Exception:
            pass

    return jsonify({"status": "success", "message": "Disconnected"})

@app.route('/api/fetch_from_peer', methods=['POST'])
def fetch_from_peer():
    """Bob calls this to tell his backend to go fetch data from Alice's IP."""
    import requests
    data    = request.json
    peer_ip = data.get('peer_ip')

    if not peer_ip:
        return jsonify({"error": "Peer IP required"}), 400

    try:
        target_url = f"http://{peer_ip}:5000/api/get_quantum_data"
        print(f"[Bob] Fetching from {target_url}...")
        resp = requests.get(target_url, timeout=5)

        if resp.status_code != 200:
            return jsonify({"error": f"Failed to fetch from Alice: {resp.text}"}), 500

        alice_data = resp.json()
        qubit_data = alice_data.get('qubit_data')
        bob.peer_sacrifice_raw_indices = list(alice_data.get('sacrifice_indices') or [])
        bob.peer_round_id = alice_data.get('round_id')
        noise_stats = {
            "dropped":        alice_data.get("dropped", 0),
            "flips":          alice_data.get("flips", 0),
            "original_count": alice_data.get("original_count", len(qubit_data)),
        }

        # Bob measures with channel noise config
        received_qubits = _build_circuits_from_qubit_data(qubit_data)
        bob_bases, measured_bits = bob.measure_qubits(received_qubits, noise_config=noise_config)

        return jsonify({
            "status":       "success",
            "message":      f"Received and measured {len(measured_bits)} qubits",
            "bobBases":     bob_bases,
            "measuredBits": measured_bits,
            "noiseStats":   noise_stats,
            "sacrificeIndices": bob.peer_sacrifice_raw_indices,
            "roundId": bob.peer_round_id,
        })

    except Exception as e:
        print(f"Error fetching from peer: {e}")
        return jsonify({"error": str(e)}), 500


@app.route('/api/public/bases', methods=['GET'])
def get_public_bases():
    """Alice exposes ONLY her bases (Classical Channel)."""
    if not alice.bases:
        return jsonify({"error": "No bases available"}), 404
    return jsonify({"bases": alice.bases})


@app.route('/api/fetch_peer_bases', methods=['POST'])
def fetch_peer_bases():
    """Bob fetches Alice's bases via the classical channel."""
    import requests
    data    = request.json
    peer_ip = data.get('peer_ip')

    if not peer_ip:
        return jsonify({"error": "Peer IP required"}), 400

    try:
        target_url = f"http://{peer_ip}:5000/api/public/bases"
        print(f"[Bob] Fetching bases from {target_url}...")
        resp = requests.get(target_url, timeout=5)

        if resp.status_code != 200:
            return jsonify({"error": f"Failed to fetch bases from Alice: {resp.text}"}), 500

        data = resp.json()
        return jsonify({"aliceBases": data.get('bases')})

    except Exception as e:
        print(f"Error fetching peer bases: {e}")
        return jsonify({"error": str(e)}), 500


@app.route('/api/network/apply_peer_correction_trace', methods=['POST'])
def apply_peer_correction_trace():
    """Alice applies Bob's Cascade flip log on her local remaining key baseline."""
    data = request.json or {}
    round_id = data.get('round_id')
    flip_log = data.get('flip_log', [])

    if round_id and alice.protocol_round_id and round_id != alice.protocol_round_id:
        return jsonify({"error": "Round mismatch for correction trace."}), 409

    if alice.pending_raw_remaining_key is None:
        return jsonify({"error": "No pending key context for correction trace."}), 400

    if not isinstance(flip_log, list):
        return jsonify({"error": "flip_log must be a list."}), 400

    normalized_flip_log = [int(i) for i in flip_log if isinstance(i, int)]
    alice.pending_flip_log = list(normalized_flip_log)
    alice.peer_corrected_remaining_key = _apply_flip_log_to_key(alice.pending_raw_remaining_key, normalized_flip_log)
    print(f"Applied peer correction trace: [{len(normalized_flip_log)} bits flipped]")

    return jsonify({
        "status": "success",
        "applied_flips": len(normalized_flip_log),
    })


@app.route('/api/network/hash_check', methods=['POST'])
def network_hash_check():
    """Bob submits final-key hash; Alice verifies and hard-fails mismatches."""
    data = request.json or {}
    round_id = data.get('round_id')
    bob_key_hash = data.get('bob_key_hash', '')

    if not bob_key_hash:
        return jsonify({"error": "bob_key_hash is required."}), 400
    if round_id and alice.protocol_round_id and round_id != alice.protocol_round_id:
        return jsonify({"error": "Round mismatch for hash check."}), 409

    base_key = alice.peer_corrected_remaining_key
    if base_key is None and alice.pending_raw_remaining_key is not None:
        base_key = _apply_flip_log_to_key(alice.pending_raw_remaining_key, alice.pending_flip_log or [])

    if base_key is None:
        return jsonify({"error": "No corrected key available for hash verification."}), 400

    leaked_bits = int(alice.pending_leaked_bits or 0)
    qber = float(alice.pending_qber or 0.0)
    final_key, pa_stats = amplify(base_key, leaked_bits=leaked_bits, qber=qber)
    if final_key is None:
        final_key = list(base_key)

    alice_hash = _compute_key_hash(final_key)
    hash_match = (alice_hash == bob_key_hash)

    if hash_match:
        alice.shared_key = list(final_key)
        alice.pa_stats = pa_stats
        alice.hash_check_passed = True
        alice.final_key_hash = alice_hash
        return jsonify({
            "status": "success",
            "verified": True,
            "hash_match": True,
            "alice_hash": alice_hash,
            "abort_classification": None,
            "abort_reason": None,
        })

    alice.shared_key = None
    alice.pa_stats = None
    alice.hash_check_passed = False
    alice.final_key_hash = alice_hash
    return jsonify({
        "status": "aborted",
        "verified": False,
        "hash_match": False,
        "alice_hash": alice_hash,
        "abort_classification": "software_error",
        "abort_reason": "key_hash_mismatch",
    }), 200


@app.route('/api/verify_peer_sample', methods=['POST'])
def verify_peer_sample():
    """Bob uses Alice-authored sample indices and performs hardened final hash check."""
    import requests
    data             = request.json
    peer_ip          = data.get('peer_ip')
    sifted_key       = data.get('sifted_key')
    original_matches = data.get('original_matches')
    manual_noise_enabled = bool(data.get('manual_noise_enabled', False))
    manual_noise_rate = float(data.get('manual_noise_rate', 0.0) or 0.0)
    noise_tolerance_enabled = bool(data.get('noise_tolerance_enabled', False))

    if not peer_ip or sifted_key is None or original_matches is None:
        return jsonify({"error": "Missing parameters for network verification"}), 400

    indices, bits, remaining = bob.sample_from_peer_raw_indices(
        sifted_key,
        original_matches,
        bob.peer_sacrifice_raw_indices,
    )

    try:
        target_url = f"http://{peer_ip}:5000/api/compare_sample"
        payload = {
            "sampleIndices":  indices,
            "bobSampleBits":  bits,
            "bobRemainingKey": remaining,
            "originalMatches": original_matches,
            "manual_noise_enabled": manual_noise_enabled,
            "manual_noise_rate": manual_noise_rate,
            "noise_tolerance_enabled": noise_tolerance_enabled,
            "network_mode": True,
            "round_id": bob.peer_round_id,
        }
        print(f"[Bob] Sending sample to Alice for verification at {target_url}...")
        resp = requests.post(target_url, json=payload, timeout=5)

        if resp.status_code != 200:
            return jsonify({"error": f"Verification failed at Alice: {resp.text}"}), 500

        alice_res = resp.json()

        hash_check = {
            "status": "skipped",
            "hash_match": False,
            "abort_reason": None,
            "abort_classification": None,
        }

        verified = bool(alice_res.get('verified'))
        corrected_key = alice_res.get('corrected_bob_key') or alice_res.get('remainingKey') or remaining
        cascade_flip_log = list(alice_res.get('cascade_flip_log') or [])

        if verified:
            bob.last_flip_log = list(cascade_flip_log)
            trace_url = f"http://{peer_ip}:5000/api/network/apply_peer_correction_trace"
            trace_payload = {
                "round_id": alice_res.get('round_id') or bob.peer_round_id,
                "flip_log": cascade_flip_log,
            }
            trace_resp = requests.post(trace_url, json=trace_payload, timeout=5)
            if trace_resp.status_code != 200:
                return jsonify({
                    "status": "aborted",
                    "abort_reason": "peer_trace_sync_failed",
                    "abort_classification": "software_error",
                    "verified": False,
                    "sampleIndices": indices,
                    "sampleBits": bits,
                })

            bob_hash = _compute_key_hash(corrected_key)
            hash_url = f"http://{peer_ip}:5000/api/network/hash_check"
            hash_resp = requests.post(hash_url, json={
                "round_id": alice_res.get('round_id') or bob.peer_round_id,
                "bob_key_hash": bob_hash,
            }, timeout=5)
            if hash_resp.status_code != 200:
                return jsonify({
                    "status": "aborted",
                    "abort_reason": "peer_hash_check_failed",
                    "abort_classification": "software_error",
                    "verified": False,
                    "sampleIndices": indices,
                    "sampleBits": bits,
                })

            hash_check = hash_resp.json()
            if not hash_check.get('hash_match'):
                bob.shared_key = None
                bob.hash_check_passed = False
                return jsonify({
                    "status": "aborted",
                    "abort_reason": hash_check.get('abort_reason', 'key_hash_mismatch'),
                    "abort_classification": hash_check.get('abort_classification', 'software_error'),
                    "verified": False,
                    "sampleIndices": indices,
                    "sampleBits": bits,
                    "remainingKey": None,
                    "raw_remaining_key": alice_res.get('raw_remaining_key', remaining),
                    "errorCount": alice_res.get('errorCount'),
                    "qber": alice_res.get('qber'),
                    "p_hat": alice_res.get('p_hat'),
                    "qber_sn": alice_res.get('qber_sn'),
                    "verification": alice_res.get('verification'),
                    "abort_context": alice_res.get('abort_context'),
                    "math": alice_res.get('math'),
                    "noiseConfig": alice_res.get('noiseConfig'),
                    "keyMetrics": alice_res.get('keyMetrics'),
                    "cascade_stats": alice_res.get('cascade_stats'),
                    "cascade_trace": alice_res.get('cascade_trace'),
                    "corrected_bob_key": None,
                    "pa_stats": alice_res.get('pa_stats'),
                    "efficiency_tags": alice_res.get('efficiency_tags'),
                    "cascade_flip_log": cascade_flip_log,
                    "hash_check": hash_check,
                })

            bob.shared_key = list(corrected_key)
            bob.hash_check_passed = True

            # Populate Bob's OTP key store so Standard BB84 messaging works
            # on Bob's device without needing alice.shared_key to be set.
            global standard_bb84_key_store, standard_bb84_key_offset
            standard_bb84_key_store  = list(corrected_key)
            standard_bb84_key_offset = 0
            print(f"[OTP] Bob key store refreshed: {len(corrected_key)} bits after network verification.")

        return jsonify({
            "status":        alice_res.get('status'),
            "abort_reason":  alice_res.get('abort_reason'),
            "abort_classification": alice_res.get('abort_classification'),
            "fast_success":  alice_res.get('fast_success', False),
            "sampleIndices": indices,
            "sampleBits":    bits,
            "remainingKey":  corrected_key if verified else alice_res.get('remainingKey', remaining),
            "raw_remaining_key": alice_res.get('raw_remaining_key', remaining),
            "errorCount":    alice_res.get('errorCount'),
            "qber":          alice_res.get('qber'),
            "p_hat":         alice_res.get('p_hat'),
            "qber_sn":       alice_res.get('qber_sn'),
            "verified":      verified and bool(hash_check.get('hash_match', False) if verified else True),
            "verification":  alice_res.get('verification'),
            "abort_context": alice_res.get('abort_context'),
            "math":          alice_res.get('math'),
            "noiseConfig":   alice_res.get('noiseConfig'),
            "keyMetrics":    alice_res.get('keyMetrics'),
            "cascade_stats": alice_res.get('cascade_stats'),
            "cascade_trace": alice_res.get('cascade_trace'),
            "corrected_bob_key": corrected_key if verified else alice_res.get('corrected_bob_key'),
            "pa_stats": alice_res.get('pa_stats'),
            "efficiency_tags": alice_res.get('efficiency_tags'),
            "cascade_flip_log": cascade_flip_log,
            "hash_check": hash_check,
        })

    except Exception as e:
        print(f"Error during network verification: {e}")
        return jsonify({"error": str(e)}), 500


# ─── Messaging (Encrypt/Decrypt) ─────────────────────────────────────────────

@app.route('/api/old_encrypt_message', methods=['POST'])
def old_encrypt_message():
    data    = request.json
    message = data.get('message', '')
    key_str = data.get('key', '')

    if not message or not key_str:
        return jsonify({"error": "Message and key required"}), 400

    msg_bytes = message.encode('utf-8')
    msg_bits  = []
    for byte in msg_bytes:
        msg_bits.extend([int(b) for b in format(byte, '08b')])

    encrypted_bits = []
    key_len = len(key_str)
    for i, bit in enumerate(msg_bits):
        k_bit = int(key_str[i % key_len])
        encrypted_bits.append(bit ^ k_bit)

    while len(encrypted_bits) % 4 != 0:
        encrypted_bits.insert(0, 0)

    enc_int     = int(''.join(map(str, encrypted_bits)), 2)
    hex_len     = (len(encrypted_bits) + 3) // 4
    encrypted_hex = f"{enc_int:0{hex_len}x}"

    if not hasattr(alice, 'outbox'):
        alice.outbox = []
    alice.outbox.append(encrypted_hex)
    print(f"[Backend] Message stored in outbox. Total: {len(alice.outbox)}")

    return jsonify({"encrypted_hex": encrypted_hex})


@app.route('/api/old_get_message', methods=['GET'])
def old_get_message():
    """Alice exposes her outbox via this endpoint."""
    if not hasattr(alice, 'outbox') or len(alice.outbox) == 0:
        return jsonify({"messages": []})
    return jsonify({"messages": alice.outbox})


@app.route('/api/old_fetch_message_from_peer', methods=['POST'])
def old_fetch_message_from_peer():
    """Bob asks his backend to poll Alice's backend for messages."""
    import requests
    data    = request.json
    peer_ip = data.get('peer_ip')

    if not peer_ip:
        return jsonify({"error": "Peer IP required"}), 400

    try:
        target_url = f"http://{peer_ip}:5000/api/get_message"
        print(f"[Bob] Polling for messages from {target_url}...")
        resp = requests.get(target_url, timeout=5)

        if resp.status_code != 200:
            return jsonify({"error": f"Failed to fetch messages from peer: {resp.text}"}), 500

        data     = resp.json()
        messages = data.get('messages', [])
        return jsonify({"messages": messages})

    except Exception as e:
        print(f"Error fetching messages from peer: {e}")
        return jsonify({"error": str(e)}), 500


@app.route('/api/old_decrypt_message', methods=['POST'])
def old_decrypt_message():
    data          = request.json
    encrypted_hex = data.get('encrypted_hex', '')
    key_str       = data.get('key', '')

    if not encrypted_hex or not key_str:
        return jsonify({"error": "Encrypted message and key required"}), 400

    hex_len          = len(encrypted_hex)
    enc_int          = int(encrypted_hex, 16)
    encrypted_bitsStr = format(enc_int, f'0{hex_len*4}b')
    encrypted_bits   = [int(b) for b in encrypted_bitsStr]

    decrypted_bits = []
    key_len = len(key_str)
    for i, bit in enumerate(encrypted_bits):
        k_bit = int(key_str[i % key_len]) if key_len > 0 else 0
        decrypted_bits.append(bit ^ k_bit)

    msg_bytes = bytearray()
    for i in range(0, len(decrypted_bits), 8):
        byte_bits = decrypted_bits[i:i+8]
        if len(byte_bits) == 8:
            msg_bytes.append(int(''.join(map(str, byte_bits)), 2))

    try:
        decrypted_message = msg_bytes.decode('utf-8').rstrip('\x00')
    except Exception:
        decrypted_message = "<decryption failed>"

    return jsonify({"decrypted_message": decrypted_message})


# ---------------------------------------------------------------------------
# QChat New API Endpoints
# ---------------------------------------------------------------------------

chat_messages = []
shared_key_str = ""

# ---------------------------------------------------------------------------
# Standard BB84 OTP Key State
# ---------------------------------------------------------------------------
# Tracks which bits of the shared key have been consumed.
# Each message uses a fresh, non-overlapping slice of the key (true OTP).
# Reset every time a new shared key is established via compare_sample.
# ---------------------------------------------------------------------------
standard_bb84_key_store: list = []   # full shared key bits
standard_bb84_key_offset: int = 0    # next unconsumed bit index

def _xor_encrypt(plaintext, key_str):
    """
    XOR-encrypt plaintext using key_str.

    Protocol rules:
    - UTF-8 encodes message → bit string (always a multiple of 8 bits)
    - XOR each message bit with the corresponding key bit (key cycled if short)
    - Hex output uses fixed width = len(msg_bytes)*2 chars so leading zeros
      are never lost and decryption exactly recovers the original bit count.
    - For true OTP the caller must pass a key_str whose length equals the
      message bit length (len(msg_bytes)*8 bits).  The standard chat does this
      automatically by slicing the shared key.
    """
    if not key_str:
        return "", "", "", "", ""

    msg_bytes = plaintext.encode('utf-8')
    msg_bits = ''.join(format(b, '08b') for b in msg_bytes)

    key_len = len(key_str)
    encrypted_bits = [
        str(int(bit) ^ int(key_str[i % key_len]))
        for i, bit in enumerate(msg_bits)
    ]
    enc_bits_str = ''.join(encrypted_bits)

    # Fixed-width hex: 2 hex chars per message byte so leading zeros are kept.
    # UTF-8 bit length is always a multiple of 8, so hex width = byte_count * 2.
    hex_width = len(msg_bytes) * 2
    msg_int = int(msg_bits,   2) if msg_bits   else 0
    enc_int = int(enc_bits_str, 2) if enc_bits_str else 0
    msg_hex = format(msg_int, f'0{hex_width}x').upper()
    enc_hex = format(enc_int, f'0{hex_width}x').upper()

    # key_used: the exact key sequence applied bit-for-bit (for audit display)
    key_used = ''.join(key_str[i % key_len] for i in range(len(msg_bits)))

    return msg_hex, msg_bits, key_used, enc_hex, enc_bits_str


def _xor_decrypt(enc_hex, key_str):
    """
    Decrypt a hex-encoded ciphertext produced by _xor_encrypt.

    Because _xor_encrypt uses hex_width = len(msg_bytes)*2, the hex string
    encodes exactly len(msg_bytes)*8 bits with no ambiguity — no trimming
    or guessing is required.
    """
    if not enc_hex or not key_str:
        return ""
    try:
        hex_len    = len(enc_hex)           # 2 chars per original byte
        bit_count  = hex_len * 4            # exact number of ciphertext bits
        enc_int    = int(enc_hex, 16)
        enc_bits_str = format(enc_int, f'0{bit_count}b')   # preserves leading zeros
        enc_bits   = [int(b) for b in enc_bits_str]

        key_len = len(key_str)
        decrypted_bits = [
            bit ^ int(key_str[i % key_len])
            for i, bit in enumerate(enc_bits)
        ]

        msg_bytes = bytearray()
        for i in range(0, len(decrypted_bits), 8):
            chunk = decrypted_bits[i:i + 8]
            if len(chunk) == 8:
                msg_bytes.append(int(''.join(map(str, chunk)), 2))

        return msg_bytes.decode('utf-8').rstrip('\x00')
    except Exception:
        return "<decryption failed>"


@app.route('/api/qkd/quick_generate', methods=['POST'])
def qkd_quick_generate():
    start_time = time.time()
    global shared_key_str
    data = request.json or {}
    length = int(data.get('length', 20))
    
    from randomkey import generate_masked_key
    raw_bits, alice_bases, _ = generate_masked_key(length)
    
    noisy_data = [{"bit": int(b), "basis": int(bs)} for b, bs in zip(raw_bits, alice_bases)]
    if noise_config.get("eve_active", False):
        noisy_data = _apply_eve(noisy_data)
        
    noisy_data, _ = _apply_packet_loss(noisy_data, noise_config.get("packet_loss_rate", 0))
    noisy_data, _ = _apply_network_noise(noisy_data, noise_config.get("network_noise_rate", 0))
    
    received_qubits = _build_circuits_from_qubit_data(noisy_data)
    bob_bases, measured_bits = bob.measure_qubits(received_qubits, noise_config=noise_config)
    
    sifted_bob, matches = bob.sift_keys(alice_bases, bob_bases, measured_bits)
    alice_sifted = [raw_bits[i] for i in matches]
    
    sample_size = min(len(sifted_bob)//3, 8)
    if sample_size == 0:
        sample_size = len(sifted_bob)
    alice_sample = alice_sifted[:sample_size]
    bob_sample = sifted_bob[:sample_size]
    
    errors = sum(1 for a, b in zip(alice_sample, bob_sample) if a != b)
    qber = (errors / sample_size * 100) if sample_size > 0 else 0.0
    
    final_key = alice_sifted[sample_size:]
    
    shared_key_str = "".join(map(str, final_key))
    if not shared_key_str:
        shared_key_str = "0"
        
    key_metrics = compute_all_key_metrics(final_key, length)
    key_metrics["execution_time_ms"] = round((time.time() - start_time) * 1000, 3)

    return jsonify({
        "rawBits": raw_bits,
        "aliceBases": alice_bases,
        "bobBases": bob_bases,
        "measuredBits": measured_bits,
        "siftedKey": sifted_bob,
        "matches": matches,
        "finalKey": final_key,
        "keyLength": len(final_key),
        "qber": qber,
        "shared_key": shared_key_str,
        "keyMetrics": key_metrics
    })

# ─── P2P Secure Messaging Endpoints ──────────────────────────────────────────

@app.route('/api/encrypt_message', methods=['POST'])
def encrypt_message():
    """
    Standard BB84 OTP encrypt endpoint used by Messaging.tsx (Alice role).

    The backend owns the key.  The key slice consumed is exactly as many bits
    as the UTF-8 message requires, advancing the OTP offset so the same bits
    are never reused across messages.

    Request body: { "message": "...", "sender": "alice" }
    (The 'key' field from the frontend is intentionally ignored.)
    """
    global standard_bb84_key_store, standard_bb84_key_offset
    data = request.json or {}
    message = data.get('message', '')
    sender  = data.get('sender', 'alice')

    if not message:
        return jsonify({"error": "Message is required"}), 400

    # Backend-owned key (set when BB84 completes).
    # Check both alice.shared_key (Alice's device) and bob.shared_key (Bob's device).
    _available_key = alice.shared_key or bob.shared_key
    if not standard_bb84_key_store and _available_key:
        standard_bb84_key_store = list(_available_key)
        standard_bb84_key_offset = 0

    if not standard_bb84_key_store:
        return jsonify({"error": "No quantum key available. Complete a BB84 key exchange first."}), 400

    msg_bytes     = message.encode('utf-8')
    bits_needed   = len(msg_bytes) * 8
    bits_available = len(standard_bb84_key_store) - standard_bb84_key_offset

    if bits_available < bits_needed:
        return jsonify({
            "error": (
                f"Key exhausted — only {bits_available} bits remain but {bits_needed} are needed. "
                "Please run a new BB84 key exchange."
            ),
            "bits_available": bits_available,
            "bits_needed": bits_needed,
        }), 400

    # Consume the exact OTP slice
    key_slice  = standard_bb84_key_store[standard_bb84_key_offset:
                                          standard_bb84_key_offset + bits_needed]
    key_str    = ''.join(map(str, key_slice))
    key_offset_used = standard_bb84_key_offset
    standard_bb84_key_offset += bits_needed

    msg_hex, msg_bits, key_used, enc_hex, enc_bits_str = _xor_encrypt(message, key_str)

    entry = {
        "id":             str(uuid.uuid4()),
        "sender":         sender,
        "plaintext":      message,
        "encrypted_hex":  enc_hex,
        "msg_hex":        msg_hex,
        "msg_bits":       msg_bits,
        "key_used":       key_str,          # exact OTP slice (both sides know key)
        "key_offset":     key_offset_used,  # for receiver-side audit
        "bits_consumed":  bits_needed,
        "encrypted_bits": enc_bits_str,
        "timestamp":      int(time.time()),
    }
    global chat_messages
    chat_messages.append(entry)

    bits_remaining = len(standard_bb84_key_store) - standard_bb84_key_offset
    print(f"[OTP] Consumed {bits_needed} key bits (offset {key_offset_used}→{standard_bb84_key_offset}). Remaining: {bits_remaining}")

    return jsonify({
        "encrypted_hex":   enc_hex,
        "msg_bits":        msg_bits,
        "encrypted_bits":  enc_bits_str,
        "key_offset":      key_offset_used,
        "bits_consumed":   bits_needed,
        "bits_remaining":  bits_remaining,
        "otp_total_bits":  len(standard_bb84_key_store),
    })


@app.route('/api/decrypt_message', methods=['POST'])
def decrypt_message():
    """
    Standard BB84 OTP decrypt endpoint used by Messaging.tsx (Bob role).

    Bob provides the ciphertext hex and the key offset.  The backend uses its
    own copy of the shared key to reconstruct the exact OTP slice — the
    frontend never needs to pass the raw key.

    Request body: { "encrypted_hex": "...", "key_offset": N, "bits_consumed": M }
    (Falls back to frontend-passed 'key' for backward compatibility.)
    """
    global standard_bb84_key_store
    data       = request.json or {}
    enc_hex    = data.get('encrypted_hex', '')
    key_offset = data.get('key_offset', None)
    bits_consumed = data.get('bits_consumed', None)
    legacy_key = data.get('key', '')        # backward-compat only

    if not enc_hex:
        return jsonify({"error": "encrypted_hex is required"}), 400

    # Try backend-owned OTP slice first
    if key_offset is not None and bits_consumed and standard_bb84_key_store:
        try:
            slice_bits = standard_bb84_key_store[key_offset: key_offset + bits_consumed]
            key_str = ''.join(map(str, slice_bits))
        except Exception:
            key_str = legacy_key
    else:
        # Auto-populate from whichever device-side key is available
        _available_key = alice.shared_key or bob.shared_key
        if not standard_bb84_key_store and _available_key:
            standard_bb84_key_store = list(_available_key)
        if standard_bb84_key_store and key_offset is not None and bits_consumed:
            try:
                slice_bits = standard_bb84_key_store[key_offset: key_offset + bits_consumed]
                key_str = ''.join(map(str, slice_bits))
            except Exception:
                key_str = legacy_key
        else:
            key_str = legacy_key

    if not key_str:
        return jsonify({"error": "No key available for decryption"}), 400

    plaintext = _xor_decrypt(enc_hex, key_str)
    return jsonify({"decrypted_message": plaintext})

@app.route('/api/get_message', methods=['GET'])
def get_message():
    # Returns Alice's stored encrypted messages
    return jsonify({"messages": chat_messages})

@app.route('/api/fetch_message_from_peer', methods=['POST'])
def fetch_message_from_peer():
    import requests
    data = request.json or {}
    peer_ip = data.get('peer_ip')
    
    if not peer_ip:
        return jsonify({"error": "peer_ip required"}), 400
        
    try:
        resp = requests.get(f"http://{peer_ip}:5000/api/get_message", timeout=3)
        if resp.status_code == 200:
            return jsonify(resp.json())
        else:
            return jsonify({"error": "Failed to fetch from peer"}), 500
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/chat/send', methods=['POST'])
def chat_send():
    """
    Standard BB84 OTP send used by the QChat / Messaging panel.

    The backend owns and manages the OTP key state.  Each call consumes a
    fresh, non-overlapping slice of the shared key equal to the message bit
    length.  The same key bits are NEVER reused across messages (true OTP).

    Request body: { "message": "...", "sender": "alice" }
    ('key' from the frontend is intentionally ignored.)
    """
    import requests as req_lib
    global standard_bb84_key_store, standard_bb84_key_offset

    data    = request.json or {}
    message = data.get('message', '')
    sender  = data.get('sender', 'unknown')

    if not message:
        return jsonify({"error": "Message is required"}), 400

    # Auto-populate backend key store from whichever device-side key exists.
    # alice.shared_key is set on Alice's device; bob.shared_key on Bob's device.
    _available_key = alice.shared_key or bob.shared_key
    if not standard_bb84_key_store and _available_key:
        standard_bb84_key_store = list(_available_key)
        standard_bb84_key_offset = 0
        print(f"[OTP] Key store populated from shared key: {len(standard_bb84_key_store)} bits")

    if not standard_bb84_key_store:
        return jsonify({"error": "No quantum key established yet. Generate keys first."}), 400

    msg_bytes      = message.encode('utf-8')
    bits_needed    = len(msg_bytes) * 8
    bits_available = len(standard_bb84_key_store) - standard_bb84_key_offset

    if bits_available < bits_needed:
        return jsonify({
            "error": (
                f"Key exhausted — {bits_available} bits remaining, {bits_needed} needed. "
                "Run a new BB84 key exchange to continue."
            ),
            "bits_available": bits_available,
            "bits_needed":    bits_needed,
        }), 400

    # Consume fresh OTP slice
    key_slice       = standard_bb84_key_store[standard_bb84_key_offset:
                                               standard_bb84_key_offset + bits_needed]
    key_str         = ''.join(map(str, key_slice))
    key_offset_used = standard_bb84_key_offset
    standard_bb84_key_offset += bits_needed

    msg_hex, msg_bits, key_used, enc_hex, enc_bits_str = _xor_encrypt(message, key_str)

    entry = {
        "id":             str(uuid.uuid4()),
        "sender":         sender,
        "plaintext":      message,
        "encrypted_hex":  enc_hex,
        "msg_hex":        msg_hex,
        "msg_bits":       msg_bits,
        "key_used":       key_str,           # exact OTP slice used
        "key_offset":     key_offset_used,   # starting position in key
        "bits_consumed":  bits_needed,        # how many key bits used
        "encrypted_bits": enc_bits_str,
        "timestamp":      int(time.time()),
    }
    chat_messages.append(entry)

    bits_remaining = len(standard_bb84_key_store) - standard_bb84_key_offset
    print(f"[OTP] Consumed {bits_needed} bits (offset {key_offset_used}→{standard_bb84_key_offset}). Remaining: {bits_remaining}")

    # Push to connected peer — strip plaintext AND key_used over the wire.
    # Bob reconstructs the OTP slice from his own local key store using
    # key_offset + bits_consumed (both devices derived the same shared key).
    peer_ip = noise_config.get('connected_peer_ip', '')
    if peer_ip:
        try:
            peer_entry = dict(entry)
            peer_entry['plaintext'] = ''    # never send plaintext over the wire
            peer_entry['key_used']  = ''    # never send raw key over the wire
            req_lib.post(f"http://{peer_ip}:5000/api/chat/receive",
                         json=peer_entry, timeout=3)
            print(f"[Chat] Pushed encrypted message to peer {peer_ip}")
        except Exception as e:
            print(f"[Chat] Failed to push to peer: {e}")

    return jsonify({
        "success":        True,
        "entry":          entry,
        "bits_remaining": bits_remaining,
        "otp_total_bits": len(standard_bb84_key_store),
    })

@app.route('/api/chat/messages', methods=['POST'])
def chat_messages_get():
    """
    Return all chat messages, decrypting those where plaintext is missing.

    Decryption priority:
      1. 'key_used' stored in the message — exact OTP slice used by sender.
         (Stored server-side for all locally-sent messages.)
      2. Backend key store + key_offset — for messages received from a peer
         where key_used was omitted to save bandwidth.  Both sides derived
         the same shared key so the same offset yields the same slice.
      3. Frontend-passed key (legacy fallback).
    """
    global standard_bb84_key_store
    data = request.json or {}
    frontend_key = data.get('key', '')

    # Ensure key store is populated before attempting decryption
    if not standard_bb84_key_store:
        _avail = alice.shared_key or bob.shared_key
        if _avail:
            standard_bb84_key_store = list(_avail)
            print(f"[Chat] Auto-populated key store: {len(standard_bb84_key_store)} bits")

    processed = []
    for msg in chat_messages:
        m = dict(msg)
        if not m.get('plaintext') and m.get('encrypted_hex'):
            decrypt_key = None

            # Priority 1: server-stored OTP slice
            if m.get('key_used'):
                decrypt_key = m['key_used']

            # Priority 2: reconstruct from backend key store + offset
            elif m.get('key_offset') is not None and m.get('bits_consumed'):
                try:
                    offset = int(m['key_offset'])
                    n_bits = int(m['bits_consumed'])
                    if standard_bb84_key_store and offset + n_bits <= len(standard_bb84_key_store):
                        slice_bits  = standard_bb84_key_store[offset: offset + n_bits]
                        decrypt_key = ''.join(map(str, slice_bits))
                except Exception as e:
                    print(f"[Chat] Decryption error: {e}")
                    pass

            # Priority 3: legacy frontend key
            if not decrypt_key:
                decrypt_key = frontend_key

            if decrypt_key:
                m['plaintext'] = _xor_decrypt(m['encrypted_hex'], decrypt_key)
            else:
                m['plaintext'] = "<decryption failed>"

        processed.append(m)

    return jsonify({"messages": processed})

@app.route('/api/eve/intercept', methods=['GET'])
def eve_intercept():
    eve_msgs = [{
        "id": m["id"],
        "sender": m["sender"],
        "encrypted_hex": m["encrypted_hex"],
        "timestamp": m["timestamp"]
    } for m in chat_messages]
    return jsonify({"messages": eve_msgs})

@app.route('/api/chat/clear', methods=['POST'])
def chat_clear():
    global chat_messages, shared_key_str, standard_bb84_key_store, standard_bb84_key_offset
    chat_messages = []
    shared_key_str = ""
    standard_bb84_key_store = []
    standard_bb84_key_offset = 0
    print("[OTP] Key store and offset reset on chat clear.")
    return jsonify({"success": True})


@app.route('/api/qkd/p2p_generate', methods=['POST'])
def qkd_p2p_generate():
    """
    True distributed BB84 between two laptops.
    Alice generates qubits locally, Bob (on another machine) measures them
    over the network. Sifting and QBER happen on Alice's side (she has both).
    Final key is then synced to Bob.

    Request body: { "bob_ip": "172.x.x.x", "length": 20 }
    """
    import requests as req_lib
    global shared_key_str

    data     = request.json or {}
    bob_ip   = data.get('bob_ip')
    length   = int(data.get('length', 20))
    alice_ip = get_local_ip()

    if not bob_ip:
        return jsonify({"error": "bob_ip is required"}), 400

    # ── Step 1: Alice generates qubits locally ───────────────────────────────
    from randomkey import generate_masked_key
    raw_bits, alice_bases, _ = generate_masked_key(length)
    alice.raw_bits = list(raw_bits)
    alice.bases    = list(alice_bases)
    alice.encoded_qubits = [True] * length   # mark as prepared
    alice.shared_key = None
    print(f"[Alice] Generated {length} qubits. Bases: {alice_bases[:8]}...")

    # ── Step 2: Tell Bob to fetch Alice's qubits and measure them ────────────
    try:
        bob_url = f"http://{bob_ip}:5000/api/fetch_from_peer"
        print(f"[Alice] Instructing Bob ({bob_ip}) to fetch qubits from {alice_ip}...")
        resp = req_lib.post(bob_url, json={"peer_ip": alice_ip}, timeout=10)
        if resp.status_code != 200:
            return jsonify({"error": f"Bob failed to fetch qubits: {resp.text}"}), 500
        bob_result   = resp.json()
        bob_bases    = bob_result.get("bobBases", [])
        measured_bits = bob_result.get("measuredBits", [])
        noise_stats  = bob_result.get("noiseStats", {})
        print(f"[Bob via network] Measured {len(measured_bits)} qubits. Bases: {bob_bases[:8]}...")
    except Exception as e:
        return jsonify({"error": f"Could not reach Bob at {bob_ip}: {str(e)}"}), 500

    # ── Step 3: Sifting — compare bases, keep matching positions ────────────
    min_len = min(len(alice_bases), len(bob_bases))
    alice_bases_t = list(alice_bases)[:min_len]
    bob_bases_t   = bob_bases[:min_len]
    raw_bits_t    = list(raw_bits)[:min_len]
    meas_bits_t   = measured_bits[:min_len]

    sifted_alice = []
    sifted_bob   = []
    matches      = []
    for i in range(min_len):
        if alice_bases_t[i] == bob_bases_t[i]:
            sifted_alice.append(int(raw_bits_t[i]))
            sifted_bob.append(int(meas_bits_t[i]))
            matches.append(i)

    print(f"[Sifting] {len(matches)} matching positions out of {min_len}")

    # ── Step 4: QBER — sample a portion and count errors ────────────────────
    sample_size = max(1, min(len(sifted_bob) // 3, 8))
    alice_sample = sifted_alice[:sample_size]
    bob_sample   = sifted_bob[:sample_size]
    errors = sum(1 for a, b in zip(alice_sample, bob_sample) if a != b)
    qber   = (errors / sample_size * 100) if sample_size > 0 else 0.0
    print(f"[QBER] {errors}/{sample_size} errors = {qber:.1f}%")

    # ── Step 5: Finalize key (remove sample bits used for QBER) ─────────────
    final_key = sifted_alice[sample_size:]
    shared_key_str = "".join(map(str, final_key))
    if not shared_key_str:
        shared_key_str = "0"
    alice.shared_key = final_key
    print(f"[Alice] Final key established: {len(final_key)} bits")

    # ── Step 6: Push final key to Bob's backend ──────────────────────────────
    try:
        sync_url = f"http://{bob_ip}:5000/api/qkd/sync_key"
        req_lib.post(sync_url, json={"shared_key": shared_key_str}, timeout=5)
        print(f"[Alice] Synced key to Bob at {sync_url}")
    except Exception as e:
        print(f"[Warning] Could not sync key to Bob: {e}")

    return jsonify({
        "rawBits":      list(raw_bits),
        "aliceBases":   list(alice_bases),
        "bobBases":     bob_bases,
        "measuredBits": measured_bits,
        "siftedKey":    sifted_bob,
        "matches":      matches,
        "finalKey":     final_key,
        "keyLength":    len(final_key),
        "qber":         qber,
        "shared_key":   shared_key_str,
        "noiseStats":   noise_stats,
        "aliceIP":      alice_ip,
        "bobIP":        bob_ip,
    })


@app.route('/api/qkd/sync_key', methods=['POST'])
def qkd_sync_key():
    """Alice pushes her shared key to Bob's backend over WiFi."""
    global shared_key_str, standard_bb84_key_store, standard_bb84_key_offset
    data = request.json or {}
    key = data.get('shared_key', '')
    if not key:
        return jsonify({"error": "No key provided"}), 400
    shared_key_str = key
    # Also populate the OTP key store for message decryption
    standard_bb84_key_store = [int(b) for b in key]
    standard_bb84_key_offset = 0
    # Update bob.shared_key for consistency
    bob.shared_key = list(standard_bb84_key_store)
    print(f"[Bob] Received synced quantum key: {len(key)} bits | preview: {key[:10]}...")
    print(f"[Bob] OTP key store populated: {len(standard_bb84_key_store)} bits, offset reset to 0")
    return jsonify({"success": True, "key_length": len(key)})


@app.route('/api/chat/receive', methods=['POST'])
def chat_receive():
    """Bob receives a message pushed directly from Alice's machine."""
    global standard_bb84_key_store
    entry = request.json or {}
    if not entry.get('id'):
        return jsonify({"error": "Invalid message entry — missing id"}), 400
    # Deduplicate by message id
    existing_ids = {m['id'] for m in chat_messages}
    if entry['id'] not in existing_ids:
        chat_messages.append(entry)
        # Ensure key store is available for decryption
        if not standard_bb84_key_store:
            _available_key = alice.shared_key or bob.shared_key
            if _available_key:
                standard_bb84_key_store = list(_available_key)
                print(f"[Bob] Auto-populated key store from device: {len(standard_bb84_key_store)} bits")
        print(f"[Bob] Received message from {entry.get('sender')}: {entry.get('encrypted_hex')}")
    return jsonify({"success": True})


# ---------------------------------------------------------------------------
# Recursive BB84 — Biased Basis Protocol
# ---------------------------------------------------------------------------

from recursive_session import RecursiveSession
recursive_session = RecursiveSession()


@app.route('/api/recursive/status', methods=['GET'])
def recursive_status():
    """Returns the current recursive session state."""
    return jsonify(recursive_session.to_status_dict())


@app.route('/api/comparative/metrics', methods=['GET'])
def comparative_metrics():
    """
    Returns a side-by-side security metrics bundle for both Standard BB84
    and Recursive BB84, pulled from the last completed run of each protocol.
    Used by the live Protocol Comparison dashboard.
    """
    standard_key = alice.shared_key or []
    standard_final_len = len(standard_key)

    return jsonify({
        "standard": {
            **_last_standard_analysis,
            "final_key_len": standard_final_len,
            "has_data": bool(_last_standard_analysis),
        },
        "recursive": {
            **_last_recursive_analysis,
            "has_data": bool(_last_recursive_analysis),
            "round_num": recursive_session.round_num,
            "has_seed": recursive_session.has_seed,
        },
    })


@app.route('/api/comparative/chart', methods=['GET'])
def comparative_chart():
    """
    Generates a matplotlib comparative chart of Standard vs Recursive BB84 metrics.
    Returns a PNG image.
    """
    try:
        labels = ['Sift. Eff. (%)', 'Key Rate (r × 100)', 'True QBER (%)']
        
        std_data = _last_standard_analysis or {}
        rec_data = _last_recursive_analysis or {}
        
        std_sift = std_data.get('sift_efficiency', 0.0)
        rec_sift = rec_data.get('sift_efficiency', 0.0)
        
        std_r = std_data.get('secret_key_rate', 0.0) * 100
        rec_r = rec_data.get('secret_key_rate', 0.0) * 100
        
        std_qber = std_data.get('true_qber', std_data.get('qber', 0.0))
        rec_qber = rec_data.get('qber', 0.0)

        std_values = [std_sift, std_r, std_qber]
        rec_values = [rec_sift, rec_r, rec_qber]

        x = np.arange(len(labels))
        width = 0.35

        fig, ax = plt.subplots(figsize=(8, 5))
        rects1 = ax.bar(x - width/2, std_values, width, label='Standard BB84', color='#9CA3AF')
        rects2 = ax.bar(x + width/2, rec_values, width, label='Recursive BB84', color='#8B5CF6')

        ax.set_ylabel('Percentage (%)')
        ax.set_title('Security & Performance Metrics Comparison')
        ax.set_xticks(x)
        ax.set_xticklabels(labels)
        ax.legend(loc='upper right')
        
        ax.grid(axis='y', linestyle='--', alpha=0.7)

        def autolabel(rects):
            for rect in rects:
                height = rect.get_height()
                ax.annotate(f"{height:.1f}",
                            xy=(rect.get_x() + rect.get_width() / 2, height),
                            xytext=(0, 3), 
                            textcoords="offset points",
                            ha='center', va='bottom', fontsize=9)

        autolabel(rects1)
        autolabel(rects2)

        fig.tight_layout()

        buf = io.BytesIO()
        plt.savefig(buf, format='png', dpi=120)
        buf.seek(0)
        plt.close(fig)

        return send_file(buf, mimetype='image/png')
    except Exception as e:
        print(f"[Chart Error] {e}")
        return jsonify({"error": str(e)}), 500


@app.route('/api/comparative/chart_eve_speed', methods=['GET'])
def comparative_chart_eve_speed():
    """
    Generates a matplotlib chart showing Eve Detection Speed (Sifted bits vs Photons transmitted).
    Standard (50%) vs Recursive (Dynamic Bias).
    """
    try:
        std_data = _last_standard_analysis or {}
        rec_data = _last_recursive_analysis or {}
        
        # Default sifting efficiency
        std_sift = std_data.get('sift_efficiency', 50.0) / 100.0
        if std_sift <= 0: std_sift = 0.5
            
        rec_sift = rec_data.get('sift_efficiency', 85.0) / 100.0
        if rec_sift <= 0: rec_sift = 0.85
        
        photons = np.arange(0, 150, 10)
        
        # Sifted bits = Photons * Sifting Efficiency
        std_bits = photons * std_sift
        rec_bits = photons * rec_sift
        
        # Critical threshold for statistically significant Eve detection (n=30 bits)
        critical_n = 30
        
        fig, ax = plt.subplots(figsize=(8, 4.5))
        
        ax.plot(photons, std_bits, marker='o', linestyle='-', label=f'Standard BB84 (~{std_sift*100:.0f}% Sift)', color='#9CA3AF', linewidth=2)
        ax.plot(photons, rec_bits, marker='s', linestyle='-', label=f'Recursive BB84 (~{rec_sift*100:.0f}% Sift)', color='#8B5CF6', linewidth=2)
        
        # Critical threshold line
        ax.axhline(y=critical_n, color='#EF4444', linestyle='--', alpha=0.7, label='Statistical Viability (n=30 bits)')
        
        ax.set_xlabel('Total Photons Transmitted')
        ax.set_ylabel('Sifted Key Bits (Sample Size)')
        ax.set_title('Eve Detection Speed: Sample Size vs Protocol Throughput')
        
        ax.grid(True, linestyle=':', alpha=0.6)
        ax.legend(loc='upper left')
        
        # Annotate where they cross n=30
        std_cross_x = critical_n / std_sift if std_sift > 0 else 0
        rec_cross_x = critical_n / rec_sift if rec_sift > 0 else 0
        
        if std_cross_x < 150:
            ax.plot(std_cross_x, critical_n, 'ro', alpha=0.5)
            ax.annotate(f'~{int(std_cross_x)} photons', xy=(std_cross_x, critical_n), xytext=(std_cross_x + 5, critical_n - 10),
                        arrowprops=dict(arrowstyle="->", color='#9CA3AF'))
                        
        if rec_cross_x < 150:
            ax.plot(rec_cross_x, critical_n, 'ro', alpha=0.5)
            ax.annotate(f'~{int(rec_cross_x)} photons', xy=(rec_cross_x, critical_n), xytext=(rec_cross_x + 5, critical_n + 10),
                        arrowprops=dict(arrowstyle="->", color='#8B5CF6'))
                        
        fig.tight_layout()
        
        buf = io.BytesIO()
        plt.savefig(buf, format='png', dpi=120)
        buf.seek(0)
        plt.close(fig)
        
        return send_file(buf, mimetype='image/png')
    except Exception as e:
        print(f"[Chart Error] {e}")
        return jsonify({"error": str(e)}), 500


@app.route('/api/recursive/plant_seed', methods=['POST'])
def recursive_plant_seed():
    """
    Store the current alice.shared_key (or a provided key list) as K_0.
    Called once after a successful standard 50/50 BB84 run.
    """
    data = request.json or {}
    key_bits = data.get('key_bits')

    # If no explicit key provided, fall back to alice's last shared key
    if not key_bits:
        key_bits = alice.shared_key

    if not key_bits:
        return jsonify({"error": "No key available. Run standard BB84 first."}), 400

    key_list = [int(b) for b in key_bits]
    recursive_session.plant_seed(key_list)

    return jsonify({
        "status":     "ok",
        "round_num":  recursive_session.round_num,
        "key_length": recursive_session.key_length,
        "bias":       round(recursive_session.get_bias(), 4),
    })


@app.route('/api/recursive/send_message', methods=['POST'])
def recursive_send_message():
    """
    Core Recursive BB84 route. Per-message lifecycle:
      1. Derive bias from K_{n-1} and purge it from RAM
      2. Run full biased BB84 -> K_n (sifted key)
      3. Full-key QBER + all security math (H2, r, p_hat, Eve detection)
      4. Cascade error correction  (same pipeline as Standard BB84)
      5. Privacy Amplification     (Toeplitz matrix)
      6. XOR-encrypt message with PA-compressed K_n
      7. Store K_n as new seed (K_{n-1} already purged)
      8. Return full audit trail including security_analysis bundle
    """
    start_time = time.time()
    data    = request.json or {}
    message = data.get('message', '')
    length  = int(data.get('length', 40))

    if not message:
        return jsonify({"error": "Message is required"}), 400

    if not recursive_session.has_seed:
        return jsonify({"error": "No seed key. Plant a seed from a completed BB84 run first."}), 400

    round_num_before = recursive_session.round_num
    bias_used        = recursive_session.get_bias()

    # Step 1: Purge old seed
    seed_bits = recursive_session.get_seed_and_purge()

    # Step 2: Biased BB84 key generation
    from randomkey import generate_biased_key
    raw_bits, alice_bases, _, confirmed_bias = generate_biased_key(length, seed_bits)

    # Step 3: Noise pipeline
    noisy_data = [{"bit": int(b), "basis": int(bs)} for b, bs in zip(raw_bits, alice_bases)]

    eve_active = noise_config.get("interception_density", 0.0) > 0
    if eve_active:
        noisy_data = _apply_eve(noisy_data)

    noisy_data, dropped = _apply_packet_loss(noisy_data, noise_config.get("packet_loss_rate", 0))
    noisy_data, flips   = _apply_network_noise(noisy_data, noise_config.get("network_noise_rate", 0))

    received_qubits = _build_circuits_from_qubit_data(noisy_data)
    bob_bases, measured_bits = bob.measure_qubits(received_qubits, noise_config=noise_config, bias=confirmed_bias)

    # Step 4: Trim to matching length
    min_len         = min(len(alice_bases), len(bob_bases))
    alice_bases_t   = alice_bases[:min_len]
    raw_bits_t      = raw_bits[:min_len]
    bob_bases_t     = bob_bases[:min_len]
    measured_bits_t = measured_bits[:min_len]

    # Step 5: Sifting
    sifted_alice = []
    sifted_bob   = []
    matches      = []
    for i in range(min_len):
        if alice_bases_t[i] == bob_bases_t[i]:
            sifted_alice.append(int(raw_bits_t[i]))
            sifted_bob.append(int(measured_bits_t[i]))
            matches.append(i)

    if not sifted_alice:
        recursive_session.plant_seed(seed_bits)
        return jsonify({"error": "Sifting yielded 0 bits. Try again or reduce packet loss."}), 400

    manual_noise_enabled = data.get('manual_noise_enabled', False)
    manual_noise_rate = float(data.get('manual_noise_rate', 0.0) or 0.0)

    if manual_noise_enabled and manual_noise_rate > 0:
        target_flips = max(1, int(len(sifted_bob) * manual_noise_rate))
        flip_indices = random.sample(range(len(sifted_bob)), min(target_flips, len(sifted_bob)))
        for i in flip_indices:
            sifted_bob[i] = 1 - sifted_bob[i]

    # Step 6: Full-key QBER (all sifted bits, not just a subsample)
    n_sifted        = len(sifted_alice)
    full_errors     = sum(1 for a, b in zip(sifted_alice, sifted_bob) if a != b)
    qber            = (full_errors / n_sifted * 100) if n_sifted > 0 else 0.0
    qber_decimal    = qber / 100.0
    qber_sn_decimal = float(noise_config.get("qber_sn", 0.0)) / 100.0

    # Eve interception estimate: p_hat = max(0, 4*(QBER - QBER_SN))
    p_hat = max(0.0, 4.0 * (qber_decimal - qber_sn_decimal))

    # Security math: r = 1 - 2*H2(QBER)
    security_math     = _verification_math_payload(qber)
    h2_qber           = security_math["h2_qber"]
    secret_key_rate_r = security_math["secret_key_rate_r"]
    secure            = secret_key_rate_r > 0.0

    # Basis alignment score
    basis_align     = _basis_alignment_score(list(alice_bases_t), list(bob_bases_t))
    sift_efficiency = round((n_sifted / min_len * 100), 1) if min_len > 0 else 0.0

    # Basis distribution
    total_bases = len(alice_bases)
    diag_count  = sum(alice_bases)
    basis_dist  = {
        "total":    total_bases,
        "diagonal": diag_count,
        "rect":     total_bases - diag_count,
        "pct_diag": round(diag_count / total_bases * 100, 1) if total_bases > 0 else 0,
    }

    # Step 7: Eve detection abort (BB84 security bound = 11%)
    QBER_THRESHOLD = 0.11
    eve_detected   = (qber_decimal > QBER_THRESHOLD)
    if eve_detected:
        # User requested: Block the chat entirely and force a fallback to standard BB84.
        # We wipe all keys from RAM (Alice, Bob, and the Recursive Session seed)
        recursive_session._purge()  # Securely zero out and delete the seed
        alice.shared_key = []
        bob.shared_key = []
        
        label = "INSECURE" if not secure else "marginal"
        return jsonify({
            "error": (
                f"\u26a0 EVE DETECTED \u2014 CHANNEL COMPROMISED!\n"
                f"QBER={qber:.1f}% exceeds absolute {QBER_THRESHOLD * 100:.0f}% threshold. "
                f"Est. interception p_hat={p_hat:.3f}. Secret key rate dropped to r={secret_key_rate_r:.4f} ({label}).\n\n"
                f"The exact sequence was aborted to stop key leakage. The Recursive BB84 channel is now **LOCKED**. "
                f"You must return to the Standard BB84 Quantum Lab and generate a fresh, untainted One-Time Pad to resume the secure chat."
            ),
            "abort_reason":    "qber_threshold_exceeded",
            "security_alert":  True,
            "qber":            round(qber, 2),
            "p_hat":           round(p_hat, 4),
            "h2_qber":         round(h2_qber, 6),
            "secret_key_rate": round(secret_key_rate_r, 6),
            "basis_alignment": round(basis_align, 4),
            "eve_active":      eve_active,
            "security_math":   security_math,
        }), 400

    # Step 8: Cascade error correction
    from cascade import run_cascade_with_trace
    try:
        cascade_res = run_cascade_with_trace(sifted_alice, sifted_bob, qber_decimal)
        corrected_bob_key = cascade_res.get("corrected_key", sifted_bob)
        cascade_stats     = cascade_res.get("stats", {})
        cascade_trace     = cascade_res.get("trace", {})
    except ValueError as e:
        # Cascade aborts if QBER > 11% (handled in Step 7, but just in case)
        recursive_session.plant_seed(seed_bits)
        return jsonify({"error": str(e)}), 400

    residual_errors = sum(1 for a, b in zip(sifted_alice, corrected_bob_key) if a != b)

    # Step 9: Privacy Amplification (Toeplitz)
    from privacy import amplify
    leaked_bits         = cascade_stats.get("parities_exchanged", 0)
    final_key, pa_stats = amplify(corrected_bob_key, leaked_bits, qber_decimal)
    if not final_key:
        final_key = corrected_bob_key

    key_str     = "".join(map(str, final_key))
    key_metrics = compute_all_key_metrics(final_key, length)

    if not key_str:
        recursive_session.plant_seed(seed_bits)
        return jsonify({"error": "Privacy amplification yielded zero bits. Retry with more qubits."}), 400

    # Step 10: Encrypt with PA-compressed K_n
    msg_hex, msg_bits, key_used, enc_hex, enc_bits_str = _xor_encrypt(message, key_str)

    # Step 11: Store K_n as new seed
    recursive_session.plant_seed(final_key)

    execution_ms = round((time.time() - start_time) * 1000, 2)

    # Step 12: Full security analysis bundle for dashboard / activity log
    security_analysis = {
        "qber_percent":          round(qber, 4),
        "qber_decimal":          round(qber_decimal, 6),
        "full_errors":           full_errors,
        "n_sifted":              n_sifted,
        "p_hat":                 round(p_hat, 6),
        "qber_sn":               round(qber_sn_decimal * 100, 4),
        "eve_active":            eve_active,
        "h2_qber":               round(h2_qber, 6),
        "secret_key_rate_r":     round(secret_key_rate_r, 6),
        "secure":                secure,
        "security_formula":      "r = 1 - 2*H2(QBER)",
        "basis_alignment_score": round(basis_align, 4),
        "sift_efficiency":       sift_efficiency,
        "cascade_errors_found":  cascade_stats.get("errors_found", 0),
        "cascade_rounds":        cascade_stats.get("rounds_run", 0),
        "cascade_parities":      cascade_stats.get("parities_exchanged", 0),
        "residual_errors":       residual_errors,
        "pa_input_length":       pa_stats.get("input_length", len(corrected_bob_key)),
        "pa_final_length":       pa_stats.get("final_length", len(final_key)),
        "pa_entropy_loss":       pa_stats.get("entropy_loss", 0),
        "pa_compression":        pa_stats.get("compression_ratio", 100.0),
        "pa_applied":            pa_stats.get("amplification_applied", False),
        "entropy":               key_metrics.get("entropy"),
        "correlation":           key_metrics.get("correlation"),
        "efficiency":            key_metrics.get("efficiency"),
    }

    # ── Store for comparative dashboard ──────────────────────────────────────
    global _last_recursive_analysis
    _last_recursive_analysis = {
        "qber":            round(qber, 4),
        "p_hat":           round(p_hat, 6),
        "sifted_len":      n_sifted,
        "raw_len":         length,
        "sift_efficiency": sift_efficiency,
        "basis_bias":      round(confirmed_bias * 100, 2),
        "basis_alignment": round(basis_align, 4),
        "cascade_errors":  cascade_stats.get("errors_found", 0),
        "cascade_rounds":  cascade_stats.get("rounds_run", 0),
        "cascade_parities":cascade_stats.get("parities_exchanged", 0),
        "pa_input":        pa_stats.get("input_length", len(corrected_bob_key)),
        "pa_final":        pa_stats.get("final_length", len(final_key)),
        "pa_compression":  pa_stats.get("compression_ratio", 100.0),
        "entropy":         key_metrics.get("entropy"),
        "correlation":     key_metrics.get("correlation"),
        "h2_qber":         round(h2_qber, 6),
        "secret_key_rate": round(secret_key_rate_r, 6),
        "round_num":       recursive_session.round_num,
        "protocol":        "recursive",
    }

    # Step 13: Store message in chat feed
    sender = data.get("sender", "alice")
    chat_entry = {
        "id":             str(uuid.uuid4()),
        "sender":         sender,
        "plaintext":      message,
        "encrypted_hex":  enc_hex,
        "msg_bits":       msg_bits if msg_bits else "",
        "key_used":       key_str if key_str else "",
        "encrypted_bits": enc_bits_str if enc_bits_str else "",
        "timestamp":      int(time.time()),
    }
    chat_messages.append(chat_entry)

    peer_ip = noise_config.get("connected_peer_ip", "")
    if peer_ip:
        try:
            import requests as req_lib
            # First, sync the final_key to Bob so he can decrypt this round's messages
            # For Recursive BB84 on different machines, Bob needs the same key
            key_for_peer = "".join(map(str, final_key))
            sync_res = req_lib.post(f"http://{peer_ip}:5000/api/qkd/sync_key", 
                                   json={"shared_key": key_for_peer}, timeout=3)
            print(f"[Recursive] Synced round key to peer {peer_ip}: {len(final_key)} bits")
            
            # Then send the encrypted message
            peer_entry = dict(chat_entry)
            peer_entry["plaintext"] = ""
            # Keep key_used so peer can decrypt with priority 1 decryption
            # peer_entry["key_used"] = ""  # REMOVED: Need this for decryption
            req_lib.post(f"http://{peer_ip}:5000/api/chat/receive", json=peer_entry, timeout=3)
        except Exception as e:
            print(f"[Recursive] Failed to sync to peer: {e}")
            pass

    return jsonify({
        "round_num":         recursive_session.round_num,
        "round_before":      round_num_before,
        "bias_used":         round(bias_used, 4),
        "confirmed_bias":    round(confirmed_bias, 4),
        "raw_bits":          list(raw_bits),
        "alice_bases":       list(alice_bases),
        "bob_bases":         bob_bases,
        "measured_bits":     measured_bits,
        "sifted_length":     n_sifted,
        "matches":           matches,
        "basis_dist":        basis_dist,
        "dropped":           dropped,
        "flips":             flips,
        "qber":              round(qber, 4),
        "errors":            full_errors,
        "sample_size":       n_sifted,
        "p_hat":             round(p_hat, 6),
        "h2_qber":           round(h2_qber, 6),
        "secret_key_rate":   round(secret_key_rate_r, 6),
        "basis_alignment":   round(basis_align, 4),
        "sift_efficiency":   sift_efficiency,
        "security_math":     security_math,
        "security_analysis": security_analysis,
        "cascade_stats":     cascade_stats,
        "cascade_trace":     cascade_trace,
        "residual_errors":   residual_errors,
        "pa_stats":          pa_stats,
        "final_key":         final_key,
        "final_key_length":  len(final_key),
        "key_metrics":       key_metrics,
        "message":           message,
        "encrypted_hex":     enc_hex,
        "msg_bits":          msg_bits,
        "encrypted_bits":    enc_bits_str,
        "execution_ms":      execution_ms,
    })

if __name__ == '__main__':

    print("Starting BB84 Quantum Server with Noise Simulation...")
    print(f"Noise Config: {noise_config}")
    app.run(host='0.0.0.0', port=5000, debug=True)
