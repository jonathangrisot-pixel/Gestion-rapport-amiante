"""Ouverture et analyse de pages PDF avec PyMuPDF."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import pymupdf

from .errors import PermanentError
from .text_utils import SKETCH_KEYWORDS, lab_score

log = logging.getLogger(__name__)


def open_pdf(path: str) -> pymupdf.Document:
    try:
        doc = pymupdf.open(path)
    except Exception as exc:  # noqa: BLE001 - PyMuPDF lève des types variés
        raise PermanentError(f"PDF illisible ou corrompu : {exc}") from exc
    if doc.needs_pass and not doc.authenticate(""):
        raise PermanentError("PDF protégé par mot de passe : impossible de l'ouvrir")
    return doc


@dataclass
class PageAnalysis:
    page_number: int
    native_text: str
    ocr_text: str | None = None
    vision_text: str | None = None
    text_source: str = "none"
    image_count: int = 0
    drawing_count: int = 0
    has_table: bool = False
    is_lab_page: bool = False
    is_sketch_candidate: bool = False
    needs_vision: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def best_text(self) -> str:
        return self.vision_text or self.ocr_text or self.native_text or ""


def analyse_page(
    page: pymupdf.Page, ocr_enabled: bool, ocr_language: str, ocr_min_chars: int
) -> PageAnalysis:
    number = page.number + 1
    native = page.get_text("text", sort=True) or ""
    result = PageAnalysis(page_number=number, native_text=native.strip())
    if result.native_text:
        result.text_source = "native"

    try:
        result.image_count = len(page.get_images(full=True))
    except Exception as exc:  # noqa: BLE001
        result.notes.append(f"Comptage images impossible : {exc}")

    try:
        result.drawing_count = len(page.get_drawings())
    except Exception as exc:  # noqa: BLE001
        result.notes.append(f"Comptage dessins impossible : {exc}")

    try:
        tables = page.find_tables()
        result.has_table = len(tables.tables) > 0
    except Exception as exc:  # noqa: BLE001
        result.notes.append(f"Détection de tableaux impossible : {exc}")

    page_area = abs(page.rect)
    large_image = False
    image_cover = 0.0
    try:
        for info in page.get_image_info():
            bbox = pymupdf.Rect(info.get("bbox", (0, 0, 0, 0)))
            if page_area > 0:
                image_cover = max(image_cover, abs(bbox & page.rect) / page_area)
        large_image = image_cover > 0.35
    except Exception as exc:  # noqa: BLE001
        result.notes.append(f"Analyse des images impossible : {exc}")

    # Page scannée : peu de texte natif (souvent seulement l'en-tête) et une image couvrant la page
    scanned_image = image_cover > 0.4 and len(result.native_text) < 700
    if (len(result.native_text) < ocr_min_chars or scanned_image) and ocr_enabled:
        try:
            tp = page.get_textpage_ocr(language=ocr_language, dpi=300, full=True)
            ocr = (page.get_text("text", textpage=tp, sort=True) or "").strip()
            if ocr and len(ocr) > len(result.native_text):
                result.ocr_text = ocr
                result.text_source = "ocr"
            elif not ocr:
                result.notes.append("OCR exécuté sans texte reconnu")
        except Exception as exc:  # noqa: BLE001 - Tesseract absent ou langue manquante
            result.notes.append(f"OCR indisponible : {exc}")
    if scanned_image and result.text_source == "native":
        result.notes.append("Page scannée (image) : seul l'en-tête est lisible en texte, contenu non lu")

    text = result.best_text
    lab_hits = lab_score(text)
    result.is_lab_page = lab_hits >= 2
    result.is_sketch_candidate = bool(
        (SKETCH_KEYWORDS.search(text) and (result.drawing_count > 80 or large_image))
        or (result.drawing_count > 400 and len(text) < 1500)
        or (large_image and len(text) < 300 and not scanned_image)
    )
    scanned = result.text_source != "native"
    result.needs_vision = bool(
        (scanned_image and result.text_source == "native")
        or (scanned and (result.has_table or result.is_lab_page or len(text) < ocr_min_chars))
        or (result.has_table and len(text) < 200)
    )
    if result.needs_vision and result.is_sketch_candidate and not result.is_lab_page:
        # Plan / croquis scanné : extrait dans l'onglet Croquis, pas de texte à lire
        result.needs_vision = False
        result.notes.append("Page scannée identifiée comme plan ou croquis : contrôle visuel dans l'onglet Croquis")
    return result


def render_png(page: pymupdf.Page, dpi: int = 150) -> tuple[bytes, int, int]:
    pix = page.get_pixmap(dpi=dpi, alpha=False)
    return pix.tobytes("png"), pix.width, pix.height
