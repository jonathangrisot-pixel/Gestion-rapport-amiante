"""Passe 0 : ouverture du PDF, comptage des pages, métadonnées du rapport (sans invention)."""
from __future__ import annotations

import logging
import re
from typing import Any

from ..context import WorkerContext
from ..pdf_utils import open_pdf
from ..text_utils import (
    DOSSIER_PATTERN,
    DOSSIER_PATTERN_2,
    HEADER_REFERENCE_PATTERN,
    HEADER_DATE_PATTERN,
    HEADER_REPORT_NUMBER_PATTERN,
    REPORT_DATE_PATTERN,
    REPORT_PATTERNS,
    parse_date,
    shorten,
)

log = logging.getLogger(__name__)

META_SCAN_PAGES = 4
SIGNATURE_SCAN_PAGES = 20  # « Fait à …, le … » : fin de la synthèse, souvent après la page de garde
# Pied de page « Réf. : DIA-VLL10-2610-011 » seul sur sa ligne
FOOTER_REFERENCE_PATTERN = re.compile(r"(?:^|\n)\s*R[ée]f\.?\s*:\s*([A-Z][A-Z0-9]*(?:[-_/][A-Z0-9]+)+)\s*(?=\n|$)")
SIGNATURE_DATE_PATTERN = re.compile(
    r"\bFait\s+[àa]\s+[^,\n]{2,60},?\s+le\s+(\d{1,2}[/.\-]\d{1,2}[/.\-]\d{4}|\d{1,2}(?:er)?\s+[A-Za-zéûè]+\s+\d{4})",
    re.IGNORECASE,
)


def _context_excerpt(text: str, start: int, end: int, margin: int = 60) -> str:
    return shorten(text[max(0, start - margin) : min(len(text), end + margin)], 240) or ""


def detect_metadata(pages: list[tuple[int, str]], more_pages: list[tuple[int, str]] | None = None
                    ) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    """Retourne (valeurs, sources, motifs d'incertitude) à partir des premières pages."""
    values: dict[str, Any] = {}
    sources: dict[str, Any] = {}
    doubts: list[str] = []

    found_types: dict[str, tuple[int, str]] = {}
    for number, text in pages:
        for report_type, pattern in REPORT_PATTERNS:
            m = pattern.search(text)
            if m and report_type not in found_types:
                found_types[report_type] = (number, _context_excerpt(text, m.start(), m.end()))
    if len(found_types) == 1:
        (report_type, (page, excerpt)), = found_types.items()
        values["report_type"] = report_type
        sources["report_type"] = {"page": page, "excerpt": excerpt, "source": "détection automatique"}
    elif len(found_types) > 1:
        # Priorité au type mentionné sur la page la plus haute (page de garde), mais signalé
        best = min(found_types.items(), key=lambda kv: kv[1][0])
        same_page = [t for t, (p, _) in found_types.items() if p == best[1][0]]
        if len(same_page) == 1:
            values["report_type"] = best[0]
            sources["report_type"] = {"page": best[1][0], "excerpt": best[1][1], "source": "détection automatique"}
            doubts.append(f"Plusieurs types de rapport cités ({', '.join(sorted(found_types))}) : {best[0]} retenu (page de garde), à vérifier")
        else:
            doubts.append(f"Type de rapport ambigu ({', '.join(sorted(found_types))}) : non déterminé")
    else:
        doubts.append("Type de rapport (DTA/RAT/RAD) non trouvé dans les premières pages")

    for number, text in pages:
        m = DOSSIER_PATTERN.search(text) or DOSSIER_PATTERN_2.search(text)
        if m:
            values["dossier_number"] = m.group(1).strip(" .-/")
            sources["dossier_number"] = {
                "page": number,
                "excerpt": _context_excerpt(text, m.start(), m.end()),
                "source": "détection automatique",
            }
            break
    else:
        for number, text in pages:
            m = HEADER_REPORT_NUMBER_PATTERN.search(text) or HEADER_REFERENCE_PATTERN.search(text)
            if m and not re.fullmatch(r"\d{1,3}\s*/\s*\d{1,3}", m.group(1).strip(" .-")):  # « Rap. n° : 1/1 »
                values["dossier_number"] = m.group(1).strip(" .-/")
                sources["dossier_number"] = {
                    "page": number,
                    "excerpt": _context_excerpt(text, m.start(), m.end()),
                    "source": "en-tête de page « Rap. N° »",
                }
                doubts.append(
                    f"N° de dossier lu dans l'en-tête des pages ({values['dossier_number']}) : "
                    "il peut y être tronqué, à confirmer"
                )
                break
        else:
            # Pied de page « Réf. : X » répété à l'identique sur plusieurs pages
            refs: dict[str, list[tuple[int, str]]] = {}
            for number, text in pages:
                m = FOOTER_REFERENCE_PATTERN.search(text)
                if m and re.search(r"\d", m.group(1)):
                    refs.setdefault(m.group(1), []).append((number, _context_excerpt(text, m.start(), m.end())))
            repeated = [(ref, hits) for ref, hits in refs.items() if len(hits) >= 2]
            if len(repeated) == 1:
                ref, hits = repeated[0]
                values["dossier_number"] = ref
                sources["dossier_number"] = {"page": hits[0][0], "excerpt": hits[0][1],
                                             "source": f"pied de page « Réf. : » identique sur {len(hits)} pages"}
            else:
                doubts.append("N° de dossier non trouvé dans les premières pages")

    for number, text in pages:
        m = REPORT_DATE_PATTERN.search(text)
        if m:
            raw = m.group(1)
            parsed = parse_date(raw)
            values["report_date_raw"] = raw
            sources["report_date"] = {
                "page": number,
                "excerpt": _context_excerpt(text, m.start(), m.end()),
                "source": "détection automatique",
            }
            if parsed:
                values["report_date"] = parsed.isoformat()
            else:
                doubts.append(f"Date du rapport lue « {raw} » mais non interprétable")
            break
    else:
        # Repli : « Date : jj/mm/aaaa » répété à l'identique dans l'en-tête de plusieurs pages
        header_dates: dict[str, list[tuple[int, str]]] = {}
        for number, text in pages:
            m = HEADER_DATE_PATTERN.search(text)
            if m:
                header_dates.setdefault(m.group(1), []).append((number, _context_excerpt(text, m.start(), m.end())))
        repeated = [(raw, hits) for raw, hits in header_dates.items() if len(hits) >= 2]
        if len(repeated) == 1 and parse_date(repeated[0][0]):
            raw, hits = repeated[0]
            values["report_date_raw"] = raw
            values["report_date"] = parse_date(raw).isoformat()
            sources["report_date"] = {
                "page": hits[0][0],
                "excerpt": hits[0][1],
                "source": f"en-tête « Date : » identique sur {len(hits)} pages",
            }
            doubts.append(f"Date du rapport prise dans l'en-tête des pages ({raw}) : à confirmer")
        else:
            # « Fait à <ville>, le jj/mm/aaaa » : date de signature du rapport
            for number, text in more_pages or pages:
                m = SIGNATURE_DATE_PATTERN.search(text)
                if m and parse_date(m.group(1)):
                    values["report_date_raw"] = m.group(1)
                    values["report_date"] = parse_date(m.group(1)).isoformat()
                    sources["report_date"] = {"page": number, "excerpt": _context_excerpt(text, m.start(), m.end()),
                                              "source": "date de signature « Fait à …, le … »"}
                    break
            else:
                doubts.append("Date du rapport non trouvée dans les premières pages")

    return values, sources, doubts


