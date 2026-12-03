import type {
  AdvancedOverview,
  AgingQueueResponse,
  AnalyticsOverview,
  AuditLog,
  BatchDetail,
  BatchSummary,
  BoxScan,
  CVInspection,
  CustomerContact,
  CustomerOption,
  DelhiveryImportResult,
  Recommendation,
  ShapExplanation,
  Shipment,
  ShipmentDetail,
  ShipmentPiece,
  Summary,
} from './types'

const API = import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000'

async function parseErrorMessage(r: Response): Promise<string> {
  try {
    const body = await r.json()
    const detail = body?.detail
    if (typeof detail === 'string') return detail
    if (detail && typeof detail === 'object') {
      if (typeof detail.message === 'string') {
        const issues = Array.isArray(detail.blocking_issues) ? detail.blocking_issues.join('; ') : ''
        return issues ? `${detail.message}: ${issues}` : detail.message
      }
      if (Array.isArray(detail)) {
        return detail.map((d: { msg?: string }) => d.msg || JSON.stringify(d)).join('; ')
      }
    }
  } catch {
    // Fall back to HTTP status text when body is not JSON.
  }
  return `API error ${r.status}`
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(`${API}${path}`, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
    ...init,
  })
  if (!r.ok) {
    throw new Error(await parseErrorMessage(r))
  }
  if (r.status === 204) {
    return undefined as T
  }
  return r.json() as Promise<T>
}

export const getSummary = () => request<Summary>('/dashboard/summary')

export const getCustomers = () => request<CustomerOption[]>('/customers?limit=100')

export const getShipments = (params?: {
  search?: string
  state?: string
  payment_mode?: string
  include_history?: boolean
  unassigned_only?: boolean
  limit?: number
}) => {
  const qs = new URLSearchParams()
  qs.set('limit', String(params?.limit ?? 200))
  if (params?.search) qs.set('search', params.search)
  if (params?.state) qs.set('state', params.state)
  if (params?.payment_mode) qs.set('payment_mode', params.payment_mode)
  if (params?.include_history) qs.set('include_history', 'true')
  if (params?.unassigned_only) qs.set('unassigned_only', 'true')
  return request<Shipment[]>(`/shipments?${qs.toString()}`)
}

export const createShipment = (payload: {
  master_awb: string
  order_id: string
  customer_id: string
  promised_date: string
  payment_mode: string
  cod_amount: number
  order_value: number
  shipment_size: string
  weight_kg: number
  expected_box_count: number
  actor: string
}) => request<ShipmentDetail>('/shipments', { method: 'POST', body: JSON.stringify(payload) })

export const getShipment = (id: string) =>
  request<ShipmentDetail>(`/shipments/${encodeURIComponent(id)}`)

export const addShipmentPiece = (id: string, payload: { child_awb?: string; actor: string }) =>
  request<ShipmentPiece>(`/shipments/${encodeURIComponent(id)}/pieces`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const updateExpectedBoxes = (id: string, payload: { expected_box_count: number; actor: string }) =>
  request<ShipmentPiece[]>(`/shipments/${encodeURIComponent(id)}/expected-boxes`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  })

export const removeShipmentPiece = (shipmentId: string, pieceId: string, actor = 'supervisor') =>
  request<void>(
    `/shipments/${encodeURIComponent(shipmentId)}/pieces/${encodeURIComponent(pieceId)}?actor=${encodeURIComponent(actor)}`,
    { method: 'DELETE' }
  )

