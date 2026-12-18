import { useEffect, useMemo, useRef, useState } from 'react';
import { FileDown, FileUp, ImagePlus, Plus, Search, Trash2, X } from 'lucide-react';
import { isSupabaseConfigured } from './lib/supabase.js';
import { extractPdf, newRow } from './utils/pdfParser.js';
import { exportDocx, exportSketchesDocx, justification } from './utils/exportDocx.js';
import { buildPieces, controles, findDoublons } from './utils/audit.js';

const STORAGE_KEY = 'gestion-amiante-v2';
const REPORT_TYPES = ['DTA', 'Avant Travaux', 'Avant Démolition', 'Autre'];

/* ---------- Logo ---------- */
function AmianteLogo({ className = 'h-12 w-auto' }) {
  return (
    <svg viewBox="0 0 210 74" className={className} role="img" aria-label="Amiante">
      <path d="M36 4 L64 14 V38 C64 54 50 64 36 70 C22 64 8 54 8 38 V14 Z" fill="#F27D16" />
      <polygon points="36,19 54,50 18,50" fill="#fff" stroke="#1E293B" strokeWidth="3" strokeLinejoin="round" />
      <text x="36" y="46" textAnchor="middle" fontSize="18" fontWeight="800" fill="#1E293B" fontFamily="Public Sans, sans-serif">A</text>
      <text x="76" y="30" fontSize="24" fontWeight="800" fill="#1E293B" fontFamily="Public Sans, sans-serif" letterSpacing="1">AMIANTE</text>
      <path d="M80 44 Q80 38 90 38 H150 Q160 38 160 44 V54 Q160 68 120 68 Q80 68 80 54 Z" fill="#1E293B" />
      <circle cx="94" cy="54" r="8" fill="#64748B" stroke="#F8FAFC" strokeWidth="2" />
      <circle cx="146" cy="54" r="8" fill="#64748B" stroke="#F8FAFC" strokeWidth="2" />
      <circle cx="94" cy="54" r="3" fill="#F8FAFC" />
      <circle cx="146" cy="54" r="3" fill="#F8FAFC" />
      <circle cx="120" cy="56" r="6" fill="#F27D16" stroke="#F8FAFC" strokeWidth="2" />
    </svg>
  );
}

/* ---------- Petits composants ---------- */
function Field({ label, value, onChange, className = '', ...rest }) {
  return (
    <label className={`block text-xs font-medium text-slate-600 ${className}`}>
      {label}
      <input className="field mt-1" value={value} onChange={(e) => onChange(e.target.value)} {...rest} />
    </label>
  );
}
function Select({ label, value, onChange, children, className = '' }) {
  return (
    <label className={`block text-xs font-medium text-slate-600 ${className}`}>
      {label}
      <select className="field mt-1" value={value} onChange={(e) => onChange(e.target.value)}>
        {children}
      </select>
    </label>
  );
}
function Counter({ label, value, accent }) {
  return (
    <div className={`rounded-lg border border-slate-200 border-l-4 bg-white p-4 ${accent}`}>
      <p className="text-sm text-slate-600">{label}</p>
      <p className="mt-1 text-3xl font-bold text-ink">{value}</p>
    </div>
  );
}
const reportLabel = (r) => `${r.type}${r.organisme ? ' ' + r.organisme : ''} · ${r.ref || 'réf. ?'} · ${r.date || 'date ?'}`;

