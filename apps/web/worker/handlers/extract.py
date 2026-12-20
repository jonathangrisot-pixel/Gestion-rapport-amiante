"""Passe 1 : extraction texte natif + OCR (navigateur ou Tesseract local) + transcription vision (Claude) des pages à risque."""
from __future__ import annotations

import logging
from typing import Any

from ..context import WorkerContext
from ..llm import LlmUnavailable
from ..pdf_utils import analyse_page, open_pdf, render_png
from ..text_utils import lab_score

log = logging.getLogger(__name__)

# Seuils d'acceptation du texte lu par l'OCR du navigateur
BROWSER_OCR_MIN_CONFIDENCE = 40.0
BROWSER_OCR_MIN_CHARS = 30


def _browser_ocr(ctx: WorkerContext, document_id: str, first: int, last: int) -> dict[int, dict[str, Any]]:
    """Texte lu dans le navigateur (table page_ocr), par n° de page."""
    rows = (
        ctx.db.table("page_ocr")
        .select("page_number, text, confidence")
        .eq("document_id", document_id)
        .gte("page_number", first)
        .lte("page_number", last)
        .execute()
        .data
        or []
    )
    return {int(r["page_number"]): r for r in rows}


def run_extract(ctx: WorkerContext, task: dict[str, Any]) -> dict[str, Any]:
    db, settings = ctx.db, ctx.settings
    document = db.get_document(task["document_id"])
    first, last = int(task["page_from"]), int(task["page_to"])
    pdf = open_pdf(db.cached_pdf(document))
    rows: list[dict[str, Any]] = []
    anomalies: list[dict[str, Any]] = []
    stats = {"native": 0, "ocr": 0, "vision": 0, "none": 0, "lab": 0, "sketch": 0, "table": 0}
    try:
        if last > pdf.page_count:
            last = pdf.page_count
        browser_ocr = _browser_ocr(ctx, document["id"], first, last)
        for number in range(first, last + 1):
            ctx.keepalive()
            page = pdf[number - 1]
            analysis = analyse_page(page, settings.ocr_enabled, settings.ocr_language, settings.ocr_min_native_chars)

            ocr_row = browser_ocr.get(number)
            if analysis.needs_vision and ocr_row is not None:
                ocr_text = (ocr_row.get("text") or "").strip()
                confidence = float(ocr_row.get("confidence") or 0)
                if len(ocr_text) >= BROWSER_OCR_MIN_CHARS and confidence >= BROWSER_OCR_MIN_CONFIDENCE:
                    # On garde l'en-tête natif devant le texte OCR (n° de rapport, date, page)
                    native = analysis.native_text.strip()
                    analysis.ocr_text = f"{native}\n{ocr_text}" if native else ocr_text
                    analysis.text_source = "ocr"
                    analysis.needs_vision = False
                    analysis.is_lab_page = lab_score(analysis.ocr_text) >= 2
                    analysis.notes.append(
                        f"Texte lu par OCR dans le navigateur (confiance {confidence:.0f} %) : valeurs à vérifier sur le PDF"
                    )
                else:
                    analysis.notes.append(
                        f"OCR du navigateur trop peu fiable (confiance {confidence:.0f} %, {len(ocr_text)} caractères) : "
                        "contrôle visuel nécessaire"
                    )

            if analysis.needs_vision and ctx.llm is not None:
                try:
                    png, _, _ = render_png(page, dpi=170)
                    vision = ctx.llm.transcribe_page(png)
                    if vision:
                        analysis.vision_text = vision
                        analysis.text_source = "vision"
                        analysis.needs_vision = False
                except LlmUnavailable as exc:
                    analysis.notes.append(f"Lecture vision impossible : {exc}")
            elif analysis.needs_vision and ocr_row is None:
                analysis.notes.append("Page scannée : sera lue par l'OCR du navigateur (appli ouverte)")

            text = analysis.best_text
            if not text.strip():
                analysis.text_source = "none"
                anomalies.append(
                    {
                        "building_id": document["building_id"],
                        "document_id": document["id"],
                        "job_id": task["job_id"],
                        "pass_number": 1,
                        "page_number": number,
                        "category": "page_illisible",
                        "severity": "critical" if (analysis.has_table or analysis.is_lab_page) else "warning",
                        "reason": "Aucun texte exploitable (ni natif, ni OCR, ni vision) : contrôle visuel obligatoire",
                        "excerpt": "; ".join(analysis.notes)[:1000] or None,
                    }
                )
            stats[analysis.text_source] += 1
            stats["lab"] += int(analysis.is_lab_page)
            stats["sketch"] += int(analysis.is_sketch_candidate)
            stats["table"] += int(analysis.has_table)

            rows.append(
                {
                    "document_id": document["id"],
                    "building_id": document["building_id"],
                    "page_number": number,
                    "native_text": analysis.native_text or None,
                    "ocr_text": analysis.ocr_text,
                    "vision_text": analysis.vision_text,
                    "text_source": analysis.text_source,
                    "char_count": len(text),
                    "image_count": analysis.image_count,
                    "drawing_count": analysis.drawing_count,
                    "has_table": analysis.has_table,
                    "is_lab_page": analysis.is_lab_page,
                    "is_sketch_candidate": analysis.is_sketch_candidate,
                    "needs_vision": analysis.needs_vision,
                    "layout_tables": analysis.layout_tables,
                    "extraction_notes": analysis.notes,
                }
            )
    finally:
        pdf.close()

    db.upsert_many("document_pages", rows, on_conflict="document_id,page_number")
    (
        db.table("anomalies")
        .delete()
        .eq("document_id", document["id"])
        .eq("pass_number", 1)
        .eq("category", "page_illisible")
        .gte("page_number", first)
        .lte("page_number", last)
        .execute()
    )
    ctx.log_anomaly(anomalies)
    return {"pages": len(rows), **stats}
