import "server-only";

import { createClient, type SupabaseClient } from "@supabase/supabase-js";
import { publicEnv, serverEnv } from "@/lib/env";

/**
 * Client service_role : contourne les RLS. À n'utiliser que dans des routes serveur
 * APRÈS avoir vérifié l'identité et la propriété avec le client utilisateur.
 */
export function getAdminSupabase(): SupabaseClient {
  return createClient(publicEnv.supabaseUrl(), serverEnv.serviceRoleKey(), {
    auth: { persistSession: false, autoRefreshToken: false },
  });
}
