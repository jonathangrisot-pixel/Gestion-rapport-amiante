"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { FIELD_LABELS, MODE_LABELS, NON_PRECISE, REPORT_TYPE_LABELS, STATUS_LABELS, display, formatDate } from "@/lib/labels";
import { PageViewer, type PageTarget } from "@/components/PageViewer";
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

/** Champs dont le doute n'empêche pas d'utiliser la ligne (le type de matériau est indicatif). */
const MINOR_FIELDS = new Set(["material_type"]);
/** Champs tranchés par un bulletin d'analyse rattaché. */
const BULLETIN_FIELDS = new Set(["sample_ref", "lab_ref", "status", "conclusion_mode", "fiber_type"]);

function bulletinPage(m: Material): number | null {
  const match = /^Bulletin.*?p\.\s*(\d+)/i.exec(m.justification_ref ?? "");
  return match ? Number(match[1]) : null;
}

/** Page du rapport (photo, document) qui prouve qu'un matériau est postérieur à 1997, si trouvée. */
function proofPage(m: Material): number | null {
  const match = /^Preuve post[ée]rieur 1997 p\.\s*(\d+)/i.exec(m.justification_ref ?? "");
  return match ? Number(match[1]) : null;
}

/** Doutes réels restant sur la ligne, une fois écartés les champs mineurs et ceux confirmés par bulletin. */
function realDoubts(m: Material): string[] {
  const confirmed = bulletinPage(m) !== null;
  return m.uncertain_fields.filter((f) => {
    if (MINOR_FIELDS.has(f)) return false;
    if (confirmed && BULLETIN_FIELDS.has(f)) return false;
    if (f === "fiber_type" && m.status !== "AMIANTE") return false;
    // Un jugement personnel ou un document n'a pas de prélèvement : ce n'est pas un doute.
    if ((f === "sample_ref" || f === "lab_ref") && m.conclusion_mode !== "ANALYSE") return false;
    // Un seul des deux numéros suffit à retrouver l'échantillon.
    if (f === "sample_ref" && m.lab_ref) return false;
    if (f === "lab_ref" && m.sample_ref) return false;
    // Pas de nom de pièce mais une localisation (ex. façades) : la ligne reste identifiable.
    if (f === "room" && m.location) return false;
    return true;
  });
}

function needsCheck(m: Material): boolean {
  return m.is_active && (m.status === "A_VERIFIER" || realDoubts(m).length > 0);
}


