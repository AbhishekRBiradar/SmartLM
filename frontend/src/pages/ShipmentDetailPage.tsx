import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Boxes, Brain, Check, Link2, Lock, MessageSquare, Plus, Printer, ShieldAlert, Sparkles, Split, Trash2, Unlock } from 'lucide-react'
import {
  addShipmentPiece,
  applyRecommendation,
  downloadAuthenticatedFile,
  getAuditLogs,
  getContacts,
  getRecommendations,
  getShipment,
  getShipmentDecisionFlow,
  getShipmentLabelPdfPath,
  getShipmentShap,
  hardHoldShipment,
  issueConfirmationLink,
  releaseHoldShipment,
  removeShipmentPiece,
  resolveAddressChange,
  simulateContact,
  splitDispatchShipment,
  transitionShipmentState,
  updateCustomerSchedule,
  updateExpectedBoxes,
} from '../api'
import type { ConfirmationLinkOut } from '../types'
import { useAuth } from '../components/AuthContext'
import { stateBadgeClass } from '../components/ShipmentInspector'
import { useToast } from '../components/ToastContext'

export default function ShipmentDetailPage() {
  const { id = '' } = useParams()
  const qc = useQueryClient()
  const { pushToast } = useToast()
  const { user, canSupervise } = useAuth()

  const [customChildAwb, setCustomChildAwb] = useState('')
  const [boxCountInput, setBoxCountInput] = useState<number | null>(null)
  const [transitionReason, setTransitionReason] = useState('')
  const [holdReason, setHoldReason] = useState('')
  const [holdDays, setHoldDays] = useState(2)
  const [releaseReason, setReleaseReason] = useState('')
  const [releaseState, setReleaseState] = useState('AT_HUB')
  const [splitReason, setSplitReason] = useState('')
  const [issuedLink, setIssuedLink] = useState<ConfirmationLinkOut | null>(null)
  const [addrResolveNote, setAddrResolveNote] = useState('')

  const q = useQuery({ queryKey: ['shipment', id], queryFn: () => getShipment(id) })
  const auditQ = useQuery({
    queryKey: ['auditLogs', 'shipment', id],
    queryFn: () => getAuditLogs({ shipment_id: id, limit: 50 }),
    enabled: Boolean(id),
  })
  const recQ = useQuery({
    queryKey: ['recommendations', 'detail', id],
    queryFn: () => getRecommendations({ shipment_id: id, status: 'pending', auto_generate: true }),
    enabled: Boolean(id),
  })
  const contactQ = useQuery({
    queryKey: ['contacts', 'detail', id],
    queryFn: () => getContacts({ shipment_id: id, limit: 20 }),
    enabled: Boolean(id),
  })
  const shapQ = useQuery({
    queryKey: ['shap', 'detail', id],
    queryFn: () => getShipmentShap(id),
    enabled: Boolean(id),
  })
  const flowQ = useQuery({
    queryKey: ['decisionFlow', id],
    queryFn: () => getShipmentDecisionFlow(id, 'hybrid'),
    enabled: Boolean(id),
  })

  const refreshAll = () => {
    qc.invalidateQueries({ queryKey: ['shipment', id] })
    qc.invalidateQueries({ queryKey: ['decisionFlow', id] })
    qc.invalidateQueries({ queryKey: ['auditLogs'] })
    qc.invalidateQueries({ queryKey: ['recommendations'] })
    qc.invalidateQueries({ queryKey: ['contacts'] })
    qc.invalidateQueries({ queryKey: ['analyticsOverview'] })
    qc.invalidateQueries({ queryKey: ['shipments'] })
    qc.invalidateQueries({ queryKey: ['batches'] })
    qc.invalidateQueries({ queryKey: ['batchDetail'] })
    qc.invalidateQueries({ queryKey: ['summary'] })
  }

  const applyRecMut = useMutation({
    mutationFn: (recId: string) => applyRecommendation(recId, {}),
    onSuccess: (res) => {
      refreshAll()
      pushToast({
        tone: 'success',
        title: 'AI Recommendation Applied',
        detail: `State updated to ${res.lifecycle_state}`,
      })
    },
    onError: (err: Error) =>
      pushToast({ tone: 'error', title: 'Could not apply AI recommendation', detail: err.message }),
  })

  const simContactMut = useMutation({
    mutationFn: (channel: string) => simulateContact({ shipment_id: id, channel }),
    onSuccess: (c) => {
      refreshAll()
      pushToast({
        tone: c.response === 'confirmed' ? 'success' : c.response === 'declined_early' ? 'warn' : 'info',
        title: `${c.channel.toUpperCase()} → ${c.response.toUpperCase()}`,
        detail: `Resulting state: ${c.lifecycle_state}`,
      })
    },
    onError: (err: Error) =>
      pushToast({ tone: 'error', title: 'Outreach simulation failed', detail: err.message }),
  })

  const issueLinkMut = useMutation({
    mutationFn: () =>
      issueConfirmationLink({
        shipment_id: id,
        channel: 'whatsapp',
        base_url: window.location.origin,
      }),
    onSuccess: (linkRes) => {
      setIssuedLink(linkRes)
      refreshAll()
      pushToast({
        tone: 'success',
        title: 'Signed confirmation link generated',
        detail: `Expires ${linkRes.expires_at.replace('T', ' ').slice(0, 16)} UTC`,
      })
    },
    onError: (err: Error) =>
      pushToast({ tone: 'error', title: 'Could not issue confirmation link', detail: err.message }),
  })

  const addPieceMut = useMutation({
    mutationFn: () =>
      addShipmentPiece(id, { child_awb: customChildAwb.trim() || undefined }),
    onSuccess: (p) => {
      setCustomChildAwb('')
      refreshAll()
      pushToast({ tone: 'success', title: `Added piece ${p.child_awb}` })
    },
    onError: (err: Error) =>
      pushToast({ tone: 'error', title: 'Add piece failed', detail: err.message }),
  })

  const syncBoxesMut = useMutation({
    mutationFn: (count: number) => updateExpectedBoxes(id, { expected_box_count: count }),
    onSuccess: (pieces) => {
      setBoxCountInput(null)
      refreshAll()
      pushToast({ tone: 'info', title: `Synced expected boxes to ${pieces.length}` })
    },
    onError: (err: Error) =>
      pushToast({ tone: 'error', title: 'Sync failed', detail: err.message }),
  })

  const removePieceMut = useMutation({
    mutationFn: (pieceId: string) => removeShipmentPiece(id, pieceId),
    onSuccess: () => {
      refreshAll()
      pushToast({ tone: 'info', title: 'Removed unscanned child piece' })
    },
    onError: (err: Error) =>
      pushToast({ tone: 'error', title: 'Remove piece blocked', detail: err.message }),
  })

  const transitionMut = useMutation({
    mutationFn: (targetState: string) =>
      transitionShipmentState(id, {
        target_state: targetState,
        reason: transitionReason.trim() || undefined,
      }),
    onSuccess: (updated) => {
      setTransitionReason('')
      refreshAll()
      pushToast({
        tone: 'info',
        title: `State → ${updated.lifecycle_state}`,
        detail: `${updated.master_awb} updated cleanly`,
      })
    },
    onError: (err: Error) =>
      pushToast({ tone: 'error', title: 'Transition blocked', detail: err.message }),
  })

  const holdMut = useMutation({
    mutationFn: () => hardHoldShipment(id, { reason: holdReason, hold_days: holdDays }),
    onSuccess: (updated) => {
      setHoldReason('')
      refreshAll()
      pushToast({
        tone: 'warn',
        title: `Hard Hold · ${updated.master_awb}`,
        detail: `Held until ${updated.hold_until}`,
      })
    },
    onError: (err: Error) =>
      pushToast({ tone: 'error', title: 'Hard Hold failed', detail: err.message }),
  })

  const releaseMut = useMutation({
    mutationFn: () =>
      releaseHoldShipment(id, { reason: releaseReason, target_state: releaseState }),
    onSuccess: (updated) => {
      setReleaseReason('')
      refreshAll()
      pushToast({
        tone: 'success',
        title: `Hold released → ${updated.lifecycle_state}`,
      })
    },
    onError: (err: Error) =>
      pushToast({ tone: 'error', title: 'Release failed', detail: err.message }),
  })

  const splitMut = useMutation({
    mutationFn: () => splitDispatchShipment(id, { override_reason: splitReason }),
    onSuccess: (updated) => {
      setSplitReason('')
      refreshAll()
      pushToast({
        tone: 'success',
        title: 'Authorized Split Dispatch',
        detail: `${updated.pieces_scanned}/${updated.pieces_expected} boxes cleared → ${updated.lifecycle_state}`,
      })
    },
    onError: (err: Error) =>
      pushToast({ tone: 'error', title: 'Split dispatch denied', detail: err.message }),
  })

  const schedMut = useMutation({
    mutationFn: (payload: {
      customer_type?: string
      sunday_delivery_allowed?: boolean
      accepts_heavy_deliveries?: boolean
    }) => updateCustomerSchedule(q.data!.customer.customer_id, payload),
    onSuccess: (updated) => {
      refreshAll()
      pushToast({
        tone: 'success',
        title: `Schedule updated (${updated.customer_type})`,
        detail: `Sunday: ${updated.sunday_delivery_allowed ? 'Allowed' : 'Closed'} · Heavy: ${updated.accepts_heavy_deliveries ? 'Allowed' : 'Restricted'}`,
      })
    },
    onError: (err: Error) =>
      pushToast({ tone: 'error', title: 'Schedule update failed', detail: err.message }),
  })

  const resolveAddrMut = useMutation({
    mutationFn: (action: 'approve_reroute' | 'transfer_hub' | 'keep_original') =>
      resolveAddressChange(id, {
        action,
        reason: addrResolveNote.trim() || `Supervisor ${action.replaceAll('_', ' ')} decision`,
      }),
    onSuccess: (updated) => {
      setAddrResolveNote('')
      refreshAll()
      pushToast({
        tone: 'success',
        title: `Address change resolved (${updated.address_change_status ?? 'none'})`,
        detail: `Current PIN: ${updated.customer.pincode} · State: ${updated.lifecycle_state}`,
      })
    },
    onError: (err: Error) =>
      pushToast({ tone: 'error', title: 'Address resolution failed', detail: err.message }),
  })

  const s = q.data
  const isTerminal = s
    ? ['DISPATCHED', 'SPLIT_DISPATCHED', 'DELIVERED'].includes(s.lifecycle_state)
    : false
  const canSplit = Boolean(
    s &&
      !isTerminal &&
      s.lifecycle_state !== 'HELD' &&
      !s.split_authorized &&
      s.pieces_expected > 1 &&
      s.pieces_scanned > 0 &&
      s.pieces_scanned < s.pieces_expected
  )

  return (
    <div className="page">
      <Link to="/shipments" className="back">
        ← Back to freight queue
      </Link>

      {q.isLoading && <div className="empty">Loading shipment…</div>}
      {q.error && <div className="error">Shipment could not be loaded.</div>}

      {s && (
        <>
          <div className="heading">
            <div>
              <small className="eyebrow">
                MASTER AWB PROFILE · {s.shipment_id}
                {s.dispatch_batch_id ? ` · ${s.dispatch_batch_id}` : ''}
              </small>
              <h1>{s.master_awb}</h1>
              <p>
                {s.customer.name} · {s.customer.customer_type} · {s.customer.pincode}
              </p>
            </div>
            <div className="head-actions">
              <button
                type="button"
                className="btn"
                onClick={() =>
                  void downloadAuthenticatedFile(
                    getShipmentLabelPdfPath(s.shipment_id),
                    `smartlm_${s.master_awb.toLowerCase()}_labels.pdf`
                  ).catch((err: Error) =>
                    pushToast({ tone: 'error', title: 'Label export failed', detail: err.message })
                  )
                }
              >
                <Printer size={14} /> Print Labels (PDF)
              </button>
              {s.split_authorized && (
                <span className="state warn">
                  SPLIT AUTH ({s.split_dispatched_boxes ?? s.pieces_scanned}/{s.pieces_expected})
                </span>
              )}
              <span className={stateBadgeClass(s.lifecycle_state)}>
                {s.lifecycle_state.replaceAll('_', ' ')}
              </span>
            </div>
          </div>

          <div className="details">
            <div className="panel">
              <small>CARRIER &amp; MULTI-HUB TELEMETRY</small>
              {[
                ['Carrier Partner', (s.carrier_code ?? 'generic').toUpperCase()],
                ['Current Warehouse / Hub', s.current_hub_id ?? s.dispatch_center],
                ['Order #', s.order_id],
                ['Promised / Expected date', s.promised_date],
                ['Incoming date', s.hub_arrival_date],
                ['Internal Promise / SLA', s.sla_deadline],
                ['City / Region / PIN', `${s.city} · ${s.region} · ${s.pincode}`],
                ['Dispatch Center', s.dispatch_center],
                ['In Center / Parent Hub', `${s.in_center} / ${s.parent_dispatch_center}`],
                ['Current Status / Type', `${s.current_status} (${s.status_type})`],
                ['NSL Current Code', s.nsl_current_code],
                ['NSL Scan Trail', s.nsl_codes],
                ['Remarks', s.remarks],
                ['Payment / Amount', `${s.payment_mode === 'cod' ? 'COD' : 'Pre-paid'} · ₹${s.order_value}${s.cod_amount > 0 ? ` (COD ₹${s.cod_amount})` : ''}`],
                ['Dispatch batch', s.dispatch_batch_id ?? 'Unassigned'],
                [
                  'Hold status',
                  s.hold_until ? `Until ${s.hold_until} (${s.hold_reason ?? 'Held'})` : 'None',
                ],
                ['DWS Weight / Dimensions', `${s.dws_weight_g} g (${s.weight_kg} kg) · ${s.dimensions_cm}`],
                ['MoT / Billing Mode', `${s.mot_of_transport} / ${s.billing_mode}`],
                ['Package Contents', s.package_contents],
              ].map(([k, v]) => (
                <p className="detailrow" key={k}>
                  <span>{k}</span>
                  <b>{v}</b>
                </p>
              ))}
            </div>

            <div className="panel">
              <small>CUSTOMER RECEIVING PROFILE</small>
              {[
                ['Customer type', s.customer.customer_type],
                [
                  'Receiving days',
                  s.customer.receiving_days
                    .map((d) => ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'][d])
                    .join(', '),
                ],
                [
                  'Sunday / Heavy OK',
                  `${(s.customer.sunday_delivery_allowed ?? s.customer.receiving_days.includes(6)) ? 'Sunday Open' : 'No Sunday'} · ${s.customer.accepts_heavy_deliveries ? 'Heavy OK' : 'Dock Coord'}`,
                ],
                ['Accepts early', s.customer.accepts_early_delivery],
                ['Preferred window', s.customer.preferred_time_window],
                ['Historical attempts', String(s.attempts.length)],
                ['Expected pieces', String(s.pieces_expected)],
                ['Scanned pieces', String(s.pieces_scanned)],
                [
                  'Split authorized',
                  s.split_authorized ? `Yes (${s.split_authorized_by ?? 'supervisor'})` : 'No',
                ],
              ].map(([k, v]) => (
                <p className="detailrow" key={k}>
                  <span>{k}</span>
                  <b>{v}</b>
                </p>
              ))}
              {canSupervise && (
                <div className="pills mt-sm">
                  {(['B2C', 'B2B', 'B2BC', 'B2BR', 'B2BRC'] as const).map((seg) => (
                    <button
                      key={seg}
                      type="button"
                      className={s.customer.customer_type === seg ? 'pill active' : 'pill'}
                      disabled={schedMut.isPending}
                      onClick={() => schedMut.mutate({ customer_type: seg })}
                    >
                      {seg}
                    </button>
                  ))}
                  <button
                    type="button"
                    className="btn xs"
                    disabled={schedMut.isPending}
                    onClick={() =>
                      schedMut.mutate({
                        sunday_delivery_allowed: !(
                          s.customer.sunday_delivery_allowed ?? s.customer.receiving_days.includes(6)
                        ),
                      })
                    }
                  >
                    {(s.customer.sunday_delivery_allowed ?? s.customer.receiving_days.includes(6))
                      ? 'Disable Sunday'
                      : 'Allow Sunday'}
                  </button>
                </div>
              )}
            </div>
          </div>

          {(s.address_change_status === 'pending_reroute' ||
            s.address_change_status === 'hub_transfer_required') && (
            <div className="panel error">
              <div className="inspector-card-head">
                <small>ADDRESS A → B REROUTE ALERT ({s.address_change_status.toUpperCase()})</small>
                <span className="bad">{s.pincode} → {s.requested_pincode ?? 'NEW PIN'}</span>
              </div>
              <p className="mt-sm">
                Customer requested delivery at <b>{s.requested_address ?? 'Address B'}</b>
                {s.requested_pincode ? ` (PIN ${s.requested_pincode})` : ''}. Resolve before FE departs.
              </p>
              {canSupervise && !isTerminal && (
                <div className="inline-controls mt-sm">
                  <input
                    className="input-grow"
                    value={addrResolveNote}
                    onChange={(e) => setAddrResolveNote(e.target.value)}
                    placeholder="Resolution note for audit trail…"
                  />
                  <button
                    type="button"
                    className="btn xs primary"
                    disabled={resolveAddrMut.isPending}
                    onClick={() => resolveAddrMut.mutate('approve_reroute')}
                  >
                    Approve Address B Reroute
                  </button>
                  <button
                    type="button"
                    className="btn xs"
                    disabled={resolveAddrMut.isPending}
                    onClick={() => resolveAddrMut.mutate('transfer_hub')}
                  >
                    Hold for Hub Transfer
                  </button>
                  <button
                    type="button"
                    className="btn xs"
                    disabled={resolveAddrMut.isPending}
                    onClick={() => resolveAddrMut.mutate('keep_original')}
                  >
                    Keep Address A
                  </button>
                </div>
              )}
            </div>
          )}

          {flowQ.data && (
            <div className="panel">
              <div className="inspector-card-head">
                <small>UNIFIED SMARTLM DECISION PIPELINE (AVAILABILITY → CONFIRMATION → RTO → CV → SLA)</small>
                <span className="good">{flowQ.data.action} ({flowQ.data.readiness_score}/100)</span>
              </div>
              {flowQ.data.decision_summary && (
                <p className="mt-sm">{flowQ.data.decision_summary}</p>
              )}
              <div className="mix-grid mt-sm">
                <div className="mix-cell">
                  <small>1. AVAILABILITY / SEGMENT</small>
                  <b>
                    {flowQ.data.evidence.availability.customer_segment} ·{' '}
                    {flowQ.data.evidence.availability.receives_today ? 'OPEN TODAY' : 'CLOSED'}
                  </b>
                  <small>
                    {flowQ.data.evidence.availability.is_heavy
                      ? `Heavy ${flowQ.data.evidence.availability.weight_kg}kg (Confirm req.)`
                      : `Weight ${flowQ.data.evidence.availability.weight_kg}kg`}
                  </small>
                </div>
                <div className="mix-cell">
                  <small>2. DEDICATED RTO RISK</small>
                  <b>
                    {flowQ.data.evidence.rto_prediction.rto_probability_pct ?? '—'}% (
                    {flowQ.data.evidence.rto_prediction.risk_tier.toUpperCase()})
                  </b>
                  <small>
                    {flowQ.data.evidence.rto_prediction.risk_factors[0] ?? 'Low historical RTO risk'}
                  </small>
                </div>
                <div className="mix-cell">
                  <small>3. DAMAGE / SLA &amp; PIECES</small>
                  <b>
                    {flowQ.data.evidence.damage_inspection.condition_grade} ·{' '}
                    {flowQ.data.evidence.dispatch_integrity.pieces_scanned}/
                    {flowQ.data.evidence.dispatch_integrity.pieces_expected}
                  </b>
                  <small>{flowQ.data.evidence.aging_sla.aging_rule_summary}</small>
                </div>
              </div>
            </div>
          )}

          <section>
            <div className="sectionhead">
              <div>
                <small className="eyebrow">MASTER / CHILD PIECE MANAGEMENT</small>
                <h2>
                  Child pieces ({s.pieces_scanned}/{s.pieces_expected} scanned)
                </h2>
              </div>
              {canSupervise && !isTerminal && (
                <div className="inline-controls">
                  <input
                    className="input-sm input-num"
                    type="number"
                    min={1}
                    max={50}
                    value={boxCountInput ?? s.expected_box_count}
                    onChange={(e) => setBoxCountInput(Number(e.target.value))}
                  />
                  <button
                    type="button"
                    className="btn xs"
                    onClick={() => syncBoxesMut.mutate(boxCountInput ?? s.expected_box_count)}
                    disabled={syncBoxesMut.isPending}
                  >
                    Sync expected boxes
                  </button>
                  <input
                    className="input-sm"
                    value={customChildAwb}
                    onChange={(e) => setCustomChildAwb(e.target.value)}
                    placeholder="Optional child AWB"
                  />
                  <button
                    type="button"
                    className="btn xs primary"
                    onClick={() => addPieceMut.mutate()}
                    disabled={addPieceMut.isPending}
                  >
                    <Plus size={12} /> Add piece
                  </button>
                </div>
              )}
            </div>
            <div className="pieces">
              {s.pieces.map((p) => (
                <div className="piece" key={p.piece_id}>
                  <Boxes size={16} />
                  <div>
                    <b>{p.child_awb}</b>
                    <small>
                      Piece #{p.piece_number}
                      {p.current_warehouse ? ` · ${p.current_warehouse}` : ''}
                    </small>
                  </div>
                  <span className={p.scan_status === 'scanned' ? 'good' : 'bad'}>
                    {p.scan_status}
                  </span>
                  {canSupervise && !isTerminal && p.scan_status !== 'scanned' && s.pieces.length > 1 && (
                    <button
                      type="button"
                      className="icon-btn"
                      title="Remove unscanned piece"
                      onClick={() => removePieceMut.mutate(p.piece_id)}
                      disabled={removePieceMut.isPending}
                    >
                      <Trash2 size={14} />
                    </button>
                  )}
                </div>
              ))}
            </div>
          </section>

          <section className="details">
            <div className="panel">
              <small>BACKEND-ENFORCED STATE TRANSITIONS</small>
              <div className="stack">
                <label className="field-inline">
                  <span>Authenticated Operator</span>
                  <input value={`${user?.username ?? '—'} (${user?.role.toUpperCase() ?? 'USER'})`} readOnly />
                </label>
                <label className="field-inline">
                  <span>Transition reason</span>
                  <input
                    value={transitionReason}
                    onChange={(e) => setTransitionReason(e.target.value)}
                    placeholder="Optional audit reason"
                  />
                </label>
                <div className="pills">
                  {s.allowed_transitions.length === 0 ? (
                    <small>Terminal state — no further transitions permitted.</small>
                  ) : (
                    s.allowed_transitions.map((nextState) => (
                      <button
                        key={nextState}
                        type="button"
                        className="btn xs"
                        onClick={() => transitionMut.mutate(nextState)}
                        disabled={!canSupervise || transitionMut.isPending}
                      >
                        → {nextState.replaceAll('_', ' ')}
                      </button>
                    ))
                  )}
                </div>
              </div>
            </div>

            <div className="panel">
              <small>HARD HOLD &amp; AUTHORIZED SPLIT DISPATCH</small>
              {!isTerminal && s.lifecycle_state !== 'HELD' && (
                <form
                  className="stack"
                  onSubmit={(e) => {
                    e.preventDefault()
                    holdMut.mutate()
                  }}
                >
                  <div className="inline-controls">
                    <input
                      required
                      className="input-grow"
                      value={holdReason}
                      onChange={(e) => setHoldReason(e.target.value)}
                      placeholder="Hard Hold reason (detaches from open batch)"
                    />
                    <input
                      type="number"
                      className="input-num"
                      min={1}
                      max={5}
                      value={holdDays}
                      onChange={(e) => setHoldDays(Number(e.target.value))}
                    />
                    <button type="submit" className="btn xs warn" disabled={!canSupervise || holdMut.isPending}>
                      <Lock size={12} /> Hard Hold
                    </button>
                  </div>
                </form>
              )}

              {s.lifecycle_state === 'HELD' && (
                <form
                  className="stack"
                  onSubmit={(e) => {
                    e.preventDefault()
                    releaseMut.mutate()
                  }}
                >
                  <div className="inline-controls">
                    <input
                      required
                      className="input-grow"
                      value={releaseReason}
                      onChange={(e) => setReleaseReason(e.target.value)}
                      placeholder="Release hold reason"
                    />
                    <select
                      className="select-sm"
                      value={releaseState}
                      onChange={(e) => setReleaseState(e.target.value)}
                    >
                      <option value="AT_HUB">AT_HUB</option>
                      <option value="CUSTOMER_CONFIRMED">CUSTOMER_CONFIRMED</option>
                    </select>
                    <button type="submit" className="btn xs primary" disabled={!canSupervise || releaseMut.isPending}>
                      <Unlock size={12} /> Release Hold
                    </button>
                  </div>
                </form>
              )}

              {canSplit && (
                <form
                  className="stack mt-sm"
                  onSubmit={(e) => {
                    e.preventDefault()
                    splitMut.mutate()
                  }}
                >
                  <div className="inline-controls">
                    <input
                      required
                      className="input-grow"
                      value={splitReason}
                      onChange={(e) => setSplitReason(e.target.value)}
                      placeholder={`Split override reason (${s.pieces_scanned}/${s.pieces_expected} scanned)`}
                    />
                    <button type="submit" className="btn xs primary" disabled={!canSupervise || splitMut.isPending}>
                      <Split size={12} /> Authorize Split Dispatch
                    </button>
                  </div>
                </form>
              )}

              {!canSplit && !isTerminal && s.lifecycle_state !== 'HELD' && (
                <p className="muted-note">
                  <ShieldAlert size={13} /> Split dispatch activates when a multi-piece load has partial scans (1 to{' '}
                  {Math.max(1, s.pieces_expected - 1)} boxes).
                </p>
              )}
            </div>
          </section>

          <section className="details">
            <div className="panel">
              <div className="inspector-card-head">
                <small>PHASE 3 · AI DECISION ENGINE</small>
                <Sparkles size={14} />
              </div>
              {recQ.data?.[0] ? (
                <div className="stack">
                  <div className="inspector-status-row">
                    <span className="mono-chip">{recQ.data[0].action}</span>
                    <span className="good">Readiness {recQ.data[0].readiness_score}/100</span>
                    <span className="state">
                      ML {Math.round((recQ.data[0].predicted_probability ?? 0) * 100)}%
                    </span>
                    <span className="age mid">{recQ.data[0].urgency.toUpperCase()}</span>
                  </div>
                  <div className="pills">
                    {recQ.data[0].reason_codes.map((code) => (
                      <span key={code} className="mono-chip">
                        {code}
                      </span>
                    ))}
                  </div>
                  {shapQ.data && (
                    <div className="feature-list">
                      <small className="eyebrow">
                        <Brain size={12} /> TOP SHAP DRIVERS (BASE {shapQ.data.base_probability_pct}% →{' '}
                        {shapQ.data.final_probability_pct}%)
                      </small>
                      {shapQ.data.contributions.slice(0, 4).map((c) => (
                        <div key={c.feature} className="feature-head">
                          <span>{c.label}</span>
                          <b className={c.direction === 'positive' ? 'good' : 'bad'}>
                            {c.prob_delta_pct >= 0 ? `+${c.prob_delta_pct}%` : `${c.prob_delta_pct}%`}
                          </b>
                        </div>
                      ))}
                    </div>
                  )}
                  {!isTerminal && (
                    <div className="row-actions">
                      <button
                        type="button"
                        className="btn xs primary"
                        onClick={() => applyRecMut.mutate(recQ.data![0].recommendation_id)}
                        disabled={!canSupervise || applyRecMut.isPending}
                      >
                        <Check size={12} /> Accept &amp; Apply {recQ.data[0].action}
                      </button>
                    </div>
                  )}
                </div>
              ) : (
                <p className="muted-note">No pending AI recommendation for this load.</p>
              )}
            </div>

            <div className="panel">
              <div className="inspector-card-head">
                <small>CUSTOMER CONTACT SIMULATOR &amp; LOG</small>
                <MessageSquare size={14} />
              </div>
              {!isTerminal && (
                <div className="pills">
                  {(['whatsapp', 'ivr', 'sms'] as const).map((ch) => (
                    <button
                      key={ch}
                      type="button"
                      className="btn xs"
                      onClick={() => simContactMut.mutate(ch)}
                      disabled={!canSupervise || simContactMut.isPending}
                    >
                      <MessageSquare size={12} /> Simulate {ch.toUpperCase()}
                    </button>
                  ))}
                  <button
                    type="button"
                    className="btn xs primary"
                    onClick={() => issueLinkMut.mutate()}
                    disabled={!canSupervise || issueLinkMut.isPending}
                  >
                    <Link2 size={12} /> {issueLinkMut.isPending ? 'Issuing…' : 'Issue Signed Link'}
                  </button>
                </div>
              )}
              {issuedLink && (
                <div className="audit-mini-item mt-sm">
                  <b>Signed link ready ({issuedLink.token_id})</b>
                  <small className="mono">{issuedLink.confirmation_url}</small>
                  <div className="pills mt-sm">
                    <Link
                      to={`/confirm/${issuedLink.confirmation_token}`}
                      target="_blank"
                      rel="noreferrer"
                      className="btn xs"
                    >
                      Open Customer Prompt
                    </Link>
                  </div>
                </div>
              )}
              {(contactQ.data ?? []).length === 0 ? (
                <p className="muted-note">No customer outreach logged for this load yet.</p>
              ) : (
                <div className="audit-mini-list mt-sm">
                  {(contactQ.data ?? []).slice(0, 5).map((c) => (
                    <div key={c.contact_id} className="audit-mini-item">
                      <b>
                        {c.channel.toUpperCase()} · {c.response.toUpperCase()}
                      </b>
                      <small>
                        {c.contact_time.replace('T', ' ')}
                        {c.requested_date ? ` · Requested ${c.requested_date}` : ''}
                      </small>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </section>

          <section>
            <div className="sectionhead">
              <div>
                <small className="eyebrow">SUPERVISOR AUDIT TRAIL</small>
                <h2>Shipment audit history</h2>
              </div>
              <small>{(auditQ.data ?? []).length} EVENTS</small>
            </div>
            <div className="tablebox">
              <table>
                <thead>
                  <tr>
                    <th>TIMESTAMP</th>
                    <th>ACTION</th>
                    <th>ACTOR</th>
                    <th>TRANSITION</th>
                    <th>REASON</th>
                  </tr>
                </thead>
                <tbody>
                  {(auditQ.data ?? []).length === 0 ? (
                    <tr>
                      <td colSpan={5} className="empty">
                        No audit events recorded for this shipment yet.
                      </td>
                    </tr>
                  ) : (
                    (auditQ.data ?? []).map((log) => (
                      <tr key={log.audit_id}>
                        <td className="mono">{log.timestamp.replace('T', ' ')}</td>
                        <td>
                          <span className="state">{log.supervisor_action}</span>
                        </td>
                        <td>{log.actor}</td>
                        <td className="mono">
                          {log.from_state || log.to_state
                            ? `${log.from_state ?? '—'} → ${log.to_state ?? '—'}`
                            : '—'}
                        </td>
                        <td>{log.override_reason ?? '—'}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </div>
  )
}
