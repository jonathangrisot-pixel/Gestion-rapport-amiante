"""Hyperliens internes « petit œil » dans le PDF final (PyMuPDF).

Pour chaque ligne exportée : on repère la ligne dans les pages du tableau (pages <= min_page)
grâce à son texte d'ancrage, on place le lien sur l'icône œil de la même ligne (ou sur l'ancre),
puis on cible la première page > min_page contenant le n° de dossier (sinon la référence d'analyse).
"""
from __future__ import annotations

import hashlib
import logging
import re
import uuid
from typing import Any

import pymupdf

from .db import Database
from .pdf_utils import open_pdf

log = logging.getLogger(__name__)

EYE_GLYPHS = ("👁", "\U0001F441\uFE0F", "◉", "👀")
EYE_BLUE = (0.05, 0.35, 0.75)


def _thumb(page: pymupdf.Page) -> bytes:
    """Vignette en niveaux de gris (≈ 40 × 56) pour reconnaître une page d'un PDF à l'autre."""
    zoom = 40 / max(page.rect.width, 1)
    return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY, alpha=False).samples


def _distance(a: bytes, b: bytes) -> float:
    n = min(len(a), len(b))
    if not n:
        return 1e9
    return sum(abs(a[i] - b[i]) for i in range(n)) / n + abs(len(a) - len(b))


class PageMapper:
    """Page du rapport importé (bulletin p. 121) → même page dans le PDF final déposé, qui peut avoir des pages en
    plus ou en moins (p. 123). On compare l'aspect des pages autour de la position attendue."""

    def __init__(self, source: pymupdf.Document | None, target: pymupdf.Document, spread: int = 25):
        self.source, self.target, self.spread = source, target, spread
        self.thumbs: dict[int, bytes] = {}
        self.cache: dict[int, int | None] = {}

    def _t(self, index: int) -> bytes:
        if index not in self.thumbs:
            self.thumbs[index] = _thumb(self.target[index])
        return self.thumbs[index]

    def _candidates(self, page_number: int) -> list[int]:
        """Pages du PDF déposé qui ressemblent à la page du rapport importé (plusieurs si pages quasi identiques)."""
        ref = _thumb(self.source[page_number - 1])
        lo, hi = max(0, page_number - 1 - self.spread), min(self.target.page_count, page_number + self.spread)
        scored = sorted((_distance(ref, self._t(i)), i) for i in range(lo, hi))
        if not scored or scored[0][0] >= 12:
            return []
        return [i for d, i in scored if d - scored[0][0] <= 0.5]

    def map_all(self, page_numbers: set[int]) -> None:
        """Pages sans ambiguïté d'abord ; les pages quasi identiques (scans) prennent ensuite le même décalage que la
        page reconnue la plus proche."""
        if self.source is None:
            for n in page_numbers:
                self.cache[n] = n - 1 if 1 <= n <= self.target.page_count else None
            return
        pending: dict[int, list[int]] = {}
        for n in sorted(page_numbers):
            cands = self._candidates(n) if 1 <= n <= self.source.page_count else []
            if len(cands) == 1:
                self.cache[n] = cands[0]
            else:
                pending[n] = cands
        sure = {n: i - (n - 1) for n, i in self.cache.items() if i is not None}
        for n, cands in pending.items():
            result = None
            if cands and sure:
                near = min(sure, key=lambda k: abs(k - n))
                fit = [i for i in cands if i - (n - 1) == sure[near]]
                result = fit[0] if len(fit) == 1 else None
            self.cache[n] = result

    def map(self, page_number: int) -> int | None:
        """Index (0-based) dans le PDF déposé, ou None si aucune page ne ressemble assez."""
        if page_number not in self.cache:
            self.map_all({page_number})
        return self.cache[page_number]


def _draw_eye(page: pymupdf.Page, x: float, y_mid: float) -> pymupdf.Rect:
    """Petit œil bleu dessiné (le PDF final n'en a pas toujours) ; retourne sa zone cliquable."""
    w, h = 12.0, 7.0
    rect = pymupdf.Rect(x, y_mid - h / 2, x + w, y_mid + h / 2)
    shape = page.new_shape()
    shape.draw_oval(rect)
    shape.finish(color=EYE_BLUE, fill=None, width=0.9)
    r = h * 0.32
    shape.draw_circle(pymupdf.Point(x + w / 2, y_mid), r)
    shape.finish(color=EYE_BLUE, fill=EYE_BLUE, width=0)
    shape.commit()
    return rect + (-2, -2, 2, 2)


