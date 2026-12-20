"""Lecture des bulletins d'analyse du laboratoire et rapprochement avec les lignes du tableau.

Un bulletin (une page par échantillon, ex. CARSO) donne : la référence client (qui se termine par le
n° d'échantillon du repérage, « …_39 - 41/88 » ou « 14300361 / F1 - 1/6 »), la localisation, la nature
du matériau et le résultat « Présence/Absence d'AMIANTE : POSITIF / NEGATIF ».

Rien n'est inventé : un bulletin n'est retenu que si son résultat est lisible, et une ligne du tableau
n'est rattachée à un bulletin que par son n° d'échantillon, ou à défaut par une correspondance
localisation + nature sans ambiguïté.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from .text_utils import canon_ref, norm, norm_ref

_REF = re.compile(r"R[ée]f[ée]rence\s+client\s*:?\s*([^\n]+)", re.IGNORECASE)
_LOC = re.compile(r"Localisation\s*:?\s*([^\n]+)", re.IGNORECASE)
_NAT = re.compile(r"Nature\s+de\s+l['’]?\s*[ée]chantillon\s*:?\s*\|?\s*([^\n]+)", re.IGNORECASE)
_RESULT = re.compile(
    r"Pr[ée]sence\s*/\s*Absence\s+d['’]?\s*AMIANTE\s*:?\s*\|?\s*"
    r"(Non\s+d[ée]tect[ée]e?|[A-Za-zÀ-ÿ]{4,12})",
    re.IGNORECASE,
)
_VARIETY = re.compile(r"Vari[ée]t[ée]\s+d['’]?\s*amiante\s*:?\s*\|?\s*([A-Za-zéèÉ ,/+\-]+)", re.IGNORECASE)
_KNOWN_VARIETIES = ("chrysotile", "amosite", "crocidolite", "actinolite", "anthophyllite", "trémolite", "tremolite")
# « …_39 - 41/88 », « … / F1 - 1/6 », « …_GS CHAMBORD._8 - 4/88 »
_SAMPLE_ID = re.compile(r"[_/.\s]\s*([A-Z]{0,3}\d{1,4}[A-Z]?)\s*-\s*\d+\s*/\s*\d+\s*$", re.IGNORECASE)

# Mots sans valeur pour comparer une localisation / une nature
# « Résultat d'analyse E57 », « idem E3 », « DITO E30 » : la ligne reprend le résultat d'un autre échantillon
_DITO_REF = re.compile(r"(?:r[ée]sultat\s+d['’]?\s*analyse|idem|dito)\s+(?:idem\s+|dito\s+)?E\s?(\d{1,4})\b", re.IGNORECASE)

_STOP = {
    "rez", "de", "chaussee", "rdc", "et", "la", "le", "les", "des", "du", "d", "l", "a", "au", "aux",
    "en", "sur", "sous", "niveau", "partie", "ecole", "batiment", "site", "non", "specifie",
}


@dataclass
class Bulletin:
    page: int
    sample_id: str | None
    location: str
    nature: str
    status: str            # AMIANTE / NON_AMIANTE
    results: list[str] = field(default_factory=list)
    varieties: list[str] = field(default_factory=list)  # Chrysotile, Amosite… (bulletins positifs)
    index: int = 0         # rang de l'échantillon sur la page (rapports de laboratoire à plusieurs échantillons)

    @property
    def key(self) -> tuple[int, int]:
        return (self.page, self.index)

    @property
    def fiber_type(self) -> str | None:
        return ", ".join(self.varieties) if self.varieties else None

    @property
    def label(self) -> str:
        sample = f"échantillon {self.sample_id}" if self.sample_id else "échantillon sans n°"
        return f"{sample} — {self.location or 'localisation non précisée'} — {self.nature or 'nature non précisée'}"


def _clean(value: str | None) -> str:
    return re.sub(r"\s{2,}", " ", (value or "").strip(" |:\t")).strip()


def _similar(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def result_value(word: str) -> str | None:
    """POSITIF / NEGATIF lu sur le bulletin, en tolérant les erreurs de lecture des pages scannées
    (« PosiiIF », « NEGATiF »). None si le mot ne ressemble nettement à aucun des deux."""
    w = re.sub(r"[^A-Z]", "", norm(word).upper())
    if w.startswith("NONDETECT"):
        return "NEGATIF"
    if w in ("PRESENCE", "ABSENCE"):
        return "POSITIF" if w == "PRESENCE" else "NEGATIF"
    pos, neg = _similar(w, "POSITIF"), _similar(w, "NEGATIF")
    if max(pos, neg) >= 0.7 and abs(pos - neg) >= 0.2:
        return "POSITIF" if pos > neg else "NEGATIF"
    return None


def variety_of(word: str) -> str | None:
    """Variété d'amiante, en tolérant l'OCR (« Chrysotie », « Chrysotle » = Chrysotile)."""
    w = norm(word)
    if len(w) < 6:
        return None
    best = max(_KNOWN_VARIETIES, key=lambda v: _similar(w, norm(v)))
    if _similar(w, norm(best)) < 0.8:
        return None
    return "Trémolite" if best in ("tremolite", "trémolite") else best.capitalize()


# Rapport de laboratoire à plusieurs échantillons par page (ex. FlashLab) :
# « 001 / B1 - Peinture + enduit / … / Localisation : … / Absence de fibres d'amiante »
_MULTI_HINT = re.compile(r"R[ée]f[ée]rence\s+[ée]chantillon\s+client", re.IGNORECASE)
_MULTI_BLOCK_SORTED = re.compile(
    r"R[ée]f[ée]rence\s+[ée]chantillon\s+client\s*:\s*([A-Z]{0,3}\s?\d{1,4}[A-Z]?)\s*[-–]\s*([^\n]+)", re.IGNORECASE)
_MULTI_BLOCK = re.compile(r"(?:^|\n)\s*\d{3}\s*\n\s*([A-Z]{0,3}\s?\d{1,4}[A-Z]?)\s*[-–]\s*([^\n]+)", re.IGNORECASE)
_MULTI_RESULT = re.compile(r"\b(Pr[ée]sence|Absence|[A-Za-zÀ-ÿ]{5,9})\s+de\s+fibres?\s+d['’]?\s*amiante", re.IGNORECASE)


def parse_bulletins(page: int, text: str) -> list[Bulletin]:
    """Bulletins d'analyse lisibles sur la page (un par échantillon), liste vide sinon."""
    text = text or ""
    if _MULTI_HINT.search(text):
        blocks = list(_MULTI_BLOCK_SORTED.finditer(text)) or list(_MULTI_BLOCK.finditer(text))
        # Bornes de tous les échantillons, y compris ceux dont le n° est illisible (« B$3 ») : le résultat d'un
        # échantillon illisible ne doit jamais être attribué à l'échantillon précédent
        bounds = sorted({b.start() for b in _MULTI_HINT.finditer(text)} | {b.start() for b in blocks})
        out: list[Bulletin] = []
        for i, m in enumerate(blocks):
            end = next((b for b in bounds if b > m.start()), len(text))
            body = text[m.end(): max(end, m.end())]
            words = [w for w in _MULTI_RESULT.findall(body)]
            results = [_presence_value(w) for w in words]
            if not results or any(r is None for r in results):
                continue  # résultat absent ou illisible : pas de conclusion tirée de ce bloc
            status = "AMIANTE" if "POSITIF" in results else "NON_AMIANTE"
            loc = _LOC.search(body)
            varieties: list[str] = []
            if status == "AMIANTE":
                for word in re.split(r"[\s,/+():]+", body):
                    variety = variety_of(word)
                    if variety and variety not in varieties:
                        varieties.append(variety)
            out.append(Bulletin(page=page, sample_id=re.sub(r"\s+", "", m.group(1)).upper(),
                                location=_clean(loc.group(1)) if loc else "", nature=_clean(m.group(2)),
                                status=status, results=results, varieties=varieties, index=i))
        if out:
            return out
    single = parse_bulletin(page, text)
    return [single] if single else []


