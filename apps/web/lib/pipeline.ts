/** Passes exécutées pour chaque PDF importé (0 = préparation, toujours ajoutée côté SQL). */
export const PIPELINE_PASSES = [0, 1, 2, 3] as const;

export function pipelineBatchSize(): number {
  const raw = Number(process.env.NEXT_PUBLIC_PIPELINE_BATCH_SIZE ?? process.env.PIPELINE_BATCH_SIZE ?? 10);
  return Number.isFinite(raw) && raw >= 1 && raw <= 200 ? Math.floor(raw) : 10;
}

export const BUCKETS = {
  pdfs: "pdfs",
  croquis: "croquis",
  exports: "exports",
} as const;

export function pdfPath(buildingId: string, documentId: string): string {
  return `${buildingId}/${documentId}.pdf`;
}

export function templatePath(userId: string, templateId: string, ext: "xlsx" | "docx"): string {
  return `_templates/${userId}/${templateId}.${ext}`;
}

export function exportPath(buildingId: string, exportId: string, ext: string): string {
  return `${buildingId}/${exportId}.${ext}`;
}