/* ---------- Ligne d'inventaire ---------- */
function RowEditor({ row, reports, onChange, onDelete }) {
  const set = (k) => (v) => onChange({ ...row, [k]: v });
  const tone = row.statut === 'non_amiante' ? 'border-l-slate-400' : row.statut === 'a_verifier' ? 'border-l-amber-500' : row.mode === 'analyse' ? 'border-l-brand' : 'border-l-slate-800';
  return (
    <div className={`rounded-lg border border-slate-200 border-l-4 bg-white p-4 ${tone} ${row.exclu ? 'opacity-50' : ''}`}>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-6">
        <Field label="N° dossier" value={row.dossier} onChange={set('dossier')} />
        <Field label="Page source" value={row.page} onChange={set('page')} />
        <Select label="Statut" value={row.statut} onChange={set('statut')}>
          <option value="amiante">Amianté</option>
          <option value="non_amiante">Non amianté</option>
          <option value="a_verifier">À vérifier</option>
        </Select>
        <Select label="Mode de conclusion" value={row.mode} onChange={set('mode')} className="col-span-2">
          <option value="analyse">Analyse (laboratoire)</option>
          <option value="operateur">Via opérateur (jugement personnel)</option>
          <option value="doc">Via doc. technique</option>
        </Select>
        <Select label="Périmètre" value={row.perimetre} onChange={set('perimetre')}>
          <option value="dans">Dans le périmètre</option>
          <option value="a_confirmer">À confirmer</option>
        </Select>
        <Field label="Matériau ou produit" value={row.materiau} onChange={set('materiau')} className="col-span-2" />
        <Field label="Localisation(s)" value={row.localisation} onChange={set('localisation')} className="col-span-2" />
        <Field label="ZPSO" value={row.zpso} onChange={set('zpso')} />
        <Field label="Type de fibre" value={row.fibre} onChange={set('fibre')} />
        <Field label="Quantité estimée" value={row.quantite} onChange={set('quantite')} />
        <Field label="N° prélèvement" value={row.prelevement} onChange={set('prelevement')} />
        <Field label="Lien vers analyse" value={row.lien} onChange={set('lien')} className="col-span-2" placeholder="https://… ou n° de bulletin" />
        <Select label="Rapport source" value={row.reportId} onChange={set('reportId')} className="col-span-2">
          <option value="">— non renseigné —</option>
          {reports.map((r) => (
            <option key={r.id} value={r.id}>{reportLabel(r)}</option>
          ))}
        </Select>
        <Field label="N° rapport antérieur (forcer)" value={row.rapportAnt} onChange={set('rapportAnt')} />
        <Field label="Date rapport antérieur (forcer)" value={row.dateAnt} onChange={set('dateAnt')} placeholder="JJ/MM/AAAA" />
        <Field label="N° prélèvements antérieur" value={row.prelevAnt} onChange={set('prelevAnt')} />
        <Field label="Note" value={row.note} onChange={set('note')} className="col-span-2" />
      </div>
      <div className="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-3">
        <div className="flex flex-wrap items-center gap-4 text-sm">
          <label className="flex items-center gap-2 font-medium">
            <input type="checkbox" className="h-4 w-4 accent-brand" checked={row.prior} onChange={(e) => set('prior')(e.target.checked)} />
            Issu d’un rapport antérieur
          </label>
          <label className="flex items-center gap-2 font-medium">
            <input type="checkbox" className="h-4 w-4 accent-brand" checked={row.exclu} onChange={(e) => set('exclu')(e.target.checked)} />
            Exclure de l’export
          </label>
          <p className="text-xs text-slate-500">
            Export : <span className="font-medium text-ink">{justification(row)}</span>
          </p>
        </div>
        <button type="button" className="btn btn-ghost !px-2.5 !py-1.5 text-slate-600" onClick={onDelete}>
          <Trash2 size={15} /> Supprimer
        </button>
      </div>
    </div>
  );
}

