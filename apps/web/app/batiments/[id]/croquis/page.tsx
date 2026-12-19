import { SketchesTab } from "@/components/SketchesTab";
import { loadBuilding } from "@/lib/building";

export default async function SketchesPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const { building } = await loadBuilding(id);
  return <SketchesTab buildingId={building.id} readOnly={building.deleting} />;
}
