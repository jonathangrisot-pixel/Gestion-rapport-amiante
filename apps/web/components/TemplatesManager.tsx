"use client";

import { useCallback, useEffect, useState } from "react";
import { EXPORT_FIELDS, FIELD_MAP } from "@/lib/export/fields";
import { BUCKETS, templatePath } from "@/lib/pipeline";
import { getBrowserSupabase } from "@/lib/supabase/client";
import type { ExportTemplate, TemplateColumn } from "@/lib/types";

interface Draft {
  id: string | null;
  name: string;
  format: "xlsx" | "docx";
  header_row: number;
  start_row: number;
  columns: TemplateColumn[];
  bookmarkPrefixReport: string;
  bookmarkPrefixAnalysis: string;
  storage_path: string | null;
  file: File | null;
}

const empty = (): Draft => ({
  id: null, name: "", format: "docx", header_row: 1, start_row: 2, columns: [],
  bookmarkPrefixReport: "R_", bookmarkPrefixAnalysis: "A_", storage_path: null, file: null,
});

function nextTarget(format: "xlsx" | "docx", index: number) {
  if (format === "docx") return String(index + 1);
  let n = index + 1, s = "";
  while (n > 0) { const r = (n - 1) % 26; s = String.fromCharCode(65 + r) + s; n = Math.floor((n - 1) / 26); }
  return s;
}

