import { createClient } from '@supabase/supabase-js';

const url = import.meta.env.VITE_SUPABASE_URL;
const anonKey = import.meta.env.VITE_SUPABASE_ANON_KEY;

export const isSupabaseConfigured = Boolean(url && anonKey);

let client = null;
if (isSupabaseConfigured) {
  try {
    client = createClient(url, anonKey);
  } catch (err) {
    console.warn('Supabase : initialisation impossible, mode local activé.', err);
  }
}

// null si Supabase n'est pas configuré : l'application fonctionne alors en mode local.
export const supabase = client;
