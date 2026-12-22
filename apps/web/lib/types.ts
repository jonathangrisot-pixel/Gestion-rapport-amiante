// Types du domaine, alignés sur supabase/migrations/*.sql
// (pour des types générés : `supabase gen types typescript --linked`).

export type ReportType = "DTA" | "RAT" | "RAD" | "AUTRE" | "A_VERIFIER";
export type MaterialStatus = "AMIANTE" | "NON_AMIANTE" | "A_VERIFIER";
export type ConclusionMode = "ANALYSE" | "JUGEMENT_PERSONNEL" | "DOCUMENT_TECHNIQUE" | "POSTERIEUR_1997" | "A_VERIFIER";
export type DocumentStatus = "uploaded" | "processing" | "processed" | "needs_attention" | "error" | "cancelled";
export type JobStatus = "queued" | "running" | "needs_attention" | "done" | "cancelled" | "failed";
export type PassStatus = "pending" | "running" | "done" | "partial_failed" | "done_with_errors" | "cancelled";
export type TaskStatus = "pending" | "running" | "done" | "failed" | "cancelled";
export type DuplicateDecision = "PENDING" | "KEEP_LATEST" | "KEEP_BOTH" | "MERGE" | "A_VERIFIER";
export type AnomalySeverity = "info" | "warning" | "critical";
export type ExportFormat = "xlsx" | "docx" | "pdf" | "html" | "zip";

export interface Building {
  id: string;
  owner_id: string;
  name: string;
  address: string | null;
  reference: string | null;
  notes: string | null;
  deleting: boolean;
  created_at: string;
  updated_at: string;
}

export interface DocumentRow {
  id: string;
  building_id: string;
  file_name: string;
  storage_path: string;
  file_size: number | null;
  sha256: string | null;
  page_count: number | null;
  report_type: ReportType;
  dossier_number: string | null;
  report_date: string | null;
  report_date_raw: string | null;
  operator_name: string | null;
  metadata_source: Record<string, { page?: number; excerpt?: string; source?: string }>;
  status: DocumentStatus;
  duplicate_of: string | null;
  created_at: string;
  updated_at: string;
}

export interface Job {
  id: string;
  building_id: string;
  document_id: string;
  status: JobStatus;
  passes: number[];
  current_pass: number | null;
  batch_size: number;
  last_error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface JobPass {
  id: string;
  job_id: string;
  pass_number: number;
  name: string;
  status: PassStatus;
  total_tasks: number;
  done_tasks: number;
  failed_tasks: number;
  started_at: string | null;
  finished_at: string | null;
}

export interface JobTask {
  id: string;
  job_id: string;
  job_pass_id: string;
  pass_number: number;
  page_from: number | null;
  page_to: number | null;
  status: TaskStatus;
  attempts: number;
  max_attempts: number;
  last_error: string | null;
}

export interface JobEvent {
  id: number;
  job_id: string;
  task_id: string | null;
  level: "info" | "warning" | "error";
  message: string;
  created_at: string;
}

export interface Material {
  id: string;
  building_id: string;
  document_id: string;
  material: string;
  material_type: string | null;
  location: string | null;
  room: string | null;
  sample_ref: string | null;
  lab_ref: string | null;
  fiber_type: string | null;
  status: MaterialStatus;
  conclusion_mode: ConclusionMode;
  justification: string | null;
  justification_ref: string | null;
  dossier_number: string | null;
  report_date: string | null;
  report_type: ReportType;
  source_page: number | null;
  source_excerpt: string | null;
  extraction_pass: number | null;
  confidence: number | null;
  uncertain_fields: string[];
  is_active: boolean;
  merged_into: string | null;
  created_at: string;
  updated_at: string;
}

export interface DuplicateCandidate {
  id: string;
  building_id: string;
  material_a: string;
  material_b: string;
  score: number | null;
  reasons: string[];
  decision: DuplicateDecision;
  kept_material_id: string | null;
  note: string | null;
  decided_at: string | null;
  created_at: string;
}

export interface Anomaly {
  id: string;
  building_id: string;
  document_id: string | null;
  job_id: string | null;
  material_id: string | null;
  pass_number: number | null;
  page_number: number | null;
  category: string;
  severity: AnomalySeverity;
  reason: string;
  excerpt: string | null;
  resolved: boolean;
  resolution_note: string | null;
  created_at: string;
}

export interface Sketch {
  id: string;
  building_id: string;
  document_id: string;
  page_number: number;
  storage_path: string;
  caption: string | null;
  width: number | null;
  height: number | null;
  created_at: string;
}

export interface Room {
  id: string;
  building_id: string;
  document_id: string | null;
  name: string;
  level: string | null;
  marker: string | null;
  source_page: number | null;
  source_excerpt: string | null;
  /** false : local cité comme non visité par le rapport (motif dans visit_note) */
  visited: boolean;
  visit_note: string | null;
  /** "liste" : pièce reprise de la liste des locaux du rapport */
  survey: string | null;
  created_at: string;
}

export interface TemplateColumn {
  /** Libellé d'en-tête (informatif, l'en-tête du modèle n'est jamais réécrit) */
  header: string;
  /** Champ exporté (voir lib/export/fields.ts) */
  field: string;
  /** xlsx : lettre de colonne (A, B, ...). docx : index de cellule (1 = première). */
  target: string;
}

export interface TemplateMapping {
  columns: TemplateColumn[];
  /** Préfixe des signets Word pour les liens « petit œil » */
  bookmarkPrefixReport?: string;
  bookmarkPrefixAnalysis?: string;
}

export interface ExportTemplate {
  id: string;
  owner_id: string;
  name: string;
  format: "xlsx" | "docx";
  storage_path: string | null;
  mapping: TemplateMapping;
  header_row: number;
  start_row: number;
  created_at: string;
  updated_at: string;
}

export interface ExportRow {
  id: string;
  building_id: string;
  template_id: string | null;
  format: ExportFormat;
  storage_path: string;
  options: Record<string, unknown>;
  unlinked_rows: { index: number; label: string; reason: string }[];
  created_at: string;
}

export interface PdfLinkRequest {
  id: string;
  building_id: string;
  source_path: string;
  result_path: string | null;
  min_page: number;
  rows: unknown[] | { eye_text?: string | null; file_name?: string | null; rows?: unknown[] };
  status: "pending" | "running" | "done" | "failed";
  attempts: number;
  result: { linked?: number; unlinked?: { index: number; label: string; reason: string }[] } | null;
  last_error: string | null;
  created_at: string;
}