export function TemplatesManager({ userId }: { userId: string }) {
  const supabase = getBrowserSupabase();
  const [templates, setTemplates] = useState<ExportTemplate[]>([]);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    const { data, error: err } = await supabase.from("export_templates").select("*").order("name");
    if (err) setError(err.message);
    setTemplates((data ?? []) as ExportTemplate[]);
  }, [supabase]);

  useEffect(() => { void load(); }, [load]);

  function edit(t: ExportTemplate) {
    setDraft({
      id: t.id, name: t.name, format: t.format, header_row: t.header_row, start_row: t.start_row,
      columns: t.mapping.columns, bookmarkPrefixReport: t.mapping.bookmarkPrefixReport ?? "R_",
      bookmarkPrefixAnalysis: t.mapping.bookmarkPrefixAnalysis ?? "A_", storage_path: t.storage_path, file: null,
    });
  }

  async function save() {
    if (!draft || !draft.name.trim()) return;
    setBusy(true); setError(null);
    const id = draft.id ?? crypto.randomUUID();
    let storagePath = draft.storage_path;
    if (draft.file) {
      const ext = draft.file.name.toLowerCase().endsWith(".xlsx") ? "xlsx" : draft.file.name.toLowerCase().endsWith(".docx") ? "docx" : null;
      if (ext !== draft.format) { setBusy(false); setError(`Le fichier doit être au format .${draft.format}`); return; }
      storagePath = templatePath(userId, id, draft.format);
      const { error: upErr } = await supabase.storage.from(BUCKETS.exports).upload(storagePath, draft.file, { upsert: true, contentType: draft.file.type || undefined });
      if (upErr) { setBusy(false); setError(upErr.message); return; }
    }
    const row = {
      id, owner_id: userId, name: draft.name.trim(), format: draft.format, storage_path: storagePath,
      header_row: draft.header_row, start_row: draft.start_row,
      mapping: { columns: draft.columns, bookmarkPrefixReport: draft.bookmarkPrefixReport, bookmarkPrefixAnalysis: draft.bookmarkPrefixAnalysis },
    };
    const { error: err } = draft.id
      ? await supabase.from("export_templates").update(row).eq("id", id)
      : await supabase.from("export_templates").insert(row);
    setBusy(false);
    if (err) { setError(err.message); return; }
    setDraft(null);
    await load();
  }

  async function remove(t: ExportTemplate) {
    if (!window.confirm(`Supprimer le modèle « ${t.name} » ?`)) return;
    if (t.storage_path) await supabase.storage.from(BUCKETS.exports).remove([t.storage_path]);
    const { error: err } = await supabase.from("export_templates").delete().eq("id", t.id);
    if (err) setError(err.message);
    await load();
  }

  function setColumn(i: number, patch: Partial<TemplateColumn>) {
    if (!draft) return;
    setDraft({ ...draft, columns: draft.columns.map((c, j) => (j === i ? { ...c, ...patch } : c)) });
  }

  return (
    <div className="grid gap-6 lg:grid-cols-[360px_1fr]">
      <section className="card h-fit space-y-2">
        <div className="flex items-center justify-between">
          <h2 className="font-semibold">Mes modèles</h2>
          <button className="btn-primary" type="button" onClick={() => setDraft(empty())}>Nouveau</button>
        </div>
        {templates.length === 0 && <p className="text-sm text-slate-500">Aucun modèle enregistré.</p>}
        <ul className="divide-y divide-slate-100 text-sm">
          {templates.map((t) => (
            <li key={t.id} className="flex items-center justify-between py-2">
              <span>{t.name} <span className="text-xs text-slate-500">.{t.format} · {t.mapping.columns.length} col.</span></span>
              <span>
                <button className="btn-ghost text-xs" type="button" onClick={() => edit(t)}>Modifier</button>
                <button className="btn-ghost text-xs text-red-700" type="button" onClick={() => void remove(t)}>Supprimer</button>
              </span>
            </li>
          ))}
        </ul>
        {error && <p className="text-sm text-red-700">{error}</p>}
      </section>

      {draft && (
        <section className="card space-y-4">
          <h2 className="font-semibold">{draft.id ? "Modifier le modèle" : "Nouveau modèle"}</h2>
          <div className="grid gap-3 md:grid-cols-4">
            <label className="block text-sm md:col-span-2"><span className="text-xs text-slate-500">Nom</span>
              <input className="input" value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} /></label>
            <label className="block text-sm"><span className="text-xs text-slate-500">Format</span>
              <select className="input" value={draft.format} disabled={!!draft.storage_path}
                onChange={(e) => { const f = e.target.value as "xlsx" | "docx"; setDraft({ ...draft, format: f, columns: draft.columns.map((c, i) => ({ ...c, target: nextTarget(f, i) })) }); }}>
                <option value="docx">Word (.docx)</option><option value="xlsx">Excel (.xlsx)</option>
              </select></label>
            <label className="block text-sm"><span className="text-xs text-slate-500">Fichier modèle {draft.storage_path ? "(remplacer)" : "(facultatif)"}</span>
              <input type="file" accept={draft.format === "xlsx" ? ".xlsx" : ".docx"} className="input" onChange={(e) => setDraft({ ...draft, file: e.target.files?.[0] ?? null })} /></label>
            <label className="block text-sm"><span className="text-xs text-slate-500">{draft.format === "xlsx" ? "Ligne d'en-tête" : "Lignes d'en-tête du tableau"}</span>
              <input type="number" min={1} className="input" value={draft.header_row} onChange={(e) => setDraft({ ...draft, header_row: Math.max(1, Number(e.target.value) || 1) })} /></label>
            <label className="block text-sm"><span className="text-xs text-slate-500">Première ligne de données (ligne modèle de style)</span>
              <input type="number" min={1} className="input" value={draft.start_row} onChange={(e) => setDraft({ ...draft, start_row: Math.max(1, Number(e.target.value) || 1) })} /></label>
            <label className="block text-sm"><span className="text-xs text-slate-500">Début du nom des repères Word (rapports)</span>
              <input className="input" value={draft.bookmarkPrefixReport} onChange={(e) => setDraft({ ...draft, bookmarkPrefixReport: e.target.value })} /></label>
            <label className="block text-sm"><span className="text-xs text-slate-500">Début du nom des repères Word (analyses)</span>
              <input className="input" value={draft.bookmarkPrefixAnalysis} onChange={(e) => setDraft({ ...draft, bookmarkPrefixAnalysis: e.target.value })} /></label>
          </div>
          <p className="text-xs text-slate-500">
            {draft.format === "xlsx"
              ? "Excel : chaque champ est écrit dans la colonne indiquée (lettre), à partir de la première ligne de données ; l'en-tête et les colonnes non mappées ne sont jamais modifiés."
              : "Word : le premier tableau du modèle est rempli ; les lignes avant la « première ligne de données » sont conservées, celle-ci sert de modèle de style. Cible = n° de cellule (1 = première colonne)."}
          </p>

          <table className="table-base">
            <thead><tr><th>Colonne ({draft.format === "xlsx" ? "lettre" : "n° de colonne"})</th><th>Champ exporté</th><th>Libellé</th><th></th></tr></thead>
            <tbody>
              {draft.columns.map((c, i) => (
                <tr key={i}>
                  <td><input className="input w-24" value={c.target} onChange={(e) => setColumn(i, { target: e.target.value.toUpperCase() })} /></td>
                  <td><select className="input" value={c.field} onChange={(e) => setColumn(i, { field: e.target.value, header: FIELD_MAP.get(e.target.value)?.label ?? c.header })}>
                    {EXPORT_FIELDS.map((f) => <option key={f.key} value={f.key}>{f.label}</option>)}
                  </select></td>
                  <td><input className="input" value={c.header} onChange={(e) => setColumn(i, { header: e.target.value })} /></td>
                  <td className="whitespace-nowrap">
                    <button className="btn-ghost text-xs" type="button" disabled={i === 0} onClick={() => { const cols = [...draft.columns]; [cols[i - 1], cols[i]] = [cols[i], cols[i - 1]]; setDraft({ ...draft, columns: cols }); }}>↑</button>
                    <button className="btn-ghost text-xs text-red-700" type="button" onClick={() => setDraft({ ...draft, columns: draft.columns.filter((_, j) => j !== i) })}>Retirer</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <button className="btn-secondary" type="button"
            onClick={() => setDraft({ ...draft, columns: [...draft.columns, { field: "material", header: FIELD_MAP.get("material")?.label ?? "", target: nextTarget(draft.format, draft.columns.length) }] })}>
            Ajouter une colonne
          </button>
          <div className="flex justify-end gap-2">
            <button className="btn-secondary" type="button" onClick={() => setDraft(null)}>Annuler</button>
            <button className="btn-primary" type="button" disabled={busy || !draft.name.trim() || draft.columns.length === 0} onClick={() => void save()}>Enregistrer</button>
          </div>
        </section>
      )}
    </div>
  );
}
