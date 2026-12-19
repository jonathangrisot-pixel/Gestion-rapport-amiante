import "server-only";

import type { SupabaseClient, User } from "@supabase/supabase-js";
import { redirect } from "next/navigation";
import { serverEnv } from "@/lib/env";
import { getServerSupabase } from "@/lib/supabase/server";

export function isAllowedEmail(email: string | undefined | null): boolean {
  const allowed = serverEnv.allowedEmails();
  if (allowed.length === 0) return true;
  return !!email && allowed.includes(email.toLowerCase());
}

/** Pour les pages : redirige vers /login si non connecté. */
export async function requireUser(): Promise<{ supabase: SupabaseClient; user: User }> {
  const supabase = await getServerSupabase();
  const { data, error } = await supabase.auth.getUser();
  if (error || !data.user || !isAllowedEmail(data.user.email)) {
    redirect("/login");
  }
  return { supabase, user: data.user };
}

/** Pour les routes API : retourne null si non connecté. */
export async function getApiUser(): Promise<{ supabase: SupabaseClient; user: User } | null> {
  const supabase = await getServerSupabase();
  const { data, error } = await supabase.auth.getUser();
  if (error || !data.user || !isAllowedEmail(data.user.email)) return null;
  return { supabase, user: data.user };
}
