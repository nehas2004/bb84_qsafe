import { Layers, ShieldCheck } from 'lucide-react';
import { useDashboard } from '../../context/DashboardContext';
import { QSAFE } from '../../data/qsafeMetrics';
import { ProtocolRadarChart } from '../charts';
import { CompareToggle, MetricCard } from '../ui';

export function OverviewPanel() {
  const { state } = useDashboard();

  return (
    <section style={{ display: 'grid', gap: 18 }}>

      {/* Theoretical Disclaimer */}
      <div style={{ padding: '10px 16px', borderRadius: 8, background: 'rgba(245,158,11,0.08)', border: '1px solid rgba(245,158,11,0.3)', fontSize: 12, color: '#92400e' }}>
        ⚠ <strong>Theoretical Benchmarks:</strong> Values on this tab are derived from published QKD literature for comparison purposes. For live simulation data, use the <em>Live Protocol Analysis</em> tab.
      </div>

      {/* Honest metric cards */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(180px,1fr))', gap: 12 }}>
        <MetricCard label="Pipeline Stages" value={QSAFE.pipeline_stages} sub="vs. 3–8 in paper protocols" icon={<Layers size={20} color="#BA7517" />} />
        <MetricCard label="QBER Threshold" value="11%" sub="Abort threshold (standard BB84)" icon={<ShieldCheck size={20} color="#1D9E75" />} />
        <MetricCard label="Sifting Efficiency" value="~80–90%" sub="Recursive BB84 (biased basis)" icon={<ShieldCheck size={20} color="#378ADD" />} />
        <MetricCard label="Standard BB84" value="~50%" sub="Sifting efficiency (fixed 50/50)" icon={<ShieldCheck size={20} color="#D85A30" />} />
      </div>

      {/* Radar Chart - research metrics only (no UX Depth) */}
      <div className="card">
        <div className="section-title">Protocol Capability Radar</div>
        <p style={{ color: 'var(--text-secondary)', marginBottom: 6, fontSize: 13 }}>
          Axes: Key Match Rate · Low QBER · Post-Processing Depth · Attack Detection · Throughput · Scalability.
          Scores are estimates based on published protocol descriptions — not empirical measurements.
        </p>
        <CompareToggle />
        <div style={{ marginTop: 12 }}>
          <ProtocolRadarChart visibleProtocols={state.visibleProtocols} />
        </div>
      </div>

    </section>
  );
}