def _presence_value(word: str) -> str | None:
    w = re.sub(r"[^A-Z]", "", norm(word).upper())
    pres, absn = _similar(w, "PRESENCE"), _similar(w, "ABSENCE")
    if max(pres, absn) >= 0.75 and abs(pres - absn) >= 0.2:
        return "POSITIF" if pres > absn else "NEGATIF"
    return None


def parse_bulletin(page: int, text: str) -> Bulletin | None:
    """Bulletin d'analyse lisible sur la page, sinon None (résultat absent ou illisible = pas de bulletin)."""
    raw = [m.group(1) for m in _RESULT.finditer(text or "")]
    if not raw:
        return None
    results = [result_value(r) for r in raw]
    if any(r is None for r in results):
        # Un résultat illisible ne permet pas de conclure : la ligne du tableau reste seule juge
        return None
    positive = [r for r in results if r == "POSITIF"]
    status = "AMIANTE" if positive else "NON_AMIANTE"

    ref = _REF.search(text)
    sample_id = None
    if ref:
        m = _SAMPLE_ID.search(_clean(ref.group(1)))
        sample_id = m.group(1).upper() if m else None
    loc = _LOC.search(text)
    nat = _NAT.search(text)
    varieties: list[str] = []
    if status == "AMIANTE":
        for m in _VARIETY.finditer(text):
            for word in re.split(r"[\s,/+]+", m.group(1)):
                variety = variety_of(word)
                if variety and variety not in varieties:
                    varieties.append(variety)
    return Bulletin(
        page=page,
        sample_id=sample_id,
        location=_clean(loc.group(1)) if loc else "",
        nature=_clean(nat.group(1)) if nat else "",
        status=status,
        results=results,
        varieties=varieties,
    )


