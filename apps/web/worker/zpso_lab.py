"""Rapport par ZPSO : retrouver, pour chaque fiche, la page du bulletin d'analyse qui la prouve.

- Prélèvements propres (P001…) : rapport du laboratoire joint au rapport, une ligne par échantillon
  (« 004 | DIA-VLL10-2610-0 … / () | 11-004 … »). Le n° client (suffixe « -004 ») est le n° du prélèvement,
  le n° en tête de ligne est le n° du laboratoire : ils peuvent différer d'un cran.
- Résultats repris (« PV antérieur ») : PV des anciens rapports annexés, « Référence client : A315180588_1 /
  A315180588_GS CHAMBORD_47 - 9/88 » ou « 14300361 / F1 - 1/6 ».
Les pages viennent souvent de l'OCR : on ne relie que sur un n° lu, jamais sur une ressemblance.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

_LAB_ROW = re.compile(r"^\W{0,4}(\d{3})\s*[|(\[]\s*[A-Z]{2,}", re.MULTILINE)
_CLIENT_ROW = re.compile(r"\|\s*\d{2}-(\d{3})\b")
_NEGATIVE = re.compile(r"amiante\s+non\b|non\s*d[ée]tect", re.IGNORECASE)
_FIBER = re.compile(r"\b(chrysotile|amosite|crocidolite|tr[ée]molite|actinolite|anthophyllite)\b", re.IGNORECASE)
_CLIENT_REF = re.compile(r"R[ée]f[ée]rence\s+client\s*:\s*([^\n]{3,120})", re.IGNORECASE)


@dataclass
class LabRow:
    sample: str          # n° client (= n° du prélèvement, sans le « P »)
    page: int
    status: str | None   # AMIANTE / NON_AMIANTE si lisible sans ambiguïté
    fiber: str | None
    by: str              # « client » ou « laboratoire »


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "")


def own_lab_rows(pages: dict[int, str]) -> dict[str, LabRow]:
    """Lignes du rapport de laboratoire, par n° de prélèvement (« 004 »)."""
    rows: dict[str, LabRow] = {}
    offset: int | None = None  # écart n° client - n° laboratoire sur la dernière ligne où les deux sont lus
    for number, raw in sorted(pages.items()):
        text = _norm(raw)
        starts = [(m.start(), m.group(1)) for m in _LAB_ROW.finditer(text)]
        for i, (pos, lab_no) in enumerate(starts):
            end = starts[i + 1][0] if i + 1 < len(starts) else len(text)
            segment = text[pos:end]
            client = _CLIENT_ROW.search(segment[:400])
            fibers = sorted({f.lower() for f in _FIBER.findall(segment)})
            negative = bool(_NEGATIVE.search(segment))
            status = ("AMIANTE" if fibers and not negative else "NON_AMIANTE" if negative and not fibers else None)
            if client:
                sample, by = client.group(1), "client"
                offset = int(sample) - int(lab_no)
            elif offset == 0:
                # N° client illisible : le n° du laboratoire, tant que les deux numérotations coïncident
                sample, by = lab_no, "laboratoire"
            else:
                continue
            rows.setdefault(sample, LabRow(sample, number, status, ", ".join(fibers) or None, by))
    return rows


def prior_pv_page(pages: dict[int, str], report: str, sample: str) -> int | None:
    """Page du PV annexé d'un ancien rapport (n° de rapport + n° de prélèvement dans la référence client)."""
    key = re.sub(r"[^A-Z0-9]", "", (re.match(r"\s*([A-Za-z]{0,3}\d{5,})", report or "") or [None, ""])[1].upper())
    sample = (sample or "").strip()
    if len(key) < 6 or not sample:
        return None
    pattern = re.compile(rf"(?:^|[_/\s\-]){re.escape(sample)}\s*-\s*\d+\s*/\s*\d+", re.IGNORECASE)
    hits = []
    for number, raw in sorted(pages.items()):
        for m in _CLIENT_REF.finditer(_norm(raw)):
            ref = m.group(1)
            if key in re.sub(r"[^A-Z0-9]", "", ref.upper()) and pattern.search(ref):
                hits.append(number)
    return hits[0] if len(set(hits)) == 1 else None
