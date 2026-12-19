import { collectLinks } from "@/lib/export/anchors";
import { FIELD_MAP, fieldValue, type ExportItem } from "@/lib/export/fields";
import type { TemplateColumn } from "@/lib/types";

function esc(s: string): string {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

export interface HtmlTableOptions {
  columns: TemplateColumn[];
  withHeader: boolean;
  withLinks: boolean;
  prefixReport?: string;
  prefixAnalysis?: string;
}

/**
 * Tableau HTML « propre » pour coller dans Word : bordures simples, police héritée,
 * aucune cellule fusionnée (les colonnes ne se décalent pas). Liens œil -> signets (#nom).
 */
function targetOrder(target: string, fallback: number): number {
  const t = target.trim().toUpperCase();
  if (/^[A-Z]{1,3}$/.test(t)) return [...t].reduce((n, ch) => n * 26 + ch.charCodeAt(0) - 64, 0);
  const n = Number(t);
  return Number.isFinite(n) && n >= 1 ? n : fallback;
}

export function buildWordHtml(items: ExportItem[], rawOpts: HtmlTableOptions) {
  // Même ordre de colonnes que le modèle (cible A, B, C… ou 1, 2, 3…), cases vides comblées : aucun décalage
  const sorted = rawOpts.columns
    .map((c, i) => ({ c, pos: targetOrder(c.target, i + 1) }))
    .sort((a, b) => a.pos - b.pos);
  const columns: TemplateColumn[] = [];
  let expected = 1;
  for (const { c, pos } of sorted) {
    while (expected < pos) {
      columns.push({ field: "__empty__", header: "", target: String(expected) });
      expected++;
    }
    columns.push(c);
    expected = pos + 1;
  }
  const opts = { ...rawOpts, columns };
  const { targets, unlinked } = collectLinks(items, opts.prefixReport, opts.prefixAnalysis);
  const cell = "border:1px solid #000;padding:2pt 4pt;vertical-align:top;";
  const head = opts.withHeader
    ? `<tr>${opts.columns
        .map((c) => `<th style="${cell}font-weight:bold;">${esc(c.header || FIELD_MAP.get(c.field)?.label || c.field)}</th>`)
        .join("")}</tr>`
    : "";
  const body = items
    .map((item) => {
      const tds = opts.columns.map((c) => {
        const value = fieldValue(c.field, item);
        if (c.field === "eye" && opts.withLinks) {
          const t = targets.get(item.index);
          return `<td style="${cell}text-align:center;">${t ? `<a href="#${esc(t.bookmark)}">${esc(value)}</a>` : esc(value)}</td>`;
        }
        return `<td style="${cell}">${esc(value)}</td>`;
      });
      return `<tr>${tds.join("")}</tr>`;
    })
    .join("");
  const html = `<table style="border-collapse:collapse;width:100%;">${head}${body}</table>`;
  const text = [
    ...(opts.withHeader ? [opts.columns.map((c) => c.header || c.field).join("\t")] : []),
    ...items.map((item) => opts.columns.map((c) => fieldValue(c.field, item).replace(/\s+/g, " ")).join("\t")),
  ].join("\n");
  return { html, text, unlinked: opts.withLinks ? unlinked : [] };
}