def _zpso_lines(pdf: pymupdf.Document, last: int) -> dict[int, tuple[int, float, float]]:
    """Rapport par ZPSO : n° de ZPSO → (page, milieu vertical de la ligne, bord droit du tableau), lu dans la
    colonne « ZPSO » des tableaux de conclusion (en-tête sur la 1re page, colonne au même endroit ensuite)."""
    found: dict[int, tuple[int, float, float]] = {}
    column: tuple[float, float] | None = None
    for pno in range(last):
        page = pdf[pno]
        words = page.get_text("words")
        head = [w for w in words if w[4] == "ZPSO"]
        if head:
            column = (head[0][0] - 12, head[0][2] + 12)
        elif column is None:
            continue
        right = max((w[2] for w in words if w[1] > 60 and w[3] < page.rect.height - 60), default=page.rect.width - 60)
        hits = 0
        for w in words:
            if re.fullmatch(r"\d{1,3}", w[4]) and column[0] <= (w[0] + w[2]) / 2 <= column[1]:
                n = int(w[4])
                if n not in found:
                    found[n] = (pno, (w[1] + w[3]) / 2, right)
                    hits += 1
        if not head and hits == 0:
            column = None  # fin des tableaux de conclusion
    return found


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


_TOKEN = re.compile(rb"\((?:\\.|[^\\)])*\)|<<|>>|<[0-9A-Fa-f\s]*>|/[^\s/\[\]()<>{}%]+|[-+]?(?:\d+\.?\d*|\.\d+)"
                    rb"|[A-Za-z'\"*]+|\[|\]")


def _form_places(pdf: pymupdf.Document, page: pymupdf.Page) -> list[tuple[int, pymupdf.Rect]]:
    """Petits dessins insérés comme objets (Form XObject), avec leur position : c'est ainsi que Word pose les icônes."""
    forms = {name: (xref, bbox) for xref, name, _inv, bbox in page.get_xobjects()}
    if not forms:
        return []
    out: list[tuple[int, pymupdf.Rect]] = []
    ctm, stack, nums, name = pymupdf.Matrix(1, 0, 0, 1, 0, 0), [], [], None
    for tok in _TOKEN.findall(page.read_contents()):
        head = tok[:1]
        if head in b"-+.0123456789":
            nums.append(float(tok))
            continue
        if head == b"/":
            name, nums = tok[1:].decode("latin-1"), []
            continue
        if tok == b"q":
            stack.append(ctm)
        elif tok == b"Q":
            ctm = stack.pop() if stack else ctm
        elif tok == b"cm" and len(nums) >= 6:
            ctm = pymupdf.Matrix(*nums[-6:]) * ctm
        elif tok == b"Do" and name in forms and pdf.xref_get_key(forms[name][0], "Subtype")[1] == "/Form":
            out.append((forms[name][0], pymupdf.Rect(forms[name][1]) * ctm * page.transformation_matrix))
        nums = []
    return out


def _drawn_eyes(pdf: pymupdf.Document, last: int) -> dict[int, list[pymupdf.Rect]]:
    """Yeux déjà présents sous forme d'icône : la petite icône carrée la plus répétée des pages de tableaux."""
    placed: dict[int, list[tuple[str, pymupdf.Rect]]] = {}
    count: dict[str, int] = {}
    for pno in range(last):
        try:
            items = _form_places(pdf, pdf[pno])
        except Exception:  # noqa: BLE001 - page illisible : pas d'icône
            continue
        for xref, rect in items:
            if 6 < rect.width < 40 and 6 < rect.height < 40 and 0.5 < rect.width / rect.height < 2:
                digest = hashlib.md5(pdf.xref_stream(xref) or b"").hexdigest()
                placed.setdefault(pno, []).append((digest, rect))
                count[digest] = count.get(digest, 0) + 1
    if not count:
        return {}
    top, n = max(count.items(), key=lambda kv: kv[1])
    if n < 3:
        return {}
    return {pno: [r for d, r in items if d == top] for pno, items in placed.items() if any(d == top for d, _ in items)}


