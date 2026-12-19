"""Boucle principale du worker : réclame une tâche, l'exécute, rend compte. Reprise sur erreur intégrée."""
from __future__ import annotations

import logging
import signal
import threading
import time
import traceback
from typing import Any

import anthropic

from .config import load_settings
from .context import WorkerContext
from .db import Database
from .errors import CancelledError, PermanentError
from .handlers import HANDLERS
from .llm import ClaudeClient
from .pdf_links import process_link_request

log = logging.getLogger("worker")
_stop = threading.Event()


def _install_signals() -> None:
    def handler(signum: int, _frame: Any) -> None:
        log.info("Signal %s reçu : arrêt après la tâche en cours", signum)
        _stop.set()

    signal.signal(signal.SIGINT, handler)
    signal.signal(signal.SIGTERM, handler)


class Heartbeat(threading.Thread):
    """Prolonge le bail de la tâche pendant les traitements longs."""

    def __init__(self, db: Database, task_id: str, every: float) -> None:
        super().__init__(daemon=True)
        self.db, self.task_id, self.every = db, task_id, every
        self.done = threading.Event()

    def run(self) -> None:
        while not self.done.wait(self.every):
            try:
                if not self.db.heartbeat(self.task_id):
                    return
            except Exception as exc:  # noqa: BLE001
                log.warning("Heartbeat en échec : %s", exc)


def run_task(ctx: WorkerContext, task: dict[str, Any]) -> None:
    db = ctx.db
    label = f"tâche {task['id']} (passe {task['pass_number']}, pages {task.get('page_from')}-{task.get('page_to')})"
    handler = HANDLERS.get(int(task["pass_number"]))
    if handler is None:
        db.fail_task(task["id"], f"Aucun gestionnaire pour la passe {task['pass_number']}", retryable=False)
        return
    ctx.task = task
    beat = Heartbeat(db, task["id"], max(15, ctx.settings.lease_seconds / 4))
    beat.start()
    started = time.monotonic()
    try:
        result = handler(ctx, task)
        result["duration_s"] = round(time.monotonic() - started, 1)
        if db.complete_task(task["id"], result):
            log.info("%s terminée : %s", label, result)
        else:
            log.warning("%s : résultat ignoré (tâche annulée ou reprise)", label)
    except CancelledError as exc:
        log.warning("%s interrompue : %s", label, exc)
    except PermanentError as exc:
        log.error("%s en échec définitif : %s", label, exc)
        db.fail_task(task["id"], str(exc), retryable=False)
    except LookupError as exc:
        log.error("%s : %s", label, exc)
        db.fail_task(task["id"], str(exc), retryable=False)
    except (anthropic.RateLimitError, anthropic.APIStatusError, anthropic.APIConnectionError) as exc:
        log.warning("%s : erreur temporaire API Claude : %s", label, exc)
        db.fail_task(task["id"], f"Erreur temporaire API Claude : {exc}", retryable=True)
    except Exception as exc:  # noqa: BLE001 - toute autre erreur est réessayée (backoff SQL)
        log.exception("%s en erreur", label)
        db.fail_task(task["id"], f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=5)}", retryable=True)
    finally:
        beat.done.set()
        ctx.task = None


def run_link_request(db: Database, req: dict[str, Any]) -> None:
    try:
        process_link_request(db, req)
        log.info("Hyperliens PDF %s générés", req["id"])
    except Exception as exc:  # noqa: BLE001
        log.exception("Hyperliens PDF %s en erreur", req["id"])
        db.finish_link_request(req["id"], False, None, None, f"{type(exc).__name__}: {exc}")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = load_settings()
    db = Database(settings)
    llm = ClaudeClient(settings) if settings.llm_enabled else None
    ctx = WorkerContext(db=db, settings=settings, llm=llm)
    _install_signals()
    log.info(
        "Worker %s démarré (OCR=%s, Claude=%s)",
        settings.worker_id,
        settings.ocr_enabled,
        settings.claude_model if llm else "désactivé (extraction par règles)",
    )
    while not _stop.is_set():
        try:
            task = db.claim_task()
            if task:
                run_task(ctx, task)
                continue
            req = db.claim_link_request()
            if req:
                run_link_request(db, req)
                continue
        except Exception as exc:  # noqa: BLE001 - coupure réseau, Supabase indisponible...
            log.warning("Boucle : %s (nouvel essai dans %ss)", exc, settings.poll_seconds)
        _stop.wait(settings.poll_seconds)
    log.info("Worker arrêté")


if __name__ == "__main__":
    main()
