"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { NON_PRECISE, REPORT_TYPE_LABELS, display, formatDate, roomKey } from "@/lib/labels";
import { BUCKETS } from "@/lib/pipeline";
import { getBrowserSupabase } from "@/lib/supabase/client";
import type { DocumentRow, Room, Sketch } from "@/lib/types";

export function SketchesTab({ buildingId, readOnly }: { buildingId: string; readOnly: boolean }) {
  const supabase = getBrowserSupabase();
  const [sketches, setSketches] = useState<Sketch[]>([]);
  const [rooms, setRooms] = useState<Room[]>([]);
  const [docs, setDocs] = useState<Map<string, DocumentRow>>(new Map());
  const [urls, setUrls] = useState<Record<string, string>>({});
  const [docFilter, setDocFilter] = useState("");
  const [preview, setPreview] = useState<Sketch | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [newRoom, setNewRoom] = useState({ name: "", level: "", marker: "", document_id: "" });

  const load = useCallback(async () => {
    const [{ data: s, error: e1 }, { data: r }, { data: d }] = await Promise.all([
      supabase.from("sketches").select("*").eq("building_id", buildingId).order("page_number"),
      supabase.from("rooms").select("*").eq("building_id", buildingId).order("name"),
      supabase.from("documents").select("*").eq("building_id", buildingId),
    ]);
    if (e1) setError(e1.message);
    const list = (s ?? []) as Sketch[];
    setSketches(list);
    setRooms((r ?? []) as Room[]);
    setDocs(new Map(((d ?? []) as DocumentRow[]).map((x) => [x.id, x])));
    if (list.length > 0) {
      const { data: signed } = await supabase.storage.from(BUCKETS.croquis).createSignedUrls(list.map((x) => x.storage_path), 3600);
      const map: Record<string, string> = {};
      for (const item of signed ?? []) if (item.path && item.signedUrl) map[item.path] = item.signedUrl;
      setUrls(map);
    }
  }, [supabase, buildingId]);

  useEffect(() => { void load(); }, [load]);

  const docLabel = (id: string | null) => {
    const d = id ? docs.get(id) : undefined;
    return d ? `${REPORT_TYPE_LABELS[d.report_type]} · ${display(d.dossier_number)} · ${formatDate(d.report_date)}` : NON_PRECISE;
  };

  const visibleSketches = useMemo(() => sketches.filter((s) => !docFilter || s.document_id === docFilter)
    .sort((a, b) => (docs.get(a.document_id)?.report_date ?? "9999").localeCompare(docs.get(b.document_id)?.report_date ?? "9999") || a.page_number - b.page_number),
  [sketches, docFilter, docs]);
  // Sans filtre, une même pièce citée par plusieurs rapports n'apparaît qu'une fois (« Salle M06 » = « SALLE M6 »).
  // Locaux non visités : listés à part, avec le motif donné par le rapport
  const notVisited = useMemo(() => rooms.filter((r) => r.visited === false && (!docFilter || r.document_id === docFilter)),
    [rooms, docFilter]);
  const visibleRooms = useMemo(() => {
    const visited = rooms.filter((r) => r.visited !== false);
    if (docFilter) return visited.filter((r) => r.document_id === docFilter).map((r) => ({ room: r, others: 0 }));
    const byKey = new Map<string, { room: Room; others: number }>();
    for (const r of visited) {
      const key = roomKey(r.name);
      const seen = byKey.get(key);
      if (seen) seen.others += 1;
      else byKey.set(key, { room: r, others: 0 });
    }
    return [...byKey.values()];
  }, [rooms, docFilter]);

  async function saveCaption(s: Sketch, caption: string) {
    const value = caption.trim() || null;
    if (value === s.caption) return;
    const { error: err } = await supabase.from("sketches").update({ caption: value }).eq("id", s.id);
    if (err) setError(err.message);
    await load();
  }

  async function updateRoom(r: Room, patch: Partial<Room>) {
    const { error: err } = await supabase.from("rooms").update(patch).eq("id", r.id);
    if (err) setError(err.message);
    await load();
  }

  async function deleteRoom(r: Room) {
    const { error: err } = await supabase.from("rooms").delete().eq("id", r.id);
    if (err) setError(err.message);
    await load();
  }

  async function addRoom() {
    if (!newRoom.name.trim()) return;
    const { error: err } = await supabase.from("rooms").insert({
      building_id: buildingId,
      document_id: newRoom.document_id || null,
      name: newRoom.name.trim(),
      level: newRoom.level.trim() || null,
      marker: newRoom.marker.trim() || null,
      source_excerpt: "Saisie manuelle",
    });
    if (err) { setError(err.message); return; }
    setNewRoom({ name: "", level: "", marker: "", document_id: "" });
    await load();
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center gap-2">
        <select className="input max-w-sm" value={docFilter} onChange={(e) => setDocFilter(e.target.value)}>
          <option value="">Tous les rapports</option>
          {Array.from(docs.values()).map((d) => <option key={d.id} value={d.id}>{d.file_name}</option>)}
        </select>
        <div className="ml-auto flex gap-2">
          <a className="btn-secondary" href={`/api/buildings/${buildingId}/croquis?format=xlsx`}>Exporter .xlsx</a>
          <a className="btn-secondary" href={`/api/buildings/${buildingId}/croquis?format=docx`}>Exporter .docx</a>
          <a className="btn-secondary" href={`/api/buildings/${buildingId}/croquis?format=zip`}>Archive des images (.zip)</a>
        </div>
      </div>
      {error && <p className="rounded-md bg-red-50 p-3 text-sm text-red-700">{error}</p>}

      <section>
        <h2 className="mb-2 font-semibold">Croquis et plans ({visibleSketches.length})</h2>
        {visibleSketches.length === 0 ? (
          <p className="text-sm text-slate-500">Aucun croquis isolé. Ils apparaissent à la fin de la passe 3 de chaque PDF.</p>
        ) : (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
            {visibleSketches.map((s) => (
              <figure key={s.id} className="card space-y-2 p-2">
                <button type="button" className="block w-full" onClick={() => setPreview(s)}>
                  {urls[s.storage_path] ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img src={urls[s.storage_path]} alt={s.caption ?? `Page ${s.page_number}`} className="h-48 w-full rounded bg-slate-100 object-contain" />
                  ) : <div className="h-48 w-full rounded bg-slate-100" />}
                </button>
                <figcaption className="space-y-1 text-xs">
                  <p className="truncate font-medium" title={docs.get(s.document_id)?.file_name}>{docs.get(s.document_id)?.file_name}</p>
                  <p className="text-slate-500">{docLabel(s.document_id)} · page {s.page_number}</p>
                  <input className="input text-xs" defaultValue={s.caption ?? ""} placeholder="Légende" disabled={readOnly} onBlur={(e) => void saveCaption(s, e.target.value)} />
                </figcaption>
              </figure>
            ))}
          </div>
        )}
      </section>

      <section>
        <h2 className="mb-2 font-semibold">Pièces visitées et repères ({visibleRooms.length})</h2>
        <p className="mb-2 text-xs text-slate-500">Pièces des lignes de matériaux et de la liste des locaux visités du rapport (« éléments de repérage »).</p>
        {!readOnly && (
          <div className="mb-2 grid gap-2 md:grid-cols-5">
            <input className="input" placeholder="Pièce / local *" value={newRoom.name} onChange={(e) => setNewRoom({ ...newRoom, name: e.target.value })} />
            <input className="input" placeholder="Niveau" value={newRoom.level} onChange={(e) => setNewRoom({ ...newRoom, level: e.target.value })} />
            <input className="input" placeholder="Repère" value={newRoom.marker} onChange={(e) => setNewRoom({ ...newRoom, marker: e.target.value })} />
            <select className="input" value={newRoom.document_id} onChange={(e) => setNewRoom({ ...newRoom, document_id: e.target.value })}>
              <option value="">Rapport (facultatif)</option>
              {Array.from(docs.values()).map((d) => <option key={d.id} value={d.id}>{d.file_name}</option>)}
            </select>
            <button className="btn-secondary" type="button" onClick={() => void addRoom()} disabled={!newRoom.name.trim()}>Ajouter la pièce</button>
          </div>
        )}
        <div className="max-h-[60vh] overflow-auto rounded border border-slate-200">
          <table className="table-base">
            <thead><tr><th>Pièce / local</th><th>Niveau</th><th>Repère</th><th>Rapport</th><th>Page</th><th>Extrait</th><th></th></tr></thead>
            <tbody>
              {visibleRooms.map(({ room: r, others }) => (
                <tr key={r.id}>
                  <td><input className="input" defaultValue={r.name} disabled={readOnly} onBlur={(e) => e.target.value.trim() && e.target.value.trim() !== r.name && void updateRoom(r, { name: e.target.value.trim() })} /></td>
                  <td><input className="input" defaultValue={r.level ?? ""} placeholder={NON_PRECISE} disabled={readOnly} onBlur={(e) => (e.target.value.trim() || null) !== r.level && void updateRoom(r, { level: e.target.value.trim() || null })} /></td>
                  <td><input className="input" defaultValue={r.marker ?? ""} placeholder={NON_PRECISE} disabled={readOnly} onBlur={(e) => (e.target.value.trim() || null) !== r.marker && void updateRoom(r, { marker: e.target.value.trim() || null })} /></td>
                  <td className="text-xs">{docLabel(r.document_id)}{others > 0 && <span className="block text-slate-500">aussi citée dans {others} autre{others > 1 ? "s" : ""} ligne{others > 1 ? "s" : ""}</span>}</td>
                  <td>{r.source_page ?? "—"}</td>
                  <td className="max-w-sm text-xs italic text-slate-500">{r.source_excerpt}</td>
                  <td>{!readOnly && <button className="btn-ghost text-xs text-red-700" type="button" onClick={() => void deleteRoom(r)}>Retirer</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section>
        <h2 className="mb-2 font-semibold">Locaux non visités ({notVisited.length})</h2>
        {notVisited.length === 0 ? (
          <p className="text-sm text-slate-500">Aucun local signalé comme non visité dans les rapports.</p>
        ) : (
          <div className="overflow-auto rounded border border-amber-200">
            <table className="table-base">
              <thead><tr><th>Local</th><th>Motif indiqué</th><th>Rapport</th><th>Page</th></tr></thead>
              <tbody>
                {notVisited.map((r) => (
                  <tr key={r.id}>
                    <td className="font-medium">{r.name}{r.level ? <span className="block text-xs text-slate-500">{r.level}</span> : null}</td>
                    <td className="max-w-md text-xs">{display(r.visit_note)}</td>
                    <td className="text-xs">{docLabel(r.document_id)}</td>
                    <td>{r.source_page ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {preview && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4" role="dialog" aria-modal="true" onClick={() => setPreview(null)}>
          <div className="max-h-full max-w-6xl overflow-auto rounded bg-white p-2" onClick={(e) => e.stopPropagation()}>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={urls[preview.storage_path]} alt={preview.caption ?? ""} className="max-h-[85vh]" />
            <p className="p-2 text-sm">{docs.get(preview.document_id)?.file_name} — page {preview.page_number} — {display(preview.caption)}</p>
            <button className="btn-secondary" type="button" onClick={() => setPreview(null)}>Fermer</button>
          </div>
        </div>
      )}
    </div>
  );
}
