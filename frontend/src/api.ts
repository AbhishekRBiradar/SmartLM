import type {
  AdvancedOverview,
  AgingQueueResponse,
  AnalyticsOverview,
  AuditLog,
  AuthTokenResponse,
  AuthUser,
  BatchDetail,
  BatchSummary,
  BoxScan,
  CVInspection,
  ConfirmationLinkOut,
  ConfirmationPrompt,
  CustomerConfirmationResult,
  CustomerContact,
  CustomerOption,
  DelhiveryImportResult,
  ExternalEvaluateResponse,
  ExternalOutcomesResponse,
  OutcomeScorecard,
  Recommendation,
  ShapExplanation,
  Shipment,
  ShipmentDecisionFlow,
  ShipmentDetail,
  ShipmentPiece,
  Summary,
  ValidationReport,
} from './types'

const API = import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000'
const TOKEN_KEY = 'smartlm-auth-token'

let unauthorizedHandler: (() => void) | null = null

export function setUnauthorizedHandler(fn: (() => void) | null): void {
  unauthorizedHandler = fn
}

export function getStoredToken(): string | null {
  try {
    return window.localStorage.getItem(TOKEN_KEY)
  } catch {
    return null
  }
}

export function setStoredToken(token: string | null): void {
  try {
    if (token) {
      window.localStorage.setItem(TOKEN_KEY, token)
    } else {
      window.localStorage.removeItem(TOKEN_KEY)
    }
  } catch {
    // Ignore storage access failures in restricted environments.
  }
}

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

async function safeFetch(path: string, init?: RequestInit): Promise<Response> {
  try {
    return await fetch(`${API}${path}`, init)
  } catch {
    throw new Error(
      `Cannot connect to SmartLM API (${API}). Ensure FastAPI is running (uvicorn app.main:app --reload).`
    )
  }
}

async function request<T>(path: string, init?: RequestInit, skipAuthRedirect = false): Promise<T> {
  const token = getStoredToken()
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...((init?.headers as Record<string, string> | undefined) || {}),
  }
  if (token && !headers.Authorization) {
    headers.Authorization = `Bearer ${token}`
  }

  const r = await safeFetch(path, {
    ...init,
    headers,
  })
  if (r.status === 401 && !skipAuthRedirect && unauthorizedHandler) {
    unauthorizedHandler()
  }
  if (!r.ok) {
    throw new Error(await parseErrorMessage(r))
  }
  if (r.status === 204) {
    return undefined as T
  }
  return r.json() as Promise<T>
}

export async function downloadAuthenticatedFile(path: string, fallbackFilename: string): Promise<void> {
  const token = getStoredToken()
  const r = await safeFetch(path, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  })
  if (r.status === 401 && unauthorizedHandler) {
    unauthorizedHandler()
  }
  if (!r.ok) {
    throw new Error(await parseErrorMessage(r))
  }
  const blob = await r.blob()
  const cd = r.headers.get('Content-Disposition') || ''
  const match = cd.match(/filename="?([^"]+)"?/i)
  const filename = match?.[1] || fallbackFilename

  const url = window.URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.setTimeout(() => window.URL.revokeObjectURL(url), 1000)
}

export const loginUser = (username: string, password: string) =>
  request<AuthTokenResponse>(
    '/auth/login',
    { method: 'POST', body: JSON.stringify({ username, password }) },
    true
  )

export const getCurrentUser = () => request<AuthUser>('/auth/me')
export const getUsers = () => request<AuthUser[]>('/auth/users')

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
  actor?: string
}) => request<ShipmentDetail>('/shipments', { method: 'POST', body: JSON.stringify(payload) })

export const getShipment = (id: string) =>
  request<ShipmentDetail>(`/shipments/${encodeURIComponent(id)}`)

export const addShipmentPiece = (id: string, payload: { child_awb?: string; actor?: string }) =>
  request<ShipmentPiece>(`/shipments/${encodeURIComponent(id)}/pieces`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const updateExpectedBoxes = (id: string, payload: { expected_box_count: number; actor?: string }) =>
  request<ShipmentPiece[]>(`/shipments/${encodeURIComponent(id)}/expected-boxes`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  })

export const removeShipmentPiece = (shipmentId: string, pieceId: string) =>
  request<void>(
    `/shipments/${encodeURIComponent(shipmentId)}/pieces/${encodeURIComponent(pieceId)}`,
    { method: 'DELETE' }
  )

