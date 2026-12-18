// Analyse côté client des rapports de repérage (modèle Apave) et des DTA joints.
// La partie « analyse » est pure (testable hors navigateur) ; pdf.js et l'OCR sont chargés à la demande.

export function newRow(dossier = '', kind = 'labo') {
  return {
    id: crypto.randomUUID(),
    dossier,
    page: '',
    statut: kind === 'non' ? 'non_amiante' : 'amiante', // 'amiante' | 'non_amiante' | 'a_verifier'
    mode: kind === 'sans' ? 'operateur' : 'analyse', // 'analyse' | 'operateur' | 'doc'
    materiau: '',
    localisation: '',
    zpso: '',
    fibre: '',
    quantite: '',
    prelevement: '',
    lien: '',
    reportId: '',
    prior: false, // la ligne vient d'un rapport antérieur
    perimetre: 'dans', // 'dans' | 'a_confirmer'
    rapportAnt: '',
    dateAnt: '',
    prelevAnt: '',
    doublon: '', // '' | 'ok' | 'plan'
    exclu: false,
    note: '',
  };
}

const HEAD_Y = 735; // bandeau d'en-tête de page
const FOOT_Y = 70; // pied de page
const clean = (s) => s.replace(/(\S) - (\S)/g, '$1-$2').replace(/\s+/g, ' ').trim();
const FIBRE_ALL = /(chrysotile|amosite|crocidolite|actinolite|anthophyllite|tr[ée]molite)/gi;
const HEADER_VOCAB = /^(LOCALISATION|BATIMENT\(S\),?|ETAGE\(S\),?|LOCAUX|OU|ZONES|PRESENTANT|DES|SIMILITUDES|D.OUVRAGE|MATERIAUX|ET|PRODUITS|CRITERES|AYANT|PERMIS|DE|CONCLURE)(\s|$)/;

/** Convertit le contenu texte d'une page pdf.js en segments {x,y,w,h,text} (mots voisins fusionnés). */
export function buildSegments(content) {
  const items = content.items
    .filter((i) => i.str && i.str.trim())
    .map((i) => ({ x: i.transform[4], y: Math.round(i.transform[5]), w: i.width, h: i.height || 9, s: i.str.trim() }))
    .sort((a, b) => b.y - a.y || a.x - b.x);
  const groups = [];
  for (const it of items) {
    const g = groups.find((l) => Math.abs(l.y - it.y) <= 2);
    if (g) g.items.push(it);
    else groups.push({ y: it.y, items: [it] });
  }
  const segs = [];
  for (const g of groups) {
    g.items.sort((a, b) => a.x - b.x);
    let cur = null;
    for (const it of g.items) {
      if (cur && it.x - (cur.x + cur.w) < 8) {
        cur.text += ' ' + it.s;
        cur.w = it.x + it.w - cur.x;
      } else {
        if (cur) segs.push(cur);
        cur = { x: it.x, y: it.y, w: it.w, h: it.h, text: it.s };
      }
    }
    if (cur) segs.push(cur);
  }
  segs.forEach((s) => (s.text = clean(s.text)));
  return segs.sort((a, b) => b.y - a.y || a.x - b.x);
}

function toLines(segs) {
  const lines = [];
  for (const s of segs) {
    const l = lines.find((x) => Math.abs(x.y - s.y) <= 3);
    if (l) l.cells.push(s);
    else lines.push({ y: s.y, cells: [s] });
  }
  return lines.map((l) => ({ y: l.y, cells: l.cells.sort((a, b) => a.x - b.x).map((c) => c.text) }));
}

function critInfo(t) {
  const m = t.match(/R[ée]f\.?\s*(?:PV)?\s*:?\s*([A-Z]{1,2}\s?\d{1,4}(?:\s*(?:,|;|et|\/)\s*[A-Z]{1,2}\s?\d{1,4})*)/i);
  const code = m ? m[1].replace(/\s*(,|;|et|\/)\s*/gi, ', ').replace(/([A-Za-z])\s(\d)/g, '$1$2').toUpperCase() : '';
  let mode = 'analyse';
  if (/jugement|op[ée]rateur|d[ée]cision/i.test(t)) mode = 'operateur';
  else if (/document|\bdta\b|dossier technique|information|donneur/i.test(t)) mode = 'doc';
  else if (!code && !/analyse|pr[ée]l[èe]vement/i.test(t)) mode = 'operateur';
  return { code, mode };
}

function makeRow(dossier, page, statut, materiau, localisation, { code = '', mode = 'analyse', fibre = '' } = {}) {
  const r = newRow(dossier, statut === 'amiante' ? 'labo' : 'non');
  r.page = String(page);
  r.materiau = materiau;
  r.localisation = localisation;
  r.fibre = fibre;
  r.prelevement = code;
  r.mode = mode;
  return r;
}

