import { useEffect, useMemo, useRef, useState } from 'react';
import { FileDown, FileUp, ImagePlus, Plus, Search, Trash2, X } from 'lucide-react';
import { isSupabaseConfigured } from './lib/supabase.js';
import { extractPdf, newRow } from './utils/pdfParser.js';
import { exportDocx, exportSketchesDocx, justification } from './utils/exportDocx.js';

const STORAGE_KEY = 'gestion-amiante-v1';

/* ---------- Logo ---------- */
function AmianteLogo({ className = 'h-12 w-auto' }) {
  return (
    <svg viewBox="0 0 210 74" className={className} role="img" aria-label="Amiante">
      {/* Bouclier */}
      <path d="M36 4 L64 14 V38 C64 54 50 64 36 70 C22 64 8 54 8 38 V14 Z" fill="#F27D16" />
      {/* Triangle d'alerte */}
      <polygon points="36,19 54,50 18,50" fill="#fff" stroke="#1E293B" strokeWidth="3" strokeLinejoin="round" />
      <text x="36" y="46" textAnchor="middle" fontSize="18" fontWeight="800" fill="#1E293B" fontFamily="Public Sans, sans-serif">A</text>
      {/* Mention */}
      <text x="76" y="30" fontSize="24" fontWeight="800" fill="#1E293B" fontFamily="Public Sans, sans-serif" letterSpacing="1">AMIANTE</text>
      {/* Masque respiratoire */}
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

function Counter({ label, value, accent }) {
  return (
    <div className={`rounded-lg border border-slate-200 bg-white p-4 border-l-4 ${accent}`}>
      <p className="text-sm text-slate-600">{label}</p>
      <p className="mt-1 text-3xl font-bold text-ink">{value}</p>
    </div>
  );
}

function RowEditor({ row, onChange, onDelete }) {
  const set = (k) => (v) => onChange({ ...row, [k]: v });
  const isAsb = row.statut === 'amiante';
  const tone = !isAsb ? 'border-l-slate-400' : row.sansAnalyse ? 'border-l-slate-800' : 'border-l-brand';
  return (
    <div className={`rounded-lg border border-slate-200 border-l-4 bg-white p-4 ${tone}`}>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-6">
        <Field label="N° dossier" value={row.dossier} onChange={set('dossier')} />
        <Field label="Page source" value={row.page} onChange={set('page')} />
        <label className="block text-xs font-medium text-slate-600">
          Statut
          <select className="field mt-1" value={row.statut} onChange={(e) => set('statut')(e.target.value)}>
            <option value="amiante">Amianté</option>
            <option value="non_amiante">Non amianté</option>
          </select>
        </label>
        <Field label="Matériau ou produit" value={row.materiau} onChange={set('materiau')} className="col-span-2" />
        <Field label="Localisation(s)" value={row.localisation} onChange={set('localisation')} className="col-span-2" />
        <Field label="ZPSO" value={row.zpso} onChange={set('zpso')} />
        {isAsb && <Field label="Type de fibre" value={row.fibre} onChange={set('fibre')} />}
        {isAsb && <Field label="Quantité estimée" value={row.quantite} onChange={set('quantite')} />}
        <Field label="N° prélèvement / justification" value={row.prelevement} onChange={set('prelevement')} className="col-span-2" />
        <Field label="Lien vers analyse" value={row.lien} onChange={set('lien')} className="col-span-2" placeholder="https://…" />
        <Field label="N° rapport antérieur" value={row.rapportAnt} onChange={set('rapportAnt')} />
        <Field label="Date rapport antérieur" value={row.dateAnt} onChange={set('dateAnt')} placeholder="JJ/MM/AAAA" />
        <Field label="N° prélèvements antérieur" value={row.prelevAnt} onChange={set('prelevAnt')} />
      </div>

      <div className="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-3">
        <div className="flex flex-wrap items-center gap-4">
          {(
            <>
              <label className="flex items-center gap-2 text-sm font-medium">
                <input
                  type="checkbox"
                  className="h-4 w-4 accent-brand"
                  checked={row.sansAnalyse}
                  onChange={(e) => set('sansAnalyse')(e.target.checked)}
                />
                {isAsb ? 'Amianté sans analyse' : 'Non amianté sans analyse'}
              </label>
              {row.sansAnalyse && (
                <select
                  className="field !w-auto"
                  value={row.sansAnalyseMode}
                  onChange={(e) => set('sansAnalyseMode')(e.target.value)}
                  aria-label="Origine de la présomption"
                >
                  <option value="operateur">Via opérateur (jugement / note)</option>
                  <option value="doc">Via doc. technique</option>
                </select>
              )}
            </>
          )}
          <p className="text-xs text-slate-500">
            Export Word : <span className="font-medium text-ink">{justification(row) || '—'}</span>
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

/* ---------- Application ---------- */
const FILTERS = [
  ['tous', 'Tous'],
  ['amiantes', 'Amiantés'],
  ['sans', 'Sans analyse'],
  ['non', 'Non amiantés'],
];

export default function App() {
  const [dossier, setDossier] = useState('');
  const [rows, setRows] = useState([]);
  const [sketches, setSketches] = useState([]);
  const [tab, setTab] = useState('inventaire');
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState('tous');
  const [zoom, setZoom] = useState(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const pdfInput = useRef(null);
  const imgInput = useRef(null);

  // Chargement / sauvegarde locale (repli quand Supabase n'est pas configuré)
  useEffect(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null');
      if (saved) {
        setDossier(saved.dossier || '');
        setRows(saved.rows || []);
        setSketches(saved.sketches || []);
      }
    } catch {
      /* stockage indisponible */
    }
  }, []);
  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify({ dossier, rows, sketches }));
    } catch {
      /* quota dépassé : les croquis sont trop volumineux pour la sauvegarde locale */
    }
  }, [dossier, rows, sketches]);

  const counts = useMemo(
    () => ({
      amiantes: rows.filter((r) => r.statut === 'amiante').length,
      sans: rows.filter((r) => r.statut === 'amiante' && r.sansAnalyse).length,
      non: rows.filter((r) => r.statut === 'non_amiante').length,
    }),
    [rows]
  );

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return rows.filter((r) => {
      if (filter === 'amiantes' && r.statut !== 'amiante') return false;
      if (filter === 'sans' && !(r.statut === 'amiante' && r.sansAnalyse)) return false;
      if (filter === 'non' && r.statut !== 'non_amiante') return false;
      if (!q) return true;
      return [r.dossier, r.page, r.materiau, r.localisation, r.zpso, r.fibre, r.quantite, r.prelevement, r.lien, justification(r)]
        .join(' ')
        .toLowerCase()
        .includes(q);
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
    for (const file of files) {
      try {
        const res = await extractPdf(file, current, (t) => setMessage(t));
        if (!current && res.dossier) {
          current = res.dossier;
          setDossier(res.dossier);
        }
        setRows((p) => [...p, ...res.rows]);
        setSketches((p) => [...p, ...res.sketches]);
        nRows += res.rows.length;
        nSketches += res.sketches.length;
      } catch (err) {
        console.error(err);
        setMessage(`Lecture impossible : ${file.name}`);
      }
    }
    setBusy(false);
    setMessage((m) => m || `${files.length} PDF analysé(s) : ${nRows} ligne(s) et ${nSketches} croquis extraits.`);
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
          setSketches((p) => [
            ...p,
            { id: crypto.randomUUID(), dossier, page: '', titre: file.name.replace(/\.[^.]+$/, ''), zpso: '', pieces: '', image: canvas.toDataURL('image/jpeg', 0.75), w: canvas.width, h: canvas.height },
          ]);
        };
        img.src = reader.result;
      };
      reader.readAsDataURL(file);
    });
  }

  const addRow = (kind) => setRows((p) => [newRow(dossier, kind), ...p]);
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
            <p className="text-xs text-slate-500">
              {isSupabaseConfigured ? 'Supabase connecté' : 'Mode local : Supabase non configuré'}
            </p>
          </div>
          <label className="ml-auto block text-xs font-medium text-slate-600">
            N° de dossier actif
            <input
              className="field mt-1 w-48 font-semibold"
              value={dossier}
              onChange={(e) => setDossier(e.target.value)}
              placeholder="ex. 24-0587"
            />
          </label>
          <div className="flex gap-2 self-end">
            <input ref={pdfInput} type="file" accept="application/pdf" multiple hidden onChange={onImport} />
            <button type="button" className="btn btn-ghost" disabled={busy} onClick={() => pdfInput.current.click()}>
              <FileUp size={16} /> {busy ? 'Analyse en cours…' : 'Importer PDF'}
            </button>
            <button type="button" className="btn btn-primary" onClick={() => exportDocx(rows, dossier)}>
              <FileDown size={16} /> Exporter Word (.docx)
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-4 py-6">
        {message && (
          <p className="mb-4 rounded-md border border-brand/30 bg-brand-soft px-3 py-2 text-sm" role="status">
            {message}
          </p>
        )}

        <div className="mb-5 flex gap-1 border-b border-slate-200" role="tablist">
          {[
            ['inventaire', 'Inventaire & Matériaux'],
            ['croquis', `Croquis & Plans (${sketches.length})`],
          ].map(([id, label]) => (
            <button
              key={id}
              role="tab"
              aria-selected={tab === id}
              onClick={() => setTab(id)}
              className={`-mb-px border-b-2 px-4 py-2 text-sm font-semibold ${
                tab === id ? 'border-brand text-ink' : 'border-transparent text-slate-500 hover:text-ink'
              }`}
            >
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
                <input
                  className="field !pl-9"
                  placeholder="Rechercher (matériau, localisation, ZPSO, prélèvement…)"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                />
              </div>
              <div className="flex overflow-hidden rounded-md border border-slate-300 bg-white" role="group" aria-label="Filtres">
                {FILTERS.map(([id, label]) => (
                  <button
                    key={id}
                    type="button"
                    aria-pressed={filter === id}
                    onClick={() => setFilter(id)}
                    className={`px-3 py-1.5 text-sm font-medium ${filter === id ? 'bg-ink text-white' : 'hover:bg-slate-100'}`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            <div className="flex flex-wrap gap-2">
              <button type="button" className="btn btn-primary" onClick={() => addRow('labo')}>
                <Plus size={16} /> Amianté (Labo)
              </button>
              <button type="button" className="btn btn-ghost" onClick={() => addRow('sans')}>
                <Plus size={16} /> Amianté Sans Analyse
              </button>
              <button type="button" className="btn btn-ghost" onClick={() => addRow('non')}>
                <Plus size={16} /> Non Amianté
              </button>
            </div>

            <div className="space-y-3">
              {visible.length === 0 && (
                <p className="rounded-lg border border-dashed border-slate-300 bg-white p-8 text-center text-sm text-slate-500">
                  Aucune ligne pour l’instant. Importez un PDF ou ajoutez un matériau avec les boutons ci-dessus.
                </p>
              )}
              {visible.map((r) => (
                <RowEditor key={r.id} row={r} onChange={updateRow} onDelete={() => deleteRow(r.id)} />
              ))}
            </div>
          </section>
        )}

        {tab === 'croquis' && (
          <section className="space-y-5">
            <div className="flex flex-wrap gap-2">
              <input ref={imgInput} type="file" accept="image/*" multiple hidden onChange={onAddImage} />
              <button type="button" className="btn btn-primary" onClick={() => imgInput.current.click()}>
                <ImagePlus size={16} /> Ajouter une image
              </button>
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
                <SketchCard
                  key={s.id}
                  sketch={s}
                  onChange={updateSketch}
                  onDelete={() => deleteSketch(s.id)}
                  onOpen={() => setZoom(s)}
                />
              ))}
            </div>
          </section>
        )}
      </main>

      {zoom && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-ink/80 p-4"
          role="dialog"
          aria-modal="true"
          onClick={() => setZoom(null)}
        >
          <div className="relative max-h-full max-w-5xl overflow-auto rounded-lg bg-white p-3" onClick={(e) => e.stopPropagation()}>
            <button
              type="button"
              className="btn btn-ghost absolute right-3 top-3 !p-1.5"
              onClick={() => setZoom(null)}
              aria-label="Fermer"
            >
              <X size={18} />
            </button>
            <p className="mb-2 pr-10 text-sm font-semibold">
              {zoom.titre} — dossier {zoom.dossier || '—'}, page {zoom.page || '—'}
              {zoom.zpso && `, ZPSO ${zoom.zpso}`}
            </p>
            <img src={zoom.image} alt={zoom.titre} className="max-h-[80vh] w-auto" />
          </div>
        </div>
      )}
    </div>
  );
}
