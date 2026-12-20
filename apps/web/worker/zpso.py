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
_PRIOR = re.compile(r"(PV\s+ant[ée]rieur\s+n[ée]gatif|pr[ée]l[èe]vement\s+ant[ée]rieur\s+positif)", re.IGNORECASE)
_PRIOR_DOC = re.compile(r"cf\.?\s*document\s*['‘’]([^'’]+)['’]\s*\(\s*num[ée]ro\s+de\s+pr[ée]l[èe]vement\s+sur\s+rapport\s*:\s*([\w\-]+)",
                        re.IGNORECASE)
_JUDGEMENT = re.compile(r"jugement|d[ée]cision\s+de\s+l['’]\s*op[ée]rateur|connaissance\s+de\s+l['’]\s*op[ée]rateur|"
                        r"mat[ée]riau\s+pr[ée]sum[ée]", re.IGNORECASE)
_TECH_DOC = re.compile(r"document\s+technique|fiche\s+technique|notice|marquage", re.IGNORECASE)
_PRESENT = re.compile(r"pr[ée]sence\s+d['’]\s*amiante", re.IGNORECASE)
_ABSENT = re.compile(r"absence\s+d['’]\s*amiante", re.IGNORECASE)
_FIBER = re.compile(r"fibres?\s+d['’]\s*amiante\s+de\s+type\s+((?:chrysotile|amosite|crocidolite|tr[ée]molite|actinolite|"
                    r"anthophyllite)(?:\s*(?:,|et)\s*(?:chrysotile|amosite|crocidolite|tr[ée]molite|actinolite|anthophyllite))*)",
                    re.IGNORECASE)
# Lignes de mise en page des fiches (en-têtes de colonnes)
_LAYOUT = re.compile(r"^\s*(partie\s+inspect[ée]e\s*/\s*description|photo|n[°o]\s*[ée]ch\.?|conclusion|types?\s+de\s+fibres\s*:?)\s*$",
                     re.IGNORECASE)


def is_zpso_report(texts: list[str]) -> bool:
    """Format ZPSO : liste des ZPSO et au moins trois fiches « ZPSO #n »."""
    joined = "\n".join(texts)
    return bool(ZPSO_LIST_TITLE.search(joined)) and len(_HEADER.findall(joined)) >= 3


def _cells(line: str) -> list[str]:
    """Cellules d'une ligne de texte mis en page (colonnes séparées par 3 espaces ou plus)."""
    return [c for c in re.split(r"\s{3,}", line.replace(chr(160), " ").strip()) if c]


def _lines(pages: dict[int, str]) -> list[tuple[int, list[str]]]:
    out = []
    for n, t in sorted(pages.items()):
        for line in unicodedata.normalize("NFKC", t or "").splitlines():
            cells = _cells(line)
            if cells:
                out.append((n, cells))
    return out


_FICHE_HEAD = re.compile(r"^ZPSO\s*#\s*(\d+)$")
_TITLE_LINE = re.compile(r"\S\s/\s\S")
_SECTION_TITLE = re.compile(r"^\d{1,2}\.\s+[A-ZÉ]")


def _fiche_blocks(pages: dict[int, str]) -> list[tuple[int, int, list[list[str]], list[list[str]]]]:
    """(n° ZPSO, page de l'en-tête, lignes du titre, lignes du corps) pour chaque fiche détaillée.
    Une fiche commence par une cellule « ZPSO #n » seule (la liste récapitulative écrit « ZPSO #n : … »)
    suivie d'une ligne « Localisation : ». Le titre « Catégorie / Description » peut être écrit juste
    avant l'en-tête (PDF) ou juste après (autres mises en page)."""
    lines = _lines(pages)
    starts: list[tuple[int, int, int]] = []
    for i, (page, cells) in enumerate(lines):
        head = _FICHE_HEAD.match(cells[0])
        if not head:
            continue
        if any(_LOCALISATION.match(" ".join(c)) for _, c in lines[i + 1:i + 8]):
            starts.append((i, int(head.group(1)), page))
    blocks = []
    for k, (i, number, page) in enumerate(starts):
        end = starts[k + 1][0] if k + 1 < len(starts) else min(len(lines), i + 80)
        # Titre écrit avant l'en-tête de la fiche suivante : il ne fait pas partie de cette fiche
        if k + 1 < len(starts) and _TITLE_LINE.search(" ".join(lines[end - 1][1])):
            end -= 1
        title: list[list[str]] = []
        if i > 0 and _TITLE_LINE.search(" ".join(lines[i - 1][1])) and not _SECTION_TITLE.match(lines[i - 1][1][0]):
            title.append(lines[i - 1][1])
        rest = lines[i][1][1:]
        if rest:
            title.append(rest)
        body: list[list[str]] = []
        in_title = True
        for _, cells in lines[i + 1:end]:
            joined = " ".join(cells)
            if _SECTION_TITLE.match(cells[0]):
                break  # « 16. Récapitulatif… » après la dernière fiche
            if in_title and not _LOCALISATION.match(joined):
                title.append(cells)
                continue
            in_title = False
            body.append(cells)
        blocks.append((number, page, title, body))
    return blocks


