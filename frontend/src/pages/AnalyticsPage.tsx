import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Activity,
  Brain,
  Check,
  MessageSquare,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  TrendingUp,
  X,
} from 'lucide-react'
import {
  Bar,
  BarChart,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import {
  applyRecommendation,
  generateRecommendations,
  getAnalyticsOverview,
  getContacts,
  getRecommendations,
  retrainDeliveryModel,
  simulateBatchContacts,
} from '../api'
import { AnimatedNumber } from '../components/AnimatedNumber'
import { stateBadgeClass } from '../components/ShipmentInspector'
import { useToast } from '../components/ToastContext'
import type { Recommendation } from '../types'
import { Metric } from './Dashboard'

const ACTION_FILTERS = [
  'ALL',
  'DISPATCH_TODAY',
  'HOLD_WEEKEND_B2B',
  'HOLD_EARLY',
  'CONFIRM_CUSTOMER',
  'RESOLVE_PIECES',
  'ESCALATE_AGING',
]

function actionBadgeClass(action: string): string {
  if (action === 'DISPATCH_TODAY') return 'good'
  if (action === 'ESCALATE_AGING' || action === 'RESOLVE_PIECES') return 'bad'
  return 'age mid'
}

function contactResponseClass(resp: string): string {
  if (resp === 'confirmed') return 'good'
  if (resp === 'declined_early') return 'bad'
  return 'age mid'
}

function SimpleTooltip({
  active,
  payload,
  suffix = '%',
}: {
  active?: boolean
  payload?: Array<{ value?: number; payload?: Record<string, unknown> }>
  suffix?: string
}) {
  if (!active || !payload?.length) return null
  const item = payload[0]
  const label = String(item.payload?.day ?? item.payload?.label ?? item.payload?.pincode ?? '')
  return (
    <div className="chart-tooltip">
      <small>{label}</small>
      <b>
        {item.value}
        {suffix}
      </b>
    </div>
  )
}

export default function AnalyticsPage() {
  const qc = useQueryClient()
  const { pushToast } = useToast()
  const [actor, setActor] = useState('supervisor.ops')
  const [channel, setChannel] = useState('whatsapp')
  const [actionFilter, setActionFilter] = useState('ALL')
  const [overrideTarget, setOverrideTarget] = useState<Recommendation | null>(null)
  const [overrideAction, setOverrideAction] = useState('DISPATCH_TODAY')
  const [overrideReason, setOverrideReason] = useState('')

  const overviewQ = useQuery({ queryKey: ['analyticsOverview'], queryFn: getAnalyticsOverview })
  const recsQ = useQuery({
    queryKey: ['recommendations', actionFilter],
    queryFn: () =>
      getRecommendations({
        status: 'pending',
        action: actionFilter === 'ALL' ? undefined : actionFilter,
        auto_generate: true,
      }),
  })
  const contactsQ = useQuery({
    queryKey: ['contacts'],
    queryFn: () => getContacts({ limit: 40 }),
  })

  const refreshAll = () => {
    qc.invalidateQueries({ queryKey: ['analyticsOverview'] })
    qc.invalidateQueries({ queryKey: ['recommendations'] })
    qc.invalidateQueries({ queryKey: ['contacts'] })
    qc.invalidateQueries({ queryKey: ['shipments'] })
    qc.invalidateQueries({ queryKey: ['summary'] })
    qc.invalidateQueries({ queryKey: ['auditLogs'] })
  }

  const genMut = useMutation({
    mutationFn: () => generateRecommendations(actor),
    onSuccess: (recs) => {
      refreshAll()
      pushToast({
        tone: 'success',
        title: 'Decision Engine Completed',
        detail: `Scored ${recs.length} active hub load(s) with Hybrid ML + Rules`,
      })
    },
    onError: (e: Error) =>
      pushToast({ tone: 'error', title: 'Scoring failed', detail: e.message }),
  })

  const trainMut = useMutation({
    mutationFn: retrainDeliveryModel,
    onSuccess: (res) => {
      refreshAll()
      pushToast({
        tone: 'info',
        title: 'ML Model Retrained',
        detail: `ROC-AUC ${res.model.roc_auc} · Accuracy ${res.model.accuracy}%`,
      })
    },
    onError: (e: Error) =>
      pushToast({ tone: 'error', title: 'Training failed', detail: e.message }),
  })

  const simBatchMut = useMutation({
    mutationFn: () => simulateBatchContacts({ channel, actor, limit: 12 }),
    onSuccess: (items) => {
      refreshAll()
      pushToast({
        tone: 'success',
        title: `Simulated ${items.length} ${channel.toUpperCase()} outreach(es)`,
        detail: 'Updated shipment confirmation & reschedule states.',
      })
    },
    onError: (e: Error) =>
      pushToast({ tone: 'error', title: 'Simulation failed', detail: e.message }),
  })

  const applyMut = useMutation({
    mutationFn: ({
      recId,
      overrideAct,
      reason,
    }: {
      recId: string
      overrideAct?: string
      reason?: string
    }) =>
      applyRecommendation(recId, {
        actor,
        override_action: overrideAct,
        override_reason: reason,
      }),
    onSuccess: (res) => {
      setOverrideTarget(null)
      setOverrideReason('')
      refreshAll()
      pushToast({
        tone: res.status === 'accepted' ? 'success' : 'warn',
        title: `Recommendation ${res.status}`,
        detail: `Load state is now ${res.lifecycle_state}`,
      })
    },
    onError: (e: Error) =>
      pushToast({ tone: 'error', title: 'Could not apply recommendation', detail: e.message }),
  })

  const overview = overviewQ.data
  const recs = recsQ.data ?? []
  const contacts = contactsQ.data ?? []
  const model = overview?.model
  const actSum = overview?.active_summary

  const preventiveCount = actSum
    ? (actSum.action_counts['HOLD_WEEKEND_B2B'] ?? 0) +
      (actSum.action_counts['HOLD_EARLY'] ?? 0) +
      (actSum.action_counts['CONFIRM_CUSTOMER'] ?? 0) +
      (actSum.action_counts['RESOLVE_PIECES'] ?? 0)
    : 0

  return (
    <div className="page">
      <div className="heading">
        <div>
          <small className="eyebrow">PHASE 3+ · DECISION ENGINE, ML &amp; CUSTOMER SIM</small>
          <h1>Analytics &amp; intelligence</h1>
          <p>
            Logistic regression delivery scoring trained on historical attempts, hybrid action recommendations, and WhatsApp/IVR/SMS simulation.
          </p>
        </div>
        <div className="head-actions">
          <input
            className="input-sm"
            value={actor}
            onChange={(e) => setActor(e.target.value)}
            placeholder="Supervisor actor"
          />
          <button
            type="button"
            className="btn"
            onClick={() => trainMut.mutate()}
            disabled={trainMut.isPending}
          >
            <RefreshCw size={14} /> Retrain ML
          </button>
          <button
            type="button"
            className="btn primary"
            onClick={() => genMut.mutate()}
            disabled={genMut.isPending}
          >
            <Sparkles size={14} /> Run decision engine
          </button>
        </div>
      </div>

      <div className="metrics">
        <Metric
          label="ML MODEL ROC-AUC"
          value={model ? model.roc_auc.toFixed(3) : '—'}
          note={
            model
              ? `Accuracy ${model.accuracy}% · ${model.train_samples + model.test_samples} attempts`
              : 'Training on historical attempts'
          }
          icon={Brain}
        />
        <Metric
          label="AVG HUB READINESS"
          value={<AnimatedNumber value={actSum?.avg_readiness_score} decimals={1} suffix="/100" />}
          note={`Mean predicted success ${actSum?.avg_predicted_prob_pct ?? '—'}%`}
          icon={Activity}
          tone="blue"
        />
        <Metric
          label="PREVENTIVE ACTIONS"
          value={<AnimatedNumber value={preventiveCount} />}
          note="Holds, confirmations & piece checks flagged"
          icon={ShieldAlert}
          tone="amber"
        />
        <Metric
          label="EST. FAILURE COST SAVED"
          value={<>₹<AnimatedNumber value={actSum?.estimated_cost_saved} /></>}
          note={`${actSum?.estimated_failed_attempts_prevented ?? 0} failed attempts avoided @ ₹${actSum?.cost_per_failed_attempt ?? 50}`}
          icon={TrendingUp}
          tone="teal"
        />
      </div>

      <div className="bento-telemetry">
        <div className="panel">
          <div className="inspector-card-head">
            <small>HISTORICAL DELIVERY SUCCESS BY WEEKDAY</small>
            <span className="mono-chip">
              Global {model?.global_success_rate_pct ?? '—'}%
            </span>
          </div>
          <div className="chart-wrap">
            <ResponsiveContainer width="100%" height={185}>
              <BarChart
                data={model?.weekday_stats ?? []}
                margin={{ top: 10, right: 10, left: -20, bottom: 0 }}
              >
                <XAxis
                  dataKey="day"
                  tick={{ fill: '#8f9286', fontSize: 11, fontFamily: 'DM Mono' }}
                  axisLine={false}
                  tickLine={false}
                />
                <YAxis
                  domain={[0, 100]}
                  tick={{ fill: '#8f9286', fontSize: 11, fontFamily: 'DM Mono' }}
                  axisLine={false}
                  tickLine={false}
                />
                <Tooltip
                  cursor={{ fill: 'rgba(255,255,255,0.03)' }}
                  content={<SimpleTooltip suffix="%" />}
                />
                <Bar dataKey="success_rate" radius={[5, 5, 0, 0]} maxBarSize={36}>
                  {(model?.weekday_stats ?? []).map((entry) => (
                    <Cell
                      key={entry.day}
                      fill={entry.day_index >= 5 ? '#e6b95e' : '#00aebb'}
                    />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="panel">
          <div className="inspector-card-head">
            <small>ML FEATURE WEIGHTS (LOGISTIC REGRESSION)</small>
            <span className="mono">{model?.mode ?? '—'}</span>
          </div>
          <div className="feature-list">
            {(model?.feature_importance ?? []).slice(0, 6).map((f) => {
              const mag = Math.min(100, Math.round(Math.abs(f.weight) * 85))
              return (
                <div key={f.feature} className="feature-row">
                  <div className="feature-head">
                    <span>{f.label}</span>
                    <b className={f.direction === 'positive' ? 'good' : 'bad'}>
                      {f.weight >= 0 ? `+${f.weight}` : f.weight}
                    </b>
                  </div>
                  <div className="bar">
                    <i
                      style={{
                        width: `${mag}%`,
                        background: f.direction === 'positive' ? '#00b6a4' : '#e77d70',
                      }}
                    />
                  </div>
                </div>
              )
            })}
          </div>
        </div>
      </div>

      <div className="split">
        <div className="panel">
          <div className="inspector-card-head">
            <small>HISTORICAL DELIVERY SUCCESS BY PINCODE</small>
            <span className="mono">{(model?.pincode_stats ?? []).length} ZONES</span>
          </div>
          <div className="chart-wrap">
            <ResponsiveContainer width="100%" height={165}>
              <BarChart
                data={model?.pincode_stats ?? []}
                margin={{ top: 8, right: 10, left: -20, bottom: 0 }}
              >
                <XAxis
                  dataKey="pincode"
                  tick={{ fill: '#8f9286', fontSize: 11, fontFamily: 'DM Mono' }}
                  axisLine={false}
                  tickLine={false}
                />
                <YAxis
                  domain={[0, 100]}
                  tick={{ fill: '#8f9286', fontSize: 11, fontFamily: 'DM Mono' }}
                  axisLine={false}
                  tickLine={false}
                />
                <Tooltip
                  cursor={{ fill: 'rgba(255,255,255,0.03)' }}
                  content={<SimpleTooltip suffix="%" />}
                />
                <Bar dataKey="success_rate" fill="#6eb5d0" radius={[5, 5, 0, 0]} maxBarSize={32} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="panel">
          <div className="inspector-card-head">
            <small>PROBABILITY CALIBRATION (PREDICTED VS ACTUAL)</small>
            <span className="mono">Brier {model?.brier_score ?? '—'}</span>
          </div>
          {(model?.calibration ?? []).length === 0 ? (
            <p className="muted-note">Calibration curve populates after ≥ 25 historical attempts.</p>
          ) : (
            <div className="feature-list">
              {(model?.calibration ?? []).map((bin) => (
                <div key={bin.bucket} className="feature-row">
                  <div className="feature-head">
                    <span className="mono">
                      {bin.bucket} ({bin.count} samples)
                    </span>
                    <b className="mono">
                      Pred {bin.predicted_pct}% · Actual {bin.actual_pct}%
                    </b>
                  </div>
                  <div className="bar">
                    <i style={{ width: `${bin.actual_pct}%`, background: '#00aebb' }} />
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      <section>
        <div className="sectionhead">
          <div>
            <small className="eyebrow">DECISION ENGINE QUEUE</small>
            <h2>Recommended hub actions ({recs.length})</h2>
          </div>
          <div className="pills">
            {ACTION_FILTERS.map((f) => (
              <button
                key={f}
                type="button"
                className={actionFilter === f ? 'pill active' : 'pill'}
                onClick={() => setActionFilter(f)}
              >
                {f}
              </button>
            ))}
          </div>
        </div>

        <div className="tablebox">
          <table>
            <thead>
              <tr>
                <th>MASTER AWB</th>
                <th>READINESS / ML PROB</th>
                <th>RECOMMENDED ACTION</th>
                <th>REASON CODES</th>
                <th>CURRENT STATE</th>
                <th>DECISION</th>
              </tr>
            </thead>
            <tbody>
              {recsQ.isLoading ? (
                <tr>
                  <td colSpan={6} className="empty">
                    Running hybrid ML &amp; rule scoring…
                  </td>
                </tr>
              ) : recs.length === 0 ? (
                <tr>
                  <td colSpan={6} className="empty">
                    No pending recommendations for this filter. Click &ldquo;Run decision engine&rdquo; to refresh scores.
                  </td>
                </tr>
              ) : (
                recs.slice(0, 60).map((r) => (
                  <tr key={r.recommendation_id}>
                    <td>
                      <Link className="awb" to={`/shipments/${r.shipment_id}`}>
                        {r.master_awb}
                      </Link>
                      <small>
                        {r.customer_name} · {r.customer_type}
                      </small>
                    </td>
                    <td>
                      <span className={r.readiness_score >= 75 ? 'good' : r.readiness_score >= 50 ? 'age mid' : 'bad'}>
                        {r.readiness_score}/100
                      </span>
                      <small>
                        ML {Math.round((r.predicted_probability ?? 0) * 100)}% · {r.urgency.toUpperCase()}
                      </small>
                    </td>
                    <td>
                      <span className={actionBadgeClass(r.action)}>{r.action}</span>
                      {r.hold_until && <small>Hold until {r.hold_until}</small>}
                    </td>
                    <td>
                      <div className="pills">
                        {r.reason_codes.slice(0, 3).map((code) => (
                          <span key={code} className="mono-chip">
                            {code}
                          </span>
                        ))}
                      </div>
                    </td>
                    <td>
                      <span className={stateBadgeClass(r.lifecycle_state)}>
                        {r.lifecycle_state.replaceAll('_', ' ')}
                      </span>
                    </td>
                    <td>
                      <div className="row-actions">
                        <button
                          type="button"
                          className="btn xs primary"
                          onClick={() => applyMut.mutate({ recId: r.recommendation_id })}
                          disabled={applyMut.isPending}
                        >
                          <Check size={12} /> Accept
                        </button>
                        <button
                          type="button"
                          className="btn xs"
                          onClick={() => {
                            setOverrideReason('')
                            setOverrideTarget(r)
                          }}
                        >
                          Override
                        </button>
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>

      <section>
        <div className="sectionhead">
          <div>
            <small className="eyebrow">CUSTOMER CONFIRMATION &amp; RESCHEDULE SIMULATOR</small>
            <h2>Customer outreach log ({contacts.length})</h2>
          </div>
          <div className="inline-controls">
            <select
              className="select-sm"
              value={channel}
              onChange={(e) => setChannel(e.target.value)}
            >
              <option value="whatsapp">WhatsApp</option>
              <option value="ivr">IVR Call</option>
              <option value="sms">SMS</option>
            </select>
            <button
              type="button"
              className="btn primary"
              onClick={() => simBatchMut.mutate()}
              disabled={simBatchMut.isPending}
            >
              <MessageSquare size={14} /> Simulate batch outreach (12 loads)
            </button>
          </div>
        </div>

        <div className="tablebox">
          <table>
            <thead>
              <tr>
                <th>TIMESTAMP</th>
                <th>MASTER AWB</th>
                <th>CHANNEL</th>
                <th>RESPONSE</th>
                <th>REQUESTED DATE</th>
                <th>RESULTING STATE</th>
              </tr>
            </thead>
            <tbody>
              {contacts.length === 0 ? (
                <tr>
                  <td colSpan={6} className="empty">
                    No outreach events logged yet. Click &ldquo;Simulate batch outreach&rdquo; above.
                  </td>
                </tr>
              ) : (
                contacts.map((c) => (
                  <tr key={c.contact_id}>
                    <td className="mono">{c.contact_time.replace('T', ' ')}</td>
                    <td>
                      <Link className="awb" to={`/shipments/${c.shipment_id}`}>
                        {c.master_awb}
                      </Link>
                      <small>{c.customer_name}</small>
                    </td>
                    <td>
                      <span className="mono-chip">{c.channel.toUpperCase()}</span>
                    </td>
                    <td>
                      <span className={contactResponseClass(c.response)}>
                        {c.response.toUpperCase()}
                      </span>
                    </td>
                    <td className="mono">{c.requested_date ?? '—'}</td>
                    <td>
                      <span className={stateBadgeClass(c.lifecycle_state)}>
                        {c.lifecycle_state.replaceAll('_', ' ')}
                      </span>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>

      {overrideTarget && (
        <div
          className="cmd-backdrop"
          onClick={() => setOverrideTarget(null)}
          role="dialog"
          aria-modal="true"
        >
          <form
            className="cmd-modal modal-card"
            onClick={(e) => e.stopPropagation()}
            onSubmit={(e) => {
              e.preventDefault()
              applyMut.mutate({
                recId: overrideTarget.recommendation_id,
                overrideAct: overrideAction,
                reason: overrideReason,
              })
            }}
          >
            <div className="inspector-head">
              <div>
                <small className="eyebrow">SUPERVISOR RECOMMENDATION OVERRIDE</small>
                <h3>{overrideTarget.master_awb}</h3>
              </div>
              <button
                type="button"
                className="icon-btn"
                onClick={() => setOverrideTarget(null)}
                aria-label="Close modal"
              >
                <X size={14} />
              </button>
            </div>
            <div className="stack mt-sm">
              <label className="stack-label">
                <span>Override Action (instead of {overrideTarget.action})</span>
                <select
                  value={overrideAction}
                  onChange={(e) => setOverrideAction(e.target.value)}
                >
                  {ACTION_FILTERS.filter((a) => a !== 'ALL').map((a) => (
                    <option key={a} value={a}>
                      {a}
                    </option>
                  ))}
                </select>
              </label>
              <label className="stack-label">
                <span>Supervisor Override Reason</span>
                <input
                  autoFocus
                  required
                  minLength={3}
                  value={overrideReason}
                  onChange={(e) => setOverrideReason(e.target.value)}
                  placeholder="Explain why AI recommendation is overridden…"
                />
              </label>
              <div className="form-actions">
                <button
                  type="button"
                  className="btn"
                  onClick={() => setOverrideTarget(null)}
                >
                  Cancel
                </button>
                <button type="submit" className="btn warn" disabled={applyMut.isPending}>
                  Record Override
                </button>
              </div>
            </div>
          </form>
        </div>
      )}
    </div>
  )
}
