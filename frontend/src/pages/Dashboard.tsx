import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import {
  AlertTriangle,
  ArrowUpRight,
  Boxes,
  CalendarClock,
  Package,
  Search,
  ShieldAlert,
  ShieldCheck,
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
import { getShipments, getSummary } from '../api'
import { AnimatedNumber } from '../components/AnimatedNumber'
import { ShipmentInspector, stateBadgeClass } from '../components/ShipmentInspector'
import { useTheme } from '../components/ThemeContext'
import type { Shipment } from '../types'

export { stateBadgeClass }

export function Metric({
  label,
  value,
  note,
  icon: Icon,
  tone = 'teal',
  onClick,
  active = false,
}: {
  label: string
  value: React.ReactNode
  note: string
  icon: React.ComponentType<{ size?: number | string }>
  tone?: string
  onClick?: () => void
  active?: boolean
}) {
  const handleMove = (e: React.MouseEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect()
    e.currentTarget.style.setProperty('--mx', `${e.clientX - rect.left}px`)
    e.currentTarget.style.setProperty('--my', `${e.clientY - rect.top}px`)
  }

  return (
    <div
      className={`metric spotlight-card${onClick ? ' clickable' : ''}${active ? ' metric-active' : ''}`}
      onMouseMove={handleMove}
      onClick={onClick}
      role={onClick ? 'button' : undefined}
      tabIndex={onClick ? 0 : undefined}
      onKeyDown={
        onClick
          ? (e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault()
                onClick()
              }
            }
          : undefined
      }
    >
      <div className={`metricicon ${tone}`}>
        <Icon size={18} />
      </div>
      <small>{label}</small>
      <strong>{value}</strong>
      <p>{note}</p>
    </div>
  )
}

function ChartTooltip({
  active,
  payload,
}: {
  active?: boolean
  payload?: Array<{ value?: number; payload?: { label?: string } }>
}) {
  if (!active || !payload?.length) return null
  const item = payload[0]
  return (
    <div className="chart-tooltip">
      <small>{item.payload?.label}</small>
      <b>{item.value} shipments</b>
    </div>
  )
}

type QueueTab = 'ALL' | 'PARTIAL' | 'BLOCKED' | 'HELD' | 'EARLY' | 'READY'

