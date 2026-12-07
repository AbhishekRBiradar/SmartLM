import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  Boxes,
  CheckCircle2,
  Download,
  Lock,
  Plus,
  Printer,
  Save,
  ScanBarcode,
  ShieldAlert,
  Split,
  Tag,
  Trash2,
  Truck,
  X,
} from 'lucide-react'
import {
  assignBatchShipments,
  closeBatch,
  createBatch,
  downloadAuthenticatedFile,
  getAuditLogs,
  getBatchDetail,
  getBatches,
  getBatchLabelsPdfPath,
  getBatchManifestPdfPath,
  getDelhiveryExportPath,
  getShipments,
  hardHoldShipment,
  removeBatchShipment,
  resolveScanAnomaly,
  scanBatchBarcode,
  splitDispatchShipment,
  updateBatchManifest,
  validateBatch,
} from '../api'
import { AnimatedNumber } from '../components/AnimatedNumber'
import { useAuth } from '../components/AuthContext'
import { stateBadgeClass } from '../components/ShipmentInspector'
import { useToast } from '../components/ToastContext'
import type { BoxScan } from '../types'
import { Metric } from './Dashboard'

function scanOutcomeClass(outcome: string): string {
  if (outcome === 'matched') return 'good'
  if (outcome === 'duplicate') return 'age mid'
  if (outcome === 'excess' || outcome === 'foreign') return 'bad'
  return 'state'
}

