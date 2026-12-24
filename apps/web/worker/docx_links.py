"""Liens « petit œil » dans un dossier final Word (.docx) : on rend le même Word, avec les liens.

- Les lignes viennent des tableaux du Word (une ligne par œil, l'œil est une petite image répétée).
- Les bulletins sont les grandes images placées après les tableaux ; leur texte est lu dans le navigateur
  (lecture des images, envoyée avec la demande) et complété par le texte du Word qui les précède.
- Chaque œil devient un lien interne vers un signet posé juste avant l'image du bulletin.

Le XML du Word est modifié par insertion de texte, sans le réécrire : le reste du fichier ne bouge pas.
"""
from __future__ import annotations

import collections
import io
import re
import zipfile
from typing import Any
from xml.etree import ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
BULLETIN_MIN_WIDTH = 3_000_000  # EMU (≈ 8 cm) : en dessous, c'est une icône ou un logo
DOSSIER_REF = re.compile(r"\b([A-Z]{2,4}-[A-Z0-9]{3,8}-\d{4}-\d{3})\b")


def _text(el: ET.Element) -> str:
    return " ".join("".join(t.text or "" for t in el.iter(W + "t")).split())


def _cells(tr: ET.Element) -> list[ET.Element]:
    return tr.findall(W + "tc")


def _header_map(cells: list[str]) -> dict[str, int] | None:
    """Colonnes comptées depuis la droite (les tableaux suivants peuvent avoir moins de colonnes à gauche)."""
    low = [c.lower() for c in cells]
    n = len(low)
    found: dict[str, int] = {}
    for i, c in enumerate(low):
        if "rapport ant" in c and "date" not in c:
            found["rep"] = n - i
        elif "date" in c and "ant" in c:
            found["date"] = n - i
        elif "prélèvement" in c and "ant" in c:
            found["smp"] = n - i
        elif c.strip() == "zpso":
            found["zpso"] = n - i
        elif "prélèvement" in c or "justification" in c:
            found.setdefault("own", n - i)
    return found if {"rep", "smp"} <= set(found) else None


def parse(data: bytes) -> dict[str, Any]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        xml = z.read("word/document.xml")
        rels = ET.fromstring(z.read("word/_rels/document.xml.rels"))
        footers = " ".join(z.read(n).decode("utf8", "ignore") for n in z.namelist() if re.match(r"word/(footer|header)\d*\.xml$", n))
    target = {r.get("Id"): r.get("Target") for r in rels}
    body = ET.fromstring(xml).find(W + "body")
    els = list(body)

    # L'œil : la petite image la plus répétée dans les lignes de tableau
    small: collections.Counter[str] = collections.Counter()
    for tr in body.iter(W + "tr"):
        for inl in tr.iter(WP + "inline"):
            ext = inl.find(WP + "extent")
            blip = next(inl.iter(A + "blip"), None)
            if blip is not None and ext is not None and int(ext.get("cx", "0")) < 800_000:
                small[blip.get(R + "embed")] += 1
    if not small or small.most_common(1)[0][1] < 3:
        return {"rows": [], "units": []}
    eye = small.most_common(1)[0][0]

    # Lignes : chaque ligne de tableau qui porte l'œil
    rows: list[dict[str, Any]] = []
    last_table = -1
    header: dict[str, int] | None = None
    for i, el in enumerate(els):
        if el.tag != W + "tbl":
            continue
        for tr in el.iter(W + "tr"):
            cells = [_text(tc) for tc in _cells(tr)]
            has_eye = any(b.get(R + "embed") == eye for b in tr.iter(A + "blip"))
            if not has_eye:
                header = _header_map(cells) or header
                continue
            last_table = i
            n = len(cells)

            def col(name: str) -> str:
                k = (header or {}).get(name)
                return cells[n - k] if k and 0 < k <= n else ""
            rows.append({"own": col("own"), "rep": col("rep"), "date": col("date"), "smp": col("smp"),
                         "zpso": int(col("zpso")) if col("zpso").isdigit() else None})
    # Bulletins : grandes images des paragraphes après le dernier tableau à yeux, avec le texte qui les précède
    units: list[dict[str, Any]] = []
    seen: collections.Counter[str] = collections.Counter()
    pending: list[str] = []
    for i, el in enumerate(els):
        if el.tag != W + "p":
            for b in el.iter(A + "blip"):
                seen[b.get(R + "embed")] += 1
            if i > last_table:
                pending = []
            continue
        for run in el.iter(W + "r"):
            t = "".join(x.text or "" for x in run.iter(W + "t"))
            if t.strip() and i > last_table:
                pending.append(t)
            for b in run.iter(A + "blip"):
                rid = b.get(R + "embed")
                seen[rid] += 1
                if i <= last_table:
                    continue
                inl = next((x for x in run.iter(WP + "inline")), None)
                ext = inl.find(WP + "extent") if inl is not None else None
                if ext is not None and int(ext.get("cx", "0")) >= BULLETIN_MIN_WIDTH:
                    units.append({"rid": rid, "occurrence": seen[rid], "media": target.get(rid, ""),
                                  "text": " ".join(pending)})
                    pending = []
    # N° du dossier : le plus fréquent dans les pieds de page, sinon dans le texte
    refs = collections.Counter(DOSSIER_REF.findall(footers)) or collections.Counter(DOSSIER_REF.findall(_text(body)))
    return {"rows": rows, "units": units, "eye": eye, "own_ref": refs.most_common(1)[0][0] if refs else None}


