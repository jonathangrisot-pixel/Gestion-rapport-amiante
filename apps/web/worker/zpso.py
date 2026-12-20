"""Rapports organisés par ZPSO (zones présentant des similitudes d'ouvrages).

Dans ces rapports, chaque matériau figure plusieurs fois : tableaux de conclusion, liste des ZPSO,
fiche détaillée « ZPSO #n », récapitulatifs amiante / non amiante, bulletins. La fiche détaillée
est la seule source complète (description, localisation, n° d'échantillon, conclusion et sa base) :
on lit une ligne par fiche et rien d'autre, ce qui supprime les doublons à la source.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

from .text_utils import shorten

# Titre de la liste des ZPSO : présent dans tous les rapports de ce format
ZPSO_LIST_TITLE = re.compile(r"zones?\s+pr[ée]sentant\s+des\s+similitudes\s+d['’]\s*ouvrages?", re.IGNORECASE)
_HEADER = re.compile(r"^\s*ZPSO\s*#\s*(\d+)\s*$", re.MULTILINE)
_LOCALISATION = re.compile(r"^\s*Localisation\s*:\s*(.+)$", re.IGNORECASE | re.MULTILINE)
_SAMPLE = re.compile(r"^\s*(P\d{2,4})\s*$", re.MULTILINE)
_LAB_SAMPLE = re.compile(r"apr[èe]s\s+analyse\s+r[ée]f[ée]rence\s+[ée]chantillon\s+n\s*[°o]\s*(\w+)", re.IGNORECASE)
_PRIOR = re.compile(r"(PV\s+ant[ée]rieur\s+n[ée]gatif|pr[ée]l[èe]vement\s+ant[ée]rieur\s+positif)", re.IGNORECASE)
_PRIOR_DOC = re.compile(r"cf\.?\s*document\s*['‘’]([^'’]+)['’]\s*\(\s*num[ée]ro\s+de\s+pr[ée]l[èe]vement\s+sur\s+rapport\s*:\s*([\w\-]+)",
                        re.IGNORECASE)
_JUDGEMENT = re.compile(r"jugement|d[ée]cision\s+de\s+l['’]\s*op[ée]rateur|connaissance\s+de\s+l['’]\s*op[ée]rateur|"
                        r"mat[ée]riau\s+pr[ée]sum[ée]", re.IGNORECASE)
_TECH_DOC = re.compile(r"document\s+technique|fiche\s+technique|notice|marquage", re.IGNORECASE)
_PRESENT = re.compile(r"pr[ée]sence\s+d['’]\s*amiante", re.IGNORECASE)
_ABSENT = re.compile(r"absence\s+d['’]\s*amiante", re.IGNORECASE)
_FIBER = re.compile(r"fibres?\s+d['’]\s*amiante\s+de\s+type\s+([a-zéèêàç\- ,]+)", re.IGNORECASE)
# Lignes de mise en page des fiches (en-têtes de colonnes)
_LAYOUT = re.compile(r"^\s*(partie\s+inspect[ée]e\s*/\s*description|photo|n[°o]\s*[ée]ch\.?|conclusion|types?\s+de\s+fibres\s*:?)\s*$",
                     re.IGNORECASE)
_PAGE_MARK = re.compile(r"^<<<PAGE (\d+)>>>$")


def is_zpso_report(texts: list[str]) -> bool:
    """Format ZPSO : liste des ZPSO et au moins trois fiches « ZPSO #n »."""
    joined = "\n".join(texts)
    return bool(ZPSO_LIST_TITLE.search(joined)) and len(_HEADER.findall(joined)) >= 3


def _flatten(pages: dict[int, str]) -> str:
    return "\n".join(f"<<<PAGE {n}>>>\n{(t or '').replace(chr(160), ' ')}" for n, t in sorted(pages.items()))


def _fiche_blocks(pages: dict[int, str]) -> list[tuple[int, int, str]]:
    """(n° ZPSO, page de l'en-tête, texte) pour chaque fiche détaillée. Une fiche commence par une ligne
    « ZPSO #n » seule suivie d'une ligne « Localisation : » ; elle s'arrête à la fiche suivante."""
    lines = _flatten(pages).splitlines()
    starts: list[tuple[int, int, int]] = []
    page = 0
    for i, line in enumerate(lines):
        mark = _PAGE_MARK.match(line)
        if mark:
            page = int(mark.group(1))
            continue
        head = _HEADER.match(line)
        if not head:
            continue
        window = [l for l in lines[i + 1:i + 8] if not _PAGE_MARK.match(l)]
        if any(_LOCALISATION.match(l) for l in window):
            starts.append((i, int(head.group(1)), page))
    blocks = []
    for k, (i, number, page) in enumerate(starts):
        end = starts[k + 1][0] if k + 1 < len(starts) else min(len(lines), i + 80)
        body = [l for l in lines[i + 1:end] if not _PAGE_MARK.match(l)]
        # La dernière fiche s'arrête au titre de section suivant (« 16. Récapitulatif… »)
        cut = next((j for j, l in enumerate(body) if re.match(r"^\s*\d{1,2}\.\s+[A-ZÉ]", l)), len(body))
        blocks.append((number, page, "\n".join(body[:cut])))
    return blocks