def parse_fiche(number: int, page: int, title_lines: list[list[str]], body: list[list[str]]) -> dict[str, Any]:
    """Une ligne de matériau à partir d'une fiche ZPSO. Rien n'est supposé : ce qui manque reste « à vérifier »."""
    title = re.sub(r"\s+", " ", " ".join(" ".join(c) for c in title_lines)).strip()
    title = re.sub(r"\s*‐\s*", "-", title)
    category, _, material = title.partition(" / ")
    if not material:
        material, category = category, ""
    location = ""
    for idx, cells in enumerate(body):
        m = _LOCALISATION.match(" ".join(cells))
        if not m:
            continue
        location = m.group(1)
        for nxt in body[idx + 1:]:
            if _LAYOUT.match(nxt[0]):
                break
            location += " - " + " ".join(nxt)
        break
    location = re.sub(r"\s+", " ", location).strip(" -")
    building, _, room = location.partition(" : ")
    room = room or location

    flat = re.sub(r"\s+", " ", " ".join(" ".join(c) for c in body))
    present, absent = bool(_PRESENT.search(flat)), bool(_ABSENT.search(flat))
    status = "AMIANTE" if present and not absent else "NON_AMIANTE" if absent and not present else "A_VERIFIER"

    sample = next((c for cells in body for c in cells if re.fullmatch(r"P\d{2,4}", c)), None)
    lab = re.search(r"apr[èe]s\s+analyse\s+r[ée]f[ée]rence", flat, re.IGNORECASE)
    lab_no = re.search(r"[ée]chantillon\s+n\s*[°o]\s*(\w+)", flat, re.IGNORECASE)
    prior = _PRIOR.search(flat)
    prior_doc = _PRIOR_DOC.search(flat)
    uncertain = ["material_type"]
    justification = justification_ref = None
    sample_ref = lab_ref = None
    if lab or (sample and not prior):
        mode = "ANALYSE"
        sample_ref = sample
        lab_ref = lab_no.group(1) if lab and lab_no else None
        justification = f"Après analyse (échantillon {sample_ref or lab_ref or 'n° non lu'})"
        if not (sample_ref or lab_ref):
            uncertain.append("sample_ref")
    elif prior:
        mode = "ANALYSE"
        if prior_doc:
            origin = re.sub(r"-\s+", "-", prior_doc.group(1)).strip()
            sample_ref = prior_doc.group(2)
            justification = f"{prior.group(1)} : rapport « {origin} », prélèvement n° {sample_ref}"
            justification_ref = f"Rapport antérieur {origin}"
        else:
            justification = prior.group(1)
            uncertain.append("sample_ref")
    elif _JUDGEMENT.search(flat):
        mode = "JUGEMENT_PERSONNEL"
        justification = shorten(_JUDGEMENT.search(flat) and flat[max(0, _JUDGEMENT.search(flat).start() - 40):][:200], 300)
    elif _TECH_DOC.search(flat):
        mode = "DOCUMENT_TECHNIQUE"
        justification = shorten(flat[max(0, _TECH_DOC.search(flat).start() - 40):][:200], 300)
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
        "material": shorten(material.strip(), 300) or None,
        "material_type": shorten(category.strip(), 120) or None,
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
    for number, page, title, body in _fiche_blocks(pages):
        if first <= page <= last and number not in seen:
            seen.add(number)
            rows.append(parse_fiche(number, page, title, body))
    return rows


def zpso_numbers_listed(text: str) -> set[int]:
    """N° des ZPSO de la liste récapitulative (« ZPSO #n : description »), pour contrôler qu'aucune fiche ne manque."""
    return {int(m) for m in re.findall(r"ZPSO\s*#\s*(\d+)\s*:", text.replace(chr(160), " "))}