/** Tableaux « a) / b) Matériaux et produits (ne) contenant (pas d')amiante » de la synthèse du repérage. */
function parseSynthese(segs, ctx, dossier, page, out) {
  let state = ctx.open ? 'body' : 'out';
  let body = [];
  const flush = () => {
    if (!body.length) return;
    const c = ctx.centers;
    const col = (s) => {
      const m = s.x + s.w / 2;
      return c.reduce((b, v, i) => (Math.abs(v - m) < Math.abs(c[b] - m) ? i : b), 0);
    };
    const rows = [];
    let prev = null;
    for (const s of body) {
      if (!prev || prev.y - s.y > 1.4 * (s.h || 9)) rows.push([]);
      rows[rows.length - 1].push(s);
      prev = s;
    }
    for (const r of rows) {
      const cols = [[], [], []];
      r.forEach((s) => cols[Math.min(col(s), 2)].push(s));
      const txt = (a) => clean(a.sort((p, q) => q.y - p.y).map((s) => s.text).join(' '));
      const [loc, mat, crit] = [txt(cols[0]), txt(cols[1]), txt(cols[2])];
      if (!mat) continue;
      const ci = critInfo(crit);
      const fibres = [...new Set((`${mat} ${crit}`.match(FIBRE_ALL) || []).map((f) => f[0].toUpperCase() + f.slice(1).toLowerCase()))];
      out.push(makeRow(dossier, page, ctx.mode === 'non' ? 'non_amiante' : 'amiante', mat, loc, { ...ci, fibre: fibres.join(', ') }));
    }
    body = [];
  };
  for (const s of segs) {
    if (s.y > HEAD_Y || s.y < FOOT_Y) continue;
    const up = s.text.toUpperCase();
    if (/MATERIAUX ET PRODUITS (NE )?CONTENANT/.test(up)) {
      flush();
      ctx.mode = /PAS D.AMIANTE/.test(up) ? 'non' : 'amiante';
      ctx.open = true;
      state = 'header';
      continue;
    }
    if (/^\d+\.(\d+\.)?\s+\S/.test(s.text) && state !== 'out') {
      flush();
      ctx.open = false;
      state = 'out';
      continue;
    }
    if (state === 'out') continue;
    const isHead = s.text === up && HEADER_VOCAB.test(s.text);
    if (isHead) {
      if (/^LOCALISATION/.test(s.text)) ctx.centers[0] = s.x + s.w / 2;
      if (/^MATERIAUX ET PRODUITS/.test(s.text)) ctx.centers[1] = s.x + s.w / 2;
      if (/^CRITERES/.test(s.text)) ctx.centers[2] = s.x + s.w / 2;
      continue;
    }
    state = 'body';
    body.push(s);
  }
  flush();
}

/** Listes DTA : composants amiantés (« Liste des composants présents dans ») et non amiantés. */
function parseDta(lines, dossier, page, out) {
  let mode = 'off';
  let last = null;
  for (const { cells } of lines) {
    const t = cells.join(' ');
    if (/Liste des composants pr[ée]sents dans/i.test(t)) {
      mode = 'amiante';
      last = null;
      continue;
    }
    if (/Composants .*ne contenant pas d.amiante/i.test(t)) {
      mode = 'non';
      last = null;
      continue;
    }
    if (/Composants rep[ée]r[ée]s n[ée]cessitant|^Dossier Technique Amiante/i.test(t)) {
      mode = 'off';
      continue;
    }
    if (mode === 'amiante') {
      if (/^\d+$/.test(cells[0]) && cells.length >= 3) {
        const rest = cells.slice(1).filter((c) => !/^[a-z]$/.test(c));
        last = makeRow(dossier, page, 'amiante', rest[0], rest[1] || '', { mode: 'doc' });
        last._dta = true;
        out.push(last);
      } else if (last && cells.length === 1 && !/^[a-z]$/.test(cells[0])) last.localisation = clean(`${last.localisation} ${cells[0]}`);
    } else if (mode === 'non') {
      if (/^Identit[ée] du composant|^Niveau\s/i.test(t)) continue;
      if (cells.length >= 2) {
        last = makeRow(dossier, page, 'non_amiante', cells[0], cells[1], { mode: 'doc' });
        last._dta = true;
        out.push(last);
      } else if (last && cells.length === 1) last.materiau = `${last.materiau} (${cells[0]})`;
    }
  }
}