function SketchCard({ sketch, onChange, onDelete, onOpen }) {
  const set = (k) => (v) => onChange({ ...sketch, [k]: v });
  return (
    <div className="overflow-hidden rounded-lg border border-slate-200 bg-white">
      <button type="button" className="block w-full bg-slate-100" onClick={onOpen} aria-label="Agrandir le croquis">
        <img src={sketch.image} alt={sketch.titre} className="h-56 w-full object-contain" />
      </button>
      <div className="grid grid-cols-2 gap-3 p-3">
        <Field label="N° dossier" value={sketch.dossier} onChange={set('dossier')} />
        <Field label="Page source" value={sketch.page} onChange={set('page')} />
        <Field label="Titre" value={sketch.titre} onChange={set('titre')} className="col-span-2" />
        <Field label="ZPSO associées" value={sketch.zpso} onChange={set('zpso')} className="col-span-2" placeholder="ex. Z1, Z2" />
        <Field label="Pièces repérées" value={sketch.pieces || ''} onChange={set('pieces')} className="col-span-2" placeholder="ex. CUISINE, CLASSE (×9)" />
        <button type="button" className="btn btn-ghost col-span-2 justify-center text-slate-600" onClick={onDelete}>
          <Trash2 size={15} /> Supprimer
        </button>
      </div>
    </div>
  );
}

