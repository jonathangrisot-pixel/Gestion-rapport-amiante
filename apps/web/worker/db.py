"""Accès Supabase (service_role) : file de tâches, tables, Storage."""
from __future__ import annotations

import hashlib
import logging
import os
import threading
from typing import Any

from supabase import Client, create_client

from .config import Settings

log = logging.getLogger(__name__)


class Database:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.client: Client = create_client(settings.supabase_url, settings.service_role_key)
        self._lock = threading.Lock()
        os.makedirs(settings.cache_dir, exist_ok=True)

    # ------------------------------------------------------------------ file
    def rpc(self, fn: str, params: dict[str, Any]) -> Any:
        with self._lock:
            return self.client.rpc(fn, params).execute().data

    def claim_task(self) -> dict[str, Any] | None:
        rows = self.rpc(
            "claim_next_task",
            {"p_worker_id": self.settings.worker_id, "p_lease_seconds": self.settings.lease_seconds},
        )
        return rows[0] if rows else None

    def heartbeat(self, task_id: str) -> bool:
        return bool(self.rpc("heartbeat_task", {"p_task_id": task_id, "p_worker_id": self.settings.worker_id}))

    def complete_task(self, task_id: str, result: dict[str, Any]) -> bool:
        return bool(
            self.rpc(
                "complete_task",
                {"p_task_id": task_id, "p_worker_id": self.settings.worker_id, "p_result": result},
            )
        )

    def fail_task(self, task_id: str, error: str, retryable: bool = True) -> str | None:
        return self.rpc(
            "fail_task",
            {
                "p_task_id": task_id,
                "p_worker_id": self.settings.worker_id,
                "p_error": error[:4000],
                "p_retryable": retryable,
            },
        )

    def claim_link_request(self) -> dict[str, Any] | None:
        rows = self.rpc(
            "claim_pdf_link_request",
            {"p_worker_id": self.settings.worker_id, "p_lease_seconds": self.settings.lease_seconds},
        )
        return rows[0] if rows else None

    def finish_link_request(
        self, req_id: str, ok: bool, result: dict[str, Any] | None, result_path: str | None, error: str | None
    ) -> bool:
        return bool(
            self.rpc(
                "finish_pdf_link_request",
                {
                    "p_id": req_id,
                    "p_worker_id": self.settings.worker_id,
                    "p_ok": ok,
                    "p_result": result,
                    "p_result_path": result_path,
                    "p_error": error,
                },
            )
        )

    # ---------------------------------------------------------------- tables
    def table(self, name: str):
        return self.client.table(name)

    def select(self, name: str, columns: str = "*", **filters: Any) -> list[dict[str, Any]]:
        query = self.client.table(name).select(columns)
        for key, value in filters.items():
            query = query.eq(key, value)
        rows: list[dict[str, Any]] = []
        start = 0
        page = 1000
        while True:
            data = query.range(start, start + page - 1).execute().data or []
            rows.extend(data)
            if len(data) < page:
                return rows
            start += page

    def insert_many(self, name: str, rows: list[dict[str, Any]], chunk: int = 500) -> list[dict[str, Any]]:
        inserted: list[dict[str, Any]] = []
        for i in range(0, len(rows), chunk):
            data = self.client.table(name).insert(rows[i : i + chunk]).execute().data or []
            inserted.extend(data)
        return inserted

    def upsert_many(self, name: str, rows: list[dict[str, Any]], on_conflict: str, chunk: int = 200) -> None:
        for i in range(0, len(rows), chunk):
            self.client.table(name).upsert(rows[i : i + chunk], on_conflict=on_conflict).execute()

    def get_document(self, document_id: str) -> dict[str, Any]:
        rows = self.client.table("documents").select("*").eq("id", document_id).limit(1).execute().data
        if not rows:
            raise LookupError(f"Document {document_id} introuvable (supprimé ?)")
        return rows[0]

    def building_exists(self, building_id: str) -> bool:
        rows = (
            self.client.table("buildings").select("id, deleting").eq("id", building_id).limit(1).execute().data
        )
        return bool(rows) and not rows[0]["deleting"]

    # --------------------------------------------------------------- storage
    def download(self, bucket: str, path: str) -> bytes:
        return self.client.storage.from_(bucket).download(path)

    def upload(self, bucket: str, path: str, data: bytes, content_type: str) -> None:
        self.client.storage.from_(bucket).upload(
            path, data, {"content-type": content_type, "upsert": "true"}
        )

    def remove(self, bucket: str, paths: list[str]) -> None:
        if paths:
            self.client.storage.from_(bucket).remove(paths)

    def cached_pdf(self, document: dict[str, Any]) -> str:
        """Télécharge le PDF une seule fois par worker (cache disque)."""
        key = hashlib.sha1(f"{document['id']}:{document.get('sha256') or ''}".encode()).hexdigest()
        target = os.path.join(self.settings.cache_dir, f"{key}.pdf")
        if not os.path.exists(target):
            data = self.download("pdfs", document["storage_path"])
            tmp = f"{target}.part"
            with open(tmp, "wb") as fh:
                fh.write(data)
            os.replace(tmp, target)
            self._prune_cache()
        return target

    def _prune_cache(self, keep: int = 20) -> None:
        files = [os.path.join(self.settings.cache_dir, f) for f in os.listdir(self.settings.cache_dir)]
        files = [f for f in files if f.endswith(".pdf")]
        files.sort(key=os.path.getmtime, reverse=True)
        for old in files[keep:]:
            try:
                os.remove(old)
            except OSError:
                log.warning("Impossible de supprimer %s du cache", old)
