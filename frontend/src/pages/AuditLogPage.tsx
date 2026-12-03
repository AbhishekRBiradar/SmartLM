import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ShieldCheck } from 'lucide-react'
import { getAuditLogs } from '../api'

const ACTIONS = [
  '',
  'HARD_HOLD',
  'RELEASE_HOLD',
  'AUTHORIZED_SPLIT_DISPATCH',
  'STATE_TRANSITION',
  'BATCH_CLOSED',
  'BATCH_CLOSURE_BLOCKED',
  'ANOMALY_RESOLVED',
  'PIECE_ADDED',
  'PIECE_REMOVED',
  'BOX_COUNT_UPDATED',
  'MASTER_AWB_CREATED',
]

export default function AuditLogPage() {
  const [actionFilter, setActionFilter] = useState('')
  const [batchFilter, setBatchFilter] = useState('')
  const [shipmentFilter, setShipmentFilter] = useState('')

  const logs = useQuery({
    queryKey: ['auditLogs', actionFilter, batchFilter, shipmentFilter],
    queryFn: () =>
      getAuditLogs({
        supervisor_action: actionFilter || undefined,
        batch_id: batchFilter.trim() || undefined,
        shipment_id: shipmentFilter.trim() || undefined,
        limit: 150,
      }),
  })

  const rows = logs.data ?? []

  return (
    <div className="page">
      <div className="heading">
        <div>
          <small className="eyebrow">IMMUTABLE OPERATIONAL TRAIL</small>
          <h1>Supervisor audit log</h1>
          <p>Trace every state transition, Hard Hold, Authorized Split Dispatch, anomaly resolution, and batch closure.</p>
        </div>
        <div className="date">
          <ShieldCheck size={15} /> {rows.length} EVENTS
        </div>
      </div>

      <div className="filter-bar">
        <select
          className="select-sm"
          value={actionFilter}
          onChange={(e) => setActionFilter(e.target.value)}
        >
          <option value="">All supervisor actions</option>
          {ACTIONS.filter(Boolean).map((a) => (
            <option key={a} value={a}>
              {a}
            </option>
          ))}
        </select>
        <input
          className="input-sm"
          value={batchFilter}
          onChange={(e) => setBatchFilter(e.target.value)}
          placeholder="Filter batch ID (e.g. BATCH-001)"
        />
        <input
          className="input-sm"
          value={shipmentFilter}
          onChange={(e) => setShipmentFilter(e.target.value)}
          placeholder="Filter shipment ID (e.g. DEMO-4471)"
        />
      </div>

      {logs.error && <div className="error">{(logs.error as Error).message}</div>}

      <div className="tablebox">
        <table>
          <thead>
            <tr>
              <th>TIMESTAMP</th>
              <th>ACTION</th>
              <th>ACTOR</th>
              <th>SHIPMENT</th>
              <th>BATCH</th>
              <th>TRANSITION</th>
              <th>REASON / DETAILS</th>
            </tr>
          </thead>
          <tbody>
            {logs.isLoading ? (
              <tr>
                <td colSpan={7} className="empty">
                  Loading audit logs…
                </td>
              </tr>
            ) : rows.length === 0 ? (
              <tr>
                <td colSpan={7} className="empty">
                  No audit events recorded yet. Trigger scans, holds, split dispatches, or batch validation to record events.
                </td>
              </tr>
            ) : (
              rows.map((log) => (
                <tr key={log.audit_id}>
                  <td>
                    <span className="mono">{log.timestamp.replace('T', ' ')}</span>
                    <small>{log.audit_id}</small>
                  </td>
                  <td>
                    <span className="state">{log.supervisor_action}</span>
                  </td>
                  <td>{log.actor}</td>
                  <td>
                    {log.shipment_id ? (
                      <Link className="awb" to={`/shipments/${log.shipment_id}`}>
                        {log.shipment_id}
                      </Link>
                    ) : (
                      <small>—</small>
                    )}
                  </td>
                  <td>
                    {log.batch_id ? <span className="mono-chip">{log.batch_id}</span> : <small>—</small>}
                  </td>
                  <td>
                    {log.from_state || log.to_state ? (
                      <span className="mono">
                        {log.from_state ?? '—'} → {log.to_state ?? '—'}
                      </span>
                    ) : (
                      <small>—</small>
                    )}
                  </td>
                  <td>
                    {log.override_reason ?? '—'}
                    {log.details && <small>{JSON.stringify(log.details)}</small>}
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
