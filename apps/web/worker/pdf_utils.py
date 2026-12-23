"""Ouverture et analyse de pages PDF avec PyMuPDF."""
from __future__ import annotations

import re
import logging
from dataclasses import dataclass, field
from typing import Any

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
    # Zones « tableau » trouvées par l'analyse de mise en page (calcul lent) : gardées pour la passe 2
    layout_tables: dict[str, Any] | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def best_text(self) -> str:
        return self.vision_text or self.ocr_text or self.native_text or ""


def layout_tables_of(page: pymupdf.Page) -> dict[str, Any]:
    """Zones « tableau » de l'analyse de mise en page déjà faite sur la page (par find_tables).
    boxes = None : analyse indisponible (find_tables fait alors une détection complète)."""
    info = getattr(page, "layout_information", None)
    if info is None:
        return {"boxes": None}
    return {"boxes": [[float(v) for v in b[:4]] for b in info if b[-1] == "table"]}


def reuse_layout_tables(page: pymupdf.Page, cached: dict[str, Any] | None) -> None:
    """Réutilise les zones « tableau » calculées en passe 1 : find_tables ne relance pas le modèle de mise
    en page (2/3 du temps de lecture) et trouve exactement les mêmes tableaux."""
    if not isinstance(cached, dict) or "boxes" not in cached:
        return  # page lue avant ce cache : calcul normal
    boxes = cached["boxes"]
    if boxes is None:
        page.layout_information = None
    else:
        page.layout_information = [(*b, "table") for b in boxes]
    page.get_layout = lambda **_kwargs: None  # type: ignore[method-assign]


TABLE_HEADER_HINT = re.compile(r"mat[ée]riau\s+ou\b|localisation[\s\S]{0,120}?pr[ée]cise", re.IGNORECASE)
TABLE_SKETCH_MENTION = re.compile(r"\(?\s*cf\.?\s*plan\s*,?\s*croquis\s*ou\s*photos\s*\)?", re.IGNORECASE)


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
        result.layout_tables = layout_tables_of(page)
    except Exception as exc:  # noqa: BLE001
        result.notes.append(f"Détection de tableaux impossible : {exc}")

    page_area = abs(page.rect)
    large_image = False
    image_cover = 0.0
    strip_cover = 0.0  # scan découpé en bandes horizontales (une image par bande, sur toute la largeur)
    try:
        for info in page.get_image_info():
            bbox = pymupdf.Rect(info.get("bbox", (0, 0, 0, 0)))
            if page_area > 0:
                image_cover = max(image_cover, abs(bbox & page.rect) / page_area)
                if bbox.width > 0.5 * page.rect.width:
                    strip_cover += abs(bbox & page.rect) / page_area
        large_image = image_cover > 0.35
    except Exception as exc:  # noqa: BLE001
        result.notes.append(f"Analyse des images impossible : {exc}")

    # Page scannée : peu de texte natif (souvent seulement l'en-tête) et une image couvrant la page
    # Longueur utile : le texte trié par position est complété d'espaces d'alignement
    native_len = len(re.sub(r"\s+", " ", result.native_text))
    image_cover_any = max(image_cover, min(strip_cover, 1.0))
    scanned_image = (native_len < 700 and (
        image_cover_any > 0.4
        # bulletin d'analyse collé en image sous le titre de section, parfois en petit format
        or (image_cover > 0.2 and re.search(r"bulletin\s+d['’]\s*analyse", result.native_text, re.IGNORECASE) is not None)
    )) or (
        # en-tête de rapport répété sur chaque page (≈ 800 caractères) au-dessus d'un PV de laboratoire en image
        native_len < 900 and image_cover_any > 0.45
    )
    if (native_len < ocr_min_chars or scanned_image) and ocr_enabled:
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
    # Un tableau dont l'en-tête cite « (cf plan, croquis ou photos) » n'est pas un croquis
    table_page = result.has_table and len(text) > 600
    sketch_words = bool(SKETCH_KEYWORDS.search(TABLE_SKETCH_MENTION.sub(" ", text))) and not TABLE_HEADER_HINT.search(text)
    result.is_sketch_candidate = bool(
        (sketch_words and (result.drawing_count > 80 or large_image) and not table_page)
        or (result.drawing_count > 400 and len(text) < 1500 and not table_page)
        or (large_image and len(text) < 300 and not scanned_image)
        # plan scanné découpé en nombreuses vignettes (« Plan de localisation 2 »)
        or (sketch_words and result.image_count >= 20 and len(text) < 600)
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


def image_hash(page: pymupdf.Page) -> str:
    """Empreinte visuelle (dHash 256 bits) de la zone dessinée d'une page (images du plan, sans l'en-tête).

    Deux scans du même plan donnent des empreintes proches ; deux plans différents mis en page de la même
    façon restent éloignés, car seule la zone du plan est comparée.
    """
    clip = pymupdf.Rect()
    try:
        for info in page.get_image_info():
            clip |= pymupdf.Rect(info.get("bbox", (0, 0, 0, 0)))
    except Exception:  # noqa: BLE001 - empreinte de la page entière en repli
        clip = pymupdf.Rect()
    clip &= page.rect
    if clip.is_empty or abs(clip) < 0.1 * abs(page.rect):
        clip = page.rect
    cols, rows = 17, 16
    scale = 160 / max(clip.width, 1)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=clip, colorspace=pymupdf.csGRAY, alpha=False)
    w, h, data = pix.width, pix.height, pix.samples
    cells = []
    for r in range(rows):
        y0, y1 = r * h // rows, max((r + 1) * h // rows, r * h // rows + 1)
        for c in range(cols):
            x0, x1 = c * w // cols, max((c + 1) * w // cols, c * w // cols + 1)
            total = sum(data[y * w + x] for y in range(y0, y1) for x in range(x0, x1))
            cells.append(total / ((y1 - y0) * (x1 - x0)))
    bits = 0
    for r in range(rows):
        for c in range(cols - 1):
            bits = (bits << 1) | int(cells[r * cols + c] > cells[r * cols + c + 1])
    return f"{bits:064x}"


SAME_SKETCH_MAX_DISTANCE = 40  # sur 256 bits (deux plans différents : > 70)


def hash_distance(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")