export const transitionShipmentState = (
  id: string,
  payload: { target_state: string; actor?: string; reason?: string }
) =>
  request<ShipmentDetail>(`/shipments/${encodeURIComponent(id)}/transition`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const hardHoldShipment = (
  id: string,
  payload: { actor?: string; reason: string; hold_days: number }
) =>
  request<ShipmentDetail>(`/shipments/${encodeURIComponent(id)}/hard-hold`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const releaseHoldShipment = (
  id: string,
  payload: { actor?: string; reason: string; target_state: string }
) =>
  request<ShipmentDetail>(`/shipments/${encodeURIComponent(id)}/release-hold`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const splitDispatchShipment = (
  id: string,
  payload: { actor?: string; override_reason: string }
) =>
  request<ShipmentDetail>(`/shipments/${encodeURIComponent(id)}/split-dispatch`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const getBatches = () => request<BatchSummary[]>('/batches')

export const createBatch = (payload: {
  batch_id?: string
  cut_off_time?: string
  default_rider_id?: string
  bag_seal_no?: string
  actor?: string
}) => request<BatchDetail>('/batches', { method: 'POST', body: JSON.stringify(payload) })

export const getBatchDetail = (batchId: string) =>
  request<BatchDetail>(`/batches/${encodeURIComponent(batchId)}`)

export const updateBatchManifest = (
  batchId: string,
  payload: {
    default_rider_id?: string
    bag_seal_no?: string
    vehicle_type?: string
    max_weight_kg?: number
    max_volume_units?: number
    shipment_updates?: { shipment_id: string; assigned_rider?: string; bag_seal_no?: string }[]
  }
) =>
  request<BatchDetail>(`/batches/${encodeURIComponent(batchId)}/manifest`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })

export const assignBatchShipments = (
  batchId: string,
  payload: { shipment_ids: string[]; actor?: string }
) =>
  request<BatchDetail>(`/batches/${encodeURIComponent(batchId)}/assign`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const removeBatchShipment = (batchId: string, shipmentId: string) =>
  request<BatchDetail>(
    `/batches/${encodeURIComponent(batchId)}/shipments/${encodeURIComponent(shipmentId)}`,
    { method: 'DELETE' }
  )

export const scanBatchBarcode = (batchId: string, payload: { barcode: string; actor?: string }) =>
  request<BoxScan>(`/batches/${encodeURIComponent(batchId)}/scan`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const resolveScanAnomaly = (
  batchId: string,
  scanId: string,
  payload: { actor?: string; reason: string }
) =>
  request<BoxScan>(
    `/batches/${encodeURIComponent(batchId)}/scans/${encodeURIComponent(scanId)}/resolve`,
    { method: 'POST', body: JSON.stringify(payload) }
  )

export const validateBatch = (batchId: string) =>
  request<BatchDetail>(`/batches/${encodeURIComponent(batchId)}/validate`, { method: 'POST' })

export const closeBatch = (
  batchId: string,
  payload: { actor?: string; override_reason?: string; force_override?: boolean }
) =>
  request<BatchDetail>(`/batches/${encodeURIComponent(batchId)}/close`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const getBatchManifestPdfPath = (batchId: string) =>
  `/batches/${encodeURIComponent(batchId)}/manifest.pdf`

export const getBatchLabelsPdfPath = (batchId: string) =>
  `/batches/${encodeURIComponent(batchId)}/labels.pdf`

export const getShipmentLabelPdfPath = (shipmentId: string) =>
  `/shipments/${encodeURIComponent(shipmentId)}/label.pdf`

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
  actor?: string
  auto_assign_batches: boolean
}) =>
  request<DelhiveryImportResult>('/integrations/delhivery/import', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const importCarrierSheet = (payload: {
  filename: string
  csv_text?: string
  content_base64?: string
  auto_assign_batches: boolean
}) =>
  request<DelhiveryImportResult>('/integrations/sheets/import', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const getSheetTemplateXlsxPath = (): string => '/integrations/sheets/template.xlsx'

export const evaluateExternalApi = (payload: {
  mode: 'hybrid' | 'rule'
  target_date?: string
  persist: boolean
  shipments: Array<Record<string, unknown>>
}) =>
  request<ExternalEvaluateResponse>('/integrations/v1/evaluate', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export function getDecisionSheetPath(params: {
  fmt: 'csv' | 'xlsx'
  mode?: 'hybrid' | 'rule'
  batch_id?: string
}): string {
  const qs = new URLSearchParams()
  if (params.mode) qs.set('mode', params.mode)
  if (params.batch_id) qs.set('batch_id', params.batch_id)
  const qStr = qs.toString()
  return `/integrations/sheets/decisions.${params.fmt}${qStr ? `?${qStr}` : ''}`
}

export const submitExternalOutcomes = (payload: {
  outcomes: Array<Record<string, unknown>>
}) =>
  request<ExternalOutcomesResponse>('/integrations/v1/outcomes', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export function getDelhiveryExportPath(params?: {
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
  return `/integrations/delhivery/export${qStr ? `?${qStr}` : ''}`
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

export const generateRecommendations = (opts?: { actor?: string; mode?: 'hybrid' | 'rule' }) =>
  request<Recommendation[]>(
    `/recommendations/generate?mode=${encodeURIComponent(opts?.mode ?? 'hybrid')}`,
    {
      method: 'POST',
      body: JSON.stringify({ actor: opts?.actor, mode: opts?.mode ?? 'hybrid' }),
    }
  )

export const getShipmentDecisionFlow = (shipmentId: string, mode: 'hybrid' | 'rule' = 'hybrid') =>
  request<ShipmentDecisionFlow>(
    `/shipments/${encodeURIComponent(shipmentId)}/decision-flow?mode=${encodeURIComponent(mode)}`
  )

export const updateCustomerSchedule = (
  customerId: string,
  payload: {
    customer_type?: string
    receiving_days?: number[]
    sunday_delivery_allowed?: boolean
    accepts_early_delivery?: string
    preferred_time_window?: string
    accepts_heavy_deliveries?: boolean
  }
) =>
  request<ShipmentDetail['customer']>(`/customers/${encodeURIComponent(customerId)}/schedule`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })

export const applyRecommendation = (
  recommendationId: string,
  payload: { actor?: string; override_action?: string; override_reason?: string }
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
  actor?: string
  forced_response?: string
}) =>
  request<CustomerContact>('/contacts/simulate', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const simulateBatchContacts = (payload: {
  channel: string
  actor?: string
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
  actor?: string
}) =>
  request<CVInspection>('/advanced/cv/inspect', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const verifyCVInspection = (
  inspectionId: string,
  payload: { verified_damaged: boolean; notes?: string }
) =>
  request<CVInspection>(`/advanced/cv/inspections/${encodeURIComponent(inspectionId)}/verify`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const getOutcomeScorecard = (
  mode: 'hybrid' | 'rule' = 'hybrid',
  source: 'all' | 'external' | 'synthetic' = 'all'
) =>
  request<OutcomeScorecard>(
    `/evaluation/scorecard?mode=${encodeURIComponent(mode)}&source=${encodeURIComponent(source)}`
  )

export const getValidationReport = (
  mode: 'hybrid' | 'rule' = 'hybrid',
  source: 'all' | 'external' | 'synthetic' = 'all'
) =>
  request<ValidationReport>(
    `/evaluation/validation-report?mode=${encodeURIComponent(mode)}&source=${encodeURIComponent(source)}`
  )

export const issueConfirmationLink = (payload: {
  shipment_id: string
  channel?: string
  ttl_hours?: number
  base_url?: string
}) =>
  request<ConfirmationLinkOut>('/contacts/confirm-links', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const getConfirmationPrompt = (token: string) =>
  request<ConfirmationPrompt>(
    `/contacts/confirm/${encodeURIComponent(token)}`,
    undefined,
    true
  )

export const submitConfirmationChoice = (
  token: string,
  payload: {
    preference: string
    requested_date?: string | null
    requested_address?: string | null
    requested_pincode?: string | null
    note?: string
  }
) =>
  request<CustomerConfirmationResult>(
    `/contacts/confirm/${encodeURIComponent(token)}`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
    true
  )

export const resolveAddressChange = (
  shipmentId: string,
  payload: {
    action: 'approve_reroute' | 'transfer_hub' | 'keep_original'
    approved_address?: string
    approved_pincode?: string
    target_hub_id?: string
    reason: string
  }
) =>
  request<ShipmentDetail>(`/shipments/${encodeURIComponent(shipmentId)}/resolve-address`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const getSupportedCarriers = () =>
  request<{
    count: number
    carriers: { code: string; name: string; key_headers: string[]; notes: string }[]
  }>('/integrations/carriers')
