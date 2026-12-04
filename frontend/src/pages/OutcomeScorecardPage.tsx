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
import { getValidationReport } from '../api'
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
      return 'CONTROLLED BENCHMARK + DOCK LOG'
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
  const [source, setSource] = useState<'all' | 'external' | 'synthetic'>('all')
  const [selectedKey, setSelectedKey] = useState<string>('ALL')
  const [showDiagnostics, setShowDiagnostics] = useState(true)

  const reportQ = useQuery({
    queryKey: ['validationReport', mode, source],
    queryFn: () => getValidationReport(mode, source),
    staleTime: 15_000,
  })

  const report = reportQ.data
  const data = report?.workstream_d_scorecard
  const counts = data?.methodology.dataset_counts
  const modules = data?.modules ?? []
  const visibleModules =
    selectedKey === 'ALL' ? modules : modules.filter((m) => m.key === selectedKey)

  const wsA = report?.workstream_a_schema_audit
  const wsB = report?.workstream_b_rto_validation
  const wsC = report?.workstream_c_damage_validation

  return (
    <div className="page">
      <div className="heading">
        <div>
          <small className="eyebrow">MILESTONES 1 &amp; 5 · INTELLIGENCE OUTCOME &amp; REAL-DATA VALIDATION</small>
          <h1>Outcome Scorecard</h1>
          <p>
            Quantitative comparison of SmartLM against conventional always-attempt-on-arrival
            dispatch across all six problem areas, scoped cleanly between synthetic and external
            carrier cohorts.
          </p>
        </div>

        <div className="head-actions">
          <div className="pills">
            <button
              type="button"
              className={source === 'all' ? 'pill active' : 'pill'}
              onClick={() => setSource('all')}
            >
              All Data
            </button>
            <button
              type="button"
              className={source === 'external' ? 'pill active' : 'pill'}
              onClick={() => setSource('external')}
            >
              Imported Carrier Only
            </button>
            <button
              type="button"
              className={source === 'synthetic' ? 'pill active' : 'pill'}
              onClick={() => setSource('synthetic')}
            >
              Synthetic Demo
            </button>
          </div>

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
            onClick={() => reportQ.refetch()}
            disabled={reportQ.isFetching}
          >
            <RefreshCw size={14} /> Re-evaluate
          </button>

          <Link className="btn" to="/analytics">
            <Activity size={14} /> Analytics &amp; ML
          </Link>
        </div>
      </div>

      {reportQ.error && (
        <div className="error">{(reportQ.error as Error).message}</div>
      )}

      {data && report && (
        <>
          <div className="panel scorecard-honesty-banner">
            <div className="scorecard-honesty-grid">
              <div>
                <small className="eyebrow">BASELINE_DEFINITION</small>
                <p>{data.methodology.baseline_definition}</p>
              </div>
              <div>
                <small className="eyebrow">MEASUREMENT_DISCIPLINE · COHORT: {source.toUpperCase()}</small>
                <p>{data.methodology.integrity_standard}</p>
              </div>
            </div>
          </div>

          <div className="metrics">
            <Metric
              label="Completed shipments"
              value={<AnimatedNumber value={counts?.historical_completed_shipments ?? 0} />}
              note={`${counts?.historical_holdout_shipments ?? 0} in holdout (${source})`}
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
              note={`${counts?.dock_cv_inspections ?? 0} CV scans (${wsC?.live_dock_summary.verified_count ?? 0} verified)`}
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
            <button
              type="button"
              className={showDiagnostics ? 'pill active' : 'pill'}
              onClick={() => setShowDiagnostics((v) => !v)}
            >
              Workstreams A–C Audit
            </button>
          </div>

          {showDiagnostics && wsA && wsB && wsC && (
            <div className="scorecard-details-list" style={{ marginBottom: 18 }}>
              <section className="panel scorecard-detail-card">
                <div className="scorecard-detail-head">
                  <div>
                    <small className="eyebrow">WORKSTREAM A · SCHEMA COMPLETENESS &amp; DATA QUALITY ({wsA.total_shipments} SHIPMENTS)</small>
                    <h2>Carrier Field Coverage &amp; Inconsistencies</h2>
                  </div>
                  <div className="inline-controls">
                    {Object.entries(wsA.source_breakdown).map(([srcKey, cnt]) => (
                      <span key={srcKey} className="mono-chip">
                        {srcKey}: {cnt}
                      </span>
                    ))}
                  </div>
                </div>

                <div className="tablebox scorecard-table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>CRITICAL FIELD</th>
                        <th>PRESENT / TOTAL</th>
                        <th>COVERAGE %</th>
                        <th>DATA CONSISTENCY CHECKS</th>
                      </tr>
                    </thead>
                    <tbody>
                      {wsA.field_coverage.map((fc, idx) => {
                        const incEntries = Object.entries(wsA.inconsistencies)
                        const inc = incEntries[idx]
                        return (
                          <tr key={fc.field}>
                            <td className="mono">{fc.field}</td>
                            <td className="mono">
                              {fc.present} / {fc.total}
                            </td>
                            <td className="mono">
                              {fc.coverage_pct !== null ? `${fc.coverage_pct}%` : 'N/A (0)'}
                            </td>
                            <td className="mono">
                              {inc ? `${inc[0]}: ${inc[1]}` : '—'}
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              </section>

              <div className="scorecard-honesty-grid">
                <section className="panel scorecard-detail-card">
                  <div>
                    <small className="eyebrow">WORKSTREAM B · RTO CALIBRATION &amp; FEASIBILITY</small>
                    <h2>Pre-Dispatch vs Retry Intervention Window</h2>
                  </div>
                  <div className="mix-grid">
                    <div className="mix-cell">
                      <small>PRIOR ATTEMPTS (&gt;=2 ATT)</small>
                      <b>
                        {wsB.feasibility.flagged_with_prior_attempts} /{' '}
                        {wsB.feasibility.rto_with_prior_failed_attempts}
                      </b>
                      <small className="mono">Caught between retries</small>
                    </div>
                    <div className="mix-cell">
                      <small>SINGLE-ATTEMPT RTOs</small>
                      <b>
                        {wsB.feasibility.flagged_pre_first_attempt} /{' '}
                        {wsB.feasibility.rto_single_final_attempt_only}
                      </b>
                      <small className="mono">Pre-1st-attempt COD/risk catch</small>
                    </div>
                  </div>
                  {wsB.calibration.length > 0 && (
                    <div className="tablebox">
                      <table>
                        <thead>
                          <tr>
                            <th>RISK BUCKET</th>
                            <th>COUNT</th>
                            <th>PREDICTED %</th>
                            <th>ACTUAL RTO %</th>
                          </tr>
                        </thead>
                        <tbody>
                          {wsB.calibration.map((b) => (
                            <tr key={b.bucket}>
                              <td className="mono">{b.bucket}</td>
                              <td className="mono">{b.count}</td>
                              <td className="mono">{b.predicted_pct}%</td>
                              <td className="mono">{b.actual_pct}%</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </section>

                <section className="panel scorecard-detail-card">
                  <div>
                    <small className="eyebrow">WORKSTREAM C · DAMAGE CV FORMATS &amp; LIVE VERIFIED FNR</small>
                    <h2>PNG + Baseline JPEG Dock Verification</h2>
                  </div>
                  <div className="inline-controls">
                    {wsC.supported_formats.map((fmt) => (
                      <span key={fmt} className="mono-chip">
                        Supported: {fmt}
                      </span>
                    ))}
                    {Object.entries(wsC.live_dock_summary.format_counts).map(([fmt, cnt]) => (
                      <span key={fmt} className="mono-chip">
                        Stored {fmt}: {cnt}
                      </span>
                    ))}
                  </div>
                  {wsC.live_dock_summary.live_metrics ? (
                    <div className="scorecard-cm-strip">
                      <div className="scorecard-cm-cell good">
                        <small>VERIFIED PRECISION</small>
                        <b>{Math.round(wsC.live_dock_summary.live_metrics.precision * 100)}%</b>
                      </div>
                      <div className="scorecard-cm-cell good">
                        <small>VERIFIED RECALL</small>
                        <b>{Math.round(wsC.live_dock_summary.live_metrics.recall * 100)}%</b>
                      </div>
                      <div className="scorecard-cm-cell bad">
                        <small>LIVE FNR (MISSED)</small>
                        <b>{Math.round(wsC.live_dock_summary.live_metrics.false_negative_rate * 100)}%</b>
                      </div>
                      <div className="scorecard-cm-cell age mid">
                        <small>VERIFIED n</small>
                        <b>{wsC.live_dock_summary.live_metrics.verified_count}</b>
                      </div>
                    </div>
                  ) : (
                    <div className="scorecard-limitation">
                      <AlertTriangle size={14} />
                      <span>
                        0 live dock captures verified yet ({wsC.live_dock_summary.total_dock} uploaded). Verify dock photos in Analytics &amp; ML → Advanced Ops to measure real-photo Precision, Recall, and False-Negative Rate.
                      </span>
                    </div>
                  )}
                </section>
              </div>
            </div>
          )}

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

      {reportQ.isLoading && (
        <div className="empty">Evaluating validation workstreams &amp; outcome scorecard…</div>
      )}
    </div>
  )
}
