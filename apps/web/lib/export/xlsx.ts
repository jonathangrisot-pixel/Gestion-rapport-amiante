import "server-only";

import ExcelJS from "exceljs";
import { FIELD_MAP, fieldValue, type ExportItem } from "@/lib/export/fields";
import type { TemplateColumn } from "@/lib/types";

function columnIndex(target: string, fallback: number): number {
  const letters = target.trim().toUpperCase();
  if (/^[A-Z]{1,3}$/.test(letters)) {
    let n = 0;
    for (const ch of letters) n = n * 26 + (ch.charCodeAt(0) - 64);
    return n;
  }
  const num = Number(letters);
  return Number.isInteger(num) && num >= 1 ? num : fallback;
}

/**
 * Remplit le modèle .xlsx de l'utilisateur : en-têtes et mise en page intacts,
 * chaque champ écrit dans SA colonne (pas de décalage), style copié depuis la ligne modèle.
 */
export async function fillXlsxTemplate(
  template: ArrayBuffer | null,
  items: ExportItem[],
  columns: TemplateColumn[],
  startRow: number,
  headerRow: number,
): Promise<Buffer> {
  const wb = new ExcelJS.Workbook();
  let ws: ExcelJS.Worksheet;
  if (template) {
    await wb.xlsx.load(template);
    const first = wb.worksheets[0];
    if (!first) throw new Error("Le modèle .xlsx ne contient aucune feuille");
    ws = first;
  } else {
    ws = wb.addWorksheet("Reprise amiante");
    columns.forEach((c, i) => {
      const cell = ws.getCell(headerRow, columnIndex(c.target, i + 1));
      cell.value = c.header || FIELD_MAP.get(c.field)?.label || c.field;
      cell.font = { bold: true };
      cell.alignment = { vertical: "middle", wrapText: true };
      cell.border = { top: { style: "thin" }, bottom: { style: "thin" }, left: { style: "thin" }, right: { style: "thin" } };
      ws.getColumn(columnIndex(c.target, i + 1)).width = c.field === "eye" ? 6 : c.field === "source_excerpt" ? 60 : 24;
    });
    ws.views = [{ state: "frozen", ySplit: headerRow }];
  }

  const styleRow = ws.getRow(startRow);
  const styles = new Map<number, Partial<ExcelJS.Style>>();
  columns.forEach((c, i) => {
    const col = columnIndex(c.target, i + 1);
    styles.set(col, JSON.parse(JSON.stringify(styleRow.getCell(col).style ?? {})));
  });
  const height = styleRow.height;

  items.forEach((item, r) => {
    const row = ws.getRow(startRow + r);
    columns.forEach((c, i) => {
      const col = columnIndex(c.target, i + 1);
      const cell = row.getCell(col);
      cell.value = fieldValue(c.field, item);
      const style = styles.get(col);
      if (template && style) cell.style = JSON.parse(JSON.stringify(style));
      if (!template) {
        cell.alignment = { vertical: "top", wrapText: true };
        cell.border = { top: { style: "thin" }, bottom: { style: "thin" }, left: { style: "thin" }, right: { style: "thin" } };
      }
    });
    if (template && height) row.height = height;
    row.commit();
  });

  if (!template && columns.length > 0) {
    const lastCol = Math.max(...columns.map((c, i) => columnIndex(c.target, i + 1)));
    ws.autoFilter = { from: { row: headerRow, column: 1 }, to: { row: headerRow, column: lastCol } };
  }

  const out = await wb.xlsx.writeBuffer();
  return Buffer.from(out as ArrayBuffer);
}

export interface SheetSpec {
  name: string;
  headers: string[];
  rows: (string | number)[][];
  widths?: number[];
}

export async function simpleWorkbook(sheets: SheetSpec[]): Promise<Buffer> {
  const wb = new ExcelJS.Workbook();
  for (const s of sheets) {
    const ws = wb.addWorksheet(s.name.slice(0, 31));
    ws.addRow(s.headers).font = { bold: true };
    for (const r of s.rows) ws.addRow(r);
    s.headers.forEach((_, i) => {
      ws.getColumn(i + 1).width = s.widths?.[i] ?? 22;
      ws.getColumn(i + 1).alignment = { vertical: "top", wrapText: true };
    });
    ws.views = [{ state: "frozen", ySplit: 1 }];
  }
  const out = await wb.xlsx.writeBuffer();
  return Buffer.from(out as ArrayBuffer);
}
