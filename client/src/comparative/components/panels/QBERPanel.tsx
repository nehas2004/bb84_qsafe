import { useDashboard } from '../../context/DashboardContext';
import { GroupedAttackChart, QBERAttackChart, CorrectionDepthBars } from '../charts';
import type { AttackScenario } from '../../data/types';

const SCENARIOS: Array<{ key: AttackScenario; label: string; desc: string }> = [
  { key: 'no_attack', label: 'No attack', desc: 'Ideal channel — QBER ≈ 0%' },
  { key: 'intercept_resend', label: 'Intercept-Resend', desc: 'Eve measures every qubit — QBER ≈ 25%' },
  { key: 'eve_50', label: 'Eve 50% intercept', desc: 'Eve intercepts half — QBER ≈ 12.5%' },
];

export function QBERPanel() {
  const { state, dispatch } = useDashboard();

  return (
    <section style={{ display: 'grid', gap: 14 }}>

      {/* Disclaimer */}
      <div style={{ padding: '10px 16px', borderRadius: 8, background: 'rgba(245,158,11,0.08)', border: '1px solid rgba(245,158,11,0.3)', fontSize: 12, color: '#92400e' }}>
        ⚠ <strong>Theoretical Values:</strong> QBER figures for published protocols (E91, B92, BB84, SGS04) are sourced from the comparative study literature. QSafe values are from live simulation runs.
        QSafe abort threshold is QBER &gt; 11% (standard BB84 security bound).
      </div>

      <div className="card">
        <div className="section-title">QBER Under Attack Conditions</div>
        <p style={{ color: 'var(--text-secondary)', marginBottom: 10, fontSize: 13 }}>
          Grouped comparison: No Attack vs. Intercept-Resend vs. Eve 50% Intercept.
          An Intercept-Resend attack forces QBER → 25% because Eve guesses Alice's basis incorrectly ~50% of the time,
          collapsing the quantum state and introducing detectable errors.
        </p>
        <GroupedAttackChart />
      </div>

      <div className="card">
        <div className="section-title">Scenario Explorer</div>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginBottom: 6 }}>
          {SCENARIOS.map((s) => (
            <button
              key={s.key}
              className="btn"
              style={{
                padding: '8px 12px',
                background: state.attackScenario === s.key ? 'var(--accent-primary)' : 'var(--bg-sidebar)',
                color: state.attackScenario === s.key ? '#fff' : 'var(--text-secondary)',
              }}
              onClick={() => dispatch({ type: 'SET_ATTACK', payload: s.key })}
            >
              {s.label}
            </button>
          ))}
        </div>
        <p style={{ fontSize: 12, color: 'var(--text-muted)', marginBottom: 10 }}>
          {SCENARIOS.find(s => s.key === state.attackScenario)?.desc}
        </p>
        <QBERAttackChart scenario={state.attackScenario} />
      </div>

      <div className="card">
        <div className="section-title">Post-Processing Correction Depth</div>
        <p style={{ color: 'var(--text-secondary)', marginBottom: 12, fontSize: 13 }}>
          Qualitative comparison of error reconciliation pipeline depth. QSafe implements full Cascade reconciliation
          followed by Toeplitz Privacy Amplification — the most complete post-processing chain among compared protocols.
        </p>
        <CorrectionDepthBars />
      </div>

    </section>
  );
}
