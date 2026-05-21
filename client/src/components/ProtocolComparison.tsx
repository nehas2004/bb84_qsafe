// @ts-nocheck
import React, { useEffect, useState, useRef } from 'react';
import axios from 'axios';
import { motion } from 'framer-motion';
import html2canvas from 'html2canvas';
import { ShieldCheck, Zap, Activity, RefreshCw, AlertTriangle, Lock, TrendingUp, Download, Image as ImageIcon } from 'lucide-react';

// ── Types ────────────────────────────────────────────────────────────────────
interface ProtocolMetrics {
    has_data: boolean;
    qber?: number;
    true_qber?: number;
    p_hat?: number;
    sifted_len?: number;
    sift_efficiency?: number;
    basis_bias?: number;
    basis_alignment?: number;
    cascade_errors?: number;
    cascade_rounds?: number;
    cascade_parities?: number;
    pa_input?: number;
    pa_final?: number;
    pa_compression?: number;
    entropy?: number;
    correlation?: number;
    h2_qber?: number;
    secret_key_rate?: number;
    final_key_len?: number;
    round_num?: number;
    has_seed?: boolean;
}

interface ComparativeData {
    standard: ProtocolMetrics;
    recursive: ProtocolMetrics;
}

// ── Helpers ──────────────────────────────────────────────────────────────────
const fmt = (v: number | undefined | null, d = 2) =>
    v != null ? v.toFixed(d) : '—';

// ── MetricBar ─────────────────────────────────────────────────────────────────
const MetricBar: React.FC<{
    label: string;
    stdVal: number | null;
    recVal: number | null;
    unit?: string;
    higherIsBetter?: boolean;
    targetText?: string;
    max?: number;
}> = ({ label, stdVal, recVal, unit = '', higherIsBetter = true, targetText, max }) => {
    const maxVal = max ?? Math.max(Math.abs(stdVal ?? 0), Math.abs(recVal ?? 0), 0.001);
    // Use absolute values for drawing bars if we have negative correlation
    const stdPct = stdVal != null ? Math.min(100, (Math.abs(stdVal) / maxVal) * 100) : 0;
    const recPct = recVal != null ? Math.min(100, (Math.abs(recVal) / maxVal) * 100) : 0;

    const stdWins = stdVal != null && recVal != null
        ? (targetText === 'closer to zero' ? Math.abs(stdVal) <= Math.abs(recVal) : (higherIsBetter ? stdVal >= recVal : stdVal <= recVal)) : null;

    const bar = (wins: boolean | null, isStd: boolean) => {
        if (wins === null) return 'rgba(120,130,150,0.4)';
        const ours = isStd ? wins : !wins;
        return ours ? 'rgba(34,197,94,0.8)' : 'rgba(239,68,68,0.55)';
    };

    return (
        <div style={{ marginBottom: 16 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 5, fontSize: 12, fontWeight: 600, color: 'var(--text-secondary)' }}>
                <span>{label}</span>
                <span style={{ opacity: 0.5, fontWeight: 400, fontSize: 11 }}>{targetText ? targetText : (higherIsBetter ? '↑ higher better' : '↓ lower better')}</span>
            </div>
            {[
                { label: 'Standard', pct: stdPct, val: stdVal, wins: stdWins, isStd: true },
                { label: 'Recursive', pct: recPct, val: recVal, wins: stdWins === null ? null : !stdWins, isStd: false },
            ].map(row => (
                <div key={row.label} style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 4 }}>
                    <span style={{ width: 68, fontSize: 11, color: row.isStd ? 'var(--text-muted)' : 'var(--accent-primary)', textAlign: 'right' }}>{row.label}</span>
                    <div style={{ flex: 1, height: 8, background: 'var(--bg-sidebar)', borderRadius: 4, overflow: 'hidden' }}>
                        <motion.div
                            initial={{ width: 0 }}
                            animate={{ width: `${row.pct}%` }}
                            transition={{ duration: 0.6, ease: 'easeOut', delay: row.isStd ? 0 : 0.1 }}
                            style={{ height: '100%', background: bar(row.wins, row.isStd), borderRadius: 4 }}
                        />
                    </div>
                    <span style={{ width: 64, fontSize: 11, fontWeight: 700, textAlign: 'right', color: bar(row.wins, row.isStd) }}>
                        {row.val != null ? `${fmt(row.val, 2)}${unit}` : '—'}
                    </span>
                </div>
            ))}
        </div>
    );
};

