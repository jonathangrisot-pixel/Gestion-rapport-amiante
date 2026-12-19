import { NextResponse, type NextRequest } from "next/server";
import { z } from "zod";
import { getApiUser } from "@/lib/auth";
import { errorMessage, jsonError, unauthorized } from "@/lib/http";
import { BUCKETS } from "@/lib/pipeline";
import { purgePrefix } from "@/lib/storage";
import { getAdminSupabase } from "@/lib/supabase/admin";

export const runtime = "nodejs";
export const maxDuration = 60;

const deleteSchema = z.object({ confirmName: z.string().min(1) });

/**
 * Suppression définitive d'un bâtiment :
 * 1. vérification propriétaire + nom saisi (client utilisateur, RLS)
 * 2. begin_building_deletion : verrouille, annule les traitements, liste les objets connus
 * 3. purge de <building_id>/ dans les 3 buckets (liste connue + parcours récursif) et contrôle
 * 4. suppression de la ligne : cascade SQL sur toutes les tables
 * En cas d'échec à l'étape 3, le bâtiment reste marqué "deleting" et la suppression peut être relancée.
 */
export async function DELETE(request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const auth = await getApiUser();
  if (!auth) return unauthorized();
  const { id } = await params;

  const parsed = deleteSchema.safeParse(await request.json().catch(() => null));
  if (!parsed.success) return jsonError("Confirmation manquante");

  const { data: building, error: readError } = await auth.supabase
    .from("buildings")
    .select("id, name, owner_id")
    .eq("id", id)
    .maybeSingle();
  if (readError) return jsonError(readError.message, 500);
  if (!building || building.owner_id !== auth.user.id) return jsonError("Bâtiment introuvable", 404);
  if (building.name.trim() !== parsed.data.confirmName.trim()) {
    return jsonError("Le nom saisi ne correspond pas au bâtiment");
  }

  const { data: known, error: beginError } = await auth.supabase.rpc("begin_building_deletion", {
    p_building_id: id,
  });
  if (beginError) return jsonError(beginError.message, 500);

  const admin = getAdminSupabase();
  let storageSummary: Record<string, number>;
  try {
    storageSummary = await purgePrefix(
      admin,
      [BUCKETS.pdfs, BUCKETS.croquis, BUCKETS.exports],
      id,
      ((known ?? []) as { bucket_id: string; object_path: string }[]).map((k) => ({
        bucket: k.bucket_id,
        path: k.object_path,
      })),
    );
  } catch (err) {
    return jsonError(
      `Nettoyage du stockage incomplet : ${errorMessage(err)}. Le bâtiment reste verrouillé, relancez la suppression.`,
      502,
    );
  }

  const { error: deleteError } = await admin.from("buildings").delete().eq("id", id).eq("owner_id", auth.user.id);
  if (deleteError) return jsonError(deleteError.message, 500);

  return NextResponse.json({ deleted: true, storage: storageSummary });
}
