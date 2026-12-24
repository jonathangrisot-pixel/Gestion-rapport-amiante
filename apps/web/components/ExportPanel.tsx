"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { collectLinks, type UnlinkedRow } from "@/lib/export/anchors";
import { DEFAULT_COLUMNS, FIELD_MAP, buildItems, type ExportItem } from "@/lib/export/fields";
import { buildWordHtml } from "@/lib/export/html";
import { readDocxImages } from "@/lib/docxImageOcr";
import { STATUS_LABELS, formatDateTime } from "@/lib/labels";
import { BUCKETS, PIPELINE_PASSES, pdfPath, pipelineBatchSize } from "@/lib/pipeline";
import { getBrowserSupabase } from "@/lib/supabase/client";
import type {
  DocumentRow,
  ExportRow,
  ExportTemplate,
  Material,
  MaterialStatus,
  PdfLinkRequest,
  TemplateColumn,
} from "@/lib/types";

const ANCHOR_FIELDS = [
  { key: "sample_ref", label: "N° prélèvement (sinon désignation)" },
  { key: "lab_ref", label: "N° analyse / labo (sinon désignation)" },
  { key: "material", label: "Désignation du matériau (25 premiers caractères)" },
  { key: "index", label: "N° de ligne" },
];

function anchorFor(item: ExportItem, field: string): string {
  const m = item.material;
  if (field === "index") return String(item.index);
  if (field === "sample_ref" && m.sample_ref) return m.sample_ref;
  if (field === "lab_ref" && m.lab_ref) return m.lab_ref;
  return m.material.slice(0, 25).trim();
}

const LINK_STATUS: Record<string, string> = { pending: "En attente", running: "En cours", done: "Terminé", failed: "Échec" };