/** Tableau « Rapport(s) précédent(s) » : référence, organisme, date, type. */
function parsePrevious(lines) {
  const i = lines.findIndex((l) => /Rapport\(s\) pr[ée]c[ée]dent/i.test(l.cells.join(' ')));
  if (i < 0) return [];
  const found = [];
  for (const { cells } of lines.slice(i + 1, i + 25)) {
    const d = cells.findIndex((c) => /^\d{2}\/\d{2}\/\d{4}$/.test(c));
    if (d >= 2) found.push({ ref: cells[d - 2], org: cells[d - 1], date: cells[d], type: cells[d + 1] || '' });
  }
  return found;
}

export function detectDossier(fileName, text = '') {
  const t = clean(text);
  const m =
    t.match(/N°\s*D.AFFAIRE\s*:\s*([A-Z0-9][A-Z0-9\-_.]*)/i) ||
    t.match(/Contrat\s*N°\s*:\s*([A-Z0-9][A-Z0-9\-_.]*)/i) ||
    t.match(/RAPPORT\s*N°\s*:?\s*([A-Z0-9][A-Z0-9\-_.]*)/i);
  return m ? m[1].replace(/[._-]+$/, '') : fileName.replace(/\.pdf$/i, '');
}

const SKETCH_TEST = /Planche de\s[\s\S]{0,60}?rep[ée]rage|plan de rep[ée]rage|croquis|plan de masse|Liste des composants pr[ée]sents dans/i;

const normTxt = (t) => t.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();

function mainMeta(text) {
  const m = text.match(/RAPPORT\s*N°\s*:?\s*\n?\s*([A-Z0-9][A-Z0-9_\-]+)\s*\n?\s*(-?\s*)?([A-Z][A-Z0-9\-]*)?/);
  let ref = m ? m[1] : '';
  if (m && m[3] && (/-$/.test(ref) || (m[2] || '').includes('-'))) ref = `${ref.replace(/-+$/, '')}-${m[3]}`;
  ref = ref.replace(/-+$/, '');
  const d = text.match(/RAPPORT ETABLI LE\s*:\s*(\d{2}\/\d{2}\/\d{4})/i);
  const type = /AVANT\s+D[ÉE]MOLITION/i.test(text) ? 'Avant Démolition' : /AVANT\s+TRAVAUX/i.test(text) ? 'Avant Travaux' : /DOSSIER TECHNIQUE AMIANTE/i.test(text) ? 'DTA' : 'Autre';
  return { ref, date: d ? d[1] : '', type };
}

/** pages : [{ n, segs }]. Retourne { dossier, rows, sketchPages, reports, scope }. */
export function analyzePages(pages, fileName, activeDossier = '') {
  const texts = pages.map((p) => p.segs.map((s) => s.text).join('\n'));
  const dossier = detectDossier(fileName, texts.slice(0, 4).join('\n')) || activeDossier;
  const rows = [];
  const ctx = { mode: null, open: false, centers: [167, 331, 455] };
  const sketchPages = [];
  const bulletins = [];
  pages.forEach((p, i) => {
    const lines = toLines(p.segs.filter((s) => s.y <= HEAD_Y && s.y >= FOOT_Y));
    parseSynthese(p.segs, ctx, dossier, p.n, rows);
    parseDta(lines, dossier, p.n, rows);
    const text = texts[i];
    const b = text.match(/\b(\d{2}[A-Z]{2}\d{5,})\b/);
    if (b && /BULLETIN D.ANALYSE/i.test(text) && !/SOMMAIRE/i.test(text)) bulletins.push({ ref: b[1], n: p.n });
    if (!/SOMMAIRE|SANS OBJET/i.test(text) && SKETCH_TEST.test(text)) {
      const plan = text.match(/Liste des composants pr[ée]sents dans\s*:\s*([^\n]+)/i);
      sketchPages.push({
        n: p.n,
        titre: /Planche de\s[\s\S]{0,60}?rep/i.test(text) ? 'Planche de repérage' : plan ? `Plan : ${plan[1]}` : (lines[0]?.cells.join(' ') || `Croquis page ${p.n}`).slice(0, 80),
      });
    }
  });

  // Rapports sources : rapport courant (page de garde) + DTA annexé éventuel
  const meta = mainMeta(texts.slice(0, 3).join('\n'));
  const main = { id: crypto.randomUUID(), type: meta.type, ref: meta.ref, date: meta.date, organisme: '', courant: true, fichier: fileName };
  const reports = [main];
  const di = texts.findIndex((t) => /Date de mise [àa] jour\s*:\s*\d{2}\/\d{2}\/\d{4}/i.test(t));
  let dta = null;
  if (di >= 0) {
    const dm = texts[di].match(/Date de mise [àa] jour\s*:\s*(\d{2}\/\d{2}\/\d{4})/i);
    const org = texts[di].match(/Copyright\s+([A-Za-z]+)/i);
    dta = { id: crypto.randomUUID(), type: 'DTA', ref: '', date: dm ? dm[1] : '', organisme: org ? org[1] : '', courant: false, fichier: fileName };
    reports.push(dta);
  }

  // Périmètre du repérage courant
  const sc = texts.join('\n').match(/p[ée]rim[èe]tre de rep[ée]rage\s*:\s*([^\n]+)/i);
  const scope = sc ? sc[1].trim() : '';
  const scopeTok = normTxt(scope).split(/[^a-z0-9]+/).filter((t) => t.length >= 4);
  const only = bulletins.length === 1 ? bulletins[0] : null;

  rows.forEach((r) => {
    if (r._dta && dta) {
      r.reportId = dta.id;
      r.prior = true;
      const t = normTxt(`${r.localisation} ${r.materiau}`);
      r.perimetre = scopeTok.some((k) => t.includes(k)) ? 'dans' : 'a_confirmer';
    } else {
      r.reportId = main.id;
      if (only && r.mode === 'analyse') r.lien = `Bulletin ${only.ref} (p. ${only.n} du PDF)`;
    }
    delete r._dta;
  });
  return { dossier, rows, sketchPages, reports, scope };
}