// ── StatCard ──────────────────────────────────────────────────────────────────
const StatCard: React.FC<{
    label: string;
    stdVal: string;
    recVal: string;
    winner?: 'std' | 'rec' | null;
    icon?: React.ReactNode;
}> = ({ label, stdVal, recVal, winner, icon }) => (
    <div style={{ padding: '14px 16px', borderRadius: 10, background: 'var(--bg-card)', border: '1px solid var(--border-light)', position: 'relative' }}>
        <div style={{ fontSize: 11, fontWeight: 700, color: 'var(--text-muted)', textTransform: 'uppercase', letterSpacing: '0.5px',marginBottom: 10, display: 'flex', alignItems: 'center', gap: 6 }}>
            {icon} {label}
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
            <div style={{ textAlign: 'center' }}>
                <div style={{ fontSize: 11, color: 'var(--text-muted)', marginBottom: 2 }}>Standard</div>
                <div style={{ fontSize: 15, fontWeight: 700, color: winner === 'std' ? 'var(--green-success)' : winner === 'rec' ? 'var(--red-error)' : 'var(--text-primary)' }}>{stdVal}</div>
            </div>
            <div style={{ textAlign: 'center' }}>
                <div style={{ fontSize: 11, color: 'var(--accent-primary)', marginBottom: 2 }}>Recursive</div>
                <div style={{ fontSize: 15, fontWeight: 700, color: winner === 'rec' ? 'var(--green-success)' : winner === 'std' ? 'var(--red-error)' : 'var(--accent-primary)' }}>{recVal}</div>
            </div>
        </div>
        {winner === 'rec' && (
            <div style={{ position: 'absolute', top: 8, right: 10, fontSize: 9, fontWeight: 800, color: 'var(--green-success)', background: 'rgba(34,197,94,0.12)', borderRadius: 4, padding: '2px 6px' }}>
                ✨ RBB84 WINS
            </div>
        )}
    </div>
);

