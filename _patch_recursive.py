import sys

with open('app.py', 'r', encoding='utf-8') as f:
    lines = f.readlines()

# Find start of the recursive_send_message function (line 2120, 0-indexed = 2119)
start_idx = None
for i, line in enumerate(lines):
    if "@app.route('/api/recursive/send_message'" in line:
        start_idx = i
        break

if start_idx is None:
    print("ERROR: could not find route")
    sys.exit(1)

# Find the end: the next @app.route or if __name__ == '__main__':
end_idx = None
for i in range(start_idx + 3, len(lines)):
    stripped = lines[i].strip()
    if (stripped.startswith('@app.route') or
        stripped.startswith('if __name__') or
        stripped.startswith('# ──')):
        end_idx = i
        break

if end_idx is None:
    end_idx = len(lines)

print(f"Replacing lines {start_idx+1} to {end_idx} (0-indexed {start_idx} to {end_idx-1})")

NEW_FUNCTION = '''@app.route('/api/recursive/send_message', methods=['POST'])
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
    bob_bases, measured_bits = bob.measure_qubits(received_qubits, noise_config=noise_config)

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
    eve_detected   = (qber_decimal > QBER_THRESHOLD) or (p_hat >= 0.10)
    if eve_detected:
        recursive_session.plant_seed(seed_bits)
        label = "INSECURE" if not secure else "marginal"
        return jsonify({
            "error": (
                "Eve Detected! QBER=%.1f%% > %.0f%% threshold. "
                "Est. interception p_hat=%.3f. "
                "Secret key rate r=%.4f (%s). "
                "Message aborted. Old key restored." % (
                    qber, QBER_THRESHOLD * 100, p_hat, secret_key_rate_r, label)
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
    from cascade import cascade_correct
    corrected_bob_key, cascade_stats, cascade_trace = cascade_correct(
        sifted_alice, sifted_bob, qber_decimal
    )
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
            peer_entry = dict(chat_entry)
            peer_entry["plaintext"] = ""
            peer_entry["key_used"]  = ""
            req_lib.post(f"http://{peer_ip}:5000/api/chat/receive", json=peer_entry, timeout=3)
        except Exception:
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

'''

new_lines = lines[:start_idx] + [NEW_FUNCTION] + lines[end_idx:]

with open('app.py', 'w', encoding='utf-8') as f:
    f.writelines(new_lines)

print(f"Done. Replaced lines {start_idx+1}-{end_idx}. New file has {len(new_lines)} lines.")
