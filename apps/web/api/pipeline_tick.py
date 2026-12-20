"""Fonction Vercel (Python) : exécute le pipeline PDF par petits lots, sans worker à installer.

L'application l'appelle tant qu'un traitement est en cours (composant PipelineDriver).
Chaque appel :
  1. vérifie le jeton de session Supabase de l'utilisateur (en-tête Authorization) et la liste ALLOWED_EMAILS ;
  2. réclame et exécute des tâches de la file SQL (même code que le worker Docker) jusqu'à
     épuisement de la file ou du budget de temps ;
  3. répond en JSON : nombre de tâches traitées et s'il reste du travail réclamable.

La file SQL (FOR UPDATE SKIP LOCKED, baux, reprise sur erreur) garantit qu'une tâche n'est jamais
exécutée deux fois en parallèle, même si plusieurs onglets appellent cette fonction en même temps.
"""
from __future__ import annotations

import hmac
import json
import logging
import os
import sys
import time
import uuid
from http.server import BaseHTTPRequestHandler
from typing import Any

# Le paquet « worker » est à la racine du projet Vercel (apps/web/worker).
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

# Réglages propres à l'exécution sur Vercel (surchargeables par variables d'environnement).
os.environ.setdefault("OCR_ENABLED", "false")  # Tesseract n'est pas disponible sur Vercel
os.environ.setdefault("WORKER_LEASE_SECONDS", "360")  # > durée max de la fonction : reprise rapide si coupure
os.environ.setdefault("WORKER_CACHE_DIR", "/tmp/amiante-worker-cache")
os.environ["WORKER_ID"] = f"vercel-{uuid.uuid4().hex[:10]}"

from worker.config import load_settings  # noqa: E402
from worker.context import WorkerContext  # noqa: E402
from worker.db import Database  # noqa: E402
from worker.llm import ClaudeClient  # noqa: E402
from worker.main import run_link_request, run_task  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
log = logging.getLogger("pipeline_tick")

# Budget de temps par appel : on ne démarre plus de nouvelle tâche au-delà.
# La fonction est limitée à 300 s (vercel.json) ; une tâche démarrée peut encore durer.
TIME_BUDGET_S = float(os.getenv("PIPELINE_TICK_BUDGET_SECONDS", "150"))
MAX_TASKS_PER_CALL = int(os.getenv("PIPELINE_TICK_MAX_TASKS", "50"))


def _allowed_emails() -> list[str]:
    return [e.strip().lower() for e in (os.getenv("ALLOWED_EMAILS") or "").split(",") if e.strip()]


def _cron_authorized(db: Database, value: str | None) -> bool:
    """Appel de pg_cron (lecture côté serveur) : secret tiré au hasard dans la base, lisible par la clé service seule."""
    if not value:
        return False
    try:
        rows = db.client.table("pipeline_cron_secret").select("secret").limit(1).execute().data or []
    except Exception:  # noqa: BLE001 - table absente : pas d'appel serveur possible
        return False
    return bool(rows) and len(value) >= 32 and hmac.compare_digest(value, rows[0]["secret"])


def _authorize(db: Database, auth_header: str | None) -> tuple[bool, str]:
    if not auth_header or not auth_header.lower().startswith("bearer "):
        return False, "Jeton de session manquant"
    token = auth_header.split(" ", 1)[1].strip()
    if not token:
        return False, "Jeton de session manquant"
    try:
        res = db.client.auth.get_user(token)
    except Exception as exc:  # noqa: BLE001 - jeton expiré, invalide...
        return False, f"Session invalide : {type(exc).__name__}"
    user = getattr(res, "user", None)
    if user is None:
        return False, "Session invalide"
    allowed = _allowed_emails()
    email = (getattr(user, "email", None) or "").lower()
    if allowed and email not in allowed:
        return False, "Utilisateur non autorisé"
    return True, email


def run_tick(settings: Any, db: Database) -> dict[str, Any]:
    llm = ClaudeClient(settings) if settings.llm_enabled else None
    ctx = WorkerContext(db=db, settings=settings, llm=llm)
    started = time.monotonic()
    tasks = links = 0
    more = False
    while True:
        if time.monotonic() - started > TIME_BUDGET_S or tasks + links >= MAX_TASKS_PER_CALL:
            more = True  # budget atteint : il reste peut-être du travail
            break
        task = db.claim_task()
        if task:
            run_task(ctx, task)
            tasks += 1
            continue
        req = db.claim_link_request()
        if req:
            run_link_request(db, req)
            links += 1
            continue
        break  # plus rien de réclamable maintenant (file vide ou tâches en attente de nouvel essai)
    return {
        "tasks": tasks,
        "link_requests": links,
        "more": more,
        "duration_s": round(time.monotonic() - started, 1),
        "worker_id": settings.worker_id,
    }


class handler(BaseHTTPRequestHandler):
    def _send(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802 - nom imposé par BaseHTTPRequestHandler
        try:
            settings = load_settings()
            db = Database(settings)
            if _cron_authorized(db, self.headers.get("X-Pipeline-Cron")):
                ok, info = True, "pg_cron"
            else:
                ok, info = _authorize(db, self.headers.get("Authorization"))
            if not ok:
                self._send(401, {"error": info})
                return
            result = run_tick(settings, db)
            self._send(200, result)
        except Exception as exc:  # noqa: BLE001
            log.exception("pipeline_tick en erreur")
            self._send(500, {"error": f"{type(exc).__name__}: {exc}"})

    def do_GET(self) -> None:  # noqa: N802
        self._send(405, {"error": "Utilisez POST"})
