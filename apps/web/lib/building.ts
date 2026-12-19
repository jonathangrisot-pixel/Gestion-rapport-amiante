import "server-only";

import { notFound } from "next/navigation";
import { requireUser } from "@/lib/auth";
import type { Building } from "@/lib/types";

export async function loadBuilding(id: string) {
  const { supabase, user } = await requireUser();
  const { data, error } = await supabase.from("buildings").select("*").eq("id", id).maybeSingle();
  if (error) throw new Error(error.message);
  if (!data) notFound();
  return { supabase, user, building: data as Building };
}
