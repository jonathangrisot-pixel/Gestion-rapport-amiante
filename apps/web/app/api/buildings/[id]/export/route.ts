import type { NextRequest } from "next/server";
import { z } from "zod";
import { getApiUser } from "@/lib/auth";
import { collectLinks } from "@/lib/export/anchors";
import { loadExportData } from "@/lib/export/data";
import { fillDocxTemplate, generateDocx } from "@/lib/export/docx";
import { DEFAULT_COLUMNS, FIELD_MAP, buildItems } from "@/lib/export/fields";
import { fillXlsxTemplate } from "@/lib/export/xlsx";
import { errorMessage, jsonError, unauthorized } from "@/lib/http";
import { BUCKETS, exportPath } from "@/lib/pipeline";
import type { ExportTemplate, TemplateColumn } from "@/lib/types";

export const runtime = "nodejs";
export const maxDuration = 60;

const schema = z.object({
  format: z.enum(["xlsx", "docx"]),
  templateId: z.string().uuid().nullable().optional(),
  withLinks: z.boolean().default(true),
  statuses: z.array(z.enum(["AMIANTE", "NON_AMIANTE", "A_VERIFIER"])).optional(),
});

const MIME = {
  xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
} as const;

export async function POST(request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const auth = await getApiUser();
  if (!auth) return unauthorized();
  const { id } = await params;
  const parsed = schema.safeParse(await request.json().catch(() => null));
  if (!parsed.success) return jsonError("Paramètres d'export invalides", 400, parsed.error.issues);
  const { format, templateId, withLinks, statuses } = parsed.data;
  const supabase = auth.supabase;

  const { data: building } = await supabase.from("buildings").select("id, name, deleting").eq("id", id).maybeSingle();
  if (!building) return jsonError("Bâtiment introuvable", 404);
  if (building.deleting) return jsonError("Bâtiment en cours de suppression", 409);

  let template: ExportTemplate | null = null;
  let templateFile: ArrayBuffer | null = null;
  if (templateId) {
    const { data, error } = await supabase.from("export_templates").select("*").eq("id", templateId).maybeSingle();
    if (error || !data) return jsonError("Modèle introuvable", 404);
    template = data as ExportTemplate;
    if (template.format !== format) return jsonError(`Ce modèle est au format .${template.format}`);
    if (template.storage_path) {
      const { data: blob, error: dlError } = await supabase.storage.from(BUCKETS.exports).download(template.storage_path);
      if (dlError || !blob) return jsonError(`Fichier modèle illisible : ${dlError?.message ?? "absent"}`, 500);
      templateFile = await blob.arrayBuffer();
    }
  }

  const columns: TemplateColumn[] =
    template && template.mapping.columns.length > 0
      ? template.mapping.columns
      : DEFAULT_COLUMNS.map((field, i) => ({
          field,
          header: FIELD_MAP.get(field)?.label ?? field,
          target: format === "xlsx" ? String.fromCharCode(65 + i) : String(i + 1),
        }));

  try {
    const { materials, documents } = await loadExportData(supabase, id);
    const filtered = statuses && statuses.length > 0 ? materials.filter((m) => statuses.includes(m.status)) : materials;
    const items = buildItems(filtered, documents);
    const { targets, unlinked } = collectLinks(
      items,
      template?.mapping.bookmarkPrefixReport ?? "R_",
      template?.mapping.bookmarkPrefixAnalysis ?? "A_",
    );
    const links = withLinks ? targets : null;

    let buffer: Buffer;
    if (format === "xlsx") {
      buffer = await fillXlsxTemplate(templateFile, items, columns, template?.start_row ?? 2, template?.header_row ?? 1);
    } else if (templateFile) {
      buffer = await fillDocxTemplate(templateFile, items, columns, template?.start_row ?? 2, links);
    } else {
      buffer = await generateDocx(`Reprise historique amiante — ${building.name}`, items, columns, links);
    }

    const exportId = crypto.randomUUID();
    const path = exportPath(id, exportId, format);
    const { error: upError } = await supabase.storage
      .from(BUCKETS.exports)
      .upload(path, buffer, { contentType: MIME[format], upsert: false });
    if (upError) return jsonError(`Archivage de l'export impossible : ${upError.message}`, 500);
    const unlinkedRows = withLinks && format === "docx" ? unlinked : [];
    const { error: insError } = await supabase.from("exports").insert({
      id: exportId,
      building_id: id,
      template_id: template?.id ?? null,
      format,
      storage_path: path,
      options: { withLinks, statuses: statuses ?? [], rows: items.length },
      unlinked_rows: unlinkedRows,
    });
    if (insError) {
      await supabase.storage.from(BUCKETS.exports).remove([path]);
      return jsonError(insError.message, 500);
    }

    const safeName = building.name.replace(/[^\p{L}\p{N}\- _]+/gu, "").trim() || "batiment";
    return new Response(new Uint8Array(buffer), {
      headers: {
        "content-type": MIME[format],
        "content-disposition": `attachment; filename*=UTF-8''${encodeURIComponent(`Reprise amiante - ${safeName}.${format}`)}`,
        "x-export-id": exportId,
        "x-rows": String(items.length),
        "x-unlinked": String(unlinkedRows.length),
      },
    });
  } catch (err) {
    return jsonError(`Export impossible : ${errorMessage(err)}`, 500);
  }
}
