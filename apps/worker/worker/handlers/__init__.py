"""Gestionnaires des passes du pipeline (clé = numéro de passe)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .audit import run_audit
from .extract import run_extract
from .inventory import run_inventory
from .prepare import run_prepare

Handler = Callable[[Any, dict[str, Any]], dict[str, Any]]

HANDLERS: dict[int, Handler] = {
    0: run_prepare,
    1: run_extract,
    2: run_inventory,
    3: run_audit,
}