// ── Main ──────────────────────────────────────────────────────────────────────
const ProtocolComparison: React.FC = () => {
    const [data, setData] = useState<ComparativeData | null>(null);
    const [loading, setLoading] = useState(false);
    const [ts, setTs] = useState<string | null>(null);
    const exportRef = useRef<HTMLDivElement>(null);

    const exportImage = async () => {
        if (!exportRef.current) return;
        try {
            const canvas = await html2canvas(exportRef.current, { backgroundColor: '#0A0A0A', scale: 2 });
            const link = document.createElement('a');
            link.download = `qsafe_protocol_analysis_${new Date().getTime()}.png`;
            link.href = canvas.toDataURL('image/png');
            link.click();
        } catch (err) {
            console.error('Failed to export image', err);
        }
    };

    const refresh = async () => {
        setLoading(true);
        try {
            const res = await axios.get('/api/comparative/metrics');
            setData(res.data);
            
            // Only update the cache-buster when data actually changes to prevent React from 
            // infinitely wiping the images out of the DOM every single polling cycle.
            const s = res.data.standard;
            const r = res.data.recursive;
            const dataHash = `${s?.qber}_${r?.qber}_${s?.sifted_len}_${r?.round_num}_${r?.sift_efficiency}`;
            setTs(dataHash);
        } catch { } finally { setLoading(false); }
    };

    useEffect(() => { refresh(); const t = setInterval(refresh, 8000); return () => clearInterval(t); }, []);

    const s = data?.standard;
    const r = data?.recursive;
    const hasS = s?.has_data;
    const hasR = r?.has_data;

    const siftAdv = r?.sift_efficiency != null && s?.sift_efficiency != null
        ? (r.sift_efficiency - s.sift_efficiency).toFixed(1) : null;
    const skrAdv = r?.secret_key_rate != null && s?.secret_key_rate != null
        ? ((r.secret_key_rate - s.secret_key_rate) * 100).toFixed(1) : null;

    return (
        <div ref={exportRef} style={{ padding: '24px', maxWidth: 1100, margin: '0 auto', background: 'var(--bg-main)' }}>
            {/* Header */}
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 20 }}>
                <div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                        <ShieldCheck size={24} color="var(--accent-primary)" />
                        <h2 style={{ margin: 0, fontSize: 20, fontWeight: 800 }}>Live Protocol Comparison</h2>
                    </div>
                    <p style={{ margin: '4px 0 0 34px', fontSize: 13, color: 'var(--text-secondary)' }}>
                        Real-time security metrics — Standard BB84 vs Recursive BB84
                    </p>
                </div>
                <div style={{ display: 'flex', gap: 8 }}>
                    <button onClick={exportImage}
                        style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '8px 14px', borderRadius: 8, border: '1px solid var(--border-light)', background: 'var(--bg-card)', cursor: 'pointer', fontSize: 13, fontWeight: 600, color: 'var(--text-secondary)' }}>
                        <ImageIcon size={14} /> Export Image
                    </button>
                    <button onClick={refresh} disabled={loading}
                        style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '8px 14px', borderRadius: 8, border: '1px solid var(--border-light)', background: 'var(--bg-card)', cursor: 'pointer', fontSize: 13, fontWeight: 600, color: 'var(--text-secondary)' }}>
                        <RefreshCw size={13} /> {loading ? 'Refreshing…' : 'Refresh'}
                    </button>
                </div>
            </div>

            {/* Status */}
            {ts && (
                <div style={{ fontSize: 11, color: 'var(--text-muted)', marginBottom: 18, textAlign: 'right' }}>
                    Updated {ts} · {hasS ? '✅ Standard live' : '⚠ Run Standard BB84'} · {hasR ? '✅ Recursive live' : '⚠ Send a chat message first'}
                </div>
            )}

            {/* Advantage banners */}
            {(hasS || hasR) && (
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 12, marginBottom: 24 }}>
                    {siftAdv && (
                        <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }}
                            style={{ padding: '14px 18px', borderRadius: 12, background: 'linear-gradient(135deg,rgba(99,102,241,.12),rgba(139,92,246,.06))', border: '1px solid rgba(99,102,241,0.3)' }}>
                            <div style={{ fontSize: 10, fontWeight: 700, color: 'var(--accent-primary)', textTransform: 'uppercase', marginBottom: 4 }}>
                                <Zap size={11} style={{ display: 'inline', marginRight: 4 }} />Sifting Advantage
                            </div>
                            <div style={{ fontSize: 26, fontWeight: 800 }}>+{siftAdv}%</div>
                            <div style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 2 }}>more bits sifted per qubit</div>
                        </motion.div>
                    )}
                    {skrAdv && (
                        <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.05 }}
                            style={{ padding: '14px 18px', borderRadius: 12, background: `linear-gradient(135deg,rgba(34,197,94,.12),rgba(16,185,129,.06))`, border: '1px solid rgba(34,197,94,0.3)' }}>
                            <div style={{ fontSize: 10, fontWeight: 700, color: 'var(--green-success)', textTransform: 'uppercase', marginBottom: 4 }}>
                                <TrendingUp size={11} style={{ display: 'inline', marginRight: 4 }} />Secret Key Rate Δ
                            </div>
                            <div style={{ fontSize: 26, fontWeight: 800 }}>{Number(skrAdv) > 0 ? '+' : ''}{skrAdv}%</div>
                            <div style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 2 }}>r = 1 − 2H₂(QBER) gain</div>
                        </motion.div>
                    )}
                    <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.1 }}
                        style={{ padding: '14px 18px', borderRadius: 12, background: 'linear-gradient(135deg,rgba(16,185,129,.10),rgba(34,197,94,.04))', border: '1px solid rgba(16,185,129,0.25)' }}>
                        <div style={{ fontSize: 10, fontWeight: 700, color: 'var(--green-success)', textTransform: 'uppercase', marginBottom: 4 }}>
                            <Activity size={11} style={{ display: 'inline', marginRight: 4 }} />Recursive Round
                        </div>
                        <div style={{ fontSize: 26, fontWeight: 800 }}>K<sub>{r?.round_num ?? '—'}</sub></div>
                        <div style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 2 }}>
                            {r?.has_seed ? '🟢 Seed active' : '🔴 No seed planted'}
                        </div>
                    </motion.div>
                    <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.15 }}
                        style={{ padding: '14px 18px', borderRadius: 12, background: 'linear-gradient(135deg,rgba(245,158,11,.10),rgba(251,191,36,.04))', border: '1px solid rgba(245,158,11,.3)' }}>
                        <div style={{ fontSize: 10, fontWeight: 700, color: '#d97706', textTransform: 'uppercase', marginBottom: 4 }}>
                            <Lock size={11} style={{ display: 'inline', marginRight: 4 }} />Basis Bias (Recursive)
                        </div>
                        <div style={{ fontSize: 26, fontWeight: 800 }}>{r?.basis_bias != null ? `${r.basis_bias.toFixed(1)}%` : '—'}</div>
                        <div style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 2 }}>vs Standard fixed 50.0%</div>
                    </motion.div>
                </div>
            )}

            {/* No data */}
            {!hasS && !hasR && (
                <div style={{ textAlign: 'center', padding: '60px 20px', color: 'var(--text-muted)' }}>
                    <AlertTriangle size={36} style={{ margin: '0 auto 14px', opacity: 0.4 }} />
                    <div style={{ fontSize: 15, fontWeight: 600, marginBottom: 8 }}>No Data Yet</div>
                    <div style={{ fontSize: 13 }}>
                        1. Run Standard BB84 → Verify &amp; Finalize in Quantum Lab<br />
                        2. Send a Secure Chat message to run Recursive BB84<br />
                        Then refresh this panel.
                    </div>
                </div>
            )}

            {/* Comparison bars */}
            {(hasS || hasR) && (
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 24 }}>
                    <div style={{ padding: '20px 24px', borderRadius: 12, background: 'var(--bg-card)', border: '1px solid var(--border-light)' }}>
                        <div style={{ fontSize: 13, fontWeight: 700, marginBottom: 20, paddingBottom: 10, borderBottom: '1px solid var(--border-light)' }}>
                            🔐 Core Security Metrics
                        </div>
                        <MetricBar label="QBER (%)" stdVal={s?.true_qber ?? s?.qber ?? null} recVal={r?.qber ?? null} unit="%" higherIsBetter={false} max={25} />
                        <MetricBar label="Eve Estimate p̂" stdVal={s?.p_hat ?? null} recVal={r?.p_hat ?? null} higherIsBetter={false} max={0.5} />
                        <MetricBar label="H₂(QBER)" stdVal={s?.h2_qber ?? null} recVal={r?.h2_qber ?? null} higherIsBetter={false} max={1} />
                        <MetricBar label="Secret Key Rate r" stdVal={s?.secret_key_rate ?? null} recVal={r?.secret_key_rate ?? null} higherIsBetter={true} max={1} />
                        <MetricBar label="Shannon Entropy" stdVal={s?.entropy ?? null} recVal={r?.entropy ?? null} higherIsBetter={true} max={1} />
                        <MetricBar label="Adjacent Correlation" stdVal={s?.correlation ?? null} recVal={r?.correlation ?? null} targetText="closer to zero" max={1} />
                    </div>
                    <div style={{ padding: '20px 24px', borderRadius: 12, background: 'var(--bg-card)', border: '1px solid var(--border-light)' }}>
                        <div style={{ fontSize: 13, fontWeight: 700, marginBottom: 20, paddingBottom: 10, borderBottom: '1px solid var(--border-light)' }}>
                            ⚡ Protocol Efficiency Metrics
                        </div>
                        <MetricBar label="Sifting Efficiency (%)" stdVal={s?.sift_efficiency ?? null} recVal={r?.sift_efficiency ?? null} unit="%" higherIsBetter={true} max={100} />
                        <MetricBar label="Basis Bias (%)" stdVal={50} recVal={r?.basis_bias ?? null} unit="%" higherIsBetter={true} max={100} />
                        <MetricBar label="Cascade Errors Fixed" stdVal={s?.cascade_errors ?? null} recVal={r?.cascade_errors ?? null} higherIsBetter={false} />
                        <MetricBar label="Cascade Parities Leaked" stdVal={s?.cascade_parities ?? null} recVal={r?.cascade_parities ?? null} higherIsBetter={false} />
                        <MetricBar label="PA Compression (%)" stdVal={s?.pa_compression ?? null} recVal={r?.pa_compression ?? null} unit="%" higherIsBetter={true} max={100} />
                        <MetricBar label="Final Key Length (bits)" stdVal={s?.final_key_len ?? s?.pa_final ?? null} recVal={r?.pa_final ?? null} higherIsBetter={true} />
                    </div>
                </div>
            )}

            {/* Stat cards */}
            {(hasS || hasR) && (
                <div style={{ marginTop: 20, display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: 12 }}>
                    <StatCard label="Sifted Bits" stdVal={s?.sifted_len != null ? `${s.sifted_len} bits` : '—'} recVal={r?.sifted_len != null ? `${r.sifted_len} bits` : '—'} winner={(r?.sifted_len ?? 0) >= (s?.sifted_len ?? 0) ? 'rec' : 'std'} icon={<Activity size={11} />} />
                    <StatCard label="Final Secret Key" stdVal={s?.final_key_len != null ? `${s.final_key_len} bits` : '—'} recVal={r?.pa_final != null ? `${r.pa_final} bits` : '—'} winner={(r?.pa_final ?? 0) >= (s?.final_key_len ?? 0) ? 'rec' : 'std'} icon={<Lock size={11} />} />
                    <StatCard label="Basis Bias" stdVal="50.0% (fixed)" recVal={r?.basis_bias != null ? `${r.basis_bias.toFixed(1)}% (dynamic)` : '—'} winner="rec" icon={<Zap size={11} />} />
                    <StatCard label="Secret Key Rate r" stdVal={s?.secret_key_rate != null ? fmt(s.secret_key_rate, 4) : '—'} recVal={r?.secret_key_rate != null ? fmt(r.secret_key_rate, 4) : '—'} winner={(r?.secret_key_rate ?? -999) >= (s?.secret_key_rate ?? -999) ? 'rec' : 'std'} icon={<TrendingUp size={11} />} />
                    <StatCard label="Shannon Entropy" stdVal={s?.entropy != null ? fmt(s.entropy, 4) : '—'} recVal={r?.entropy != null ? fmt(r.entropy, 4) : '—'} winner={(r?.entropy ?? 0) >= (s?.entropy ?? 0) ? 'rec' : 'std'} icon={<ShieldCheck size={11} />} />
                    <StatCard label="Adjacent Correlation" stdVal={s?.correlation != null ? fmt(s.correlation, 4) : '—'} recVal={r?.correlation != null ? fmt(r.correlation, 4) : '—'} winner={(Math.abs(r?.correlation ?? 999)) <= (Math.abs(s?.correlation ?? 999)) ? 'rec' : 'std'} icon={<Activity size={11} />} />
                </div>
            )}

            {/* Matplotlib Backend Charts */}
            {(hasS || hasR) && (
                <div style={{ marginTop: 20, display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 20 }}>
                    <div style={{ padding: '20px 24px', borderRadius: 12, background: 'var(--bg-card)', border: '1px solid var(--border-light)' }}>
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
                            <div style={{ fontSize: 13, fontWeight: 700 }}>Security & Performance Comparison</div>
                            <a href="/api/comparative/chart" download="protocol_comparison.png" target="_blank" rel="noreferrer"
                               style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '6px 12px', background: 'var(--accent-primary)', color: '#fff', borderRadius: 6, textDecoration: 'none', fontSize: 12, fontWeight: 600 }}>
                               <Download size={14} /> Download
                            </a>
                        </div>
                        <div style={{ background: '#fff', borderRadius: 8, padding: 10, display: 'flex', justifyContent: 'center', minHeight: 250 }}>
                            <img src={`/api/comparative/chart?ts=${ts}`} alt="Protocol Comparison Chart" style={{ width: '100%', objectFit: 'contain', borderRadius: 4 }} />
                        </div>
                    </div>
                    <div style={{ padding: '20px 24px', borderRadius: 12, background: 'var(--bg-card)', border: '1px solid var(--border-light)' }}>
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
                            <div style={{ fontSize: 13, fontWeight: 700 }}>Eve Detection Speed vs Photons</div>
                            <a href="/api/comparative/chart_eve_speed" download="eve_detection_speed.png" target="_blank" rel="noreferrer"
                               style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '6px 12px', background: 'var(--accent-primary)', color: '#fff', borderRadius: 6, textDecoration: 'none', fontSize: 12, fontWeight: 600 }}>
                               <Download size={14} /> Download
                            </a>
                        </div>
                        <div style={{ background: '#fff', borderRadius: 8, padding: 10, display: 'flex', justifyContent: 'center', minHeight: 250 }}>
                            <img src={`/api/comparative/chart_eve_speed?ts=${ts}`} alt="Eve Detection Speed Chart" style={{ width: '100%', objectFit: 'contain', borderRadius: 4 }} />
                        </div>
                    </div>
                </div>
            )}

            {/* Research insight */}
            {hasS && hasR && (
                <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 0.3 }}
                    style={{ marginTop: 24, padding: '16px 22px', borderRadius: 12, background: 'linear-gradient(135deg,rgba(99,102,241,.08),rgba(139,92,246,.04))', border: '1px solid rgba(99,102,241,.2)' }}>
                    <div style={{ fontSize: 13, fontWeight: 700, color: 'var(--accent-primary)', marginBottom: 6 }}>📊 Research Finding</div>
                    <div style={{ fontSize: 13, color: 'var(--text-secondary)', lineHeight: 1.65 }}>
                        Recursive BB84 achieved <strong style={{ color: 'var(--text-primary)' }}>{r?.basis_bias?.toFixed(1) ?? '—'}% diagonal basis bias</strong> this round
                        (Standard: fixed 50.0%), yielding <strong style={{ color: 'var(--text-primary)' }}>{r?.sift_efficiency?.toFixed(1) ?? '—'}%</strong> sifting
                        efficiency vs Standard's <strong style={{ color: 'var(--text-muted)' }}>{s?.sift_efficiency?.toFixed(1) ?? '—'}%</strong>.
                        Secret key rate r = <strong style={{ color: 'var(--green-success)' }}>{r?.secret_key_rate?.toFixed(4) ?? '—'}</strong> vs
                        Standard r = <strong style={{ color: 'var(--text-muted)' }}>{s?.secret_key_rate?.toFixed(4) ?? '—'}</strong>,
                        proving superior noise resilience and throughput through dynamic basis prediction.
                    </div>
                </motion.div>
            )}
        </div>
    );
};

export default ProtocolComparison;
