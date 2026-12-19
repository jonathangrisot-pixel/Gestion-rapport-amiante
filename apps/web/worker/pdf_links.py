"""Hyperliens internes « petit œil » dans le PDF final (PyMuPDF).

Pour chaque ligne exportée : on repère la ligne dans les pages du tableau (pages <= min_page)
grâce à son texte d'ancrage, on place le lien sur l'icône œil de la même ligne (ou sur l'ancre),
puis on cible la première page > min_page contenant le n° de dossier (sinon la référence d'analyse).
"""
from __future__ import annotations

import logging
import uuid
from typing import Any

import pymupdf

from .db import Database
from .pdf_utils import open_pdf

log = logging.getLogger(__name__)

EYE_GLYPHS = ("👁", "\U0001F441\uFE0F", "◉", "👀")


def _find_target(pdf: pymupdf.Document, needle: str, min_page: int, cache: dict[str, int | None]) -> int | None:
    if not needle:
        return None
    if needle in cache:
        return cache[needle]
    for index in range(min_page, pdf.page_count):  # index 0-based : page humaine = index+1 > min_page
        if pdf[index].search_for(needle):
            cache[needle] = index
            return index
    cache[needle] = None
    return None


def _eye_rects(page: pymupdf.Page, eye_text: str | None) -> list[pymupdf.Rect]:
    rects: list[pymupdf.Rect] = []
    for glyph in ([eye_text] if eye_text else []) + list(EYE_GLYPHS):
        if glyph:
            rects.extend(page.search_for(glyph))
    return rects


def add_links(pdf_bytes_path: str, rows: list[dict[str, Any]], min_page: int, eye_text: str | None) -> tuple[bytes, dict[str, Any]]:
    pdf = open_pdf(pdf_bytes_path)
    try:
        table_last = min(min_page, pdf.page_count)
        used: set[tuple[int, int]] = set()
        cache: dict[str, int | None] = {}
        linked = 0
        unlinked: list[dict[str, Any]] = []
        for row in rows:
            index = int(row.get("index", 0))
            label = str(row.get("label") or f"Ligne {index}")
            anchor = (row.get("anchor") or "").strip()
            report_ref = (row.get("report_ref") or "").strip()
            analysis_ref = (row.get("analysis_ref") or "").strip()
            if not report_ref and not analysis_ref:
                unlinked.append({"index": index, "label": label, "reason": "Ni n° de rapport ni référence d'analyse"})
                continue
            target = _find_target(pdf, report_ref, min_page, cache) if report_ref else None
            reason_target = f"n° de rapport « {report_ref} »" if report_ref else ""
            if target is None and analysis_ref:
                target = _find_target(pdf, analysis_ref, min_page, cache)
                reason_target = f"référence d'analyse « {analysis_ref} »"
            if target is None:
                unlinked.append({"index": index, "label": label,
                                 "reason": f"Cible introuvable après la page {min_page} ({reason_target or 'aucune référence'})"})
                continue
            if not anchor:
                unlinked.append({"index": index, "label": label, "reason": "Pas de texte d'ancrage pour retrouver la ligne"})
                continue

            placed = False
            for pno in range(table_last):
                page = pdf[pno]
                for rect in page.search_for(anchor):
                    key = (pno, int(rect.y0 * 10))
                    if key in used:
                        continue
                    eyes = [e for e in _eye_rects(page, eye_text) if abs((e.y0 + e.y1) / 2 - (rect.y0 + rect.y1) / 2) < max(6, rect.height)]
                    link_rect = eyes[0] if eyes else rect
                    page.insert_link({"kind": pymupdf.LINK_GOTO, "from": link_rect, "page": target,
                                      "to": pymupdf.Point(0, 0), "zoom": 0})
                    used.add(key)
                    placed = True
                    break
                if placed:
                    break
            if placed:
                linked += 1
            else:
                unlinked.append({"index": index, "label": label,
                                 "reason": f"Ligne « {anchor} » non retrouvée dans les pages 1 à {table_last}"})
        data = pdf.tobytes(garbage=3, deflate=True)
    finally:
        pdf.close()
    return data, {"linked": linked, "unlinked": unlinked}


def process_link_request(db: Database, req: dict[str, Any]) -> None:
    import os
    import tempfile

    building_id = req["building_id"]
    source = db.download("exports", req["source_path"])
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as fh:
        fh.write(source)
        tmp = fh.name
    try:
        rows = req.get("rows") or []
        eye_text = None
        if isinstance(rows, dict):
            eye_text = rows.get("eye_text")
            rows = rows.get("rows") or []
        data, result = add_links(tmp, rows, int(req.get("min_page") or 1), eye_text)
    finally:
        os.remove(tmp)

    export_id = str(uuid.uuid4())
    path = f"{building_id}/{export_id}.pdf"
    db.upload("exports", path, data, "application/pdf")
    try:
        db.table("exports").insert({
            "id": export_id,
            "building_id": building_id,
            "format": "pdf",
            "storage_path": path,
            "options": {"type": "liens_petit_oeil", "min_page": req.get("min_page"), "request_id": req["id"]},
            "unlinked_rows": result["unlinked"],
        }).execute()
    except Exception:
        db.remove("exports", [path])
        raise
    db.finish_link_request(req["id"], True, result, path, None)
