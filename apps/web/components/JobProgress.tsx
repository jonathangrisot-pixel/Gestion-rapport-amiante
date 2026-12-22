"use client";

import type { JobBundle } from "@/components/DocumentsPanel";
import { JOB_STATUS_LABELS, PASS_STATUS_LABELS, formatDateTime } from "@/lib/labels";

const statusColor: Record<string, string> = {
  done: "bg-emerald-500",
  running: "bg-brand-600",
  pending: "bg-slate-300",
  partial_failed: "bg-red-500",
  done_with_errors: "bg-amber-500",
  cancelled: "bg-slate-400",
};

export function JobProgress({
  bundle,
  readOnly,
  onRetry,
  onForce,
  onCancel,
}: {
  bundle: JobBundle;
  readOnly: boolean;
  onRetry: () => void;
  onForce: () => void;
  onCancel: () => void;
}) {
  const { job, passes, failedTasks, events } = bundle;
  const activeJob = ["queued", "running", "needs_attention"].includes(job.status);

  return (
    <div className="rounded-md border border-slate-200 bg-slate-50 p-3 text-sm">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <span>
          Traitement : <strong>{JOB_STATUS_LABELS[job.status]}</strong>
          {job.started_at ? ` · démarré ${formatDateTime(job.started_at)}` : ""}
          {job.finished_at ? ` · fini ${formatDateTime(job.finished_at)}` : ""}
        </span>
        {!readOnly && (
          <div className="flex gap-2">
            {failedTasks.length > 0 && job.status === "needs_attention" && (
              <>
                <button className="btn-primary" type="button" onClick={onRetry}>
                  Relire les pages en échec ({failedTasks.length} paquet{failedTasks.length > 1 ? "s" : ""})
                </button>
                <button className="btn-secondary" type="button" onClick={onForce}>
                  Continuer sans ces pages
                </button>
              </>
            )}
            {activeJob && (
              <button className="btn-ghost" type="button" onClick={onCancel}>
                Annuler
              </button>
            )}
          </div>
        )}
      </div>

      {job.last_error && <p className="mb-2 text-red-700">{job.last_error}</p>}

      <div className="space-y-1.5">
        {passes.map((p) => {
          const pct = p.total_tasks > 0 ? Math.round(((p.done_tasks + p.failed_tasks) / p.total_tasks) * 100) : p.status === "done" ? 100 : 0;
          return (
            <div key={p.id}>
              <div className="flex justify-between text-xs text-slate-600">
                <span>{p.name}</span>
                <span>
                  {PASS_STATUS_LABELS[p.status]} · {p.done_tasks}/{p.total_tasks} lot(s)
                  {p.failed_tasks > 0 ? ` · ${p.failed_tasks} en échec` : ""}
                </span>
              </div>
              <div className="h-2 overflow-hidden rounded bg-slate-200">
                <div className={`h-full ${statusColor[p.status] ?? "bg-slate-400"}`} style={{ width: `${pct}%` }} />
              </div>
            </div>
          );
        })}
      </div>

      {failedTasks.length > 0 && (
        <div className="mt-3">
          <p className="text-xs font-semibold text-red-700">Pages non lues</p>
          <ul className="text-xs text-red-700">
            {failedTasks.map((t) => (
              <li key={t.id}>
                Passe {t.pass_number}, pages {t.page_from ?? "—"}–{t.page_to ?? "—"} ({t.attempts}/{t.max_attempts} tentatives) :{" "}
                {t.last_error ?? "erreur non précisée"}
              </li>
            ))}
          </ul>
        </div>
      )}

      {events.length > 0 && (
        <details className="mt-2 text-xs text-slate-600">
          <summary className="cursor-pointer">Journal du traitement</summary>
          <ul className="mt-1 max-h-48 space-y-0.5 overflow-auto">
            {events.map((e) => (
              <li key={e.id} className={e.level === "error" ? "text-red-700" : e.level === "warning" ? "text-amber-700" : ""}>
                {formatDateTime(e.created_at)} — {e.message}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
