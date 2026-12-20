"""Lecture structurée des tableaux de synthèse (cellule par cellule) avec PyMuPDF.

Les rapports amiante présentent souvent leurs résultats dans des tableaux à bordures :
  LOCALISATION | MATERIAUX ET PRODUITS | CRITERES AYANT PERMIS DE CONCLURE (| N° prélèvement | résultat ...)
avec un titre de section qui porte le statut (« a) Matériaux contenant de l'amiante »,
« b) Matériaux ne contenant pas d'amiante »). Le texte brut d'une page mélange les colonnes ;
ici on lit chaque cellule à sa position, on rattache la ligne au titre de section qui la précède
(y compris sur les pages précédentes quand le tableau continue) et on repère les annotations
manuscrites ou corrections (texte coloré, mots barrés) pour signaler la ligne « À vérifier ».

Aucune valeur n'est déduite : une cellule vide reste vide (« À vérifier / Non précisé » en aval).
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

import pymupdf

from .pdf_utils import reuse_layout_tables
from .text_utils import JUDGEMENT, POST_1997, TECH_DOC, norm, shorten, strip_accents

log = logging.getLogger(__name__)

# ------------------------------------------------------------------ sections
SECTION_POSITIVE = re.compile(
    r"(?:mat[ée]riaux|produits)[^\n]{0,40}?(?<!ne )(?<!n['’])contenant\s+de\s+l['’]\s*amiante"
    r"|(?:mat[ée]riaux|produits)[^\n]{0,30}amiant[ée]s"
    r"|pr[ée]sence\s+d['’]\s*amiante\s*:",
    re.IGNORECASE,
)
SECTION_NEGATIVE = re.compile(
    r"(?:mat[ée]riaux|produits)[^\n]{0,40}?ne\s+contenant\s+pas\s+d['’]\s*amiante"
    r"|(?:mat[ée]riaux|produits)[^\n]{0,30}non\s+amiant[ée]s"
    r"|absence\s+d['’]\s*amiante\s*:",
    re.IGNORECASE,
)
SECTION_NONE = re.compile(
    r"(?:pas|aucun)\s+(?:[ée]t[ée]\s+)?(?:rep[ée]r[ée]|identifi[ée]|mis\s+en\s+[ée]vidence|d[ée]tect[ée])s?\s+(?:de\s+|d['’]\s*)?"
    r"(?:mat[ée]riaux|produits)[^.]{0,60}?amiante",
    re.IGNORECASE,
)
# « ANNEXE 1 - FICHE D'IDENTIFICATION » : la section en cours (liste des matériaux) s'arrête
SECTION_RESET = re.compile(r"^\s*annexe\s*(?:n[°o]\s*)?(?:[\dIVX]+\b|:)", re.IGNORECASE | re.MULTILINE)
# Titre numéroté (« 2.2. Obligations réglementaires », « 6.1. Matériaux et produits repérés ») : fin de la section
# précédente, sauf s'il est lui-même un titre de section reconnu (la position la plus à droite l'emporte)
SECTION_HEADING = re.compile(r"^\s*\d{1,2}(?:\.\d{1,2}){0,2}\.\s+[A-ZÉÈ][^\n]{2,80}$", re.MULTILINE)
SECTION_TO_CHECK = re.compile(
    r"(?:mat[ée]riaux|produits)[^\n]{0,40}?(?:susceptibles\s+de\s+contenir|non\s+(?:accessibles|investigu[ée]s|sond[ée]s))"
    r"|(?:mat[ée]riaux|produits)[^\n]{0,40}?(?:en\s+attente|[àa]\s+sonder)",
    re.IGNORECASE,
)

SECTION_IGNORE = re.compile(
    r"[ée]valuations?\s+p[ée]riodiques?|travaux\s+de\s+(?:retrait|confinement)|mesures\s+d['’]\s*empoussi[èe]rement"
    r"|historique\s+des\s+dates|liste\s+des\s+(?:diff[ée]rents\s+)?rep[ée]rages|rapports?\s+de\s+rep[ée]rages?\s*$"
    # rapports précédents remis à l'opérateur, investigations non réalisées : pas de matériau conclu ici
    r"|rapport\s*\(?s?\)?\s+pr[ée]c[ée]dent|investigations?\s+(?:non\s+r[ée]alis[ée]es|approfondies)"
    r"|locaux\s+et\s+zones\s+n[ée]cessitant|composants\s+de\s+la\s+construction\s+n[ée]cessitant"
    # annexe photographique : « Photos représentant des matériaux et produits contenant de l'amiante »
    r"|photos?\s+repr[ée]sentant|reportage\s+photographique",
    re.IGNORECASE | re.MULTILINE,
)

# ------------------------------------------------------------------ colonnes
COL_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("survey_type", re.compile(r"type\s+de\s+rep[ée]rage", re.IGNORECASE)),
    ("location", re.compile(r"localisation|b[aâ]timent|local|zone|lieu|emplacement|pi[èe]ce", re.IGNORECASE)),
    # « Partie de composant » (Qualiconsult) : précise le composant, ex. « Façade » / « crépi sur ITE »
    ("part", re.compile(r"partie\s+(?:d[ue]\s+)?(?:composant|l['’]\s*ouvrage)", re.IGNORECASE)),
    # « Partie d'ouvrage » (Bureau Veritas, tableau de conclusion) : c'est le matériau, l'ouvrage le précise
    ("material", re.compile(r"partie\s+d['’]\s*ouvrage", re.IGNORECASE)),
    ("material", re.compile(r"mat[ée]riau|produit|composant|d[ée]signation|ouvrage|description", re.IGNORECASE)),
    ("criteria", re.compile(r"crit[èe]re|permis\s+de\s+conclure|mode\s+de\s+conclusion|justification|m[ée]thode", re.IGNORECASE)),
    ("sample_ref", re.compile(r"pr[ée]l[èe]vement|\bpr[ée]l\b\.?|[ée]chantillon|sondage|r[ée]f[ée]rence|r[ée]f\.?\s*(?:action|pr[ée]l)", re.IGNORECASE)),
    ("lab_ref", re.compile(r"n[°o]\s*(?:d['’]\s*)?analyses?|analyse\s+n[°o]|labo|visuel\s*\*?\s*n[°o]|marquage", re.IGNORECASE)),
    ("result", re.compile(r"r[ée]sultat|conclusion|amiante|pr[ée]sence|statut", re.IGNORECASE)),
    ("survey_date", re.compile(r"date", re.IGNORECASE)),
    ("condition", re.compile(r"[ée]tat\s+de\s+conservation|score|grille", re.IGNORECASE)),
]
LEVEL = re.compile(
    r"^\s*(rez[-\s]de[-\s]chauss[ée]e|sous[-\s]sol|r\s?\+\s?\d+|r\s?-\s?\d+|\d+(?:er|e|[èe]me)\s+[ée]tage|[ée]tage\s+\d+|niveau\s+-?\d+|combles?|toitures?|fa[çc]ades?)\b",
    re.IGNORECASE,
)
REPORT_BANNER = re.compile(r"immeuble\W*b\W*[aâ]\W*t\W*i\W+concern|ce\s+rapport\s+ne\s+peut\s+[êe]tre\s+utilis", re.IGNORECASE)
LAB_NUMBER = re.compile(r"^\d{1,4}[A-Za-z]?$")
POSITIVE_CELL = re.compile(r"pr[ée]sence|amiant[ée]|positif|\boui\b|contient\s+de\s+l", re.IGNORECASE)
NEGATIVE_CELL = re.compile(r"absence|non\s+amiant|n[ée]gatif|\bnon\b|ne\s+contient\s+pas|non\s+d[ée]tect", re.IGNORECASE)


@dataclass
class TableRow:
    page_number: int
    cells: dict[str, str]
    raw_cells: list[str]
    lab_numbers: list[str] = field(default_factory=list)
    annotations: list[str] = field(default_factory=list)
    struck: bool = False
    section_status: str | None = None
    section_title: str | None = None
    excerpt: str = ""
    # Le tableau a sa propre colonne de n° de prélèvement / d'analyse : « Résultat d'analyse E57 » y est un renvoi
    sample_column: bool = True


@dataclass
class PageTables:
    page_number: int
    rows: list[TableRow] = field(default_factory=list)
    headers_found: int = 0
    last_section: tuple[str, str] | None = None  # (statut, titre) en vigueur en bas de page


def _clean(value: str | None) -> str:
    return re.sub(r"\s+", " ", (value or "").replace("\u00ad", "")).strip()


def section_in_text(text: str) -> tuple[str, str] | None:
    """Dernier titre de section (statut, titre) rencontré dans un texte."""
    best: tuple[int, str, str] | None = None
    # « il n'a pas été repéré de matériaux et produits contenant de l'amiante » : phrase négative, pas un titre positif
    negated = [m.span() for m in SECTION_NONE.finditer(text or "")]
    for status, pattern in (("NON_AMIANTE", SECTION_NEGATIVE), ("NON_AMIANTE", SECTION_NONE), ("AMIANTE", SECTION_POSITIVE), ("A_VERIFIER", SECTION_TO_CHECK),
                            ("IGNORER", SECTION_IGNORE), ("FIN", SECTION_RESET), ("FIN", SECTION_HEADING)):
        for m in pattern.finditer(text or ""):
            if status == "AMIANTE" and any(a <= m.start() < b for a, b in negated):
                continue
            if status == "A_VERIFIER":
                ls, le = text.rfind("\n", 0, m.start()) + 1, text.find("\n", m.end())
                if len(_clean(text[ls: le if le != -1 else len(text)])) > 100:
                    continue  # phrase du programme de repérage (« produits susceptibles de contenir … affectés par les travaux »)
            # « ne contenant pas » contient « contenant » : la négation gagne à position égale
            if best is None or m.start() > best[0] or (m.start() == best[0] and status == "NON_AMIANTE"):
                line_start = text.rfind("\n", 0, m.start()) + 1
                line_end = text.find("\n", m.end())
                title = _clean(text[line_start: line_end if line_end != -1 else len(text)])
                best = (m.start(), status, title)
    return (best[1], best[2]) if best else None


def _map_columns(header: list[str]) -> dict[int, str]:
    mapping: dict[int, str] = {}
    used: set[str] = set()
    for idx, cell in enumerate(header):
        text = _clean(cell)
        if not text:
            continue
        for name, pattern in COL_PATTERNS:
            if name in used:
                continue
            if pattern.search(text):
                # « Ouvrage » puis « Matériau / Produit » (Bureau Veritas) : l'ouvrage précise le matériau
                if (name == "material" and not re.search(r"mat[ée]riau|produit", text, re.IGNORECASE)
                        and "part" not in used
                        and any(re.search(r"mat[ée]riau|produit|partie\s+d['’]\s*ouvrage", _clean(h), re.IGNORECASE)
                                for h in header[idx + 1:])):
                    mapping[idx] = "part"
                    used.add("part")
                    break
                # « CRITERES AYANT PERMIS DE CONCLURE » ne doit pas être pris pour « résultat/conclusion »
                if name == "result" and re.search(r"crit[èe]re|permis", text, re.IGNORECASE):
                    continue
                mapping[idx] = name
                used.add(name)
                break
        else:
            # 2e colonne « Conclusion » après « Résultat » (« Négatif sur analyse ») : c'est le critère de conclusion
            if idx not in mapping and "criteria" not in used and "result" in used and re.search(r"conclusion", text, re.IGNORECASE):
                mapping[idx] = "criteria"
                used.add("criteria")
    return mapping


def _is_annotation_color(color: int) -> bool:
    r, g, b = (color >> 16) & 255, (color >> 8) & 255, color & 255
    return max(r, g, b) - min(r, g, b) > 80  # rouge, bleu, vert... (le noir et les gris sont exclus)


def _spans(page: pymupdf.Page) -> list[dict[str, Any]]:
    spans: list[dict[str, Any]] = []
    for block in page.get_text("dict").get("blocks", []):
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                if span.get("text", "").strip():
                    spans.append(span)
    return spans


def _strike_lines(page: pymupdf.Page) -> list[pymupdf.Rect]:
    """Traits colorés fins (ratures manuscrites ou numériques)."""
    rects: list[pymupdf.Rect] = []
    try:
        drawings = page.get_drawings()
    except Exception:  # noqa: BLE001
        return rects
    for d in drawings:
        color = d.get("color")
        if not color:
            continue
        rgb = [int(c * 255) for c in color[:3]]
        if max(rgb) - min(rgb) <= 80:
            continue
        rect = pymupdf.Rect(d["rect"])
        if rect.height <= 12 and rect.width >= 6:
            rects.append(rect)
    return rects


def _cell_text(spans: list[dict[str, Any]], rect: tuple[float, float, float, float] | None) -> str:
    """Texte imprimé d'une cellule (les annotations colorées sont exclues et rapportées à part)."""
    if rect is None:
        return ""
    cell = pymupdf.Rect(rect)
    picked = []
    for s in spans:
        if _is_annotation_color(int(s.get("color", 0))):
            continue
        b = pymupdf.Rect(s["bbox"])
        cx, cy = (b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2
        if cell.x0 - 1 <= cx <= cell.x1 + 1 and cell.y0 - 1 <= cy <= cell.y1 + 1:
            picked.append((round(b.y0 / 3), b.x0, s["text"]))
    picked.sort()
    return _clean(" ".join(t for _, _, t in picked))


def _centre_in(rect: pymupdf.Rect, top: float, bottom: float) -> bool:
    cy = (rect.y0 + rect.y1) / 2
    return top - 1 <= cy <= bottom + 1


@dataclass
class TableTemplate:
    """Colonnes d'un tableau reconnu, réutilisées quand il continue sur la page suivante sans en-tête."""
    columns: list[tuple[float, float, str | None]]  # (x0, x1, nom ou None)
    lab_columns: list[int]

    @property
    def sample_column(self) -> bool:
        return bool(self.lab_columns) or any(name in ("sample_ref", "lab_ref") for _, _, name in self.columns)

    def match(self, table: Any) -> dict[int, str] | None:
        cells = next((r.cells for r in table.rows if r.cells and all(c is not None for c in r.cells)), None)
        if not cells:
            return None
        # Même colonnes, éventuellement encadrées de colonnes de marge vides (cellules ajoutées à gauche/droite)
        mapping: dict[int, str] = {}
        for x0, x1, name in self.columns:
            idx = next((i for i, c in enumerate(cells) if abs(c[0] - x0) <= 6 and abs(c[2] - x1) <= 6), None)
            if idx is None:
                if name is None:
                    continue  # colonne de marge sans titre absente sur cette page
                return None
            if name:
                mapping[idx] = name
        return mapping


@dataclass
class TableState:
    section: tuple[str, str] | None = None
    template: TableTemplate | None = None


def _template_from(table: Any, header_idx: int, mapping: dict[int, str]) -> TableTemplate | None:
    width = max((len(r.cells) for r in table.rows[header_idx:]), default=0)
    # en-tête ou lignes à cellules fusionnées : chaque colonne est prise sur la première ligne où elle existe
    cells = [next((r.cells[i] for r in table.rows[header_idx:] if i < len(r.cells) and r.cells[i] is not None), None)
             for i in range(width)]
    if not cells or any(cells[i] is None for i in mapping if i < width):
        return None
    header = table.extract()[header_idx]
    lab_cols = [i for i, h in enumerate(header) if i not in mapping and (not _clean(h) or re.fullmatch(r"[\d\s]+", _clean(h)))]
    columns = [(c[0], c[2], mapping.get(i)) for i, c in enumerate(cells) if c is not None]
    kept = [i for i, c in enumerate(cells) if c is not None]
    return TableTemplate(columns=columns, lab_columns=[kept.index(i) for i in lab_cols if i in kept])


def extract_page_tables(page: pymupdf.Page, state: TableState, layout: dict[str, Any] | None = None) -> PageTables:
    """Lit les tableaux d'une page. `state` (section, colonnes) est mis à jour pour la page suivante.
    `layout` : zones « tableau » déjà calculées en passe 1 (évite de relancer l'analyse de mise en page)."""
    number = page.number + 1
    result = PageTables(page_number=number, last_section=state.section)
    reuse_layout_tables(page, layout)
    try:
        found = page.find_tables(strategy="lines_strict")
    except Exception as exc:  # noqa: BLE001
        log.warning("Détection de tableaux impossible page %s : %s", number, exc)
        return result
    if not found.tables:
        continued = _continued_rows(page, state)
        if continued:
            result.rows.extend(continued)
            result.headers_found += 1
        page_text = page.get_text("text", sort=True) or ""
        sec = section_in_text(page_text)
        if sec:
            state.section, state.template = sec, None
        result.last_section = state.section
        return result

    spans = _spans(page)
    strikes = _strike_lines(page)
    words = page.get_text("words")

    for t_index, table in enumerate(sorted(found.tables, key=lambda t: t.bbox[1])):
        bbox = pymupdf.Rect(table.bbox)
        # Titre de section entre le haut de la page (ou le tableau précédent) et ce tableau
        above = page.get_text("text", clip=pymupdf.Rect(0, 0, page.rect.width, bbox.y0), sort=True) or ""
        sec = section_in_text(above)
        if sec and sec != state.section:
            state.section, state.template = sec, None
        elif sec is None and t_index == 0 and re.search(r"\S", _strip_header(above)):
            pass  # texte libre au-dessus sans titre reconnu : la section en cours reste valable
        rows = table.extract()
        if not rows:
            continue
        if REPORT_BANNER.search(" ".join(_clean(c) for row in rows[:3] for c in row)):
            continue  # cartouche d'en-tête répété sur chaque page (« Immeuble bâti concerné : … »)
        header_idx = None
        mapping: dict[int, str] = {}
        for i, row in enumerate(rows[:3]):
            candidate = _map_columns(row)
            if "material" in candidate.values() and len(candidate) >= 2:
                header_idx, mapping = i, candidate
                break
        # Titre de section dans la 1re ligne du tableau (cellule fusionnée « b) MATÉRIAUX … NE CONTENANT PAS … »)
        lead_rows = rows[:header_idx] if header_idx is not None else rows[:1]
        for lead in lead_rows:
            texts = [_clean(c) for c in lead if c and _clean(c)]
            if len(texts) == 1:
                lead_sec = section_in_text(texts[0])
                if lead_sec and lead_sec != state.section:
                    state.section, state.template = lead_sec, None
        lab_cols: list[int] = []
        if header_idx is not None:
            state.template = _template_from(table, header_idx, mapping)
            lab_cols = state.template.lab_columns if state.template else []
            first_data = header_idx + 1
        elif state.template is not None and (reused := state.template.match(table)):
            mapping, lab_cols, first_data = reused, state.template.lab_columns, 0
        else:
            continue
        if state.section and state.section[0] == "IGNORER":
            continue  # évaluations périodiques, travaux de retrait... : pas de nouveau matériau
        result.headers_found += 1
        columns = state.template.columns if state.template else []
        mapped_right = max((x1 for _, x1, name in columns if name), default=bbox.x1)

        for i in range(first_data, len(rows)):
            row_cells = table.rows[i].cells
            row_bbox = pymupdf.Rect(table.rows[i].bbox)
            top, bottom = row_bbox.y0, row_bbox.y1
            row_spans = [sp for sp in spans if _centre_in(pymupdf.Rect(sp["bbox"]), top, bottom)
                         and bbox.x0 - 1 <= (sp["bbox"][0] + sp["bbox"][2]) / 2 <= bbox.x1 + 1]
            notes_spans = [sp for sp in row_spans if _is_annotation_color(int(sp.get("color", 0)))]
            if row_spans and len(notes_spans) >= 0.6 * len(row_spans):
                notes_spans = []  # tableau imprimé en couleur (ex. matériaux amiantés en rouge) : pas une annotation
            if notes_spans:
                raw = [_cell_text(spans, c) for c in row_cells]
            else:
                raw = [_clean(c) for c in rows[i]]
            if len(raw) < len(rows[i]):
                raw += [""] * (len(rows[i]) - len(raw))
            # Résultat imprimé en couleur par le modèle du rapport (« Négatif » vert, « Positif » rouge) :
            # c'est la valeur de la cellule, pas une annotation manuscrite
            for idx, name in mapping.items():
                if name != "result" or idx >= len(row_cells) or row_cells[idx] is None or raw[idx]:
                    continue
                cell = pymupdf.Rect(row_cells[idx])
                coloured = [sp for sp in notes_spans if cell.contains(pymupdf.Rect(sp["bbox"]).tl + (1, 1))]
                text = _clean(" ".join(sp["text"] for sp in coloured))
                if coloured and _status_from_cell(text):
                    raw[idx] = text
                    notes_spans = [sp for sp in notes_spans if sp not in coloured]
            filled = {v for v in raw if v}
            if not filled or (len(filled) == 1 and len(raw) >= 3):
                continue  # ligne vide, note de bas de tableau ou cellule fusionnée isolée
            cells = {name: raw[idx] for idx, name in mapping.items() if idx < len(raw) and raw[idx]}
            if not cells.get("material"):
                continue
            if not set(cells) - {"material", "part", "survey_date", "survey_type"}:
                continue  # ni localisation, ni conclusion, ni n° : cartouche ou liste de composants inspectés
            tr = TableRow(page_number=number, cells=cells, raw_cells=raw,
                          section_status=state.section[0] if state.section and state.section[0] != "FIN" else None,
                          section_title=state.section[1] if state.section else None,
                          sample_column=(state.template.sample_column if state.template
                                         else any(n in ("sample_ref", "lab_ref") for n in mapping.values())))
            # N° d'analyse : colonne sans titre (ou numérotée) dans le tableau, ou note à droite du tableau
            for w in words:
                wr = pymupdf.Rect(w[:4])
                if not _centre_in(wr, top, bottom) or not LAB_NUMBER.match(w[4]):
                    continue
                cx = (wr.x0 + wr.x1) / 2
                covering = [ci for ci, (x0, x1, _) in enumerate(columns) if x0 - 1 <= cx <= x1 + 1]
                in_lab_col = bool(covering) and covering[0] in lab_cols and cx >= mapped_right - 1
                if in_lab_col or wr.x0 >= bbox.x1 - 1:
                    tr.lab_numbers.append(w[4])
            notes = [sp["text"].strip() for sp in notes_spans]
            tr.annotations = [n for n in notes if n and not LAB_NUMBER.match(n)]
            for n in notes:
                if LAB_NUMBER.match(n) and n not in tr.lab_numbers:
                    tr.lab_numbers.append(n)
            tr.struck = any(_centre_in(r, top, bottom) and r.x0 >= bbox.x0 - 5 and r.x1 <= bbox.x1 + 5 for r in strikes)
            parts = [v for v in raw if v]
            if tr.lab_numbers:
                parts.append("N° analyse " + " ".join(tr.lab_numbers))
            if tr.annotations:
                parts.append("Annotation : " + " ".join(tr.annotations))
            tr.excerpt = shorten(" | ".join(parts), 400) or ""
            prev = result.rows[-1] if result.rows else None
            if (prev is not None and prev.page_number == number and not prev.cells.get("location")
                    and not prev.cells.get("sample_ref") and not prev.cells.get("lab_ref") and not prev.lab_numbers
                    and sample_id_in_criteria(prev.cells.get("criteria")) is None
                    and re.match(r"[a-zàâéèêîôûç]", tr.cells.get("material", ""))):
                # Ligne coupée en deux par le tableau (« Revêtements de sol et murs / Revêtements » puis
                # « de murs / peinture… ») : le début rejoint la ligne qui le complète
                for name, value in prev.cells.items():
                    tr.cells[name] = _clean(f"{value} {tr.cells.get(name, '')}")
                tr.excerpt = shorten(f"{prev.excerpt} | {tr.excerpt}", 400) or ""
                result.rows.pop()
            result.rows.append(tr)

    tail = page.get_text("text", clip=pymupdf.Rect(0, max(t.bbox[3] for t in found.tables), page.rect.width, page.rect.height), sort=True) or ""
    sec = section_in_text(tail)
    if sec and sec != state.section:
        state.section, state.template = sec, None
    result.last_section = state.section
    return result


def _continued_rows(page: pymupdf.Page, state: TableState) -> list[TableRow]:
    """Fin d'un tableau en haut de page, dessinée en cellules colorées sans traits (non détectée comme tableau) :
    lue dans les colonnes du tableau de la page précédente."""
    template = state.template
    if template is None or (state.section and state.section[0] == "IGNORER"):
        return []
    named = [(x0, x1, name) for x0, x1, name in template.columns if name]
    if "material" not in {n for _, _, n in named}:
        return []
    left, right = template.columns[0][0], template.columns[-1][1]
    # Cellules (fonds) alignées sur les colonnes du tableau, en haut de page et d'un seul bloc
    rects = sorted((d["rect"] for d in page.get_drawings()
                    if d.get("rect") is not None and d["rect"].x0 >= left - 6 and d["rect"].x1 <= right + 6
                    and any(abs(d["rect"].x0 - x0) <= 6 for x0, _, _ in template.columns)),
                   key=lambda r: r.y0)
    if not rects or rects[0].y0 > page.rect.height * 0.35:
        return []
    top, bottom = rects[0].y0, rects[0].y1
    for r in rects[1:]:
        if r.y0 > bottom + 3:
            break
        bottom = max(bottom, r.y1)
    if bottom - top < 12:
        return []
    cells: dict[str, str] = {}
    raw: list[str] = []
    for x0, x1, name in template.columns:
        text = _clean(page.get_text("text", clip=pymupdf.Rect(x0, top, x1, bottom), sort=True))
        raw.append(text)
        if name and text:
            cells[name] = text
    if not cells.get("material") or len([v for v in raw if v]) < 2:
        return []
    tr = TableRow(page_number=page.number + 1, cells=cells, raw_cells=raw,
                  section_status=state.section[0] if state.section and state.section[0] != "FIN" else None,
                  section_title=state.section[1] if state.section else None,
                  sample_column=template.sample_column)
    tr.excerpt = shorten(" | ".join(v for v in raw if v), 400) or ""
    return [tr]


def _strip_header(text: str) -> str:
    lines = [l for l in (text or "").splitlines()
             if l.strip() and not re.match(r"\s*(contrat|rap\.|rapport|date|page|aff\.)\s*(n[°o]\s*)?:", l, re.IGNORECASE)]
    return "\n".join(lines)


def _split_location(location: str) -> tuple[str | None, str | None]:
    m = LEVEL.match(location or "")
    if not m:
        return None, (location or None)
    level = _clean(m.group(1))
    rest = _clean(location[m.end():]) or None
    return level, rest


_CRITERIA_CODES = {"AN": "ANALYSE", "DC": "DOCUMENT_TECHNIQUE", "MA": "DOCUMENT_TECHNIQUE", "PN": "JUGEMENT_PERSONNEL",
                   "JP": "JUGEMENT_PERSONNEL"}


def _mode_from_criteria(text: str) -> str:
    if not text:
        return "A_VERIFIER"
    # Codes de la légende (Bureau Veritas) : AN = analyse, DC = document consulté, MA = marquage,
    # PN = ne contient pas d'amiante par nature
    code = _clean(text).upper()
    if code in _CRITERIA_CODES:
        return _CRITERIA_CODES[code]
    if POST_1997.search(text):
        return "POSTERIEUR_1997"
    if JUDGEMENT.search(text) or re.search(r"connaissance\s+de\s+l['’]\s*op[ée]rateur|jugement|visuel|par\s+nature"
                                           r"|non\s+susceptible\s+de\s+contenir",
                                           text, re.IGNORECASE):
        return "JUGEMENT_PERSONNEL"
    if TECH_DOC.search(text) or re.search(r"document|marquage|fiche", text, re.IGNORECASE):
        return "DOCUMENT_TECHNIQUE"
    if re.search(r"analyse|pr[ée]l[èe]vement|labo|r[ée]sultat", text, re.IGNORECASE):
        return "ANALYSE"
    return "A_VERIFIER"


def _status_from_cell(text: str) -> str | None:
    if not text:
        return None
    pos, neg = bool(POSITIVE_CELL.search(text)), bool(NEGATIVE_CELL.search(text))
    if pos and not neg:
        return "AMIANTE"
    if neg and not pos:
        return "NON_AMIANTE"
    return None


def rows_to_materials(rows: list[TableRow]) -> list[dict[str, Any]]:
    """Convertit les lignes lues en matériaux candidats (validés ensuite contre le texte de la page)."""
    out: list[dict[str, Any]] = []
    for r in rows:
        # « Rdc Salle M07, Salle M07, Salle M17 » (une zone, plusieurs prélèvements) : chaque pièce une fois
        location = ", ".join(dict.fromkeys(p.strip() for p in r.cells.get("location", "").split(",") if p.strip()))
        level, room = _split_location(location)
        criteria = r.cells.get("criteria", "")
        cell_status = _status_from_cell(r.cells.get("result", ""))
        status = cell_status or r.section_status or "A_VERIFIER"
        uncertain: set[str] = {"material_type"}
        if cell_status and r.section_status and cell_status != r.section_status and r.section_status != "A_VERIFIER":
            status = "A_VERIFIER"
            uncertain.add("status")
        mode = _mode_from_criteria(criteria)
        if mode == "A_VERIFIER" and cell_status and (r.cells.get("sample_ref") or r.lab_numbers):
            mode = "ANALYSE"  # n° de prélèvement et résultat dans la ligne : conclusion sur analyse
        if mode == "A_VERIFIER":
            uncertain.add("conclusion_mode")
        sample_ref = r.cells.get("sample_ref") or None
        if sample_ref:
            # « P13 / P », « P16* / N » : n° du prélèvement, « * » = élément témoin, P/N = positif/négatif
            flagged = re.fullmatch(r"([A-Z]{0,3}\d{1,4}[A-Z]?(?:_ant)?)\s*\*?\s*(?:/\s*)?([PN])?", sample_ref.strip())
            if flagged:
                sample_ref = flagged.group(1)
            elif sample_ref.strip() in ("/", "-"):
                sample_ref = None
        renvoi = re.search(r"\b(?:dito|idem)\b", f"{r.cells.get('material', '')} {criteria}", re.IGNORECASE)
        if not sample_ref and not r.sample_column and not renvoi:
            # Pas de colonne de n° : « Résultat d'analyse P3, Résultat d'analyse P5 » donne les prélèvements de la ligne
            own = [re.sub(r"\s+", "", x).upper() for x in _OWN_SAMPLES.findall(criteria)]
            sample_ref = ", ".join(dict.fromkeys(own)) or None
        lab_ref = r.cells.get("lab_ref") or (", ".join(r.lab_numbers) if r.lab_numbers else None)
        if not (cell_status or r.section_status or sample_ref or lab_ref or criteria or r.annotations or r.struck):
            continue  # tableau hors section, sans résultat ni n° (fiche de l'immeuble, parties prenantes) : pas un matériau
        if not (sample_ref or lab_ref):
            # N° écrit dans la colonne des critères : « Réf PV : B1_B1 », « Analyse prélèvement E33 15180588 »
            lab_ref = sample_id_in_criteria(criteria)
        if mode == "ANALYSE" and not (sample_ref or lab_ref):
            uncertain.update({"sample_ref", "lab_ref"})
        if not sample_ref:
            uncertain.add("sample_ref")
        if not room:
            uncertain.add("room")
        if not r.cells.get("material"):
            uncertain.add("material")
        if r.annotations or r.struck:
            uncertain.add("status")
            status = "A_VERIFIER" if _annotation_contradicts(r) else status
        material = r.cells.get("material") or None
        if material and r.cells.get("part") and not same_text(material, r.cells["part"]):
            material = f"{material} / {r.cells['part']}"
        out.append({
            "material": material,
            "material_type": None,
            "location": level,
            "room": room,
            "sample_ref": sample_ref,
            "lab_ref": lab_ref,
            "status": status,
            "conclusion_mode": mode,
            "justification": _justification(r) or None,
            "justification_ref": None,
            "dossier_number": None,
            "source_page": r.page_number,
            "source_excerpt": r.excerpt,
            "uncertain_fields": sorted(uncertain),
            "_section": r.section_title,
            "_survey_date": r.cells.get("survey_date"),
            "_cited_report": cited_report(criteria),
            "_annotations": r.annotations,
            "_struck": r.struck,
        })
    return out


_OWN_SAMPLES = re.compile(r"r[ée]sultat\s+d['’]?\s*analyse\s+([A-Z]{1,3}\s?\d{1,4}[A-Z]?)(?![A-Za-z0-9])", re.IGNORECASE)
_CRITERIA_PV = re.compile(r"R[ée]f\.?\s*PV\s*:?\s*([A-Z]{0,3}\s?\d{1,4}[A-Z]?)(?![A-Za-z0-9])", re.IGNORECASE)
_CRITERIA_SAMPLE = re.compile(
    r"\banalyse(?:\s+(?:du\s+)?pr[ée]l[èe]vement)?\s*(?:n[°o]\s*)?([A-Z]{1,3}\s?\d{1,4}[A-Z]?)\b", re.IGNORECASE)
_CITED_NUMBER = re.compile(r"(?<![\w/])(\d{2}\s?\d{3}\s?\d{3,4})(?![\w/])")


def sample_id_in_criteria(criteria: str | None) -> str | None:
    """N° d'échantillon cité dans la colonne des critères, sinon None (jamais deviné)."""
    text = criteria or ""
    m = _CRITERIA_PV.search(text)
    if m is None:
        m = _CRITERIA_SAMPLE.search(text)
        # « Résultat d'analyse E57 », « idem analyse E1 » : renvoi au résultat d'un autre échantillon
        if m and re.search(r"(r[ée]sultat\s+d['’]?\s*|idem\s+|dito\s+)$", text[:m.start()], re.IGNORECASE):
            return None
    return re.sub(r"\s+", "", m.group(1)).upper() if m else None


def cited_report(criteria: str | None) -> str | None:
    """N° d'un rapport cité comme source du résultat (« … 15180588 », « rapport 14135362 »)."""
    m = _CITED_NUMBER.search(criteria or "")
    return re.sub(r"\s+", "", m.group(1)) if m else None


def _justification(r: TableRow) -> str:
    parts = []
    if r.cells.get("criteria"):
        parts.append(r.cells["criteria"])
    if r.cells.get("survey_date") or r.cells.get("survey_type"):
        parts.append("Repérage " + " ".join(v for v in (r.cells.get("survey_type"), r.cells.get("survey_date")) if v))
    if r.cells.get("condition"):
        parts.append(f"État de conservation : {r.cells['condition']}")
    return shorten(" — ".join(parts), 300) or ""


def _annotation_contradicts(r: TableRow) -> bool:
    text = " ".join(r.annotations)
    if not text or not r.section_status:
        return bool(r.struck and not r.annotations)
    folded = strip_accents(text).lower()
    if r.section_status == "AMIANTE" and re.search(r"ne\s+contient\s+pas|absence|non\s+amiant|negatif", folded):
        return True
    if r.section_status == "NON_AMIANTE" and re.search(r"contient\s+de\s+l|presence|amiante\s+detect|positif", folded):
        return True
    return False


def same_text(a: str, b: str) -> bool:
    return norm(a) == norm(b)
