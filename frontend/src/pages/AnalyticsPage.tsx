import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Activity,
  Brain,
  Camera,
  Check,
  Clock,
  Layers,
  MessageSquare,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  TrendingUp,
  Upload,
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
  getAdvancedOverview,
  getAgingQueue,
  getAnalyticsOverview,
  getCVInspections,
  getContacts,
  getRecommendations,
  getShipmentShap,
  getShipments,
  retrainDeliveryModel,
  runCVInspection,
  simulateBatchContacts,
  verifyCVInspection,
} from '../api'
import { AnimatedNumber } from '../components/AnimatedNumber'
import { useAuth } from '../components/AuthContext'
import { stateBadgeClass } from '../components/ShipmentInspector'
import { useTheme } from '../components/ThemeContext'
import { useToast } from '../components/ToastContext'
import type { Recommendation } from '../types'
import { Metric } from './Dashboard'

type IntelTab = 'ML_DECISION' | 'AGING_SLA' | 'CUSTOMER_SIM' | 'ADVANCED_OPS'

const ACTION_FILTERS = [
  'ALL',
  'DISPATCH_TODAY',
  'HOLD_WEEKEND_B2B',
  'HOLD_EARLY',
  'CONFIRM_CUSTOMER',
  'RESOLVE_PIECES',
  'INSPECT_DAMAGE',
  'ESCALATE_AGING',
]