export default function Dashboard() {
  const { theme } = useTheme()
  const tickColor = theme === 'light' ? '#5d645a' : '#93978c'
  const [search, setSearch] = useState('')
  const [tab, setTab] = useState<QueueTab>('ALL')
  const [selectedId, setSelectedId] = useState<string | null>('DEMO-4471')

  const summary = useQuery({ queryKey: ['summary'], queryFn: getSummary })
  const shipments = useQuery({
    queryKey: ['shipments', 'dashboard', search],
    queryFn: () => getShipments({ search, limit: 200 }),
  })

  const allRows = shipments.data ?? []

  const filteredRows = useMemo(() => {
    return allRows.filter((s) => {
      if (tab === 'BLOCKED') return s.lifecycle_state === 'DISPATCH_BLOCKED'
      if (tab === 'HELD') return s.lifecycle_state === 'HELD'
      if (tab === 'READY') return s.lifecycle_state === 'READY_FOR_DISPATCH'
      if (tab === 'EARLY') return s.days_early > 0
      if (tab === 'PARTIAL') return s.pieces_scanned < s.pieces_expected
      return true
    })
  }, [allRows, tab])

  const chartData = useMemo(() => {
    const counts = {
      AT_HUB: 0,
      CONFIRMED: 0,
      READY: 0,
      BLOCKED: 0,
      HELD: 0,
    }
    for (const s of allRows) {
      if (s.lifecycle_state === 'AT_HUB') counts.AT_HUB += 1
      else if (s.lifecycle_state === 'CUSTOMER_CONFIRMED') counts.CONFIRMED += 1
      else if (s.lifecycle_state === 'READY_FOR_DISPATCH') counts.READY += 1
      else if (s.lifecycle_state === 'DISPATCH_BLOCKED') counts.BLOCKED += 1
      else if (s.lifecycle_state === 'HELD') counts.HELD += 1
    }
    return [
      { label: 'AT HUB', count: counts.AT_HUB, color: '#00aebb' },
      { label: 'CONFIRMED', count: counts.CONFIRMED, color: '#6eb5d0' },
      { label: 'READY', count: counts.READY, color: '#45c79e' },
      { label: 'HELD', count: counts.HELD, color: '#e6b95e' },
      { label: 'BLOCKED', count: counts.BLOCKED, color: '#e77d70' },
    ]
  }, [allRows])

  const activeInspectorId = useMemo(() => {
    if (!selectedId) return null
    if (allRows.length === 0) return selectedId
    if (allRows.some((r) => r.shipment_id === selectedId)) return selectedId
    return allRows[0].shipment_id
  }, [selectedId, allRows])

  const error = summary.error || shipments.error

  return (
    <div className="page">
      <div className="heading">
        <div>
          <small className="eyebrow">FREIGHT_COMMAND · HUB TELEMETRY</small>
          <h1>Operations command</h1>
          <p>
            Inspect hub telemetry, filter blocked or partial loads, and take immediate integrity actions without leaving the queue.
          </p>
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
          value={<AnimatedNumber value={summary.data?.total_at_hub} />}
          note="Click to view full active queue"
          icon={Package}
          active={tab === 'ALL'}
          onClick={() => setTab('ALL')}
        />
        <Metric
          label="READY FOR DISPATCH"
          value={<AnimatedNumber value={summary.data?.ready_for_dispatch} />}
          note={`${summary.data?.open_batches ?? 0} open batch(es) · Click to filter`}
          icon={ShieldCheck}
          tone="blue"
          active={tab === 'READY'}
          onClick={() => setTab((prev) => (prev === 'READY' ? 'ALL' : 'READY'))}
        />
        <Metric
          label="HELD / EARLY"
          value={
            <>
              <AnimatedNumber value={summary.data?.held_shipments} /> /{' '}
              <AnimatedNumber value={summary.data?.early_arrivals} />
            </>
          }
          note="Hard Hold / Early arrivals · Click to filter held"
          icon={AlertTriangle}
          tone="amber"
          active={tab === 'HELD'}
          onClick={() => setTab((prev) => (prev === 'HELD' ? 'ALL' : 'HELD'))}
        />
        <Metric
          label="BLOCKED / SLA"
          value={
            <>
              <AnimatedNumber value={summary.data?.dispatch_blocked} /> /{' '}
              <AnimatedNumber value={summary.data?.sla_critical} />
            </>
          }
          note="Dispatch blocked / SLA critical · Click to filter"
          icon={ShieldAlert}
          tone="red"
          active={tab === 'BLOCKED'}
          onClick={() => setTab((prev) => (prev === 'BLOCKED' ? 'ALL' : 'BLOCKED'))}
        />
      </div>

      <div className="bento-telemetry">
        <div className="panel">
          <div className="inspector-card-head">
            <small>HUB LIFECYCLE DISTRIBUTION</small>
            <small className="mono">{allRows.length} ACTIVE</small>
          </div>
          <div className="chart-wrap">
            <ResponsiveContainer width="100%" height={150}>
              <BarChart data={chartData} margin={{ top: 8, right: 8, left: -24, bottom: 0 }}>
                <XAxis
                  dataKey="label"
                  tick={{ fill: tickColor, fontSize: 11, fontFamily: 'DM Mono' }}
                  axisLine={false}
                  tickLine={false}
                />
                <YAxis
                  tick={{ fill: tickColor, fontSize: 11, fontFamily: 'DM Mono' }}
                  axisLine={false}
                  tickLine={false}
                  allowDecimals={false}
                />
                <Tooltip cursor={{ fill: 'rgba(255,255,255,0.03)' }} content={<ChartTooltip />} />
                <Bar dataKey="count" radius={[5, 5, 0, 0]} maxBarSize={38}>
                  {chartData.map((entry) => (
                    <Cell key={entry.label} fill={entry.color} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="panel stack">
          <div>
            <small>ESTIMATED HUB CAPACITY UTILIZATION</small>
            <div className="cap-row">
              <strong>
                <AnimatedNumber value={summary.data?.hub_occupancy_pct} decimals={1} suffix="%" />
              </strong>
              <span className="mono-chip">Threshold 85%</span>
            </div>
            <div className="bar">
              <i style={{ width: `${Math.min(100, summary.data?.hub_occupancy_pct ?? 0)}%` }} />
            </div>
            <p className="muted-note">
              Estimated from shipment size units (S=1, M=2, L=4, B=7) · Not physical sensor data
            </p>
          </div>
          <div className="mix-grid">
            <div className="mix-cell">
              <small>COD</small>
              <b>
                <AnimatedNumber value={summary.data?.cod_shipments} />
              </b>
            </div>
            <div className="mix-cell">
              <small>PREPAID</small>
              <b>
                <AnimatedNumber value={summary.data?.prepaid_shipments} />
              </b>
            </div>
            <div className="mix-cell">
              <small>AGING 3D+</small>
              <b>
                <AnimatedNumber value={summary.data?.aging_alerts} />
              </b>
            </div>
          </div>
        </div>
      </div>

      <div className="command-workspace">
        <section className="queue-column">
          <div className="sectionhead">
            <div>
              <small className="eyebrow">QUEUE_LIVE · CLICK ROW TO INSPECT</small>
              <h2>Freight queue ({filteredRows.length})</h2>
            </div>
            <div className="pills">
              {(['ALL', 'PARTIAL', 'BLOCKED', 'HELD', 'EARLY', 'READY'] as QueueTab[]).map((t) => (
                <button
                  key={t}
                  type="button"
                  className={tab === t ? 'pill active' : 'pill'}
                  onClick={() => setTab(t)}
                >
                  {t}
                </button>
              ))}
            </div>
          </div>

          <div className="tools">
            <div className="search">
              <Search size={15} />
              <input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Filter AWB, customer, or pincode…"
              />
            </div>
            <small>● INTERACTIVE INSPECTOR LINKED</small>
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
                  <th>CURRENT STATUS</th>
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
                ) : filteredRows.length === 0 ? (
                  <tr>
                    <td colSpan={8} className="empty">
                      No shipments match this filter.
                    </td>
                  </tr>
                ) : (
                  filteredRows.slice(0, 60).map((s: Shipment) => {
                    const isSelected = activeInspectorId === s.shipment_id
                    return (
                      <tr
                        key={s.shipment_id}
                        className={isSelected ? 'row-selected' : 'row-interactive'}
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
                          <small>
                            {s.dispatch_batch_id ? `Batch ${s.dispatch_batch_id}` : `Hub ${s.parent_dispatch_center}`}
                          </small>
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
                            {s.dws_weight_g}g · MoT {s.mot_of_transport}
                          </small>
                        </td>
                        <td>
                          <span className={stateBadgeClass(s.lifecycle_state)}>
                            {s.current_status} · {s.status_type}
                          </span>
                          <small>{s.lifecycle_state.replaceAll('_', ' ')}</small>
                        </td>
                        <td onClick={(e) => e.stopPropagation()}>
                          <Link
                            to={`/shipments/${s.shipment_id}`}
                            className="icon-btn"
                            title="Open full profile"
                          >
                            <ArrowUpRight size={15} />
                          </Link>
                        </td>
                      </tr>
                    )
                  })
                )}
              </tbody>
            </table>
          </div>
          <div className="foot">
            Showing up to 60 of {filteredRows.length} matching loads · Select any row to inspect &amp; act on the right.
          </div>
        </section>

        <ShipmentInspector shipmentId={activeInspectorId} onClose={() => setSelectedId(null)} />
      </div>
    </div>
  )
}
