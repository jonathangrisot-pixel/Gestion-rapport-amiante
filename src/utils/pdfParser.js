import * as pdfjsLib from 'pdfjs-dist';
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url';

pdfjsLib.GlobalWorkerOptions.workerSrc = workerUrl;

const CODE_ALL = /\bP\s?\d{1,4}\b/gi;
const CODE_TEST = /\bP\s?\d{1,4}\b/i;
const FIBRE_ALL = /(chrysotile|amosite|crocidolite|actinolite|anthophyllite|tr[ée]molite)/gi;
const FIBRE_TEST = /(chrysotile|amosite|crocidolite|actinolite|anthophyllite|tr[ée]molite)/i;
const NEG_TEST = /(absence d.{0,3}amiante|pas d.{0,3}amiante|aucune fibre|non d[ée]tect[ée]|sans amiante|n.a pas [ée]t[ée] d[ée]tect)/i;
const SKETCH_TEST = /(croquis|plan de rep[ée]rage|plan de masse|zpso|zone de pr[ée]l[èe]vement)/i;
const QTY_TEST = /\d+([.,]\d+)?\s?(m²|m2|ml|m3|u\b|unit[ée]s?)/i;
const ZPSO_TEST = /ZPSO\s*[:n°]*\s*([A-Z0-9][A-Z0-9\-]*)/i;
const ZPSO_ALL = /ZPSO\s*[:n°]*\s*([A-Z0-9][A-Z0-9\-]*)/gi;

export function newRow(dossier = '', kind = 'labo') {
  return {
    id: crypto.randomUUID(),
    dossier,
    page: '',
    statut: kind === 'non' ? 'non_amiante' : 'amiante',
    sansAnalyse: kind === 'sans',
    sansAnalyseMode: 'operateur', // 'operateur' | 'doc'
    materiau: '',
    localisation: '',
    zpso: '',
    fibre: '',
    quantite: '',
    prelevement: '',
    lien: '',
    rapportAnt: '',
    dateAnt: '',
    prelevAnt: '',
  };
}

export function detectDossier(fileName, firstPagesText = '') {
  const base = fileName.replace(/\.pdf$/i, '');
  const fromName = base.match(/[A-Za-z]{0,4}[-_]?\d{4,}(?:[-_/]\d+)*/);
  if (fromName) return fromName[0];
  const fromText = firstPagesText.match(
    /(?:dossier|affaire|r[ée]f[ée]rence|rapport)\s*(?:n[°o]|num[ée]ro)?\s*[:\-]?\s*([A-Z0-9][A-Z0-9\-_/.]{3,})/i
  );
  if (fromText) return fromText[1].replace(/[.]$/, '');
  return base;
}

// Regroupe les éléments de texte en lignes, puis en cellules (selon l'espacement horizontal).
function pageLines(content) {
  const lines = [];
  content.items
    .filter((it) => it.str && it.str.trim())
    .forEach((it) => {
      const y = Math.round(it.transform[5]);
      let line = lines.find((l) => Math.abs(l.y - y) <= 3);
      if (!line) {
        line = { y, items: [] };
        lines.push(line);
      }
      line.items.push({ x: it.transform[4], w: it.width, s: it.str.trim() });
    });
  return lines
    .sort((a, b) => b.y - a.y)
    .map((l) => {
      l.items.sort((a, b) => a.x - b.x);
      const cells = [];
      let prevEnd = null;
      l.items.forEach((it) => {
        if (prevEnd !== null && it.x - prevEnd < 6 && cells.length) cells[cells.length - 1] += ' ' + it.s;
        else cells.push(it.s);
        prevEnd = it.x + it.w;
      });
      return cells;
    });
}

function parseLine(cells, dossier, page) {
  const line = cells.join(' ');
  if (!CODE_TEST.test(line)) return null;
  const codes = [...new Set((line.match(CODE_ALL) || []).map((c) => c.replace(/\s/g, '').toUpperCase()))];
  const fibres = [...new Set((line.match(FIBRE_ALL) || []).map((f) => f.toLowerCase()))];
  const negative = NEG_TEST.test(line);
  let statut = null;
  if (fibres.length && !negative) statut = 'amiante';
  else if (negative) statut = 'non_amiante';
  if (!statut) return null;

  const free = cells.filter(
    (c) => c.length > 2 && !CODE_TEST.test(c) && !FIBRE_TEST.test(c) && !NEG_TEST.test(c) && !QTY_TEST.test(c) && !ZPSO_TEST.test(c)
  );
  const row = newRow(dossier, statut === 'amiante' ? 'labo' : 'non');
  row.page = String(page);
  row.materiau = free[0] || '';
  row.localisation = free[1] || '';
  row.prelevement = codes.join(', ');
  const zp = line.match(ZPSO_TEST);
  if (zp) row.zpso = zp[1];
  if (statut === 'amiante') row.fibre = fibres.map((f) => f.charAt(0).toUpperCase() + f.slice(1)).join(', ');
  const q = cells.find((c) => QTY_TEST.test(c));
  if (q) row.quantite = q.match(QTY_TEST)[0];
  return row;
}

async function renderPage(page, scale = 1.3) {
  const viewport = page.getViewport({ scale });
  const canvas = document.createElement('canvas');
  canvas.width = Math.floor(viewport.width);
  canvas.height = Math.floor(viewport.height);
  await page.render({ canvasContext: canvas.getContext('2d'), viewport }).promise;
  return canvas.toDataURL('image/jpeg', 0.72);
}

/**
 * Analyse un PDF côté client.
 * Retourne { dossier, rows, sketches }.
 */
export async function extractPdf(file, activeDossier = '') {
  const data = new Uint8Array(await file.arrayBuffer());
  const pdf = await pdfjsLib.getDocument({ data }).promise;

  const pages = [];
  for (let n = 1; n <= pdf.numPages; n++) {
    const page = await pdf.getPage(n);
    const content = await page.getTextContent();
    const lines = pageLines(content);
    pages.push({ n, page, lines, text: lines.map((c) => c.join(' ')).join('\n') });
  }

  const firstPagesText = pages.slice(0, 3).map((p) => p.text).join('\n');
  const detected = detectDossier(file.name, firstPagesText);
  const dossier = detected || activeDossier;

  const rows = [];
  const sketches = [];
  for (const p of pages) {
    let found = 0;
    p.lines.forEach((cells) => {
      const r = parseLine(cells, dossier, p.n);
      if (r) {
        rows.push(r);
        found++;
      }
    });
    if (found === 0 && SKETCH_TEST.test(p.text)) {
      const zpso = [...new Set([...p.text.matchAll(ZPSO_ALL)].map((m) => m[1].toUpperCase()))];
      sketches.push({
        id: crypto.randomUUID(),
        dossier,
        page: String(p.n),
        titre: (p.lines[0] || []).join(' ').slice(0, 80) || `Croquis page ${p.n}`,
        zpso: zpso.join(', '),
        image: await renderPage(p.page),
      });
    }
  }
  return { dossier, rows, sketches };
}
