"""Normalisation de texte et motifs propres aux rapports amiante."""
from __future__ import annotations

import re
import unicodedata
from datetime import date

NON_PRECISE = "À vérifier / Non précisé"


def strip_accents(value: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", value) if unicodedata.category(c) != "Mn")


def norm(value: str | None) -> str:
    """Normalisation pour comparaison : minuscules, sans accents, espaces compactés."""
    if not value:
        return ""
    value = strip_accents(value).lower()
    value = re.sub(r"[\u2010-\u2015]", "-", value)
    value = re.sub(r"[^a-z0-9/\-\.]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def norm_ref(value: str | None) -> str:
    """Normalisation d'une référence (n° prélèvement, labo, dossier) : alphanumérique seul."""
    if not value:
        return ""
    return re.sub(r"[^a-z0-9]", "", strip_accents(value).lower())


def canon_ref(value: str | None) -> str:
    """N° d'échantillon comparable d'une source à l'autre : « P0003 », « PO003 » (OCR) et « P3 » donnent « p3 »."""
    ref = norm_ref(value)
    m = re.fullmatch(r"([a-z]{1,3}?)[0o]*(\d{1,4}[a-z]?)", ref)
    return f"{m.group(1)}{m.group(2)}" if m else ref


def text_contains(haystack: str, needle: str | None) -> bool:
    """Vrai si `needle` figure dans `haystack` (comparaison tolérante aux espaces/accents/ponctuation)."""
    if not needle:
        return False
    n = norm_ref(needle)
    if len(n) < 2:
        return False
    return n in norm_ref(haystack)


def excerpt_supported(page_text: str, excerpt: str | None, min_ratio: float = 0.6) -> bool:
    """Vérifie qu'un extrait cité figure réellement dans la page (au moins `min_ratio` de ses mots)."""
    if not excerpt:
        return False
    words = [w for w in norm(excerpt).split(" ") if len(w) >= 3]
    if not words:
        return text_contains(page_text, excerpt)
    page = norm(page_text)
    found = sum(1 for w in words if w in page)
    return found / len(words) >= min_ratio


def similarity(a: str | None, b: str | None) -> float:
    """Similarité de Jaccard sur trigrammes (0..1)."""
    a_n, b_n = norm(a), norm(b)
    if not a_n or not b_n:
        return 0.0
    if a_n == b_n:
        return 1.0

    def grams(s: str) -> set[str]:
        s = f"  {s} "
        return {s[i : i + 3] for i in range(len(s) - 2)}

    ga, gb = grams(a_n), grams(b_n)
    return len(ga & gb) / max(1, len(ga | gb))


# --------------------------------------------------------------------- dates
_MONTHS = {
    "janvier": 1, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6, "juillet": 7,
    "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11, "decembre": 12,
}

DATE_NUMERIC = re.compile(r"\b(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})\b")
DATE_TEXT = re.compile(
    r"\b(\d{1,2})(?:er)?\s+(janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|septembre|octobre|novembre|d[ée]cembre)\s+(\d{4})\b",
    re.IGNORECASE,
)


def parse_date(raw: str | None) -> date | None:
    """Convertit une date française lue dans le PDF. None si invalide ou ambiguë."""
    if not raw:
        return None
    m = DATE_NUMERIC.search(raw)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000 if y < 50 else 1900
        try:
            return date(y, mo, d)
        except ValueError:
            return None
    m = DATE_TEXT.search(raw)
    if m:
        month = _MONTHS.get(strip_accents(m.group(2)).lower())
        try:
            return date(int(m.group(3)), month or 0, int(m.group(1)))
        except ValueError:
            return None
    return None


# ------------------------------------------------------------------- rapport
REPORT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("RAD", re.compile(r"avant\s+d[ée]molition|rep[ée]rage\s+avant\s+d[ée]molir|\bRAD\b", re.IGNORECASE)),
    (
        "RAT",
        re.compile(
            r"avant\s+travaux|rep[ée]rage\s+avant\s+(?:r[ée]alisation\s+de\s+)?travaux|\bRAT\b|NF\s*X\s*46[-\s]?020|\bRAAT\b",
            re.IGNORECASE,
        ),
    ),
    ("DTA", re.compile(r"dossier\s+technique\s+amiante|\bDTA\b", re.IGNORECASE)),
]

# « 14 135 362 » : n° écrit par groupes de chiffres séparés d'une espace
_DOSSIER_VALUE = r"([A-Z0-9](?:[A-Z0-9\-/_.]|[ \u00a0](?=\d{3}\b)){2,40})"
DOSSIER_PATTERN = re.compile(
    r"(?:n[°ºo]\.?|num[ée]ro|r[ée]f[ée]rence|r[ée]f\.?)\s*(?:de\s+|du\s+)?(?:dossier|rapport|mission|affaire)\s*[:#\-]?\s*"
    + _DOSSIER_VALUE,
    re.IGNORECASE,
)
DOSSIER_PATTERN_2 = re.compile(
    r"(?:dossier|rapport|mission)\s*(?:n[°ºo]\.?|num[ée]ro)\s*[:#\-]?\s*" + _DOSSIER_VALUE,
    re.IGNORECASE,
)
# En-tête de page des rapports : « Rap. N° : A317214493_1_Ec » (souvent tronqué par la cellule)
HEADER_REPORT_NUMBER_PATTERN = re.compile(
    r"(?:^|\n)\s*Rap(?:port)?\.?\s*N[°ºo]\.?\s*:\s*([A-Z0-9][A-Z0-9\-/_.]{2,40})", re.IGNORECASE
)
# En-tête de page « Référence : 002EW093509 » (n° de dossier seul sur sa ligne, avec au moins 6 chiffres)
HEADER_REFERENCE_PATTERN = re.compile(r"(?:^|\n)\s*R[ée]f[ée]rence\s*:\s*([A-Z0-9]*\d{6}[A-Z0-9]*)\s*(?=\n|$)", re.IGNORECASE)
# Tableau « liste des parties de l'immeuble visitées » : codes de salles, pas des prélèvements
VISITED_PARTS_PATTERN = re.compile(
    # le texte trié par position intercale les colonnes : tolère du texte entre les mots-clés
    r"parties\s+(?:de\s+l['’]\s*immeuble[\s\S]{0,250}?)?visit[ée]es|locaux\s+(?:non\s+)?visit[ée]s"
    r"|liste\s+des\s+diff[ée]rents\s+rep[ée]rages",
    re.IGNORECASE,
)
HEADER_DATE_PATTERN = re.compile(r"(?:^|\n)\s*Date\s*:\s*(\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4})", re.IGNORECASE)
REPORT_DATE_PATTERN = re.compile(
    r"(?:rapport\s+(?:n[°o]\s*:?\s*[\w\-/]+\s+)?[ée]tabli\s+le|date\s+(?:du\s+|de\s+l['’]\s*)?(?:rapport|rep[ée]rage|visite|intervention|[ée]mission|r[ée]daction|diagnostic|mission))"
    r"\s*[:\-]?\s*(?:le\s+)?"
    r"(\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}|\d{1,2}(?:er)?\s+[A-Za-zéûè]+\s+\d{4})",
    re.IGNORECASE,
)

# ----------------------------------------------------------- prélèvements
# Formes courantes : P1, P-01, PRL 12, E3, ECH-4, M12, 21-0453-P2 ...
SAMPLE_REF = re.compile(
    r"\b((?:P|PR|PRL|PREL|E|ECH|M|S)\s?[-_.]?\s?\d{1,4}(?:[-_.]\d{1,3})?|\d{2,6}[-_/]\d{1,6}[-_/]?[A-Z]{0,3}\d{0,3})\b"
)
ROOM_WORDS_BEFORE_REF = re.compile(
    r"(?:salle|local|bureau|sanitaires?|wc|reserve|r[ée]serve|rased|atsem|repos|polyvalente|informatique|chambre|"
    r"logement|appartement|lot|porte|classe|dortoir|vestiaire|atelier|cellule|box|niveau|bloc|b[aâ]timent|bat\.?|escalier|"
    r"cage|zone|pi[èe]ce|cuisine|office|biblioth[èe]que|restaurant|hall|circulation|couloir|d[ée]gagement)"
    r"(?:\s+[A-ZÀ-Ý][A-ZÀ-Ý'’\-]*){0,3}\s*[-:]?\s*$",
    re.IGNORECASE,
)
LEGAL_BEFORE_REF = re.compile(
    r"(?:d[ée]cret|arr[êe]t[ée]|loi|circulaire|ordonnance|directive|norme|articles?|art\.)\s*(?:n[°ºo]\.?\s*)?"
    r"(?:[LRDA]\.?\s*)?$",
    re.IGNORECASE,
)
LEGAL_CODE_BEFORE_REF = re.compile(r"\b[LRDA]\.?\s*$")
LEGAL_CONTEXT = re.compile(r"articles?|code\s+(?:de|du)", re.IGNORECASE)
DATE_FRAGMENT = re.compile(r"^\d{1,2}[/.\-](?:\d{1,2}[/.\-]?)?(?:\d{2}|\d{4})?$|^\d{1,2}/\d{4}$")


def find_sample_refs(text: str) -> list[str]:
    """Références de prélèvement plausibles, sans les codes de pièce (« SALLE E12 ») ni les dates (« 03/2015 »)."""
    refs: list[str] = []
    for m in SAMPLE_REF.finditer(text or ""):
        ref = m.group(1).strip()
        if DATE_FRAGMENT.match(ref):
            continue
        after = text[m.end(): m.end() + 3]
        if re.match(r"[/.\-]\d", after):
            continue  # morceau de date ou de numéro plus long
        before = text[max(0, m.start() - 30): m.start()]
        if ROOM_WORDS_BEFORE_REF.search(before):
            continue
        if LEGAL_BEFORE_REF.search(before):
            continue  # « Décret n° 2012-639 », « arrêté du ... »
        if LEGAL_CODE_BEFORE_REF.search(before) and LEGAL_CONTEXT.search(before[-80:]):
            continue  # « Articles R 1334-19 et R 1334-29-6 »
        refs.append(ref)
    return refs


POSITIVE = re.compile(
    r"pr[ée]sence\s+d['’]\s*amiante|amiante\s+d[ée]tect[ée]|contient\s+de\s+l['’]\s*amiante|\bpositif\b|(?<!non )(?<!non-)\bamiant[ée]e?s?\b(?<!amiante)(?<!amiantes)"
    r"|chrysotile|amosite|crocidolite|actinolite|anthophyllite|tr[ée]molite",
    re.IGNORECASE,
)
NEGATIVE = re.compile(
    r"absence\s+d['’]\s*amiante|amiante\s+non\s+d[ée]tect[ée]|non\s+d[ée]tect[ée]|\bn[ée]gatif\b|ne\s+contient\s+pas\s+d['’]\s*amiante|non\s+amiant[ée]",
    re.IGNORECASE,
)
JUDGEMENT = re.compile(
    r"(?:sur\s+)?jugement(?:\s+(?:personnel|de\s+l['’]\s*op[ée]rateur))?|selon\s+l['’]\s*op[ée]rateur|sur\s+d[ée]cision\s+de\s+l['’]\s*op[ée]rateur",
    re.IGNORECASE,
)
TECH_DOC = re.compile(
    r"document(?:s|ation)?\s+technique|fiche\s+technique|sur\s+document|notice|marquage|attestation\s+fabricant",
    re.IGNORECASE,
)
ANALYSIS = re.compile(r"\banalyse|\blabo|\bMOLP\b|\bMETA?\b|rapport\s+d['’]\s*essai|COFRAC", re.IGNORECASE)

LAB_KEYWORDS = re.compile(
    r"rapport\s+d['’]\s*essai|laboratoire|COFRAC|MOLP|\bMETA?\b|microscop|fibres?\s+d['’]\s*amiante|"
    r"bulletin\s+d['’]\s*analyse|NF\s*X\s*43[-\s]?050|HSG\s*248|\bMET\b|\bMOCP\b",
    re.IGNORECASE,
)


def lab_score(text: str) -> int:
    """Nombre de mots-clés de laboratoire DIFFÉRENTS (une répétition ne compte qu'une fois)."""
    return len({norm(m.group(0)) for m in LAB_KEYWORDS.finditer(text or "")})
SKETCH_KEYWORDS = re.compile(
    r"croquis|plan\s+de\s+rep[ée]rage|plan\s+de\s+localisation|sch[ée]ma\s+de\s+(?:rep[ée]rage|localisation)|localisation\s+des\s+(?:pr[ée]l[èe]vements|sondages)|\bplan\b",
    re.IGNORECASE,
)

def detect_status(text: str) -> str:
    """AMIANTE / NON_AMIANTE / A_VERIFIER à partir d'un extrait. En cas de signaux contradictoires : A_VERIFIER."""
    pos = bool(POSITIVE.search(text))
    neg = bool(NEGATIVE.search(text))
    if pos and not neg:
        return "AMIANTE"
    if neg and not pos:
        return "NON_AMIANTE"
    return "A_VERIFIER"


# « Postérieur à 1997, non susceptible de contenir de l'amiante » : matériau posé après l'interdiction
POST_1997 = re.compile(r"post[ée]rieur\w*\s+(?:[àa]\s+)?(?:(?:01/)?07/)?1997|\bpost\.?\s+1997|apr[èe]s\s+(?:le\s+)?(?:1er\s+juillet\s+)?1997",
                       re.IGNORECASE)


def detect_mode(text: str, has_sample_ref: bool) -> str:
    if POST_1997.search(text):
        return "POSTERIEUR_1997"
    if JUDGEMENT.search(text):
        return "JUGEMENT_PERSONNEL"
    if TECH_DOC.search(text):
        return "DOCUMENT_TECHNIQUE"
    if has_sample_ref or ANALYSIS.search(text):
        return "ANALYSE"
    return "A_VERIFIER"


def shorten(value: str | None, limit: int = 400) -> str | None:
    if value is None:
        return None
    value = re.sub(r"\s+", " ", value).strip()
    return value if len(value) <= limit else value[: limit - 1] + "…"


def room_key(name: str | None) -> str:
    """Clé de dédoublonnage d'une pièce : « Salle M06 » = « SALLE M6 » = « salle  m6 »."""
    words = re.split(r"[^a-z0-9]+", norm(name))
    return " ".join(re.sub(r"^([a-z]{1,2})0+(\d)", r"\1\2", w) for w in words if w)


# Noms trop génériques pour être une pièce à eux seuls
GENERIC_ROOM_KEYS = {"ecole", "salle", "salles", "batiment", "local", "locaux", "piece", "pieces", "site", "rdc",
                     "rez de chaussee", "etage", "niveau", "exterieur", "interieur"}
ROOM_NOISE = re.compile(r"amiante|erreur|mat[ée]riaux|contenant|\bvoir\b", re.IGNORECASE)


def plausible_room(name: str | None) -> bool:
    """Écarte les cellules qui ne sont pas un nom de pièce (phrase, annotation, mot générique seul)."""
    key = room_key(name)
    if not key or key in GENERIC_ROOM_KEYS:
        return False
    if len(key.split()) > 6 or ROOM_NOISE.search(name or ""):
        return False
    return True