def media(data: bytes, names: list[str]) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {n: z.read("word/" + n) for n in names}


def _run_start(xml: str, pos: int) -> int:
    return max(xml.rfind("<w:r>", 0, pos), xml.rfind("<w:r ", 0, pos))


def _nth(xml: str, needle: str, n: int) -> int:
    pos = -1
    for _ in range(n):
        pos = xml.find(needle, pos + 1)
        if pos < 0:
            return -1
    return pos


def write_links(data: bytes, parsed: dict[str, Any], found: dict[int, int]) -> bytes:
    """found : {n° de ligne (0-based) : n° de bulletin (0-based dans parsed['units'])}."""
    src = zipfile.ZipFile(io.BytesIO(data))
    xml = src.read("word/document.xml").decode("utf8")
    ids = [int(x) for x in re.findall(r'<w:bookmarkStart[^>]*w:id="(\d+)"', xml)]
    next_id = max(ids + [0]) + 1000
    edits: list[tuple[int, str, str]] = []  # (position, texte à insérer, type) ; insertion de la fin vers le début
    names: dict[int, str] = {}
    for unit_index in sorted(set(found.values())):
        unit = parsed["units"][unit_index]
        pos = _nth(xml, f'r:embed="{unit["rid"]}"', unit["occurrence"])
        start = _run_start(xml, pos) if pos >= 0 else -1
        if start < 0:
            continue
        name = f"_LienAnalyse{unit_index + 1}"
        names[unit_index] = name
        edits.append((start, f'<w:bookmarkStart w:id="{next_id}" w:name="{name}"/><w:bookmarkEnd w:id="{next_id}"/>', "b"))
        next_id += 1
    for row_index, unit_index in found.items():
        if unit_index not in names:
            continue
        pos = _nth(xml, f'r:embed="{parsed["eye"]}"', row_index + 1)
        start = _run_start(xml, pos) if pos >= 0 else -1
        end = xml.find("</w:r>", pos)
        if start < 0 or end < 0:
            continue
        edits.append((end + len("</w:r>"), "</w:hyperlink>", "e"))
        edits.append((start, f'<w:hyperlink w:anchor="{names[unit_index]}" w:history="1">', "s"))
    for pos, text, _ in sorted(edits, key=lambda e: (e[0], e[2] != "e"), reverse=True):
        xml = xml[:pos] + text + xml[pos:]
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            payload = xml.encode("utf8") if item.filename == "word/document.xml" else src.read(item.filename)
            dst.writestr(item, payload)
    src.close()
    return out.getvalue()
