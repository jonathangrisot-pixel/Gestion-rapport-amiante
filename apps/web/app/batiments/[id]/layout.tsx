import Link from "next/link";
import { AppHeader } from "@/components/AppHeader";
import { BuildingTabs } from "@/components/BuildingTabs";
import { loadBuilding } from "@/lib/building";

export const dynamic = "force-dynamic";

export default async function BuildingLayout({
  children,
  params,
}: {
  children: React.ReactNode;
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const { supabase, user, building } = await loadBuilding(id);

  const [docs, mats, dups, anos, sk] = await Promise.all([
    supabase.from("documents").select("id", { count: "exact", head: true }).eq("building_id", id),
    supabase.from("materials").select("id", { count: "exact", head: true }).eq("building_id", id).eq("is_active", true),
    supabase.from("duplicate_candidates").select("id", { count: "exact", head: true }).eq("building_id", id).eq("decision", "PENDING"),
    supabase.from("anomalies").select("id", { count: "exact", head: true }).eq("building_id", id).eq("resolved", false),
    supabase.from("sketches").select("id", { count: "exact", head: true }).eq("building_id", id),
  ]);

  return (
    <>
      <AppHeader email={user.email} />
      <main className="mx-auto max-w-[1600px] p-6">
        <div className="mb-4">
          <Link href="/" className="text-sm text-slate-500 hover:underline">
            ← Bâtiments
          </Link>
          <h1 className="text-xl font-semibold">{building.name}</h1>
          <p className="text-sm text-slate-500">
            {[building.address, building.reference].filter(Boolean).join(" · ") || "Adresse non renseignée"}
          </p>
          {building.deleting && (
            <p className="mt-2 rounded-md bg-red-50 p-2 text-sm text-red-700">
              Suppression interrompue : relancez-la depuis la liste des bâtiments.
            </p>
          )}
        </div>
        <BuildingTabs
          buildingId={id}
          counts={{
            documents: docs.count ?? 0,
            materials: mats.count ?? 0,
            duplicates: dups.count ?? 0,
            anomalies: anos.count ?? 0,
            sketches: sk.count ?? 0,
          }}
        />
        <div className="rounded-b-lg border border-t-0 border-slate-200 bg-white p-4">{children}</div>
      </main>
    </>
  );
}
