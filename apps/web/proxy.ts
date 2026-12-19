import type { NextRequest } from "next/server";
import { updateSession } from "@/lib/supabase/proxy";

export async function proxy(request: NextRequest) {
  return updateSession(request);
}

export const config = {
  // /api/pipeline_tick est la fonction Python Vercel : elle vérifie elle-même le jeton de session.
  matcher: ["/((?!_next/static|_next/image|favicon.ico|api/pipeline_tick|.*\\.(?:svg|png|jpg|jpeg|gif|webp)$).*)"],
};
