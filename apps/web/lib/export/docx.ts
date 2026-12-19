import "server-only";

import { DOMParser, XMLSerializer, type Document as XmlDocument, type Element as XmlElement } from "@xmldom/xmldom";
import {
  AlignmentType,
  BorderStyle,
  Document,
  HeadingLevel,
  ImageRun,
  InternalHyperlink,
  Packer,
  PageOrientation,
  Paragraph,
  Table,
  TableCell,
  TableRow,
  TextRun,
  WidthType,
} from "docx";
import JSZip from "jszip";
import type { LinkTarget } from "@/lib/export/anchors";
import { FIELD_MAP, fieldValue, type ExportItem } from "@/lib/export/fields";
import type { TemplateColumn } from "@/lib/types";

const W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";

function cellIndex(target: string, fallback: number): number {
  const n = Number(target);
  return Number.isInteger(n) && n >= 1 ? n : fallback;
}

function children(el: XmlElement, localName: string): XmlElement[] {
  const out: XmlElement[] = [];
  for (let n = el.firstChild; n; n = n.nextSibling) {
    if (n.nodeType === 1 && (n as XmlElement).localName === localName) out.push(n as XmlElement);
  }
  return out;
}

/** Réécrit le contenu d'une cellule en gardant sa mise en forme (pPr / rPr du premier paragraphe). */
function setCellText(doc: XmlDocument, tc: XmlElement, text: string, anchor: string | null) {
  const paragraphs = children(tc, "p");
  const p = paragraphs[0] ?? doc.createElementNS(W, "w:p");
  if (!paragraphs[0]) tc.appendChild(p);
  for (const extra of paragraphs.slice(1)) tc.removeChild(extra);

  let rPr: XmlElement | null = null;
  const firstRun = p.getElementsByTagNameNS(W, "r")[0];
  const firstRPr = firstRun ? children(firstRun, "rPr")[0] : undefined;
  if (firstRPr) rPr = firstRPr.cloneNode(true) as XmlElement;

  for (let n = p.firstChild; n; ) {
    const next = n.nextSibling;
    if (!(n.nodeType === 1 && (n as XmlElement).localName === "pPr")) p.removeChild(n);
    n = next;
  }

  const lines = text.split("\n");
  const r = doc.createElementNS(W, "w:r");
  if (rPr) r.appendChild(rPr);
  lines.forEach((line, i) => {
    if (i > 0) r.appendChild(doc.createElementNS(W, "w:br"));
    const t = doc.createElementNS(W, "w:t");
    t.setAttribute("xml:space", "preserve");
    t.appendChild(doc.createTextNode(line));
    r.appendChild(t);
  });

  if (anchor) {
    const h = doc.createElementNS(W, "w:hyperlink");
    h.setAttributeNS(W, "w:anchor", anchor);
    h.setAttributeNS(W, "w:history", "1");
    h.appendChild(r);
    p.appendChild(h);
  } else {
    p.appendChild(r);
  }
}

/**
 * Remplit le PREMIER tableau du modèle .docx : lignes avant `startRow` conservées (en-têtes),
 * la ligne `startRow` sert de modèle de style, les lignes suivantes du modèle sont remplacées.
 */
export async function fillDocxTemplate(
  template: ArrayBuffer,
  items: ExportItem[],
  columns: TemplateColumn[],
  startRow: number,
  links: Map<number, LinkTarget> | null,
): Promise<Buffer> {
  const zip = await JSZip.loadAsync(template);
  const file = zip.file("word/document.xml");
  if (!file) throw new Error("Modèle .docx invalide (word/document.xml absent)");
  const xml = await file.async("string");
  const doc = new DOMParser().parseFromString(xml, "text/xml");
  const table = doc.getElementsByTagNameNS(W, "tbl")[0];
  if (!table) throw new Error("Le modèle .docx ne contient aucun tableau");

  const rows = children(table, "tr");
  if (rows.length === 0) throw new Error("Le tableau du modèle ne contient aucune ligne");
  const protoIndex = Math.min(Math.max(startRow, 1), rows.length) - 1;
  const proto = rows[protoIndex];
  const keepCount = Math.min(startRow - 1, rows.length);
  for (const r of rows.slice(keepCount)) table.removeChild(r);

  for (const item of items) {
    const tr = proto.cloneNode(true) as XmlElement;
    const cells = children(tr, "tc");
    cells.forEach((tc) => setCellText(doc, tc, "", null));
    columns.forEach((c, i) => {
      const idx = cellIndex(c.target, i + 1) - 1;
      const tc = cells[idx];
      if (!tc) return;
      const anchor = c.field === "eye" && links ? (links.get(item.index)?.bookmark ?? null) : null;
      setCellText(doc, tc, fieldValue(c.field, item), anchor);
    });
    table.appendChild(tr);
  }

  zip.file("word/document.xml", new XMLSerializer().serializeToString(doc));
  return zip.generateAsync({ type: "nodebuffer", compression: "DEFLATE" });
}

