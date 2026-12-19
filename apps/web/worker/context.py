from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .config import Settings
from .db import Database
from .errors import CancelledError
from .llm import ClaudeClient


@dataclass
class WorkerContext:
    db: Database
    settings: Settings
    llm: ClaudeClient | None
    task: dict[str, Any] | None = None

    def keepalive(self) -> None:
        """Prolonge le bail de la tâche en cours ; lève CancelledError si elle a été annulée/reprise."""
        if self.task is None:
            return
        if not self.db.heartbeat(self.task["id"]):
            raise CancelledError("Tâche annulée ou reprise par un autre worker")

    def log_anomaly(self, rows: list[dict[str, Any]]) -> None:
        if rows:
            self.db.insert_many("anomalies", rows)
