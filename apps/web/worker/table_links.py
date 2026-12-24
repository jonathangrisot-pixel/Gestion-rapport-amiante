"""Liens « petit œil » des dossiers finaux en tableau (format « Girardière »).

Chaque ligne du tableau porte : n° de prélèvement, n° du rapport antérieur, date, n° de prélèvement dans ce
rapport, et un œil. Les bulletins des anciens rapports sont annexés à la fin du PDF, séparés par des pages
intercalaires. On relie chaque œil à la page du bulletin où figure son prélèvement.

Règle d'or : on ne pose un lien que si la page est sûre (une seule page possible). Sinon la ligne est signalée.
"""
from __future__ import annotations

import collections
import re
from typing import Any

import pymupdf

TOK = re.compile(r"(?<![A-Z0-9])([A-Z]{1,2})[\s-]?([0-9O]{1,4})(?![0-9A-Z])")
LAB = re.compile(r"(?i)(?:chantillon[\s-]*(?:[cd][a-zé]{1,4}n?t)|r[ée]f[ée]rence\s+client|r[ée]f\.?\s*client)\s*[:;,.]?[\s.…_-]*(?:\d{5,}\s*/\s*)?([A-Za-z0-9|]{1,8})")
# Confusions courantes de l'OCR dans un n° (le S peut être un 5 ou un 8 : on ne le lit pas)
FIX = str.maketrans({"O": "0", "D": "0", "Q": "0", "B": "8", "I": "1", "L": "1", "|": "1", "Z": "2", "G": "6", "T": "7"})
OWN_REF = re.compile(r"R[ée]f\.?\s*:\s*([A-Z]{2,4}-[A-Z0-9]+-\d{4}-\d{3})")


# ---------------------------------------------------------------------------------------------- lecture du tableau

def _header_columns(words: list[tuple], above: float = 200) -> dict[str, float] | None:
    """Centres des colonnes d'après l'en-tête (« N° Rapport antérieur », « N° Prélèvement rapport antérieur »…)."""
    top = [w for w in words if w[3] < above]
    rep = [w for w in top if w[4] == "Rapport" and any(v[4].startswith("ant") and abs(v[1] - w[1]) < 3 and 0 < v[0] - w[2] < 8 for v in top)]
    if not rep:
        return None
    cols: dict[str, float] = {"rep": (rep[0][0] + rep[0][2]) / 2}
    smp_x = None
    own_x = None
    for w in top:
        if w[4].lower().startswith("prélèvement") or w[4].lower().startswith("prelevement"):
            cx = (w[0] + w[2]) / 2
            below = [v for v in top if 0 < v[1] - w[1] < 14 and abs((v[0] + v[2]) / 2 - cx) < 45 and v[4].lower().startswith(("rapport", "ant"))]
            after = [v for v in top if abs(v[1] - w[1]) < 3 and 0 < v[0] - w[2] < 8 and v[4].lower().startswith("rapport")]
            if below or after:
                smp_x = cx
            elif cx < cols["rep"]:
                own_x = cx
    if smp_x is None:
        return None
    cols["smp"] = smp_x
    if own_x is not None:
        cols["own"] = own_x
    for w in top:
        name = w[4].lower()
        if name == "date":
            cols["date"] = (w[0] + w[2]) / 2 + 15
        elif name.startswith("localisation"):
            cols["loc"] = (w[0] + w[2]) / 2
        elif name.startswith("justification"):
            cols["just"] = (w[0] + w[2]) / 2
        elif name == "matériaux" and "mat" not in cols and w[1] > 90:
            cols["mat"] = (w[0] + w[2]) / 2
    return cols


def table_rows(pdf: pymupdf.Document, eyes: dict[int, list[pymupdf.Rect]], last_page: int) -> list[dict[str, Any]]:
    """Une ligne par œil des pages de tableau : {page (0-based), rect, own, rep, date, smp}."""
    rows: list[dict[str, Any]] = []
    cols: dict[str, float] | None = None
    for pno in range(min(last_page, pdf.page_count)):
        rects = sorted(eyes.get(pno) or [], key=lambda r: r.y0)
        if not rects:
            cols = None  # fin du tableau
            continue
        words = pdf[pno].get_text("words")
        # En-tête sur la 1re page du tableau ; les pages suivantes gardent les mêmes colonnes
        cols = _header_columns(words, rects[0].y0 + 2) or cols
        if not cols:
            continue
        mids = [(r.y0 + r.y1) / 2 for r in rects]
        for i, rect in enumerate(rects):
            y = mids[i]
            lo = (y + mids[i - 1]) / 2 if i else y - 40
            hi = (y + mids[i + 1]) / 2 if i + 1 < len(rects) else y + 40
            cells: dict[str, list[str]] = collections.defaultdict(list)
            for w in sorted(words, key=lambda w: (round(w[1]), w[0])):
                if not (lo <= (w[1] + w[3]) / 2 < hi) or w[0] >= rect.x0 - 2:
                    continue
                cx = (w[0] + w[2]) / 2
                name = min(cols, key=lambda c: abs(cols[c] - cx))
                cells[name].append(w[4])
            rows.append({"page": pno, "rect": rect, **{k: " ".join(cells.get(k, [])) for k in ("own", "rep", "date", "smp")}})
    return rows


