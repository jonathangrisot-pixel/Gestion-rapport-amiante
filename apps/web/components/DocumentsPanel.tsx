"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { JobProgress } from "@/components/JobProgress";
import { downloadBulletins } from "@/lib/bulletinsExport";
import {
  DOCUMENT_STATUS_LABELS,
  NON_PRECISE,
  REPORT_TYPE_LABELS,
  formatDate,
  formatDateTime,
} from "@/lib/labels";
import { BUCKETS, PIPELINE_PASSES, pdfPath } from "@/lib/pipeline";
import { getBrowserSupabase } from "@/lib/supabase/client";
import type { DocumentRow, Job, JobEvent, JobPass, JobTask, ReportType } from "@/lib/types";

interface UploadItem {
  name: string;
  state: "hash" | "upload" | "register" | "queued" | "duplicate" | "error";
  message?: string;
}

async function sha256(file: File): Promise<string> {
  const buf = await file.arrayBuffer();
  const digest = await crypto.subtle.digest("SHA-256", buf);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

export interface JobBundle {
  job: Job;
  passes: JobPass[];
  failedTasks: JobTask[];
  events: JobEvent[];
}

export function DocumentsPanel({
  buildingId,
  readOnly,
  batchSize,
}: {
  buildingId: string;
  readOnly: boolean;
  batchSize: number;
}) {
  const supabase = getBrowserSupabase();
  const [documents, setDocuments] = useState<DocumentRow[]>([]);
  const [bundles, setBundles] = useState<Record<string, JobBundle>>({});
  const [uploads, setUploads] = useState<UploadItem[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const fileInput = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    const { data: docs, error: docErr } = await supabase
      .from("documents")
      .select("*")
      .eq("building_id", buildingId)
      .order("report_date", { ascending: true, nullsFirst: false })
      .order("created_at", { ascending: true });
    if (docErr) {
      setError(docErr.message);
      setLoading(false);
      return;
    }
    setDocuments((docs ?? []) as DocumentRow[]);

    const { data: jobs } = await supabase
      .from("jobs")
      .select("*")
      .eq("building_id", buildingId)
      .order("created_at", { ascending: false });
    const latest = new Map<string, Job>();
    for (const j of (jobs ?? []) as Job[]) if (!latest.has(j.document_id)) latest.set(j.document_id, j);
    const jobIds = Array.from(latest.values()).map((j) => j.id);

    const next: Record<string, JobBundle> = {};
    if (jobIds.length > 0) {
      const [{ data: passes }, { data: failed }, { data: events }] = await Promise.all([
        supabase.from("job_passes").select("*").in("job_id", jobIds).order("pass_number"),
        supabase.from("job_tasks").select("*").in("job_id", jobIds).eq("status", "failed").order("page_from"),
        supabase.from("job_events").select("*").in("job_id", jobIds).order("created_at", { ascending: false }).limit(200),
      ]);
      for (const job of latest.values()) {
        next[job.document_id] = {
          job,
          passes: ((passes ?? []) as JobPass[]).filter((p) => p.job_id === job.id),
          failedTasks: ((failed ?? []) as JobTask[]).filter((t) => t.job_id === job.id),
          events: ((events ?? []) as JobEvent[]).filter((e) => e.job_id === job.id).slice(0, 15),
        };
      }
    }
    setBundles(next);
    setLoading(false);
  }, [supabase, buildingId]);

  const active = useMemo(
    () => Object.values(bundles).some((b) => ["queued", "running"].includes(b.job.status)),
    [bundles],
  );

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => void load(), 4000);
    return () => clearInterval(timer);
  }, [active, load]);

  function setUpload(index: number, patch: Partial<UploadItem>) {
    setUploads((prev) => prev.map((u, i) => (i === index ? { ...u, ...patch } : u)));
  }

  async function enqueue(documentId: string): Promise<string | null> {
    const { error: rpcError } = await supabase.rpc("enqueue_document_pipeline", {
      p_document_id: documentId,
      p_passes: [...PIPELINE_PASSES],
      p_batch_size: batchSize,
    });
    return rpcError ? rpcError.message : null;
  }

  async function handleFiles(files: FileList | null) {
    if (!files || files.length === 0) return;
    setError(null);
    const list = Array.from(files).filter((f) => f.type === "application/pdf" || f.name.toLowerCase().endsWith(".pdf"));
    const startIndex = uploads.length;
    setUploads((prev) => [...prev, ...list.map((f) => ({ name: f.name, state: "hash" as const }))]);

    const known = new Map(documents.filter((d) => d.sha256).map((d) => [d.sha256 as string, d]));

    for (let i = 0; i < list.length; i++) {
      const file = list[i];
      const idx = startIndex + i;
      try {
        const hash = await sha256(file);
        const duplicateOf = known.get(hash) ?? null;
        const id = crypto.randomUUID();
        const path = pdfPath(buildingId, id);

        setUpload(idx, { state: "upload" });
        const { error: upErr } = await supabase.storage
          .from(BUCKETS.pdfs)
          .upload(path, file, { contentType: "application/pdf", upsert: false });
        if (upErr) throw new Error(`Envoi : ${upErr.message}`);

        setUpload(idx, { state: "register" });
        const { error: insErr } = await supabase.from("documents").insert({
          id,
          building_id: buildingId,
          file_name: file.name,
          storage_path: path,
          file_size: file.size,
          sha256: hash,
          duplicate_of: duplicateOf?.id ?? null,
        });
        if (insErr) {
          await supabase.storage.from(BUCKETS.pdfs).remove([path]);
          throw new Error(`Enregistrement : ${insErr.message}`);
        }

        if (duplicateOf) {
          await supabase.from("anomalies").insert({
            building_id: buildingId,
            document_id: id,
            category: "doublon_fichier",
            severity: "warning",
            reason: `Fichier identique à « ${duplicateOf.file_name} » déjà importé. Non traité automatiquement.`,
          });
          setUpload(idx, {
            state: "duplicate",
            message: `Identique à « ${duplicateOf.file_name} » : non traité (bouton « Traiter quand même » disponible)`,
          });
        } else {
          const err = await enqueue(id);
          if (err) throw new Error(`Mise en file : ${err}`);
          setUpload(idx, { state: "queued" });
        }
        known.set(hash, { id, file_name: file.name } as DocumentRow);
      } catch (e) {
        setUpload(idx, { state: "error", message: e instanceof Error ? e.message : String(e) });
      }
    }
    if (fileInput.current) fileInput.current.value = "";
    await load();
  }

  async function act(fn: () => PromiseLike<{ error: { message: string } | null }>) {
    setError(null);
    const { error: err } = await fn();
    if (err) setError(err.message);
    await load();
  }

  async function deleteDocument(doc: DocumentRow) {
    const label = `Supprimer « ${doc.file_name} » et toutes ses données extraites ?`;
    if (!window.confirm(label)) return;
    const res = await fetch(`/api/documents/${doc.id}`, { method: "DELETE" });
    if (!res.ok) {
      const body = (await res.json().catch(() => ({}))) as { error?: string };
      setError(body.error ?? `Erreur ${res.status}`);
    }
    await load();
  }

  async function updateMeta(doc: DocumentRow, patch: Partial<DocumentRow>) {
    const source = { ...(doc.metadata_source ?? {}) };
    for (const key of Object.keys(patch)) source[key] = { source: "saisie manuelle" };
    await act(() => supabase.from("documents").update({ ...patch, metadata_source: source }).eq("id", doc.id));
  }

  async function openPdf(doc: DocumentRow) {
    const { data, error: err } = await supabase.storage.from(BUCKETS.pdfs).createSignedUrl(doc.storage_path, 600);
    if (err || !data) {
      setError(err?.message ?? "Lien indisponible");
      return;
    }
    window.open(data.signedUrl, "_blank", "noopener");
  }

  const stateLabel: Record<UploadItem["state"], string> = {
    hash: "Vérification du fichier…",
    upload: "Envoi…",
    register: "Enregistrement…",
    queued: "En attente de lecture",
    duplicate: "Doublon exact",
    error: "Erreur",
  };

  return (
    <div className="space-y-6">
      {!readOnly && (
        <div
          className="rounded-lg border-2 border-dashed border-slate-300 p-6 text-center"
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault();
            void handleFiles(e.dataTransfer.files);
          }}
        >
          <p className="mb-2 text-sm text-slate-600">
            Glissez ici tous les PDF du bâtiment (DTA, RAT, RAD, toutes années) ou
          </p>
          <input
            ref={fileInput}
            type="file"
            accept="application/pdf,.pdf"
            multiple
            className="hidden"
            onChange={(e) => void handleFiles(e.target.files)}
          />
          <button className="btn-primary" type="button" onClick={() => fileInput.current?.click()}>
            Choisir des PDF
          </button>
          <p className="mt-2 text-xs text-slate-400">
            Lecture par paquets de {batchSize} pages : texte et pages scannées, liste des matériaux, puis contrôle croisé
            avec les bulletins d&apos;analyse.
          </p>
        </div>
      )}

      {uploads.length > 0 && (
        <div className="card">
          <div className="mb-2 flex items-center justify-between">
            <h3 className="text-sm font-semibold">Imports de cette session</h3>
            <button className="btn-ghost text-xs" type="button" onClick={() => setUploads([])}>
              Effacer
            </button>
          </div>
          <ul className="space-y-1 text-sm">
            {uploads.map((u, i) => (
              <li key={`${u.name}-${i}`} className="flex justify-between gap-4">
                <span className="truncate">{u.name}</span>
                <span className={u.state === "error" ? "text-red-700" : u.state === "duplicate" ? "text-amber-700" : "text-slate-600"}>
                  {stateLabel[u.state]}
                  {u.message ? ` — ${u.message}` : ""}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {error && <p className="rounded-md bg-red-50 p-3 text-sm text-red-700">{error}</p>}

      {loading ? (
        <p className="text-sm text-slate-500">Chargement…</p>
      ) : documents.length === 0 ? (
        <p className="py-8 text-center text-sm text-slate-500">Aucun PDF importé pour ce bâtiment.</p>
      ) : (
        <div className="space-y-4">
          {documents.map((doc) => {
            const bundle = bundles[doc.id];
            const canRestart =
              !readOnly && (!bundle || ["done", "cancelled", "failed"].includes(bundle.job.status));
            return (
              <div key={doc.id} className="card space-y-3">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <button type="button" className="font-medium text-brand-700 hover:underline" onClick={() => void openPdf(doc)}>
                      {doc.file_name}
                    </button>
                    <p className="text-xs text-slate-500">
                      {doc.page_count ?? "?"} page(s) · importé le {formatDateTime(doc.created_at)} ·{" "}
                      <span className="font-medium">{DOCUMENT_STATUS_LABELS[doc.status]}</span>
                    </p>
                    {doc.duplicate_of && (
                      <p className="mt-1 text-xs text-amber-700">
                        Fichier identique à un PDF déjà importé : non traité automatiquement.
                      </p>
                    )}
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {canRestart && (
                      <button
                        className="btn-secondary"
                        type="button"
                        onClick={() => {
                          if (
                            bundle &&
                            !window.confirm(
                              "Relire tout le PDF ? Les matériaux lus automatiquement de ce PDF seront recalculés (les corrections manuelles sur ces lignes seront perdues).",
                            )
                          )
                            return;
                          void act(async () => {
                            const msg = await enqueue(doc.id);
                            return { error: msg ? { message: msg } : null };
                          });
                        }}
                      >
                        {doc.duplicate_of && !bundle ? "Traiter quand même" : bundle ? "Relancer l'analyse complète" : "Lancer le traitement"}
                      </button>
                    )}
                    {doc.status === "processed" && (
                      <button
                        className="btn-secondary"
                        type="button"
                        title="PDF ne contenant que les bulletins d'analyse du laboratoire de ce rapport"
                        onClick={() => {
                          setError(null);
                          downloadBulletins(doc)
                            .then((count) => {
                              if (count === 0) setError(`Aucun bulletin d'analyse reconnu dans « ${doc.file_name} ».`);
                            })
                            .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)));
                        }}
                      >
                        Bulletins d&apos;analyse (PDF)
                      </button>
                    )}
                    {!readOnly && (
                      <button className="btn-ghost text-red-700" type="button" onClick={() => void deleteDocument(doc)}>
                        Supprimer
                      </button>
                    )}
                  </div>
                </div>

                <div className="grid gap-3 text-sm sm:grid-cols-3">
                  <label className="block">
                    <span className="text-xs text-slate-500">Type de rapport</span>
                    <select
                      className="input"
                      value={doc.report_type}
                      disabled={readOnly}
                      onChange={(e) => void updateMeta(doc, { report_type: e.target.value as ReportType })}
                    >
                      {(Object.keys(REPORT_TYPE_LABELS) as ReportType[]).map((t) => (
                        <option key={t} value={t}>
                          {REPORT_TYPE_LABELS[t]}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="block">
                    <span className="text-xs text-slate-500">N° de dossier</span>
                    <input
                      className="input"
                      defaultValue={doc.dossier_number ?? ""}
                      placeholder={NON_PRECISE}
                      disabled={readOnly}
                      onBlur={(e) => {
                        const v = e.target.value.trim() || null;
                        if (v !== doc.dossier_number) void updateMeta(doc, { dossier_number: v });
                      }}
                    />
                  </label>
                  <label className="block">
                    <span className="text-xs text-slate-500">
                      Date du rapport {doc.report_date_raw ? `(lu : « ${doc.report_date_raw} »)` : ""}
                    </span>
                    <input
                      type="date"
                      className="input"
                      defaultValue={doc.report_date ?? ""}
                      disabled={readOnly}
                      onBlur={(e) => {
                        const v = e.target.value || null;
                        if (v !== doc.report_date) void updateMeta(doc, { report_date: v });
                      }}
                    />
                    {!doc.report_date && <span className="text-xs text-amber-700">{formatDate(null)}</span>}
                  </label>
                </div>
                {Object.keys(doc.metadata_source ?? {}).length > 0 && (
                  <details className="text-xs text-slate-500">
                    <summary className="cursor-pointer">Où l&apos;appli a lu le n° de dossier, la date et le type</summary>
                    <ul className="mt-1 space-y-0.5">
                      {Object.entries(doc.metadata_source).map(([k, v]) => (
                        <li key={k}>
                          <span className="font-medium">{k}</span> :{" "}
                          {v.page ? `page ${v.page}` : ""} {v.excerpt ? `« ${v.excerpt} »` : ""} {v.source ?? ""}
                        </li>
                      ))}
                    </ul>
                  </details>
                )}

                {bundle && (
                  <JobProgress
                    bundle={bundle}
                    readOnly={readOnly}
                    onRetry={() => act(() => supabase.rpc("retry_failed_tasks", { p_job_id: bundle.job.id }))}
                    onForce={() => {
                      if (
                        window.confirm(
                          "Continuer sans ces pages ? Chaque paquet de pages manquant sera inscrit dans les points à contrôler comme « contrôle manuel obligatoire ».",
                        )
                      )
                        void act(() => supabase.rpc("force_continue_job", { p_job_id: bundle.job.id }));
                    }}
                    onCancel={() => act(() => supabase.rpc("cancel_job", { p_job_id: bundle.job.id }))}
                  />
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
