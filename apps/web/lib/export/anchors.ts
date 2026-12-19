import type { ExportItem } from "@/lib/export/fields";

export interface LinkTarget {
  kind: "rapport" | "analyse";
  ref: string;
  bookmark: string;
}

export interface UnlinkedRow {
  index: number;
  label: string;
  reason: string;
}

/** Nom de signet Word valide : lettre en tête, alphanumérique + _, 40 caractères max. */
export function bookmarkName(prefix: string, ref: string): string {
  const clean = ref
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/[^A-Za-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
  const base = `${prefix}${clean}`.replace(/^[^A-Za-z]+/, "");
  return (base || "R").slice(0, 40);
}

/** Lien « petit œil » : vers le rapport si n° de dossier présent, sinon vers l'analyse. */
export function linkTarget(
  item: ExportItem,
  prefixReport = "R_",
  prefixAnalysis = "A_",
): LinkTarget | null {
  const dossier = item.material.dossier_number ?? item.document?.dossier_number;
  if (dossier) return { kind: "rapport", ref: dossier, bookmark: bookmarkName(prefixReport, dossier) };
  const analysis = item.material.lab_ref ?? item.material.sample_ref;
  if (analysis) return { kind: "analyse", ref: analysis, bookmark: bookmarkName(prefixAnalysis, analysis) };
  return null;
}

export function rowLabel(item: ExportItem): string {
  return `Ligne ${item.index} — ${item.material.material}`.slice(0, 160);
}

export function collectLinks(items: ExportItem[], prefixReport?: string, prefixAnalysis?: string) {
  const targets = new Map<number, LinkTarget>();
  const unlinked: UnlinkedRow[] = [];
  for (const item of items) {
    const t = linkTarget(item, prefixReport, prefixAnalysis);
    if (t) targets.set(item.index, t);
    else unlinked.push({ index: item.index, label: rowLabel(item), reason: "Ni n° de dossier ni référence d'analyse" });
  }
  return { targets, unlinked };
}
