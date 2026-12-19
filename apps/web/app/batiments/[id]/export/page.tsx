import { ExportPanel } from "@/components/ExportPanel";
import { loadBuilding } from "@/lib/building";

export default async function ExportPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const { building } = await loadBuilding(id);
  return <ExportPanel buildingId={building.id} buildingName={building.name} readOnly={building.deleting} />;
}
