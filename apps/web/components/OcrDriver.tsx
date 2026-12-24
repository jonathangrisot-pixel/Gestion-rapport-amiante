"use client";

import { loadPdfJs } from "@/lib/pdfjs";
import { useEffect, useState } from "react";
import { getBrowserSupabase } from "@/lib/supabase/client";
import { BUCKETS, PIPELINE_PASSES, pipelineBatchSize } from "@/lib/pipeline";

/** En dessous de cette confiance OCR, on essaie la page tournée d'un quart de tour. */
const ROTATION_RETRY_BELOW = 60;

export function rotateCanvas(source: HTMLCanvasElement, angle: 90 | 270): HTMLCanvasElement {
  const out = document.createElement("canvas");
  out.width = source.height;
  out.height = source.width;
  const ctx = out.getContext("2d");
  if (!ctx) return out;
  ctx.translate(out.width / 2, out.height / 2);
  ctx.rotate((angle * Math.PI) / 180);
  ctx.drawImage(source, -source.width / 2, -source.height / 2);
  return out;
}


/**
 * OCR gratuit des pages scannées, exécuté dans le navigateur (Tesseract.js).
 *
 * Le PDF est téléchargé depuis le bucket privé et lu sur le poste de l'utilisateur : aucune page
 * n'est envoyée à un service tiers (seuls le moteur et le dictionnaire français sont téléchargés).
 * Le texte lu est enregistré dans `page_ocr`, puis l'analyse du document est relancée pour l'intégrer,
 * sauf si des lignes ont été corrigées à la main depuis le dernier traitement (elles seraient perdues).
 */

const IDLE_CHECK_MS = 15_000;
const RETRY_AFTER_ERROR_MS = 60_000;
const RENDER_SCALE = 2.5; // ≈ 180 dpi : bon compromis lisibilité / temps de calcul
const MAX_CANVAS_SIDE = 3500;
const MIN_USEFUL_CONFIDENCE = 40; // mêmes seuils que la passe 1 (worker/handlers/extract.py)
const MIN_USEFUL_CHARS = 30;
const MAX_OCR_FAILURES = 3;
const ACTIVE_JOB_STATUSES = ["queued", "running", "needs_attention"];

type PendingPage = { document_id: string; building_id: string; page_number: number };
type Status =
  | { kind: "idle" }
  | { kind: "working"; file: string; done: number; total: number }
  | { kind: "notice"; text: string }
  | { kind: "error"; text: string };

type TesseractWorker = Awaited<ReturnType<typeof import("tesseract.js")["createWorker"]>>;

let ocrWorker: Promise<TesseractWorker> | null = null;

export function getOcrWorker(): Promise<TesseractWorker> {
  if (!ocrWorker) {
    ocrWorker = import("tesseract.js").then(({ createWorker }) => createWorker("fra"));
    ocrWorker.catch(() => {
      ocrWorker = null;
    });
  }
  return ocrWorker;
}

/** Pages scannées non lues, sans lecture OCR enregistrée, de documents dont le traitement est terminé. */
async function findPendingDocument(): Promise<{ documentId: string; pages: PendingPage[] } | null> {
  const supabase = getBrowserSupabase();
  const { data: candidates, error } = await supabase
    .from("document_pages")
    .select("document_id, building_id, page_number")
    .eq("needs_vision", true)
    .is("vision_text", null)
    .is("ocr_text", null)
    .order("document_id")
    .order("page_number")
    .limit(1000);
  if (error) throw new Error(error.message);
  if (!candidates || candidates.length === 0) return null;

  const byDoc = new Map<string, PendingPage[]>();
  for (const p of candidates as PendingPage[]) {
    const list = byDoc.get(p.document_id) ?? [];
    list.push(p);
    byDoc.set(p.document_id, list);
  }
  const docIds = [...byDoc.keys()];

  const [done, active] = await Promise.all([
    supabase.from("page_ocr").select("document_id, page_number").in("document_id", docIds),
    supabase.from("jobs").select("document_id").in("document_id", docIds).in("status", ACTIVE_JOB_STATUSES),
  ]);
  if (done.error) throw new Error(done.error.message);
  if (active.error) throw new Error(active.error.message);
  const alreadyRead = new Set((done.data ?? []).map((r) => `${r.document_id}:${r.page_number}`));
  const busy = new Set((active.data ?? []).map((r) => r.document_id as string));

  for (const [documentId, pages] of byDoc) {
    if (busy.has(documentId)) continue;
    const todo = pages.filter((p) => !alreadyRead.has(`${p.document_id}:${p.page_number}`));
    if (todo.length > 0) return { documentId, pages: todo };
  }
  return null;
}

