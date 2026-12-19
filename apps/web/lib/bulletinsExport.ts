"use client";

import { BUCKETS } from "@/lib/pipeline";
import { getBrowserSupabase } from "@/lib/supabase/client";
import type { DocumentRow } from "@/lib/types";

/**
 * Extrait d'un rapport les seules pages de bulletins d'analyse du laboratoire, dans un nouveau PDF.
 * Tout se fait dans le navigateur : le PDF est lu depuis le bucket privé, aucune page n'est envoyée ailleurs.
 * Retourne le nombre de pages exportées (0 si le rapport ne contient aucun bulletin reconnu).
 */
export async function downloadBulletins(doc: DocumentRow): Promise<number> {
  const supabase = getBrowserSupabase();
  const { data: pages, error } = await supabase
    .from("document_pages")
    .select("page_number")
    .eq("document_id", doc.id)
    .eq("is_lab_page", true)
    .order("page_number");
  if (error) throw new Error(error.message);
  const numbers = (pages ?? []).map((p) => p.page_number as number);
  if (numbers.length === 0) return 0;

  const { data: blob, error: dlError } = await supabase.storage.from(BUCKETS.pdfs).download(doc.storage_path);
  if (dlError || !blob) throw new Error(`Téléchargement du PDF impossible : ${dlError?.message ?? "fichier vide"}`);

  const { PDFDocument } = await import("pdf-lib");
  const source = await PDFDocument.load(await blob.arrayBuffer(), { ignoreEncryption: true });
  const out = await PDFDocument.create();
  const indices = numbers.filter((n) => n >= 1 && n <= source.getPageCount()).map((n) => n - 1);
  const copied = await out.copyPages(source, indices);
  copied.forEach((page) => out.addPage(page));
  out.setTitle(`Bulletins d'analyse — ${doc.dossier_number ?? doc.file_name}`);
  const bytes = await out.save();

  const base = (doc.dossier_number ?? doc.file_name.replace(/\.pdf$/i, "")).replace(/[^\p{L}\p{N}_.-]+/gu, "_");
  const url = URL.createObjectURL(new Blob([bytes as BlobPart], { type: "application/pdf" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `${base}_bulletins_analyse.pdf`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
  return indices.length;
}
