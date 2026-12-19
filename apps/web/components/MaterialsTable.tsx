"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { MODE_LABELS, NON_PRECISE, REPORT_TYPE_LABELS, STATUS_LABELS, display, formatDate } from "@/lib/labels";
import { getBrowserSupabase } from "@/lib/supabase/client";
import type { ConclusionMode, DocumentRow, Material, MaterialStatus } from "@/lib/types";

const STATUS_STYLE: Record<MaterialStatus, string> = {
  AMIANTE: "bg-red-100 text-red-800",
  NON_AMIANTE: "bg-emerald-100 text-emerald-800",
  A_VERIFIER: "bg-amber-100 text-amber-800",
};

type Editable = Pick<
  Material,
  | "material" | "material_type" | "location" | "room" | "sample_ref" | "lab_ref" | "status"
  | "conclusion_mode" | "justification" | "justification_ref" | "dossier_number" | "source_page"
>;

const TEXT_FIELDS: { key: keyof Editable; label: string }[] = [
  { key: "material", label: "Matériau / produit" },
  { key: "material_type", label: "Type de matériau" },
  { key: "room", label: "Pièce / local" },
  { key: "location", label: "Localisation précise" },
  { key: "sample_ref", label: "N° prélèvement" },
  { key: "lab_ref", label: "N° analyse / labo" },
  { key: "justification", label: "Justification (opérateur, notice…)" },
  { key: "justification_ref", label: "Réf. justification / document" },
  { key: "dossier_number", label: "N° de dossier" },
];

