import { MaterialsTable } from "@/components/MaterialsTable";
import { loadBuilding } from "@/lib/building";

export default async function MaterialsPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const { building } = await loadBuilding(id);
  return <MaterialsTable buildingId={building.id} readOnly={building.deleting} />;
}
