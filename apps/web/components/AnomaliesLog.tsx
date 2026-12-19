"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { ANOMALY_CATEGORY_LABELS, SEVERITY_LABELS, formatDateTime } from "@/lib/labels";
import { getBrowserSupabase } from "@/lib/supabase/client";
import type { Anomaly, AnomalySeverity, DocumentRow } from "@/lib/types";

const SEVERITY_STYLE: Record<AnomalySeverity, string> = {
  critical: "bg-red-100 text-red-800",
  warning: "bg-amber-100 text-amber-800",
  info: "bg-slate-100 text-slate-700",
};
const ORDER: Record<AnomalySeverity, number> = { critical: 0, warning: 1, info: 2 };

export function AnomaliesLog({ buildingId, readOnly }: { buildingId: string; readOnly: boolean }) {
  const supabase = getBrowserSupabase();
  const router = useRouter();
  const [rows, setRows] = useState<Anomaly[]>([]);
  const [docs, setDocs] = useState<Map<string, DocumentRow>>(new Map());
  const [showResolved, setShowResolved] = useState(false);
  const [severity, setSeverity] = useState<"" | AnomalySeverity>("");
  const [category, setCategory] = useState("");
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    const all: Anomaly[] = [];
    for (let from = 0; ; from += 1000) {
      const { data, error: err } = await supabase.from("anomalies").select("*").eq("building_id", buildingId).order("created_at").range(from, from + 999);
      if (err) { setError(err.message); break; }
      all.push(...((data ?? []) as Anomaly[]));
      if (!data || data.length < 1000) break;
    }
    const { data: d } = await supabase.from("documents").select("*").eq("building_id", buildingId);
    setRows(all);
    setDocs(new Map(((d ?? []) as DocumentRow[]).map((x) => [x.id, x])));
  }, [supabase, buildingId]);

  useEffect(() => { void load(); }, [load]);

  const visible = useMemo(() =>
    rows
      .filter((r) => showResolved || !r.resolved)
      .filter((r) => !severity || r.severity === severity)
      .filter((r) => !category || r.category === category)
      .sort((a, b) => ORDER[a.severity] - ORDER[b.severity] || (a.page_number ?? 0) - (b.page_number ?? 0)),
  [rows, showResolved, severity, category]);

  const categories = Array.from(new Set(rows.map((r) => r.category))).sort();

  async function resolve(a: Anomaly, resolved: boolean) {
    const note = resolved ? window.prompt("Note de résolution (facultative) :", a.resolution_note ?? "") : null;
    const { error: err } = await supabase.from("anomalies").update({ resolved, resolution_note: resolved ? note : null }).eq("id", a.id);
    if (err) setError(err.message);
    await load();
    router.refresh();
  }

  async function openPage(a: Anomaly) {
    const d = a.document_id ? docs.get(a.document_id) : undefined;
    if (!d) return;
    const { data } = await supabase.storage.from("pdfs").createSignedUrl(d.storage_path, 600);
    if (data) window.open(`${data.signedUrl}#page=${a.page_number ?? 1}`, "_blank", "noopener");
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <select className="input max-w-[12rem]" value={severity} onChange={(e) => setSeverity(e.target.value as AnomalySeverity | "")}>
          <option value="">Toutes gravités</option>
          {(Object.keys(SEVERITY_LABELS) as AnomalySeverity[]).map((s) => <option key={s} value={s}>{SEVERITY_LABELS[s]}</option>)}
        </select>
        <select className="input max-w-xs" value={category} onChange={(e) => setCategory(e.target.value)}>
          <option value="">Tous motifs</option>
          {categories.map((c) => <option key={c} value={c}>{ANOMALY_CATEGORY_LABELS[c] ?? c}</option>)}
        </select>
        <label className="text-sm"><input type="checkbox" checked={showResolved} onChange={(e) => setShowResolved(e.target.checked)} /> Afficher les résolues</label>
        <span className="ml-auto text-sm text-slate-500">{visible.length} entrée(s)</span>
      </div>
      {error && <p className="rounded-md bg-red-50 p-3 text-sm text-red-700">{error}</p>}
      <div className="max-h-[70vh] overflow-auto rounded border border-slate-200">
        <table className="table-base">
          <thead><tr><th>Gravité</th><th>Motif</th><th>Rapport</th><th>Page</th><th>Détail</th><th>Extrait</th><th>Passe</th><th></th></tr></thead>
          <tbody>
            {visible.map((a) => {
              const d = a.document_id ? docs.get(a.document_id) : undefined;
              return (
                <tr key={a.id} className={a.resolved ? "opacity-50" : undefined}>
                  <td><span className={`rounded px-1.5 py-0.5 text-xs ${SEVERITY_STYLE[a.severity]}`}>{SEVERITY_LABELS[a.severity]}</span></td>
                  <td className="text-xs">{ANOMALY_CATEGORY_LABELS[a.category] ?? a.category}</td>
                  <td className="max-w-[12rem] truncate text-xs" title={d?.file_name}>{d?.file_name ?? "Bâtiment"}</td>
                  <td>{a.page_number ? <button type="button" className="text-brand-700 hover:underline" onClick={() => void openPage(a)}>{a.page_number}</button> : "—"}</td>
                  <td className="max-w-md">{a.reason}{a.resolution_note ? <span className="block text-xs text-slate-500">Résolution : {a.resolution_note}</span> : null}</td>
                  <td className="max-w-sm whitespace-pre-wrap text-xs italic text-slate-500">{a.excerpt}</td>
                  <td className="text-xs">{a.pass_number ?? "—"}<span className="block text-slate-400">{formatDateTime(a.created_at)}</span></td>
                  <td>{!readOnly && <button className="btn-ghost text-xs" type="button" onClick={() => void resolve(a, !a.resolved)}>{a.resolved ? "Rouvrir" : "Résolu"}</button>}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {visible.length === 0 && <p className="p-6 text-center text-sm text-slate-500">Aucune anomalie.</p>}
      </div>
    </div>
  );
}
