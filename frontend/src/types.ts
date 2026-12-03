export type CustomerOption = {
  customer_id: string
  name: string
  customer_type: string
  pincode: string
}

export type ShipmentPiece = {
  piece_id: string
  shipment_id?: string
  child_awb: string
  piece_number: number
  scan_status: string
}

export type Shipment = {
  shipment_id: string
  master_awb: string
  order_id: string
  promised_date: string
  sla_deadline: string
  hub_arrival_date: string
  shipment_type: string
  payment_mode: string
  cod_amount: number
  order_value: number
  shipment_size: string
  expected_box_count: number
  lifecycle_state: string
  customer_name: string
  customer_type: string
  pincode: string
  hub_age_days: number
  days_early: number
  pieces_scanned: number
  pieces_expected: number
  dispatch_batch_id: string | null
  hold_until: string | null
  hold_reason: string | null
  split_authorized: boolean
  split_dispatched_boxes: number | null
  city: string
  region: string
  dispatch_center: string
  in_center: string
  parent_dispatch_center: string
  scan_location: string
  nsl_current_code: string
  nsl_codes: string
  current_status: string
  status_type: string
  remarks: string
  mot_of_transport: string
  billing_mode: string
  dws_weight_g: number
  dimensions_cm: string
  package_contents: string
  attempt_count: number
}

export type Summary = {
  total_at_hub: number
  early_arrivals: number
  aging_alerts: number
  sla_critical: number
  dispatch_blocked: number
  held_shipments: number
  ready_for_dispatch: number
  open_batches: number
  cod_shipments: number
  prepaid_shipments: number
  hub_occupancy_pct: number
  synthetic_data: boolean
  business_date: string
}

export type ShipmentDetail = Shipment & {
  weight_kg: number
  confirmed_delivery_date: string | null
  hold_until: string | null
  split_reason: string | null
  split_authorized_by: string | null
  allowed_transitions: string[]
  customer: {
    customer_id: string
    name: string
    customer_type: string
    pincode: string
    receiving_days: number[]
    accepts_early_delivery: string
    preferred_time_window: string
  }
  pieces: ShipmentPiece[]
  attempts: {
    attempt_id: string
    attempt_date: string
    day_of_week: number
    outcome: string
    failure_reason: string | null
  }[]
}

export type BoxScan = {
  scan_id: string
  shipment_id: string | null
  piece_id: string | null
  barcode: string
  scan_time: string
  dispatch_batch_id: string | null
  scan_outcome: 'matched' | 'duplicate' | 'excess' | 'foreign' | string
  anomaly_note: string | null
  scanned_by: string | null
  resolved: boolean
  resolved_by: string | null
  resolved_reason: string | null
}

export type BatchSummary = {
  batch_id: string
  hub_id: string
  dispatch_date: string
  cut_off_time: string
  status: string
  validation_status: string
  closed_at: string | null
  override_reason: string | null
  override_by: string | null
  shipment_count: number
  total_expected_pieces: number
  total_scanned_pieces: number
  missing_piece_count: number
  duplicate_count: number
  excess_count: number
  foreign_count: number
  ready_count: number
  blocked_count: number
  can_close: boolean
}

export type BatchShipmentItem = {
  shipment_id: string
  master_awb: string
  order_id: string
  customer_name: string
  pincode: string
  payment_mode: string
  lifecycle_state: string
  pieces_scanned: number
  pieces_expected: number
  missing_barcodes: string[]
  split_authorized: boolean
  split_reason: string | null
  pieces: ShipmentPiece[]
}

export type MissingShipment = {
  shipment_id: string
  master_awb: string
  pieces_scanned: number
  pieces_expected: number
  missing_barcodes: string[]
}

export type HeldShipment = {
  shipment_id: string
  master_awb: string
  hold_reason: string
}

export type BatchDetail = BatchSummary & {
  unresolved_excess_count: number
  unresolved_foreign_count: number
  blocking_issues: string[]
  missing_shipments: MissingShipment[]
  held_shipments: HeldShipment[]
  shipments: BatchShipmentItem[]
  scans: BoxScan[]
}

export type AuditLog = {
  audit_id: string
  shipment_id: string | null
  recommendation_id: string | null
  batch_id: string | null
  actor: string
  supervisor_action: string
  override_reason: string | null
  from_state: string | null
  to_state: string | null
  details: Record<string, unknown> | null
  timestamp: string
}

export type DelhiveryImportResult = {
  filename: string
  rows_processed: number
  created_shipments: number
  updated_shipments: number
  pieces_linked: number
  mps_shipments: number
  missing_piece_placeholders: number
  warnings: string[]
  master_awbs: string[]
}

export type Recommendation = {
  recommendation_id: string
  shipment_id: string
  master_awb: string
  customer_name: string
  customer_type: string
  lifecycle_state: string
  payment_mode: string
  cod_amount: number
  created_at: string
  readiness_score: number
  urgency: string
  predicted_probability: number | null
  action: string
  reason_codes: string[]
  hold_until: string | null
  aging_category: string
  scorer_type: string
  status: string
  acted_by: string | null
}

export type CustomerContact = {
  contact_id: string
  shipment_id: string
  master_awb: string
  customer_name: string
  lifecycle_state: string
  contact_time: string
  channel: string
  response: string
  requested_date: string | null
}

export type AnalyticsOverview = {
  model: {
    mode: string
    train_samples: number
    test_samples: number
    accuracy: number
    roc_auc: number
    brier_score: number
    global_success_rate_pct: number
    trained_at: string
    feature_importance: {
      feature: string
      label: string
      weight: number
      direction: 'positive' | 'negative'
    }[]
    calibration: {
      bucket: string
      count: number
      predicted_pct: number
      actual_pct: number
    }[]
    weekday_stats: {
      day_index: number
      day: string
      attempts: number
      success_rate: number
    }[]
    pincode_stats: {
      pincode: string
      attempts: number
      success_rate: number
    }[]
  }
  active_summary: {
    total_active: number
    recommendations_pending: number
    avg_readiness_score: number
    avg_predicted_prob_pct: number
    action_counts: Record<string, number>
    urgency_counts: Record<string, number>
    estimated_failed_attempts_prevented: number
    estimated_cost_saved: number
    cost_per_failed_attempt: number
  }
}
