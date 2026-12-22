import type {
  AnomalySeverity,
  ConclusionMode,
  DocumentStatus,
  DuplicateDecision,
  JobStatus,
  MaterialStatus,
  PassStatus,
  ReportType,
} from "@/lib/types";

/** Valeur affichée/exportée quand une donnée n'existe pas dans les sources. Jamais inventée. */
export const NON_PRECISE = "À vérifier / Non précisé";

export const REPORT_TYPE_LABELS: Record<ReportType, string> = {
  DTA: "DTA",
  RAT: "RAT (avant travaux)",
  RAD: "RAD (avant démolition)",
  AUTRE: "Autre",
  A_VERIFIER: NON_PRECISE,
};

export const STATUS_LABELS: Record<MaterialStatus, string> = {
  AMIANTE: "Amianté",
  NON_AMIANTE: "Non amianté",
  A_VERIFIER: "À vérifier",
};

export const MODE_LABELS: Record<ConclusionMode, string> = {
  ANALYSE: "Analyse",
  JUGEMENT_PERSONNEL: "Jugement personnel",
  DOCUMENT_TECHNIQUE: "Document technique",
  POSTERIEUR_1997: "Postérieur à 1997",
  A_VERIFIER: "À vérifier",
};

export const DOCUMENT_STATUS_LABELS: Record<DocumentStatus, string> = {
  uploaded: "Importé",
  processing: "En traitement",
  processed: "Traité",
  needs_attention: "À vérifier",
  error: "Erreur",
  cancelled: "Annulé",
};

export const JOB_STATUS_LABELS: Record<JobStatus, string> = {
  queued: "En attente",
  running: "En cours",
  needs_attention: "Pages non lues",
  done: "Terminé",
  cancelled: "Annulé",
  failed: "Échec",
};

export const PASS_STATUS_LABELS: Record<PassStatus, string> = {
  pending: "En attente",
  running: "En cours",
  done: "Terminée",
  partial_failed: "Pages non lues",
  done_with_errors: "Terminée avec pages manquantes",
  cancelled: "Annulée",
};

export const DECISION_LABELS: Record<DuplicateDecision, string> = {
  PENDING: "À trancher",
  KEEP_LATEST: "Conserver le plus récent",
  KEEP_BOTH: "Conserver les deux",
  MERGE: "Fusionner",
  A_VERIFIER: "À vérifier",
};

export const SEVERITY_LABELS: Record<AnomalySeverity, string> = {
  info: "Info",
  warning: "Attention",
  critical: "Critique",
};

export const ANOMALY_CATEGORY_LABELS: Record<string, string> = {
  pages_non_traitees: "Pages non traitées",
  tableau_coupe: "Tableau coupé entre pages",
  numero_tronque: "Numéro tronqué / illisible",
  chronologie: "Incohérence chronologique",
  champ_non_precise: "Information non précisée",
  contradiction: "Résultats contradictoires",
  fusion_conflit: "Désaccord entre deux lignes regroupées",
  page_illisible: "Page illisible",
  metadonnees: "N° de dossier, date ou type du rapport",
  doublon_fichier: "Fichier en double",
  lignes_non_extraites: "Lignes de tableau non lues",
  analyse_introuvable: "Résultat d'analyse introuvable",
  prelevement_non_recense: "Prélèvement labo non recensé",
  correction_manuscrite: "Correction manuscrite sur le PDF",
  pages_scannees_non_lues: "Pages scannées non lues",
  contradiction_bulletin: "Contradiction tableau / bulletin d'analyse",
  bulletin_sans_ligne: "Bulletin d'analyse sans ligne dans le tableau",
  reprise_dta: "Lignes du DTA reprises de repérages antérieurs",
  croquis_doublon: "Croquis déjà repris dans un autre rapport",
  pieces_croquis: "Pièces lues sur les croquis",
  reprise_rapport: "Lignes reprises d'un rapport antérieur (non importées)",
  prelevement_regroupe: "Lignes regroupées sur un même prélèvement",
};

/** Noms lisibles des champs d'un matériau (pour « À contrôler : … »). */
export const FIELD_LABELS: Record<string, string> = {
  material: "matériau",
  material_type: "type de matériau",
  location: "localisation",
  room: "pièce",
  sample_ref: "n° de prélèvement",
  lab_ref: "n° d'analyse",
  fiber_type: "type de fibres",
  status: "résultat",
  conclusion_mode: "mode de conclusion",
  justification: "justification",
  justification_ref: "référence",
  dossier_number: "n° de dossier",
  report_date: "date",
  source_page: "page",
  amiante_sans_prelevement: "amianté sans prélèvement (interdit en avant-travaux)",
};

export function display(value: string | null | undefined): string {
  return value && value.trim() !== "" ? value : NON_PRECISE;
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return NON_PRECISE;
  const [y, m, d] = value.slice(0, 10).split("-");
  return y && m && d ? `${d}/${m}/${y}` : value;
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return "—";
  return new Date(value).toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" });
}

/** Clé de dédoublonnage d'une pièce, identique au worker : « Salle M06 » = « SALLE M6 ». */
export function roomKey(name: string | null | undefined): string {
  const n = (name ?? "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  return n.split(/[^a-z0-9]+/).filter(Boolean).map((w) => w.replace(/^([a-z]{1,2})0+(\d)/, "$1$2")).join(" ");
}
