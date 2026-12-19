import { AnomaliesLog } from "@/components/AnomaliesLog";
import { loadBuilding } from "@/lib/building";

export default async function AnomaliesPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const { building } = await loadBuilding(id);
  return <AnomaliesLog buildingId={building.id} readOnly={building.deleting} />;
}