export function MaterialsTable({ buildingId, readOnly }: { buildingId: string; readOnly: boolean }) {
  const supabase = getBrowserSupabase();
  const [materials, setMaterials] = useState<Material[]>([]);
  const [documents, setDocuments] = useState<DocumentRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState<"" | MaterialStatus>("");
  const [mode, setMode] = useState<"" | ConclusionMode>("");
  const [doc, setDoc] = useState("");
  const [query, setQuery] = useState("");
  const [onlyUncertain, setOnlyUncertain] = useState(false);
  const [showInactive, setShowInactive] = useState(false);
  const [editing, setEditing] = useState<Material | null>(null);
  const [draft, setDraft] = useState<Editable | null>(null);
  const [creatingFor, setCreatingFor] = useState<string>("");

  const load = useCallback(async () => {
    setLoading(true);
    const all: Material[] = [];
    for (let from = 0; ; from += 1000) {
      const { data, error: err } = await supabase
        .from("materials").select("*").eq("building_id", buildingId).order("id").range(from, from + 999);
      if (err) { setError(err.message); break; }
      all.push(...((data ?? []) as Material[]));
      if (!data || data.length < 1000) break;
    }
    const { data: docs } = await supabase.from("documents").select("*").eq("building_id", buildingId);
    setMaterials(all);
    setDocuments((docs ?? []) as DocumentRow[]);
    setLoading(false);
  }, [supabase, buildingId]);

  useEffect(() => { void load(); }, [load]);

  const docMap = useMemo(() => new Map(documents.map((d) => [d.id, d])), [documents]);

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase();
    return materials
      .filter((m) => (showInactive ? true : m.is_active))
      .filter((m) => !status || m.status === status)
      .filter((m) => !mode || m.conclusion_mode === mode)
      .filter((m) => !doc || m.document_id === doc)
      .filter((m) => !onlyUncertain || m.uncertain_fields.length > 0 || m.status === "A_VERIFIER")
      .filter((m) =>
        !q ||
        [m.material, m.room, m.location, m.sample_ref, m.lab_ref, m.justification, m.dossier_number]
          .some((v) => v?.toLowerCase().includes(q)),
      )
      .sort((a, b) => {
        const da = a.report_date ?? "9999", db = b.report_date ?? "9999";
        if (da !== db) return da < db ? -1 : 1;
        return (a.source_page ?? 0) - (b.source_page ?? 0);
      });
  }, [materials, status, mode, doc, query, onlyUncertain, showInactive]);

  const counts = useMemo(() => {
    const active = materials.filter((m) => m.is_active);
    return {
      total: active.length,
      AMIANTE: active.filter((m) => m.status === "AMIANTE").length,
      NON_AMIANTE: active.filter((m) => m.status === "NON_AMIANTE").length,
      A_VERIFIER: active.filter((m) => m.status === "A_VERIFIER").length,
    };
  }, [materials]);

  function openEditor(m: Material) {
    setEditing(m);
    setDraft({
      material: m.material, material_type: m.material_type, location: m.location, room: m.room,
      sample_ref: m.sample_ref, lab_ref: m.lab_ref, status: m.status, conclusion_mode: m.conclusion_mode,
      justification: m.justification, justification_ref: m.justification_ref,
      dossier_number: m.dossier_number, source_page: m.source_page,
    });
  }

  async function save() {
    if (!draft) return;
    const clean: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(draft)) clean[k] = typeof v === "string" ? v.trim() || null : v;
    if (!clean.material) clean.material = NON_PRECISE;
    const uncertain = new Set(editing?.uncertain_fields ?? []);
    for (const k of Object.keys(clean)) {
      if (clean[k] !== null && clean[k] !== "A_VERIFIER" && clean[k] !== NON_PRECISE) uncertain.delete(k);
    }
    clean.uncertain_fields = Array.from(uncertain);
    if (editing) {
      const { error: err } = await supabase.from("materials").update(clean).eq("id", editing.id);
      if (err) { setError(err.message); return; }
    } else {
      const d = docMap.get(creatingFor);
      if (!d) { setError("Choisissez le rapport source"); return; }
      const { error: err } = await supabase.from("materials").insert({
        ...clean, building_id: buildingId, document_id: d.id, report_type: d.report_type,
        report_date: d.report_date, dossier_number: clean.dossier_number ?? d.dossier_number,
        extraction_pass: null, source_excerpt: "Saisie manuelle",
      });
      if (err) { setError(err.message); return; }
    }
    setEditing(null);
    setDraft(null);
    await load();
  }

  async function toggleActive(m: Material) {
    const { error: err } = await supabase.from("materials").update({ is_active: !m.is_active }).eq("id", m.id);
    if (err) setError(err.message);
    await load();
  }

  async function openSource(m: Material) {
    const d = docMap.get(m.document_id);
    if (!d) return;
    const { data, error: err } = await supabase.storage.from("pdfs").createSignedUrl(d.storage_path, 600);
    if (err || !data) { setError(err?.message ?? "Lien indisponible"); return; }
    window.open(`${data.signedUrl}#page=${m.source_page ?? 1}`, "_blank", "noopener");
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-3 text-sm">
        <span className="rounded bg-slate-100 px-2 py-1">{counts.total} matériau(x) actifs</span>
        <span className={`rounded px-2 py-1 ${STATUS_STYLE.AMIANTE}`}>{counts.AMIANTE} amianté(s)</span>
        <span className={`rounded px-2 py-1 ${STATUS_STYLE.NON_AMIANTE}`}>{counts.NON_AMIANTE} non amianté(s)</span>
        <span className={`rounded px-2 py-1 ${STATUS_STYLE.A_VERIFIER}`}>{counts.A_VERIFIER} à vérifier</span>
      </div>

      <div className="grid gap-2 md:grid-cols-6">
        <input className="input md:col-span-2" placeholder="Rechercher (matériau, pièce, n°…)" value={query} onChange={(e) => setQuery(e.target.value)} />
        <select className="input" value={status} onChange={(e) => setStatus(e.target.value as MaterialStatus | "")}>
          <option value="">Tous statuts</option>
          {(Object.keys(STATUS_LABELS) as MaterialStatus[]).map((s) => <option key={s} value={s}>{STATUS_LABELS[s]}</option>)}
        </select>
        <select className="input" value={mode} onChange={(e) => setMode(e.target.value as ConclusionMode | "")}>
          <option value="">Tous modes</option>
          {(Object.keys(MODE_LABELS) as ConclusionMode[]).map((s) => <option key={s} value={s}>{MODE_LABELS[s]}</option>)}
        </select>
        <select className="input" value={doc} onChange={(e) => setDoc(e.target.value)}>
          <option value="">Tous les rapports</option>
          {documents.map((d) => <option key={d.id} value={d.id}>{d.file_name}</option>)}
        </select>
        <div className="flex flex-col justify-center text-xs">
          <label><input type="checkbox" checked={onlyUncertain} onChange={(e) => setOnlyUncertain(e.target.checked)} /> Seulement à vérifier</label>
          <label><input type="checkbox" checked={showInactive} onChange={(e) => setShowInactive(e.target.checked)} /> Afficher les écartés</label>
        </div>
      </div>

      {!readOnly && documents.length > 0 && (
        <div className="flex items-center gap-2 text-sm">
          <select className="input max-w-sm" value={creatingFor} onChange={(e) => setCreatingFor(e.target.value)}>
            <option value="">Ajouter une ligne manuelle depuis le rapport…</option>
            {documents.map((d) => <option key={d.id} value={d.id}>{d.file_name}</option>)}
          </select>
          <button className="btn-secondary" disabled={!creatingFor} type="button"
            onClick={() => { setEditing(null); setDraft({ material: "", material_type: null, location: null, room: null, sample_ref: null, lab_ref: null, status: "A_VERIFIER", conclusion_mode: "A_VERIFIER", justification: null, justification_ref: null, dossier_number: null, source_page: null }); }}>
            Ajouter
          </button>
        </div>
      )}

      {error && <p className="rounded-md bg-red-50 p-3 text-sm text-red-700">{error}</p>}

      {loading ? <p className="text-sm text-slate-500">Chargement…</p> : (
        <div className="max-h-[70vh] overflow-auto rounded border border-slate-200">
          <table className="table-base">
            <thead>
              <tr>
                <th>Matériau / produit</th><th>Emplacement</th><th>Statut</th><th>Mode</th>
                <th>Analyse / justification</th><th>Dossier</th><th>Date</th><th>Rapport</th><th>Page</th><th></th>
              </tr>
            </thead>
            <tbody>
              {rows.map((m) => {
                const d = docMap.get(m.document_id);
                return (
                  <tr key={m.id} className={m.is_active ? undefined : "opacity-50"}>
                    <td className="max-w-xs">
                      <span className={m.material === NON_PRECISE ? "text-amber-700" : ""}>{m.material}</span>
                      {m.material_type && <span className="block text-xs text-slate-500">{m.material_type}</span>}
                      {m.uncertain_fields.length > 0 && <span className="block text-xs text-amber-700">À vérifier : {m.uncertain_fields.join(", ")}</span>}
                      {!m.is_active && <span className="block text-xs text-slate-500">{m.merged_into ? "Fusionné" : "Écarté (doublon)"}</span>}
                    </td>
                    <td>{display([m.room, m.location].filter(Boolean).join(" — "))}</td>
                    <td><span className={`rounded px-1.5 py-0.5 text-xs ${STATUS_STYLE[m.status]}`}>{STATUS_LABELS[m.status]}</span></td>
                    <td>{MODE_LABELS[m.conclusion_mode]}</td>
                    <td className="max-w-xs text-xs">
                      {m.conclusion_mode === "ANALYSE"
                        ? display([m.sample_ref && `Prél. ${m.sample_ref}`, m.lab_ref && `Labo ${m.lab_ref}`].filter(Boolean).join(" / "))
                        : display([m.justification, m.justification_ref].filter(Boolean).join(" — "))}
                    </td>
                    <td>{display(m.dossier_number ?? d?.dossier_number)}</td>
                    <td className="whitespace-nowrap">{formatDate(m.report_date ?? d?.report_date)}</td>
                    <td className="max-w-[12rem] truncate text-xs" title={d?.file_name}>{d ? REPORT_TYPE_LABELS[d.report_type] : NON_PRECISE}<br />{d?.file_name}</td>
                    <td>
                      <button type="button" className="text-brand-700 hover:underline" title={m.source_excerpt ?? ""} onClick={() => void openSource(m)}>
                        {m.source_page ?? "?"}
                      </button>
                    </td>
                    <td className="whitespace-nowrap text-right">
                      {!readOnly && <button className="btn-ghost text-xs" type="button" onClick={() => openEditor(m)}>Corriger</button>}
                      {!readOnly && <button className="btn-ghost text-xs" type="button" onClick={() => void toggleActive(m)}>{m.is_active ? "Écarter" : "Réactiver"}</button>}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {rows.length === 0 && <p className="p-6 text-center text-sm text-slate-500">Aucun matériau.</p>}
        </div>
      )}

      {draft && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" role="dialog" aria-modal="true">
          <div className="card max-h-[90vh] w-full max-w-2xl space-y-3 overflow-auto">
            <h2 className="font-semibold">{editing ? "Corriger le matériau" : "Nouvelle ligne manuelle"}</h2>
            {editing?.source_excerpt && (
              <p className="rounded bg-slate-50 p-2 text-xs text-slate-600">Extrait source (p. {editing.source_page ?? "?"}) : « {editing.source_excerpt} »</p>
            )}
            <div className="grid gap-3 sm:grid-cols-2">
              {TEXT_FIELDS.map((f) => (
                <label key={f.key} className="block text-sm">
                  <span className="text-xs text-slate-500">{f.label}</span>
                  <input className="input" placeholder={NON_PRECISE} value={(draft[f.key] as string | null) ?? ""}
                    onChange={(e) => setDraft({ ...draft, [f.key]: e.target.value })} />
                </label>
              ))}
              <label className="block text-sm">
                <span className="text-xs text-slate-500">Statut</span>
                <select className="input" value={draft.status} onChange={(e) => setDraft({ ...draft, status: e.target.value as MaterialStatus })}>
                  {(Object.keys(STATUS_LABELS) as MaterialStatus[]).map((s) => <option key={s} value={s}>{STATUS_LABELS[s]}</option>)}
                </select>
              </label>
              <label className="block text-sm">
                <span className="text-xs text-slate-500">Mode de conclusion</span>
                <select className="input" value={draft.conclusion_mode} onChange={(e) => setDraft({ ...draft, conclusion_mode: e.target.value as ConclusionMode })}>
                  {(Object.keys(MODE_LABELS) as ConclusionMode[]).map((s) => <option key={s} value={s}>{MODE_LABELS[s]}</option>)}
                </select>
              </label>
              <label className="block text-sm">
                <span className="text-xs text-slate-500">Page source</span>
                <input type="number" min={1} className="input" value={draft.source_page ?? ""}
                  onChange={(e) => setDraft({ ...draft, source_page: e.target.value ? Number(e.target.value) : null })} />
              </label>
            </div>
            <div className="flex justify-end gap-2">
              <button className="btn-secondary" type="button" onClick={() => { setDraft(null); setEditing(null); }}>Annuler</button>
              <button className="btn-primary" type="button" onClick={() => void save()}>Enregistrer</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
