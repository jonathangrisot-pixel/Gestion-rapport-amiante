"use client";

import { useEffect, useRef, useState } from "react";
import type { PDFDocumentProxy } from "pdfjs-dist";
import { loadPdfJs } from "@/lib/pdfjs";
import { BUCKETS } from "@/lib/pipeline";
import { getBrowserSupabase } from "@/lib/supabase/client";

export interface PageTarget {
  storagePath: string;
  fileName: string;
  title: string;
  page: number;
  excerpt: string | null;
  /** Page du bulletin d'analyse dans le même rapport, si connue. */
  bulletinPage: number | null;
  /** Page qui prouve qu'un matériau est postérieur à 1997 (photo, document), si trouvée. */
  proofPage?: number | null;
}

/** Affiche une seule page du PDF source (pas le rapport entier), avec page précédente / suivante. */
export function PageViewer({ target, onClose }: { target: PageTarget; onClose: () => void }) {
  const supabase = getBrowserSupabase();
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const [pdf, setPdf] = useState<PDFDocumentProxy | null>(null);
  const [page, setPage] = useState(target.page);
  const [error, setError] = useState<string | null>(null);
  const [rendering, setRendering] = useState(true);

  useEffect(() => {
    let cancelled = false;
    let loadingTask: { destroy: () => Promise<void>; promise: Promise<PDFDocumentProxy> } | null = null;
    (async () => {
      try {
        const { data: blob, error: dlError } = await supabase.storage.from(BUCKETS.pdfs).download(target.storagePath);
        if (dlError || !blob) throw new Error(dlError?.message ?? "fichier vide");
        const pdfjs = await loadPdfJs();
        if (cancelled) return;
        loadingTask = pdfjs.getDocument({ data: new Uint8Array(await blob.arrayBuffer()) });
        const loaded = await loadingTask.promise;
        if (!cancelled) setPdf(loaded);
      } catch (e) {
        if (!cancelled) setError(`Impossible d'ouvrir le PDF : ${e instanceof Error ? e.message : String(e)}`);
      }
    })();
    return () => { cancelled = true; if (loadingTask) void loadingTask.destroy(); };
  }, [supabase, target.storagePath]);

  useEffect(() => {
    if (!pdf || !canvasRef.current) return;
    let cancelled = false;
    let task: { cancel: () => void; promise: Promise<void> } | null = null;
    (async () => {
      setRendering(true);
      const p = await pdf.getPage(Math.min(Math.max(page, 1), pdf.numPages));
      const base = p.getViewport({ scale: 1 });
      const width = boxRef.current?.clientWidth ?? 800;
      const scale = Math.min(3, Math.max(0.5, width / base.width)) * (window.devicePixelRatio || 1);
      const viewport = p.getViewport({ scale });
      const canvas = canvasRef.current;
      if (!canvas || cancelled) return;
      canvas.width = Math.floor(viewport.width);
      canvas.height = Math.floor(viewport.height);
      canvas.style.width = `${Math.floor(viewport.width / (window.devicePixelRatio || 1))}px`;
      task = p.render({ canvas, viewport });
      try { await task.promise; } catch { /* rendu annulé par un changement de page */ }
      if (!cancelled) setRendering(false);
    })();
    return () => { cancelled = true; task?.cancel(); };
  }, [pdf, page]);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") onClose();
      if (e.key === "ArrowLeft") setPage((n) => Math.max(1, n - 1));
      if (e.key === "ArrowRight") setPage((n) => (pdf ? Math.min(pdf.numPages, n + 1) : n));
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, pdf]);

  async function openFull() {
    const { data, error: err } = await supabase.storage.from(BUCKETS.pdfs).createSignedUrl(target.storagePath, 600);
    if (err || !data) { setError(err?.message ?? "Lien indisponible"); return; }
    window.open(`${data.signedUrl}#page=${page}`, "_blank", "noopener");
  }

  const total = pdf?.numPages ?? null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-2 sm:p-4" role="dialog" aria-modal="true" onClick={onClose}>
      <div className="flex max-h-[95vh] w-full max-w-4xl flex-col overflow-hidden rounded-lg bg-white shadow-xl" onClick={(e) => e.stopPropagation()}>
        <div className="flex flex-wrap items-center gap-2 border-b border-slate-200 p-3">
          <div className="min-w-0 flex-1">
            <p className="truncate font-semibold">{target.title}</p>
            <p className="truncate text-xs text-slate-500">{target.fileName}</p>
          </div>
          <button type="button" className="btn-secondary text-sm" onClick={onClose}>Fermer</button>
        </div>

        {target.excerpt && (
          <p className="border-b border-slate-100 bg-amber-50 px-3 py-2 text-xs text-slate-700">
            Ce que l&apos;appli a lu (p. {target.page}) : « {target.excerpt} »
          </p>
        )}

        <div className="flex flex-wrap items-center gap-2 border-b border-slate-100 px-3 py-2 text-sm">
          <button type="button" className="btn-ghost" disabled={page <= 1} onClick={() => setPage((n) => Math.max(1, n - 1))}>← Page précédente</button>
          <span className="font-medium">Page {page}{total ? ` / ${total}` : ""}</span>
          <button type="button" className="btn-ghost" disabled={total !== null && page >= total} onClick={() => setPage((n) => (total ? Math.min(total, n + 1) : n + 1))}>Page suivante →</button>
          {page !== target.page && (
            <button type="button" className="btn-ghost" onClick={() => setPage(target.page)}>Revenir au matériau (p. {target.page})</button>
          )}
          {target.bulletinPage && target.bulletinPage !== page && (
            <button type="button" className="btn-ghost" onClick={() => setPage(target.bulletinPage ?? 1)}>Voir le bulletin d&apos;analyse (p. {target.bulletinPage})</button>
          )}
          {target.proofPage && target.proofPage !== page && (
            <button type="button" className="btn-ghost" onClick={() => setPage(target.proofPage ?? 1)}>Voir la preuve postérieur 1997 (p. {target.proofPage})</button>
          )}
          <button type="button" className="ml-auto text-xs text-brand-700 hover:underline" onClick={() => void openFull()}>Ouvrir le PDF complet</button>
        </div>

        <div ref={boxRef} className="relative flex-1 overflow-auto bg-slate-100 p-2">
          {error ? (
            <p className="rounded-md bg-red-50 p-3 text-sm text-red-700">{error}</p>
          ) : (
            <>
              {(rendering || !pdf) && <p className="absolute left-4 top-4 rounded bg-white/90 px-2 py-1 text-xs text-slate-500">Chargement de la page…</p>}
              <canvas ref={canvasRef} className="mx-auto block bg-white shadow" />
            </>
          )}
        </div>
      </div>
    </div>
  );
}
