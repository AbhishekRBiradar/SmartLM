export type CustomerOption = {
  customer_id: string
  name: string
  customer_type: string
  pincode: string
  sunday_delivery_allowed?: boolean | null
  accepts_heavy_deliveries?: boolean
}

export type ShipmentPiece = {
  piece_id: string
  shipment_id?: string
  child_awb: string
  piece_number: number
  scan_status: string
  current_warehouse?: string | null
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
  assigned_rider?: string | null
  bag_seal_no?: string | null
  external_source?: string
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
  carrier_code?: string
  current_hub_id?: string
  requested_address?: string | null
  requested_pincode?: string | null
  address_change_status?: string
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
    sunday_delivery_allowed?: boolean | null
    accepts_heavy_deliveries?: boolean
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
  default_rider_id?: string | null
  bag_seal_no?: string | null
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
  vehicle_type?: string
  max_weight_kg?: number
  max_volume_units?: number
  loaded_weight_kg?: number
  loaded_volume_units?: number
  weight_utilization_pct?: number
  volume_utilization_pct?: number
  vehicle_overloaded?: boolean
  heavy_shipment_count?: number
  unconfirmed_heavy_count?: number
  unconfirmed_heavy_volume_pct?: number
  displaced_standard_parcel_estimate?: number
  address_change_count?: number
  cross_hub_alert_count?: number
}

export type BatchShipmentItem = {
  shipment_id: string
  master_awb: string
  order_id: string
  customer_name: string
  pincode: string
  payment_mode: string
  cod_amount: number
  order_value: number
  lifecycle_state: string
  pieces_scanned: number
  pieces_expected: number
  missing_barcodes: string[]
  split_authorized: boolean
  split_reason: string | null
  assigned_rider?: string | null
  bag_seal_no?: string | null
  pieces: ShipmentPiece[]
}

