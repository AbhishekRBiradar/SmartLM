import { useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ArrowRight, Boxes, LayoutDashboard, Package, Search, ShieldCheck, X } from 'lucide-react'
import { getBatches, getShipments } from '../api'

type CommandItem = {
  id: string
  group: 'WORKSPACE' | 'BATCHES' | 'SHIPMENTS'
  label: string
  meta: string
  path: string
}

export function CommandPalette({
  open,
  onClose,
}: {
  open: boolean
  onClose: () => void
}) {
  const navigate = useNavigate()
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)

  const shipmentsQ = useQuery({
    queryKey: ['shipments', 'cmd', query],
    queryFn: () => getShipments({ search: query.trim() || undefined, limit: 12 }),
    enabled: open,
  })
  const batchesQ = useQuery({
    queryKey: ['batches'],
    queryFn: getBatches,
    enabled: open,
  })

  const items = useMemo<CommandItem[]>(() => {
    const q = query.trim().toLowerCase()
    const allNav: CommandItem[] = [
      {
        id: 'nav-ops',
        group: 'WORKSPACE',
        label: 'Operations Command',
        meta: 'Hub KPIs, telemetry chart & live freight queue',
        path: '/',
      },
      {
        id: 'nav-shipments',
        group: 'WORKSPACE',
        label: 'Shipments & Master AWBs',
        meta: 'Registry, child-piece management & batch staging',
        path: '/shipments',
      },
      {
        id: 'nav-dispatch',
        group: 'WORKSPACE',
        label: 'Dispatch Validation Console',
        meta: 'Barcode scanner dock, anomalies & batch closure gate',
        path: '/dispatch',
      },
      {
        id: 'nav-audit',
        group: 'WORKSPACE',
        label: 'Supervisor Audit Log',
        meta: 'Immutable transition, hold & split dispatch trail',
        path: '/audit',
      },
      {
        id: 'nav-analytics',
        group: 'WORKSPACE',
        label: 'Analytics, ML & Decision Engine',
        meta: 'Delivery probability model, AI recommendations & customer outreach simulator',
        path: '/analytics',
      },
      {
        id: 'nav-scorecard',
        group: 'WORKSPACE',
        label: 'Outcome Scorecard (6 Problem Areas)',
        meta: 'Baseline vs SmartLM evaluation for availability, RTO, damage FNR, MPS & SLA',
        path: '/scorecard',
      },
    ]
    const navItems = allNav.filter(
      (item) => !q || item.label.toLowerCase().includes(q) || item.meta.toLowerCase().includes(q)
    )

    const batchItems: CommandItem[] = (batchesQ.data ?? [])
      .filter((b) => !q || b.batch_id.toLowerCase().includes(q) || b.status.toLowerCase().includes(q))
      .slice(0, 4)
      .map((b) => ({
        id: `batch-${b.batch_id}`,
        group: 'BATCHES',
        label: `Batch ${b.batch_id}`,
        meta: `${b.status.toUpperCase()} · ${b.total_scanned_pieces}/${b.total_expected_pieces} boxes · ${b.shipment_count} shipments`,
        path: `/dispatch?batch=${encodeURIComponent(b.batch_id)}`,
      }))

    const shipmentItems: CommandItem[] = (shipmentsQ.data ?? []).slice(0, 6).map((s) => ({
      id: `shp-${s.shipment_id}`,
      group: 'SHIPMENTS',
      label: `${s.master_awb} · ${s.customer_name}`,
      meta: `${s.lifecycle_state} · ${s.pieces_scanned}/${s.pieces_expected} boxes · ${s.pincode}`,
      path: `/shipments/${s.shipment_id}`,
    }))

    return [...navItems, ...batchItems, ...shipmentItems]
  }, [query, batchesQ.data, shipmentsQ.data])

  useEffect(() => {
    setActiveIndex(0)
  }, [query, open])

  useEffect(() => {
    if (!open) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        onClose()
      } else if (e.key === 'ArrowDown') {
        e.preventDefault()
        setActiveIndex((idx) => (items.length ? (idx + 1) % items.length : 0))
      } else if (e.key === 'ArrowUp') {
        e.preventDefault()
        setActiveIndex((idx) => (items.length ? (idx - 1 + items.length) % items.length : 0))
      } else if (e.key === 'Enter' && items[activeIndex]) {
        e.preventDefault()
        navigate(items[activeIndex].path)
        onClose()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, items, activeIndex, navigate, onClose])

  if (!open) return null

  return (
    <div className="cmd-backdrop" onClick={onClose} role="dialog" aria-modal="true">
      <div className="cmd-modal" onClick={(e) => e.stopPropagation()}>
        <div className="cmd-input-row">
          <Search size={16} />
          <input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Jump to Master AWB, customer, batch, or workspace view…"
          />
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close palette">
            <X size={14} />
          </button>
        </div>

        <div className="cmd-list">
          {items.length === 0 ? (
            <div className="empty">No matching shipments, batches, or views.</div>
          ) : (
            items.map((item, idx) => {
              const Icon =
                item.group === 'BATCHES'
                  ? Boxes
                  : item.group === 'SHIPMENTS'
                    ? Package
                    : item.id === 'nav-audit'
                      ? ShieldCheck
                      : LayoutDashboard
              return (
                <button
                  key={item.id}
                  type="button"
                  className={idx === activeIndex ? 'cmd-item active' : 'cmd-item'}
                  onMouseEnter={() => setActiveIndex(idx)}
                  onClick={() => {
                    navigate(item.path)
                    onClose()
                  }}
                >
                  <span className="cmd-item-icon">
                    <Icon size={14} />
                  </span>
                  <div className="cmd-item-text">
                    <b>{item.label}</b>
                    <small>{item.meta}</small>
                  </div>
                  <span className="cmd-tag">{item.group}</span>
                  <ArrowRight size={13} className="cmd-arrow" />
                </button>
              )
            })
          )}
        </div>

        <div className="cmd-foot">
          <span>↑↓ Navigate</span>
          <span>↵ Open</span>
          <span>ESC Close</span>
        </div>
      </div>
    </div>
  )
}
