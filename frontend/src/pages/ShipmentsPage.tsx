import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowUpRight, Boxes, FileSpreadsheet, Plus, Search, X } from 'lucide-react'
import {
  assignBatchShipments,
  createShipment,
  getBatches,
  getCustomers,
  getShipments,
  getSummary,
} from '../api'
import { useAuth } from '../components/AuthContext'
import { DelhiveryCsvModal } from '../components/DelhiveryCsvModal'
import { ShipmentInspector, stateBadgeClass } from '../components/ShipmentInspector'
import { useToast } from '../components/ToastContext'
import type { Shipment } from '../types'

const STATE_FILTERS = [
  { label: 'Active hub', value: '' },
  { label: 'AT_HUB', value: 'AT_HUB' },
  { label: 'READY', value: 'READY_FOR_DISPATCH' },
  { label: 'BLOCKED', value: 'DISPATCH_BLOCKED' },
  { label: 'HELD', value: 'HELD' },
  { label: 'DISPATCHED', value: 'DISPATCHED' },
  { label: 'SPLIT', value: 'SPLIT_DISPATCHED' },
  { label: 'ALL', value: '__ALL__' },
]

export default function ShipmentsPage() {
  const qc = useQueryClient()
  const { pushToast } = useToast()
  const { user, canSupervise } = useAuth()
  const [search, setSearch] = useState('')
  const [stateFilter, setStateFilter] = useState('')
  const [paymentMode, setPaymentMode] = useState('')
  const [showCreate, setShowCreate] = useState(false)
  const [showCsvModal, setShowCsvModal] = useState(false)
  const [selectedId, setSelectedId] = useState<string | null>(null)

  const [awb, setAwb] = useState('')
  const [orderId, setOrderId] = useState('')
  const [customerId, setCustomerId] = useState('CUST-0001')
  const [promisedDate, setPromisedDate] = useState('')
  const [payMode, setPayMode] = useState('prepaid')
  const [codAmount, setCodAmount] = useState(0)
  const [boxCount, setBoxCount] = useState(2)
  const [targetBatch, setTargetBatch] = useState('')

  const summary = useQuery({ queryKey: ['summary'], queryFn: getSummary })
  const customers = useQuery({ queryKey: ['customers'], queryFn: getCustomers })
  const batches = useQuery({ queryKey: ['batches'], queryFn: getBatches })
  const openBatches = (batches.data ?? []).filter((b) => b.status === 'open')

  const shipments = useQuery({
    queryKey: ['shipments', 'manage', search, stateFilter, paymentMode],
    queryFn: () =>
      getShipments({
        search,
        state: stateFilter && stateFilter !== '__ALL__' ? stateFilter : undefined,
        include_history: stateFilter === '__ALL__',
        payment_mode: paymentMode || undefined,
        limit: 200,
      }),
  })

  const createMut = useMutation({
    mutationFn: createShipment,
    onSuccess: (created) => {
      setShowCreate(false)
      setAwb('')
      setOrderId('')
      setSelectedId(created.shipment_id)
      qc.invalidateQueries({ queryKey: ['shipments'] })
      qc.invalidateQueries({ queryKey: ['summary'] })
      pushToast({
        tone: 'success',
        title: `Master AWB ${created.master_awb} created`,
        detail: `Generated ${created.expected_box_count} child piece(s)`,
      })
    },
    onError: (err: Error) => {
      pushToast({ tone: 'error', title: 'Could not create Master AWB', detail: err.message })
    },
  })

  const assignMut = useMutation({
    mutationFn: ({ batchId, shipmentId }: { batchId: string; shipmentId: string }) =>
      assignBatchShipments(batchId, { shipment_ids: [shipmentId] }),
    onSuccess: (batch) => {
      qc.invalidateQueries({ queryKey: ['shipments'] })
      qc.invalidateQueries({ queryKey: ['batches'] })
      qc.invalidateQueries({ queryKey: ['batchDetail'] })
      pushToast({
        tone: 'info',
        title: `Staged into ${batch.batch_id}`,
        detail: `${batch.shipment_count} shipment(s) now manifested`,
      })
    },
    onError: (err: Error) => {
      pushToast({ tone: 'error', title: 'Batch assignment blocked', detail: err.message })
    },
  })

  const activeBatchId = targetBatch || openBatches[0]?.batch_id || ''
  const resolvedCustomerId = (customers.data ?? []).some((c) => c.customer_id === customerId)
    ? customerId
    : customers.data?.[0]?.customer_id ?? customerId
  const defaultPromised = promisedDate || summary.data?.business_date || '2025-08-09'
  const rows = shipments.data ?? []

  const previewPieces = useMemo(() => {
    const clean = (awb || 'SLM-9001').trim().toUpperCase()
    return Array.from({ length: Math.min(8, Math.max(1, boxCount)) }, (_, i) => `${clean}-B${i + 1}`)
  }, [awb, boxCount])

  return (
    <div className="page">
      <div className="heading">
        <div>
          <small className="eyebrow">MASTER AWB &amp; CHILD-PIECE REGISTRY</small>
          <h1>Freight queue</h1>
          <p>Create Master AWBs, filter operational states, stage parcels into dispatch batches, and inspect pieces live.</p>
        </div>
        <div className="head-actions">
          <button
            type="button"
            className="btn"
            onClick={() => setShowCsvModal(true)}
          >
            <FileSpreadsheet size={15} /> Excel / CSV &amp; API Sync
          </button>
          {canSupervise && (
            <button
              type="button"
              className="btn primary"
              onClick={() => setShowCreate((v) => !v)}
            >
              {showCreate ? <X size={15} /> : <Plus size={15} />}
              {showCreate ? 'Close drawer' : 'New Master AWB'}
            </button>
          )}
        </div>
      </div>

      {showCreate && canSupervise && (
        <form
          className="panel form-panel slide-down"
          onSubmit={(e) => {
            e.preventDefault()
            createMut.mutate({
              master_awb: awb,
              order_id: orderId,
              customer_id: resolvedCustomerId,
              promised_date: defaultPromised,
              payment_mode: payMode,
              cod_amount: payMode === 'cod' ? codAmount : 0,
              order_value: Math.max(500, codAmount),
              shipment_size: boxCount > 2 ? 'large' : 'medium',
              weight_kg: boxCount * 1.5,
              expected_box_count: boxCount,
            })
          }}
        >
          <small>CREATE MASTER AWB + LIVE CHILD PIECE GENERATOR</small>
          <div className="form-grid">
            <label>
              <span>Master AWB</span>
              <input
                required
                value={awb}
                onChange={(e) => setAwb(e.target.value)}
                placeholder="SLM-9001"
              />
            </label>
            <label>
              <span>Order ID</span>
              <input
                required
                value={orderId}
                onChange={(e) => setOrderId(e.target.value)}
                placeholder="ORD-9001"
              />
            </label>
            <label>
              <span>Customer</span>
              <select value={resolvedCustomerId} onChange={(e) => setCustomerId(e.target.value)}>
                {(customers.data ?? []).map((c) => (
                  <option key={c.customer_id} value={c.customer_id}>
                    {c.name} ({c.customer_type} · {c.pincode})
                  </option>
                ))}
              </select>
            </label>
            <label>
              <span>Promised Date</span>
              <input
                type="date"
                required
                value={defaultPromised}
                onChange={(e) => setPromisedDate(e.target.value)}
              />
            </label>
            <label>
              <span>Payment Mode</span>
              <select value={payMode} onChange={(e) => setPayMode(e.target.value)}>
                <option value="prepaid">Prepaid</option>
                <option value="cod">COD</option>
              </select>
            </label>
            {payMode === 'cod' && (
              <label>
                <span>COD Amount</span>
                <input
                  type="number"
                  min={1}
                  value={codAmount}
                  onChange={(e) => setCodAmount(Number(e.target.value))}
                />
              </label>
            )}
            <label>
              <span>Expected Boxes</span>
              <input
                type="number"
                min={1}
                max={20}
                value={boxCount}
                onChange={(e) => setBoxCount(Number(e.target.value))}
              />
            </label>
            <label>
              <span>Signed-in Operator</span>
              <input value={`${user?.username ?? '—'} (${user?.role.toUpperCase() ?? 'USER'})`} readOnly />
            </label>
          </div>
          <div className="piece-preview-row">
            <small>GENERATED CHILD BARCODES:</small>
            <div className="pills">
              {previewPieces.map((code) => (
                <span key={code} className="mono-chip">
                  {code}
                </span>
              ))}
              {boxCount > 8 && <small>+{boxCount - 8} more</small>}
            </div>
          </div>
          <div className="form-actions">
            <button type="submit" className="btn primary" disabled={createMut.isPending}>
              {createMut.isPending ? 'Creating…' : `Create AWB & ${boxCount} piece(s)`}
            </button>
          </div>
        </form>
      )}

      <div className="filter-bar">
        <div className="pills">
          {STATE_FILTERS.map((f) => (
            <button
              key={f.label}
              type="button"
              className={stateFilter === f.value ? 'pill active' : 'pill'}
              onClick={() => setStateFilter(f.value)}
            >
              {f.label}
            </button>
          ))}
        </div>
        <div className="filter-right">
          <select
            className="select-sm"
            value={paymentMode}
            onChange={(e) => setPaymentMode(e.target.value)}
          >
            <option value="">All payment</option>
            <option value="cod">COD</option>
            <option value="prepaid">Prepaid</option>
          </select>
          {openBatches.length > 0 && (
            <select
              className="select-sm"
              value={activeBatchId}
              onChange={(e) => setTargetBatch(e.target.value)}
            >
              {openBatches.map((b) => (
                <option key={b.batch_id} value={b.batch_id}>
                  Stage into {b.batch_id}
                </option>
              ))}
            </select>
          )}
        </div>
      </div>

      <div className="command-workspace">
        <div className="queue-column">
          <div className="tools">
            <div className="search">
              <Search size={15} />
              <input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search AWB, customer or pincode"
              />
            </div>
            <small>{rows.length} SHIPMENT(S)</small>
          </div>

          <div className="tablebox">
            <table>
              <thead>
                <tr>
                  <th>WAYBILL / ORDER #</th>
                  <th>CLIENT / PIN</th>
                  <th>TYPE / AMOUNT</th>
                  <th>DISPATCH CENTER</th>
                  <th>NSL / REMARKS</th>
                  <th>MPS / DWS WT</th>
                  <th>STATUS / BATCH</th>
                  <th>ACTIONS</th>
                </tr>
              </thead>
              <tbody>
                {shipments.isLoading ? (
                  <tr>
                    <td colSpan={8} className="empty">
                      Loading shipments…
                    </td>
                  </tr>
                ) : rows.length === 0 ? (
                  <tr>
                    <td colSpan={8} className="empty">
                      No shipments match the selected filters.
                    </td>
                  </tr>
                ) : (
                  rows.slice(0, 100).map((s: Shipment) => (
                    <tr
                      key={s.shipment_id}
                      className={selectedId === s.shipment_id ? 'row-selected' : 'row-interactive'}
                      onClick={() => setSelectedId(s.shipment_id)}
                    >
                      <td>
                        <span className="awb">{s.master_awb}</span>
                        <small>{s.order_id}</small>
                      </td>
                      <td>
                        {s.customer_name}
                        <small>
                          {s.city} · {s.region} · {s.pincode}
                        </small>
                      </td>
                      <td>
                        <span className={`pay ${s.payment_mode}`}>
                          {s.payment_mode === 'cod' ? 'COD' : 'PRE-PAID'}
                        </span>
                        <small>
                          ₹{s.order_value}
                          {s.cod_amount > 0 ? ` · COD ₹${s.cod_amount}` : ''}
                        </small>
                      </td>
                      <td>
                        <span className="center-name">{s.dispatch_center}</span>
                        <small>{s.scan_location}</small>
                      </td>
                      <td>
                        <span className="mono-chip">{s.nsl_current_code}</span>
                        <small className="remark-cell">{s.remarks}</small>
                      </td>
                      <td>
                        <span className={s.pieces_scanned < s.pieces_expected ? 'bad' : 'good'}>
                          {s.pieces_scanned}/{s.pieces_expected} MPS
                        </span>
                        <small>
                          {s.dws_weight_g}g · {s.dimensions_cm}
                        </small>
                      </td>
                      <td>
                        <span className={stateBadgeClass(s.lifecycle_state)}>
                          {s.current_status} · {s.lifecycle_state.replaceAll('_', ' ')}
                        </span>
                        {s.dispatch_batch_id ? (
                          <small>
                            <Link
                              className="awb"
                              to={`/dispatch?batch=${encodeURIComponent(s.dispatch_batch_id)}`}
                              onClick={(e) => e.stopPropagation()}
                            >
                              {s.dispatch_batch_id}
                            </Link>
                          </small>
                        ) : s.hold_until ? (
                          <small>Hold until {s.hold_until}</small>
                        ) : (
                          <small>Unassigned</small>
                        )}
                      </td>
                      <td onClick={(e) => e.stopPropagation()}>
                        <div className="row-actions">
                          {canSupervise &&
                            !s.dispatch_batch_id &&
                            activeBatchId &&
                            !['HELD', 'DISPATCHED', 'SPLIT_DISPATCHED', 'DELIVERED'].includes(
                              s.lifecycle_state
                            ) && (
                              <button
                                type="button"
                                className="btn xs"
                                onClick={() =>
                                  assignMut.mutate({
                                    batchId: activeBatchId,
                                    shipmentId: s.shipment_id,
                                  })
                                }
                                disabled={assignMut.isPending}
                              >
                                <Boxes size={13} /> + {activeBatchId}
                              </button>
                            )}
                          <Link className="btn xs ghost" to={`/shipments/${s.shipment_id}`}>
                            Full <ArrowUpRight size={13} />
                          </Link>
                        </div>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>

        <ShipmentInspector shipmentId={selectedId} onClose={() => setSelectedId(null)} />
      </div>

      <DelhiveryCsvModal
        open={showCsvModal}
        onClose={() => setShowCsvModal(false)}
        currentState={stateFilter}
      />
    </div>
  )
}
