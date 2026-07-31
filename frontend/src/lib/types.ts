/** Types partagés (miroir des schémas API). */

export interface Campaign {
  id: number;
  code: string;
  label: string;
  site: string;
  cutoff_date: string;
  status: string;
  allowed_transitions: string[];
  seuil_valeur_abs: number;
  seuil_pct: number;
  seuil_divergence_double: number;
  seuil_photo_valeur: number;
  notes: string | null;
  source_campaign_id: number | null;
  erp_journal_number: string | null;
  created_by: string;
  created_at: string | null;
  count_lines?: number;
  articles?: number;
  bom_lines?: number;
  zones?: number;
  snapshot_avant?: number;
  snapshot_apres?: number;
  movements?: number;
}

export interface Kpis {
  campaign: { id: number; code: string; label: string; status: string; cutoff_date: string };
  zones_total: number;
  zones_done: number;
  zones_progress_pct: number;
  sheets: number;
  count_lines: number;
  anomalies: number;
  anomaly_rate_pct: number;
  recounts_open: number;
  scans_pending: number;
  book_value: number;
  gap_value_neg: number;
  gap_value_pos: number;
  gap_value_net: number;
  gap_value_abs: number;
  accuracy_pct: number | null;
  computed_at: string | null;
}

export interface Article {
  id: number;
  ref: string;
  designation: string;
  unit: string;
  price_std: number;
  item_group: string | null;
  lifecycle_status: string | null;
  product_type: string | null;
  program: string | null;
  product: string | null;
  sub_product: string | null;
  kind: string;
  is_active: boolean;
  excluded: boolean;
  exclusion_reason: string | null;
  critical: boolean;
}

export interface BomEdge {
  id: number;
  parent_ref: string;
  parent_desc: string | null;
  child_ref: string;
  qty: number;
  unit: string;
  scrap_pct: number;
}

export interface Zone {
  id: number;
  code: string;
  label: string;
  site: string;
  warehouse: string;
  location: string;
  zone_group: string | null;
  count_type: string;
  owner_team: string | null;
  status: string;
  double_count_required: boolean;
}

export interface ZoneProgress {
  id: number;
  code: string;
  count_type: string;
  status: string;
  zone_group: string | null;
  double_count_required: boolean;
  sheets: number;
  passes: number[];
  lines: number;
  anomalies: number;
}

export interface Sheet {
  id: number;
  zone_id: number;
  pass_no: number;
  counter_name: string | null;
  source_kind: string;
  status: string;
  scan_document_id: number | null;
  started_at: string | null;
  ended_at: string | null;
  created_by: string;
  created_at: string | null;
  lines: number | null;
  anomalies: number | null;
}

export interface CountLine {
  id: number;
  sheet_id: number;
  line_no: number;
  section_label: string | null;
  ref_raw: string;
  ref: string | null;
  designation: string | null;
  qty: number | null;
  unit: string | null;
  count_source: string;
  is_zero_explicit: boolean;
  status: string;
  anomalies: string[] | null;
  llm_confidence: number | null;
  justification: string | null;
  created_by: string;
  updated_at: string | null;
  zone?: string;
  pass_no?: number;
}

export interface Scan {
  id: number;
  zone_id: number | null;
  zone: string | null;
  filename: string;
  content_type: string;
  pages: number | null;
  status: string;
  llm_model: string | null;
  error: string | null;
  extracted_lines: number | null;
  header: Record<string, string | null> | null;
  uploaded_by: string;
  uploaded_at: string | null;
  lines?: ScanLine[];
}

export interface ScanLine {
  ref: string;
  designation?: string | null;
  qty?: number | null;
  unit?: string | null;
  section?: string | null;
  source?: string;
  confidence?: number;
}

export interface Variance {
  id: number;
  ref: string;
  designation: string | null;
  program: string | null;
  product: string | null;
  product_type: string | null;
  unit: string;
  price_std: number;
  book_qty: number;
  cutoff_moves_qty: number;
  counted_qty: number;
  counted_direct_qty: number;
  counted_exploded_qty: number;
  delta_qty: number;
  delta_value: number;
  delta_pct: number | null;
  anomaly_score: number | null;
  suggested_cause: string | null;
  cause_code: string | null;
  cause_source: string | null;
  analysis_flag: boolean;
  comment: string | null;
  computed_at: string | null;
}

export interface RecountTask {
  id: number;
  ref: string | null;
  zone_id: number | null;
  reason_code: string;
  reason_detail: string | null;
  priority: number;
  qty_book: number | null;
  qty_count: number | null;
  value_gap: number | null;
  status: string;
  assigned_to: string | null;
  result_sheet_id: number | null;
  resolution_note: string | null;
  auto: boolean;
}

export interface JournalRun {
  id: number;
  run_no: number;
  status: string;
  idempotency_key: string;
  warehouse: string;
  location: string;
  generated_by: string;
  generated_at: string | null;
  approved_by: string | null;
  approved_at: string | null;
  erp_journal_number: string | null;
  stats: Record<string, number> | null;
}

export interface JournalLine {
  id: number;
  ref: string;
  designation: string | null;
  counted_qty: number;
  book_qty: number;
  delta_qty: number;
  unit: string;
  price_std: number;
  delta_value: number;
  line_type: string;
  detail: Record<string, number> | null;
}

export interface Cause {
  code: string;
  label: string;
  category: string | null;
  detail: string | null;
  active: boolean;
}

export interface AnomalySummary {
  total: number;
  items: { code: string; label: string; count: number; blocking: boolean }[];
}

export interface AxisAgg {
  key: string;
  refs: number;
  delta_value: number;
  abs_delta_value: number;
  book_value: number;
}

export interface CompareResult {
  campaign_a: { id: number; code: string; cutoff_date: string };
  campaign_b: { id: number; code: string; cutoff_date: string };
  movements_source: string;
  totals: { variation_value: number; moves_value: number; unexplained_value: number };
  lines: {
    ref: string;
    designation: string | null;
    stock_a: number;
    stock_b: number;
    variation_qty: number;
    moves_qty: number;
    moves_detail: Record<string, number>;
    unexplained_qty: number;
    price_std: number;
    variation_value: number;
    unexplained_value: number;
  }[];
  line_count: number;
}

export interface AiReport {
  id: number;
  campaign_id: number | null;
  kind: string;
  title: string;
  content_md: string;
  model: string | null;
  created_by: string;
  created_at: string | null;
}

export interface WhoAmI {
  email: string;
  display_name: string;
  role: string;
  environment: string;
  llm_endpoint: string;
}

export interface AuditEvent {
  id: number;
  entity: string;
  entity_id: string | null;
  action: string;
  actor: string;
  at: string | null;
  details: Record<string, unknown> | null;
}

export interface Segment {
  code: string;
  label: string;
  refs: number;
  delta_value: number;
  examples: { ref: string; delta_value: number }[];
}

export interface AbcResult {
  matrix: Record<string, number>;
  items: {
    ref: string;
    designation: string | null;
    classe_valeur: string;
    classe_ecart: string;
    book_value: number;
    abs_delta_value: number;
  }[];
  hint?: string;
}