/**
 * Analyse mise en attente des pages scannées : le dernier traitement s'est arrêté avant le recensement
 * (passes 2-3 restées « en attente »). Dans ce cas l'analyse doit reprendre même si l'OCR n'a rien lu.
 */
async function waitingForOcr(documentId: string): Promise<boolean> {
  const supabase = getBrowserSupabase();
  const { data: lastJob } = await supabase
    .from("jobs")
    .select("id, status")
    .eq("document_id", documentId)
    .order("created_at", { ascending: false })
    .limit(1)
    .maybeSingle();
  if (!lastJob || lastJob.status !== "done") return false;
  const { count } = await supabase
    .from("job_passes")
    .select("id", { head: true, count: "exact" })
    .eq("job_id", lastJob.id)
    .gte("pass_number", 2)
    .eq("status", "pending");
  return (count ?? 0) > 0;
}

/** Relance l'analyse si aucune ligne n'a été corrigée à la main depuis la fin du dernier traitement. */
async function reanalyse(documentId: string, fileName: string): Promise<string | null> {
  const supabase = getBrowserSupabase();
  const { data: lastJob } = await supabase
    .from("jobs")
    .select("finished_at")
    .eq("document_id", documentId)
    .order("created_at", { ascending: false })
    .limit(1)
    .maybeSingle();
  if (lastJob?.finished_at) {
    const { count } = await supabase
      .from("materials")
      .select("id", { head: true, count: "exact" })
      .eq("document_id", documentId)
      .gt("updated_at", lastJob.finished_at);
    if ((count ?? 0) > 0) {
      return `Pages scannées de « ${fileName} » lues : cliquez sur « Relancer l'analyse complète » pour intégrer le texte (des lignes ont été corrigées à la main, je ne relance pas automatiquement).`;
    }
  }
  const { error } = await supabase.rpc("enqueue_document_pipeline", {
    p_document_id: documentId,
    p_passes: [...PIPELINE_PASSES],
    p_batch_size: pipelineBatchSize(),
  });
  if (error) {
    return `Pages scannées de « ${fileName} » lues, mais la relance de l'analyse a échoué : ${error.message}`;
  }
  return null;
}