def _zpso_eyes(pdf: pymupdf.Document, eyes: dict[int, list[pymupdf.Rect]]) -> dict[int, tuple[int, pymupdf.Rect]]:
    """N° de ZPSO → œil de la même ligne, lu dans la colonne « ZPSO » des pages qui ont des yeux."""
    found: dict[int, tuple[int, pymupdf.Rect]] = {}
    column = None
    for pno in sorted(eyes):
        words = pdf[pno].get_text("words")
        head = [w for w in words if w[4] == "ZPSO"]
        if head:
            column = (head[0][0] - 12, head[0][2] + 12)
        if column is None:
            continue
        nums = [(int(w[4]), (w[1] + w[3]) / 2) for w in words
                if re.fullmatch(r"\d{1,3}", w[4]) and column[0] <= (w[0] + w[2]) / 2 <= column[1]]
        ordered = sorted(eyes[pno], key=lambda e: e.y0)
        nums.sort(key=lambda nv: nv[1])
        # Autant d'yeux que de n° de ZPSO sur la page : une ligne = un œil, dans l'ordre
        if len(nums) == len(ordered) and all(abs(n[1] - (e.y0 + e.y1) / 2) < 50 for n, e in zip(nums, ordered)):
            for (n, _), eye in zip(nums, ordered):
                found.setdefault(n, (pno, eye))
            continue
        for eye in ordered:
            y = (eye.y0 + eye.y1) / 2
            near = min(nums, key=lambda nv: abs(nv[1] - y), default=None)
            if near is None or abs(near[1] - y) > 30:
                continue
            closest_eye = min(eyes[pno], key=lambda e: abs((e.y0 + e.y1) / 2 - near[1]))
            if closest_eye == eye and near[0] not in found:
                found[near[0]] = (pno, eye)
    return found


def _eye_rects(page: pymupdf.Page, eye_text: str | None, drawn: list[pymupdf.Rect] | None = None) -> list[pymupdf.Rect]:
    rects: list[pymupdf.Rect] = list(drawn or [])
    for glyph in ([eye_text] if eye_text else []) + list(EYE_GLYPHS):
        if glyph:
            rects.extend(page.search_for(glyph))
    return rects


