"use client";

import { useEffect, useState } from "react";
import { getBrowserSupabase } from "@/lib/supabase/client";

const IDLE_CHECK_MS = 10_000; // vérification de la file quand rien ne tourne
const RETRY_AFTER_ERROR_MS = 20_000;

type TickResult = { tasks: number; link_requests: number; more: boolean; error?: string };

async function hasPendingWork(): Promise<boolean> {
  const supabase = getBrowserSupabase();
  const [jobs, links] = await Promise.all([
    supabase.from("jobs").select("id", { head: true, count: "exact" }).in("status", ["queued", "running"]),
    supabase.from("pdf_link_requests").select("id", { head: true, count: "exact" }).in("status", ["pending", "running"]),
  ]);
  return (jobs.count ?? 0) > 0 || (links.count ?? 0) > 0;
}

async function tick(): Promise<TickResult> {
  const supabase = getBrowserSupabase();
  const { data } = await supabase.auth.getSession();
  const token = data.session?.access_token;
  if (!token) return { tasks: 0, link_requests: 0, more: false, error: "Session absente" };
  const res = await fetch("/api/pipeline_tick", {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
    cache: "no-store",
  });
  const body = (await res.json().catch(() => ({}))) as Partial<TickResult>;
  if (!res.ok) {
    return { tasks: 0, link_requests: 0, more: false, error: body.error ?? `Erreur ${res.status}` };
  }
  return { tasks: body.tasks ?? 0, link_requests: body.link_requests ?? 0, more: !!body.more };
}

/**
 * Fait avancer le traitement des PDF tant que l'application est ouverte : quand la file contient
 * du travail, appelle la fonction Vercel /api/pipeline_tick, qui exécute des lots puis rend la main.
 * Plusieurs onglets peuvent tourner en même temps : la file SQL empêche tout double traitement.
 */
export function PipelineDriver() {
  const [state, setState] = useState<"idle" | "working" | "error">("idle");
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | null = null;

    const schedule = (ms: number) => {
      if (!stopped) timer = setTimeout(loop, ms);
    };

    async function loop() {
      if (stopped) return;
      try {
        if (!(await hasPendingWork())) {
          setState("idle");
          setMessage(null);
          schedule(IDLE_CHECK_MS);
          return;
        }
        setState("working");
        const result = await tick();
        if (result.error) {
          setState("error");
          setMessage(result.error);
          schedule(RETRY_AFTER_ERROR_MS);
          return;
        }
        setMessage(null);
        // Du travail a été fait ou le budget de temps est atteint : on relance aussitôt.
        // Sinon (lots en attente de nouvel essai), on attend avant de revérifier.
        schedule(result.more || result.tasks + result.link_requests > 0 ? 0 : IDLE_CHECK_MS);
      } catch (err) {
        setState("error");
        setMessage(err instanceof Error ? err.message : "Erreur réseau");
        schedule(RETRY_AFTER_ERROR_MS);
      }
    }

    schedule(500);
    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
    };
  }, []);

  if (state === "idle") return null;
  return (
    <span
      className={`rounded px-2 py-0.5 text-xs ${state === "error" ? "bg-red-50 text-red-700" : "bg-brand-50 text-brand-700"}`}
      title={message ?? undefined}
    >
      {state === "error" ? `Traitement PDF en pause : ${message ?? "erreur"}` : "Traitement des PDF en cours… gardez l'appli ouverte"}
    </span>
  );
}
