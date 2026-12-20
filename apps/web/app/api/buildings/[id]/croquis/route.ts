import JSZip from "jszip";
import type { NextRequest } from "next/server";
import { getApiUser } from "@/lib/auth";
import { generateSketchesDocx, type SketchImage } from "@/lib/export/docx";
import { simpleWorkbook } from "@/lib/export/xlsx";
import { errorMessage, jsonError, unauthorized } from "@/lib/http";
import { NON_PRECISE, REPORT_TYPE_LABELS, display, formatDate } from "@/lib/labels";
import { BUCKETS } from "@/lib/pipeline";
import type { DocumentRow, Room, Sketch } from "@/lib/types";

export const runtime = "nodejs";
export const maxDuration = 60;

const MIME: Record<string, string> = {
  xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  zip: "application/zip",
};

function pngSize(data: Uint8Array): { width: number; height: number } {
  if (data.length > 24 && data[0] === 0x89 && data[1] === 0x50) {
    const view = new DataView(data.buffer, data.byteOffset, data.byteLength);
    return { width: view.getUint32(16), height: view.getUint32(20) };
  }
  return { width: 800, height: 600 };
}

function slug(value: string): string {
  return value.normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/[^A-Za-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 40);
}

/** Export de l'onglet Croquis & pièces : ?format=xlsx | docx | zip (archive des images + index CSV). */
export async function GET(request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const auth = await getApiUser();
  if (!auth) return unauthorized();
  const { id } = await params;
  const format = request.nextUrl.searchParams.get("format") ?? "xlsx";
  if (!["xlsx", "docx", "zip"].includes(format)) return jsonError("Format invalide");
  const supabase = auth.supabase;

  const { data: building } = await supabase.from("buildings").select("id, name").eq("id", id).maybeSingle();
  if (!building) return jsonError("Bâtiment introuvable", 404);

  const [{ data: docs }, { data: rooms }, { data: sketches }] = await Promise.all([
    supabase.from("documents").select("*").eq("building_id", id),
    supabase.from("rooms").select("*").eq("building_id", id).order("name"),
    supabase.from("sketches").select("*").eq("building_id", id).order("document_id").order("page_number"),
  ]);
  const docMap = new Map(((docs ?? []) as DocumentRow[]).map((d) => [d.id, d]));
  const docLabel = (docId: string | null) => {
    const d = docId ? docMap.get(docId) : undefined;
    if (!d) return NON_PRECISE;
    return `${REPORT_TYPE_LABELS[d.report_type]} ${display(d.dossier_number)} (${formatDate(d.report_date)}) — ${d.file_name}`;
  };

  const roomHeaders = ["Pièce / local", "Niveau", "Repère", "Rapport", "Date du rapport", "Page", "Extrait"];
  const allRooms = (rooms ?? []) as Room[];
  const notVisitedRows = allRooms.filter((r) => r.visited === false).map((r) => [
    r.name, display(r.level), display(r.visit_note), docLabel(r.document_id), r.source_page ? String(r.source_page) : NON_PRECISE,
  ]);
  const roomRows = allRooms.filter((r) => r.visited !== false).map((r) => {
    const d = r.document_id ? docMap.get(r.document_id) : undefined;
    return [
      r.name,
      display(r.level),
      display(r.marker),
      docLabel(r.document_id),
      formatDate(d?.report_date),
      r.source_page ? String(r.source_page) : NON_PRECISE,
      r.source_excerpt ?? "",
    ];
  });
  const sketchList = (sketches ?? []) as Sketch[];
  const fileNameFor = (s: Sketch) => {
    const d = docMap.get(s.document_id);
    return `${d?.report_date ?? "date-non-precisee"}_${slug(d?.dossier_number ?? d?.file_name ?? "rapport")}_p${String(s.page_number).padStart(4, "0")}.png`;
  };

  try {
    let body: Buffer;
    if (format === "xlsx") {
      body = await simpleWorkbook([
        { name: "Pièces visitées", headers: roomHeaders, rows: roomRows, widths: [30, 14, 12, 50, 14, 8, 60] },
        {
          name: "Locaux non visités",
          headers: ["Local", "Niveau", "Motif indiqué", "Rapport", "Page"],
          rows: notVisitedRows,
          widths: [30, 14, 60, 50, 8],
        },
        {
          name: "Croquis",
          headers: ["Fichier image", "Rapport", "Date du rapport", "Page", "Légende"],
          rows: sketchList.map((s) => [fileNameFor(s), docLabel(s.document_id), formatDate(docMap.get(s.document_id)?.report_date), s.page_number, display(s.caption)]),
          widths: [40, 50, 14, 8, 50],
        },
      ]);
    } else {
      const images: (SketchImage & { file: string })[] = [];
      for (const s of sketchList) {
        const { data, error } = await supabase.storage.from(BUCKETS.croquis).download(s.storage_path);
        if (error || !data) throw new Error(`Croquis ${s.storage_path} illisible : ${error?.message ?? "absent"}`);
        const png = new Uint8Array(await data.arrayBuffer());
        const size = s.width && s.height ? { width: s.width, height: s.height } : pngSize(png);
        images.push({
          file: fileNameFor(s),
          title: `${docLabel(s.document_id)} — page ${s.page_number}`,
          caption: display(s.caption),
          png,
          ...size,
        });
      }
      if (format === "docx") {
        body = await generateSketchesDocx(building.name, roomHeaders, roomRows, images);
      } else {
        const zip = new JSZip();
        const csv = [["fichier", "rapport", "date", "page", "legende"].join(";")];
        for (const [i, img] of images.entries()) {
          zip.file(`croquis/${img.file}`, img.png);
          const s = sketchList[i];
          csv.push([img.file, docLabel(s.document_id), formatDate(docMap.get(s.document_id)?.report_date), String(s.page_number), display(s.caption)]
            .map((v) => `"${v.replace(/"/g, '""')}"`).join(";"));
        }
        zip.file("index.csv", "\ufeff" + csv.join("\r\n"));
        body = await zip.generateAsync({ type: "nodebuffer", compression: "DEFLATE" });
      }
    }
    const name = `Croquis et pieces - ${slug(building.name) || "batiment"}.${format}`;
    return new Response(new Uint8Array(body), {
      headers: { "content-type": MIME[format], "content-disposition": `attachment; filename="${name}"` },
    });
  } catch (err) {
    return jsonError(`Export impossible : ${errorMessage(err)}`, 500);
  }
}
