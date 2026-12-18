// Contrôles de cohérence : doublons, pièces, points à contrôler. Aucune décision automatique.
export const NP = 'À vérifier / Non précisé';

export const norm = (s = '') =>
  s.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').replace(/\b([a-z]{3,})s\b/g, '$1').trim();

const STOP = new Set(['de', 'du', 'des', 'la', 'le', 'les', 'et', 'en', 'au', 'aux', 'batiment', 'local', 'salle', 'couleur']);
const toks = (s) => norm(s).split(' ').filter((t) => t.length > 2 && !STOP.has(t));
const locSimilar = (a, b) => {
  const A = toks(a);
  const B = toks(b);
  return A.length && B.length ? A.some((t) => B.includes(t)) : norm(a) === norm(b);
};
const matSimilar = (a, b) => {
  const x = norm(a);
  const y = norm(b);
  return Boolean(x && y && (x === y || x.includes(y) || y.includes(x)));
};

/** Groupes de lignes potentiellement en doublon (ou en conflit amianté / non amianté). */
export function findDoublons(rows) {
  const act = rows.filter((r) => !r.exclu);
  const parent = act.map((_, i) => i);
  const find = (i) => (parent[i] === i ? i : (parent[i] = find(parent[i])));
  for (let i = 0; i < act.length; i++) {
    for (let j = i + 1; j < act.length; j++) {
      const a = act[i];
      const b = act[j];
      const sameCode = a.mode === 'analyse' && b.mode === 'analyse' && a.prelevement && a.prelevement === b.prelevement;
      if ((matSimilar(a.materiau, b.materiau) && locSimilar(a.localisation, b.localisation)) || sameCode) parent[find(i)] = find(j);
    }
  }
  const map = {};
  act.forEach((r, i) => (map[find(i)] ||= []).push(r));
  return Object.values(map)
    .filter((g) => g.length > 1)
    .map((g) => ({
      id: g.map((r) => r.id).join('|'),
      rows: g,
      kind: new Set(g.map((r) => r.statut)).size > 1 ? 'conflit' : 'doublon',
      decided: g.every((r) => r.doublon),
    }));
}

const ROOM_WORDS = /\b(cuisine|hall|classe|bureau|refectoire|reserve|salle|circulation|sanitaire|chaufferie|detente|patio|laverie)\b/g;

/** Tableau consolidé des pièces / locaux (lignes + croquis). Les appellations ne sont jamais fusionnées. */
export function buildPieces(rows, sketches) {
  const map = {};
  const add = (label, from) => {
    const key = norm(label);
    if (!key) return;
    const e = (map[key] ||= { key, variantes: new Set(), lignes: 0, pages: new Set(), croquis: 0 });
    e.variantes.add(label.trim());
    from.ligne ? e.lignes++ : e.croquis++;
    if (from.page) e.pages.add(from.page);
  };
  rows.filter((r) => !r.exclu).forEach((r) => add(r.localisation || '', { ligne: true, page: r.page }));
  sketches.forEach((s) =>
    (s.pieces || '')
      .split(',')
      .map((p) => p.replace(/\(×\d+\)/, '').trim())
      .filter(Boolean)
      .forEach((p) => add(p, { ligne: false, page: s.page }))
  );
  const list = Object.values(map);
  return list
    .map((e) => {
      const composite = e.key.includes(' ') && (e.key.match(ROOM_WORDS) || []).length > 1;
      const inclus = list.filter((o) => o !== e && o.key.split(' ').length > e.key.split(' ').length && e.key.split(' ').every((t) => o.key.split(' ').includes(t)));
      const alerte = [composite && 'appellation composite', e.variantes.size > 1 && 'orthographes différentes', inclus.length && 'peut recouper « ' + [...inclus[0].variantes][0] + ' »'].filter(Boolean).join(' ; ');
      return { ...e, variantes: [...e.variantes], pages: [...e.pages], alerte };
    })
    .sort((a, b) => a.key.localeCompare(b.key));
}

/** Points à contrôler avant export final (calculés, jamais corrigés automatiquement). */
export function controles(rows, reports, sketches) {
  const out = [];
  const act = rows.filter((r) => !r.exclu);
  const n = (f) => act.filter(f).length;
  const push = (count, text, level = 'warn') => count && out.push({ count, text, level });
  push(n((r) => r.statut === 'a_verifier'), 'ligne(s) au statut « À vérifier » : exclues des deux tableaux');
  push(n((r) => !r.materiau.trim()), 'ligne(s) sans matériau');
  push(n((r) => !r.localisation.trim()), 'ligne(s) sans localisation');
  push(n((r) => r.statut === 'amiante' && !r.fibre.trim()), `amianté(s) sans type de fibre (« ${NP} » à l’export)`);
  push(n((r) => r.statut === 'amiante' && !r.quantite.trim()), `amianté(s) sans quantité estimée (« ${NP} » à l’export)`);
  push(n((r) => !r.zpso.trim()), `ligne(s) sans ZPSO (« ${NP} » à l’export)`);
  push(n((r) => r.mode === 'analyse' && !r.prelevement.trim()), 'ligne(s) « analyse » sans n° de prélèvement (« Non trouvé » à l’export)');
  push(n((r) => r.mode === 'analyse' && !r.lien.trim()), 'ligne(s) « analyse » sans lien vers le bulletin');
  push(n((r) => r.perimetre === 'a_confirmer'), 'ligne(s) dont le périmètre est à confirmer (hors du périmètre du repérage courant ?)');
  push(n((r) => r.doublon === 'plan'), 'ligne(s) à vérifier sur plan');
  const used = new Set(act.map((r) => r.reportId));
  reports.filter((x) => used.has(x.id) && x.courant === false).forEach((x) => {
    if (!x.ref.trim()) out.push({ count: 1, level: 'warn', text: `rapport antérieur « ${x.type} ${x.organisme} ${x.date} » sans référence : à renseigner (voir Contrôles › Rapports sources)` });
    if (!x.date.trim()) out.push({ count: 1, level: 'warn', text: `rapport antérieur « ${x.type} ${x.ref} » sans date` });
  });
  const nd = findDoublons(rows).filter((g) => !g.decided).length;
  push(nd, 'groupe(s) de doublons ou de conflits à trancher');
  push(sketches.filter((s) => !s.pieces.trim()).length, 'croquis sans pièces renseignées');
  return out;
}
