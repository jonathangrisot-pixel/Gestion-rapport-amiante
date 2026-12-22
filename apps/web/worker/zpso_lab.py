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

_LAB_ROW = re.compile(r"^\W{0,4}(\d{3})\s*[|(\[]\s*(?:[A-Z]{2,}|\d{2}[A-Z])", re.MULTILINE)
_CLIENT_ROW = re.compile(r"\|\s*\d{2}-(\d{3})\b")
# 2e présentation : « DIA-VLL10-2610-011- | … » puis le n° du prélèvement en début de ligne suivante
_CLIENT_ROW_2 = re.compile(r"[A-Z]{2,}[\w\-]*?\d-[ \t]*(?:[|(][^\n]*|[^\n]{0,60})\n\s*(\d{3})\b")
_ROOM_CODE = re.compile(r"\b([A-Z]{1,2}\d{2,3})\b")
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
    lab: int | None = None  # n° d'ordre du laboratoire (« 046 »), pour situer une ligne illisible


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
            client = _CLIENT_ROW.search(segment[:400]) or _CLIENT_ROW_2.search(segment[:400])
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
            rows.setdefault(sample, LabRow(sample, number, status, ", ".join(fibers) or None, by, int(lab_no)))
    return rows


def guess_page(rows: dict[str, LabRow], sample: str, room: str | None, pages: dict[int, str]) -> tuple[int, bool] | None:
    """Ligne du bulletin illisible (OCR) : page déduite des prélèvements voisins. Retourne (page, sûre)."""
    n = int(sample)
    before = [rows[k] for k in sorted(rows) if int(k) < n]
    after = [rows[k] for k in sorted(rows) if int(k) > n]
    if not before or not after:
        return None
    a, b = before[-1].page, after[0].page
    if a == b:
        return a, True
    by_lab = _page_from_lab_order(before, after, n)
    if by_lab is not None and a <= by_lab and (by_lab <= b or by_lab in pages):
        return by_lab, True
    candidates = [p for p in sorted(pages) if a <= p <= b and re.search(r"Mat[ée]riau", pages[p] or "")]
    if len(candidates) == 1:
        return candidates[0], True
    codes = set(_ROOM_CODE.findall(room or ""))
    if codes:
        with_code = [p for p in candidates if codes & set(_ROOM_CODE.findall(_norm(pages[p])))]
        if len(with_code) == 1:
            return with_code[0], True
    if b == a + 1:
        per_page = max((sum(1 for r in rows.values() if r.page == p) for p in {r.page for r in rows.values()}), default=0)
        count = {p: sum(1 for r in rows.values() if r.page == p) for p in (a, b)}
        if count[a] >= per_page > count[b]:
            return b, True
        if count[b] >= per_page > count[a]:
            return a, True
    # Page des voisins d'avant déjà pleine (autant de lignes lues que la plupart des pages du bulletin) :
    # l'échantillon est sur la page suivante, à condition qu'elle ait encore de la place
    count = lambda p: sum(1 for r in rows.values() if r.page == p)  # noqa: E731
    counts = [count(p) for p in {r.page for r in rows.values()}]
    per_page = max(set(counts), key=lambda c: (counts.count(c), c)) if counts else 0
    following = [p for p in candidates if a < p < b] or ([a + 1] if a + 1 < b and a + 1 in pages else [])
    if per_page >= 2 and count(a) >= per_page and following and count(following[0]) < per_page:
        return following[0], True
    return a, False


def _page_from_lab_order(before: list[LabRow], after: list[LabRow], n: int) -> int | None:
    """Le labo range ses échantillons dans l'ordre, un nombre fixe par page (« 001 à 003 » p. 120, « 004 à 006 »
    p. 121…). N° labo de la ligne illisible = n° client - écart lu sur la ligne d'avant ; sa page se déduit de cet
    ordre si toutes les lignes lues du même rapport labo le confirment."""
    lot = [r for r in before if r.lab is not None]
    if not lot:
        return None
    # Lignes du même rapport labo : n° labo croissants jusqu'à la ligne d'avant
    i = len(lot) - 1
    while i > 0 and lot[i - 1].lab < lot[i].lab and lot[i - 1].page <= lot[i].page:
        i -= 1
    lot = lot[i:][-9:]  # les dernières lignes lues (3 pages environ) : une page plus chargée plus haut ne gêne pas
    if len(lot) < 5:
        return None
    lab_n = n - (int(lot[-1].sample) - lot[-1].lab)
    if lab_n <= lot[-1].lab:
        return None
    first = min(r.page for r in lot)
    for k in range(2, 8):
        if all(r.page == first + (r.lab - 1) // k - (lot[0].lab - 1) // k for r in lot):
            page = first + (lab_n - 1) // k - (lot[0].lab - 1) // k
            nxt = next((r for r in after if r.lab is not None), None)
            # La ligne lue suivante du même rapport labo ne doit pas contredire
            if nxt is not None and nxt.lab > lab_n and nxt.page != first + (nxt.lab - 1) // k - (lot[0].lab - 1) // k:
                return None
            return page
    return None


def _report_key(report: str) -> str:
    """N° du rapport d'origine : « A315180588_1_… » → 315180588, « RAPPORT N° 14 135 362 » → 14135362."""
    text = re.sub(r"(?<=\d)[ .](?=\d{3}\b)", "", report or "")
    m = re.search(r"\d{6,}", text)
    return m.group(0) if m else ""


def _same_lot(a: str, b: str) -> bool:
    """Même référence de lot, à un caractère mal lu près (« 15812263 » / « 15312263 »)."""
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) <= 1


