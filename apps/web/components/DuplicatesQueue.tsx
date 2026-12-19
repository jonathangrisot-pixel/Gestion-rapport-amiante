"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { DECISION_LABELS, MODE_LABELS, STATUS_LABELS, display, formatDate, formatDateTime } from "@/lib/labels";
import { getBrowserSupabase } from "@/lib/supabase/client";
import type { DocumentRow, DuplicateCandidate, DuplicateDecision, Material } from "@/lib/types";

const ACTIONS: { decision: DuplicateDecision; hint: string }[] = [
  { decision: "KEEP_LATEST", hint: "Écarte la ligne du rapport le plus ancien (dates obligatoires)" },
  { decision: "KEEP_BOTH", hint: "Ce ne sont pas des doublons : les deux lignes restent" },
  { decision: "MERGE", hint: "Complète la ligne la plus récente avec les infos manquantes de l'autre, conflits journalisés" },
  { decision: "A_VERIFIER", hint: "Marque les deux lignes « doublon à vérifier »" },
];

function MaterialCard({ m, doc, kept }: { m: Material | undefined; doc: DocumentRow | undefined; kept: boolean | null }) {
  if (!m) return <div className="card text-sm text-slate-500">Ligne supprimée</div>;
  return (
    <div className={`rounded-md border p-3 text-sm ${kept === true ? "border-emerald-400 bg-emerald-50" : kept === false ? "border-slate-200 bg-slate-50 opacity-70" : "border-slate-200"}`}>
      <p className="font-medium">{m.material}</p>
      <dl className="mt-1 grid grid-cols-[8rem_1fr] gap-x-2 gap-y-0.5 text-xs">
        <dt className="text-slate-500">Statut</dt><dd>{STATUS_LABELS[m.status]} · {MODE_LABELS[m.conclusion_mode]}</dd>
        <dt className="text-slate-500">Emplacement</dt><dd>{display([m.room, m.location].filter(Boolean).join(" — "))}</dd>
        <dt className="text-slate-500">Prélèvement / labo</dt><dd>{display(m.sample_ref)} / {display(m.lab_ref)}</dd>
        <dt className="text-slate-500">Justification</dt><dd>{display(m.justification)}</dd>
        <dt className="text-slate-500">Rapport</dt><dd>{doc?.file_name ?? "?"} — {display(m.dossier_number ?? doc?.dossier_number)}</dd>
        <dt className="text-slate-500">Date</dt><dd>{formatDate(m.report_date ?? doc?.report_date)}</dd>
        <dt className="text-slate-500">Page</dt><dd>{m.source_page ?? "?"}</dd>
      </dl>
      {m.source_excerpt && <p className="mt-1 text-xs italic text-slate-500">« {m.source_excerpt} »</p>}
    </div>
  );
}

