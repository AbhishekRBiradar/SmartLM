import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  Boxes,
  CheckCircle2,
  Lock,
  Plus,
  ScanBarcode,
  ShieldAlert,
  Split,
  Trash2,
} from 'lucide-react'
import {
  assignBatchShipments,
  closeBatch,
  createBatch,
  getAuditLogs,
  getBatchDetail,
  getBatches,
  getShipments,
  hardHoldShipment,
  removeBatchShipment,
  resolveScanAnomaly,
  scanBatchBarcode,
  splitDispatchShipment,
  validateBatch,
} from '../api'
import type { BoxScan } from '../types'
import { Metric, stateBadgeClass } from './Dashboard'

function scanOutcomeClass(outcome: string): string {
  if (outcome === 'matched') return 'good'
  if (outcome === 'duplicate') return 'age mid'
  if (outcome === 'excess' || outcome === 'foreign') return 'bad'
  return 'state'
}

export default function DispatchValidationPage() {
  const qc = useQueryClient()
  const [selectedBatchId, setSelectedBatchId] = useState('')
  const [actor, setActor] = useState('supervisor.ops')
  const [barcode, setBarcode] = useState('')
  const [lastScan, setLastScan] = useState<BoxScan | null>(null)
  const [overrideReason, setOverrideReason] = useState('')
  const [resolveNote, setResolveNote] = useState<Record<string, string>>({})
  const [assignId, setAssignId] = useState('')
  const [inlinePrompt, setInlinePrompt] = useState<{
    mode: 'hold' | 'split'
    shipmentId: string
    masterAwb: string
  } | null>(null)
  const [inlineReason, setInlineReason] = useState('')
  const [inlineHoldDays, setInlineHoldDays] = useState(2)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [infoMsg, setInfoMsg] = useState<string | null>(null)

  const batchesQ = useQuery({ queryKey: ['batches'], queryFn: getBatches })
  const activeBatchId = selectedBatchId || batchesQ.data?.[0]?.batch_id || ''

  const detailQ = useQuery({
    queryKey: ['batchDetail', activeBatchId],
    queryFn: () => getBatchDetail(activeBatchId),
    enabled: Boolean(activeBatchId),
  })

  const unassignedQ = useQuery({
    queryKey: ['shipments', 'unassigned'],
    queryFn: () => getShipments({ unassigned_only: true, limit: 100 }),
  })

  const batchAuditQ = useQuery({
    queryKey: ['auditLogs', 'batch', activeBatchId],
    queryFn: () => getAuditLogs({ batch_id: activeBatchId, limit: 30 }),
    enabled: Boolean(activeBatchId),
  })

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ['batches'] })
    qc.invalidateQueries({ queryKey: ['batchDetail', activeBatchId] })
    qc.invalidateQueries({ queryKey: ['shipments'] })
    qc.invalidateQueries({ queryKey: ['summary'] })
    qc.invalidateQueries({ queryKey: ['auditLogs'] })
  }

  const createBatchMut = useMutation({
    mutationFn: () => createBatch({ actor }),
    onSuccess: (created) => {
      setErrorMsg(null)
      setInfoMsg(`Created dispatch batch ${created.batch_id}.`)
      setSelectedBatchId(created.batch_id)
      invalidate()
    },
    onError: (e: Error) => {
      setInfoMsg(null)
      setErrorMsg(e.message)
    },
  })

  const scanMut = useMutation({
    mutationFn: (code: string) => scanBatchBarcode(activeBatchId, { barcode: code, actor }),
    onSuccess: (scan) => {
      setErrorMsg(null)
      setLastScan(scan)
      setBarcode('')
      invalidate()
    },
    onError: (e: Error) => {
      setInfoMsg(null)
      setErrorMsg(e.message)
    },
  })

  const validateMut = useMutation({
    mutationFn: () => validateBatch(activeBatchId, actor),
    onSuccess: (res) => {
      setErrorMsg(null)
      setInfoMsg(
        res.can_close
          ? `Batch ${res.batch_id} passed validation and is ready to close.`
          : `Validation flagged ${res.blocking_issues.length} blocking issue(s).`
      )
      invalidate()
    },
    onError: (e: Error) => {
      setInfoMsg(null)
      setErrorMsg(e.message)
    },
  })

  const closeMut = useMutation({
    mutationFn: () =>
      closeBatch(activeBatchId, {
        actor,
        override_reason: overrideReason.trim() || undefined,
        force_override: Boolean(overrideReason.trim()),
      }),
    onSuccess: (res) => {
      setErrorMsg(null)
      setOverrideReason('')
      setInfoMsg(
        `Batch ${res.batch_id} closed (${res.validation_status}). ${res.shipment_count} shipment(s) dispatched.`
      )
      invalidate()
    },
    onError: (e: Error) => {
      setInfoMsg(null)
      setErrorMsg(e.message)
      invalidate()
    },
  })

  const assignMut = useMutation({
    mutationFn: (shipmentId: string) =>
      assignBatchShipments(activeBatchId, { shipment_ids: [shipmentId], actor }),
    onSuccess: () => {
      setErrorMsg(null)
      setAssignId('')
      setInfoMsg(`Assigned shipment to ${activeBatchId}.`)
      invalidate()
    },
    onError: (e: Error) => setErrorMsg(e.message),
  })

  const unassignMut = useMutation({
    mutationFn: (shipmentId: string) => removeBatchShipment(activeBatchId, shipmentId, actor),
    onSuccess: () => {
      setErrorMsg(null)
      setInfoMsg(`Removed shipment from ${activeBatchId}.`)
      invalidate()
    },
    onError: (e: Error) => setErrorMsg(e.message),
  })

  const resolveMut = useMutation({
    mutationFn: ({ scanId, reason }: { scanId: string; reason: string }) =>
      resolveScanAnomaly(activeBatchId, scanId, { actor, reason }),
    onSuccess: (scan) => {
      setErrorMsg(null)
      setInfoMsg(`Resolved ${scan.scan_outcome} anomaly for ${scan.barcode}.`)
      invalidate()
    },
    onError: (e: Error) => setErrorMsg(e.message),
  })

  const inlineActionMut = useMutation({
    mutationFn: async () => {
      if (!inlinePrompt) return
      if (inlinePrompt.mode === 'hold') {
        await hardHoldShipment(inlinePrompt.shipmentId, {
          actor,
          reason: inlineReason,
          hold_days: inlineHoldDays,
        })
      } else {
        await splitDispatchShipment(inlinePrompt.shipmentId, {
          actor,
          override_reason: inlineReason,
        })
      }
    },
    onSuccess: () => {
      const doneMode = inlinePrompt?.mode
      const doneAwb = inlinePrompt?.masterAwb
      setInlinePrompt(null)
      setInlineReason('')
      setErrorMsg(null)
      setInfoMsg(
        doneMode === 'hold'
          ? `Placed ${doneAwb} on Hard Hold and detached from ${activeBatchId}.`
          : `Authorized Split Dispatch for ${doneAwb}.`
      )
      invalidate()
    },
    onError: (e: Error) => setErrorMsg(e.message),
  })

  const batch = detailQ.data
  const eligibleUnassigned = (unassignedQ.data ?? []).filter((s) => s.lifecycle_state !== 'HELD')
  const resolvedAssignId = eligibleUnassigned.some((s) => s.shipment_id === assignId)
    ? assignId
    : eligibleUnassigned[0]?.shipment_id ?? ''
  const quickMissingBarcodes =
    batch?.shipments.flatMap((s) => s.missing_barcodes).slice(0, 4) ?? []
  const quickScannedBarcode =
    batch?.shipments.flatMap((s) => s.pieces.filter((p) => p.scan_status === 'scanned').map((p) => p.child_awb))[0] ??
    null
  const quickExcessSample = batch?.shipments[0] ? `${batch.shipments[0].master_awb}-B99` : 'SLM-4471-B99'

  return (
    <div className="page">
      <div className="heading">
        <div>
          <small className="eyebrow">PHASE 2 · OPERATIONAL INTEGRITY GATE</small>
          <h1>Dispatch validation</h1>
          <p>
            Scan child pieces, catch missing/duplicate/excess/foreign barcodes, apply Hard Hold or Split Dispatch, and enforce batch closure.
          </p>
        </div>
        <div className="head-actions">
          <input
            className="input-sm"
            value={actor}
            onChange={(e) => setActor(e.target.value)}
            placeholder="Supervisor actor"
          />
          <select
            className="select-sm"
            value={activeBatchId}
            onChange={(e) => {
              setSelectedBatchId(e.target.value)
              setLastScan(null)
            }}
          >
            {(batchesQ.data ?? []).map((b) => (
              <option key={b.batch_id} value={b.batch_id}>
                {b.batch_id} ({b.status.toUpperCase()} · {b.shipment_count} shpmts)
              </option>
            ))}
          </select>
          <button
            type="button"
            className="btn primary"
            onClick={() => createBatchMut.mutate()}
            disabled={createBatchMut.isPending}
          >
            <Plus size={15} /> New batch
          </button>
        </div>
      </div>

      {errorMsg && <div className="error">{errorMsg}</div>}
      {infoMsg && <div className="notice">{infoMsg}</div>}

      {batch && (
        <>
          <div className="metrics">
            <Metric
              label="BATCH STATUS"
              value={batch.status.toUpperCase()}
              note={`Validation: ${batch.validation_status.toUpperCase()} · Cut-off ${batch.cut_off_time}`}
              icon={Boxes}
            />
            <Metric
              label="BOX SCANS"
              value={`${batch.total_scanned_pieces}/${batch.total_expected_pieces}`}
              note={`${batch.missing_piece_count} missing piece(s)`}
              icon={ScanBarcode}
              tone={batch.missing_piece_count > 0 ? 'amber' : 'teal'}
            />
            <Metric
              label="ANOMALIES (DUP / EXC / FOR)"
              value={`${batch.duplicate_count} / ${batch.excess_count} / ${batch.foreign_count}`}
              note={`${batch.unresolved_excess_count + batch.unresolved_foreign_count} unresolved blocker(s)`}
              icon={AlertTriangle}
              tone={
                batch.unresolved_excess_count + batch.unresolved_foreign_count > 0 ? 'red' : 'blue'
              }
            />
            <Metric
              label="CLOSURE GATE"
              value={batch.status === 'closed' ? 'CLOSED' : batch.can_close ? 'CLEARED' : 'BLOCKED'}
              note={`${batch.ready_count} ready · ${batch.blocked_count} blocked`}
              icon={batch.can_close ? CheckCircle2 : ShieldAlert}
              tone={batch.can_close ? 'teal' : 'red'}
            />
          </div>

          <section className="split">
            <div className="panel">
              <small>BARCODE SCANNER DOCK</small>
              <form
                className="inline-controls"
                onSubmit={(e) => {
                  e.preventDefault()
                  if (barcode.trim()) scanMut.mutate(barcode)
                }}
              >
                <input
                  className="input-grow"
                  disabled={batch.status !== 'open'}
                  value={barcode}
                  onChange={(e) => setBarcode(e.target.value)}
                  placeholder="Scan or enter child barcode (e.g. SLM-4471-B3)"
                />
                <button
                  type="submit"
                  className="btn primary"
                  disabled={batch.status !== 'open' || scanMut.isPending}
                >
                  <ScanBarcode size={14} /> Scan
                </button>
              </form>
              {batch.status === 'open' && (
                <div className="quick-scans">
                  <small>QUICK TEST SCANS:</small>
                  <div className="pills">
                    {quickMissingBarcodes.map((code) => (
                      <button
                        key={code}
                        type="button"
                        className="btn xs"
                        onClick={() => scanMut.mutate(code)}
                      >
                        Missing: {code}
                      </button>
                    ))}
                    {quickScannedBarcode && (
                      <button
                        type="button"
                        className="btn xs"
                        onClick={() => scanMut.mutate(quickScannedBarcode)}
                      >
                        Duplicate: {quickScannedBarcode}
                      </button>
                    )}
                    <button
                      type="button"
                      className="btn xs"
                      onClick={() => scanMut.mutate(quickExcessSample)}
                    >
                      Excess: {quickExcessSample}
                    </button>
                    <button
                      type="button"
                      className="btn xs"
                      onClick={() => scanMut.mutate('FOREIGN-9999-X')}
                    >
                      Foreign: FOREIGN-9999-X
                    </button>
                  </div>
                </div>
              )}
              {lastScan && (
                <div className="scan-result">
                  <span className={scanOutcomeClass(lastScan.scan_outcome)}>
                    {lastScan.scan_outcome.toUpperCase()}
                  </span>
                  <b>{lastScan.barcode}</b>
                  <small>{lastScan.anomaly_note ?? 'Piece matched and marked scanned.'}</small>
                </div>
              )}
            </div>

            <div className="panel">
              <small>DISPATCH CLOSURE VALIDATION</small>
              {batch.blocking_issues.length > 0 && batch.status === 'open' ? (
                <ul className="blockers">
                  {batch.blocking_issues.map((issue) => (
                    <li key={issue}>{issue}</li>
                  ))}
                </ul>
              ) : (
                <p>
                  {batch.status === 'closed'
                    ? `Closed at ${batch.closed_at ?? '—'}`
                    : 'All manifest pieces and anomalies are cleared for dispatch closure.'}
                </p>
              )}

              {batch.status === 'open' && (
                <div className="stack mt-sm">
                  {(batch.unresolved_excess_count > 0 || batch.unresolved_foreign_count > 0) && (
                    <input
                      value={overrideReason}
                      onChange={(e) => setOverrideReason(e.target.value)}
                      placeholder="Optional override reason for unresolved excess/foreign scans"
                    />
                  )}
                  <div className="inline-controls">
                    <button
                      type="button"
                      className="btn"
                      onClick={() => validateMut.mutate()}
                      disabled={validateMut.isPending}
                    >
                      Run validation check
                    </button>
                    <button
                      type="button"
                      className="btn primary"
                      onClick={() => closeMut.mutate()}
                      disabled={closeMut.isPending}
                    >
                      Close &amp; dispatch batch
                    </button>
                  </div>
                </div>
              )}
            </div>
          </section>

          {inlinePrompt && (
            <form
              className="panel form-panel"
              onSubmit={(e) => {
                e.preventDefault()
                inlineActionMut.mutate()
              }}
            >
              <small>
                {inlinePrompt.mode === 'hold'
                  ? `HARD HOLD · ${inlinePrompt.masterAwb}`
                  : `AUTHORIZED SPLIT DISPATCH · ${inlinePrompt.masterAwb}`}
              </small>
              <div className="inline-controls">
                <input
                  required
                  className="input-grow"
                  value={inlineReason}
                  onChange={(e) => setInlineReason(e.target.value)}
                  placeholder={
                    inlinePrompt.mode === 'hold'
                      ? 'Reason for Hard Hold (detaches shipment from batch)'
                      : 'Supervisor override reason for Split Dispatch'
                  }
                />
                {inlinePrompt.mode === 'hold' && (
                  <input
                    type="number"
                    className="input-num"
                    min={1}
                    max={5}
                    value={inlineHoldDays}
                    onChange={(e) => setInlineHoldDays(Number(e.target.value))}
                  />
                )}
                <button type="submit" className="btn primary" disabled={inlineActionMut.isPending}>
                  Confirm
                </button>
                <button
                  type="button"
                  className="btn"
                  onClick={() => {
                    setInlinePrompt(null)
                    setInlineReason('')
                  }}
                >
                  Cancel
                </button>
              </div>
            </form>
          )}

          <section>
            <div className="sectionhead">
              <div>
                <small className="eyebrow">MANIFESTED SHIPMENTS</small>
                <h2>Batch manifest ({batch.shipments.length})</h2>
              </div>
              {batch.status === 'open' && eligibleUnassigned.length > 0 && (
                <div className="inline-controls">
                  <select
                    className="select-sm"
                    value={resolvedAssignId}
                    onChange={(e) => setAssignId(e.target.value)}
                  >
                    {eligibleUnassigned.slice(0, 40).map((s) => (
                      <option key={s.shipment_id} value={s.shipment_id}>
                        {s.master_awb} ({s.pieces_scanned}/{s.pieces_expected} · {s.lifecycle_state})
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    className="btn xs primary"
                    onClick={() => assignMut.mutate(resolvedAssignId)}
                    disabled={assignMut.isPending || !resolvedAssignId}
                  >
                    <Plus size={12} /> Assign to {batch.batch_id}
                  </button>
                </div>
              )}
            </div>
            <div className="tablebox">
              <table>
                <thead>
                  <tr>
                    <th>MASTER AWB</th>
                    <th>CUSTOMER</th>
                    <th>SCANNED / EXPECTED</th>
                    <th>MISSING BARCODES</th>
                    <th>STATE</th>
                    <th>ACTIONS</th>
                  </tr>
                </thead>
                <tbody>
                  {batch.shipments.length === 0 ? (
                    <tr>
                      <td colSpan={6} className="empty">
                        No shipments assigned to {batch.batch_id}. Assign hub shipments above.
                      </td>
                    </tr>
                  ) : (
                    batch.shipments.map((s) => {
                      const canSplitRow =
                        batch.status === 'open' &&
                        !s.split_authorized &&
                        s.pieces_expected > 1 &&
                        s.pieces_scanned > 0 &&
                        s.pieces_scanned < s.pieces_expected &&
                        s.lifecycle_state !== 'HELD'
                      return (
                        <tr key={s.shipment_id}>
                          <td>
                            <Link className="awb" to={`/shipments/${s.shipment_id}`}>
                              {s.master_awb}
                              <small>{s.shipment_id}</small>
                            </Link>
                          </td>
                          <td>
                            {s.customer_name}
                            <small>
                              {s.payment_mode.toUpperCase()} · {s.pincode}
                            </small>
                          </td>
                          <td>
                            <span className={s.pieces_scanned < s.pieces_expected ? 'bad' : 'good'}>
                              {s.pieces_scanned}/{s.pieces_expected}
                            </span>
                            {s.split_authorized && <small>SPLIT AUTHORIZED</small>}
                          </td>
                          <td>
                            {s.missing_barcodes.length > 0 ? (
                              <span className="mono">{s.missing_barcodes.join(', ')}</span>
                            ) : (
                              <small>Complete</small>
                            )}
                          </td>
                          <td>
                            <span className={stateBadgeClass(s.lifecycle_state)}>
                              {s.lifecycle_state.replaceAll('_', ' ')}
                            </span>
                          </td>
                          <td>
                            {batch.status === 'open' ? (
                              <div className="row-actions">
                                <button
                                  type="button"
                                  className="btn xs warn"
                                  onClick={() => {
                                    setInlineReason('')
                                    setInlinePrompt({
                                      mode: 'hold',
                                      shipmentId: s.shipment_id,
                                      masterAwb: s.master_awb,
                                    })
                                  }}
                                >
                                  <Lock size={12} /> Hard Hold
                                </button>
                                {canSplitRow && (
                                  <button
                                    type="button"
                                    className="btn xs primary"
                                    onClick={() => {
                                      setInlineReason('')
                                      setInlinePrompt({
                                        mode: 'split',
                                        shipmentId: s.shipment_id,
                                        masterAwb: s.master_awb,
                                      })
                                    }}
                                  >
                                    <Split size={12} /> Split
                                  </button>
                                )}
                                <button
                                  type="button"
                                  className="icon-btn"
                                  title="Unassign from batch"
                                  onClick={() => unassignMut.mutate(s.shipment_id)}
                                >
                                  <Trash2 size={14} />
                                </button>
                              </div>
                            ) : (
                              <Link className="btn xs ghost" to={`/shipments/${s.shipment_id}`}>
                                View
                              </Link>
                            )}
                          </td>
                        </tr>
                      )
                    })
                  )}
                </tbody>
              </table>
            </div>
          </section>

          <section>
            <div className="sectionhead">
              <div>
                <small className="eyebrow">SCAN LOG &amp; ANOMALY DETECTION</small>
                <h2>Box scans ({batch.scans.length})</h2>
              </div>
            </div>
            <div className="tablebox">
              <table>
                <thead>
                  <tr>
                    <th>SCAN TIME</th>
                    <th>BARCODE</th>
                    <th>OUTCOME</th>
                    <th>NOTE</th>
                    <th>RESOLUTION</th>
                  </tr>
                </thead>
                <tbody>
                  {batch.scans.length === 0 ? (
                    <tr>
                      <td colSpan={5} className="empty">
                        No box scans recorded in {batch.batch_id} yet.
                      </td>
                    </tr>
                  ) : (
                    batch.scans.map((sc) => (
                      <tr key={sc.scan_id}>
                        <td className="mono">{sc.scan_time.replace('T', ' ')}</td>
                        <td className="mono">{sc.barcode}</td>
                        <td>
                          <span className={scanOutcomeClass(sc.scan_outcome)}>
                            {sc.scan_outcome.toUpperCase()}
                          </span>
                        </td>
                        <td>{sc.anomaly_note ?? 'Matched expected piece'}</td>
                        <td>
                          {sc.scan_outcome === 'matched' ? (
                            <small>Valid</small>
                          ) : sc.resolved ? (
                            <small>
                              Resolved by {sc.resolved_by}: {sc.resolved_reason}
                            </small>
                          ) : batch.status === 'open' ? (
                            <div className="inline-controls">
                              <input
                                className="input-sm"
                                value={resolveNote[sc.scan_id] ?? ''}
                                onChange={(e) =>
                                  setResolveNote((prev) => ({
                                    ...prev,
                                    [sc.scan_id]: e.target.value,
                                  }))
                                }
                                placeholder="Resolution note"
                              />
                              <button
                                type="button"
                                className="btn xs"
                                onClick={() =>
                                  resolveMut.mutate({
                                    scanId: sc.scan_id,
                                    reason: resolveNote[sc.scan_id] || 'Verified at loading bay',
                                  })
                                }
                              >
                                Resolve
                              </button>
                            </div>
                          ) : (
                            <small>Unresolved</small>
                          )}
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
                <small className="eyebrow">BATCH AUDIT TRAIL</small>
                <h2>Recent batch events</h2>
              </div>
            </div>
            <div className="tablebox">
              <table>
                <thead>
                  <tr>
                    <th>TIMESTAMP</th>
                    <th>ACTION</th>
                    <th>ACTOR</th>
                    <th>REASON</th>
                  </tr>
                </thead>
                <tbody>
                  {(batchAuditQ.data ?? []).length === 0 ? (
                    <tr>
                      <td colSpan={4} className="empty">
                        No supervisor audit events recorded for {batch.batch_id} yet.
                      </td>
                    </tr>
                  ) : (
                    (batchAuditQ.data ?? []).map((log) => (
                      <tr key={log.audit_id}>
                        <td className="mono">{log.timestamp.replace('T', ' ')}</td>
                        <td>
                          <span className="state">{log.supervisor_action}</span>
                        </td>
                        <td>{log.actor}</td>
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
