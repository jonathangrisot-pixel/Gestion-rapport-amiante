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
  queued: "En file",
  running: "En cours",
  needs_attention: "Lots en échec",
  done: "Terminé",
  cancelled: "Annulé",
  failed: "Échec",
};

export const PASS_STATUS_LABELS: Record<PassStatus, string> = {
  pending: "En attente",
  running: "En cours",
  done: "Terminée",
  partial_failed: "Lots en échec",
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
  fusion_conflit: "Conflit de fusion",
  page_illisible: "Page illisible",
  metadonnees: "Métadonnées du rapport",
  doublon_fichier: "Fichier en double",
  lignes_non_extraites: "Lignes de tableau non recensées",
  analyse_introuvable: "Résultat d'analyse introuvable",
  prelevement_non_recense: "Prélèvement labo non recensé",
  correction_manuscrite: "Correction manuscrite sur le PDF",
  pages_scannees_non_lues: "Pages scannées non lues",
  contradiction_bulletin: "Contradiction tableau / bulletin d'analyse",
  bulletin_sans_ligne: "Bulletin d'analyse sans ligne dans le tableau",
  reprise_dta: "Lignes du DTA reprises de repérages antérieurs",
  croquis_doublon: "Croquis déjà repris dans un autre rapport",
  pieces_croquis: "Pièces lues sur les croquis",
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
