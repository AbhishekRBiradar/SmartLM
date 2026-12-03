import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowUpRight,
  Boxes,
  Check,
  Lock,
  MessageSquare,
  Printer,
  ShieldAlert,
  Sparkles,
  Split,
  Unlock,
  X,
} from 'lucide-react'
import {
  applyRecommendation,
  downloadAuthenticatedFile,
  getAuditLogs,
  getRecommendations,
  getShipment,
  getShipmentLabelPdfPath,
  hardHoldShipment,
  releaseHoldShipment,
  simulateContact,
  splitDispatchShipment,
  transitionShipmentState,
} from '../api'
import { useAuth } from './AuthContext'
import { useToast } from './ToastContext'

export function stateBadgeClass(state: string): string {
  if (state === 'READY_FOR_DISPATCH' || state === 'DISPATCHED' || state === 'DELIVERED') {
    return 'state ok'
  }
  if (state === 'DISPATCH_BLOCKED') return 'state danger'
  if (state === 'HELD' || state === 'SPLIT_DISPATCHED') return 'state warn'
  return 'state'
}

export function ShipmentInspector({
  shipmentId,
  onClose,
}: {
  shipmentId: string | null
  onClose: () => void
}) {
  const qc = useQueryClient()
  const { pushToast } = useToast()
  const { user, canSupervise } = useAuth()
  const [reason, setReason] = useState('')
  const [holdDays, setHoldDays] = useState(2)

  const detailQ = useQuery({
    queryKey: ['shipment', shipmentId],
    queryFn: () => getShipment(shipmentId!),
    enabled: Boolean(shipmentId),
  })

  const auditQ = useQuery({
    queryKey: ['auditLogs', 'inspector', shipmentId],
    queryFn: () => getAuditLogs({ shipment_id: shipmentId!, limit: 6 }),
    enabled: Boolean(shipmentId),
  })

  const recQ = useQuery({
    queryKey: ['recommendations', 'inspector', shipmentId],
    queryFn: () => getRecommendations({ shipment_id: shipmentId!, status: 'pending', auto_generate: true }),
    enabled: Boolean(shipmentId),
  })

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ['shipment', shipmentId] })
    qc.invalidateQueries({ queryKey: ['shipments'] })
    qc.invalidateQueries({ queryKey: ['summary'] })
    qc.invalidateQueries({ queryKey: ['batches'] })
    qc.invalidateQueries({ queryKey: ['batchDetail'] })
    qc.invalidateQueries({ queryKey: ['auditLogs'] })
    qc.invalidateQueries({ queryKey: ['recommendations'] })
    qc.invalidateQueries({ queryKey: ['contacts'] })
    qc.invalidateQueries({ queryKey: ['analyticsOverview'] })
  }

  const applyRecMut = useMutation({
    mutationFn: (recId: string) => applyRecommendation(recId, {}),
    onSuccess: (res) => {
      invalidate()
      pushToast({
        tone: 'success',
        title: 'AI Recommendation Applied',
        detail: `Load transitioned to ${res.lifecycle_state}`,
      })
    },
    onError: (err: Error) =>
      pushToast({ tone: 'error', title: 'Could not apply AI action', detail: err.message }),
  })

  const contactMut = useMutation({
    mutationFn: (channel: string) =>
      simulateContact({ shipment_id: shipmentId!, channel }),
    onSuccess: (c) => {
      invalidate()
      pushToast({
        tone: c.response === 'confirmed' ? 'success' : c.response === 'declined_early' ? 'warn' : 'info',
        title: `${c.channel.toUpperCase()} → ${c.response.toUpperCase()}`,
        detail: `State: ${c.lifecycle_state}${c.requested_date ? ` · Date: ${c.requested_date}` : ''}`,
      })
    },
    onError: (err: Error) =>
      pushToast({ tone: 'error', title: 'Outreach simulation failed', detail: err.message }),
  })

  const transitionMut = useMutation({
    mutationFn: (targetState: string) =>
      transitionShipmentState(shipmentId!, {
        target_state: targetState,
        reason: reason.trim() || undefined,
      }),
    onSuccess: (updated) => {
      setReason('')
      invalidate()
      pushToast({
        tone: 'info',
        title: `${updated.master_awb} → ${updated.lifecycle_state}`,
        detail: `State updated by ${user?.username ?? 'operator'}`,
      })
    },
    onError: (err: Error) => {
      pushToast({ tone: 'error', title: 'Transition blocked', detail: err.message })
    },
  })

  const holdMut = useMutation({
    mutationFn: () =>
      hardHoldShipment(shipmentId!, {
        reason: reason.trim() || 'Operational hold from command inspector',
        hold_days: holdDays,
      }),
    onSuccess: (updated) => {
      setReason('')
      invalidate()
      pushToast({
        tone: 'warn',
        title: `Hard Hold applied to ${updated.master_awb}`,
        detail: `Held until ${updated.hold_until} · detached from open batch`,
      })
    },
    onError: (err: Error) => {
      pushToast({ tone: 'error', title: 'Hard Hold failed', detail: err.message })
    },
  })

  const releaseMut = useMutation({
    mutationFn: () =>
      releaseHoldShipment(shipmentId!, {
        reason: reason.trim() || 'Hold cleared by supervisor',
        target_state: 'AT_HUB',
      }),
    onSuccess: (updated) => {
      setReason('')
      invalidate()
      pushToast({
        tone: 'success',
        title: `Released ${updated.master_awb}`,
        detail: `Returned to ${updated.lifecycle_state}`,
      })
    },
    onError: (err: Error) => {
      pushToast({ tone: 'error', title: 'Release failed', detail: err.message })
    },
  })

  const splitMut = useMutation({
    mutationFn: () =>
      splitDispatchShipment(shipmentId!, {
        override_reason: reason.trim(),
      }),
    onSuccess: (updated) => {
      setReason('')
      invalidate()
      pushToast({
        tone: 'success',
        title: `Split Dispatch Authorized`,
        detail: `${updated.master_awb} (${updated.pieces_scanned}/${updated.pieces_expected} boxes)`,
      })
    },
    onError: (err: Error) => {
      pushToast({ tone: 'error', title: 'Split dispatch denied', detail: err.message })
    },
  })

  if (!shipmentId) {
    return (
      <aside className="inspector-rail empty-rail">
        <div className="inspector-placeholder">
          <Boxes size={22} />
          <b>SELECT A LOAD</b>
          <small>
            Click any Master AWB row in the queue to inspect child pieces, box scan completeness, Hard Hold, or Split Dispatch controls.
          </small>
        </div>
      </aside>
    )
  }

  const s = detailQ.data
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
  const pct = s ? Math.round((s.pieces_scanned / Math.max(1, s.pieces_expected)) * 100) : 0

  return (
    <aside className="inspector-rail open" key={shipmentId}>
      <div className="inspector-head">
        <div>
          <small className="eyebrow">LOAD_INSPECTOR · {s?.shipment_id ?? shipmentId}</small>
          <h3>{s?.master_awb ?? 'Loading…'}</h3>
        </div>
        <button type="button" className="icon-btn" onClick={onClose} aria-label="Close inspector">
          <X size={14} />
        </button>
      </div>

      {detailQ.isLoading && <div className="empty">Loading load telemetry…</div>}
      {detailQ.error && <div className="error">Could not load shipment details.</div>}

      {s && (
        <div className="inspector-body">
          <div className="inspector-status-row">
            <span className={stateBadgeClass(s.lifecycle_state)}>
              {s.lifecycle_state.replaceAll('_', ' ')}
            </span>
            {s.dispatch_batch_id && <span className="mono-chip">{s.dispatch_batch_id}</span>}
            {s.split_authorized && <span className="state warn">SPLIT AUTH</span>}
          </div>

          <div className="inspector-card">
            <small>CUSTOMER &amp; SLA</small>
            <p className="detailrow">
              <span>Customer</span>
              <b>
                {s.customer.name} ({s.customer.customer_type})
              </b>
            </p>
            <p className="detailrow">
              <span>Pincode / Window</span>
              <b>
                {s.customer.pincode} · {s.customer.preferred_time_window}
              </b>
            </p>
            <p className="detailrow">
              <span>Promised / SLA</span>
              <b>
                {s.promised_date} / {s.sla_deadline}
              </b>
            </p>
            <p className="detailrow">
              <span>Payment</span>
              <b>
                {s.payment_mode === 'cod' ? 'COD' : 'Pre-paid'} · ₹{s.order_value}
                {s.cod_amount > 0 ? ` (COD ₹${s.cod_amount})` : ''}
              </b>
            </p>
            <p className="detailrow">
              <span>Dispatch Center</span>
              <b>{s.dispatch_center}</b>
            </p>
            <p className="detailrow">
              <span>Parent Hub / NSL</span>
              <b>
                {s.parent_dispatch_center} · {s.nsl_current_code}
              </b>
            </p>
            <p className="detailrow">
              <span>DWS Weight / Dim</span>
              <b>
                {s.dws_weight_g} g · {s.dimensions_cm}
              </b>
            </p>
            <p className="detailrow">
              <span>Remarks</span>
              <b>{s.remarks}</b>
            </p>
          </div>

          <div className="inspector-card">
            <div className="inspector-card-head">
              <small>CHILD PIECE COMPLETENESS</small>
              <span className={s.pieces_scanned < s.pieces_expected ? 'bad' : 'good'}>
                {s.pieces_scanned}/{s.pieces_expected}
              </span>
            </div>
            <div className="bar">
              <i
                style={{
                  width: `${pct}%`,
                  background: pct === 100 ? '#00b6a4' : '#e6b95e',
                }}
              />
            </div>
            <div className="inspector-pieces">
              {s.pieces.map((p) => (
                <div key={p.piece_id} className="inspector-piece">
                  <span className="mono">{p.child_awb}</span>
                  <span className={p.scan_status === 'scanned' ? 'good' : 'bad'}>
                    {p.scan_status}
                  </span>
                </div>
              ))}
            </div>
          </div>

          {canSupervise && !isTerminal && (
            <div className="inspector-card">
              <div className="inspector-card-head">
                <small>AI DECISION &amp; CUSTOMER SIM</small>
                <Sparkles size={13} />
              </div>
              {recQ.data?.[0] ? (
                <div className="stack">
                  <div className="inspector-status-row">
                    <span className="mono-chip">{recQ.data[0].action}</span>
                    <span className="good">{recQ.data[0].readiness_score}/100</span>
                    <small className="mono">
                      ML {Math.round((recQ.data[0].predicted_probability ?? 0) * 100)}%
                    </small>
                  </div>
                  <div className="pills">
                    {recQ.data[0].reason_codes.slice(0, 3).map((code) => (
                      <span key={code} className="state">
                        {code}
                      </span>
                    ))}
                  </div>
                  <button
                    type="button"
                    className="btn xs primary"
                    onClick={() => applyRecMut.mutate(recQ.data![0].recommendation_id)}
                    disabled={applyRecMut.isPending}
                  >
                    <Check size={12} /> Apply {recQ.data[0].action}
                  </button>
                </div>
              ) : (
                <small className="muted-note">No pending recommendation — visit Analytics &amp; ML to rescore.</small>
              )}
              <div className="pills mt-sm">
                {(['whatsapp', 'ivr', 'sms'] as const).map((ch) => (
                  <button
                    key={ch}
                    type="button"
                    className="btn xs"
                    onClick={() => contactMut.mutate(ch)}
                    disabled={contactMut.isPending}
                  >
                    <MessageSquare size={11} /> Sim {ch.toUpperCase()}
                  </button>
                ))}
              </div>
            </div>
          )}

          {canSupervise && !isTerminal && (
            <div className="inspector-card">
              <div className="inspector-card-head">
                <small>QUICK OPERATIONAL CONTROLS</small>
                <span className="mono-chip">{user?.username}</span>
              </div>
              <div className="stack">
                <input
                  className="input-sm"
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  placeholder="Reason / override note (required for Hold/Split)"
                />

                <div className="row-actions">
                  {s.lifecycle_state !== 'HELD' ? (
                    <>
                      <input
                        type="number"
                        className="input-sm input-num"
                        min={1}
                        max={5}
                        value={holdDays}
                        onChange={(e) => setHoldDays(Number(e.target.value))}
                      />
                      <button
                        type="button"
                        className="btn xs warn"
                        onClick={() => holdMut.mutate()}
                        disabled={holdMut.isPending}
                      >
                        <Lock size={12} /> Hard Hold
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      className="btn xs primary"
                      onClick={() => releaseMut.mutate()}
                      disabled={releaseMut.isPending}
                    >
                      <Unlock size={12} /> Release Hold
                    </button>
                  )}

                  {canSplit && (
                    <button
                      type="button"
                      className="btn xs primary"
                      onClick={() => {
                        if (reason.trim().length < 3) {
                          pushToast({
                            tone: 'warn',
                            title: 'Reason required',
                            detail: 'Enter a supervisor reason (3+ chars) for Split Dispatch.',
                          })
                          return
                        }
                        splitMut.mutate()
                      }}
                      disabled={splitMut.isPending}
                    >
                      <Split size={12} /> Split Dispatch
                    </button>
                  )}
                </div>

                {s.allowed_transitions.length > 0 && (
                  <div className="pills">
                    {s.allowed_transitions.map((next) => (
                      <button
                        key={next}
                        type="button"
                        className="pill"
                        onClick={() => transitionMut.mutate(next)}
                        disabled={transitionMut.isPending}
                      >
                        → {next.replaceAll('_', ' ')}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}

          <div className="inspector-card">
            <small>RECENT OPS_STREAM</small>
            {(auditQ.data ?? []).length === 0 ? (
              <p className="muted-note">
                <ShieldAlert size={13} /> No audit actions logged for this AWB yet.
              </p>
            ) : (
              <div className="audit-mini-list">
                {(auditQ.data ?? []).map((log) => (
                  <div key={log.audit_id} className="audit-mini-item">
                    <div>
                      <b>{log.supervisor_action}</b>
                      <small>
                        {log.actor} · {log.timestamp.replace('T', ' ')}
                      </small>
                    </div>
                    {log.override_reason && <p>{log.override_reason}</p>}
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="stack">
            <button
              type="button"
              className="btn full-width"
              onClick={() =>
                void downloadAuthenticatedFile(
                  getShipmentLabelPdfPath(s.shipment_id),
                  `smartlm_${s.master_awb.toLowerCase()}_labels.pdf`
                ).catch((err: Error) =>
                  pushToast({ tone: 'error', title: 'Label export failed', detail: err.message })
                )
              }
            >
              <Printer size={14} /> Print 4x6 Parcel Labels (PDF)
            </button>
            <Link className="btn primary full-width" to={`/shipments/${s.shipment_id}`}>
              Open Full Shipment &amp; Piece Console <ArrowUpRight size={14} />
            </Link>
          </div>
        </div>
      )}
    </aside>
  )
}
