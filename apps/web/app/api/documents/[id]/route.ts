import { NextResponse, type NextRequest } from "next/server";
import { getApiUser } from "@/lib/auth";
import { errorMessage, jsonError, unauthorized } from "@/lib/http";
import { BUCKETS } from "@/lib/pipeline";
import { listAllObjects, removeObjects } from "@/lib/storage";
import { getAdminSupabase } from "@/lib/supabase/admin";

export const runtime = "nodejs";
export const maxDuration = 60;

/** Supprime un PDF importé, ses croquis (Storage) et toutes ses données dérivées (cascade). */
export async function DELETE(_request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const auth = await getApiUser();
  if (!auth) return unauthorized();
  const { id } = await params;

  const { data: doc, error } = await auth.supabase
    .from("documents")
    .select("id, building_id, storage_path")
    .eq("id", id)
    .maybeSingle();
  if (error) return jsonError(error.message, 500);
  if (!doc) return jsonError("Document introuvable", 404);

  const { data: jobs } = await auth.supabase
    .from("jobs")
    .select("id")
    .eq("document_id", id)
    .in("status", ["queued", "running", "needs_attention"]);
  for (const job of jobs ?? []) {
    const { error: cancelError } = await auth.supabase.rpc("cancel_job", { p_job_id: job.id });
    if (cancelError) return jsonError(cancelError.message, 500);
  }

  const admin = getAdminSupabase();
  try {
    const { data: sketches } = await admin.from("sketches").select("storage_path").eq("document_id", id);
    const sketchPaths = (sketches ?? []).map((s) => s.storage_path as string);
    const folder = await listAllObjects(admin, BUCKETS.croquis, `${doc.building_id}/${id}`);
    await removeObjects(admin, BUCKETS.croquis, [...sketchPaths, ...folder]);
    await removeObjects(admin, BUCKETS.pdfs, [doc.storage_path]);
  } catch (err) {
    return jsonError(`Nettoyage du stockage incomplet : ${errorMessage(err)}`, 502);
  }

  const { error: delError } = await auth.supabase.from("documents").delete().eq("id", id);
  if (delError) return jsonError(delError.message, 500);
  return NextResponse.json({ deleted: true });
}
