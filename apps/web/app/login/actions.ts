"use server";

import { redirect } from "next/navigation";
import { isAllowedEmail } from "@/lib/auth";
import { getServerSupabase } from "@/lib/supabase/server";

export interface LoginState {
  error: string | null;
}

export async function signIn(_prev: LoginState, formData: FormData): Promise<LoginState> {
  const email = String(formData.get("email") ?? "").trim();
  const password = String(formData.get("password") ?? "");
  if (!email || !password) return { error: "E-mail et mot de passe obligatoires." };
  if (!isAllowedEmail(email)) return { error: "Ce compte n'est pas autorisé sur cette application." };

  const supabase = await getServerSupabase();
  const { error } = await supabase.auth.signInWithPassword({ email, password });
  if (error) return { error: "Identifiants invalides." };

  redirect("/");
}
