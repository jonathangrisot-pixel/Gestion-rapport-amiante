from __future__ import annotations

import os
import socket
from dataclasses import dataclass

try:  # python-dotenv n'est utile qu'en local (fichier .env) ; absent sur Vercel
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None
if load_dotenv is not None:
    load_dotenv()


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "oui", "on"}


def _int(name: str, default: int) -> int:
    raw = os.getenv(name)
    try:
        return int(raw) if raw and raw.strip() else default
    except ValueError:
        return default


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Variable d'environnement manquante : {name} (voir apps/worker/.env.example)")
    return value


@dataclass(frozen=True)
class Settings:
    supabase_url: str
    service_role_key: str
    worker_id: str
    poll_seconds: int
    lease_seconds: int
    ocr_enabled: bool
    ocr_language: str
    ocr_min_native_chars: int
    anthropic_api_key: str | None
    claude_model: str
    claude_effort: str
    cache_dir: str

    @property
    def llm_enabled(self) -> bool:
        return bool(self.anthropic_api_key)


def load_settings() -> Settings:
    url = os.getenv("SUPABASE_URL") or os.getenv("NEXT_PUBLIC_SUPABASE_URL") or ""
    if not url.strip():
        raise RuntimeError("Variable d'environnement manquante : SUPABASE_URL")
    return Settings(
        supabase_url=url.strip(),
        service_role_key=_required("SUPABASE_SERVICE_ROLE_KEY"),
        worker_id=os.getenv("WORKER_ID", "").strip() or f"worker-{socket.gethostname()}",
        poll_seconds=max(1, _int("WORKER_POLL_SECONDS", 5)),
        lease_seconds=max(60, _int("WORKER_LEASE_SECONDS", 600)),
        ocr_enabled=_bool("OCR_ENABLED", True),
        ocr_language=os.getenv("OCR_LANGUAGE", "fra").strip() or "fra",
        ocr_min_native_chars=max(0, _int("OCR_MIN_NATIVE_CHARS", 40)),
        anthropic_api_key=(os.getenv("ANTHROPIC_API_KEY") or "").strip() or None,
        claude_model=os.getenv("CLAUDE_MODEL", "claude-opus-5-5").strip() or "claude-opus-5-5",
        claude_effort=os.getenv("CLAUDE_EFFORT", "high").strip() or "high",
        cache_dir=os.getenv("WORKER_CACHE_DIR", "/tmp/amiante-worker-cache"),
    )
