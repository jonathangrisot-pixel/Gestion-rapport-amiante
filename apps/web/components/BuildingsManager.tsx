"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { DeleteBuildingDialog } from "@/components/DeleteBuildingDialog";
import { formatDateTime } from "@/lib/labels";
import { getBrowserSupabase } from "@/lib/supabase/client";
import type { Building } from "@/lib/types";

export interface BuildingSummary extends Building {
  documentCount: number;
  materialCount: number;
}

export function BuildingsManager({ initialBuildings }: { initialBuildings: BuildingSummary[] }) {
  const router = useRouter();
  const supabase = getBrowserSupabase();
  const [name, setName] = useState("");
  const [address, setAddress] = useState("");
  const [reference, setReference] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editName, setEditName] = useState("");
  const [toDelete, setToDelete] = useState<BuildingSummary | null>(null);
  const [filter, setFilter] = useState("");

  async function createBuilding(e: React.FormEvent) {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    setError(null);
    const { data: userData } = await supabase.auth.getUser();
    const { data, error: err } = await supabase
      .from("buildings")
      .insert({
        name: name.trim(),
        address: address.trim() || null,
        reference: reference.trim() || null,
        owner_id: userData.user?.id,
      })
      .select("id")
      .single();
    setBusy(false);
    if (err) {
      setError(err.message);
      return;
    }
    setName("");
    setAddress("");
    setReference("");
    router.push(`/batiments/${data.id}`);
  }

  async function rename(id: string) {
    const value = editName.trim();
    if (!value) return;
    const { error: err } = await supabase.from("buildings").update({ name: value }).eq("id", id);
    if (err) {
      setError(err.message);
      return;
    }
    setEditingId(null);
    router.refresh();
  }

  const visible = initialBuildings.filter((b) =>
    `${b.name} ${b.address ?? ""} ${b.reference ?? ""}`.toLowerCase().includes(filter.toLowerCase()),
  );

  return (
    <div className="grid gap-6 lg:grid-cols-[360px_1fr]">
      <form onSubmit={createBuilding} className="card h-fit space-y-3">
        <h2 className="font-semibold">Nouveau bâtiment</h2>
        <input className="input" placeholder="Nom du bâtiment *" value={name} onChange={(e) => setName(e.target.value)} required maxLength={200} />
        <input className="input" placeholder="Adresse" value={address} onChange={(e) => setAddress(e.target.value)} />
        <input className="input" placeholder="Référence interne / mission" value={reference} onChange={(e) => setReference(e.target.value)} />
        <button className="btn-primary w-full" disabled={busy || !name.trim()}>
          {busy ? "Création…" : "Créer et ouvrir"}
        </button>
        {error && <p className="text-sm text-red-700">{error}</p>}
      </form>

      <section className="card">
        <div className="mb-3 flex items-center justify-between gap-4">
          <h2 className="font-semibold">Bâtiments ({initialBuildings.length})</h2>
          <input className="input max-w-xs" placeholder="Filtrer…" value={filter} onChange={(e) => setFilter(e.target.value)} />
        </div>
        {visible.length === 0 ? (
          <p className="py-8 text-center text-sm text-slate-500">Aucun bâtiment.</p>
        ) : (
          <table className="table-base">
            <thead>
              <tr>
                <th>Nom</th>
                <th>Adresse / référence</th>
                <th className="text-right">PDF</th>
                <th className="text-right">Matériaux</th>
                <th>Modifié</th>
                <th className="text-right">Actions</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((b) => (
                <tr key={b.id} className={b.deleting ? "bg-red-50" : undefined}>
                  <td>
                    {editingId === b.id ? (
                      <div className="flex gap-2">
                        <input className="input" value={editName} onChange={(e) => setEditName(e.target.value)} autoFocus
                          onKeyDown={(e) => {
                            if (e.key === "Enter") rename(b.id);
                            if (e.key === "Escape") setEditingId(null);
                          }} />
                        <button className="btn-primary" type="button" onClick={() => rename(b.id)}>OK</button>
                      </div>
                    ) : b.deleting ? (
                      <span className="font-medium text-red-700">{b.name} — suppression interrompue</span>
                    ) : (
                      <Link className="font-medium text-brand-700 hover:underline" href={`/batiments/${b.id}`}>
                        {b.name}
                      </Link>
                    )}
                  </td>
                  <td className="text-slate-600">
                    {b.address ?? "—"}
                    {b.reference ? <span className="block text-xs text-slate-400">{b.reference}</span> : null}
                  </td>
                  <td className="text-right">{b.documentCount}</td>
                  <td className="text-right">{b.materialCount}</td>
                  <td className="text-slate-500">{formatDateTime(b.updated_at)}</td>
                  <td className="text-right whitespace-nowrap">
                    {!b.deleting && (
                      <button type="button" className="btn-ghost" onClick={() => { setEditingId(b.id); setEditName(b.name); }}>
                        Renommer
                      </button>
                    )}
                    <button type="button" className="btn-ghost text-red-700" onClick={() => setToDelete(b)}>
                      {b.deleting ? "Relancer la suppression" : "Supprimer"}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      {toDelete && (
        <DeleteBuildingDialog
          building={toDelete}
          documentCount={toDelete.documentCount}
          materialCount={toDelete.materialCount}
          onClose={() => setToDelete(null)}
          onDeleted={() => {
            setToDelete(null);
            router.push("/");
            router.refresh();
          }}
        />
      )}
    </div>
  );
}