export type MissingShipment = {
  shipment_id: string
  master_awb: string
  pieces_scanned: number
  pieces_expected: number
  missing_barcodes: string[]
  other_warehouses?: string[]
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
  unconfirmed_heavy_shipments?: {
    shipment_id: string
    master_awb: string
    weight_kg: number
    volume_units: number
    estimated_displaced_standard_parcels: number
    lifecycle_state: string
  }[]
  address_change_shipments?: {
    shipment_id: string
    master_awb: string
    current_pincode: string
    requested_address?: string | null
    requested_pincode?: string | null
    address_change_status: string
  }[]
  cross_hub_order_alerts?: {
    shipment_id: string
    master_awb: string
    order_id: string
    other_warehouses: string[]
    detail: string
  }[]
  handling_advisories?: string[]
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
  detected_carrier?: string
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
  rto_probability?: number | null
  rto_risk_tier?: string | null
  action: string
  reason_codes: string[]
  decision_summary?: string | null
  evidence?: Record<string, unknown> | null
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
    precision?: number
    recall?: number
    f1_score?: number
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
  rto_model?: {
    mode: string
    validation_strategy: string
    train_samples: number
    test_samples: number
    positive_test_count: number
    accuracy: number
    precision: number
    recall: number
    f1_score: number
    roc_auc: number
    brier_score: number
    base_rto_rate_pct: number
    decision_threshold: number
    trained_at: string
    feature_importance: {
      feature: string
      label: string
      weight: number
      direction: string
    }[]
    calibration: {
      bucket: string
      count: number
      predicted_pct: number
      actual_pct: number
    }[]
  } | null
  cv_benchmark?: {
    train_samples: number
    test_samples: number
    baseline_metrics: {
      accuracy: number
      precision: number
      recall: number
      false_negative_rate?: number
      roc_auc: number
      brier_score: number
    }
    trained_metrics: {
      accuracy: number
      precision: number
      recall: number
      false_negative_rate?: number
      roc_auc: number
      brier_score: number
    }
    trained_at: string
    dataset_note: string
  } | null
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

export type AgingItem = {
  shipment_id: string
  master_awb: string
  customer_name: string
  customer_type: string
  pincode: string
  lifecycle_state: string
  payment_mode: string
  order_value: number
  hub_arrival_date: string
  promised_date: string
  sla_deadline: string
  hold_until: string | null
  pieces_scanned: number
  pieces_expected: number
  hub_age_days: number
  sla_days_remaining: number
  sla_pressure: 'breached' | 'critical' | 'elevated' | 'normal' | string
  aging_tier: 'critical' | 'warning' | 'watch' | 'fresh' | string
  aging_category: string
  hold_headroom_days: number
  escalation_required: boolean
  priority_score: number
  aging_rule_summary: string
}

export type AgingQueueResponse = {
  summary: {
    business_date: string
    total_active: number
    escalation_count: number
    max_hold_days: number
    sla_grace_days: number
    tier_counts: Record<string, number>
    pressure_counts: Record<string, number>
  }
  items: AgingItem[]
}

export type ShapContribution = {
  feature: string
  label: string
  feature_value: number
  shap_log_odds: number
  prob_delta_pct: number
  direction: 'positive' | 'negative'
}

export type ShapExplanation = {
  shipment_id: string
  master_awb: string
  target_date: string
  model_mode: string
  base_probability_pct: number
  model_probability_pct: number
  final_probability_pct: number
  confirmation_boost_pct: number
  base_log_odds: number
  total_log_odds: number
  contributions: ShapContribution[]
}

export type AdvancedOverview = {
  hub_id: string
  hub_name: string
  business_date: string
  occupied_units_estimated: number
  max_capacity_units: number
  threshold_units: number
  congestion_threshold_pct: number
  occupancy_pct_estimated: number
  is_congested: boolean
  post_dispatch_units_estimated: number
  post_dispatch_occupancy_pct: number
  estimation_note: string
  clear_candidates: {
    shipment_id: string
    master_awb: string
    shipment_size: string
    units: number
    lifecycle_state: string
    priority_score: number
    rationale: string
  }[]
  defer_candidates: {
    shipment_id: string
    master_awb: string
    shipment_size: string
    units: number
    days_early: number
    rationale: string
  }[]
  forecast_7d: {
    date: string
    day: string
    predicted_inbound: number
    scheduled_hold_releases: number
    projected_units: number
    projected_occupancy_pct: number
    over_threshold: boolean
  }[]
}

export type CVInspection = {
  inspection_id: string
  shipment_id: string
  master_awb: string
  piece_id: string | null
  filename: string
  image_format: string
  width_px: number | null
  height_px: number | null
  cv_integrity_score: number
  condition_grade: 'PASS' | 'MINOR_SCUFF' | 'DAMAGED_HOLD' | string
  detected_flags: string[]
  barcode_detected: string | null
  analysis_mode?: string
  damage_probability?: number | null
  pixel_features?: Record<string, number> | null
  notes: string | null
  inspector: string
  inspected_at: string
  verified_damaged?: boolean | null
  verified_by?: string | null
  verified_at?: string | null
  auto_held: boolean
  resulting_state: string
}

export type UserRole = 'admin' | 'supervisor' | 'scanner'

export type AuthUser = {
  user_id: string
  username: string
  full_name: string
  role: UserRole | string
  is_active: boolean
  created_at: string
}

export type AuthTokenResponse = {
  access_token: string
  token_type: string
  expires_in: number
  user: AuthUser
}

export type ShipmentDecisionFlow = {
  shipment_id: string
  master_awb: string
  lifecycle_state: string
  readiness_score: number
  urgency: string
  predicted_probability: number | null
  rto_probability: number | null
  rto_risk_tier: string | null
  action: string
  reason_codes: string[]
  decision_summary: string | null
  scorer_type: string
  evidence: {
    mode: string
    availability: {
      customer_segment: string
      is_business: boolean
      is_heavy: boolean
      weight_kg: number
      receives_today: boolean
      sunday_delivery_allowed: boolean
      accepts_heavy_deliveries: boolean
      effective_receiving_days: number[]
      days_early: number
      next_receiving_date: string | null
      requires_confirmation: boolean
      notes: string[]
    }
    rto_prediction: {
      rto_probability_pct: number | null
      risk_tier: string
      risk_factors: string[]
      preventive_actions: string[]
    }
    damage_inspection: {
      inspected: boolean
      condition_grade: string
      cv_integrity_score: number | null
      analysis_mode: string | null
      damage_probability: number | null
      detected_flags: string[]
    }
    aging_sla: {
      hub_age_days: number
      sla_days_remaining: number
      sla_pressure: string
      hold_headroom_days: number
      aging_rule_summary: string
    }
    dispatch_integrity: {
      pieces_scanned: number
      pieces_expected: number
      split_authorized: boolean
      batch_id: string | null
    }
    hub_congested: boolean
  }
}

export type ScorecardComparisonRow = {
  metric: string
  baseline: string
  smartlm: string
  detail: string
}

export type ScorecardModule = {
  key: string
  index: string
  title: string
  question: string
  evidence_type:
    | 'HISTORICAL_LABELED_OUTCOMES'
    | 'CONTROLLED_CV_BENCHMARK'
    | 'OBSERVED_HUB_GATES'
    | 'COUNTERFACTUAL_POLICY_REPLAY'
    | string
  sample_size: number
  baseline_label: string
  smartlm_label: string
  headline_metric_label: string
  headline_baseline_value: string
  headline_smartlm_value: string
  headline_delta_note: string
  comparison_rows: ScorecardComparisonRow[]
  confusion_matrix: {
    tp: number
    fp: number
    tn: number
    fn: number
  } | null
  limitation_note: string
}

export type ScorecardMethodology = {
  baseline_definition: string
  integrity_standard: string
  dataset_counts: {
    historical_completed_shipments: number
    historical_holdout_shipments: number
    historical_attempts_total: number
    active_hub_shipments: number
    dock_cv_inspections: number
    audit_gate_events: number
  }
}

export type OutcomeScorecard = {
  generated_at: string
  business_date: string
  scorer_mode: 'hybrid' | 'rule' | string
  source_cohort?: 'all' | 'external' | 'synthetic' | string
  methodology: ScorecardMethodology
  modules: ScorecardModule[]
}

export type ValidationReport = {
  generated_at: string
  scorer_mode: string
  source_cohort: string
  workstream_a_schema_audit: {
    total_shipments: number
    completed_shipments: number
    source_breakdown: Record<string, number>
    field_coverage: Array<{
      field: string
      present: number
      total: number
      coverage_pct: number | null
    }>
    inconsistencies: Record<string, number>
  }
  workstream_b_rto_validation: {
    holdout_count: number
    model_mode: string
    decision_threshold: number
    roc_auc: number
    confusion_matrix: { tp: number; fp: number; tn: number; fn: number } | null
    calibration: Array<{
      bucket: string
      count: number
      predicted_pct: number
      actual_pct: number
    }>
    feasibility: {
      rto_with_prior_failed_attempts: number
      flagged_with_prior_attempts: number
      rto_single_final_attempt_only: number
      flagged_pre_first_attempt: number
    }
  }
  workstream_c_damage_validation: {
    supported_formats: string[]
    benchmark_dataset: string
    baseline_metrics: Record<string, number>
    trained_metrics: Record<string, number>
    live_dock_summary: {
      total_dock: number
      damaged_hold: number
      minor_scuff: number
      pass_count: number
      auto_held: number
      format_counts: Record<string, number>
      verified_count: number
      live_metrics: {
        verified_count: number
        tp: number
        fp: number
        tn: number
        fn: number
        precision: number
        recall: number
        false_negative_rate: number
      } | null
    }
  }
  workstream_d_scorecard: OutcomeScorecard
}

export type ExternalDecision = {
  shipment_id: string
  master_awb: string
  persisted: boolean
  readiness_score: number
  urgency: string
  predicted_probability: number | null
  rto_probability: number | null
  rto_risk_tier: string | null
  action: string
  reason_codes: string[]
  decision_summary: string
  hold_until: string | null
  aging_category: string
  scorer_type: string
}

export type ExternalEvaluateResponse = {
  evaluated_at: string
  evaluation_date: string
  scorer_mode: string
  persisted: boolean
  count: number
  decisions: ExternalDecision[]
}

export type ExternalOutcomesResponse = {
  processed: number
  attempts_logged: number
  marked_delivered: number
  marked_rto: number
  not_found_awbs: string[]
  updated_awbs: string[]
}

export type ConfirmationLinkOut = {
  token_id: string
  shipment_id: string
  master_awb: string
  channel: string
  proposed_early_date: string | null
  allowed_preferences: string[]
  expires_at: string
  confirmation_token: string
  confirmation_url: string
}

export type ConfirmationPrompt = {
  token_id: string
  master_awb: string
  customer_first_name: string
  channel: string
  hub_arrival_date: string
  promised_date: string
  days_early: number
  is_early_arrival: boolean
  is_heavy: boolean
  payment_mode: string
  cod_amount: number
  lifecycle_state: string
  proposed_early_date: string | null
  max_reschedule_date: string
  sla_deadline: string
  allowed_preferences: string[]
  expires_at: string
  status: string
}

export type CustomerConfirmationResult = {
  status: string
  shipment_id: string
  master_awb: string
  contact_id: string
  channel: string
  preference: string
  recorded_response: string
  requested_date: string | null
  requested_address?: string | null
  requested_pincode?: string | null
  address_change_status?: string
  shipment_state: string
  decision_engine_action: string
  hard_gate_active: boolean
  message: string
}
