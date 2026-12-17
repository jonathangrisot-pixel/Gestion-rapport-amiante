import {
  AlignmentType,
  BorderStyle,
  Document,
  ExternalHyperlink,
  ImageRun,
  HeadingLevel,
  Packer,
  PageOrientation,
  Paragraph,
  ShadingType,
  Table,
  TableCell,
  TableRow,
  TextRun,
  WidthType,
} from 'docx';

const TITLE_16 = '16. Récapitulatif et estimation des quantités de matériaux ou produits contenant de l’amiante';
const TITLE_17 = '17. Récapitulatif des matériaux ne contenant pas d’amiante';

const HEAD_16 = [
  'Matériaux ou produits',
  'Localisation(s)',
  'ZPSO',
  'Type de fibre',
  'Quantité estimée',
  'N° prélèvement ou Justification',
  'N° de rapport antérieur',
  'Date du rapport antérieur',
  'N° prélèvements antérieur',
  'Lien vers analyse',
];
const HEAD_17 = [
  'Matériaux ou produits',
  'Localisation(s)',
  'ZPSO',
  'N° prélèvement ou Justification',
  'N° de rapport antérieur',
  'Date du rapport antérieur',
  'N° prélèvements antérieur',
  'Lien vers analyse',
];

// Largeurs en DXA (A4 paysage, marges 720 → 15 398 utilisables)
const W_16 = [2000, 1900, 900, 1300, 1200, 2000, 1300, 1200, 1400, 2198];
const W_17 = [2600, 2300, 1100, 2600, 1600, 1300, 1700, 2198];

export function justification(r) {
  if (r.sansAnalyse) {
    const via = r.sansAnalyseMode === 'doc' ? 'document technique' : 'jugement de l’opérateur';
    const base = r.statut === 'amiante' ? `Amianté sans analyse – ${via}` : `Non amianté sans analyse – ${via}`;
    return r.prelevement ? `${base} (${r.prelevement})` : base;
  }
  return r.prelevement || '';
}

const border = { style: BorderStyle.SINGLE, size: 4, color: 'CBD5E1' };
const borders = { top: border, bottom: border, left: border, right: border };

function cell(text, width, header = false) {
  const value = String(text ?? '');
  const run = (t, extra = {}) =>
    new TextRun({ text: t, bold: header, color: header ? 'FFFFFF' : '1E293B', size: header ? 18 : 17, font: 'Calibri', ...extra });
  const child =
    !header && /^https?:\/\//i.test(value)
      ? new ExternalHyperlink({ link: value, children: [run(value, { color: 'F27D16', underline: {} })] })
      : run(value);
  return new TableCell({
    width: { size: width, type: WidthType.DXA },
    borders,
    margins: { top: 60, bottom: 60, left: 80, right: 80 },
    shading: header ? { type: ShadingType.CLEAR, fill: '1E293B', color: 'auto' } : undefined,
    children: [new Paragraph({ children: [child] })],
  });
}

function buildTable(headers, widths, dataRows) {
  const head = new TableRow({
    tableHeader: true,
    children: headers.map((h, i) => cell(h, widths[i], true)),
  });
  const body = dataRows.map((values) => new TableRow({ children: values.map((v, i) => cell(v, widths[i])) }));
  return new Table({
    width: { size: widths.reduce((a, b) => a + b, 0), type: WidthType.DXA },
    columnWidths: widths,
    rows: [head, ...body],
  });
}

export async function exportDocx(rows, dossier = '') {
  const asbestos = rows.filter((r) => r.statut === 'amiante');
  const clean = rows.filter((r) => r.statut === 'non_amiante');

  const t16 = buildTable(
    HEAD_16,
    W_16,
    asbestos.map((r) => [
      r.materiau, r.localisation, r.zpso, r.fibre, r.quantite, justification(r),
      r.rapportAnt, r.dateAnt, r.prelevAnt, r.lien,
    ])
  );
  const t17 = buildTable(
    HEAD_17,
    W_17,
    clean.map((r) => [r.materiau, r.localisation, r.zpso, justification(r), r.rapportAnt, r.dateAnt, r.prelevAnt, r.lien])
  );

  const title = (text) =>
    new Paragraph({
      heading: HeadingLevel.HEADING_2,
      spacing: { before: 200, after: 160 },
      children: [new TextRun({ text, bold: true, size: 26, color: '1E293B', font: 'Calibri' })],
    });

  const doc = new Document({
    creator: 'Gestion Amiante',
    title: `Récapitulatifs amiante ${dossier}`.trim(),
    sections: [
      {
        properties: {
          page: {
            size: { orientation: PageOrientation.LANDSCAPE, width: 11906, height: 16838 },
            margin: { top: 720, bottom: 720, left: 720, right: 720 },
          },
        },
        children: [
          title(TITLE_16),
          t16,
          new Paragraph({ alignment: AlignmentType.LEFT, spacing: { after: 240 }, children: [] }),
          title(TITLE_17),
          t17,
        ],
      },
    ],
  });

  const blob = await Packer.toBlob(doc);
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `Amiante_${(dossier || 'dossier').replace(/[^\w\-]+/g, '_')}.docx`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

function download(blob, name) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

/** Export séparé des croquis : titre, dossier, page, ZPSO, pièces repérées et image. */
export async function exportSketchesDocx(sketches, dossier = '') {
  const txt = (t, o = {}) => new TextRun({ text: t, font: 'Calibri', color: '1E293B', ...o });
  const children = [new Paragraph({ spacing: { after: 240 }, children: [txt(`Croquis et pièces repérées – dossier ${dossier || '—'}`, { bold: true, size: 30 })] })];
  for (const s of sketches) {
    children.push(
      new Paragraph({ heading: HeadingLevel.HEADING_2, spacing: { before: 300, after: 80 }, children: [txt(s.titre || 'Croquis', { bold: true, size: 24 })] }),
      new Paragraph({ children: [txt(`Dossier : ${s.dossier || '—'}   |   Page source : ${s.page || '—'}   |   ZPSO : ${s.zpso || '—'}`, { size: 20 })] }),
      new Paragraph({ spacing: { after: 120 }, children: [txt('Pièces repérées : ', { bold: true, size: 20 }), txt(s.pieces || '—', { size: 20 })] })
    );
    try {
      const bytes = Uint8Array.from(atob(s.image.split(',')[1]), (c) => c.charCodeAt(0));
      const ratio = (s.h || 3) / (s.w || 4);
      let w = 600;
      if (w * ratio > 760) w = Math.round(760 / ratio);
      children.push(new Paragraph({ children: [new ImageRun({ data: bytes, type: 'jpg', transformation: { width: w, height: Math.round(w * ratio) } })] }));
    } catch (err) {
      console.warn('Image non exportée', err);
    }
  }
  const doc = new Document({ sections: [{ properties: { page: { margin: { top: 720, bottom: 720, left: 900, right: 900 } } }, children }] });
  download(await Packer.toBlob(doc), `Croquis_${(dossier || 'dossier').replace(/[^\w\-]+/g, '_')}.docx`);
}
