import { DuplicatesQueue } from "@/components/DuplicatesQueue";
import { loadBuilding } from "@/lib/building";

export default async function DuplicatesPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const { building } = await loadBuilding(id);
  return <DuplicatesQueue buildingId={building.id} readOnly={building.deleting} />;
}
