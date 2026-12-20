"use client";

import { useEffect, useState } from "react";
import { getBrowserSupabase } from "@/lib/supabase/client";

const IDLE_CHECK_MS = 10_000; // vérification de la file quand rien ne tourne
const RETRY_AFTER_ERROR_MS = 20_000;
// Lecteurs en parallèle : chacun appelle la fonction Vercel de son côté. La file SQL (SKIP LOCKED) donne
// une tâche différente à chacun ; les passes d'un même rapport restent dans l'ordre (la passe suivante
// n'est planifiée qu'une fois la précédente terminée).
const PARALLEL_READERS = 3;
const BUSY_RECHECK_MS = 4_000;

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
 * Trois lecteurs tournent en parallèle (et plusieurs onglets peuvent tourner) : la file SQL empêche tout double traitement.
 */
export function PipelineDriver() {
  const [state, setState] = useState<"idle" | "working" | "error">("idle");
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    let stopped = false;
    const timers = new Set<ReturnType<typeof setTimeout>>();
    // État de chaque lecteur : l'indicateur montre une erreur s'il y en a une, sinon « en cours » si l'un travaille.
    const states: ("idle" | "working" | "error")[] = Array(PARALLEL_READERS).fill("idle");
    const messages: (string | null)[] = Array(PARALLEL_READERS).fill(null);
    const publish = () => {
      const errorAt = states.indexOf("error");
      setState(errorAt >= 0 ? "error" : states.includes("working") ? "working" : "idle");
      setMessage(errorAt >= 0 ? messages[errorAt] : null);
    };

    function startReader(index: number) {
      const schedule = (ms: number) => {
        if (stopped) return;
        const timer = setTimeout(() => {
          timers.delete(timer);
          void loop();
        }, ms);
        timers.add(timer);
      };
      const set = (s: "idle" | "working" | "error", msg: string | null = null) => {
        states[index] = s;
        messages[index] = msg;
        publish();
      };

      async function loop() {
        if (stopped) return;
        try {
          if (!(await hasPendingWork())) {
            set("idle");
            schedule(IDLE_CHECK_MS);
            return;
          }
          set("working");
          const result = await tick();
          if (result.error) {
            set("error", result.error);
            schedule(RETRY_AFTER_ERROR_MS);
            return;
          }
          // Du travail a été fait ou le budget de temps est atteint : on relance aussitôt.
          // Sinon (file vide pour ce lecteur, lots en attente de nouvel essai), on attend avant de revérifier.
          if (result.more || result.tasks + result.link_requests > 0) {
            schedule(0);
          } else {
            // Rien à prendre pour ce lecteur (les autres ont les tâches en cours) : il revérifie bientôt,
            // car la passe suivante est planifiée dès que la précédente se termine.
            schedule(BUSY_RECHECK_MS);
          }
        } catch (err) {
          set("error", err instanceof Error ? err.message : "Erreur réseau");
          schedule(RETRY_AFTER_ERROR_MS);
        }
      }

      // Démarrages décalés : les lecteurs ne réclament pas tous leur première tâche à la même milliseconde
      schedule(500 + index * 700);
    }

    for (let i = 0; i < PARALLEL_READERS; i++) startReader(i);
    return () => {
      stopped = true;
      for (const t of timers) clearTimeout(t);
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