# ------------------------------------------------------------------------------------------------ résolution

def report_key(rep: str) -> str:
    rep = re.sub(r"^\s*P\d+\s+", "", rep or "")
    for pattern in (r"[A-Z]{2,4}-[A-Z0-9]+-\d{4}-\d{3}", r"A3-[A-Z]{2}-\d{8}|A3\d{8}", r"\b\d{2,4}[A-Z]{1,3}\d{5,8}\b"):
        found = re.search(pattern, rep)
        if found:
            return found.group(0)
    runs = re.findall(r"\d[\d ]{4,}\d", re.sub(r"/.*", "", rep))
    if runs:
        # « CDAM 0710-A n°14300361 » : le n° du rapport est la plus longue suite de chiffres
        return max((r.replace(" ", "") for r in runs), key=len)
    digits = re.sub(r"[^\d]", "", re.sub(r"/.*", "", rep))
    return digits or rep.strip()


def sample_key(smp: str) -> str | None:
    t = (smp or "").replace("*", "").strip().upper()
    found = re.match(r"^([A-Z]{1,2})[\s-]?([0-9O]{1,4})(\s?BIS)?$", t)
    if not found:
        return None
    return found.group(1) + str(int(found.group(2).replace("O", "0"))) + ("BIS" if found.group(3) else "")


def _norm(t: str) -> str:
    return re.sub(r"\s+", " ", t).upper().replace("O", "0")


