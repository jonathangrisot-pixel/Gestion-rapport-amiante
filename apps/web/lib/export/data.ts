import type { SupabaseClient } from "@supabase/supabase-js";
import type { DocumentRow, Material } from "@/lib/types";

async function fetchAll<T>(build: (from: number, to: number) => PromiseLike<{ data: T[] | null; error: { message: string } | null }>): Promise<T[]> {
  const out: T[] = [];
  const size = 1000;
  for (let from = 0; ; from += size) {
    const { data, error } = await build(from, from + size - 1);
    if (error) throw new Error(error.message);
    out.push(...(data ?? []));
    if (!data || data.length < size) return out;
  }
}

/** Matériaux actifs (doublons écartés exclus) + documents du bâtiment. */
export async function loadExportData(client: SupabaseClient, buildingId: string) {
  const materials = await fetchAll<Material>((a, b) =>
    client.from("materials").select("*").eq("building_id", buildingId).eq("is_active", true).order("id").range(a, b),
  );
  const documents = await fetchAll<DocumentRow>((a, b) =>
    client.from("documents").select("*").eq("building_id", buildingId).order("id").range(a, b),
  );
  return { materials, documents };
}
