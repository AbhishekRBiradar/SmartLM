import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import {
  AlertTriangle,
  ArrowUpRight,
  Boxes,
  CalendarClock,
  CheckCircle2,
  Package,
  Search,
  ShieldAlert,
  ShieldCheck,
} from 'lucide-react'
import { getShipments, getSummary } from '../api'
import type { Shipment } from '../types'

export function Metric({
  label,
  value,
  note,
  icon: Icon,
  tone = 'teal',
}: {
  label: string
  value: string | number
  note: string
  icon: React.ComponentType<{ size?: number }>
  tone?: string
}) {
  return (
    <div className="metric">
      <div className={`metricicon ${tone}`}>
        <Icon size={18} />
      </div>
      <small>{label}</small>
      <strong>{value}</strong>
      <p>{note}</p>
    </div>
  )
}

export function stateBadgeClass(state: string): string {
  if (state === 'READY_FOR_DISPATCH' || state === 'DISPATCHED' || state === 'DELIVERED') {
    return 'state ok'
  }
  if (state === 'DISPATCH_BLOCKED') return 'state danger'
  if (state === 'HELD' || state === 'SPLIT_DISPATCHED') return 'state warn'
  return 'state'
}

export default function Dashboard() {
  const [search, setSearch] = useState('')
  const summary = useQuery({ queryKey: ['summary'], queryFn: getSummary })
  const shipments = useQuery({
    queryKey: ['shipments', 'dashboard', search],
    queryFn: () => getShipments({ search, limit: 200 }),
  })
  const rows = shipments.data ?? []
  const error = summary.error || shipments.error

  return (
    <div className="page">
      <div className="heading">
        <div>
          <small className="eyebrow">SATURDAY OPERATIONS · PHASE 2 INTEGRITY</small>
          <h1>Operations command</h1>
          <p>Monitor hub inventory, dispatch readiness, blocked batches, and operational holds.</p>
        </div>
        <div className="head-actions">
          <Link className="btn primary" to="/dispatch">
            <Boxes size={15} /> Open dispatch validation
          </Link>
          <div className="date">
            <CalendarClock size={15} />
            {summary.data?.business_date ?? 'Loading date'}
          </div>
        </div>
      </div>

      {error && (
        <div className="error">Unable to load API. Start FastAPI and check backend connectivity.</div>
      )}

      <div className="metrics">
        <Metric
          label="AT HUB"
          value={summary.data?.total_at_hub ?? '—'}
          note="Active hub inventory"
          icon={Package}
        />
        <Metric
          label="READY FOR DISPATCH"
          value={summary.data?.ready_for_dispatch ?? '—'}
          note={`${summary.data?.open_batches ?? 0} open batch(es)`}
          icon={ShieldCheck}
          tone="blue"
        />
        <Metric
          label="HELD / AGING"
          value={`${summary.data?.held_shipments ?? '—'} / ${summary.data?.aging_alerts ?? '—'}`}
          note="Hard Hold / 3+ days at hub"
          icon={AlertTriangle}
          tone="amber"
        />
        <Metric
          label="BLOCKED / SLA"
          value={`${summary.data?.dispatch_blocked ?? '—'} / ${summary.data?.sla_critical ?? '—'}`}
          note="Dispatch blocked / SLA critical"
          icon={ShieldAlert}
          tone="red"
        />
      </div>

      <div className="split">
        <div className="panel">
          <small>PAYMENT MIX &amp; EARLY ARRIVALS</small>
          <p>
            COD <b>{summary.data?.cod_shipments ?? '—'}</b>
          </p>
          <p>
            PREPAID <b>{summary.data?.prepaid_shipments ?? '—'}</b>
          </p>
          <p>
            EARLY ARRIVALS <b>{summary.data?.early_arrivals ?? '—'}</b>
          </p>
        </div>
        <div className="panel">
          <small>HUB CAPACITY UTILIZATION</small>
          <strong>{summary.data?.hub_occupancy_pct ?? '—'}%</strong>
          <div className="bar">
            <i style={{ width: `${Math.min(100, summary.data?.hub_occupancy_pct ?? 0)}%` }} />
          </div>
          <p>Estimated from shipment size · Threshold 85%</p>
        </div>
      </div>

      <section>
        <div className="sectionhead">
          <div>
            <small className="eyebrow">LIVE FROM THE DATABASE</small>
            <h2>Active hub inventory</h2>
            <p>Click any Master AWB to manage child pieces, Hard Hold, or state transitions.</p>
          </div>
          <small>{rows.length} RECORDS</small>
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
          <small>● SYNTHETIC DATA</small>
        </div>
        <div className="tablebox">
          <table>
            <thead>
              <tr>
                <th>SHIPMENT / AWB</th>
                <th>CUSTOMER</th>
                <th>PAYMENT</th>
                <th>BATCH</th>
                <th>HUB AGE</th>
                <th>BOXES</th>
                <th>STATE</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {shipments.isLoading ? (
                <tr>
                  <td colSpan={8} className="empty">
                    Loading shipment records…
                  </td>
                </tr>
              ) : rows.length === 0 ? (
                <tr>
                  <td colSpan={8} className="empty">
                    No shipments match this search.
                  </td>
                </tr>
              ) : (
                rows.slice(0, 60).map((s: Shipment) => (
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
                      {s.dispatch_batch_id ? (
                        <span className="mono-chip">{s.dispatch_batch_id}</span>
                      ) : (
                        <small>Unassigned</small>
                      )}
                    </td>
                    <td>
                      <span
                        className={
                          s.hub_age_days >= 5 ? 'age high' : s.hub_age_days >= 3 ? 'age mid' : 'age'
                        }
                      >
                        {s.hub_age_days}d
                      </span>
                    </td>
                    <td>
                      <span className={s.pieces_scanned < s.pieces_expected ? 'bad' : 'good'}>
                        {s.pieces_scanned}/{s.pieces_expected}
                      </span>
                    </td>
                    <td>
                      <span className={stateBadgeClass(s.lifecycle_state)}>
                        {s.lifecycle_state.replaceAll('_', ' ')}
                      </span>
                    </td>
                    <td>
                      <Link to={`/shipments/${s.shipment_id}`}>
                        <ArrowUpRight size={15} />
                      </Link>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
        <div className="foot">Showing up to 60 of {rows.length} matching shipments · Values are synthetic.</div>
      </section>

      <div className="phase">
        <CheckCircle2 size={17} />
        <div>
          <b>Phase 2 Operational Integrity is active.</b>
          <small>
            Master AWB/piece controls, barcode anomaly detection, closure gates, Hard Hold, Split Dispatch, and supervisor audit logging are enforced on the backend.
          </small>
        </div>
      </div>
    </div>
  )
}
