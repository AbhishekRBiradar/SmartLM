import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import {
  Activity,
  AlertTriangle,
  Package,
  RefreshCw,
  ShieldCheck,
  TrendingUp,
} from 'lucide-react'
import { getOutcomeScorecard } from '../api'
import { AnimatedNumber } from '../components/AnimatedNumber'
import type { ScorecardModule } from '../types'
import { Metric } from './Dashboard'

function evidenceBadgeClass(evidenceType: string): string {
  if (evidenceType === 'HISTORICAL_LABELED_OUTCOMES' || evidenceType === 'OBSERVED_HUB_GATES') {
    return 'good'
  }
  return 'age mid'
}

function evidenceLabel(evidenceType: string): string {
  switch (evidenceType) {
    case 'HISTORICAL_LABELED_OUTCOMES':
      return 'LABELED HOLDOUT OUTCOMES'
    case 'CONTROLLED_CV_BENCHMARK':
      return 'CONTROLLED PNG BENCHMARK + DOCK LOG'
    case 'OBSERVED_HUB_GATES':
      return 'OBSERVED DB & AUDIT GATES'
    case 'COUNTERFACTUAL_POLICY_REPLAY':
      return 'POLICY REPLAY VS BASELINE'
    default:
      return evidenceType
  }
}

export default function OutcomeScorecardPage() {
  const [mode, setMode] = useState<'hybrid' | 'rule'>('hybrid')
  const [selectedKey, setSelectedKey] = useState<string>('ALL')

  const scorecardQ = useQuery({
    queryKey: ['outcomeScorecard', mode],
    queryFn: () => getOutcomeScorecard(mode),
    staleTime: 15_000,
  })

  const data = scorecardQ.data
  const counts = data?.methodology.dataset_counts
  const modules = data?.modules ?? []
  const visibleModules =
    selectedKey === 'ALL' ? modules : modules.filter((m) => m.key === selectedKey)

  return (
    <div className="page">
      <div className="heading">
        <div>
          <small className="eyebrow">MILESTONE 1 · INTELLIGENCE OUTCOME EVALUATION</small>
          <h1>Outcome Scorecard</h1>
          <p>
            Quantitative comparison of SmartLM against conventional always-attempt-on-arrival
            dispatch across all six problem areas, calculated from stored outcomes, chronological
            holdouts, and controlled benchmarks.
          </p>
        </div>

        <div className="head-actions">
          <div className="pills">
            <button
              type="button"
              className={mode === 'hybrid' ? 'pill active' : 'pill'}
              onClick={() => setMode('hybrid')}
            >
              Hybrid (Rules + ML + Vision)
            </button>
            <button
              type="button"
              className={mode === 'rule' ? 'pill active' : 'pill'}
              onClick={() => setMode('rule')}
            >
              Rule-Only
            </button>
          </div>

          <button
            type="button"
            className="btn"
            onClick={() => scorecardQ.refetch()}
            disabled={scorecardQ.isFetching}
          >
            <RefreshCw size={14} /> Re-evaluate
          </button>

          <Link className="btn" to="/analytics">
            <Activity size={14} /> Analytics &amp; ML
          </Link>
        </div>
      </div>

      {scorecardQ.error && (
        <div className="error">{(scorecardQ.error as Error).message}</div>
      )}

      {data && (
        <>
          <div className="panel scorecard-honesty-banner">
            <div className="scorecard-honesty-grid">
              <div>
                <small className="eyebrow">BASELINE_DEFINITION</small>
                <p>{data.methodology.baseline_definition}</p>
              </div>
              <div>
                <small className="eyebrow">MEASUREMENT_DISCIPLINE</small>
                <p>{data.methodology.integrity_standard}</p>
              </div>
            </div>
          </div>

          <div className="metrics">
            <Metric
              label="Completed shipments"
              value={<AnimatedNumber value={counts?.historical_completed_shipments ?? 0} />}
              note={`${counts?.historical_holdout_shipments ?? 0} in 20% chronological holdout`}
              icon={Package}
              tone="teal"
            />
            <Metric
              label="Labeled attempts"
              value={<AnimatedNumber value={counts?.historical_attempts_total ?? 0} />}
              note="Stored DeliveryAttempt outcomes"
              icon={TrendingUp}
              tone="teal"
            />
            <Metric
              label="Active hub cohort"
              value={<AnimatedNumber value={counts?.active_hub_shipments ?? 0} />}
              note={`Business date ${data.business_date}`}
              icon={Activity}
              tone="amber"
            />
            <Metric
              label="Dock CV + Audit gates"
              value={
                <AnimatedNumber
                  value={(counts?.dock_cv_inspections ?? 0) + (counts?.audit_gate_events ?? 0)}
                />
              }
              note={`${counts?.dock_cv_inspections ?? 0} CV scans · ${counts?.audit_gate_events ?? 0} audit gate events`}
              icon={ShieldCheck}
              tone="amber"
            />
          </div>

          <div className="filter-bar">
            <div className="pills">
              <button
                type="button"
                className={selectedKey === 'ALL' ? 'pill active' : 'pill'}
                onClick={() => setSelectedKey('ALL')}
              >
                All 6 Areas
              </button>
              {modules.map((m) => (
                <button
                  key={m.key}
                  type="button"
                  className={selectedKey === m.key ? 'pill active' : 'pill'}
                  onClick={() => setSelectedKey(m.key)}
                >
                  {m.index}. {m.title}
                </button>
              ))}
            </div>
          </div>

          <div className="scorecard-summary-grid">
            {modules.map((m) => (
              <button
                key={m.key}
                type="button"
                className={`panel scorecard-tile${selectedKey === m.key ? ' active' : ''}`}
                onClick={() => setSelectedKey(selectedKey === m.key ? 'ALL' : m.key)}
              >
                <div className="scorecard-tile-top">
                  <span className="mono">{m.index}</span>
                  <span className={evidenceBadgeClass(m.evidence_type)}>
                    {evidenceLabel(m.evidence_type)}
                  </span>
                </div>
                <h3>{m.title}</h3>
                <small className="scorecard-question">{m.question}</small>
                <div className="scorecard-vs-box">
                  <div>
                    <span>Baseline</span>
                    <b className="mono">{m.headline_baseline_value}</b>
                  </div>
                  <div>
                    <span>SmartLM</span>
                    <b className="mono">{m.headline_smartlm_value}</b>
                  </div>
                </div>
                <p className="scorecard-delta">{m.headline_delta_note}</p>
              </button>
            ))}
          </div>

          <div className="scorecard-details-list">
            {visibleModules.map((m: ScorecardModule) => (
              <section key={m.key} className="panel scorecard-detail-card">
                <div className="scorecard-detail-head">
                  <div>
                    <small className="eyebrow">
                      AREA {m.index} · {evidenceLabel(m.evidence_type)} · SAMPLE n={m.sample_size}
                    </small>
                    <h2>{m.title}</h2>
                    <p>{m.question}</p>
                  </div>
                  <div className="scorecard-policy-tags">
                    <span className="mono-chip">Baseline: {m.baseline_label}</span>
                    <span className="mono-chip">SmartLM: {m.smartlm_label}</span>
                  </div>
                </div>

                <div className="tablebox scorecard-table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>MEASUREMENT</th>
                        <th>CONVENTIONAL BASELINE</th>
                        <th>SMARTLM INTELLIGENCE</th>
                        <th>SCOPE / DETAILS</th>
                      </tr>
                    </thead>
                    <tbody>
                      {m.comparison_rows.map((row) => (
                        <tr key={row.metric}>
                          <td>
                            <b>{row.metric}</b>
                          </td>
                          <td className="mono">{row.baseline}</td>
                          <td className="mono">{row.smartlm}</td>
                          <td>{row.detail}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {m.confusion_matrix && (
                  <div className="scorecard-cm-strip">
                    <div className="scorecard-cm-cell good">
                      <small>TRUE POSITIVE (TP)</small>
                      <b>{m.confusion_matrix.tp}</b>
                    </div>
                    <div className="scorecard-cm-cell age mid">
                      <small>FALSE POSITIVE (FP)</small>
                      <b>{m.confusion_matrix.fp}</b>
                    </div>
                    <div className="scorecard-cm-cell bad">
                      <small>FALSE NEGATIVE (FN)</small>
                      <b>{m.confusion_matrix.fn}</b>
                    </div>
                    <div className="scorecard-cm-cell good">
                      <small>TRUE NEGATIVE (TN)</small>
                      <b>{m.confusion_matrix.tn}</b>
                    </div>
                  </div>
                )}

                <div className="scorecard-limitation">
                  <AlertTriangle size={14} />
                  <span>{m.limitation_note}</span>
                </div>
              </section>
            ))}
          </div>
        </>
      )}

      {scorecardQ.isLoading && (
        <div className="empty">Evaluating all six intelligence areas from stored records…</div>
      )}
    </div>
  )
}