def _tokens(value: str | None) -> set[str]:
    words = re.split(r"[^a-z0-9]+", norm(value))
    out = set()
    for w in words:
        if not w or w in _STOP:
            continue
        # « M06 » = « M6 », « E09 » = « E9 » ; « façades » = « façade »
        w = re.sub(r"^([a-z]{1,2})o(\d)", r"\g<1>0\2", w)  # OCR : « MO5 » pour « M05 »
        w = re.sub(r"^([a-z]{1,2})0+(\d)", r"\1\2", w)
        if len(w) > 4 and w.endswith("s") and not w[-2].isdigit():
            w = w[:-1]
        out.add(w)
    return out


def sample_ids_of(material: dict) -> set[str]:
    """N° d'échantillon portés par une ligne (n° de prélèvement et n° d'analyse « 12, 13 »)."""
    ids = set()
    for value in (material.get("sample_ref"), material.get("lab_ref")):
        for part in re.split(r"[,;\s]+", value or ""):
            if canon_ref(part):
                ids.add(canon_ref(part))
    return ids


def match_score(bulletin: Bulletin, material: dict) -> float:
    """Ressemblance localisation + nature entre un bulletin et une ligne (0..1).

    La nature du bulletin doit être entièrement retrouvée dans la ligne, sinon le score est nul. Le score
    compare ensuite la localisation du bulletin (pièce + précision, « NIVEAU SALLE E16 », couleur…) aux
    mots de la ligne, en pénalisant les mots de pièce de la ligne absents du bulletin.
    """
    material_words = _tokens(" ".join(
        str(material.get(k) or "") for k in ("room", "location", "material", "material_type", "source_excerpt")
    ))
    nature = _tokens(bulletin.nature)
    if not nature or not nature <= material_words:
        return 0.0
    location = _tokens(bulletin.location)
    room = _tokens(material.get("room"))
    if not location:
        return 0.0
    return len(location & material_words) / len(location | room)


def location_score(bulletin: Bulletin, material: dict) -> float:
    """Part des mots de localisation du bulletin retrouvés dans la ligne, nature ignorée (0..1)."""
    location = _tokens(bulletin.location)
    if not location:
        return 0.0
    words = _tokens(" ".join(str(material.get(k) or "") for k in ("room", "location", "material", "source_excerpt")))
    return len(location & words) / len(location)


FUZZY_MIN_SCORE = 0.66
FUZZY_MIN_MARGIN = 0.15


def match_bulletins(bulletins: list[Bulletin], materials: list[dict]) -> dict[str, tuple[Bulletin, str]]:
    """Rattache chaque ligne à au plus un bulletin.

    Retourne {material_id: (bulletin, mode)} avec mode « numero » (n° d'échantillon de la ligne), « renvoi »
    (la ligne renvoie au résultat d'un autre échantillon : « idem E3 ») ou « localisation » (pièce + nature).
    """
    by_id: dict[str, list[Bulletin]] = {}
    for b in bulletins:
        if b.sample_id:
            by_id.setdefault(canon_ref(b.sample_id), []).append(b)

    matches: dict[str, tuple[Bulletin, str]] = {}
    for m in materials:
        hits = [b for sid in sample_ids_of(m) for b in by_id.get(sid, [])]
        if len({b.key for b in hits}) == 1:
            matches[m["id"]] = (hits[0], "numero")

    for m in materials:
        if m["id"] in matches or sample_ids_of(m):
            continue
        cited = {canon_ref(x) for x in _DITO_REF.findall(m.get("source_excerpt") or "")}
        hits = [b for sid in cited for b in by_id.get(sid, [])]
        if len({b.key for b in hits}) == 1:
            matches[m["id"]] = (hits[0], "renvoi")

    used_by_number = {b.key for b, how in matches.values() if how == "numero"}
    for m in materials:
        if m["id"] in matches or sample_ids_of(m):
            continue  # une ligne numérotée sans bulletin du même n° n'est pas rattachée au hasard
        scored = sorted(
            ((match_score(b, m), b) for b in bulletins if b.key not in used_by_number),
            key=lambda sb: sb[0],
            reverse=True,
        )
        if not scored or scored[0][0] < FUZZY_MIN_SCORE:
            continue
        if len(scored) > 1 and scored[0][0] - scored[1][0] < FUZZY_MIN_MARGIN:
            continue  # deux bulletins possibles : on ne choisit pas
        matches[m["id"]] = (scored[0][1], "localisation")
    return matches
