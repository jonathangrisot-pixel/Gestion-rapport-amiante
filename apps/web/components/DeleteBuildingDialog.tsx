"use client";

import { useState } from "react";
import type { Building } from "@/lib/types";

interface Props {
  building: Building;
  documentCount: number;
  materialCount: number;
  onClose: () => void;
  onDeleted: () => void;
}

/** Suppression définitive : saisie du nom exact obligatoire. */
export function DeleteBuildingDialog({ building, documentCount, materialCount, onClose, onDeleted }: Props) {
  const [confirmText, setConfirmText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const matches = confirmText.trim() === building.name.trim();

  async function destroy() {
    setBusy(true);
    setError(null);
    const res = await fetch(`/api/buildings/${building.id}`, {
      method: "DELETE",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ confirmName: confirmText.trim() }),
    });
    const body = (await res.json().catch(() => ({}))) as { error?: string };
    setBusy(false);
    if (!res.ok) {
      setError(body.error ?? `Erreur ${res.status}`);
      return;
    }
    onDeleted();
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" role="dialog" aria-modal="true">
      <div className="card w-full max-w-lg space-y-4">
        <h2 className="text-lg font-semibold text-red-700">Supprimer définitivement « {building.name} »</h2>
        <div className="rounded-md bg-red-50 p-3 text-sm text-red-800">
          <p className="font-medium">Cette action est irréversible.</p>
          <ul className="mt-2 list-disc pl-5">
            <li>{documentCount} PDF source(s) supprimé(s) du stockage</li>
            <li>{materialCount} matériau(x), doublons, anomalies, pièces supprimés</li>
            <li>Tous les croquis, exports et traitements du bâtiment supprimés</li>
          </ul>
        </div>
        <label className="block text-sm">
          Pour confirmer, saisissez le nom exact du bâtiment :
          <input className="input mt-1" value={confirmText} onChange={(e) => setConfirmText(e.target.value)} placeholder={building.name} autoFocus />
        </label>
        {error && <p className="rounded-md bg-red-50 p-2 text-sm text-red-700">{error}</p>}
        <div className="flex justify-end gap-2">
          <button className="btn-secondary" type="button" onClick={onClose} disabled={busy}>
            Annuler
          </button>
          <button className="btn-danger" type="button" onClick={destroy} disabled={!matches || busy}>
            {busy ? "Suppression…" : "Supprimer définitivement"}
          </button>
        </div>
      </div>
    </div>
  );
}