const CV_DEFECT_FLAGS = [
  'crushed_corner',
  'wet_stain',
  'torn_tape',
  'illegible_barcode',
  'label_mismatch',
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

function tierBadgeClass(tier: string): string {
  if (tier === 'critical' || tier === 'breached') return 'bad'
  if (tier === 'warning' || tier === 'elevated') return 'age mid'
  return 'good'
}

function cvGradeClass(grade: string): string {
  if (grade === 'PASS') return 'good'
  if (grade === 'MINOR_SCUFF') return 'age mid'
  return 'bad'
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
  const label = String(
    item.payload?.day ?? item.payload?.label ?? item.payload?.pincode ?? item.payload?.date ?? ''
  )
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
  const navigate = useNavigate()
  const qc = useQueryClient()
  const { pushToast } = useToast()
  const { theme } = useTheme()
  const { user, canSupervise, isAdmin } = useAuth()
  const tickColor = theme === 'light' ? '#5d645a' : '#93978c'

  const [activeTab, setActiveTab] = useState<IntelTab>('ML_DECISION')
  const [scoreMode, setScoreMode] = useState<'hybrid' | 'rule'>('hybrid')
  const [channel, setChannel] = useState('whatsapp')
  const [actionFilter, setActionFilter] = useState('ALL')
  const [agingTierFilter, setAgingTierFilter] = useState('')
  const [shapTargetId, setShapTargetId] = useState<string | null>(null)
  const [overrideTarget, setOverrideTarget] = useState<Recommendation | null>(null)
  const [overrideAction, setOverrideAction] = useState('DISPATCH_TODAY')
  const [overrideReason, setOverrideReason] = useState('')

  // Phase 7 CV states
  const [cvShipmentId, setCvShipmentId] = useState('DEMO-4471')
  const [cvFilename, setCvFilename] = useState('dock_capture.png')
  const [cvImageB64, setCvImageB64] = useState<string | undefined>(undefined)
  const [cvSimCondition, setCvSimCondition] = useState('healthy')
  const [cvFlags, setCvFlags] = useState<string[]>([])
  const [cvAutoHold, setCvAutoHold] = useState(true)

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
  const agingQ = useQuery({
    queryKey: ['agingQueue', agingTierFilter],
    queryFn: () => getAgingQueue({ aging_tier: agingTierFilter || undefined }),
  })
  const shapQ = useQuery({
    queryKey: ['shap', shapTargetId],
    queryFn: () => getShipmentShap(shapTargetId!),
    enabled: Boolean(shapTargetId),
  })
  const advancedQ = useQuery({
    queryKey: ['advancedOverview'],
    queryFn: getAdvancedOverview,
  })
  const cvListQ = useQuery({
    queryKey: ['cvInspections'],
    queryFn: () => getCVInspections(),
  })
  const activeShipmentsQ = useQuery({
    queryKey: ['shipments', 'cvSelect'],
    queryFn: () => getShipments({ limit: 50 }),
  })

  const refreshAll = () => {
    qc.invalidateQueries({ queryKey: ['analyticsOverview'] })
    qc.invalidateQueries({ queryKey: ['recommendations'] })
    qc.invalidateQueries({ queryKey: ['contacts'] })
    qc.invalidateQueries({ queryKey: ['agingQueue'] })
    qc.invalidateQueries({ queryKey: ['advancedOverview'] })
    qc.invalidateQueries({ queryKey: ['cvInspections'] })
    qc.invalidateQueries({ queryKey: ['shipments'] })
    qc.invalidateQueries({ queryKey: ['summary'] })
    qc.invalidateQueries({ queryKey: ['auditLogs'] })
    qc.invalidateQueries({ queryKey: ['outcomeScorecard'] })
    qc.invalidateQueries({ queryKey: ['validationReport'] })
  }

  const genMut = useMutation({
    mutationFn: () => generateRecommendations({ mode: scoreMode }),
    onSuccess: (recs) => {
      refreshAll()
      pushToast({
        tone: 'success',
        title: `Decision Engine (${scoreMode.toUpperCase()}) Completed`,
        detail: `Scored ${recs.length} active hub load(s)`,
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
    mutationFn: () => simulateBatchContacts({ channel, limit: 12 }),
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

  const cvMut = useMutation({
    mutationFn: () =>
      runCVInspection({
        shipment_id: resolvedCvShipmentId,
        filename: cvFilename,
        image_base64: cvImageB64,
        damage_flags: cvFlags,
        simulated_condition: cvFlags.length === 0 ? cvSimCondition : undefined,
        auto_hold_if_damaged: cvAutoHold,
      }),
    onSuccess: (res) => {
      refreshAll()
      pushToast({
        tone: res.condition_grade === 'PASS' ? 'success' : res.condition_grade === 'MINOR_SCUFF' ? 'warn' : 'error',
        title: `CV ${res.condition_grade} (${res.cv_integrity_score}/100)`,
        detail: res.auto_held
          ? `${res.master_awb} auto-placed on Hard Hold`
          : res.notes ?? undefined,
      })
    },
    onError: (e: Error) =>
      pushToast({ tone: 'error', title: 'CV inspection failed', detail: e.message }),
  })

  const verifyCvMut = useMutation({
    mutationFn: ({ inspectionId, verifiedDamaged }: { inspectionId: string; verifiedDamaged: boolean }) =>
      verifyCVInspection(inspectionId, { verified_damaged: verifiedDamaged }),
    onSuccess: (res) => {
      refreshAll()
      pushToast({
        tone: 'info',
        title: `Verified ${res.master_awb}`,
        detail: res.verified_damaged ? 'Marked ground-truth DAMAGED' : 'Marked ground-truth CLEAN',
      })
    },
    onError: (e: Error) =>
      pushToast({ tone: 'error', title: 'CV verification failed', detail: e.message }),
  })

  const handleCvImagePick = (file: File | undefined) => {
    if (!file) return
    setCvFilename(file.name)
    const reader = new FileReader()
    reader.onload = () => {
      if (typeof reader.result === 'string') {
        setCvImageB64(reader.result)
      }
    }
    reader.readAsDataURL(file)
  }

  const overview = overviewQ.data
  const recs = recsQ.data ?? []
  const contacts = contactsQ.data ?? []
  const agingData = agingQ.data
  const advData = advancedQ.data
  const model = overview?.model
  const rtoModel = overview?.rto_model
  const cvBench = overview?.cv_benchmark
  const actSum = overview?.active_summary

  const shipOpts = activeShipmentsQ.data ?? []
  const resolvedCvShipmentId = shipOpts.some((s) => s.shipment_id === cvShipmentId)
    ? cvShipmentId
    : shipOpts[0]?.shipment_id ?? cvShipmentId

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
          <small className="eyebrow">PHASES 3–7 · AVAILABILITY, AGING, DECISION, ML/SHAP &amp; ADVANCED OPS</small>
          <h1>Analytics &amp; intelligence</h1>
          <p>
            Customer availability simulation, SLA aging prioritization, hybrid ML + rule decisions, per-shipment SHAP explanations, congestion modeling, and prototype CV inspection.
          </p>
        </div>
        <div className="head-actions">
          <Link className="btn" to="/scorecard">
            <TrendingUp size={14} /> Outcome Scorecard
          </Link>
          <span className="mono-chip">
            {user?.username ?? '—'} · {user?.role.toUpperCase() ?? 'USER'}
          </span>
          <select
            className="select-sm"
            value={scoreMode}
            onChange={(e) => setScoreMode(e.target.value === 'rule' ? 'rule' : 'hybrid')}
            title="Switch between pure deterministic rules and Hybrid ML + RTO + CV mode"
          >
            <option value="hybrid">Hybrid ML + RTO + CV</option>
            <option value="rule">Pure Rule Engine (No ML)</option>
          </select>
          <button
            type="button"
            className="btn"
            onClick={() => trainMut.mutate()}
            disabled={!isAdmin || trainMut.isPending}
            title={!isAdmin ? 'Admin role required to retrain ML model' : undefined}
          >
            <RefreshCw size={14} /> Retrain ML
          </button>
          <button
            type="button"
            className="btn primary"
            onClick={() => genMut.mutate()}
            disabled={!canSupervise || genMut.isPending}
            title={!canSupervise ? 'Supervisor or Admin role required' : undefined}
          >
            <Sparkles size={14} /> Run decision engine
          </button>
        </div>
      </div>

      {(overviewQ.error || recsQ.error || agingQ.error || advancedQ.error) && (
        <div className="error">
          {String(
            (overviewQ.error as Error)?.message ||
              (recsQ.error as Error)?.message ||
              (agingQ.error as Error)?.message ||
              (advancedQ.error as Error)?.message
          )}
        </div>
      )}

      <div className="metrics">
        <Metric
          label="DELIVERY & RTO ROC-AUC"
          value={
            model
              ? `${model.roc_auc.toFixed(3)} / ${(rtoModel?.roc_auc ?? 0).toFixed(3)}`
              : '—'
          }
          note={
            model
              ? `Delivery P/R ${model.precision ?? '—'}/${model.recall ?? '—'} · RTO P/R ${rtoModel?.precision ?? '—'}/${rtoModel?.recall ?? '—'}`
              : 'Training delivery & RTO classifiers'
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
          label="AGING ESCALATIONS"
          value={<AnimatedNumber value={agingData?.summary.escalation_count} />}
          note={`${agingData?.summary.pressure_counts.breached ?? 0} SLA breached · ${preventiveCount} preventive holds`}
          icon={Clock}
          tone="amber"
          onClick={() => setActiveTab('AGING_SLA')}
        />
        <Metric
          label="PREVENTIVE INTERVENTIONS"
          value={<AnimatedNumber value={preventiveCount} />}
          note={`${actSum?.action_counts['CONFIRM_CUSTOMER'] ?? 0} confirm · ${(actSum?.action_counts['HOLD_WEEKEND_B2B'] ?? 0) + (actSum?.action_counts['HOLD_EARLY'] ?? 0)} hold · View Scorecard →`}
          icon={TrendingUp}
          tone="teal"
          onClick={() => navigate('/scorecard')}
        />
      </div>

      <div className="filter-bar mt-sm">
        <div className="pills">
          <button
            type="button"
            className={activeTab === 'ML_DECISION' ? 'pill active' : 'pill'}
            onClick={() => setActiveTab('ML_DECISION')}
          >
            Phases 5–6 · ML, SHAP &amp; Decision Engine
          </button>
          <button
            type="button"
            className={activeTab === 'AGING_SLA' ? 'pill active' : 'pill'}
            onClick={() => setActiveTab('AGING_SLA')}
          >
            Phase 4 · Aging &amp; SLA Priority ({agingData?.summary.escalation_count ?? 0})
          </button>
          <button
            type="button"
            className={activeTab === 'CUSTOMER_SIM' ? 'pill active' : 'pill'}
            onClick={() => setActiveTab('CUSTOMER_SIM')}
          >
            Phase 3 · Customer Availability Sim ({contacts.length})
          </button>
          <button
            type="button"
            className={activeTab === 'ADVANCED_OPS' ? 'pill active' : 'pill'}
            onClick={() => setActiveTab('ADVANCED_OPS')}
          >
            Phase 7 · Congestion, 7D Forecast &amp; CV
          </button>
        </div>
      </div>

      {activeTab === 'ML_DECISION' && (
        <>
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
                      tick={{ fill: tickColor, fontSize: 11, fontFamily: 'DM Mono' }}
                      axisLine={false}
                      tickLine={false}
                    />
                    <YAxis
                      domain={[0, 100]}
                      tick={{ fill: tickColor, fontSize: 11, fontFamily: 'DM Mono' }}
                      axisLine={false}
                      tickLine={false}
                    />
                    <Tooltip
                      cursor={{ fill: 'rgba(0, 125, 136, 0.08)' }}
                      content={<SimpleTooltip suffix="%" />}
                    />
                    <Bar dataKey="success_rate" radius={[5, 5, 0, 0]} maxBarSize={36}>
                      {(model?.weekday_stats ?? []).map((entry) => (
                        <Cell
                          key={entry.day}
                          fill={entry.day_index >= 5 ? '#d99d2b' : '#007d88'}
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
                            background: f.direction === 'positive' ? '#0f6b47' : '#b12f28',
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
                      tick={{ fill: tickColor, fontSize: 11, fontFamily: 'DM Mono' }}
                      axisLine={false}
                      tickLine={false}
                    />
                    <YAxis
                      domain={[0, 100]}
                      tick={{ fill: tickColor, fontSize: 11, fontFamily: 'DM Mono' }}
                      axisLine={false}
                      tickLine={false}
                    />
                    <Tooltip
                      cursor={{ fill: 'rgba(0, 125, 136, 0.08)' }}
                      content={<SimpleTooltip suffix="%" />}
                    />
                    <Bar dataKey="success_rate" fill="#175c79" radius={[5, 5, 0, 0]} maxBarSize={32} />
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
                        <i style={{ width: `${bin.actual_pct}%`, background: '#007d88' }} />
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
                <small className="eyebrow">DECISION ENGINE QUEUE · CLICK SHAP FOR LOCAL EXPLANATION</small>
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
                    <th>DECISION &amp; SHAP</th>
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
                          <span
                            className={
                              r.readiness_score >= 75
                                ? 'good'
                                : r.readiness_score >= 50
                                  ? 'age mid'
                                  : 'bad'
                            }
                          >
                            {r.readiness_score}/100
                          </span>
                          <small>
                            {r.predicted_probability !== null
                              ? `OFD ${Math.round(r.predicted_probability * 100)}%`
                              : 'RULE ONLY'}
                            {r.rto_probability != null
                              ? ` · RTO ${Math.round(r.rto_probability * 100)}% (${(r.rto_risk_tier ?? 'low').toUpperCase()})`
                              : ''}{' '}
                            · {r.urgency.toUpperCase()}
                          </small>
                        </td>
                        <td>
                          <span className={actionBadgeClass(r.action)}>{r.action}</span>
                          {r.hold_until && <small>Hold until {r.hold_until}</small>}
                          {r.decision_summary && (
                            <small className="remark-cell">{r.decision_summary}</small>
                          )}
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
                              className="btn xs"
                              onClick={() => setShapTargetId(r.shipment_id)}
                            >
                              <Brain size={12} /> SHAP
                            </button>
                            <button
                              type="button"
                              className="btn xs primary"
                              onClick={() => applyMut.mutate({ recId: r.recommendation_id })}
                              disabled={!canSupervise || applyMut.isPending}
                            >
                              <Check size={12} /> Accept
                            </button>
                            <button
                              type="button"
                              className="btn xs"
                              disabled={!canSupervise}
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
        </>
      )}

      {activeTab === 'AGING_SLA' && (
        <section>
          <div className="sectionhead">
            <div>
              <small className="eyebrow">PHASE 4 · DETERMINISTIC AGING &amp; SLA PRESSURE RANKING</small>
              <h2>Priority aging queue ({agingData?.items.length ?? 0})</h2>
            </div>
            <div className="pills">
              {['', 'critical', 'warning', 'watch', 'fresh'].map((tier) => (
                <button
                  key={tier || 'all'}
                  type="button"
                  className={agingTierFilter === tier ? 'pill active' : 'pill'}
                  onClick={() => setAgingTierFilter(tier)}
                >
                  {tier ? tier.toUpperCase() : 'ALL TIERS'} (
                  {tier
                    ? agingData?.summary.tier_counts[tier] ?? 0
                    : agingData?.summary.total_active ?? 0}
                  )
                </button>
              ))}
            </div>
          </div>

          <div className="tablebox">
            <table>
              <thead>
                <tr>
                  <th>PRIORITY</th>
                  <th>MASTER AWB</th>
                  <th>HUB AGE / HOLD HEADROOM</th>
                  <th>SLA PRESSURE</th>
                  <th>BOXES</th>
                  <th>AGING RULE SUMMARY</th>
                  <th>STATE</th>
                </tr>
              </thead>
              <tbody>
                {(agingData?.items ?? []).map((item) => (
                  <tr key={item.shipment_id}>
                    <td>
                      <span className={tierBadgeClass(item.aging_tier)}>
                        {item.priority_score}/100
                      </span>
                    </td>
                    <td>
                      <Link className="awb" to={`/shipments/${item.shipment_id}`}>
                        {item.master_awb}
                      </Link>
                      <small>
                        {item.customer_name} · {item.pincode}
                      </small>
                    </td>
                    <td>
                      <b>{item.hub_age_days}d</b>
                      <small>{item.hold_headroom_days}d hold headroom left</small>
                    </td>
                    <td>
                      <span className={tierBadgeClass(item.sla_pressure)}>
                        {item.sla_pressure.toUpperCase()}
                      </span>
                      <small>SLA {item.sla_deadline}</small>
                    </td>
                    <td>
                      <span className={item.pieces_scanned < item.pieces_expected ? 'bad' : 'good'}>
                        {item.pieces_scanned}/{item.pieces_expected}
                      </span>
                    </td>
                    <td>{item.aging_rule_summary}</td>
                    <td>
                      <span className={stateBadgeClass(item.lifecycle_state)}>
                        {item.lifecycle_state.replaceAll('_', ' ')}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {activeTab === 'CUSTOMER_SIM' && (
        <section>
          <div className="sectionhead">
            <div>
              <small className="eyebrow">PHASE 3 · CUSTOMER AVAILABILITY &amp; RESPONSE SIMULATOR</small>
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
                disabled={!canSupervise || simBatchMut.isPending}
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
      )}

      {activeTab === 'ADVANCED_OPS' && advData && (
        <>
          <div className="bento-telemetry">
            <div className="panel">
              <div className="inspector-card-head">
                <small>7-DAY MODELED INBOUND &amp; CAPACITY FORECAST (PHASE 7)</small>
                <span className="mono-chip">Threshold {advData.congestion_threshold_pct}%</span>
              </div>
              <div className="chart-wrap">
                <ResponsiveContainer width="100%" height={200}>
                  <BarChart
                    data={advData.forecast_7d}
                    margin={{ top: 10, right: 10, left: -20, bottom: 0 }}
                  >
                    <XAxis
                      dataKey="day"
                      tick={{ fill: tickColor, fontSize: 11, fontFamily: 'DM Mono' }}
                      axisLine={false}
                      tickLine={false}
                    />
                    <YAxis
                      domain={[0, 120]}
                      tick={{ fill: tickColor, fontSize: 11, fontFamily: 'DM Mono' }}
                      axisLine={false}
                      tickLine={false}
                    />
                    <Tooltip
                      cursor={{ fill: 'rgba(0, 125, 136, 0.08)' }}
                      content={<SimpleTooltip suffix="% occ" />}
                    />
                    <Bar dataKey="projected_occupancy_pct" radius={[5, 5, 0, 0]} maxBarSize={34}>
                      {advData.forecast_7d.map((d) => (
                        <Cell
                          key={d.date}
                          fill={d.over_threshold ? '#b12f28' : '#007d88'}
                        />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
              <p className="muted-note">{advData.estimation_note}</p>
            </div>

            <div className="panel stack">
              <div className="inspector-card-head">
                <small>HUB CONGESTION OPTIMIZER (ESTIMATED UNITS)</small>
                <span className={advData.is_congested ? 'bad' : 'good'}>
                  {advData.is_congested ? 'CONGESTED' : 'WITHIN LIMIT'}
                </span>
              </div>
              <div className="mix-grid">
                <div className="mix-cell">
                  <small>OCCUPIED (EST.)</small>
                  <b>
                    {advData.occupied_units_estimated}/{advData.max_capacity_units}
                  </b>
                </div>
                <div className="mix-cell">
                  <small>OCCUPANCY</small>
                  <b>{advData.occupancy_pct_estimated}%</b>
                </div>
                <div className="mix-cell">
                  <small>POST-CLEAR</small>
                  <b>{advData.post_dispatch_occupancy_pct}%</b>
                </div>
              </div>
              <small className="eyebrow">TOP CLEARANCE CANDIDATES TO FREE SPACE</small>
              <div className="audit-mini-list">
                {advData.clear_candidates.slice(0, 4).map((c) => (
                  <div key={c.shipment_id} className="audit-mini-item">
                    <b>
                      <Link className="awb" to={`/shipments/${c.shipment_id}`}>
                        {c.master_awb}
                      </Link>{' '}
                      · {c.shipment_size.toUpperCase()} ({c.units}u)
                    </b>
                    <small>{c.rationale}</small>
                  </div>
                ))}
              </div>
            </div>
          </div>

          <section className="details">
            <div className="panel">
              <div className="inspector-card-head">
                <small>PROTOTYPE COMPUTER VISION (CV) BOX &amp; LABEL INSPECTOR</small>
                <Camera size={15} />
              </div>
              <div className="stack mt-sm">
                <label className="stack-label">
                  <span>Target Shipment</span>
                  <select
                    value={resolvedCvShipmentId}
                    onChange={(e) => setCvShipmentId(e.target.value)}
                  >
                    {shipOpts.map((s) => (
                      <option key={s.shipment_id} value={s.shipment_id}>
                        {s.master_awb} · {s.customer_name} ({s.lifecycle_state})
                      </option>
                    ))}
                  </select>
                </label>

                <label className="csv-dropzone">
                  <Upload size={16} />
                  <b>Upload box image (PNG / JPEG) or use simulated dock capture</b>
                  <small>
                    Selected: {cvFilename} {cvImageB64 ? '(image bytes loaded)' : '(simulated)'}
                  </small>
                  <input
                    type="file"
                    accept="image/png,image/jpeg,image/webp"
                    style={{ display: 'none' }}
                    onChange={(e) => handleCvImagePick(e.target.files?.[0])}
                  />
                </label>

                <label className="stack-label">
                  <span>Simulated Defect Preset (when no manual flags selected)</span>
                  <select
                    value={cvSimCondition}
                    onChange={(e) => setCvSimCondition(e.target.value)}
                  >
                    <option value="healthy">Healthy Box &amp; Crisp Label (PASS)</option>
                    <option value="minor_scuff">Minor Surface Scuff (MINOR_SCUFF)</option>
                    <option value="damaged">Crushed Corner + Torn Tape (DAMAGED_HOLD)</option>
                    <option value="illegible_barcode">Illegible Barcode / Mismatch (DAMAGED_HOLD)</option>
                  </select>
                </label>

                <div className="pills">
                  {CV_DEFECT_FLAGS.map((flag) => {
                    const checked = cvFlags.includes(flag)
                    return (
                      <button
                        key={flag}
                        type="button"
                        className={checked ? 'pill active' : 'pill'}
                        onClick={() =>
                          setCvFlags((prev) =>
                            prev.includes(flag) ? prev.filter((f) => f !== flag) : [...prev, flag]
                          )
                        }
                      >
                        {flag}
                      </button>
                    )
                  })}
                </div>

                <label className="checkbox-inline">
                  <input
                    type="checkbox"
                    checked={cvAutoHold}
                    onChange={(e) => setCvAutoHold(e.target.checked)}
                  />
                  <span>Auto-place on Hard Hold when CV grade is DAMAGED_HOLD</span>
                </label>

                <button
                  type="button"
                  className="btn primary"
                  onClick={() => cvMut.mutate()}
                  disabled={cvMut.isPending}
                >
                  <Layers size={14} /> {cvMut.isPending ? 'Inspecting…' : 'Inspect Box (CV Prototype)'}
                </button>
              </div>
            </div>

            <div className="panel">
              <div className="inspector-card-head">
                <small>CV PIXEL BASELINE VS VISION CLASSIFIER</small>
                <span className="mono">{cvBench ? `${cvBench.train_samples}/${cvBench.test_samples} PNGs` : '—'}</span>
              </div>
              {cvBench && (
                <div className="mix-grid mt-sm">
                  <div className="mix-cell">
                    <small>PIXEL BASELINE</small>
                    <b>{cvBench.baseline_metrics.accuracy}% ACC</b>
                    <small className="mono">
                      P {cvBench.baseline_metrics.precision} / R {cvBench.baseline_metrics.recall}
                      {cvBench.baseline_metrics.false_negative_rate != null
                        ? ` · FNR ${Math.round(cvBench.baseline_metrics.false_negative_rate * 100)}%`
                        : ''}
                    </small>
                  </div>
                  <div className="mix-cell">
                    <small>TRAINED VISION</small>
                    <b>{cvBench.trained_metrics.accuracy}% ACC</b>
                    <small className="mono">
                      AUC {cvBench.trained_metrics.roc_auc} · P/R {cvBench.trained_metrics.precision}/
                      {cvBench.trained_metrics.recall}
                      {cvBench.trained_metrics.false_negative_rate != null
                        ? ` · FNR ${Math.round(cvBench.trained_metrics.false_negative_rate * 100)}%`
                        : ''}
                    </small>
                  </div>
                </div>
              )}
              <div className="inspector-card-head mt-sm">
                <small>RECENT CV INSPECTIONS ({(cvListQ.data ?? []).length})</small>
                <span className="mono">Real PNG &amp; JPEG pixel decode + defect verification</span>
              </div>
              {(cvListQ.data ?? []).length === 0 ? (
                <div className="empty">No CV box inspections recorded yet.</div>
              ) : (
                <div className="audit-mini-list mt-sm">
                  {(cvListQ.data ?? []).slice(0, 8).map((cv) => (
                    <div key={cv.inspection_id} className="audit-mini-item">
                      <div className="inspector-status-row">
                        <Link className="awb" to={`/shipments/${cv.shipment_id}`}>
                          {cv.master_awb}
                        </Link>
                        <span className={cvGradeClass(cv.condition_grade)}>
                          {cv.condition_grade} ({cv.cv_integrity_score}/100)
                        </span>
                        {cv.analysis_mode && <span className="mono-chip">{cv.analysis_mode}</span>}
                        {cv.verified_damaged !== null && cv.verified_damaged !== undefined && (
                          <span className={cv.verified_damaged ? 'bad' : 'good'}>
                            VERIFIED: {cv.verified_damaged ? 'DAMAGED' : 'CLEAN'}
                          </span>
                        )}
                      </div>
                      <small>
                        {cv.filename} ({cv.image_format}
                        {cv.width_px && cv.height_px ? ` ${cv.width_px}×${cv.height_px}` : ''})
                        {cv.damage_probability != null ? ` · Dmg ${Math.round(cv.damage_probability * 100)}%` : ''}
                        {' · '}
                        {cv.inspected_at.replace('T', ' ')}
                      </small>
                      {cv.notes && <p>{cv.notes}</p>}
                      {canSupervise && (
                        <div className="inline-controls mt-sm">
                          <button
                            type="button"
                            className="btn xs ghost"
                            disabled={verifyCvMut.isPending}
                            onClick={() =>
                              verifyCvMut.mutate({ inspectionId: cv.inspection_id, verifiedDamaged: false })
                            }
                          >
                            Verify Clean
                          </button>
                          <button
                            type="button"
                            className="btn xs ghost"
                            disabled={verifyCvMut.isPending}
                            onClick={() =>
                              verifyCvMut.mutate({ inspectionId: cv.inspection_id, verifiedDamaged: true })
                            }
                          >
                            Verify Damaged
                          </button>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          </section>
        </>
      )}

      {shapTargetId && (
        <div
          className="cmd-backdrop"
          onClick={() => setShapTargetId(null)}
          role="dialog"
          aria-modal="true"
        >
          <div className="cmd-modal modal-wide" onClick={(e) => e.stopPropagation()}>
            <div className="inspector-head">
              <div>
                <small className="eyebrow">PHASE 6 · EXACT LINEAR SHAP EXPLANATION</small>
                <h3>
                  {shapQ.data ? `${shapQ.data.master_awb} · Delivery Probability Breakdown` : 'Loading SHAP…'}
                </h3>
              </div>
              <button
                type="button"
                className="icon-btn"
                onClick={() => setShapTargetId(null)}
                aria-label="Close SHAP modal"
              >
                <X size={14} />
              </button>
            </div>

            {shapQ.isLoading && <div className="empty">Computing Shapley feature contributions…</div>}
            {shapQ.data && (
              <div className="stack mt-sm">
                <div className="mix-grid">
                  <div className="mix-cell">
                    <small>BASE PROBABILITY</small>
                    <b>{shapQ.data.base_probability_pct}%</b>
                  </div>
                  <div className="mix-cell">
                    <small>MODEL OUTPUT</small>
                    <b>{shapQ.data.model_probability_pct}%</b>
                  </div>
                  <div className="mix-cell">
                    <small>FINAL (WITH CONFIRM)</small>
                    <b>{shapQ.data.final_probability_pct}%</b>
                  </div>
                </div>

                <div className="feature-list">
                  {shapQ.data.contributions.map((c) => {
                    const width = Math.min(100, Math.round(Math.abs(c.prob_delta_pct) * 2.5))
                    return (
                      <div key={c.feature} className="feature-row">
                        <div className="feature-head">
                          <span>
                            {c.label} <small className="mono">(val={c.feature_value})</small>
                          </span>
                          <b className={c.direction === 'positive' ? 'good' : 'bad'}>
                            {c.prob_delta_pct >= 0 ? `+${c.prob_delta_pct}%` : `${c.prob_delta_pct}%`} (φ=
                            {c.shap_log_odds})
                          </b>
                        </div>
                        <div className="bar">
                          <i
                            style={{
                              width: `${width}%`,
                              background: c.direction === 'positive' ? '#0f6b47' : '#b12f28',
                            }}
                          />
                        </div>
                      </div>
                    )
                  })}
                </div>
              </div>
            )}
          </div>
        </div>
      )}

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
