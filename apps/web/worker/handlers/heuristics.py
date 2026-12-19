"""Recensement par règles (sans IA). Prudent : tout ce qui n'est pas explicite reste « À vérifier »."""
from __future__ import annotations

import re
from typing import Any

from ..text_utils import (
    NEGATIVE,
    NON_PRECISE,
    POSITIVE,
    ROOM_HINT,
    find_sample_refs,
    TECH_DOC,
    JUDGEMENT,
    detect_mode,
    detect_status,
    shorten,
)

HEADER_WORDS = re.compile(
    r"^\s*(n[°o]\s*(de\s*)?pr[ée]l[èe]vement|d[ée]signation|localisation|r[ée]sultat|composant|mat[ée]riau|partie\s+d['’]ouvrage)\b",
    re.IGNORECASE,
)
ROOM_PHRASE = re.compile(
    r"((?:local|pi[èe]ce|bureau|salle|couloir|circulation|hall|escalier|sanitaires?|wc|cuisine|chaufferie|cave|"
    r"sous[-\s]sol|combles?|toiture|terrasse|garage|atelier|vestiaire|logement|chambre|s[ée]jour|entr[ée]e|palier|"
    r"d[ée]gagement)[^|;\n]{0,40})",
    re.IGNORECASE,
)


def _room_from(line: str) -> str | None:
    m = ROOM_PHRASE.search(line)
    if not m:
        return None
    room = m.group(1)
    for pattern in (NEGATIVE, POSITIVE, JUDGEMENT, TECH_DOC):
        cut = pattern.search(room)
        if cut:
            room = room[: cut.start()]
    room = room.strip(" -:,")
    return shorten(room, 80) if len(room) >= 3 else None


def _clean_material(line: str, ref: str | None, room: str | None = None) -> str:
    value = line
    if room:
        value = value.replace(room, " ")
    if ref:
        value = value.replace(ref, " ")
    value = NEGATIVE.sub(" ", value)
    value = POSITIVE.sub(" ", value)
    value = JUDGEMENT.sub(" ", value)
    value = re.sub(r"[|;]+", " ", value)
    value = re.sub(r"\s{2,}", " ", value).strip(" -:")
    return shorten(value, 200) or ""


ILLUSTRATION_LABEL = re.compile(r"^\s*mat[ée]riau\s*:", re.IGNORECASE | re.MULTILINE)


def is_illustration_page(text: str, image_count: int) -> bool:
    """Fiche photo / album : reprend des matériaux déjà recensés dans la synthèse (pas de nouvelle ligne)."""
    if re.search(r"album\s+photo", text or "", re.IGNORECASE):
        return True
    if image_count >= 10 and len(text or "") < 800:
        return True  # planche de photos
    return image_count >= 2 and len(ILLUSTRATION_LABEL.findall(text or "")) >= 1 and len(text or "") < 1500


def _first_ref(line: str) -> str | None:
    refs = find_sample_refs(line)
    return refs[0] if refs else None


def extract_rows(page_number: int, text: str, is_lab_page: bool) -> list[dict[str, Any]]:
    """Une ligne de texte contenant un statut explicite (et/ou une référence de prélèvement) = un matériau candidat."""
    if is_lab_page:
        # Les pages labo servent au contrôle croisé (passe 3), pas à créer des lignes.
        return []
    rows: list[dict[str, Any]] = []
    lines = [l for l in (text or "").splitlines() if l.strip()]
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if HEADER_WORDS.search(line):
            i += 1
            continue
        has_status = bool(POSITIVE.search(line) or NEGATIVE.search(line))
        ref_value = _first_ref(line)
        has_hint = bool(JUDGEMENT.search(line) or TECH_DOC.search(line))
        joined = line
        # Ligne coupée : référence sans statut -> on tente la ligne suivante
        if ref_value and not has_status and i + 1 < len(lines):
            nxt = lines[i + 1].strip()
            if (POSITIVE.search(nxt) or NEGATIVE.search(nxt)) and not _first_ref(nxt):
                joined = f"{line} {nxt}"
                has_status = True
                i += 1
        if not has_status and not (ref_value and has_hint):
            i += 1
            continue

        ref = ref_value
        status = detect_status(joined)
        mode = detect_mode(joined, has_sample_ref=bool(ref))
        room = _room_from(joined)
        if not ref and not room:
            i += 1
            continue  # statut sans localisation ni référence (phrase de conclusion, recommandation...) : pas une ligne
        if len(joined) > 220 and not ref:
            i += 1
            continue  # paragraphe de texte, pas une ligne de tableau
        material = _clean_material(joined, ref, room)
        uncertain = ["material_type", "lab_ref"]
        if not material:
            uncertain.append("material")
        if not room:
            uncertain.append("room")
        if status == "A_VERIFIER":
            uncertain.append("status")
        if mode == "A_VERIFIER":
            uncertain.append("conclusion_mode")
        if mode == "ANALYSE" and not ref:
            uncertain.append("sample_ref")
        if mode in ("JUGEMENT_PERSONNEL", "DOCUMENT_TECHNIQUE"):
            justification = shorten(joined, 300)
        else:
            justification = None
        rows.append(
            {
                "material": material or NON_PRECISE,
                "material_type": None,
                "location": None,
                "room": room,
                "sample_ref": ref,
                "lab_ref": None,
                "status": status,
                "conclusion_mode": mode,
                "justification": justification,
                "justification_ref": None,
                "dossier_number": None,
                "source_page": page_number,
                "source_excerpt": shorten(joined, 300) or "",
                "uncertain_fields": sorted(set(uncertain)),
            }
        )
        i += 1
    return rows


def extract_rooms(page_number: int, text: str) -> list[dict[str, Any]]:
    seen: set[str] = set()
    rooms: list[dict[str, Any]] = []
    for line in (text or "").splitlines():
        if not ROOM_HINT.search(line):
            continue
        name = _room_from(line) or ""
        key = name.lower()
        if len(name) < 3 or key in seen:
            continue
        seen.add(key)
        level_m = re.search(r"(rez[-\s]de[-\s]chauss[ée]e|r\+?\d|\d+(?:er|e|ème)\s+[ée]tage|sous[-\s]sol|niveau\s+\S+)", line, re.IGNORECASE)
        rooms.append(
            {
                "name": name,
                "level": level_m.group(1) if level_m else None,
                "marker": None,
                "source_page": page_number,
                "source_excerpt": shorten(line, 200) or "",
            }
        )
    return rooms
