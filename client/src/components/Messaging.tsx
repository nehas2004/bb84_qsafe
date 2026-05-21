// @ts-nocheck
import React, { useState, useEffect } from 'react';
import { useProject } from '../context/ProjectContext';
import axios from 'axios';
import { Send, Lock, Unlock, Key, AlertTriangle, RefreshCw } from 'lucide-react';

// OTP usage info returned by the backend
interface OtpStatus {
    totalBits: number;
    usedBits: number;
    remainingBits: number;
}

const Messaging: React.FC = () => {
    const { sharedKey, addLog, role, peerIP } = useProject();
    const [message, setMessage]     = useState('');
    const [encrypted, setEncrypted] = useState<string>('');
    const [decrypted, setDecrypted] = useState<string>('');
    const [keyOffset, setKeyOffset] = useState<number | null>(null);
    const [bitsConsumed, setBitsConsumed] = useState<number | null>(null);
    const [otpStatus, setOtpStatus] = useState<OtpStatus | null>(null);
    const [isPolling, setIsPolling] = useState(false);
    const [error, setError]         = useState<string>('');

    // Derive OTP progress from sharedKey length on mount / key change
    useEffect(() => {
        if (sharedKey.length > 0) {
            setOtpStatus(prev => ({
                totalBits:     sharedKey.length,
                usedBits:      prev?.usedBits ?? 0,
                remainingBits: sharedKey.length - (prev?.usedBits ?? 0),
            }));
        }
    }, [sharedKey]);

    // ── Alice: Encrypt & Send ────────────────────────────────────────────────
    const handleSend = async () => {
        if (!message) return;
        setError('');
        try {
            // Backend owns the key; only send message + sender role
            const encRes = await axios.post('/api/encrypt_message', {
                message,
                sender: role,
            });

            const {
                encrypted_hex,
                msg_bits,
                encrypted_bits,
                key_offset,
                bits_consumed,
                bits_remaining,
                otp_total_bits,
            } = encRes.data;

            setEncrypted(encrypted_hex);
            setKeyOffset(key_offset);
            setBitsConsumed(bits_consumed);
            setOtpStatus({
                totalBits:     otp_total_bits,
                usedBits:      otp_total_bits - bits_remaining,
                remainingBits: bits_remaining,
            });

            addLog('info',
                `[Standard BB84 OTP] Encrypted message ` +
                `(key bits ${key_offset}–${key_offset + bits_consumed - 1}, ` +
                `${bits_remaining} bits remaining).`
            );
            addLog('info', `Ciphertext: ${encrypted_hex.substring(0, 16)}…`);
            setMessage('');
        } catch (err: any) {
            const msg = err.response?.data?.error || err.message;
            setError(msg);
            addLog('error', msg);
        }
    };

    // ── Bob: Fetch & Decrypt ─────────────────────────────────────────────────
    const handleReceive = async () => {
        setIsPolling(true);
        setError('');
        try {
            // Step 1: fetch the latest ciphertext + metadata (key_offset, bits_consumed)
            let msgs: any[] = [];

            if (peerIP) {
                const fetchRes = await axios.post('/api/fetch_message_from_peer', { peer_ip: peerIP });
                msgs = fetchRes.data.messages || [];
            } else {
                // Local demo: both Alice and Bob share the same backend
                const getRes = await axios.get('/api/get_message');
                msgs = getRes.data.messages || [];
            }

            if (msgs.length === 0) {
                addLog('warning', 'No messages found in outbox.');
                setIsPolling(false);
                return;
            }

            // Pick most recent message entry (may be full object or plain hex string)
            const latest = msgs[msgs.length - 1];
            const enc_hex      = typeof latest === 'string' ? latest : latest.encrypted_hex;
            const key_off      = typeof latest === 'object' ? latest.key_offset    : null;
            const bits_cons    = typeof latest === 'object' ? latest.bits_consumed : null;

            setEncrypted(enc_hex);
            addLog('info', `Fetched ciphertext: ${enc_hex.substring(0, 16)}…`);

            // Step 2: decrypt — backend reconstructs the exact OTP slice from offset
            const decRes = await axios.post('/api/decrypt_message', {
                encrypted_hex: enc_hex,
                key_offset:    key_off,
                bits_consumed: bits_cons,
            });

            setDecrypted(decRes.data.decrypted_message);
            addLog('success', 'Message received and decrypted using quantum OTP key!');
        } catch (err: any) {
            const msg = err.response?.data?.error || err.message;
            setError(msg);
            addLog('error', msg);
        }
        setIsPolling(false);
    };

    if (sharedKey.length === 0) return null;

    // OTP progress bar
    const pctUsed = otpStatus
        ? Math.min(100, Math.round((otpStatus.usedBits / otpStatus.totalBits) * 100))
        : 0;
    const exhausted = otpStatus ? otpStatus.remainingBits <= 0 : false;
    const progressColor = pctUsed > 80 ? '#ef4444' : pctUsed > 50 ? '#f59e0b' : '#10b981';

    return (
        <div className="card" style={{ borderLeft: '4px solid #9c27b0' }}>
            <div className="section-title" style={{ color: '#e1bee7' }}>
                <Lock /> Secure Messaging Channel
                <span style={{ fontSize: 12, fontWeight: 400, marginLeft: 8, color: 'rgba(225,190,231,0.55)' }}>
                    Standard BB84 · True OTP
                </span>
            </div>

            {/* OTP Key Usage Meter */}
            {otpStatus && (
                <div style={{
                    marginBottom: 20,
                    padding: '12px 16px',
                    borderRadius: 10,
                    background: 'rgba(255,255,255,0.04)',
                    border: '1px solid rgba(156,39,176,0.3)',
                }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
                        <Key size={14} color="#c084fc" />
                        <span style={{ fontSize: 12, fontWeight: 600, color: '#c084fc', textTransform: 'uppercase', letterSpacing: '0.5px' }}>
                            OTP Key Usage
                        </span>
                        <span style={{ marginLeft: 'auto', fontSize: 12, color: 'rgba(255,255,255,0.5)', fontFamily: 'monospace' }}>
                            {otpStatus.usedBits} / {otpStatus.totalBits} bits used
                        </span>
                    </div>
                    {/* Progress bar */}
                    <div style={{ height: 6, borderRadius: 3, background: 'rgba(255,255,255,0.08)', overflow: 'hidden' }}>
                        <div style={{
                            height: '100%',
                            width: `${pctUsed}%`,
                            background: progressColor,
                            borderRadius: 3,
                            transition: 'width 0.4s ease',
                        }} />
                    </div>
                    <div style={{ marginTop: 6, fontSize: 11, color: 'rgba(255,255,255,0.4)' }}>
                        {otpStatus.remainingBits} bits remaining ·{' '}
                        {exhausted
                            ? '⚠ Key exhausted — run a new BB84 exchange'
                            : `~${Math.floor(otpStatus.remainingBits / 8)} characters remaining`}
                    </div>
                </div>
            )}

            {/* Error Banner */}
            {error && (
                <div style={{
                    marginBottom: 16,
                    padding: '10px 14px',
                    borderRadius: 8,
                    background: 'rgba(239,68,68,0.12)',
                    border: '1px solid rgba(239,68,68,0.4)',
                    display: 'flex',
                    alignItems: 'center',
                    gap: 8,
                    fontSize: 13,
                    color: '#fca5a5',
                }}>
                    <AlertTriangle size={14} />
                    {error}
                </div>
            )}

            {role === 'alice' ? (
                <>
                    <div className="input-group">
                        <textarea
                            rows={3}
                            placeholder={
                                exhausted
                                    ? 'Key exhausted — run a new BB84 exchange first…'
                                    : 'Enter secret message to send to Bob…'
                            }
                            value={message}
                            onChange={(e) => setMessage(e.target.value)}
                            disabled={exhausted}
                            style={exhausted ? { opacity: 0.5, cursor: 'not-allowed' } : {}}
                        />
                    </div>

                    {/* Bits preview */}
                    {message && otpStatus && (
                        <div style={{ marginBottom: 12, fontSize: 12, color: 'rgba(255,255,255,0.4)', fontFamily: 'monospace' }}>
                            This message needs {message.length * 8} key bits ·{' '}
                            {(otpStatus.remainingBits >= message.length * 8)
                                ? <span style={{ color: '#10b981' }}>✓ sufficient</span>
                                : <span style={{ color: '#ef4444' }}>✗ insufficient ({otpStatus.remainingBits} available)</span>
                            }
                        </div>
                    )}

                    <button
                        className="btn btn-primary"
                        onClick={handleSend}
                        disabled={exhausted || !message.trim()}
                        style={{ width: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 8 }}
                    >
                        <Send size={16} /> Encrypt &amp; Send (OTP)
                    </button>
                </>
            ) : (
                <>
                    <button
                        className="btn btn-primary"
                        onClick={handleReceive}
                        style={{ width: '100%', backgroundColor: '#4caf50', display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 8 }}
                        disabled={isPolling}
                    >
                        {isPolling
                            ? <><RefreshCw size={16} className="animate-spin" /> Fetching…</>
                            : <><Unlock size={16} /> Check for New Messages</>
                        }
                    </button>
                </>
            )}

            {/* Ciphertext display */}
            {encrypted && (
                <div style={{ marginTop: 20, padding: '15px', background: 'rgba(0,0,0,0.3)', borderRadius: 10 }}>
                    <div style={{ color: '#aaa', fontSize: 12, marginBottom: 5 }}>
                        Ciphertext (Quantum-Encrypted Hex)
                        {keyOffset !== null && (
                            <span style={{ marginLeft: 8, fontFamily: 'monospace', color: '#7c3aed' }}>
                                · OTP offset: {keyOffset}
                            </span>
                        )}
                    </div>
                    <div style={{ wordBreak: 'break-all', fontFamily: 'monospace', color: '#ff5252', fontSize: 13 }}>
                        {encrypted}
                    </div>
                </div>
            )}

            {/* Decrypted display (Bob only) */}
            {decrypted && role === 'bob' && (
                <div style={{ marginTop: 10, padding: '15px', background: 'rgba(76,175,80,0.1)', borderRadius: 10 }}>
                    <div style={{ color: '#aaa', fontSize: 12, marginBottom: 5 }}>Decrypted Original Message</div>
                    <div style={{ color: '#81c784', fontWeight: 'bold' }}>
                        {decrypted}
                    </div>
                </div>
            )}
        </div>
    );
};

export default Messaging;
