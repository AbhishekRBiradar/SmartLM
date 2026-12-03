import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ShieldCheck } from 'lucide-react'
import { getAuditLogs } from '../api'

const QUICK_ACTIONS = [
  { label: 'ALL', value: '' },
  { label: 'HARD_HOLD', value: 'HARD_HOLD' },
  { label: 'SPLIT_DISPATCH', value: 'AUTHORIZED_SPLIT_DISPATCH' },
  { label: 'BATCH_CLOSED', value: 'BATCH_CLOSED' },
  { label: 'BLOCKED', value: 'BATCH_CLOSURE_BLOCKED' },
  { label: 'ANOMALY_RESOLVED', value: 'ANOMALY_RESOLVED' },
  { label: 'TRANSITION', value: 'STATE_TRANSITION' },
]

function actionTone(action: string): string {
  if (action.includes('CLOSED') || action.includes('RESOLVED') || action.includes('RELEASE')) {
    return 'state ok'
  }
  if (action.includes('HOLD') || action.includes('SPLIT')) return 'state warn'
  if (action.includes('BLOCKED')) return 'state danger'
  return 'state'
}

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
          <small className="eyebrow">AUDIT_STREAM · IMMUTABLE LOG</small>
          <h1>Supervisor audit log</h1>
          <p>Trace every state transition, Hard Hold, Authorized Split Dispatch, anomaly resolution, and batch closure.</p>
        </div>
        <div className="date">
          <ShieldCheck size={15} /> {rows.length} EVENTS
        </div>
      </div>

      <div className="filter-bar">
        <div className="pills">
          {QUICK_ACTIONS.map((a) => (
            <button
              key={a.label}
              type="button"
              className={actionFilter === a.value ? 'pill active' : 'pill'}
              onClick={() => setActionFilter(a.value)}
            >
              {a.label}
            </button>
          ))}
        </div>
        <div className="filter-right">
          <input
            className="input-sm"
            value={batchFilter}
            onChange={(e) => setBatchFilter(e.target.value)}
            placeholder="Batch ID (BATCH-001)"
          />
          <input
            className="input-sm"
            value={shipmentFilter}
            onChange={(e) => setShipmentFilter(e.target.value)}
            placeholder="Shipment ID (DEMO-4471)"
          />
        </div>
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
                    <span className={actionTone(log.supervisor_action)}>
                      {log.supervisor_action}
                    </span>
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
                    {log.batch_id ? (
                      <Link
                        className="mono-chip"
                        to={`/dispatch?batch=${encodeURIComponent(log.batch_id)}`}
                      >
                        {log.batch_id}
                      </Link>
                    ) : (
                      <small>—</small>
                    )}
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