_INDEXED_REF = re.compile(r"/\s*([A-Z]{0,2})\s*(\w{1,5})\s*-\s*(\d{1,3})\s*/\s*(\d{1,3})")


def prior_pv_page(pages: dict[int, str], report: str, sample: str, other_keys: set[str] | frozenset[str] = frozenset(),
                  single: bool = False) -> int | None:
    """Page du PV annexé d'un ancien rapport. Dans l'ordre :
    1. référence client avec le n° du rapport et le n° du prélèvement (« A315180588_GS CHAMBORD_47 - 9/88 ») ;
    2. référence client « … / E90 - 2/4 » portant le n° du prélèvement, une seule fois dans l'annexe ;
    3. n° voisin lu (« E90 - 2/4 ») : le PV du même lot à la position d'à côté (« ESS - 1/4 », mal lu par l'OCR) ;
    4. dans le lot titré du n° du rapport, référence finissant par le n° (« …_GS CHAMBORD_8 - 4/88 ») ;
    5. PV d'un seul échantillon titré du n° du rapport (« RAPPORT D'ANALYSE N°A3-WM-16166800 »)."""
    key = _report_key(report)
    sample = (sample or "").strip()
    if not sample:
        return None
    refs = [(n, m.group(1)) for n, raw in sorted(pages.items()) for m in _CLIENT_REF.finditer(_norm(raw))]
    if len(key) >= 6:
        pattern = re.compile(rf"(?:^|[_/\s\-]){re.escape(sample)}\s*-\s*\d+\s*/\s*\d+", re.IGNORECASE)
        hits = {n for n, ref in refs if key in re.sub(r"\D", "", ref) and pattern.search(ref)}
        if len(hits) == 1:
            return hits.pop()
        # PV unique de plusieurs échantillons : « Référence client : A317214493_1-2061114 (6 ECH) »
        whole = {n for n, ref in refs if key in re.sub(r"\D", "", ref)}
        if len(whole) == 1 and not hits:
            return whole.pop()
    indexed = [(n, ref, m) for n, ref in refs if (m := _INDEXED_REF.search(ref))]
    # PV d'un lot renuméroté (« 15812263 / E90 ») : jamais un lot d'un autre rapport du dossier (« 14300361 / F1 »)
    foreign = {k for k in other_keys if k and k != key}
    indexed = [(n, ref, m) for n, ref, m in indexed if not any(k in re.sub(r"\D", "", ref[:m.start()]) for k in foreign)]
    exact = {n for n, _, m in indexed if m.group(2).upper() == sample.upper()}
    if len(exact) == 1:
        return exact.pop()
    if sample.isdigit():
        for step in (1, -1):
            near = [(n, ref, m) for n, ref, m in indexed if m.group(2) == str(int(sample) + step)]
            if len(near) != 1:
                continue
            _, ref, m = near[0]
            lot, pos, total = ref[:m.start()].strip(), int(m.group(3)), m.group(4)
            twin = {n for n, r2, m2 in indexed if _same_lot(r2[:m2.start()].strip(), lot)
                    and int(m2.group(3)) == pos - step and m2.group(4) == total}
            if len(twin) == 1:
                return twin.pop()
    if len(key) >= 6:
        # Lot titré « RAPPORT D'ANALYSE N°A315180588 » puis PV d'un autre n° de commande labo
        # (« A315244273_GS CHAMBORD_8 - 4/88 ») : n° de prélèvement en fin de référence, dans ce lot seulement
        def _title_keys(raw: str) -> str:
            head = _norm(raw)[:1500]
            return re.sub(r"\D", "", head) if re.search(r"rapport\s+d['’]\s*analyse", head, re.IGNORECASE) else ""
        starts = sorted(n for n, raw in pages.items() if key in _title_keys(raw))
        if starts:
            bound = min((n for n, raw in pages.items() if n > starts[0]
                         and any(k in _title_keys(raw) for k in other_keys if k and k != key)), default=10 ** 6)
            tail = re.compile(rf"[_\s.]{re.escape(sample)}\s*-\s*\d+\s*/\s*\d+", re.IGNORECASE)
            lot = {n for n, ref in refs if starts[0] < n < bound and tail.search(ref)
                   and not any(k in re.sub(r"\D", "", ref) for k in other_keys if k and k != key)}
            if len(lot) == 1:
                return lot.pop()
    if single and len(key) >= 6:
        # Page de résultats du lot (« Contrat N° : A3-WM-16166800 … BULLETIN D'ANALYSE … Référence client »)
        results = sorted(n for n, raw in pages.items()
                         if key in re.sub(r"\D", "", _norm(raw)[:1500])
                         and re.search(r"bulletin\s+d['’]\s*analyse", _norm(raw), re.IGNORECASE)
                         and re.search(r"r[ée][ft][ée]rence\s+client", _norm(raw), re.IGNORECASE))
        if len(results) == 1:
            return results[0]
        titled = sorted(n for n, raw in pages.items()
                        if re.search(r"rapport\s+d['’]\s*analyse", _norm(raw), re.IGNORECASE)
                        and key in re.sub(r"\D", "", _norm(raw)[:1500]))
        if len(titled) >= 1 and titled[-1] - titled[0] <= 2:
            return titled[0]
    return None