def parse_fiche(number: int, page: int, body: str) -> dict[str, Any]:
    """Une ligne de matériau à partir d'une fiche ZPSO. Rien n'est supposé : ce qui manque reste « à vérifier »."""
    lines = [l.strip() for l in body.splitlines() if l.strip()]
    loc_index = next((i for i, l in enumerate(lines) if _LOCALISATION.match(l)), None)
    title = " ".join(lines[:loc_index]) if loc_index is not None else ""
    title = re.sub(r"\s*‐\s*", "-", title)
    category, _, material = title.partition(" / ")
    if not material:
        material, category = category, ""
    location = ""
    if loc_index is not None:
        location = _LOCALISATION.match(lines[loc_index]).group(1)
        # Suite de la localisation sur les lignes suivantes, jusqu'aux en-têtes de colonnes
        for l in lines[loc_index + 1:]:
            if _LAYOUT.match(l):
                break
            location += " - " + l
    location = re.sub(r"\s+", " ", location).strip(" -")
    building, _, room = location.partition(" : ")
    room = room or location

    flat = " ".join(lines)
    present, absent = bool(_PRESENT.search(flat)), bool(_ABSENT.search(flat))
    status = "AMIANTE" if present and not absent else "NON_AMIANTE" if absent and not present else "A_VERIFIER"

    sample = _SAMPLE.search(body)
    lab = _LAB_SAMPLE.search(flat)
    prior = _PRIOR.search(flat)
    prior_doc = _PRIOR_DOC.search(flat)
    uncertain = ["material_type"]
    justification = justification_ref = None
    sample_ref = lab_ref = None
    if lab or sample:
        mode = "ANALYSE"
        sample_ref = sample.group(1) if sample else None
        lab_ref = lab.group(1) if lab else None
        justification = f"Après analyse (échantillon {sample_ref or lab_ref})"
    elif prior:
        mode = "ANALYSE"
        if prior_doc:
            sample_ref = prior_doc.group(2)
            justification = f"{prior.group(1)} : rapport « {prior_doc.group(1).strip()} », prélèvement n° {prior_doc.group(2)}"
            justification_ref = f"Rapport antérieur {prior_doc.group(1).strip()}"
        else:
            justification = prior.group(1)
            uncertain.append("sample_ref")
    elif _JUDGEMENT.search(flat):
        mode = "JUGEMENT_PERSONNEL"
        justification = shorten(next((l for l in lines if _JUDGEMENT.search(l)), ""), 300)
    elif _TECH_DOC.search(flat):
        mode = "DOCUMENT_TECHNIQUE"
        justification = shorten(next((l for l in lines if _TECH_DOC.search(l)), ""), 300)
    else:
        mode = "A_VERIFIER"
        uncertain.append("conclusion_mode")
    if status == "A_VERIFIER":
        uncertain.append("status")
    if not material.strip():
        uncertain.append("material")

    fiber = _FIBER.search(flat)
    excerpt_parts = [f"ZPSO #{number}", title, f"Localisation : {location}" if location else "",
                     sample_ref or "", "Présence d'amiante" if status == "AMIANTE" else
                     "Absence d'amiante" if status == "NON_AMIANTE" else "", justification or ""]
    return {
        "material": shorten(unicodedata.normalize("NFKC", material).strip(), 300) or None,
        "material_type": shorten(unicodedata.normalize("NFKC", category).strip(), 120) or None,
        "location": shorten(location, 300) or None,
        "room": shorten(room.strip(), 200) or None,
        "sample_ref": sample_ref,
        "lab_ref": lab_ref,
        "status": status,
        "conclusion_mode": mode,
        "justification": justification,
        "justification_ref": justification_ref,
        "dossier_number": None,
        "fiber_type": fiber.group(1).strip(" ,") if fiber and status == "AMIANTE" else None,
        "source_page": page,
        "source_excerpt": shorten(" | ".join(p for p in excerpt_parts if p), 400),
        "_verified_fields": ["sample_ref", "lab_ref", "justification_ref"],
        "uncertain_fields": sorted(set(uncertain)),
        "_zpso": number,
        "_building_part": building.strip() or None,
    }


def zpso_rows(pages: dict[int, str], first: int, last: int) -> list[dict[str, Any]]:
    """Lignes des fiches dont l'en-tête est sur les pages first..last (pages suivantes fournies en contexte)."""
    rows = []
    seen: set[int] = set()
    for number, page, body in _fiche_blocks(pages):
        if first <= page <= last and number not in seen:
            seen.add(number)
            rows.append(parse_fiche(number, page, body))
    return rows


def zpso_numbers_listed(text: str) -> set[int]:
    """N° des ZPSO de la liste récapitulative (« ZPSO #n : description »), pour contrôler qu'aucune fiche ne manque."""
    return {int(m) for m in re.findall(r"ZPSO\s*#\s*(\d+)\s*:", text.replace(chr(160), " "))}