export function ExportPanel({ buildingId, buildingName, readOnly }: { buildingId: string; buildingName: string; readOnly: boolean }) {
  const supabase = getBrowserSupabase();
  const [templates, setTemplates] = useState<ExportTemplate[]>([]);
  const [materials, setMaterials] = useState<Material[]>([]);
  const [documents, setDocuments] = useState<DocumentRow[]>([]);
  const [exportsList, setExportsList] = useState<ExportRow[]>([]);
  const [linkRequests, setLinkRequests] = useState<PdfLinkRequest[]>([]);
  const [templateId, setTemplateId] = useState("");
  const [format, setFormat] = useState<"xlsx" | "docx">("docx");
  const [statuses, setStatuses] = useState<MaterialStatus[]>([]);
  const [withLinks, setWithLinks] = useState(true);
  const [withHeader, setWithHeader] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [unlinked, setUnlinked] = useState<UnlinkedRow[]>([]);
  const [pdfFile, setPdfFile] = useState<File | null>(null);
  // Dernière page avant les bulletins du labo : remplie par l'appli (modifiable)
  const [minPage, setMinPage] = useState<number | null>(null);
  const [anchorField, setAnchorField] = useState("sample_ref");
  const [eyeText, setEyeText] = useState("");
  const isWord = !!pdfFile && /\.docx$/i.test(pdfFile.name);

  const load = useCallback(async () => {
    const all: Material[] = [];
    for (let from = 0; ; from += 1000) {
      const { data } = await supabase.from("materials").select("*").eq("building_id", buildingId).eq("is_active", true).order("id").range(from, from + 999);
      all.push(...((data ?? []) as Material[]));
      if (!data || data.length < 1000) break;
    }
    const [{ data: t }, { data: d }, { data: e }, { data: l }] = await Promise.all([
      supabase.from("export_templates").select("*").order("name"),
      supabase.from("documents").select("*").eq("building_id", buildingId),
      supabase.from("exports").select("*").eq("building_id", buildingId).order("created_at", { ascending: false }).limit(30),
      supabase.from("pdf_link_requests").select("*").eq("building_id", buildingId).order("created_at", { ascending: false }).limit(10),
    ]);
    setMaterials(all);
    setTemplates((t ?? []) as ExportTemplate[]);
    setDocuments((d ?? []) as DocumentRow[]);
    setExportsList((e ?? []) as ExportRow[]);
    setLinkRequests((l ?? []) as PdfLinkRequest[]);
  }, [supabase, buildingId]);

  useEffect(() => { void load(); }, [load]);

  const pendingLinks = linkRequests.some((r) => r.status === "pending" || r.status === "running");
  useEffect(() => {
    if (!pendingLinks) return;
    const t = setInterval(() => void load(), 4000);
    return () => clearInterval(t);
  }, [pendingLinks, load]);

  const template = templates.find((t) => t.id === templateId) ?? null;
  const columns: TemplateColumn[] = useMemo(() => {
    if (template && template.mapping.columns.length > 0) return template.mapping.columns;
    return DEFAULT_COLUMNS.map((field, i) => ({
      field,
      header: FIELD_MAP.get(field)?.label ?? field,
      target: format === "xlsx" ? String.fromCharCode(65 + i) : String(i + 1),
    }));
  }, [template, format]);

  const items = useMemo(() => {
    const filtered = statuses.length ? materials.filter((m) => statuses.includes(m.status)) : materials;
    return buildItems(filtered, documents);
  }, [materials, documents, statuses]);

  const bookmarks = useMemo(() => {
    const { targets } = collectLinks(items, template?.mapping.bookmarkPrefixReport, template?.mapping.bookmarkPrefixAnalysis);
    const map = new Map<string, string>();
    for (const t of targets.values()) map.set(t.bookmark, `${t.kind === "rapport" ? "Rapport n°" : "Analyse"} ${t.ref}`);
    return Array.from(map.entries()).sort();
  }, [items, template]);

  function toggleStatus(s: MaterialStatus) {
    setStatuses((prev) => (prev.includes(s) ? prev.filter((x) => x !== s) : [...prev, s]));
  }

  async function runExport() {
    setBusy(true); setError(null); setMessage(null);
    const res = await fetch(`/api/buildings/${buildingId}/export`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ format, templateId: templateId || null, withLinks, statuses }),
    });
    setBusy(false);
    if (!res.ok) {
      const body = (await res.json().catch(() => ({}))) as { error?: string };
      setError(body.error ?? `Erreur ${res.status}`);
      return;
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `Reprise amiante - ${buildingName}.${format}`;
    a.click();
    URL.revokeObjectURL(url);
    setMessage(`${res.headers.get("x-rows")} ligne(s) exportée(s). Lignes sans lien « petit œil » : ${res.headers.get("x-unlinked") ?? 0}.`);
    await load();
  }

  async function copyForWord() {
    setError(null);
    const { html, text, unlinked: missing } = buildWordHtml(items, {
      columns, withHeader, withLinks,
      prefixReport: template?.mapping.bookmarkPrefixReport,
      prefixAnalysis: template?.mapping.bookmarkPrefixAnalysis,
    });
    try {
      await navigator.clipboard.write([
        new ClipboardItem({
          "text/html": new Blob([html], { type: "text/html" }),
          "text/plain": new Blob([text], { type: "text/plain" }),
        }),
      ]);
      setUnlinked(missing);
      setMessage(`Tableau copié (${items.length} ligne(s)). Collez-le dans Word avec Ctrl+V.${withLinks ? ` ${missing.length} ligne(s) sans lien.` : ""}`);
    } catch (e) {
      setError(`Copie impossible (autorisez le presse-papiers) : ${e instanceof Error ? e.message : String(e)}`);
    }
  }

  // Première page de bulletin connue dans le rapport importé, moins 1 ; corrigée si besoin dans la case
  const autoLastTablePage = useMemo(() => {
    const pages = items.map((it) => /^Bulletin d'analyse p\.\s*(\d+)/.exec(it.material.justification_ref ?? ""))
      .filter((m): m is RegExpExecArray => !!m).map((m) => Number(m[1]));
    return pages.length ? Math.max(1, Math.min(...pages) - 1) : 1;
  }, [items]);
  const lastTablePage = minPage ?? autoLastTablePage;
  // Sans matériaux lus (ou sans bulletin relié), l'outil n'a aucune cible : on le dit avant l'envoi
  const linkReady: "ok" | "empty" | "no_bulletin" = materials.length === 0 ? "empty"
    : materials.some((m) => /^Bulletin d'analyse p\./.test(m.justification_ref ?? "")) ? "ok" : "no_bulletin";

  /** Sans rien d'importé : l'appli lit d'abord ce PDF (comme un import), puis pose les liens quand la lecture est finie. */
  async function readThenLink() {
    if (!pdfFile) return;
    setBusy(true); setError(null); setMessage(null);
    try {
      const buf = await pdfFile.arrayBuffer();
      const digest = await crypto.subtle.digest("SHA-256", buf);
      const hash = Array.from(new Uint8Array(digest)).map((b) => b.toString(16).padStart(2, "0")).join("");
      // Même fichier déjà lu dans ce bâtiment : on ne le relit pas
      let documentId = documents.find((d) => d.sha256 === hash && !d.duplicate_of)?.id ?? null;
      if (!documentId) {
        documentId = crypto.randomUUID();
        const docPath = pdfPath(buildingId, documentId);
        const { error: upErr } = await supabase.storage.from(BUCKETS.pdfs).upload(docPath, pdfFile, { contentType: "application/pdf" });
        if (upErr) throw new Error(upErr.message);
        const { error: insErr } = await supabase.from("documents").insert({
          id: documentId, building_id: buildingId, file_name: pdfFile.name, storage_path: docPath, file_size: pdfFile.size, sha256: hash,
        });
        if (insErr) { await supabase.storage.from(BUCKETS.pdfs).remove([docPath]); throw new Error(insErr.message); }
        const { error: rpcErr } = await supabase.rpc("enqueue_document_pipeline", {
          p_document_id: documentId, p_passes: [...PIPELINE_PASSES], p_batch_size: pipelineBatchSize(),
        });
        if (rpcErr) throw new Error(rpcErr.message);
      }
      const path = `${buildingId}/source-${crypto.randomUUID()}.pdf`;
      const { error: upErr2 } = await supabase.storage.from(BUCKETS.exports).upload(path, pdfFile, { contentType: "application/pdf" });
      if (upErr2) throw new Error(upErr2.message);
      const { error: reqErr } = await supabase.from("pdf_link_requests").insert({
        // Valeur saisie à la main respectée ; sinon (1) l'appli la calcule après la lecture
        building_id: buildingId, source_path: path, min_page: minPage ?? 1,
        rows: { eye_text: eyeText.trim() || null, file_name: pdfFile.name, wait_document_id: documentId, rows: [] },
      });
      if (reqErr) throw new Error(reqErr.message);
      setMessage("L'appli lit votre PDF (quelques minutes, gardez l'appli ouverte), puis pose les liens toute seule. Suivi ci-dessous.");
      setPdfFile(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
      await load();
    }
  }

  async function requestPdfLinks() {
    if (!pdfFile) return;
    setBusy(true); setError(null); setMessage(null);
    const path = `${buildingId}/source-${crypto.randomUUID()}.pdf`;
    const { error: upErr } = await supabase.storage.from(BUCKETS.exports).upload(path, pdfFile, { contentType: "application/pdf" });
    if (upErr) { setBusy(false); setError(upErr.message); return; }
    const rows = items.map((item) => {
      // Page du bulletin trouvée par l'appli dans le rapport importé (« Bulletin d'analyse p. 121 … »)
      const ref = item.material.justification_ref ?? "";
      const page = /^Bulletin d'analyse p\.\s*(\d+)/.exec(ref);
      const unsure = page && /ou page suivante/.test(ref);
      const zpso = /ZPSO #(\d+)/.exec(item.material.source_excerpt ?? "");
      return {
        index: item.index,
        label: `Ligne ${item.index} — ${item.material.sample_ref ? item.material.sample_ref + " — " : ""}${item.material.material}`.slice(0, 160),
        anchor: anchorFor(item, anchorField),
        report_ref: item.material.dossier_number ?? item.document?.dossier_number ?? null,
        analysis_ref: item.material.lab_ref ?? item.material.sample_ref ?? null,
        document_id: item.material.document_id,
        target_page: page && !unsure ? Number(page[1]) : null,
        target_note: unsure ? `page du bulletin incertaine (p. ${page![1]} ou la suivante) : lien à poser à la main` : null,
        zpso: zpso ? Number(zpso[1]) : null,
      };
    });
    const { error: insErr } = await supabase.from("pdf_link_requests").insert({
      building_id: buildingId, source_path: path, min_page: lastTablePage,
      rows: { eye_text: eyeText.trim() || null, file_name: pdfFile.name, rows },
    });
    setBusy(false);
    if (insErr) { await supabase.storage.from(BUCKETS.exports).remove([path]); setError(insErr.message); return; }
    setMessage("PDF envoyé : l'appli pose les liens, suivi ci-dessous (environ une minute).");
    setPdfFile(null);
    await load();
  }

  /** Word déposé : l'appli lit les bulletins (images) ici, puis rend le même Word avec les liens. */
  async function requestWordLinks() {
    if (!pdfFile) return;
    const file = pdfFile;
    setBusy(true); setError(null);
    try {
      setMessage("Lecture des bulletins du Word… gardez cette page ouverte.");
      const ocr = await readDocxImages(file, (done, total) =>
        setMessage(`Lecture des bulletins du Word : image ${done} sur ${total}… gardez cette page ouverte.`));
      const path = `${buildingId}/source-${crypto.randomUUID()}.docx`;
      const { error: upErr } = await supabase.storage.from(BUCKETS.exports).upload(path, file, {
        contentType: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
      });
      if (upErr) throw new Error(upErr.message);
      const { error: insErr } = await supabase.from("pdf_link_requests").insert({
        building_id: buildingId, source_path: path, min_page: 1,
        rows: { kind: "docx", file_name: file.name, ocr, rows: [] },
      });
      if (insErr) { await supabase.storage.from(BUCKETS.exports).remove([path]); throw new Error(insErr.message); }
      setMessage("Bulletins lus. L'appli pose les liens dans votre Word (environ une minute), suivi ci-dessous.");
      setPdfFile(null);
    } catch (e) {
      setMessage(null);
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
      await load();
    }
  }

  async function download(path: string, sourceName?: string | null) {
    // Même nom que le fichier déposé (PDF ou Word), avec « _liensanalyse » ajouté
    const ext = /\.docx$/i.test(path) ? "docx" : "pdf";
    const name = sourceName ? `${sourceName.replace(/\.(pdf|docx)$/i, "")}_liensanalyse.${ext}` : true;
    const { data, error: err } = await supabase.storage.from(BUCKETS.exports).createSignedUrl(path, 600, { download: name });
    if (err || !data) { setError(err?.message ?? "Lien indisponible"); return; }
    window.location.href = data.signedUrl;
  }

  return (
    <div className="space-y-6">
      <section className="card space-y-3">
        <h2 className="font-semibold">Export sur mon modèle</h2>
        <div className="grid gap-3 md:grid-cols-4">
          <label className="block text-sm md:col-span-2">
            <span className="text-xs text-slate-500">Modèle</span>
            <select className="input" value={templateId} onChange={(e) => {
              setTemplateId(e.target.value);
              const t = templates.find((x) => x.id === e.target.value);
              if (t) setFormat(t.format);
            }}>
              <option value="">Sans modèle (colonnes par défaut)</option>
              {templates.map((t) => <option key={t.id} value={t.id}>{t.name} (.{t.format})</option>)}
            </select>
            <Link href="/modeles" className="text-xs text-brand-700 hover:underline">Gérer mes modèles et le mapping des colonnes</Link>
          </label>
          <label className="block text-sm">
            <span className="text-xs text-slate-500">Format</span>
            <select className="input" value={format} disabled={!!template} onChange={(e) => setFormat(e.target.value as "xlsx" | "docx")}>
              <option value="docx">Word (.docx)</option>
              <option value="xlsx">Excel (.xlsx)</option>
            </select>
          </label>
          <div className="text-sm">
            <span className="text-xs text-slate-500">Statuts exportés</span>
            {(Object.keys(STATUS_LABELS) as MaterialStatus[]).map((s) => (
              <label key={s} className="block"><input type="checkbox" checked={statuses.length === 0 || statuses.includes(s)} onChange={() => toggleStatus(s)} /> {STATUS_LABELS[s]}</label>
            ))}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-4 text-sm">
          <label><input type="checkbox" checked={withLinks} onChange={(e) => setWithLinks(e.target.checked)} /> Liens « œil » vers les repères du document Word (page du rapport si son n° est connu, sinon page de l'analyse)</label>
          <label><input type="checkbox" checked={withHeader} onChange={(e) => setWithHeader(e.target.checked)} /> Inclure l&apos;en-tête dans la copie</label>
        </div>
        <p className="text-xs text-slate-500">
          Colonnes : {columns.map((c) => `${c.target} = ${c.header || FIELD_MAP.get(c.field)?.label}`).join(" · ")} — {items.length} ligne(s)
        </p>
        <div className="flex flex-wrap gap-2">
          <button className="btn-primary" type="button" onClick={() => void copyForWord()} disabled={items.length === 0}>Copier le tableau pour Word</button>
          <button className="btn-secondary" type="button" onClick={() => void runExport()} disabled={busy || readOnly || items.length === 0}>
            {busy ? "Génération…" : `Télécharger le .${format}`}
          </button>
        </div>
        {message && <p className="rounded-md bg-emerald-50 p-2 text-sm text-emerald-800">{message}</p>}
        {error && <p className="rounded-md bg-red-50 p-2 text-sm text-red-700">{error}</p>}
        {unlinked.length > 0 && (
          <details className="text-sm" open>
            <summary className="cursor-pointer font-medium text-amber-700">Lignes non liées ({unlinked.length})</summary>
            <ul className="mt-1 list-disc pl-5 text-xs">{unlinked.map((u) => <li key={u.index}>{u.label} — {u.reason}</li>)}</ul>
          </details>
        )}
        {withLinks && bookmarks.length > 0 && (
          <details className="text-sm">
            <summary className="cursor-pointer">Repères à créer dans votre document Word ({bookmarks.length})</summary>
            <p className="mt-1 text-xs text-slate-500">Dans Word, créez ces repères (menu Insertion › Signet) sur la page de chaque rapport ou analyse : les yeux renverront dessus.</p>
            <ul className="mt-1 grid gap-0.5 text-xs md:grid-cols-2">{bookmarks.map(([b, label]) => <li key={b}><code>{b}</code> → {label}</li>)}</ul>
          </details>
        )}
      </section>

      <section className="card space-y-3">
        <h2 className="font-semibold">Liens « œil » vers les analyses dans le dossier final (PDF ou Word)</h2>
        <p className="text-xs text-slate-500">
          Déposez votre dossier final complet (tableaux et bulletins), en PDF ou en Word. Pour chaque ligne du tableau, l&apos;appli pose le lien sur l&apos;œil et le fait pointer
          vers le bulletin d&apos;analyse. Vous récupérez le même format : un PDF pour un PDF, un Word pour un Word. Les lignes qu&apos;elle ne peut pas relier sans doute sont listées, pour les faire à la main.
        </p>
        <div className="grid gap-3 md:grid-cols-4">
          <input type="file" accept="application/pdf,.docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document" className="input md:col-span-2" onChange={(e) => setPdfFile(e.target.files?.[0] ?? null)} />
          <label className="block text-sm"><span className="text-xs text-slate-500">Dernière page avant les bulletins du labo</span>
            <input type="number" min={1} className="input" value={lastTablePage} onChange={(e) => setMinPage(Math.max(1, Number(e.target.value) || 1))} />
            <span className="text-xs text-slate-400">{minPage === null ? "Remplie par l'appli : corrigez-la si besoin." : "Valeur saisie à la main."}</span>
          </label>
          <label className="block text-sm"><span className="text-xs text-slate-500">Retrouver la ligne du tableau par (si le PDF n&apos;a pas de colonne ZPSO)</span>
            <select className="input" value={anchorField} onChange={(e) => setAnchorField(e.target.value)}>
              {ANCHOR_FIELDS.map((a) => <option key={a.key} value={a.key}>{a.label}</option>)}
            </select>
          </label>
          <label className="block text-sm md:col-span-2"><span className="text-xs text-slate-500">Symbole de l&apos;œil s&apos;il est écrit en texte (facultatif, ex. « 👁 »). Inutile si l&apos;œil est une image Word.</span>
            <input className="input" value={eyeText} onChange={(e) => setEyeText(e.target.value)} />
          </label>
        </div>
        {isWord && (
          <p className="rounded-md bg-sky-50 p-2 text-sm text-sky-800">
            Word : l&apos;appli lit d&apos;abord les bulletins (images) sur votre ordinateur, quelques minutes, gardez la page ouverte.
            Les cases ci-dessus ne servent pas pour un Word.
          </p>
        )}
        {!isWord && linkReady !== "ok" && (
          <p className="rounded-md bg-sky-50 p-2 text-sm text-sky-800">
            Rien n&apos;est encore lu dans ce bâtiment : l&apos;appli va d&apos;abord lire votre PDF (quelques minutes, gardez l&apos;appli ouverte),
            puis poser les liens toute seule. Les matériaux lus apparaîtront aussi dans le bâtiment.
          </p>
        )}
        <button className="btn-primary" type="button" disabled={!pdfFile || busy || readOnly}
          onClick={() => void (isWord ? requestWordLinks() : linkReady === "ok" ? requestPdfLinks() : readThenLink())}>
          {isWord ? "Poser les liens dans ce Word" : linkReady === "ok" ? "Générer le PDF avec liens" : "Lire ce PDF puis poser les liens"}
        </button>
        {linkRequests.length > 0 && (
          <table className="table-base">
            <thead><tr><th>Demande</th><th>État</th><th>Résultat</th><th></th></tr></thead>
            <tbody>
              {linkRequests.map((r) => (
                <tr key={r.id}>
                  <td className="text-xs">{formatDateTime(r.created_at)} · {(r.rows as { kind?: string } | null)?.kind === "docx" ? "Word" : r.result && typeof (r.result as { min_page_used?: number }).min_page_used === "number"
                    ? `bulletins après la p. ${(r.result as { min_page_used: number }).min_page_used}`
                    : r.min_page <= 1 && (r.rows as { wait_document_id?: string } | null)?.wait_document_id
                      ? "page des bulletins calculée par l'appli" : `bulletins après la p. ${r.min_page}`}</td>
                  <td className="text-xs">{r.status === "pending" && (r.rows as { wait_document_id?: string } | null)?.wait_document_id ? "Lecture du PDF en cours…" : LINK_STATUS[r.status] ?? r.status}{r.last_error ? ` — ${r.last_error.replace(/^\w+Error: /, "")}` : ""}</td>
                  <td className="text-xs">
                    {r.result ? `${r.result.linked ?? 0} lien(s)` : "—"}
                    {r.result?.unlinked && r.result.unlinked.length > 0 && (
                      <details><summary className="cursor-pointer text-amber-700">{r.result.unlinked.length} ligne(s) non liée(s)</summary>
                        <ul className="list-disc pl-4">{r.result.unlinked.map((u) => <li key={u.index}>{u.label} — {u.reason}</li>)}</ul>
                      </details>
                    )}
                  </td>
                  <td>{r.result_path && <button className="btn-ghost text-xs" type="button" onClick={() => void download(r.result_path as string, (r.rows as { file_name?: string } | null)?.file_name)}>Télécharger</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <section className="card">
        <h2 className="mb-2 font-semibold">Exports archivés</h2>
        {exportsList.length === 0 ? <p className="text-sm text-slate-500">Aucun export.</p> : (
          <table className="table-base">
            <thead><tr><th>Date</th><th>Format</th><th>Lignes non liées</th><th></th></tr></thead>
            <tbody>
              {exportsList.map((e) => (
                <tr key={e.id}>
                  <td>{formatDateTime(e.created_at)}</td>
                  <td>.{e.format}</td>
                  <td className="text-xs">{e.unlinked_rows.length}</td>
                  <td><button className="btn-ghost text-xs" type="button" onClick={() => void download(e.storage_path)}>Télécharger</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </div>
  );
}