const thin = { style: BorderStyle.SINGLE, size: 4, color: "000000" };
const borders = { top: thin, bottom: thin, left: thin, right: thin };

/** Document .docx généré sans modèle (paysage, tableau à bordures simples). */
export async function generateDocx(
  title: string,
  items: ExportItem[],
  columns: TemplateColumn[],
  links: Map<number, LinkTarget> | null,
): Promise<Buffer> {
  const header = new TableRow({
    tableHeader: true,
    children: columns.map(
      (c) =>
        new TableCell({
          borders,
          children: [new Paragraph({ children: [new TextRun({ text: c.header || FIELD_MAP.get(c.field)?.label || c.field, bold: true, size: 18 })] })],
        }),
    ),
  });
  const body = items.map(
    (item) =>
      new TableRow({
        children: columns.map((c) => {
          const value = fieldValue(c.field, item);
          const target = c.field === "eye" && links ? links.get(item.index) : undefined;
          const run = new TextRun({ text: value, size: 18 });
          return new TableCell({
            borders,
            children: [
              new Paragraph({
                alignment: c.field === "eye" ? AlignmentType.CENTER : AlignmentType.LEFT,
                children: target ? [new InternalHyperlink({ anchor: target.bookmark, children: [run] })] : [run],
              }),
            ],
          });
        }),
      }),
  );
  const doc = new Document({
    sections: [
      {
        properties: { page: { size: { orientation: PageOrientation.LANDSCAPE } } },
        children: [
          new Paragraph({ heading: HeadingLevel.HEADING_1, children: [new TextRun(title)] }),
          new Table({ width: { size: 100, type: WidthType.PERCENTAGE }, rows: [header, ...body] }),
        ],
      },
    ],
  });
  return Packer.toBuffer(doc);
}

export interface SketchImage {
  title: string;
  caption: string;
  png: Uint8Array;
  width: number;
  height: number;
}

/** Listing des pièces + galerie des croquis en .docx */
export async function generateSketchesDocx(
  buildingName: string,
  roomHeaders: string[],
  roomRows: string[][],
  images: SketchImage[],
): Promise<Buffer> {
  const roomTable = new Table({
    width: { size: 100, type: WidthType.PERCENTAGE },
    rows: [
      new TableRow({
        tableHeader: true,
        children: roomHeaders.map((h) => new TableCell({ borders, children: [new Paragraph({ children: [new TextRun({ text: h, bold: true, size: 18 })] })] })),
      }),
      ...roomRows.map(
        (r) => new TableRow({ children: r.map((v) => new TableCell({ borders, children: [new Paragraph({ children: [new TextRun({ text: v, size: 18 })] })] })) }),
      ),
    ],
  });
  const maxW = 620;
  const imageBlocks = images.flatMap((img) => {
    const ratio = img.width > 0 ? Math.min(1, maxW / img.width) : 1;
    return [
      new Paragraph({ heading: HeadingLevel.HEADING_3, children: [new TextRun(img.title)] }),
      new Paragraph({
        children: [
          new ImageRun({
            type: "png",
            data: img.png,
            transformation: { width: Math.round(img.width * ratio), height: Math.round(img.height * ratio) },
          }),
        ],
      }),
      new Paragraph({ children: [new TextRun({ text: img.caption, italics: true, size: 18 })] }),
    ];
  });
  const doc = new Document({
    sections: [
      {
        children: [
          new Paragraph({ heading: HeadingLevel.HEADING_1, children: [new TextRun(`Croquis et listing des pièces — ${buildingName}`)] }),
          new Paragraph({ heading: HeadingLevel.HEADING_2, children: [new TextRun("Listing des pièces et repères")] }),
          roomTable,
          new Paragraph({ heading: HeadingLevel.HEADING_2, children: [new TextRun("Croquis et plans")] }),
          ...imageBlocks,
        ],
      },
    ],
  });
  return Packer.toBuffer(doc);
}