/* ---------- Onglet Pièces ---------- */
function PiecesTab({ rows, sketches }) {
  const pieces = useMemo(() => buildPieces(rows, sketches), [rows, sketches]);
  if (!pieces.length) return <p className="rounded-lg border border-dashed border-slate-300 bg-white p-8 text-center text-sm text-slate-500">Aucune pièce pour l’instant.</p>;
  return (
    <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
      <table className="w-full text-left text-sm">
        <thead className="bg-ink text-xs uppercase text-white">
          <tr>
            {['Pièce / local (appellation source)', 'Lignes', 'Croquis', 'Pages', 'Alerte'].map((h) => (
              <th key={h} className="px-3 py-2 font-semibold">{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {pieces.map((p) => (
            <tr key={p.key} className="border-t border-slate-100 align-top">
              <td className="px-3 py-2 font-medium">{p.variantes.join(' / ')}</td>
              <td className="px-3 py-2">{p.lignes}</td>
              <td className="px-3 py-2">{p.croquis}</td>
              <td className="px-3 py-2">{p.pages.join(', ') || '—'}</td>
              <td className="px-3 py-2 text-brand-dark">{p.alerte || ''}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="border-t border-slate-100 px-3 py-2 text-xs text-slate-500">
        Les appellations ne sont jamais fusionnées automatiquement : corrigez-les dans l’inventaire si l’équivalence est certaine.
      </p>
    </div>
  );
}

/* ---------- Onglet Contrôles ---------- */
function ControlsTab({ rows, setRows, reports, setReports, sketches, notes, setNotes }) {
  const groups = useMemo(() => findDoublons(rows), [rows]);
  const points = useMemo(() => controles(rows, reports, sketches), [rows, reports, sketches]);
  const excluded = rows.filter((r) => r.exclu);
  const patch = (ids, p) => setRows((prev) => prev.map((r) => (ids.includes(r.id) ? { ...r, ...p } : r)));
  const setReport = (id, k, v) => setReports((p) => p.map((r) => (r.id === id ? { ...r, [k]: v } : r)));
  const keepOnly = (g, id) => {
    patch(g.rows.filter((r) => r.id !== id).map((r) => r.id), { exclu: true });
    patch([id], { doublon: 'ok' });
  };
  return (
    <section className="space-y-8">
      <div>
        <h2 className="mb-2 text-base font-bold">Rapports sources</h2>
        <div className="space-y-2">
          {reports.length === 0 && <p className="text-sm text-slate-500">Aucun rapport : importez un PDF.</p>}
          {reports.map((r) => (
            <div key={r.id} className="grid grid-cols-2 gap-3 rounded-lg border border-slate-200 bg-white p-3 md:grid-cols-5">
              <Select label="Type" value={r.type} onChange={(v) => setReport(r.id, 'type', v)}>
                {REPORT_TYPES.map((t) => <option key={t}>{t}</option>)}
              </Select>
              <Field label="N° / référence" value={r.ref} onChange={(v) => setReport(r.id, 'ref', v)} className="md:col-span-2" placeholder="ex. 215BO/06/JLC/VA/2566" />
              <Field label="Date (JJ/MM/AAAA)" value={r.date} onChange={(v) => setReport(r.id, 'date', v)} />
              <Field label="Organisme" value={r.organisme} onChange={(v) => setReport(r.id, 'organisme', v)} />
              <p className="col-span-full text-xs text-slate-500">
                {r.courant ? 'Rapport courant' : 'Rapport antérieur (alimente les colonnes « rapport antérieur » de l’export)'} · {r.fichier}
              </p>
            </div>
          ))}
        </div>
      </div>

      <div>
        <h2 className="mb-2 text-base font-bold">Doublons détectés - action requise</h2>
        {groups.length === 0 && <p className="text-sm text-slate-500">Aucun doublon détecté.</p>}
        <div className="space-y-3">
          {groups.map((g) => (
            <div key={g.id} className={`rounded-lg border bg-white p-3 ${g.decided ? 'border-slate-200' : 'border-brand'}`}>
              <p className="mb-2 text-sm font-semibold">
                {g.kind === 'conflit' ? 'Conflit possible (amianté / non amianté)' : 'Doublon possible'} · {g.decided ? 'tranché' : 'à trancher'}
              </p>
              <ul className="space-y-1 text-sm">
                {g.rows.map((r) => (
                  <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 rounded bg-slate-50 px-2 py-1.5">
                    <span>
                      <b>{r.materiau || '—'}</b> · {r.localisation || '—'} · {r.statut === 'amiante' ? 'Amianté' : r.statut === 'non_amiante' ? 'Non amianté' : 'À vérifier'} · p. {r.page || '—'}
                      {r.doublon && <em className="ml-2 text-xs text-slate-500">({r.doublon === 'plan' ? 'à vérifier sur plan' : 'conservée'})</em>}
                    </span>
                    <button type="button" className="btn btn-ghost !px-2 !py-1 text-xs" onClick={() => keepOnly(g, r.id)}>
                      Conserver seulement celle-ci
                    </button>
                  </li>
                ))}
              </ul>
              <div className="mt-2 flex flex-wrap gap-2">
                <button type="button" className="btn btn-ghost !py-1 text-xs" onClick={() => patch(g.rows.map((r) => r.id), { doublon: 'ok' })}>Conserver toutes les lignes</button>
                <button type="button" className="btn btn-ghost !py-1 text-xs" onClick={() => patch(g.rows.map((r) => r.id), { doublon: 'plan' })}>Vérifier sur plan</button>
                {g.decided && <button type="button" className="btn btn-ghost !py-1 text-xs" onClick={() => patch(g.rows.map((r) => r.id), { doublon: '' })}>Rouvrir</button>}
              </div>
            </div>
          ))}
        </div>
        {excluded.length > 0 && (
          <div className="mt-3 rounded-lg border border-dashed border-slate-300 bg-white p-3 text-sm">
            <p className="mb-1 font-semibold">Lignes exclues de l’export</p>
            {excluded.map((r) => (
              <div key={r.id} className="flex items-center justify-between gap-2 py-0.5">
                <span>{r.materiau || '—'} · {r.localisation || '—'} · p. {r.page || '—'}</span>
                <button type="button" className="btn btn-ghost !px-2 !py-1 text-xs" onClick={() => patch([r.id], { exclu: false, doublon: '' })}>Restaurer</button>
              </div>
            ))}
          </div>
        )}
      </div>

      <div>
        <h2 className="mb-2 text-base font-bold">Points à contrôler avant export final</h2>
        {points.length === 0 ? (
          <p className="text-sm text-slate-500">Aucun point bloquant détecté.</p>
        ) : (
          <ul className="space-y-1 text-sm">
            {points.map((p, i) => (
              <li key={i} className="rounded border border-slate-200 bg-white px-3 py-1.5"><b>{p.count}</b> {p.text}</li>
            ))}
          </ul>
        )}
      </div>

      <label className="block text-sm font-bold">
        Notes d’audit (libres, enregistrées dans ce navigateur)
        <textarea className="field mt-2 min-h-[120px] font-normal" value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="Incohérences constatées, décisions prises, points à vérifier sur plan…" />
      </label>
    </section>
  );
}

/* ---------- Application ---------- */
const FILTERS = [['tous', 'Tous'], ['amiantes', 'Amiantés'], ['sans', 'Sans analyse'], ['non', 'Non amiantés']];

export default function App() {
  const [dossier, setDossier] = useState('');
  const [rows, setRows] = useState([]);
  const [sketches, setSketches] = useState([]);
  const [reports, setReports] = useState([]);
  const [notes, setNotes] = useState('');
  const [tab, setTab] = useState('inventaire');
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState('tous');
  const [zoom, setZoom] = useState(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const pdfInput = useRef(null);
  const imgInput = useRef(null);

  useEffect(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null');
      if (saved) {
        setDossier(saved.dossier || '');
        setRows(saved.rows || []);
        setSketches(saved.sketches || []);
        setReports(saved.reports || []);
        setNotes(saved.notes || '');
      }
    } catch { /* stockage indisponible */ }
  }, []);
  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify({ dossier, rows, sketches, reports, notes }));
    } catch { /* quota dépassé */ }
  }, [dossier, rows, sketches, reports, notes]);

  const counts = useMemo(() => ({
    amiantes: rows.filter((r) => r.statut === 'amiante').length,
    sans: rows.filter((r) => r.statut === 'amiante' && r.mode !== 'analyse').length,
    non: rows.filter((r) => r.statut === 'non_amiante').length,
  }), [rows]);
  const nbControles = useMemo(() => controles(rows, reports, sketches).length, [rows, reports, sketches]);

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return rows.filter((r) => {
      if (filter === 'amiantes' && r.statut !== 'amiante') return false;
      if (filter === 'sans' && !(r.statut === 'amiante' && r.mode !== 'analyse')) return false;
      if (filter === 'non' && r.statut !== 'non_amiante') return false;
      if (!q) return true;
      return [r.dossier, r.page, r.materiau, r.localisation, r.zpso, r.fibre, r.quantite, r.prelevement, r.lien, r.note, justification(r)].join(' ').toLowerCase().includes(q);
    });
  }, [rows, query, filter]);

  async function onImport(e) {
    const files = [...e.target.files];
    e.target.value = '';
    if (!files.length) return;
    setBusy(true);
    setMessage('');
    let current = dossier;
    let nRows = 0;
    let nSketches = 0;
    let failed = '';
    for (const file of files) {
      try {
        const res = await extractPdf(file, current, (t) => setMessage(t));
        if (!current && res.dossier) {
          current = res.dossier;
          setDossier(res.dossier);
        }
        setRows((p) => [...p, ...res.rows]);
        setSketches((p) => [...p, ...res.sketches]);
        setReports((p) => [...p, ...res.reports]);
        nRows += res.rows.length;
        nSketches += res.sketches.length;
      } catch (err) {
        console.error(err);
        failed = `Lecture impossible : ${file.name}`;
      }
    }
    setBusy(false);
    setMessage(failed || `${files.length} PDF analysé(s) : ${nRows} ligne(s), ${nSketches} croquis. Relisez les lignes et l’onglet Contrôles avant export.`);
  }

  function onAddImage(e) {
    const files = [...e.target.files];
    e.target.value = '';
    files.forEach((file) => {
      const reader = new FileReader();
      reader.onload = () => {
        const img = new Image();
        img.onload = () => {
          const k = Math.min(1, 1600 / img.width);
          const canvas = document.createElement('canvas');
          canvas.width = Math.round(img.width * k);
          canvas.height = Math.round(img.height * k);
          const ctx = canvas.getContext('2d');
          ctx.fillStyle = '#fff';
          ctx.fillRect(0, 0, canvas.width, canvas.height);
          ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
          setSketches((p) => [...p, { id: crypto.randomUUID(), dossier, page: '', titre: file.name.replace(/\.[^.]+$/, ''), zpso: '', pieces: '', image: canvas.toDataURL('image/jpeg', 0.75), w: canvas.width, h: canvas.height }]);
        };
        img.src = reader.result;
      };
      reader.readAsDataURL(file);
    });
  }

  function onExport() {
    const pending = findDoublons(rows).filter((g) => !g.decided).length;
    const unsure = rows.filter((r) => !r.exclu && r.statut === 'a_verifier').length;
    const warn = [pending && `${pending} groupe(s) de doublons non tranché(s)`, unsure && `${unsure} ligne(s) « À vérifier » ignorée(s)`].filter(Boolean);
    if (warn.length && !window.confirm(`${warn.join(' ; ')}.\n\nExporter quand même ?`)) return;
    exportDocx(rows, reports, dossier);
  }

  const addRow = (kind) => setRows((p) => [{ ...newRow(dossier, kind), reportId: reports.find((r) => r.courant)?.id || '' }, ...p]);
  const updateRow = (r) => setRows((p) => p.map((x) => (x.id === r.id ? r : x)));
  const deleteRow = (id) => setRows((p) => p.filter((x) => x.id !== id));
  const updateSketch = (s) => setSketches((p) => p.map((x) => (x.id === s.id ? s : x)));
  const deleteSketch = (id) => setSketches((p) => p.filter((x) => x.id !== id));

  return (
    <div className="min-h-screen">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-x-6 gap-y-3 px-4 py-3">
          <AmianteLogo />
          <div className="min-w-[14rem]">
            <h1 className="text-lg font-bold">Gestion Amiante — Avant Travaux</h1>
            <p className="text-xs text-slate-500">{isSupabaseConfigured ? 'Supabase connecté' : 'Mode local : Supabase non configuré'}</p>
          </div>
          <label className="ml-auto block text-xs font-medium text-slate-600">
            N° de dossier actif
            <input className="field mt-1 w-48 font-semibold" value={dossier} onChange={(e) => setDossier(e.target.value)} placeholder="ex. A3-WM-16166800" />
          </label>
          <div className="flex gap-2 self-end">
            <input ref={pdfInput} type="file" accept="application/pdf" multiple hidden onChange={onImport} />
            <button type="button" className="btn btn-ghost" disabled={busy} onClick={() => pdfInput.current.click()}>
              <FileUp size={16} /> {busy ? 'Analyse en cours…' : 'Importer PDF'}
            </button>
            <button type="button" className="btn btn-primary" onClick={onExport}>
              <FileDown size={16} /> Exporter Word (.docx)
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-4 py-6">
        {message && <p className="mb-4 rounded-md border border-brand/30 bg-brand-soft px-3 py-2 text-sm" role="status">{message}</p>}

        <div className="mb-5 flex flex-wrap gap-1 border-b border-slate-200" role="tablist">
          {[
            ['inventaire', 'Inventaire & Matériaux'],
            ['croquis', `Croquis & Plans (${sketches.length})`],
            ['pieces', 'Pièces'],
            ['controles', `Contrôles${nbControles ? ` (${nbControles})` : ''}`],
          ].map(([id, label]) => (
            <button key={id} role="tab" aria-selected={tab === id} onClick={() => setTab(id)}
              className={`-mb-px border-b-2 px-4 py-2 text-sm font-semibold ${tab === id ? 'border-brand text-ink' : 'border-transparent text-slate-500 hover:text-ink'}`}>
              {label}
            </button>
          ))}
        </div>

        {tab === 'inventaire' && (
          <section className="space-y-5">
            <div className="grid gap-3 md:grid-cols-3">
              <Counter label="Matériaux Amiantés (Tab. 16)" value={counts.amiantes} accent="border-l-brand" />
              <Counter label="Amiantés Sans Analyse (À prélever)" value={counts.sans} accent="border-l-slate-800" />
              <Counter label="Non Amiantés (Tab. 17)" value={counts.non} accent="border-l-slate-400" />
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <div className="relative min-w-[16rem] flex-1">
                <Search size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                <input className="field !pl-9" placeholder="Rechercher (matériau, localisation, ZPSO, prélèvement…)" value={query} onChange={(e) => setQuery(e.target.value)} />
              </div>
              <div className="flex overflow-hidden rounded-md border border-slate-300 bg-white" role="group" aria-label="Filtres">
                {FILTERS.map(([id, label]) => (
                  <button key={id} type="button" aria-pressed={filter === id} onClick={() => setFilter(id)}
                    className={`px-3 py-1.5 text-sm font-medium ${filter === id ? 'bg-ink text-white' : 'hover:bg-slate-100'}`}>
                    {label}
                  </button>
                ))}
              </div>
            </div>
            <div className="flex flex-wrap gap-2">
              <button type="button" className="btn btn-primary" onClick={() => addRow('labo')}><Plus size={16} /> Amianté (Labo)</button>
              <button type="button" className="btn btn-ghost" onClick={() => addRow('sans')}><Plus size={16} /> Amianté Sans Analyse</button>
              <button type="button" className="btn btn-ghost" onClick={() => addRow('non')}><Plus size={16} /> Non Amianté</button>
            </div>
            <div className="space-y-3">
              {visible.length === 0 && (
                <p className="rounded-lg border border-dashed border-slate-300 bg-white p-8 text-center text-sm text-slate-500">
                  Aucune ligne pour l’instant. Importez un PDF ou ajoutez un matériau avec les boutons ci-dessus.
                </p>
              )}
              {visible.map((r) => (
                <RowEditor key={r.id} row={r} reports={reports} onChange={updateRow} onDelete={() => deleteRow(r.id)} />
              ))}
            </div>
          </section>
        )}

        {tab === 'croquis' && (
          <section className="space-y-5">
            <div className="flex flex-wrap gap-2">
              <input ref={imgInput} type="file" accept="image/*" multiple hidden onChange={onAddImage} />
              <button type="button" className="btn btn-primary" onClick={() => imgInput.current.click()}><ImagePlus size={16} /> Ajouter une image</button>
              <button type="button" className="btn btn-ghost" disabled={!sketches.length} onClick={() => exportSketchesDocx(sketches, dossier)}>
                <FileDown size={16} /> Exporter croquis + pièces (.docx)
              </button>
            </div>
            {sketches.length === 0 && (
              <p className="rounded-lg border border-dashed border-slate-300 bg-white p-8 text-center text-sm text-slate-500">
                Aucun croquis. Les plans de repérage et ZPSO détectés dans vos PDF apparaîtront ici.
              </p>
            )}
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {sketches.map((s) => (
                <SketchCard key={s.id} sketch={s} onChange={updateSketch} onDelete={() => deleteSketch(s.id)} onOpen={() => setZoom(s)} />
              ))}
            </div>
          </section>
        )}

        {tab === 'pieces' && <PiecesTab rows={rows} sketches={sketches} />}
        {tab === 'controles' && <ControlsTab rows={rows} setRows={setRows} reports={reports} setReports={setReports} sketches={sketches} notes={notes} setNotes={setNotes} />}
      </main>

      {zoom && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-ink/80 p-4" role="dialog" aria-modal="true" onClick={() => setZoom(null)}>
          <div className="relative max-h-full max-w-5xl overflow-auto rounded-lg bg-white p-3" onClick={(e) => e.stopPropagation()}>
            <button type="button" className="btn btn-ghost absolute right-3 top-3 !p-1.5" onClick={() => setZoom(null)} aria-label="Fermer"><X size={18} /></button>
            <p className="mb-2 pr-10 text-sm font-semibold">
              {zoom.titre} — dossier {zoom.dossier || '—'}, page {zoom.page || '—'}{zoom.zpso && `, ZPSO ${zoom.zpso}`}
            </p>
            <img src={zoom.image} alt={zoom.titre} className="max-h-[80vh] w-auto" />
          </div>
        </div>
      )}
    </div>
  );
}
