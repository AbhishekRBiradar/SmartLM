import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowUpRight, Boxes, Plus, Search, X } from 'lucide-react'
import {
  assignBatchShipments,
  createShipment,
  getBatches,
  getCustomers,
  getShipments,
  getSummary,
} from '../api'
import type { Shipment } from '../types'
import { stateBadgeClass } from './Dashboard'

const STATE_FILTERS = [
  { label: 'Active hub', value: '' },
  { label: 'AT_HUB', value: 'AT_HUB' },
  { label: 'READY', value: 'READY_FOR_DISPATCH' },
  { label: 'BLOCKED', value: 'DISPATCH_BLOCKED' },
  { label: 'HELD', value: 'HELD' },
  { label: 'DISPATCHED', value: 'DISPATCHED' },
  { label: 'SPLIT', value: 'SPLIT_DISPATCHED' },
  { label: 'ALL (incl. history)', value: '__ALL__' },
]

export default function ShipmentsPage() {
  const qc = useQueryClient()
  const [search, setSearch] = useState('')
  const [stateFilter, setStateFilter] = useState('')
  const [paymentMode, setPaymentMode] = useState('')
  const [showCreate, setShowCreate] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  const [actionInfo, setActionInfo] = useState<string | null>(null)

  const [awb, setAwb] = useState('')
  const [orderId, setOrderId] = useState('')
  const [customerId, setCustomerId] = useState('CUST-0001')
  const [promisedDate, setPromisedDate] = useState('')
  const [payMode, setPayMode] = useState('prepaid')
  const [codAmount, setCodAmount] = useState(0)
  const [boxCount, setBoxCount] = useState(2)
  const [actor, setActor] = useState('supervisor.ops')

  const summary = useQuery({ queryKey: ['summary'], queryFn: getSummary })
  const customers = useQuery({ queryKey: ['customers'], queryFn: getCustomers })
  const batches = useQuery({ queryKey: ['batches'], queryFn: getBatches })
  const openBatches = (batches.data ?? []).filter((b) => b.status === 'open')
  const [targetBatch, setTargetBatch] = useState('')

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
      setActionError(null)
      setActionInfo(`Created Master AWB ${created.master_awb} with ${created.expected_box_count} child piece(s).`)
      setShowCreate(false)
      setAwb('')
      setOrderId('')
      qc.invalidateQueries({ queryKey: ['shipments'] })
      qc.invalidateQueries({ queryKey: ['summary'] })
    },
    onError: (err: Error) => {
      setActionInfo(null)
      setActionError(err.message)
    },
  })

  const assignMut = useMutation({
    mutationFn: ({ batchId, shipmentId }: { batchId: string; shipmentId: string }) =>
      assignBatchShipments(batchId, { shipment_ids: [shipmentId], actor }),
    onSuccess: (batch) => {
      setActionError(null)
      setActionInfo(`Assigned shipment to ${batch.batch_id}.`)
      qc.invalidateQueries({ queryKey: ['shipments'] })
      qc.invalidateQueries({ queryKey: ['batches'] })
    },
    onError: (err: Error) => {
      setActionInfo(null)
      setActionError(err.message)
    },
  })

  const activeBatchId = targetBatch || openBatches[0]?.batch_id || ''
  const resolvedCustomerId = (customers.data ?? []).some((c) => c.customer_id === customerId)
    ? customerId
    : customers.data?.[0]?.customer_id ?? customerId
  const defaultPromised = promisedDate || summary.data?.business_date || '2025-08-09'
  const rows = shipments.data ?? []

  return (
    <div className="page">
      <div className="heading">
        <div>
          <small className="eyebrow">MASTER AWB &amp; CHILD-PIECE REGISTRY</small>
          <h1>Shipments</h1>
          <p>Create Master AWBs, inspect piece completeness, and stage parcels into dispatch batches.</p>
        </div>
        <div className="head-actions">
          <button
            type="button"
            className="btn primary"
            onClick={() => {
              setActionError(null)
              setShowCreate((v) => !v)
            }}
          >
            {showCreate ? <X size={15} /> : <Plus size={15} />}
            {showCreate ? 'Close form' : 'New Master AWB'}
          </button>
        </div>
      </div>

      {actionError && <div className="error">{actionError}</div>}
      {actionInfo && <div className="notice">{actionInfo}</div>}

      {showCreate && (
        <form
          className="panel form-panel"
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
              actor,
            })
          }}
        >
          <small>CREATE MASTER AWB + GENERATE CHILD PIECES</small>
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
              <span>Actor</span>
              <input value={actor} onChange={(e) => setActor(e.target.value)} />
            </label>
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
              <th>MASTER AWB</th>
              <th>CUSTOMER</th>
              <th>PAYMENT</th>
              <th>BOXES</th>
              <th>BATCH</th>
              <th>STATE</th>
              <th>ACTIONS</th>
            </tr>
          </thead>
          <tbody>
            {shipments.isLoading ? (
              <tr>
                <td colSpan={7} className="empty">
                  Loading shipments…
                </td>
              </tr>
            ) : rows.length === 0 ? (
              <tr>
                <td colSpan={7} className="empty">
                  No shipments match the selected filters.
                </td>
              </tr>
            ) : (
              rows.slice(0, 100).map((s: Shipment) => (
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
                      {s.customer_type} · {s.pincode}
                    </small>
                  </td>
                  <td>
                    <span className={`pay ${s.payment_mode}`}>{s.payment_mode.toUpperCase()}</span>
                  </td>
                  <td>
                    <span className={s.pieces_scanned < s.pieces_expected ? 'bad' : 'good'}>
                      {s.pieces_scanned}/{s.pieces_expected}
                    </span>
                    {s.split_authorized && <small>SPLIT AUTH</small>}
                  </td>
                  <td>
                    {s.dispatch_batch_id ? (
                      <Link className="mono-chip" to="/dispatch">
                        {s.dispatch_batch_id}
                      </Link>
                    ) : (
                      <small>—</small>
                    )}
                  </td>
                  <td>
                    <span className={stateBadgeClass(s.lifecycle_state)}>
                      {s.lifecycle_state.replaceAll('_', ' ')}
                    </span>
                    {s.hold_until && <small>Hold until {s.hold_until}</small>}
                  </td>
                  <td>
                    <div className="row-actions">
                      {!s.dispatch_batch_id &&
                        activeBatchId &&
                        !['HELD', 'DISPATCHED', 'SPLIT_DISPATCHED', 'DELIVERED'].includes(
                          s.lifecycle_state
                        ) && (
                          <button
                            type="button"
                            className="btn xs"
                            onClick={() =>
                              assignMut.mutate({ batchId: activeBatchId, shipmentId: s.shipment_id })
                            }
                            disabled={assignMut.isPending}
                          >
                            <Boxes size={12} /> + {activeBatchId}
                          </button>
                        )}
                      <Link className="btn xs ghost" to={`/shipments/${s.shipment_id}`}>
                        Inspect <ArrowUpRight size={12} />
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
  )
}