export default function DispatchValidationPage() {
  const qc = useQueryClient()
  const { pushToast } = useToast()
  const { user, canSupervise } = useAuth()
  const [searchParams, setSearchParams] = useSearchParams()
  const urlBatch = searchParams.get('batch') || ''

  const [selectedBatchId, setSelectedBatchId] = useState(urlBatch)
  const [barcode, setBarcode] = useState('')
  const [lastScan, setLastScan] = useState<BoxScan | null>(null)
  const [scanPulse, setScanPulse] = useState(0)
  const [overrideReason, setOverrideReason] = useState('')
  const [resolveNote, setResolveNote] = useState<Record<string, string>>({})
  const [assignId, setAssignId] = useState('')
  const [defaultRiderInput, setDefaultRiderInput] = useState<string | null>(null)
  const [batchSealInput, setBatchSealInput] = useState<string | null>(null)
  const [vehicleTypeInput, setVehicleTypeInput] = useState<string | null>(null)
  const [rowRiderEdits, setRowRiderEdits] = useState<Record<string, string>>({})
  const [rowSealEdits, setRowSealEdits] = useState<Record<string, string>>({})
  const [modalPrompt, setModalPrompt] = useState<{
    mode: 'hold' | 'split'
    shipmentId: string
    masterAwb: string
  } | null>(null)
  const [modalReason, setModalReason] = useState('')
  const [modalHoldDays, setModalHoldDays] = useState(2)

  useEffect(() => {
    if (urlBatch) setSelectedBatchId(urlBatch)
  }, [urlBatch])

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
    mutationFn: () => createBatch({}),
    onSuccess: (created) => {
      setSelectedBatchId(created.batch_id)
      setSearchParams({ batch: created.batch_id })
      setDefaultRiderInput(null)
      setBatchSealInput(null)
      invalidate()
      pushToast({
        tone: 'success',
        title: `Created batch ${created.batch_id}`,
        detail: `Cut-off ${created.cut_off_time} · Open for scanning`,
      })
    },
    onError: (e: Error) =>
      pushToast({ tone: 'error', title: 'Batch creation failed', detail: e.message }),
  })

  const scanMut = useMutation({
    mutationFn: (code: string) => scanBatchBarcode(activeBatchId, { barcode: code }),
    onSuccess: (scan) => {
      setLastScan(scan)
      setScanPulse((n) => n + 1)
      setBarcode('')
      invalidate()
      pushToast({
        tone:
          scan.scan_outcome === 'matched'
            ? 'success'
            : scan.scan_outcome === 'duplicate'
              ? 'warn'
              : 'error',
        title: `${scan.scan_outcome.toUpperCase()} · ${scan.barcode}`,
        detail: scan.anomaly_note ?? 'Box verified and marked scanned.',
      })
    },
    onError: (e: Error) =>
      pushToast({ tone: 'error', title: 'Scan rejected', detail: e.message }),
  })

  const validateMut = useMutation({
    mutationFn: () => validateBatch(activeBatchId),
    onSuccess: (res) => {
      invalidate()
      pushToast({
        tone: res.can_close ? 'success' : 'warn',
        title: res.can_close ? `${res.batch_id} cleared` : `${res.batch_id} blocked`,
        detail: res.can_close
          ? 'All integrity gates passed.'
          : `${res.blocking_issues.length} blocking issue(s) detected.`,
      })
    },
    onError: (e: Error) =>
      pushToast({ tone: 'error', title: 'Validation error', detail: e.message }),
  })

  const closeMut = useMutation({
    mutationFn: () =>
      closeBatch(activeBatchId, {
        override_reason: overrideReason.trim() || undefined,
        force_override: Boolean(overrideReason.trim()),
      }),
    onSuccess: (res) => {
      setOverrideReason('')
      invalidate()
      pushToast({
        tone: 'success',
        title: `${res.batch_id} closed (${res.validation_status})`,
        detail: `${res.shipment_count} shipment(s) dispatched cleanly.`,
      })
    },
    onError: (e: Error) => {
      invalidate()
      pushToast({ tone: 'error', title: 'Closure blocked by integrity gate', detail: e.message })
    },
  })

  const assignMut = useMutation({
    mutationFn: (shipmentId: string) =>
      assignBatchShipments(activeBatchId, { shipment_ids: [shipmentId] }),
    onSuccess: () => {
      setAssignId('')
      invalidate()
      pushToast({ tone: 'info', title: `Assigned load to ${activeBatchId}` })
    },
    onError: (e: Error) =>
      pushToast({ tone: 'error', title: 'Assignment failed', detail: e.message }),
  })

  const unassignMut = useMutation({
    mutationFn: (shipmentId: string) => removeBatchShipment(activeBatchId, shipmentId),
    onSuccess: () => {
      invalidate()
      pushToast({ tone: 'info', title: `Removed load from ${activeBatchId}` })
    },
    onError: (e: Error) =>
      pushToast({ tone: 'error', title: 'Could not unassign', detail: e.message }),
  })

  const resolveMut = useMutation({
    mutationFn: ({ scanId, reason }: { scanId: string; reason: string }) =>
      resolveScanAnomaly(activeBatchId, scanId, { reason }),
    onSuccess: (scan) => {
      invalidate()
      pushToast({
        tone: 'success',
        title: `Anomaly resolved · ${scan.barcode}`,
        detail: scan.resolved_reason ?? undefined,
      })
    },
    onError: (e: Error) =>
      pushToast({ tone: 'error', title: 'Resolution failed', detail: e.message }),
  })

  const manifestMut = useMutation({
    mutationFn: (payload: {
      default_rider_id?: string
      bag_seal_no?: string
      vehicle_type?: string
      shipment_updates?: { shipment_id: string; assigned_rider?: string; bag_seal_no?: string }[]
    }) => updateBatchManifest(activeBatchId, payload),
    onSuccess: () => {
      setDefaultRiderInput(null)
      setBatchSealInput(null)
      setVehicleTypeInput(null)
      invalidate()
      pushToast({
        tone: 'success',
        title: 'Manifest & vehicle capacity updated',
        detail: `Run-sheet PDF grouping & vehicle limits synced for ${activeBatchId}.`,
      })
    },
    onError: (e: Error) =>
      pushToast({ tone: 'error', title: 'Manifest update denied', detail: e.message }),
  })

  const modalActionMut = useMutation({
    mutationFn: async () => {
      if (!modalPrompt) return
      if (modalPrompt.mode === 'hold') {
        await hardHoldShipment(modalPrompt.shipmentId, {
          reason: modalReason,
          hold_days: modalHoldDays,
        })
      } else {
        await splitDispatchShipment(modalPrompt.shipmentId, {
          override_reason: modalReason,
        })
      }
    },
    onSuccess: () => {
      const doneMode = modalPrompt?.mode
      const doneAwb = modalPrompt?.masterAwb
      setModalPrompt(null)
      setModalReason('')
      invalidate()
      pushToast({
        tone: doneMode === 'hold' ? 'warn' : 'success',
        title:
          doneMode === 'hold'
            ? `Hard Hold · ${doneAwb}`
            : `Split Dispatch Authorized · ${doneAwb}`,
        detail:
          doneMode === 'hold'
            ? `Detached from ${activeBatchId} and held at hub.`
            : 'Ready for split closure.',
      })
    },
    onError: (e: Error) =>
      pushToast({ tone: 'error', title: 'Action denied', detail: e.message }),
  })

  const batch = detailQ.data
  const eligibleUnassigned = (unassignedQ.data ?? []).filter((s) => s.lifecycle_state !== 'HELD')
  const resolvedAssignId = eligibleUnassigned.some((s) => s.shipment_id === assignId)
    ? assignId
    : eligibleUnassigned[0]?.shipment_id ?? ''
  const quickMissingBarcodes =
    batch?.shipments.flatMap((s) => s.missing_barcodes).slice(0, 4) ?? []
  const quickScannedBarcode =
    batch?.shipments.flatMap((s) =>
      s.pieces.filter((p) => p.scan_status === 'scanned').map((p) => p.child_awb)
    )[0] ?? null
  const quickExcessSample = batch?.shipments[0]
    ? `${batch.shipments[0].master_awb}-B99`
    : 'SLM-4471-B99'

  const scanPct = batch
    ? Math.round((batch.total_scanned_pieces / Math.max(1, batch.total_expected_pieces)) * 100)
    : 0

  return (
    <div className="page">
      <div className="heading">
        <div>
          <small className="eyebrow">OPERATIONAL_INTEGRITY · BARCODE &amp; CLOSURE GATE</small>
          <h1>Dispatch validation</h1>
          <p>
            Scan child pieces at the loading bay, resolve duplicate/excess/foreign alerts, apply Hard Hold or Split Dispatch, and close batches cleanly.
          </p>
        </div>
        <div className="head-actions">
          <span className="mono-chip">
            {user?.username ?? '—'} · {user?.role.toUpperCase() ?? 'USER'}
          </span>
          <select
            className="select-sm"
            value={activeBatchId}
            onChange={(e) => {
              setSelectedBatchId(e.target.value)
              setSearchParams({ batch: e.target.value })
              setLastScan(null)
              setDefaultRiderInput(null)
              setBatchSealInput(null)
              setRowRiderEdits({})
              setRowSealEdits({})
            }}
          >
            {(batchesQ.data ?? []).map((b) => (
              <option key={b.batch_id} value={b.batch_id}>
                {b.batch_id} ({b.status.toUpperCase()} · {b.shipment_count} shpmts)
              </option>
            ))}
          </select>
          {activeBatchId && (
            <>
              <button
                type="button"
                className="btn"
                onClick={() =>
                  void downloadAuthenticatedFile(
                    getDelhiveryExportPath({ batch_id: activeBatchId, include_history: true }),
                    `smartlm_${activeBatchId.toLowerCase()}_delhivery.csv`
                  ).catch((err: Error) =>
                    pushToast({ tone: 'error', title: 'CSV export failed', detail: err.message })
                  )
                }
              >
                <Download size={14} /> Batch CSV
              </button>
              <button
                type="button"
                className="btn"
                onClick={() =>
                  void downloadAuthenticatedFile(
                    getBatchManifestPdfPath(activeBatchId),
                    `smartlm_${activeBatchId.toLowerCase()}_manifest.pdf`
                  ).catch((err: Error) =>
                    pushToast({ tone: 'error', title: 'Run-sheet PDF failed', detail: err.message })
                  )
                }
              >
                <Printer size={14} /> Run-Sheet (PDF)
              </button>
              <button
                type="button"
                className="btn"
                onClick={() =>
                  void downloadAuthenticatedFile(
                    getBatchLabelsPdfPath(activeBatchId),
                    `smartlm_${activeBatchId.toLowerCase()}_labels.pdf`
                  ).catch((err: Error) =>
                    pushToast({ tone: 'error', title: 'Labels PDF failed', detail: err.message })
                  )
                }
              >
                <Tag size={14} /> Parcel Labels (PDF)
              </button>
            </>
          )}
          {canSupervise && (
            <button
              type="button"
              className="btn primary"
              onClick={() => createBatchMut.mutate()}
              disabled={createBatchMut.isPending}
            >
              <Plus size={15} /> New batch
            </button>
          )}
        </div>
      </div>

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
              label="BOX COMPLETENESS"
              value={
                <>
                  <AnimatedNumber value={batch.total_scanned_pieces} />/
                  <AnimatedNumber value={batch.total_expected_pieces} />
                </>
              }
              note={`${batch.missing_piece_count} missing piece(s) · ${scanPct}% scanned`}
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
            <div className="panel scanner-dock">
              <div className="inspector-card-head">
                <small>LASER BARCODE SCANNER DOCK</small>
                <span className="mono-chip">{batch.status.toUpperCase()}</span>
              </div>
              <form
                className="inline-controls"
                onSubmit={(e) => {
                  e.preventDefault()
                  if (barcode.trim()) scanMut.mutate(barcode)
                }}
              >
                <div className="scanner-input-wrap" key={scanPulse}>
                  <input
                    className="input-grow scanner-input"
                    disabled={batch.status !== 'open'}
                    value={barcode}
                    onChange={(e) => setBarcode(e.target.value)}
                    placeholder="Scan child barcode (e.g. SLM-4471-B3) and press Enter…"
                  />
                  {scanPulse > 0 && <span className="scan-beam" />}
                </div>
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
                  <small>SIMULATE BARCODE EVENTS:</small>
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
                <div className="scan-result" key={lastScan.scan_id}>
                  <span className={scanOutcomeClass(lastScan.scan_outcome)}>
                    {lastScan.scan_outcome.toUpperCase()}
                  </span>
                  <b>{lastScan.barcode}</b>
                  <small>{lastScan.anomaly_note ?? 'Piece matched and marked scanned.'}</small>
                </div>
              )}
            </div>

            <div className="panel">
              <div className="inspector-card-head">
                <small>CLOSURE INTEGRITY CHECKLIST</small>
                <span className="mono">{scanPct}% COMPLETE</span>
              </div>
              <div className="bar">
                <i
                  style={{
                    width: `${scanPct}%`,
                    background: batch.can_close ? '#00b6a4' : '#e6b95e',
                  }}
                />
              </div>
              <div className="gate-checklist">
                <div className={batch.shipment_count > 0 ? 'gate-chip ok' : 'gate-chip bad'}>
                  1. Manifest ({batch.shipment_count})
                </div>
                <div className={batch.missing_piece_count === 0 ? 'gate-chip ok' : 'gate-chip bad'}>
                  2. Missing ({batch.missing_piece_count})
                </div>
                <div className={batch.held_shipments.length === 0 ? 'gate-chip ok' : 'gate-chip bad'}>
                  3. Held ({batch.held_shipments.length})
                </div>
                <div
                  className={
                    batch.unresolved_excess_count + batch.unresolved_foreign_count === 0
                      ? 'gate-chip ok'
                      : 'gate-chip bad'
                  }
                >
                  4. Anomalies ({batch.unresolved_excess_count + batch.unresolved_foreign_count})
                </div>
              </div>

              {batch.blocking_issues.length > 0 && batch.status === 'open' ? (
                <ul className="blockers mt-sm">
                  {batch.blocking_issues.map((issue) => (
                    <li key={issue}>{issue}</li>
                  ))}
                </ul>
              ) : (
                <p className="mt-sm">
                  {batch.status === 'closed'
                    ? `Batch closed at ${batch.closed_at ?? '—'}`
                    : 'All integrity checks cleared for dispatch closure.'}
                </p>
              )}

              {batch.status === 'open' && (
                <div className="stack mt-sm">
                  {(batch.unresolved_excess_count > 0 ||
                    batch.unresolved_foreign_count > 0 ||
                    (batch.unconfirmed_heavy_count ?? 0) > 0 ||
                    (batch.cross_hub_alert_count ?? 0) > 0 ||
                    Boolean(batch.vehicle_overloaded)) && (
                    <input
                      value={overrideReason}
                      onChange={(e) => setOverrideReason(e.target.value)}
                      placeholder="Optional supervisor override reason (anomalies / heavy confirm / capacity / cross-hub)"
                    />
                  )}
                  <div className="inline-controls">
                    <button
                      type="button"
                      className="btn"
                      onClick={() => validateMut.mutate()}
                      disabled={!canSupervise || validateMut.isPending}
                      title={!canSupervise ? 'Supervisor role required' : undefined}
                    >
                      Run validation check
                    </button>
                    <button
                      type="button"
                      className="btn primary"
                      onClick={() => closeMut.mutate()}
                      disabled={!canSupervise || closeMut.isPending}
                      title={!canSupervise ? 'Supervisor role required' : undefined}
                    >
                      Close &amp; dispatch batch
                    </button>
                  </div>
                </div>
              )}
            </div>
          </section>

          <section className="panel">
            <div className="inspector-card-head">
              <small>VEHICLE SPACE UTILIZATION &amp; HEAVY/REROUTE GUARDRAILS</small>
              <span className={batch.vehicle_overloaded ? 'bad' : 'mono-chip'}>
                <Truck size={12} /> {(batch.vehicle_type ?? 'delivery_van').replaceAll('_', ' ').toUpperCase()} ·{' '}
                {batch.loaded_weight_kg ?? 0}/{batch.max_weight_kg ?? 500} KG ({batch.weight_utilization_pct ?? 0}%) ·{' '}
                {batch.loaded_volume_units ?? 0}/{batch.max_volume_units ?? 45} VOL ({batch.volume_utilization_pct ?? 0}%)
              </span>
            </div>

            {(batch.unconfirmed_heavy_count ?? 0) > 0 && (
              <div className="error mt-sm">
                <b>
                  {batch.unconfirmed_heavy_count} unconfirmed heavy load(s) occupy{' '}
                  {batch.unconfirmed_heavy_volume_pct ?? 0}% of vehicle capacity (~
                  {batch.displaced_standard_parcel_estimate ?? 0} standard parcels displaced).
                </b>{' '}
                Collect customer confirmation before loading or detach to free van space.
              </div>
            )}

            {(batch.address_change_shipments ?? []).length > 0 && (
              <div className="error mt-sm">
                <b>Address A → B Reroute Pending:</b>{' '}
                {(batch.address_change_shipments ?? [])
                  .map(
                    (a) =>
                      `${a.master_awb} (${a.current_pincode} → ${a.requested_pincode || 'new address'})`
                  )
                  .join(', ')}{' '}
                — resolve before route departure.
              </div>
            )}

            {(batch.cross_hub_order_alerts ?? []).length > 0 && (
              <div className="error mt-sm">
                <b>Cross-Warehouse Split Alert:</b>{' '}
                {(batch.cross_hub_order_alerts ?? []).map((c) => c.detail).join(' · ')}
              </div>
            )}

            {(batch.handling_advisories ?? []).length > 0 && (
              <div className="pills mt-sm">
                {(batch.handling_advisories ?? []).map((adv) => (
                  <span key={adv} className="mono-chip">
                    {adv}
                  </span>
                ))}
              </div>
            )}
          </section>

          <section>
            <div className="sectionhead">
              <div>
                <small className="eyebrow">MANIFESTED LOADS · GROUPED BY RIDER &amp; BAG SEAL IN PDF</small>
                <h2>Batch manifest ({batch.shipments.length})</h2>
              </div>
              <div className="inline-controls">
                {canSupervise && (
                  <>
                    <select
                      className="select-sm"
                      value={vehicleTypeInput ?? batch.vehicle_type ?? 'delivery_van'}
                      onChange={(e) => setVehicleTypeInput(e.target.value)}
                    >
                      <option value="bike_ev">EV Two-Wheeler (45kg / 12u)</option>
                      <option value="delivery_van">Delivery Van (500kg / 45u)</option>
                      <option value="mini_truck">Mini Truck (1500kg / 95u)</option>
                      <option value="heavy_truck">Heavy Truck (4000kg / 200u)</option>
                    </select>
                    <input
                      className="input-sm"
                      value={defaultRiderInput ?? batch.default_rider_id ?? ''}
                      onChange={(e) => setDefaultRiderInput(e.target.value)}
                      placeholder="Default Rider (e.g. RIDER-BLR-01)"
                    />
                    <input
                      className="input-sm"
                      value={batchSealInput ?? batch.bag_seal_no ?? ''}
                      onChange={(e) => setBatchSealInput(e.target.value)}
                      placeholder="Batch Bag Seal (e.g. SEAL-BLR-001)"
                    />
                    <button
                      type="button"
                      className="btn xs"
                      disabled={manifestMut.isPending}
                      onClick={() =>
                        manifestMut.mutate({
                          vehicle_type: vehicleTypeInput ?? batch.vehicle_type ?? 'delivery_van',
                          default_rider_id: (defaultRiderInput ?? batch.default_rider_id ?? '').trim(),
                          bag_seal_no: (batchSealInput ?? batch.bag_seal_no ?? '').trim(),
                          shipment_updates: batch.shipments.map((s) => ({
                            shipment_id: s.shipment_id,
                            assigned_rider:
                              (rowRiderEdits[s.shipment_id] ?? s.assigned_rider ?? '').trim(),
                            bag_seal_no: (rowSealEdits[s.shipment_id] ?? s.bag_seal_no ?? '').trim(),
                          })),
                        })
                      }
                    >
                      <Save size={12} /> Save Rider/Vehicle Manifest
                    </button>
                  </>
                )}
                {canSupervise && batch.status === 'open' && eligibleUnassigned.length > 0 && (
                  <>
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
                  </>
                )}
              </div>
            </div>
            <div className="tablebox">
              <table>
                <thead>
                  <tr>
                    <th>MASTER AWB</th>
                    <th>CUSTOMER</th>
                    <th>RIDER / BAG SEAL NO</th>
                    <th>SCANNED / EXPECTED</th>
                    <th>MISSING BARCODES</th>
                    <th>STATE</th>
                    <th>ACTIONS</th>
                  </tr>
                </thead>
                <tbody>
                  {batch.shipments.length === 0 ? (
                    <tr>
                      <td colSpan={7} className="empty">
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
                              {s.payment_mode.toUpperCase()}
                              {s.cod_amount > 0 ? ` ₹${s.cod_amount}` : ''} · {s.pincode}
                            </small>
                          </td>
                          <td>
                            {canSupervise ? (
                              <div className="stack">
                                <input
                                  className="input-sm"
                                  value={rowRiderEdits[s.shipment_id] ?? s.assigned_rider ?? ''}
                                  onChange={(e) =>
                                    setRowRiderEdits((prev) => ({
                                      ...prev,
                                      [s.shipment_id]: e.target.value,
                                    }))
                                  }
                                  placeholder={batch.default_rider_id ?? 'Rider ID'}
                                />
                                <input
                                  className="input-sm"
                                  value={rowSealEdits[s.shipment_id] ?? s.bag_seal_no ?? ''}
                                  onChange={(e) =>
                                    setRowSealEdits((prev) => ({
                                      ...prev,
                                      [s.shipment_id]: e.target.value,
                                    }))
                                  }
                                  placeholder={batch.bag_seal_no ?? 'Bag seal no'}
                                />
                              </div>
                            ) : (
                              <>
                                <span className="mono">{s.assigned_rider ?? batch.default_rider_id ?? 'UNASSIGNED'}</span>
                                <small>{s.bag_seal_no ?? batch.bag_seal_no ?? 'UNBAGGED'}</small>
                              </>
                            )}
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
                            {canSupervise && batch.status === 'open' ? (
                              <div className="row-actions">
                                <button
                                  type="button"
                                  className="btn xs warn"
                                  onClick={() => {
                                    setModalReason('')
                                    setModalPrompt({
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
                                      setModalReason('')
                                      setModalPrompt({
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

          <section className="split">
            <div>
              <div className="sectionhead">
                <div>
                  <small className="eyebrow">SCAN LOG &amp; ANOMALIES</small>
                  <h2>Box scans ({batch.scans.length})</h2>
                </div>
              </div>
              <div className="tablebox">
                <table>
                  <thead>
                    <tr>
                      <th>BARCODE</th>
                      <th>OUTCOME</th>
                      <th>NOTE</th>
                      <th>RESOLUTION</th>
                    </tr>
                  </thead>
                  <tbody>
                    {batch.scans.length === 0 ? (
                      <tr>
                        <td colSpan={4} className="empty">
                          No box scans recorded in {batch.batch_id} yet.
                        </td>
                      </tr>
                    ) : (
                      batch.scans.map((sc) => (
                        <tr key={sc.scan_id}>
                          <td>
                            <span className="mono">{sc.barcode}</span>
                            <small>{sc.scan_time.replace('T', ' ')}</small>
                          </td>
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
                                {sc.resolved_by}: {sc.resolved_reason}
                              </small>
                            ) : canSupervise && batch.status === 'open' ? (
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
                                  placeholder="Note"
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
            </div>

            <div>
              <div className="sectionhead">
                <div>
                  <small className="eyebrow">OPS_STREAM · LIVE LOG</small>
                  <h2>Batch audit trail</h2>
                </div>
              </div>
              <div className="panel audit-stream-panel">
                {(batchAuditQ.data ?? []).length === 0 ? (
                  <div className="empty">
                    No supervisor audit events recorded for {batch.batch_id} yet.
                  </div>
                ) : (
                  <div className="audit-mini-list">
                    {(batchAuditQ.data ?? []).map((log) => (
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
            </div>
          </section>
        </>
      )}

      {modalPrompt && (
        <div
          className="cmd-backdrop"
          onClick={() => setModalPrompt(null)}
          role="dialog"
          aria-modal="true"
        >
          <form
            className="cmd-modal modal-card"
            onClick={(e) => e.stopPropagation()}
            onSubmit={(e) => {
              e.preventDefault()
              modalActionMut.mutate()
            }}
          >
            <div className="inspector-head">
              <div>
                <small className="eyebrow">SUPERVISOR AUTHORIZATION</small>
                <h3>
                  {modalPrompt.mode === 'hold'
                    ? `Hard Hold · ${modalPrompt.masterAwb}`
                    : `Authorized Split Dispatch · ${modalPrompt.masterAwb}`}
                </h3>
              </div>
              <button
                type="button"
                className="icon-btn"
                onClick={() => setModalPrompt(null)}
                aria-label="Close modal"
              >
                <X size={14} />
              </button>
            </div>
            <div className="stack mt-sm">
              <div className="muted-note">
                Signed-in Supervisor: <b>{user?.username ?? '—'}</b>
              </div>
              <label className="stack-label">
                <span>
                  {modalPrompt.mode === 'hold'
                    ? 'Hold Reason (detaches load from open batch)'
                    : 'Override Reason (logged to immutable audit trail)'}
                </span>
                <input
                  autoFocus
                  required
                  minLength={3}
                  value={modalReason}
                  onChange={(e) => setModalReason(e.target.value)}
                  placeholder="Enter operational justification…"
                />
              </label>
              {modalPrompt.mode === 'hold' && (
                <label className="stack-label">
                  <span>Hold Duration (1–5 days)</span>
                  <input
                    type="number"
                    min={1}
                    max={5}
                    value={modalHoldDays}
                    onChange={(e) => setModalHoldDays(Number(e.target.value))}
                  />
                </label>
              )}
              <div className="form-actions">
                <button
                  type="button"
                  className="btn"
                  onClick={() => setModalPrompt(null)}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className={modalPrompt.mode === 'hold' ? 'btn warn' : 'btn primary'}
                  disabled={modalActionMut.isPending}
                >
                  {modalActionMut.isPending ? 'Saving…' : 'Confirm & Record Audit'}
                </button>
              </div>
            </div>
          </form>
        </div>
      )}
    </div>
  )
}