export const transitionShipmentState = (
  id: string,
  payload: { target_state: string; actor: string; reason?: string }
) =>
  request<ShipmentDetail>(`/shipments/${encodeURIComponent(id)}/transition`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const hardHoldShipment = (
  id: string,
  payload: { actor: string; reason: string; hold_days: number }
) =>
  request<ShipmentDetail>(`/shipments/${encodeURIComponent(id)}/hard-hold`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const releaseHoldShipment = (
  id: string,
  payload: { actor: string; reason: string; target_state: string }
) =>
  request<ShipmentDetail>(`/shipments/${encodeURIComponent(id)}/release-hold`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const splitDispatchShipment = (
  id: string,
  payload: { actor: string; override_reason: string }
) =>
  request<ShipmentDetail>(`/shipments/${encodeURIComponent(id)}/split-dispatch`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const getBatches = () => request<BatchSummary[]>('/batches')

export const createBatch = (payload: {
  batch_id?: string
  cut_off_time?: string
  actor: string
}) => request<BatchDetail>('/batches', { method: 'POST', body: JSON.stringify(payload) })

export const getBatchDetail = (batchId: string) =>
  request<BatchDetail>(`/batches/${encodeURIComponent(batchId)}`)

export const assignBatchShipments = (
  batchId: string,
  payload: { shipment_ids: string[]; actor: string }
) =>
  request<BatchDetail>(`/batches/${encodeURIComponent(batchId)}/assign`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const removeBatchShipment = (batchId: string, shipmentId: string, actor = 'supervisor') =>
  request<BatchDetail>(
    `/batches/${encodeURIComponent(batchId)}/shipments/${encodeURIComponent(shipmentId)}?actor=${encodeURIComponent(actor)}`,
    { method: 'DELETE' }
  )

export const scanBatchBarcode = (batchId: string, payload: { barcode: string; actor: string }) =>
  request<BoxScan>(`/batches/${encodeURIComponent(batchId)}/scan`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const resolveScanAnomaly = (
  batchId: string,
  scanId: string,
  payload: { actor: string; reason: string }
) =>
  request<BoxScan>(
    `/batches/${encodeURIComponent(batchId)}/scans/${encodeURIComponent(scanId)}/resolve`,
    { method: 'POST', body: JSON.stringify(payload) }
  )

export const validateBatch = (batchId: string, actor = 'supervisor') =>
  request<BatchDetail>(
    `/batches/${encodeURIComponent(batchId)}/validate?actor=${encodeURIComponent(actor)}`,
    { method: 'POST' }
  )

export const closeBatch = (
  batchId: string,
  payload: { actor: string; override_reason?: string; force_override?: boolean }
) =>
  request<BatchDetail>(`/batches/${encodeURIComponent(batchId)}/close`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const getAuditLogs = (params?: {
  shipment_id?: string
  batch_id?: string
  supervisor_action?: string
  limit?: number
}) => {
  const qs = new URLSearchParams()
  qs.set('limit', String(params?.limit ?? 100))
  if (params?.shipment_id) qs.set('shipment_id', params.shipment_id)
  if (params?.batch_id) qs.set('batch_id', params.batch_id)
  if (params?.supervisor_action) qs.set('supervisor_action', params.supervisor_action)
  return request<AuditLog[]>(`/audit-logs?${qs.toString()}`)
}

export const importDelhiveryCsv = (payload: {
  csv_text: string
  filename: string
  actor: string
  auto_assign_batches: boolean
}) =>
  request<DelhiveryImportResult>('/integrations/delhivery/import', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export function getDelhiveryExportUrl(params?: {
  batch_id?: string
  state?: string
  include_history?: boolean
  template_only?: boolean
}): string {
  const qs = new URLSearchParams()
  if (params?.batch_id) qs.set('batch_id', params.batch_id)
  if (params?.state) qs.set('state', params.state)
  if (params?.include_history !== undefined) {
    qs.set('include_history', String(params.include_history))
  }
  if (params?.template_only) qs.set('template_only', 'true')
  const qStr = qs.toString()
  return `${API}/integrations/delhivery/export${qStr ? `?${qStr}` : ''}`
}

export const getRecommendations = (params?: {
  action?: string
  urgency?: string
  status?: string
  shipment_id?: string
  auto_generate?: boolean
}) => {
  const qs = new URLSearchParams()
  if (params?.action) qs.set('action', params.action)
  if (params?.urgency) qs.set('urgency', params.urgency)
  if (params?.status) qs.set('status', params.status)
  if (params?.shipment_id) qs.set('shipment_id', params.shipment_id)
  if (params?.auto_generate) qs.set('auto_generate', 'true')
  const qStr = qs.toString()
  return request<Recommendation[]>(`/recommendations${qStr ? `?${qStr}` : ''}`)
}

export const generateRecommendations = (actor = 'decision_engine') =>
  request<Recommendation[]>('/recommendations/generate', {
    method: 'POST',
    body: JSON.stringify({ actor }),
  })

export const applyRecommendation = (
  recommendationId: string,
  payload: { actor: string; override_action?: string; override_reason?: string }
) =>
  request<{ recommendation_id: string; status: string; lifecycle_state: string }>(
    `/recommendations/${encodeURIComponent(recommendationId)}/apply`,
    { method: 'POST', body: JSON.stringify(payload) }
  )

export const getContacts = (params?: { shipment_id?: string; limit?: number }) => {
  const qs = new URLSearchParams()
  qs.set('limit', String(params?.limit ?? 100))
  if (params?.shipment_id) qs.set('shipment_id', params.shipment_id)
  return request<CustomerContact[]>(`/contacts?${qs.toString()}`)
}

export const simulateContact = (payload: {
  shipment_id: string
  channel: string
  actor: string
  forced_response?: string
}) =>
  request<CustomerContact>('/contacts/simulate', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const simulateBatchContacts = (payload: {
  channel: string
  actor: string
  limit?: number
}) =>
  request<CustomerContact[]>('/contacts/simulate-batch', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const getAnalyticsOverview = () => request<AnalyticsOverview>('/analytics/overview')

export const retrainDeliveryModel = () =>
  request<AnalyticsOverview>('/analytics/train', { method: 'POST' })

export const getAgingQueue = (params?: { aging_tier?: string; sla_pressure?: string }) => {
  const qs = new URLSearchParams()
  if (params?.aging_tier) qs.set('aging_tier', params.aging_tier)
  if (params?.sla_pressure) qs.set('sla_pressure', params.sla_pressure)
  const qStr = qs.toString()
  return request<AgingQueueResponse>(`/aging/queue${qStr ? `?${qStr}` : ''}`)
}

export const getShipmentShap = (shipmentId: string) =>
  request<ShapExplanation>(`/analytics/shap/${encodeURIComponent(shipmentId)}`)

export const getAdvancedOverview = () => request<AdvancedOverview>('/advanced/overview')

export const getCVInspections = (shipmentId?: string) =>
  request<CVInspection[]>(
    `/advanced/cv/inspections${shipmentId ? `?shipment_id=${encodeURIComponent(shipmentId)}` : ''}`
  )

export const runCVInspection = (payload: {
  shipment_id: string
  filename: string
  image_base64?: string
  damage_flags?: string[]
  simulated_condition?: string
  auto_hold_if_damaged?: boolean
  actor: string
}) =>
  request<CVInspection>('/advanced/cv/inspect', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
