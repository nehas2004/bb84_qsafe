import { useMemo, useState } from 'react';
import { Zap, Shield, Cpu, Gauge } from 'lucide-react';
import { PERFORMANCE_METRICS, PERFORMANCE_CATEGORIES } from '../../data/performanceMetrics';

type MetricCategory = keyof typeof PERFORMANCE_CATEGORIES;

export function PerformanceMetricsPanel() {
  const [activeCategory, setActiveCategory] = useState<MetricCategory>('coreDesign');

  const categories: { id: MetricCategory; label: string; icon: React.ReactNode; color: string }[] = [
    { id: 'coreDesign', label: 'Core Design', icon: <Cpu size={16} />, color: '#378ADD' },
    { id: 'efficiency', label: 'Efficiency', icon: <Zap size={16} />, color: '#1D9E75' },
    { id: 'security', label: 'Security', icon: <Shield size={16} />, color: '#D85A30' },
    { id: 'deployment', label: 'Deployment', icon: <Gauge size={16} />, color: '#BA7517' },
  ];

  const categoryMetrics = useMemo(() => {
    return PERFORMANCE_CATEGORIES[activeCategory];
  }, [activeCategory]);

  const metrics = useMemo(() => {
    return categoryMetrics.map((metric) => ({
      metric,
      values: PERFORMANCE_METRICS.map((proto) => ({
        protocol: proto.protocol,
        value: proto[metric as keyof typeof proto],
      })),
    }));
  }, [categoryMetrics]);

  return (
    <section style={{ display: 'grid', gap: 14 }}>

      {/* Disclaimer */}
      <div style={{ padding: '10px 16px', borderRadius: 8, background: 'rgba(245,158,11,0.08)', border: '1px solid rgba(245,158,11,0.3)', fontSize: 12, color: '#92400e' }}>
        ⚠ <strong>Theoretical Benchmarks:</strong> Values for published protocols (BB84, E91, B92, etc.) are derived from published literature.
        QSafe-specific values reflect the current software simulation implementation.
      </div>

      <div className="card">
        <div className="section-title">Performance & Capability Matrix</div>
        <p style={{ color: 'var(--text-secondary)', marginBottom: 14, fontSize: 13 }}>
          Comparison across core design, efficiency, security, and deployment dimensions. Click tabs to explore each category.
        </p>

        <div style={{ display: 'flex', gap: 8, marginBottom: 14, flexWrap: 'wrap' }}>
          {categories.map((cat) => (
            <button
              key={cat.id}
              onClick={() => setActiveCategory(cat.id)}
              className="btn"
              style={{
                padding: '8px 14px',
                display: 'flex',
                alignItems: 'center',
                gap: 6,
                background: activeCategory === cat.id ? cat.color : 'var(--bg-sidebar)',
                color: activeCategory === cat.id ? '#fff' : 'var(--text-secondary)',
                border: `1px solid ${activeCategory === cat.id ? cat.color : 'var(--border-light)'}`,
              }}
            >
              {cat.icon}
              {cat.label}
            </button>
          ))}
        </div>

        <div style={{ overflowX: 'auto' }}>
          <table style={{ width: '100%', borderCollapse: 'collapse', minWidth: 1100 }}>
            <thead>
              <tr style={{ textAlign: 'left', borderBottom: '2px solid var(--border-light)' }}>
                <th style={{ padding: '12px 8px', minWidth: 100, fontWeight: 600 }}>Metric</th>
                {PERFORMANCE_METRICS.map((proto) => (
                  <th
                    key={proto.protocol}
                    style={{
                      padding: '12px 8px',
                      minWidth: 110,
                      fontWeight: proto.protocol === 'QSafe (Your Protocol)' ? 700 : 600,
                      backgroundColor:
                        proto.protocol === 'QSafe (Your Protocol)' ? 'rgba(55,138,221,0.08)' : 'transparent',
                    }}
                  >
                    {proto.protocol === 'QSafe (Your Protocol)' ? '★ QSafe' : proto.protocol}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {metrics.map((row) => (
                <tr key={row.metric} style={{ borderBottom: '1px solid var(--border-light)' }}>
                  <td style={{ padding: '12px 8px', fontWeight: 600, fontSize: 13, verticalAlign: 'top' }}>
                    {row.metric}
                  </td>
                  {row.values.map((cell) => (
                    <td
                      key={cell.protocol}
                      style={{
                        padding: '12px 8px',
                        fontSize: 12,
                        backgroundColor:
                          cell.protocol === 'QSafe (Your Protocol)' ? 'rgba(55,138,221,0.06)' : 'transparent',
                        fontWeight: cell.protocol === 'QSafe (Your Protocol)' ? 600 : 400,
                        maxWidth: 110,
                        wordBreak: 'break-word',
                      }}
                    >
                      {String(cell.value)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card">
        <div className="section-title">Category Notes</div>
        <div style={{ padding: 14, backgroundColor: 'var(--bg-sidebar)', borderRadius: 6 }}>
          <p style={{ margin: 0, color: 'var(--text-secondary)', fontSize: 13 }}>
            {activeCategory === 'coreDesign' &&
              'Core design parameters determine the fundamental encoding approach: polarization vs. entanglement vs. continuous variables. QSafe uses standard polarization encoding (2 bases, 4 states) with a seed-derived dynamic basis bias layer.'}
            {activeCategory === 'efficiency' &&
              'Sifting efficiency is the primary differentiator. Standard BB84 retains ~50% of transmitted qubits; Recursive BB84 (QSafe) achieves ~80-90% via coordinated basis biasing from the shared seed key.'}
            {activeCategory === 'security' &&
              'Security bounds are determined by the QBER threshold (11% for standard BB84), eavesdropping detection speed, and resistance to Photon Number Splitting (PNS) and intercept-resend attacks.'}
            {activeCategory === 'deployment' &&
              'Deployment maturity ranges from research-grade (QSafe, SGS04) to field-deployed (BB84). QSafe is a software-only simulation; physical deployment would require quantum optics hardware.'}
          </p>
        </div>
      </div>

    </section>
  );
}
