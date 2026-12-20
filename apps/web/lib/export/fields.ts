import { MODE_LABELS, NON_PRECISE, REPORT_TYPE_LABELS, STATUS_LABELS, formatDate } from "@/lib/labels";
import type { DocumentRow, Material } from "@/lib/types";

/** Ligne prête à exporter : matériau + rapport source. */
export interface ExportItem {
  index: number;
  material: Material;
  document: DocumentRow | undefined;
}

export interface FieldDef {
  key: string;
  label: string;
  value: (item: ExportItem) => string;
}

const v = (s: string | null | undefined) => (s && s.trim() !== "" ? s.trim() : NON_PRECISE);

function analysisLink(m: Material): string {
  if (m.conclusion_mode === "ANALYSE") {
    const parts = [m.sample_ref && `Prél. ${m.sample_ref}`, m.lab_ref && `Labo ${m.lab_ref}`].filter(Boolean);
    return parts.length ? parts.join(" / ") : NON_PRECISE;
  }
  if (m.conclusion_mode === "JUGEMENT_PERSONNEL" || m.conclusion_mode === "DOCUMENT_TECHNIQUE" || m.conclusion_mode === "POSTERIEUR_1997") {
    const parts = [m.justification, m.justification_ref].filter(Boolean);
    return parts.length ? parts.join(" — ") : NON_PRECISE;
  }
  return NON_PRECISE;
}

export const EXPORT_FIELDS: FieldDef[] = [
  { key: "index", label: "N° de ligne", value: (i) => String(i.index) },
  { key: "eye", label: "Œil (lien)", value: () => "👁" },
  { key: "material", label: "Matériau / produit", value: (i) => v(i.material.material) },
  { key: "material_type", label: "Type de matériau", value: (i) => v(i.material.material_type) },
  { key: "status", label: "Statut", value: (i) => STATUS_LABELS[i.material.status] },
  { key: "conclusion_mode", label: "Mode de conclusion", value: (i) => MODE_LABELS[i.material.conclusion_mode] },
  { key: "analysis_or_justification", label: "Analyse ou justification", value: (i) => analysisLink(i.material) },
  { key: "sample_ref", label: "N° prélèvement", value: (i) => v(i.material.sample_ref) },
  { key: "lab_ref", label: "N° analyse / labo", value: (i) => v(i.material.lab_ref) },
  {
    key: "fiber_type",
    label: "Type de fibre (bulletin)",
    value: (i) =>
      i.material.fiber_type
        ? `Fibres d'amiante de type ${i.material.fiber_type.toLowerCase()}`
        : i.material.status === "NON_AMIANTE" ? "" : NON_PRECISE,
  },
  { key: "justification", label: "Justification", value: (i) => v(i.material.justification) },
  { key: "justification_ref", label: "Réf. justification", value: (i) => v(i.material.justification_ref) },
  { key: "location", label: "Emplacement", value: (i) => v([i.material.room, i.material.location].filter(Boolean).join(" — ")) },
  { key: "room", label: "Pièce / local", value: (i) => v(i.material.room) },
  { key: "location_detail", label: "Localisation précise", value: (i) => v(i.material.location) },
  { key: "dossier_number", label: "N° de dossier", value: (i) => v(i.material.dossier_number ?? i.document?.dossier_number) },
  { key: "report_date", label: "Date du rapport", value: (i) => formatDate(i.material.report_date ?? i.document?.report_date) },
  { key: "report_type", label: "Type de rapport", value: (i) => REPORT_TYPE_LABELS[i.document?.report_type ?? i.material.report_type] },
  { key: "report_file", label: "Rapport source (fichier)", value: (i) => v(i.document?.file_name) },
  { key: "source_page", label: "Page source", value: (i) => (i.material.source_page ? String(i.material.source_page) : NON_PRECISE) },
  { key: "source_excerpt", label: "Extrait source", value: (i) => v(i.material.source_excerpt) },
  { key: "uncertain", label: "Champs à vérifier", value: (i) => i.material.uncertain_fields.join(", ") },
];

export const FIELD_MAP = new Map(EXPORT_FIELDS.map((f) => [f.key, f]));

export const DEFAULT_COLUMNS = [
  "eye", "material", "material_type", "location", "status", "conclusion_mode",
  "analysis_or_justification", "dossier_number", "report_date", "report_type", "source_page",
];

export function fieldValue(key: string, item: ExportItem): string {
  if (key === "__empty__") return "";
  return FIELD_MAP.get(key)?.value(item) ?? "";
}

/** Tri stable : par date de rapport, puis rapport, puis page. */
export function buildItems(materials: Material[], documents: DocumentRow[]): ExportItem[] {
  const docs = new Map(documents.map((d) => [d.id, d]));
  const sorted = [...materials].sort((a, b) => {
    const da = a.report_date ?? docs.get(a.document_id)?.report_date ?? "9999";
    const db = b.report_date ?? docs.get(b.document_id)?.report_date ?? "9999";
    if (da !== db) return da < db ? -1 : 1;
    if (a.document_id !== b.document_id) return a.document_id < b.document_id ? -1 : 1;
    return (a.source_page ?? 0) - (b.source_page ?? 0);
  });
  return sorted.map((m, i) => ({ index: i + 1, material: m, document: docs.get(m.document_id) }));
}