export function DuplicatesQueue({ buildingId, readOnly }: { buildingId: string; readOnly: boolean }) {
  const supabase = getBrowserSupabase();
  const router = useRouter();
  const [candidates, setCandidates] = useState<DuplicateCandidate[]>([]);
  const [materials, setMaterials] = useState<Map<string, Material>>(new Map());
  const [docs, setDocs] = useState<Map<string, DocumentRow>>(new Map());
  const [filter, setFilter] = useState<"PENDING" | "DECIDED">("PENDING");
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    const { data: dc, error: err } = await supabase
      .from("duplicate_candidates").select("*").eq("building_id", buildingId).order("score", { ascending: false });
    if (err) { setError(err.message); return; }
    const list = (dc ?? []) as DuplicateCandidate[];
    const ids = Array.from(new Set(list.flatMap((c) => [c.material_a, c.material_b])));
    const map = new Map<string, Material>();
    for (let i = 0; i < ids.length; i += 200) {
      const { data } = await supabase.from("materials").select("*").in("id", ids.slice(i, i + 200));
      for (const m of (data ?? []) as Material[]) map.set(m.id, m);
    }
    const { data: d } = await supabase.from("documents").select("*").eq("building_id", buildingId);
    setCandidates(list);
    setMaterials(map);
    setDocs(new Map(((d ?? []) as DocumentRow[]).map((x) => [x.id, x])));
  }, [supabase, buildingId]);

  useEffect(() => { void load(); }, [load]);

  const visible = useMemo(
    () => candidates.filter((c) => (filter === "PENDING" ? c.decision === "PENDING" : c.decision !== "PENDING")),
    [candidates, filter],
  );

  async function decide(c: DuplicateCandidate, decision: DuplicateDecision) {
    setBusy(c.id);
    setError(null);
    const { error: err } = await supabase.rpc("decide_duplicate", {
      p_candidate_id: c.id, p_decision: decision, p_note: notes[c.id]?.trim() || null,
    });
    setBusy(null);
    if (err) { setError(err.message); return; }
    await load();
    router.refresh();
  }

  async function reset(c: DuplicateCandidate) {
    setBusy(c.id);
    const { error: err } = await supabase.rpc("reset_duplicate", { p_candidate_id: c.id });
    setBusy(null);
    if (err) setError(err.message);
    await load();
    router.refresh();
  }

  const pending = candidates.filter((c) => c.decision === "PENDING").length;

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <p className="text-sm text-slate-600">
          Aucune fusion n&apos;est faite automatiquement. Chaque doublon potentiel doit être tranché ; toute décision peut être annulée.
        </p>
        <div className="flex gap-1">
          <button className={filter === "PENDING" ? "btn-primary" : "btn-secondary"} type="button" onClick={() => setFilter("PENDING")}>À trancher ({pending})</button>
          <button className={filter === "DECIDED" ? "btn-primary" : "btn-secondary"} type="button" onClick={() => setFilter("DECIDED")}>Tranchés ({candidates.length - pending})</button>
        </div>
      </div>
      {error && <p className="rounded-md bg-red-50 p-3 text-sm text-red-700">{error}</p>}
      {visible.length === 0 && <p className="py-8 text-center text-sm text-slate-500">Aucun doublon dans cette liste.</p>}
      {visible.map((c) => {
        const a = materials.get(c.material_a);
        const b = materials.get(c.material_b);
        const keptA = c.kept_material_id ? c.kept_material_id === c.material_a : null;
        const keptB = c.kept_material_id ? c.kept_material_id === c.material_b : null;
        return (
          <div key={c.id} className="card space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
              <span>
                Similarité {c.score !== null ? `${Math.round(Number(c.score) * 100)} %` : "—"} · {c.reasons.join(" · ")}
              </span>
              {c.decision !== "PENDING" && (
                <span className="text-xs text-slate-500">
                  {DECISION_LABELS[c.decision]} le {formatDateTime(c.decided_at)}{c.note ? ` — ${c.note}` : ""}
                </span>
              )}
            </div>
            <div className="grid gap-3 md:grid-cols-2">
              <MaterialCard m={a} doc={a ? docs.get(a.document_id) : undefined} kept={keptA} />
              <MaterialCard m={b} doc={b ? docs.get(b.document_id) : undefined} kept={keptB} />
            </div>
            {!readOnly && (c.decision === "PENDING" ? (
              <div className="space-y-2">
                <input className="input" placeholder="Note (facultative)" value={notes[c.id] ?? ""} onChange={(e) => setNotes({ ...notes, [c.id]: e.target.value })} />
                <div className="flex flex-wrap gap-2">
                  {ACTIONS.map((act) => (
                    <button key={act.decision} type="button" title={act.hint} disabled={busy === c.id}
                      className={act.decision === "KEEP_BOTH" ? "btn-secondary" : act.decision === "A_VERIFIER" ? "btn-secondary" : "btn-primary"}
                      onClick={() => void decide(c, act.decision)}>
                      {DECISION_LABELS[act.decision]}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              <button className="btn-ghost" type="button" disabled={busy === c.id} onClick={() => void reset(c)}>Annuler la décision</button>
            ))}
          </div>
        );
      })}
    </div>
  );
}