def _alnum(t: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", t.upper().replace("O", "0"))


def _tokens(t: str) -> set[str]:
    out = set()
    # « Bi » / « Bl » lus pour « B1 » : comptés aussi, pour ne pas croire un n° présent sur une seule page
    up = t.upper()
    up = up + "\n" + re.sub(r"(?<![A-Z0-9])([A-Z])[IL](?![A-Z0-9])", r"\g<1>1", up)
    for a, b in TOK.findall(up):
        try:
            out.add(a + str(int(b.replace("O", "0"))))
        except ValueError:
            pass
    return out


def _lab_ids(t: str) -> set[str]:
    out = set()
    for tok in LAB.findall(t):
        u = tok.upper()
        if len(u) < 2:
            continue
        body = u[1:].translate(FIX)
        if not body.isdigit():
            continue
        head = "P" if u[0] == "P" or (u[0] in "FE" and len(body) >= 3) else u[0]
        if head.isalpha():
            out.add(head + str(int(body)))
    return out


def _lev(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def resolve(native: dict[int, str], ocr: dict[int, str], rows: list[dict[str, Any]], own_ref: str,
            first_annex: int) -> dict[int, tuple[int, str]]:
    """Page du bulletin (1-based) pour chaque ligne sûre : {index de ligne: (page, comment)}.

    native / ocr : texte des pages (1-based) ; first_annex : première page après les tableaux.
    """
    last = max(native)
    ocr = {p: ocr.get(p, "") for p in native}

    def text(p: int) -> str:
        return native[p] + "\n" + ocr[p]

    def short(t: str) -> int:
        return len(re.sub(r"\s+", " ", t))

    # Pages intercalaires : n° du dossier en en-tête et presque rien d'autre
    # (texte natif, ou image lue par l'OCR : « Rapport d'analyses — dossier n° … »)
    title = re.compile(r"(?i)rapport\s+d.analyses?\s+dossier\s+n")

    def is_sep(p: int) -> bool:
        if short(native[p]) >= 260:
            return False
        if own_ref in native[p] and short(ocr[p]) < 400:
            return True
        return bool(title.search(ocr[p])) and short(ocr[p]) < 800

    seps = {p for p in range(first_annex, last + 1) if is_sep(p)}
    sections: list[list[int]] = []
    heads: list[str] = []
    cur: list[int] = []
    head = ""
    for p in range(first_annex, last + 1):
        if p in seps:
            if cur:
                sections.append(cur)
                heads.append(head)
            cur = []
            head = text(p)  # l'intercalaire nomme souvent le rapport qui suit
        else:
            cur.append(p)
    if cur:
        sections.append(cur)
        heads.append(head)
    if not sections:
        return {}
    if len(sections) == 1:
        # Pas d'intercalaires (Word) : un nouveau rapport commence là où son n° apparaît
        keys = {_alnum(report_key(r.get("rep") or "")) for r in rows if (r.get("rep") or "").strip()}
        keys = {k for k in keys if len(k) >= 6}
        has = {p: {k for k in keys if k in _alnum(text(p))} for p in sections[0]}
        cut = []
        prev: set[str] = set()
        for p in sections[0]:
            if has[p] - prev and len(has[p]) == 1:
                cut.append(p)
            prev = has[p] or prev
        if cut:
            pages = sections[0]
            sections, heads, cur = [], [], []
            for p in pages:
                if p in cut and cur:
                    sections.append(cur)
                    heads.append("")
                    cur = []
                cur.append(p)
            sections.append(cur)
            heads.append("")
    sec_text = [_norm(heads[i] + " " + " ".join(text(p) for p in s)) for i, s in enumerate(sections)]
    sec_alnum = [_alnum(t) for t in sec_text]

    items = []
    for i, r in enumerate(rows):
        rep = (r.get("rep") or "").strip()
        key = report_key(rep) if rep else own_ref
        s = sample_key(r.get("smp") if rep else r.get("own"))
        word = re.findall(r"[A-Za-z]{4,}", rep)
        n_only = re.fullmatch(r"0*(\d{1,3})", (r.get("smp") or "").strip()) if rep else None
        items.append({"i": i, "key": key, "s": s, "word": word[-1].upper() if word else None,
                      "n": int(n_only.group(1)) if n_only else None})
    groups: dict[str, list[dict[str, Any]]] = collections.OrderedDict()
    for it in items:
        groups.setdefault(it["key"], []).append(it)

    # Rapport -> section(s) : n° du rapport lu dans la section
    assign: dict[str, list[int]] = {}
    for k in groups:
        kk = _alnum(k)
        hits = [i for i, t in enumerate(sec_alnum) if kk and kk in t]
        if hits:
            assign[k] = hits
    for k in groups:
        kk = _alnum(k)
        if k in assign or not (kk.isdigit() and len(kk) >= 7):
            continue
        # N° voisin (2 chiffres d'écart au plus) : « 14 129 254 » dans le tableau, « 14 129 277 » sur le bulletin
        taken = {i for v in assign.values() for i in v}
        cands = [i for i, t in enumerate(sec_text) if i not in taken and any(
            sum(a != b for a, b in zip(n, kk)) <= 2 for n in re.findall(r"\d{%d}" % len(kk), re.sub(r"(?<=\d) (?=\d)", "", t)))]
        if len(cands) == 1:
            assign[k] = cands
    # Intercalaire « dossier n° 14 1929 954 » mal lu : n° proche (2 erreurs au plus) d'un rapport non placé
    for k in groups:
        kk = _alnum(k)
        if k in assign or len(kk) < 6:
            continue
        taken = {i for v in assign.values() for i in v}
        cands = []
        for i, h in enumerate(heads):
            found = re.search(r"(?i)dossier\s+n\S*\s*:?\s*([A-Z0-9 -]{6,24})", h)
            if i not in taken and found and _lev(_alnum(found.group(1)), kk) <= 2:
                cands.append(i)
        if len(cands) == 1:
            assign[k] = cands
    used = {i for v in assign.values() for i in v}
    free = [i for i in range(len(sections)) if i not in used]

    tokens = {p: _tokens(text(p)) for p in range(first_annex, last + 1)}
    lab_ids = {p: _lab_ids(text(p)) for p in range(first_annex, last + 1)}
    res: dict[int, tuple[int, str]] = {}

    def recap_pages(pages: list[int], its: list[dict[str, Any]]) -> set[int]:
        wanted = {it["s"] for it in its if it["s"]}
        return {p for p in pages if any(len(wanted & _tokens(line)) >= 3 for line in text(p).split("\n"))}

    def keyed(cand: list[int], k: str) -> list[int]:
        """Plusieurs pages possibles : on garde celles qui citent le n° du rapport, s'il n'en reste qu'une."""
        kk = _alnum(k)
        with_key = [p for p in cand if kk and kk in _alnum(text(p))]
        return with_key if len(with_key) == 1 else cand

    def pages_of(k: str) -> list[int]:
        return [p for i in assign.get(k, []) for p in sections[i]]

    # 1) « Réf échantillon client : P0005 » (le plus sûr)
    for k, its in groups.items():
        pages = pages_of(k)
        for it in its:
            if it["i"] in res or not it["s"]:
                continue
            cand = [p for p in pages if it["s"] in lab_ids[p]]
            if len(cand) > 1:
                cand = keyed(cand, k)
            if len(cand) == 1:
                res[it["i"]] = (cand[0], "référence client du bulletin")
    # 2) n° de prélèvement trouvé sur une seule page du rapport
    for k, its in groups.items():
        pages = pages_of(k)
        if not pages:
            continue
        rc = recap_pages(pages, its)
        for it in its:
            if it["i"] in res or not it["s"]:
                continue
            cand = [p for p in pages if it["s"] in tokens[p]]
            if len(cand) > 1:
                cand = [p for p in cand if p not in rc] or cand
            if len(cand) > 1:
                cand = keyed(cand, k)
            if len(cand) == 1:
                res[it["i"]] = (cand[0], "n° de prélèvement")
    # 3) n° collé à la référence du dossier (« 10-001 », « _002 ») ; bulletins au nom de ce dossier compris
    for k, its in groups.items():
        pages = pages_of(k)
        tails = {_alnum(k)[-2:]}
        if k.startswith(own_ref[:4]):
            extra = [p for i in free for p in sections[i] if _alnum(own_ref) in _alnum(ocr.get(p, ""))]
            if extra:
                pages += extra
                tails.add(_alnum(own_ref)[-2:])
        for it in its:
            if it["i"] in res or not it["s"]:
                continue
            m = re.match(r"^[A-Z]{1,2}(\d+)$", it["s"])
            if not m:
                continue
            # fin du n° de dossier + n° du prélèvement : « …2610-0 09-001 », « 093509_001 »
            # (l'OCR coupe parfois « …011- » / « 048 » sur deux lignes de la même case)
            tail = "|".join(sorted(tails))
            nnn = "%03d" % int(m.group(1))
            pat = re.compile(r"(?:%s)\s?[-_]\s?%s(?![0-9])|(?:%s)\s?-(?:(?![0-9]{2})[^\n]){0,60}\n\s*%s(?![0-9])" % (tail, nnn, tail, nnn))
            cand = [p for p in pages if pat.search(text(p).upper().replace("O", "0"))]
            if len(cand) > 1:
                cand = [p for p in cand if re.search(r"AMIANTE|CHRYSOTILE", text(p).upper())]
            if len(cand) == 1:
                res[it["i"]] = (cand[0], "n° du prélèvement dans la référence")

    # 3 bis) n° seul (« 19 ») : « GS CHAMBORD_19 » sur le bulletin (dernier mot du n° de rapport + n°)
    for k, its in groups.items():
        pages = pages_of(k)
        for it in its:
            if it["i"] in res or it["n"] is None or not it["word"]:
                continue
            pat = re.compile(r"%s[\s._-]{1,3}0*%d(?![0-9])" % (re.escape(it["word"]), it["n"]))
            cand = [p for p in pages if pat.search(text(p).upper())]
            if len(cand) == 1:
                res[it["i"]] = (cand[0], "n° du prélèvement après le nom du site")

    # Garde-fou : un lien qui casse seul l'ordre des prélèvements est retiré
    def num(it: dict[str, Any]) -> tuple[str, int] | None:
        m = re.match(r"^([A-Z]{1,2})(\d+)$", it["s"] or "")
        return (m.group(1), int(m.group(2))) if m else None

    def mono(ps: list[int]) -> bool:
        return all(ps[j] <= ps[j + 1] for j in range(len(ps) - 1))

    unordered: set[tuple[str, str]] = set()
    no_bracket: set[int] = set()
    for k, its in groups.items():
        series: dict[str, list[tuple[int, int, int]]] = collections.defaultdict(list)
        for it in its:
            if it["i"] in res and num(it):
                series[num(it)[0]].append((num(it)[1], res[it["i"]][0], it["i"]))
        for letter, v in series.items():
            v.sort()
            ps = [x[1] for x in v]
            if mono(ps):
                continue
            breakers = [j for j in range(len(v)) if mono(ps[:j] + ps[j + 1:])]
            if len(v) >= 5 and len(breakers) == 1:
                res.pop(v[breakers[0]][2])
                no_bracket.add(v[breakers[0]][2])
            else:
                unordered.add((k, letter))
    # 4) entre deux voisins placés sur la même page
    for _ in range(2):
        for k, its in groups.items():
            for it in its:
                if it["i"] in res or it["i"] in no_bracket or not num(it):
                    continue
                letter, n = num(it)
                if (k, letter) in unordered:
                    continue
                done = [(num(x)[1], res[x["i"]][0]) for x in its if x["i"] in res and num(x) and num(x)[0] == letter]
                lo = [q for q in done if q[0] < n]
                hi = [q for q in done if q[0] > n]
                if lo and hi and max(lo)[1] == min(hi)[1]:
                    res[it["i"]] = (max(lo)[1], "entre deux prélèvements voisins")
    return res


def own_reference(pdf: pymupdf.Document) -> str | None:
    counts: collections.Counter[str] = collections.Counter()
    for pno in range(0, pdf.page_count, max(1, pdf.page_count // 30)):
        counts.update(OWN_REF.findall(pdf[pno].get_text()))
    return counts.most_common(1)[0][0] if counts else None