def add_links(pdf_bytes_path: str, rows: list[dict[str, Any]], min_page: int, eye_text: str | None,
              source_pdf: str | dict[str, str | None] | None = None) -> tuple[bytes, dict[str, Any]]:
    """source_pdf : rapport(s) importé(s) où l'appli a lu les pages des bulletins (un chemin, ou un par document)."""
    pdf = open_pdf(pdf_bytes_path)
    paths = source_pdf if isinstance(source_pdf, dict) else {None: source_pdf}
    sources = {doc: (open_pdf(path) if path else None) for doc, path in paths.items()}
    try:
        table_last = min(min_page, pdf.page_count)
        used: set[tuple[int, int]] = set()
        cache: dict[str, int | None] = {}
        mappers: dict[Any, PageMapper] = {}
        for doc, src in sources.items():
            mappers[doc] = PageMapper(src, pdf)
            mappers[doc].map_all({int(r["target_page"]) for r in rows if r.get("target_page")
                                  and (doc is None or r.get("document_id") == doc)})
        drawn = _drawn_eyes(pdf, table_last)
        with_zpso = any(r.get("zpso") for r in rows)
        zpso_eyes = _zpso_eyes(pdf, drawn) if with_zpso and drawn else {}
        zpso_rows = _zpso_lines(pdf, table_last) if with_zpso else {}
        # N° de rapport imprimé en pied de page : il ne désigne aucune page en particulier
        footer_refs: set[str] = set()
        linked = 0
        unlinked: list[dict[str, Any]] = []
        for row in rows:
            index = int(row.get("index", 0))
            label = str(row.get("label") or f"Ligne {index}")
            anchor = (row.get("anchor") or "").strip()
            report_ref = (row.get("report_ref") or "").strip()
            analysis_ref = (row.get("analysis_ref") or "").strip()
            target = None
            reason_target = ""
            if row.get("target_page"):
                mapper = mappers.get(row.get("document_id")) or mappers.get(None)
                target = mapper.map(int(row["target_page"])) if mapper else None
                reason_target = f"page du bulletin (p. {row['target_page']} du rapport importé) non reconnue dans ce PDF"
            elif row.get("target_note"):
                reason_target = str(row["target_note"])
            elif "target_page" in row:
                reason_target = "pas de bulletin d'analyse relié à cette ligne dans l'appli"
            # Sans page connue dans le rapport importé, on ne devine pas : pas de lien plutôt qu'un faux lien
            if target is None and "target_page" not in row:
                if report_ref and report_ref not in footer_refs:
                    pages_with = sum(1 for i in range(0, pdf.page_count, max(1, pdf.page_count // 20)) if pdf[i].search_for(report_ref))
                    if pages_with >= 10:
                        footer_refs.add(report_ref)
                    else:
                        target = _find_target(pdf, report_ref, min_page, cache)
                        reason_target = f"n° de rapport « {report_ref} »"
                if target is None and analysis_ref:
                    target = _find_target(pdf, analysis_ref, min_page, cache)
                    reason_target = f"référence d'analyse « {analysis_ref} »"
            if target is None:
                unlinked.append({"index": index, "label": label,
                                 "reason": f"Cible introuvable ({reason_target or 'aucune référence'})"})
                continue

            # Ligne du tableau : par n° de ZPSO (rapport par ZPSO), sinon par le texte d'ancrage
            placed = False
            zp = zpso_rows.get(int(row["zpso"])) if row.get("zpso") else None
            ze = zpso_eyes.get(int(row["zpso"])) if row.get("zpso") else None
            if ze is not None:
                pdf[ze[0]].insert_link({"kind": pymupdf.LINK_GOTO, "from": ze[1], "page": target,
                                        "to": pymupdf.Point(0, 0), "zoom": 0})
                placed = True
            elif zpso_eyes and row.get("zpso"):
                pass  # le PDF a ses yeux : on n'en dessine pas un autre ailleurs, la ligne est signalée
            elif zp is not None:
                pno, y_mid, right = zp
                page = pdf[pno]
                eyes = [e for e in _eye_rects(page, eye_text, drawn.get(pno)) if abs((e.y0 + e.y1) / 2 - y_mid) < 8]
                link_rect = eyes[0] if eyes else _draw_eye(page, min(right + 4, page.rect.width - 16), y_mid)
                page.insert_link({"kind": pymupdf.LINK_GOTO, "from": link_rect, "page": target,
                                  "to": pymupdf.Point(0, 0), "zoom": 0})
                placed = True
            elif anchor:
                for pno in range(table_last):
                    page = pdf[pno]
                    for rect in page.search_for(anchor):
                        key = (pno, int(rect.y0 * 10))
                        if key in used:
                            continue
                        y_mid = (rect.y0 + rect.y1) / 2
                        eyes = [e for e in _eye_rects(page, eye_text, drawn.get(pno)) if abs((e.y0 + e.y1) / 2 - y_mid) < max(12, rect.height)]
                        link_rect = eyes[0] if eyes else _draw_eye(page, min(rect.x1 + 3, page.rect.width - 16), y_mid) | rect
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
                                 "reason": (f"œil de la ZPSO {row['zpso']} non retrouvé" if row.get("zpso") and zpso_eyes
                                  else f"ZPSO {row['zpso']} non retrouvée" if row.get("zpso") else f"Ligne « {anchor} » non retrouvée")
                                 + f" dans les pages 1 à {table_last}"})
        data = pdf.tobytes(garbage=3, deflate=True)
    finally:
        pdf.close()
        for src in sources.values():
            if src is not None:
                src.close()
    return data, {"linked": linked, "unlinked": unlinked}


def add_table_links(pdf_path: str, eye_text: str | None, ocr_text: dict[int, str], min_page: int) -> tuple[bytes, dict[str, Any]] | None:
    """Dossier final en tableau (n° de rapport antérieur + n° de prélèvement par ligne, bulletins annexés).

    Renvoie None si le PDF n'a pas ce format. Les pages des bulletins scannés sont lues grâce à ocr_text
    (lecture des pages scannées faite dans le navigateur), par n° de page (1-based).
    """
    from . import table_links

    pdf = open_pdf(pdf_path)
    try:
        last = min(min_page, pdf.page_count) if min_page > 1 else pdf.page_count
        drawn = _drawn_eyes(pdf, last)
        eyes = {pno: _eye_rects(pdf[pno], eye_text, drawn.get(pno)) for pno in range(last)}
        rows = table_links.table_rows(pdf, eyes, last)
        if len([r for r in rows if r["rep"] or r["own"]]) < 3:
            return None
        own_ref = table_links.own_reference(pdf)
        if not own_ref:
            return None
        first_annex = (min_page if min_page > 1 else max(r["page"] for r in rows) + 1) + 1
        native = {p + 1: pdf[p].get_text() for p in range(pdf.page_count)}
        found = table_links.resolve(native, ocr_text, rows, own_ref, first_annex)
        linked = 0
        unlinked: list[dict[str, Any]] = []
        for i, row in enumerate(rows):
            sample = row["smp"] if row["rep"] else row["own"]
            label = f"Ligne {i + 1} — p. {row['page'] + 1} — {row['own'] or '?'}" + (f" (rapport {row['rep']}, {row['smp']})" if row["rep"] else "")
            if i not in found:
                unlinked.append({"index": i + 1, "label": label[:160],
                                 "reason": f"Bulletin de « {sample or '?'} » non retrouvé avec certitude : lien à poser à la main"})
                continue
            page_no, _how = found[i]
            pdf[row["page"]].insert_link({"kind": pymupdf.LINK_GOTO, "from": row["rect"], "page": page_no - 1,
                                          "to": pymupdf.Point(0, 0), "zoom": 0})
            linked += 1
        data = pdf.tobytes(garbage=3, deflate=True)
    finally:
        pdf.close()
    return data, {"linked": linked, "unlinked": unlinked, "format": "tableau", "min_page_used": first_annex - 1}


def rows_from_document(db: Database, document_id: str) -> list[dict[str, Any]]:
    """Lignes à relier d'après le rapport lu par l'appli (même contenu que la page Export envoie)."""
    try:
        document = db.get_document(document_id)
    except LookupError:
        raise RuntimeError("Le PDF lu pour les liens a été supprimé : déposez-le à nouveau.") from None
    if document.get("status") in ("error", "cancelled"):
        raise RuntimeError("La lecture du PDF n'a pas abouti : regardez « Documents & traitements », puis relancez.")
    mats = db.select("materials", "id, sample_ref, lab_ref, material, dossier_number, justification_ref, source_excerpt",
                     document_id=document_id, is_active=True)

    def zpso(m: dict[str, Any]) -> int | None:
        found = re.search(r"ZPSO #(\d+)", m.get("source_excerpt") or "")
        return int(found.group(1)) if found else None

    mats.sort(key=lambda m: (zpso(m) is None, zpso(m) or 0, m.get("sample_ref") or ""))
    rows = []
    for i, m in enumerate(mats, start=1):
        ref = m.get("justification_ref") or ""
        page = re.match(r"Bulletin d'analyse p\.\s*(\d+)", ref)
        unsure = bool(page) and "ou page suivante" in ref
        rows.append({
            "index": i,
            "label": f"Ligne {i} — {(m.get('sample_ref') + ' — ') if m.get('sample_ref') else ''}{m.get('material') or ''}"[:160],
            "anchor": m.get("sample_ref"),
            "report_ref": m.get("dossier_number") or document.get("dossier_number"),
            "analysis_ref": m.get("lab_ref") or m.get("sample_ref"),
            "document_id": document_id,
            "target_page": int(page.group(1)) if page and not unsure else None,
            "target_note": f"page du bulletin incertaine (p. {page.group(1)} ou la suivante) : lien à poser à la main" if unsure else None,
            "zpso": zpso(m),
        })
    return rows


def process_docx_request(db: Database, req: dict[str, Any], meta: dict[str, Any]) -> None:
    """Word déposé → même Word, avec un lien sur chaque œil vers l'image du bulletin."""
    from . import docx_links, table_links

    data = db.download("exports", req["source_path"])
    parsed = docx_links.parse(data)
    rows, units = parsed["rows"], parsed["units"]
    if not rows:
        raise RuntimeError("Aucun œil trouvé dans les tableaux de ce Word (colonnes « N° de rapport antérieur » "
                           "et « N° prélèvement antérieur » attendues).")
    if not units:
        raise RuntimeError("Aucun bulletin (grande image) trouvé après les tableaux de ce Word.")
    ocr_by_media: dict[str, str] = meta.get("ocr") or {}
    native = {k + 1: u["text"] for k, u in enumerate(units)}
    ocr = {k + 1: ocr_by_media.get(u["media"].split("/")[-1], "") for k, u in enumerate(units)}
    found = table_links.resolve(native, ocr, rows, parsed.get("own_ref") or "", 1)
    out = docx_links.write_links(data, parsed, {i: page - 1 for i, (page, _how) in found.items()})
    unlinked = []
    for i, row in enumerate(rows):
        if i in found:
            continue
        sample = row["smp"] if row["rep"] else row["own"]
        label = (f"Ligne {i + 1}" + (f" — ZPSO {row['zpso']}" if row.get("zpso") else "") + f" — {row['own'] or '?'}"
                 + (f" (rapport {row['rep']}, {row['smp']})" if row["rep"] else ""))
        unlinked.append({"index": i + 1, "label": label[:160],
                         "reason": f"Bulletin de « {sample or '?'} » non retrouvé avec certitude : lien à poser à la main"})
    result = {"linked": len(found), "unlinked": unlinked, "format": "word", "bulletins": len(units)}
    export_id = str(uuid.uuid4())
    path = f"{req['building_id']}/{export_id}.docx"
    db.upload("exports", path, out, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    try:
        db.table("exports").insert({
            "id": export_id, "building_id": req["building_id"], "format": "docx", "storage_path": path,
            "options": {"type": "liens_petit_oeil", "request_id": req["id"]}, "unlinked_rows": unlinked,
        }).execute()
    except Exception:
        db.remove("exports", [path])
        raise
    db.finish_link_request(req["id"], True, result, path, None)


def process_link_request(db: Database, req: dict[str, Any]) -> None:
    import os
    import tempfile

    if isinstance(req.get("rows"), dict) and req["rows"].get("kind") == "docx":
        process_docx_request(db, req, req["rows"])
        return
    building_id = req["building_id"]
    source = db.download("exports", req["source_path"])
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as fh:
        fh.write(source)
        tmp = fh.name
    try:
        rows = req.get("rows") or []
        eye_text = None
        source_pdf: dict[str, str | None] | None = None
        if isinstance(rows, dict):
            eye_text = rows.get("eye_text")
            rows = rows.get("rows") or []
        wait_doc = (req.get("rows") or {}).get("wait_document_id") if isinstance(req.get("rows"), dict) else None
        if wait_doc and not rows:
            rows = rows_from_document(db, wait_doc)  # PDF lu par l'appli juste avant : lignes construites ici
        min_page = int(req.get("min_page") or 1)
        if wait_doc and min_page <= 1:
            # Même PDF que celui lu : dernière page avant les bulletins = premier bulletin trouvé - 1
            # (une valeur saisie à la main est gardée)
            firsts = [int(r["target_page"]) for r in rows if r.get("target_page")]
            if firsts:
                min_page = min(firsts) - 1
        docs = {r.get("document_id") for r in rows if r.get("document_id") and r.get("target_page")}
        if docs:
            source_pdf = {}
            for document_id in docs:
                try:
                    source_pdf[document_id] = db.cached_pdf(db.get_document(document_id))  # rapport importé
                except Exception:  # noqa: BLE001 - sans lui, la page n'est pas reconnue et la ligne est signalée
                    log.warning("Rapport importé %s introuvable pour les liens", document_id)
                    source_pdf[document_id] = None
        table_result = None
        if wait_doc and not any(r.get("target_page") for r in rows):
            # Dossier final en tableau (rapport antérieur + n° de prélèvement) : on lit les bulletins annexés
            ocr_rows = (db.table("page_ocr").select("page_number, text").eq("document_id", wait_doc)
                        .execute().data or [])
            ocr_text = {int(r["page_number"]): r.get("text") or "" for r in ocr_rows}
            manual = int(req.get("min_page") or 1)
            table_result = add_table_links(tmp, eye_text, ocr_text, manual)
        if table_result is not None:
            data, result = table_result
            rows = []
        elif not rows:
            raise RuntimeError("Aucun matériau dans ce bâtiment : importez d'abord le PDF final dans « Documents & traitements », "
                               "attendez la fin de la lecture, puis relancez les liens.")
        if table_result is None and rows and not any("target_page" in r for r in rows):
            # Demande envoyée par une ancienne version de la page (onglet pas rechargé) : sans page de bulletin,
            # les liens seraient faux. On le dit plutôt que de produire un PDF à moitié lié.
            raise RuntimeError("Page de l'appli pas à jour : recharge-la (Ctrl+F5 ou Cmd+Maj+R) puis relance la demande.")
        if table_result is None:
            data, result = add_links(tmp, rows, min_page, eye_text, source_pdf)
            result["min_page_used"] = min_page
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
