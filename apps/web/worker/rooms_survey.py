"""Pièces visitées et non visitées, lues dans la partie « éléments de repérage » du rapport.

Formats rencontrés :
- tableau « Liste des locaux visités » (colonnes partie d'immeuble / locaux) ;
- tableau « Locaux non visités » (colonnes locaux / motifs) ;
- tableau « Locaux visités | Zones non accessibles | Remarques » ;
- texte « Locaux et parties d'immeubles concernés ou impactés : Bâtiment : pièce, pièce… » ;
- texte « Locaux et parties d'immeubles bâtis non visités » (Désignation / Justification).
Rien n'est inventé : une pièce n'est retenue que si elle est écrite dans l'une de ces parties.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

import pymupdf

from .text_utils import norm, shorten

_EMPTY = re.compile(r"^[\s\-/–—.]*$|^(n[ée]ant|aucun|sans\s+objet|non\s+concern[ée])\.?$", re.IGNORECASE)
_SECTION = re.compile(r"^\s*(?:\d{1,2}(?:\.\d+)*\.?|[IVX]+\.|[a-h]\))\s+\S")
_VISITED_TEXT = re.compile(r"locaux\s+et\s+parties\s+d['’]\s*immeubles?\s+concern[ée]s(?:\s+ou\s+impact[ée]s)?\s*:?", re.IGNORECASE)
_NOT_VISITED_TEXT = re.compile(r"locaux\s+et\s+parties\s+d['’]\s*immeubles?\s+(?:b[aâ]tis\s+)?non\s+visit[ée]s", re.IGNORECASE)
_REASON = re.compile(r"non\s+(?:visible|accessible|visit)|absence\s+de|inaccessible|ferm[ée]|refus|danger|encombr|"
                     r"pas\s+d['’]\s*acc[eè]s|cl[ée]s?\b|occup[ée]", re.IGNORECASE)
_HEAD_ROOM = re.compile(r"^(liste\s+des\s+)?(locaux|pi[eè]ces)(\s+visit[ée]s)?$", re.IGNORECASE)
_HEAD_LEVEL = re.compile(r"partie|niveau|[ée]tage|b[aâ]timent|immeuble|localisation", re.IGNORECASE)
_HEAD_NOT = re.compile(r"non\s+visit|non\s+accessible", re.IGNORECASE)
_HEAD_REASON = re.compile(r"motif|justification|raison|remarque", re.IGNORECASE)


@dataclass
class SurveyRoom:
    name: str
    level: str | None
    visited: bool
    note: str | None
    page: int
    excerpt: str


def _clean(cell: Any) -> str:
    return re.sub(r"\s+", " ", str(cell or "")).strip()


def _from_tables(page: pymupdf.Page, number: int) -> list[SurveyRoom]:
    found: list[SurveyRoom] = []
    try:
        tables = page.find_tables().tables
    except Exception:  # noqa: BLE001
        return found
    for table in tables:
        rows = [[_clean(c) for c in r] for r in table.extract()]
        if len(rows) < 2:
            continue
        head = rows[0]
        not_col = next((i for i, h in enumerate(head) if _HEAD_NOT.search(h)), None)
        room_col = next((i for i, h in enumerate(head) if _HEAD_ROOM.match(h) or re.search(r"locaux\s+visit", h, re.I)), None)
        reason_col = next((i for i, h in enumerate(head) if _HEAD_REASON.search(h)), None)
        level_col = next((i for i, h in enumerate(head) if i not in (room_col, not_col) and _HEAD_LEVEL.search(h)), None)
        if room_col is None and not_col is None:
            continue
        for r in rows[1:]:
            level = r[level_col] if level_col is not None and level_col < len(r) else None
            reason = r[reason_col] if reason_col is not None and reason_col < len(r) else None
            if room_col is not None and room_col < len(r) and not _EMPTY.match(r[room_col]):
                found.append(SurveyRoom(shorten(r[room_col], 200), level or None, True, None, number,
                                        shorten(" | ".join(c for c in r if c), 300)))
            if not_col is not None and not_col < len(r) and not _EMPTY.match(r[not_col]):
                note = reason if reason and not _EMPTY.match(reason) else None
                found.append(SurveyRoom(shorten(r[not_col], 200), level or None, False, note, number,
                                        shorten(" | ".join(c for c in r if c), 300)))
    return found


def _section_lines(lines: list[tuple[int, str]], start: int) -> list[tuple[int, str]]:
    out = []
    for page, line in lines[start + 1:start + 120]:
        if _SECTION.match(line) or re.match(r"^\s*attention\b", line, re.IGNORECASE):
            break
        out.append((page, line))
    return out


def _cells(line: str) -> list[str]:
    return [re.sub(r"\s+", " ", c).strip() for c in re.split(r"\s{3,}", line) if c.strip()]


def _room_name(text: str) -> str:
    return re.sub(r"^(local|pi[eè]ce|zone)\s*:\s*", "", text, flags=re.I).strip(" ,;.-")


def _from_text(pages: dict[int, str]) -> list[SurveyRoom]:
    # Les colonnes sont séparées par 3 espaces ou plus : on garde la ligne brute pour les découper en cellules
    lines = [(n, unicodedata.normalize("NFKC", l).rstrip()) for n, t in sorted(pages.items())
             for l in (t or "").splitlines() if l.strip()]
    found: list[SurveyRoom] = []
    for i, (page, line) in enumerate(lines):
        if _VISITED_TEXT.search(line) and not re.search(r"non\s+visit", line, re.I):
            # « Bâtiment : pièce, pièce, … » : un groupe commence en début de ligne, la suite continue le groupe
            groups: list[list[str]] = []
            for _, l in _section_lines(lines, i):
                flat = re.sub(r"\s+", " ", l).strip()
                head = re.match(r"^([^,:]{1,40}?)\s*:\s*(.*)$", flat)
                if head:
                    groups.append([head.group(1).strip(), head.group(2)])
                elif groups:
                    groups[-1][1] += " " + flat
            for level, rooms in groups:
                for name in re.split(r",\s*", rooms):
                    name = re.sub(r"[\s\-]+$", "", name.strip(" ,;."))
                    if name and not _EMPTY.match(name):
                        found.append(SurveyRoom(shorten(name, 200), level or None, True, None, page,
                                                shorten(f"{level} : {name}", 300)))
        elif _NOT_VISITED_TEXT.search(line):
            # Tableau Désignation | Justification : une ligne à deux cellules ouvre un local, les lignes à une
            # cellule continuent la justification
            entries: list[list[Any]] = []
            body = []
            for p, l in _section_lines(lines, i):
                cells = [c for c in _cells(l) if not re.match(r"^(d[ée]signation|justification)$", c, re.I)]
                if cells and not re.match(r"^les\s+ouvrages\s+suivants", cells[0], re.I):
                    body.append((p, cells))
            # Sans colonnes repérables (une cellule par ligne) : désignation puis justification, en alternance
            columns = any(len(c) >= 2 for _, c in body)
            for p, cells in body:
                starts = (len(cells) >= 2 and not cells[0][:1].islower()) if columns else (
                    (not entries or entries[-1][2]) and not cells[0][:1].islower() and not _REASON.search(cells[0])
                    and (len(cells[0]) <= 40 or re.match(r"^(local|pi[eè]ce|zone)\s*:", cells[0], re.I)))
                if starts and not columns:
                    entries.append([p, _room_name(cells[0]), ""])
                elif starts:
                    entries.append([p, _room_name(cells[0]), " ".join(cells[1:])])
                elif entries:
                    entries[-1][2] += " " + " ".join(cells)
                elif not _REASON.search(cells[0]):
                    entries.append([p, _room_name(cells[0]), ""])
            for p, name, note in entries:
                if not name or _EMPTY.match(name):
                    continue
                note = shorten(note.strip(), 400) or None
                found.append(SurveyRoom(shorten(name, 200), None, False, note, p, shorten(f"{name} | {note or ''}", 300)))
    return found


def survey_rooms(pdf: pymupdf.Document | None, pages: dict[int, str]) -> list[SurveyRoom]:
    """Pièces visitées / non visitées citées dans le rapport, une fois chacune (la mention « non visitée » l'emporte)."""
    found = _from_text(pages)
    if pdf is not None:
        for n, text in sorted(pages.items()):
            if n <= pdf.page_count and re.search(r"visit|non\s+accessible", text or "", re.IGNORECASE):
                found.extend(_from_tables(pdf[n - 1], n))
    unique: dict[str, SurveyRoom] = {}
    for r in found:
        key = norm(r.name)
        if not key:
            continue
        old = unique.get(key)
        if old is None or (old.visited and not r.visited):
            unique[key] = r
    return list(unique.values())