export function OcrDriver() {
  const [status, setStatus] = useState<Status>({ kind: "idle" });

  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const schedule = (ms: number) => {
      if (!stopped) timer = setTimeout(() => void run(), ms);
    };

    async function processDocument(documentId: string, pages: PendingPage[]) {
      const supabase = getBrowserSupabase();
      const { data: doc, error } = await supabase
        .from("documents")
        .select("id, building_id, file_name, storage_path")
        .eq("id", documentId)
        .single();
      if (error || !doc) throw new Error(error?.message ?? "Document introuvable");

      setStatus({ kind: "working", file: doc.file_name, done: 0, total: pages.length });
      const { data: blob, error: dlError } = await supabase.storage.from(BUCKETS.pdfs).download(doc.storage_path);
      if (dlError || !blob) throw new Error(`Téléchargement du PDF impossible : ${dlError?.message ?? "fichier vide"}`);

      const pdfjs = await loadPdfJs();
      const loadingTask = pdfjs.getDocument({ data: new Uint8Array(await blob.arrayBuffer()) });
      const pdf = await loadingTask.promise;
      const worker = await getOcrWorker();
      let useful = 0;
      try {
        for (let i = 0; i < pages.length; i++) {
          if (stopped) return;
          const { page_number } = pages[i];
          let text = "";
          let confidence = 0;
          if (page_number <= pdf.numPages) {
            const page = await pdf.getPage(page_number);
            const base = page.getViewport({ scale: 1 });
            const scale = Math.min(RENDER_SCALE, MAX_CANVAS_SIDE / Math.max(base.width, base.height));
            const viewport = page.getViewport({ scale });
            const canvas = document.createElement("canvas");
            canvas.width = Math.floor(viewport.width);
            canvas.height = Math.floor(viewport.height);
            await page.render({ canvas, viewport }).promise;
            const result = await worker.recognize(canvas);
            text = (result.data.text ?? "").trim();
            confidence = Math.max(0, Math.min(100, result.data.confidence ?? 0));
            if (confidence < ROTATION_RETRY_BELOW) {
              // Bulletins scannés de travers (souvent tournés d'un quart de tour) : on retente à 90° et 270°.
              for (const angle of [90, 270] as const) {
                const turned = rotateCanvas(canvas, angle);
                const retry = await worker.recognize(turned);
                const c = Math.max(0, Math.min(100, retry.data.confidence ?? 0));
                turned.width = 0;
                turned.height = 0;
                if (c > confidence + 5) {
                  confidence = c;
                  text = (retry.data.text ?? "").trim();
                }
              }
            }
            page.cleanup();
            canvas.width = 0;
            canvas.height = 0;
          }
          const { error: saveError } = await supabase.from("page_ocr").upsert(
            {
              document_id: doc.id,
              building_id: doc.building_id,
              page_number,
              text,
              confidence: Math.round(confidence * 100) / 100,
              engine: "tesseract.js",
            },
            { onConflict: "document_id,page_number" },
          );
          if (saveError) throw new Error(`Enregistrement de la lecture des pages scannées impossible : ${saveError.message}`);
          if (text.length >= MIN_USEFUL_CHARS && confidence >= MIN_USEFUL_CONFIDENCE) useful += 1;
          setStatus({ kind: "working", file: doc.file_name, done: i + 1, total: pages.length });
        }
      } finally {
        await loadingTask.destroy();
      }

      if (useful === 0 && !(await waitingForOcr(doc.id))) {
        setStatus({
          kind: "notice",
          text: `Pages scannées de « ${doc.file_name} » : aucun texte lisible, contrôle visuel nécessaire.`,
        });
        return;
      }
      const notice = await reanalyse(doc.id, doc.file_name);
      setStatus(notice ? { kind: "notice", text: notice } : { kind: "idle" });
    }

    // Échecs répétés de l'OCR sur un rapport en attente : on lance l'analyse sans le texte des scans
    // (comme avant), pour ne pas bloquer le rapport. Les pages restent signalées « scannées non lues ».
    const failures = new Map<string, number>();
    let current: { documentId: string; pages: PendingPage[] } | null = null;

    async function giveUpOcr(documentId: string, pages: PendingPage[]) {
      const supabase = getBrowserSupabase();
      const { data: doc } = await supabase.from("documents").select("file_name").eq("id", documentId).single();
      const { error } = await supabase.from("page_ocr").upsert(
        pages.map((p) => ({ document_id: p.document_id, building_id: p.building_id, page_number: p.page_number, text: "", confidence: 0, engine: "tesseract.js" })),
        { onConflict: "document_id,page_number", ignoreDuplicates: true },
      );
      if (error) throw new Error(`Enregistrement de la lecture des pages scannées impossible : ${error.message}`);
      const notice = await reanalyse(documentId, doc?.file_name ?? "rapport");
      setStatus({
        kind: "notice",
        text: notice ?? `Lecture des pages scannées impossible sur « ${doc?.file_name ?? "rapport"} » : analyse lancée sans le texte des pages scannées (à contrôler visuellement).`,
      });
    }

    async function run() {
      if (stopped) return;
      try {
        // Un seul onglet lit à la fois ; les autres attendent leur tour
        const ran = await navigator.locks.request("amiante-ocr", { ifAvailable: true }, async (lock) => {
          if (!lock) return false;
          const next = await findPendingDocument();
          if (!next) return false;
          current = next;
          await processDocument(next.documentId, next.pages);
          failures.delete(next.documentId);
          current = null;
          return true;
        });
        schedule(ran ? 0 : IDLE_CHECK_MS);
      } catch (err) {
        setStatus({ kind: "error", text: err instanceof Error ? err.message : "Erreur de lecture des pages scannées" });
        const failed = current;
        current = null;
        if (failed) {
          const n = (failures.get(failed.documentId) ?? 0) + 1;
          failures.set(failed.documentId, n);
          if (n >= MAX_OCR_FAILURES && (await waitingForOcr(failed.documentId).catch(() => false))) {
            failures.delete(failed.documentId);
            await giveUpOcr(failed.documentId, failed.pages).catch(() => undefined);
          }
        }
        schedule(RETRY_AFTER_ERROR_MS);
      }
    }

    schedule(2_000);
    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
    };
  }, []);

  if (status.kind === "idle") return null;
  if (status.kind === "working") {
    return (
      <span className="rounded bg-brand-50 px-2 py-0.5 text-xs text-brand-700" title={status.file}>
        Lecture des pages scannées : {status.done}/{status.total}… gardez l&apos;appli ouverte
      </span>
    );
  }
  return (
    <span
      className={`max-w-md truncate rounded px-2 py-0.5 text-xs ${status.kind === "error" ? "bg-red-50 text-red-700" : "bg-amber-50 text-amber-800"}`}
      title={status.text}
    >
      {status.kind === "error" ? `Lecture des pages scannées en pause : ${status.text}` : status.text}
    </span>
  );
}