/* ---------- Pièces des croquis (OCR) ---------- */
const ROOM = /^(CLASSES?|CUISINE|REFECTOIRE|SANITAIRES?|BUREAUX?|DETENTE|HALL|SALLE|COULOIR|CIRCULATIONS?|PREAU|DORTOIR|ATELIER|GYMNASE|VESTIAIRES?|CHAUFFERIE|LOCAL|RANGEMENT|ARCHIVES?|INFIRMERIE|BIBLIOTHEQUE|BCD|LAVERIE|LINGERIE|STOCKAGE|RESERVE|SEJOUR|CHAMBRE|ENTREE|WC|TISANERIE|GARAGE|CAVE|PATIO|RECREATION|TOILETTES?|REPOS|SIESTE|ACCUEIL|SECRETARIAT|DIRECTION|LOGEMENT|CANTINE|PLONGE|OFFICE|ECONOMAT|REUNION|ESCALIER|CHAUFFERIE|CAVES?)$/;

function roomsFromWords(words) {
  const count = {};
  for (const w of words) {
    const raw = (w.text || '').replace(/[^A-Za-zÀ-ÿ]/g, '');
    const u = raw.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toUpperCase();
    const ok = ROOM.test(u) || (raw === raw.toUpperCase() && u.length >= 6 && w.confidence >= 80);
    if (ok && w.confidence >= 50) count[u] = (count[u] || 0) + 1;
  }
  return Object.entries(count).map(([k, n]) => (n > 1 ? `${k} (×${n})` : k)).join(', ');
}

async function renderPage(page, scale) {
  const viewport = page.getViewport({ scale });
  const canvas = document.createElement('canvas');
  canvas.width = Math.floor(viewport.width);
  canvas.height = Math.floor(viewport.height);
  await page.render({ canvasContext: canvas.getContext('2d'), viewport }).promise;
  return canvas;
}

/** Analyse un PDF : retourne { dossier, rows, sketches }. */
export async function extractPdf(file, activeDossier = '', onProgress = () => {}) {
  const pdfjsLib = await import('pdfjs-dist');
  pdfjsLib.GlobalWorkerOptions.workerSrc = (await import('pdfjs-dist/build/pdf.worker.min.mjs?url')).default;
  const pdf = await pdfjsLib.getDocument({ data: new Uint8Array(await file.arrayBuffer()) }).promise;

  const pages = [];
  for (let n = 1; n <= pdf.numPages; n++) {
    onProgress(`${file.name} : lecture page ${n}/${pdf.numPages}…`);
    const page = await pdf.getPage(n);
    pages.push({ n, page, segs: buildSegments(await page.getTextContent()) });
  }
  const { dossier, rows, sketchPages, reports, scope } = analyzePages(pages, file.name, activeDossier);

  const sketches = [];
  let ocr = null;
  for (const sp of sketchPages) {
    onProgress(`${file.name} : croquis page ${sp.n}, détection des pièces…`);
    const page = pages[sp.n - 1].page;
    const view = await renderPage(page, 1.3);
    let pieces = '';
    try {
      if (!ocr) ocr = await (await import('tesseract.js')).createWorker('fra');
      const big = await renderPage(page, 2.5);
      const { data } = await ocr.recognize(big);
      pieces = roomsFromWords(data.words || []);
    } catch (err) {
      console.warn('OCR indisponible', err);
    }
    sketches.push({
      id: crypto.randomUUID(),
      dossier,
      page: String(sp.n),
      titre: sp.titre,
      zpso: '',
      pieces,
      image: view.toDataURL('image/jpeg', 0.72),
      w: view.width,
      h: view.height,
    });
  }
  if (ocr) await ocr.terminate();
  return { dossier, rows, sketches, reports, scope };
}
