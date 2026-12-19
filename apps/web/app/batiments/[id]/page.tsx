import { DocumentsPanel } from "@/components/DocumentsPanel";
import { loadBuilding } from "@/lib/building";
import { pipelineBatchSize } from "@/lib/pipeline";

export default async function BuildingDocumentsPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const { building } = await loadBuilding(id);
  return <DocumentsPanel buildingId={building.id} readOnly={building.deleting} batchSize={pipelineBatchSize()} />;
}