export function MaterialsTable({ buildingId, readOnly }: { buildingId: string; readOnly: boolean }) {
  const supabase = getBrowserSupabase();
  const [materials, setMaterials] = useState<Material[]>([]);
  const [documents, setDocuments] = useState<DocumentRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [view, setView] = useState<"check" | "all" | null>(null);
  const [status, setStatus] = useState<"" | MaterialStatus>("");
  const [mode, setMode] = useState<"" | ConclusionMode>("");
  const [doc, setDoc] = useState("");
  const [query, setQuery] = useState("");
  const [showInactive, setShowInactive] = useState(false);
  const [showFilters, setShowFilters] = useState(false);
  const [editing, setEditing] = useState<Material | null>(null);
  const [draft, setDraft] = useState<Editable | null>(null);
  const [creatingFor, setCreatingFor] = useState<string>("");
  const [viewer, setViewer] = useState<PageTarget | null>(null);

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
    setView((v) => v ?? (all.some(needsCheck) ? "check" : "all"));
    setLoading(false);
  }, [supabase, buildingId]);

  useEffect(() => { void load(); }, [load]);

  const docMap = useMemo(() => new Map(documents.map((d) => [d.id, d])), [documents]);

  const toCheck = useMemo(() => materials.filter(needsCheck), [materials]);

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase();
    const base = view === "check" ? toCheck : materials;
    return base
      .filter((m) => (showInactive && view !== "check" ? true : m.is_active))
      .filter((m) => !status || m.status === status)
      .filter((m) => !mode || m.conclusion_mode === mode)
      .filter((m) => !doc || m.document_id === doc)
      .filter((m) =>
        !q ||
        [m.material, m.room, m.location, m.sample_ref, m.lab_ref, m.justification, m.dossier_number]
          .some((v) => v?.toLowerCase().includes(q)),
      )
      .sort((a, b) => {
        const da = a.report_date ?? "9999", db = b.report_date ?? "9999";
        if (da !== db) return da < db ? -1 : 1;
        if (a.document_id !== b.document_id) return a.document_id < b.document_id ? -1 : 1;
        return (a.source_page ?? 0) - (b.source_page ?? 0);
      });
  }, [materials, toCheck, view, status, mode, doc, query, showInactive]);

  const counts = useMemo(() => {
    const active = materials.filter((m) => m.is_active);
    return {
      total: active.length,
      AMIANTE: active.filter((m) => m.status === "AMIANTE").length,
      NON_AMIANTE: active.filter((m) => m.status === "NON_AMIANTE").length,
      bulletin: active.filter((m) => bulletinPage(m) !== null).length,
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

  async function markChecked(m: Material) {
    const { error: err } = await supabase.from("materials").update({ uncertain_fields: [] }).eq("id", m.id);
    if (err) { setError(err.message); return; }
    setMaterials((list) => list.map((x) => (x.id === m.id ? { ...x, uncertain_fields: [] } : x)));
  }

  async function toggleActive(m: Material) {
    const { error: err } = await supabase.from("materials").update({ is_active: !m.is_active }).eq("id", m.id);
    if (err) setError(err.message);
    await load();
  }

  function openPage(m: Material, page?: number | null) {
    const d = docMap.get(m.document_id);
    if (!d) { setError("Rapport source introuvable"); return; }
    setViewer({
      storagePath: d.storage_path,
      fileName: d.file_name,
      title: [m.material, m.room].filter(Boolean).join(" — ") || NON_PRECISE,
      page: page ?? m.source_page ?? 1,
      excerpt: m.source_excerpt,
      bulletinPage: bulletinPage(m),
      proofPage: proofPage(m),
    });
  }

  const tab = (active: boolean) =>
    `rounded-md px-3 py-1.5 text-sm font-medium ${active ? "bg-brand-700 text-white" : "bg-slate-100 text-slate-700 hover:bg-slate-200"}`;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className={tab(view === "check")} onClick={() => setView("check")}>
          À contrôler ({toCheck.length})
        </button>
        <button type="button" className={tab(view === "all")} onClick={() => setView("all")}>
          Tous les matériaux ({counts.total})
        </button>
        <span className="ml-auto flex flex-wrap gap-2 text-xs">
          <span className={`rounded px-2 py-1 ${STATUS_STYLE.AMIANTE}`}>{counts.AMIANTE} amianté(s)</span>
          <span className={`rounded px-2 py-1 ${STATUS_STYLE.NON_AMIANTE}`}>{counts.NON_AMIANTE} non amianté(s)</span>
          <span className="rounded bg-sky-50 px-2 py-1 text-sky-800">{counts.bulletin} confirmé(s) par bulletin</span>
        </span>
      </div>

      {view === "check" && (
        <p className="rounded-md bg-amber-50 p-3 text-sm text-amber-900">
          {toCheck.length === 0
            ? "Rien à contrôler : chaque matériau a un résultat lu clairement."
            : "Ces lignes ont un doute réel (résultat, pièce ou numéro). Cliquez sur « Voir la page » pour afficher uniquement la page du rapport, puis « C'est bon » ou « Corriger »."}
        </p>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <input className="input max-w-md flex-1" placeholder="Rechercher (matériau, pièce, n° de prélèvement…)" value={query} onChange={(e) => setQuery(e.target.value)} />
        <button type="button" className="btn-ghost text-sm" onClick={() => setShowFilters((v) => !v)}>
          {showFilters ? "Masquer les filtres" : "Plus de filtres"}
        </button>
      </div>

      {showFilters && (
        <div className="grid gap-2 md:grid-cols-4">
          <select className="input" value={status} onChange={(e) => setStatus(e.target.value as MaterialStatus | "")}>
            <option value="">Tous résultats</option>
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
          <label className="flex items-center gap-1 text-xs">
            <input type="checkbox" checked={showInactive} onChange={(e) => setShowInactive(e.target.checked)} /> Afficher les lignes écartées ou regroupées
          </label>
        </div>
      )}

      {!readOnly && documents.length > 0 && showFilters && (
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
                <th>Résultat</th><th>Matériau et pièce</th><th>Prélèvement</th><th>Preuve</th><th>Rapport</th><th></th>
              </tr>
            </thead>
            <tbody>
              {rows.map((m) => {
                const d = docMap.get(m.document_id);
                const doubts = realDoubts(m);
                const bp = bulletinPage(m);
                const pp = proofPage(m);
                const flagged = needsCheck(m);
                return (
                  <tr key={m.id} className={`${m.is_active ? "" : "opacity-50"} ${flagged ? "border-l-4 border-l-amber-400" : ""}`}>
                    <td className="whitespace-nowrap">
                      <span className={`rounded px-1.5 py-0.5 text-xs font-medium ${STATUS_STYLE[m.status]}`}>{STATUS_LABELS[m.status]}</span>
                      {m.status === "AMIANTE" && m.fiber_type && <span className="mt-1 block text-xs text-slate-500">{m.fiber_type}</span>}
                    </td>
                    <td className="max-w-sm">
                      <span className={`font-medium ${m.material === NON_PRECISE ? "text-amber-700" : ""}`}>{m.material}</span>
                      <span className="block text-xs text-slate-600">{display([m.room, m.location].filter(Boolean).join(" — "))}</span>
                      {flagged && (
                        <span className="mt-1 block text-xs font-medium text-amber-700">
                          À contrôler : {m.status === "A_VERIFIER" && !doubts.includes("status") ? ["résultat", ...doubts.map((f) => FIELD_LABELS[f] ?? f)].join(", ") : doubts.map((f) => FIELD_LABELS[f] ?? f).join(", ")}
                        </span>
                      )}
                      {!m.is_active && <span className="block text-xs text-slate-500">{m.merged_into ? "Regroupé avec une autre ligne (même prélèvement)" : "Écarté"}</span>}
                    </td>
                    <td className="whitespace-nowrap text-sm">
                      {m.sample_ref || m.lab_ref ? <span className="font-mono">{m.sample_ref ?? m.lab_ref}</span> : <span className="text-xs text-slate-400">—</span>}
                      {m.sample_ref && m.lab_ref && <span className="block text-xs text-slate-500">Labo {m.lab_ref}</span>}
                    </td>
                    <td className="max-w-xs text-xs">
                      {bp !== null ? (
                        <button type="button" className="rounded bg-emerald-50 px-1.5 py-0.5 font-medium text-emerald-800 hover:underline" onClick={() => openPage(m, bp)}>
                          ✓ Bulletin p. {bp}
                        </button>
                      ) : m.conclusion_mode === "POSTERIEUR_1997" ? (
                        <span>
                          Postérieur à 1997
                          {pp !== null ? (
                            <button type="button" className="ml-1 rounded bg-emerald-50 px-1.5 py-0.5 font-medium text-emerald-800 hover:underline" onClick={() => openPage(m, pp)}>
                              ✓ Preuve p. {pp}
                            </button>
                          ) : (
                            <span className="block text-slate-500">Preuve (photo, document) non fournie dans le rapport</span>
                          )}
                        </span>
                      ) : m.conclusion_mode === "ANALYSE" ? (
                        <span>Tableau du rapport</span>
                      ) : (
                        <span>{MODE_LABELS[m.conclusion_mode]}{m.justification ? ` — ${m.justification}` : ""}</span>
                      )}
                    </td>
                    <td className="max-w-[14rem] text-xs" title={d?.file_name}>
                      <span className="font-medium">{d ? REPORT_TYPE_LABELS[d.report_type] : NON_PRECISE}</span>
                      {" "}{formatDate(m.report_date ?? d?.report_date)}
                      <span className="block text-slate-500">Dossier {display(m.dossier_number ?? d?.dossier_number)}</span>
                    </td>
                    <td className="whitespace-nowrap text-right">
                      <button className="btn-secondary text-xs" type="button" title="Afficher seulement la page du rapport" onClick={() => openPage(m)}>
                        👁 Voir la page {m.source_page ?? "?"}
                      </button>
                      {bp !== null && bp !== m.source_page && (
                        <button className="btn-secondary ml-1 text-xs" type="button" title="Afficher le bulletin d'analyse du laboratoire" onClick={() => openPage(m, bp)}>
                          🧪 Voir l&apos;analyse p. {bp}
                        </button>
                      )}
                      {!readOnly && flagged && m.status !== "A_VERIFIER" && (
                        <button className="btn-ghost text-xs text-emerald-700" type="button" onClick={() => void markChecked(m)}>C&apos;est bon</button>
                      )}
                      {!readOnly && <button className="btn-ghost text-xs" type="button" onClick={() => openEditor(m)}>Corriger</button>}
                      {!readOnly && <button className="btn-ghost text-xs" type="button" onClick={() => void toggleActive(m)}>{m.is_active ? "Écarter" : "Réactiver"}</button>}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {rows.length === 0 && <p className="p-6 text-center text-sm text-slate-500">{view === "check" ? "Rien à contrôler." : "Aucun matériau."}</p>}
        </div>
      )}

      {viewer && <PageViewer target={viewer} onClose={() => setViewer(null)} />}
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