def run_prepare(ctx: WorkerContext, task: dict[str, Any]) -> dict[str, Any]:
    db = ctx.db
    document = db.get_document(task["document_id"])
    path = db.cached_pdf(document)
    pdf = open_pdf(path)
    try:
        page_count = pdf.page_count
        if page_count == 0:
            from ..errors import PermanentError

            raise PermanentError("Le PDF ne contient aucune page")
        more = [(i + 1, pdf[i].get_text("text", sort=True) or "") for i in range(min(SIGNATURE_SCAN_PAGES, page_count))]
    finally:
        pdf.close()

    values, sources, doubts = detect_metadata(more[:META_SCAN_PAGES], more)

    # Ne jamais écraser une valeur saisie ou déjà validée
    update: dict[str, Any] = {"page_count": page_count}
    merged_sources = dict(document.get("metadata_source") or {})
    for key in ("report_type", "dossier_number", "report_date", "report_date_raw"):
        current = document.get(key)
        empty = current in (None, "", "A_VERIFIER")
        if key in values and empty:
            update[key] = values[key]
            source_key = "report_date" if key == "report_date_raw" else key
            if source_key in sources:
                merged_sources[source_key] = sources[source_key]
    update["metadata_source"] = merged_sources
    db.table("documents").update(update).eq("id", document["id"]).execute()

    db.table("anomalies").delete().eq("document_id", document["id"]).eq("pass_number", 0).execute()
    ctx.log_anomaly(
        [
            {
                "building_id": document["building_id"],
                "document_id": document["id"],
                "job_id": task["job_id"],
                "pass_number": 0,
                "page_number": None,
                "category": "metadonnees",
                "severity": "info",
                "reason": doubt,
                "excerpt": None,
            }
            for doubt in doubts
        ]
    )
    return {"page_count": page_count, "metadata": values, "doubts": doubts}
