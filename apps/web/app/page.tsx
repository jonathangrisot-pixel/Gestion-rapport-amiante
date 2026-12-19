import { AppHeader } from "@/components/AppHeader";
import { BuildingsManager, type BuildingSummary } from "@/components/BuildingsManager";
import { requireUser } from "@/lib/auth";
import type { Building } from "@/lib/types";

export const dynamic = "force-dynamic";

export default async function HomePage() {
  const { supabase, user } = await requireUser();

  const { data: buildings, error } = await supabase
    .from("buildings")
    .select("*")
    .order("updated_at", { ascending: false });

  const { data: docCounts } = await supabase.from("documents").select("building_id");
  const { data: matCounts } = await supabase.from("materials").select("building_id").eq("is_active", true);

  const countBy = (rows: { building_id: string }[] | null) => {
    const map = new Map<string, number>();
    for (const r of rows ?? []) map.set(r.building_id, (map.get(r.building_id) ?? 0) + 1);
    return map;
  };
  const docs = countBy(docCounts as { building_id: string }[] | null);
  const mats = countBy(matCounts as { building_id: string }[] | null);

  const summaries: BuildingSummary[] = ((buildings ?? []) as Building[]).map((b) => ({
    ...b,
    documentCount: docs.get(b.id) ?? 0,
    materialCount: mats.get(b.id) ?? 0,
  }));

  return (
    <>
      <AppHeader email={user.email} />
      <main className="mx-auto max-w-[1600px] p-6">
        {error && <p className="mb-4 rounded-md bg-red-50 p-3 text-sm text-red-700">{error.message}</p>}
        <BuildingsManager initialBuildings={summaries} />
      </main>
    </>
  );
}
