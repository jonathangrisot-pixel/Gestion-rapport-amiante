"""Passe 2 : recensement exhaustif (positifs, négatifs, hors analyse, à vérifier) avec contrôle anti-hallucination."""
from __future__ import annotations

import logging
import re
from datetime import date
from typing import Any

from ..context import WorkerContext
from ..llm import LlmUnavailable
from ..text_utils import (
    NON_PRECISE,
    detect_status,
    excerpt_supported,
    parse_date,
    plausible_room,
    room_key,
    shorten,
    text_contains,
)
from ..pdf_utils import open_pdf
from ..zpso import zpso_rows
from ..tables import REPORT_BANNER, TableState, cited_report, extract_page_tables, rows_to_materials
from . import heuristics

log = logging.getLogger(__name__)

REF_FIELDS = ("sample_ref", "lab_ref", "dossier_number", "justification_ref")


def _page_text(row: dict[str, Any]) -> str:
    return row.get("vision_text") or row.get("ocr_text") or row.get("native_text") or ""


def _anomaly(document: dict[str, Any], task: dict[str, Any], page: int | None, category: str, severity: str,
             reason: str, excerpt: str | None) -> dict[str, Any]:
    return {
        "building_id": document["building_id"],
        "document_id": document["id"],
        "job_id": task["job_id"],
        "pass_number": 2,
        "page_number": page,
        "category": category,
        "severity": severity,
        "reason": reason,
        "excerpt": shorten(excerpt, 1000),
    }


def validate_material(
    raw: dict[str, Any],
    texts: dict[int, str],
    batch_text: str,
    document: dict[str, Any],
    task: dict[str, Any],
    anomalies: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Vérifie chaque valeur proposée contre le texte source. Retourne la ligne à insérer (ou None si hors lot)."""
    first, last = int(task["page_from"]), int(task["page_to"])
    page = raw.get("source_page")
    if not isinstance(page, int) or page < first or page > last:
        return None  # ligne d'une page de contexte : elle est traitée par le lot voisin
    page_text = texts.get(page, "")
    uncertain = set(raw.get("uncertain_fields") or [])
    excerpt = shorten(raw.get("source_excerpt"), 400) or ""

    row = {k: raw.get(k) for k in (
        "material", "material_type", "location", "room", "sample_ref", "lab_ref", "status", "conclusion_mode",
        "justification", "justification_ref", "dossier_number", "fiber_type",
    )}
    for key, value in list(row.items()):
        if isinstance(value, str):
            value = value.strip()
            row[key] = value or None

    # 1. L'extrait cité doit exister dans la page
    if not excerpt_supported(page_text, excerpt):
        uncertain.update({"source_excerpt", "status"})
        anomalies.append(_anomaly(document, task, page, "champ_non_precise", "warning",
                                  "Extrait justificatif non retrouvé tel quel dans la page : ligne à contrôler", excerpt))
        row["status"] = "A_VERIFIER"

    # 2. Les références doivent figurer dans le texte du lot (jamais inventées / complétées)
    verified = set(raw.get("_verified_fields") or [])
    for field in REF_FIELDS:
        value = row.get(field)
        if field in verified:
            continue  # lu à sa position dans le tableau (ex. n° d'analyse « 4 » trop court pour la recherche textuelle)
        if value and not text_contains(batch_text, value):
            anomalies.append(_anomaly(document, task, page, "champ_non_precise", "warning",
                                      f"Valeur « {value} » proposée pour {field} non retrouvée dans le texte : remplacée par « {NON_PRECISE} »",
                                      excerpt))
            row[field] = None
            uncertain.add(field)

    # 3. Statut cohérent avec l'extrait
    detected = detect_status(excerpt)
    if row["status"] in ("AMIANTE", "NON_AMIANTE") and detected in ("AMIANTE", "NON_AMIANTE") and detected != row["status"]:
        anomalies.append(_anomaly(document, task, page, "contradiction", "critical",
                                  f"Statut proposé {row['status']} contredit par l'extrait ({detected}) : mis « À vérifier »",
                                  excerpt))
        row["status"] = "A_VERIFIER"
        uncertain.add("status")

    if row["status"] not in ("AMIANTE", "NON_AMIANTE", "A_VERIFIER"):
        row["status"] = "A_VERIFIER"
    if row["conclusion_mode"] not in ("ANALYSE", "JUGEMENT_PERSONNEL", "DOCUMENT_TECHNIQUE", "POSTERIEUR_1997", "A_VERIFIER"):
        row["conclusion_mode"] = "A_VERIFIER"
    if row["status"] == "A_VERIFIER":
        uncertain.add("status")
    if row["conclusion_mode"] == "A_VERIFIER":
        uncertain.add("conclusion_mode")
    if row["conclusion_mode"] == "ANALYSE" and not (row["sample_ref"] or row["lab_ref"]):
        uncertain.update({"sample_ref", "lab_ref"})
    if row["conclusion_mode"] in ("JUGEMENT_PERSONNEL", "DOCUMENT_TECHNIQUE", "POSTERIEUR_1997") and not (row["justification"] or row["justification_ref"]):
        uncertain.add("justification")
    if not row["material"]:
        row["material"] = NON_PRECISE
        uncertain.add("material")

    confidence = max(0.1, round(1 - 0.12 * len(uncertain), 3))
    return {
        **row,
        "building_id": document["building_id"],
        "document_id": document["id"],
        "report_type": document.get("report_type") or "A_VERIFIER",
        "report_date": document.get("report_date"),
        "dossier_number": row["dossier_number"] or document.get("dossier_number"),
        "source_page": page,
        "source_excerpt": excerpt,
        "extraction_pass": 2,
        "confidence": confidence,
        "uncertain_fields": sorted(uncertain),
    }


def _apply_llm_metadata(ctx: WorkerContext, document: dict[str, Any], meta: dict[str, Any], texts: dict[int, str]) -> None:
    if not meta:
        return
    page = meta.get("page")
    excerpt = meta.get("excerpt")
    page_text = texts.get(page, "") if isinstance(page, int) else ""
    if not page_text or not excerpt_supported(page_text, excerpt):
        return
    update: dict[str, Any] = {}
    sources = dict(document.get("metadata_source") or {})
    origin = {"page": page, "excerpt": shorten(excerpt, 240), "source": "lecture IA vérifiée"}
    if document.get("report_type") in (None, "A_VERIFIER") and meta.get("report_type"):
        update["report_type"] = meta["report_type"]
        sources["report_type"] = origin
    if not document.get("dossier_number") and meta.get("dossier_number") and text_contains(page_text, meta["dossier_number"]):
        update["dossier_number"] = meta["dossier_number"].strip()
        sources["dossier_number"] = origin
    raw_date = meta.get("report_date_raw")
    if not document.get("report_date") and raw_date and text_contains(page_text, raw_date):
        parsed = parse_date(raw_date)
        if parsed:
            update["report_date"] = parsed.isoformat()
            update["report_date_raw"] = raw_date
            sources["report_date"] = origin
    if update:
        update["metadata_source"] = sources
        ctx.db.table("documents").update(update).eq("id", document["id"]).execute()
        document.update(update)


def _is_zpso_document(ctx: WorkerContext, document_id: str) -> bool:
    """Rapport organisé par ZPSO : liste « Zones présentant des similitudes d'ouvrages » et fiches « ZPSO #n »."""
    try:
        listed = (ctx.db.table("document_pages").select("page_number").eq("document_id", document_id)
                  .ilike("native_text", "%similitudes d%ouvrage%").limit(1).execute().data or [])
        if not listed:
            return False
        fiches = (ctx.db.table("document_pages").select("page_number").eq("document_id", document_id)
                  .ilike("native_text", "%Localisation :%").ilike("native_text", "%ZPSO%#%").limit(3).execute().data or [])
        return len(fiches) >= 3
    except Exception:  # noqa: BLE001 - détection impossible : lecture habituelle
        return False


def _layout_tables(ctx: WorkerContext, document_id: str, first: int, last: int) -> dict[int, Any]:
    """Zones « tableau » enregistrées en passe 1, par page (absentes pour un document lu avant ce cache)."""
    try:
        rows = (
            ctx.db.table("document_pages").select("page_number, layout_tables")
            .eq("document_id", document_id).gte("page_number", first).lte("page_number", last)
            .execute().data or []
        )
    except Exception:  # noqa: BLE001 - colonne absente : calcul normal, résultat identique
        return {}
    return {int(r["page_number"]): r.get("layout_tables") for r in rows if r.get("layout_tables")}


def _read_tables(ctx: WorkerContext, document: dict[str, Any], first: int, last: int,
                 raw_materials: list[dict[str, Any]], anomalies: list[dict[str, Any]], task: dict[str, Any],
                 skip_pages: set[int] | None = None) -> set[int]:
    """Lit les tableaux de synthèse du lot dans le PDF. Retourne les pages où un tableau a été reconnu."""
    db = ctx.db
    table_pages: set[int] = set()
    skipped_prior: list[str] = []
    skipped_rows: list[dict[str, Any]] = []
    try:
        pdf = open_pdf(db.cached_pdf(document))
    except Exception as exc:  # noqa: BLE001 - lecture ligne à ligne en repli
        anomalies.append(_anomaly(document, task, first, "champ_non_precise", "info",
                                  f"Lecture des tableaux impossible ({exc}) : lecture ligne à ligne utilisée", None))
        return table_pages
    try:
        # Les pages précédant le lot donnent la section et les colonnes d'un tableau qui continue
        state = TableState()
        start = max(1, first - 6)
        layouts = _layout_tables(ctx, document["id"], start, last)
        for number in range(start, min(last, pdf.page_count) + 1):
            ctx.keepalive()
            page_tables = extract_page_tables(pdf[number - 1], state, layouts.get(number))
            if number < first or not page_tables.headers_found:
                continue
            if skip_pages and number in skip_pages:
                continue  # bulletin d'analyse ou plan : ni matériau ni annotation à en tirer
            table_pages.add(number)
            for m in rows_to_materials(page_tables.rows):
                annotations, struck = m.pop("_annotations", []), m.pop("_struck", False)
                m.pop("_section", None)
                survey_raw = m.pop("_survey_date", None)
                if _earlier_survey_in_dta(document, survey_raw):
                    skipped_prior.append(survey_raw)
                    skipped_rows.append(m)
                    continue
                m["_verified_fields"] = ["lab_ref", "sample_ref"]
                raw_materials.append(m)
                if annotations or struck:
                    detail = f" : « {' '.join(annotations)} »" if annotations else ""
                    anomalies.append(_anomaly(
                        document, task, number, "correction_manuscrite", "warning",
                        f"Ligne corrigée ou annotée sur le PDF{detail}{' (texte barré)' if struck else ''} : "
                        "vérifier la valeur retenue", m.get("source_excerpt")))
    finally:
        pdf.close()
    if skipped_prior:
        dates = ", ".join(sorted(set(skipped_prior), key=lambda d: parse_date(d) or date.min))
        anomalies.append(_anomaly(
            document, task, first, "reprise_dta", "info",
            f"{len(skipped_prior)} ligne(s) du DTA reprises de repérages antérieurs ({dates}) non importées : "
            "elles proviennent des rapports d'origine, à importer eux-mêmes si besoin", skipped_pages(skipped_rows)))
    return table_pages


# Un DTA récapitule les repérages antérieurs : seules ses lignes du repérage du DTA lui-même sont reprises.
# Marge pour une visite faite quelques semaines avant la date d'édition du DTA.
DTA_OWN_SURVEY_MARGIN_DAYS = 90


def _earlier_survey_in_dta(document: dict[str, Any], survey_raw: str | None) -> bool:
    if document.get("report_type") != "DTA":
        return False
    survey = parse_date(survey_raw)
    try:
        report = date.fromisoformat(str(document.get("report_date"))[:10]) if document.get("report_date") else None
    except ValueError:
        report = None
    if survey is None or report is None:
        return False  # date illisible : la ligne est gardée (et contrôlée comme les autres)
    return (report - survey).days > DTA_OWN_SURVEY_MARGIN_DAYS


# Résultat repris d'un autre rapport : « d'après rapport SOCOTEC », « Analyse rapport 15180588 »,
# « Zone homogène d'après 2 analyses d'un précédent rapport », « prélèvement antérieur »
PRIOR_RESULT = re.compile(
    r"d['’]\s*apr[èe]s\s+(?:le\s+|un\s+|les\s+|des\s+)?(?:\d+\s+analyses?\s+d['’]\s*un\s+)?"
    r"(?:pr[ée]c[ée]dent\s+)?(?:rapport|document|dta|diagnostic|rep[ée]rage)"
    r"|pr[ée]c[ée]dent\s+rapport|rapport\s+pr[ée]c[ée]dent|ant[ée]rieure?s?\b|\banalyse\s+rapport\b",
    re.IGNORECASE,
)
# Pages d'un DTA joint en annexe d'un rapport de repérage
DTA_PAGE = re.compile(r"dossier\s+technique\s+amiante", re.IGNORECASE)


def prior_result(row: dict[str, Any], document: dict[str, Any]) -> str | None:
    """Rapport d'origine d'un résultat repris d'un autre rapport, sinon None (résultat propre au rapport)."""
    text = row.get("justification") or ""
    cited = row.get("_cited_report") or cited_report(text)
    own = re.sub(r"\D", "", document.get("dossier_number") or "")
    if cited and not (own and (cited in own or own in cited)):
        return f"rapport {cited}"
    m = PRIOR_RESULT.search(text)
    if m:
        return shorten(text, 80)
    return None


def _keep_own_rows(document: dict[str, Any], task: dict[str, Any], rows: list[dict[str, Any]], lab_pages: set[int],
                   batch_pages: list[tuple[int, str]], anomalies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ne garde que les matériaux conclus par ce rapport : ni les lignes reprises d'autres rapports, ni les
    lignes d'un DTA sans analyse ni jugement, ni les lignes lues sur un bulletin d'analyse (traité à part)."""
    dta_pages = {n for n, t in batch_pages if DTA_PAGE.search((t or "")[:800])}
    is_dta = document.get("report_type") == "DTA"
    kept: list[dict[str, Any]] = []
    prior: list[tuple[dict[str, Any], str]] = []
    dta_rows: list[dict[str, Any]] = []
    for row in rows:
        page = row.get("source_page")
        if page in lab_pages:
            continue  # bulletin d'analyse : rapproché des lignes en passe 3, jamais lu comme un tableau
        if REPORT_BANNER.search(" ".join(str(row.get(k) or "") for k in ("material", "room", "source_excerpt"))):
            continue  # cartouche d'en-tête répété sur chaque page, lu comme une ligne
        # Rapport par ZPSO : la fiche du rapport fait foi, même quand elle reprend un PV antérieur (le rapport
        # d'origine n'est pas forcément importé). S'il l'est, les deux lignes sont regroupées en passe 3.
        origin = None if row.get("_zpso") else prior_result(row, document)
        if origin:
            prior.append((row, origin))
            continue
        if (is_dta or page in dta_pages) and row.get("conclusion_mode") not in ("ANALYSE", "JUGEMENT_PERSONNEL", "POSTERIEUR_1997"):
            dta_rows.append(row)
            continue
        kept.append(row)

    def listing(items: list[dict[str, Any]]) -> str:
        return " ; ".join(
            f"p. {r.get('source_page')} {shorten(' '.join(v for v in (r.get('room'), r.get('material')) if v), 70)}"
            for r in items[:40]) + (" …" if len(items) > 40 else "")

    if prior:
        origins = sorted({o for _, o in prior if o.startswith("rapport ")})
        anomalies.append(_anomaly(
            document, task, prior[0][0].get("source_page"), "reprise_rapport", "info",
            f"{len(prior)} ligne(s) reprise(s) d'autres rapports"
            + (f" ({', '.join(origins)})" if origins else "")
            + " non importées : le matériau vient du rapport d'origine, à importer lui-même : "
            + listing([r for r, _ in prior]), skipped_pages([r for r, _ in prior])))
    if dta_rows:
        anomalies.append(_anomaly(
            document, task, dta_rows[0].get("source_page"), "reprise_dta", "info",
            f"{len(dta_rows)} ligne(s) de DTA sans analyse ni jugement personnel non importées "
            "(le DTA récapitule les repérages d'origine) : " + listing(dta_rows), skipped_pages(dta_rows)))
    return kept


SKIPPED_PAGES_PREFIX = "Pages des lignes non importées : "


def skipped_pages(rows: list[dict[str, Any]]) -> str:
    pages = sorted({r.get("source_page") for r in rows if isinstance(r.get("source_page"), int)})
    return SKIPPED_PAGES_PREFIX + ", ".join(map(str, pages))


def run_inventory(ctx: WorkerContext, task: dict[str, Any]) -> dict[str, Any]:
    db = ctx.db
    document = db.get_document(task["document_id"])
    first, last = int(task["page_from"]), int(task["page_to"])

    zpso = _is_zpso_document(ctx, document["id"])
    page_rows = (
        db.table("document_pages")
        .select("page_number, native_text, ocr_text, vision_text, text_source, is_lab_page, is_sketch_candidate, has_table, "
                "image_count")
        .eq("document_id", document["id"])
        .gte("page_number", first)
        .lte("page_number", last + (3 if zpso else 1))
        .order("page_number")
        .execute()
        .data
        or []
    )
    texts = {r["page_number"]: _page_text(r) for r in page_rows}
    lab_pages = {r["page_number"] for r in page_rows if r["is_lab_page"]}
    ocr_pages = {r["page_number"] for r in page_rows if r.get("text_source") == "ocr"}
    image_counts = {r["page_number"]: r.get("image_count") or 0 for r in page_rows}
    sketch_pages = {r["page_number"] for r in page_rows if r.get("is_sketch_candidate")}
    batch_pages = [(n, texts.get(n, "")) for n in range(first, last + 1)]
    context_pages = [(n, t) for n, t in texts.items() if n > last]
    batch_text = "\n".join(t for _, t in batch_pages) + "\n" + "\n".join(t for _, t in context_pages)

    anomalies: list[dict[str, Any]] = []
    missing = [n for n in range(first, last + 1) if n not in texts]
    for n in missing:
        anomalies.append(_anomaly(document, task, n, "pages_non_traitees", "critical",
                                  "Page absente de l'extraction (passe 1) : recensement impossible, contrôle manuel obligatoire", None))

    method = "regles"
    raw_materials: list[dict[str, Any]] = []
    raw_rooms: list[dict[str, Any]] = []
    if zpso:
        # Rapport par ZPSO : une ligne par fiche détaillée, rien d'autre (tableaux de synthèse, listes,
        # récapitulatifs et bulletins répètent les mêmes matériaux). Une fiche peut finir sur la page suivante.
        method = "zpso"
        raw_materials = zpso_rows(texts, first, last)
        texts = {n: t + "\n" + texts.get(n + 1, "") for n, t in texts.items()}
    elif ctx.llm is not None and any(t.strip() for _, t in batch_pages):
        info = (
            f"type={document.get('report_type') or 'non précisé'}, "
            f"n° dossier={document.get('dossier_number') or 'non précisé'}, "
            f"date={document.get('report_date') or 'non précisée'}, fichier={document.get('file_name')}"
        )
        try:
            ctx.keepalive()
            result = ctx.llm.extract_inventory(batch_pages, context_pages, info)
            method = "ia"
            raw_materials = result.get("materials") or []
            raw_rooms = result.get("rooms") or []
            _apply_llm_metadata(ctx, document, result.get("metadata") or {}, texts)
            for note in result.get("notes") or []:
                if isinstance(note.get("page"), int) and first <= note["page"] <= last:
                    anomalies.append(_anomaly(document, task, note["page"], note.get("category") or "champ_non_precise",
                                              "warning", note.get("reason") or "Signalé lors du recensement",
                                              note.get("excerpt")))
        except LlmUnavailable as exc:
            anomalies.append(_anomaly(document, task, first, "champ_non_precise", "info",
                                      f"Recensement IA indisponible ({exc}) : extraction par règles utilisée", None))
            method = "regles"

    if method == "regles":
        table_pages = _read_tables(ctx, document, first, last, raw_materials, anomalies, task, lab_pages | sketch_pages)
        for number, text in batch_pages:
            if number in table_pages:
                continue  # page lue cellule par cellule : pas de lecture ligne à ligne en double
            if heuristics.is_illustration_page(text, image_counts.get(number, 0)) or number in sketch_pages:
                continue  # album photo, fiche, plan : illustre des matériaux déjà recensés
            raw_materials.extend(heuristics.extract_rows(number, text, number in lab_pages))

    raw_materials = _keep_own_rows(document, task, raw_materials, lab_pages, batch_pages, anomalies)
    ctx.keepalive()
    materials = [
        m for m in (validate_material(r, texts, batch_text, document, task, anomalies) for r in raw_materials) if m
    ]
    for m in materials:
        if m.get("source_page") in ocr_pages:
            # Ligne lue sur une page scannée (OCR) : toutes les valeurs restent à confirmer
            uncertain = list(m.get("uncertain_fields") or [])
            for field in ("status", "material", "sample_ref"):
                if field not in uncertain:
                    uncertain.append(field)
            m["uncertain_fields"] = uncertain
            if m.get("confidence") is not None:
                m["confidence"] = min(float(m["confidence"]), 0.5)
            anomalies.append(_anomaly(document, task, m["source_page"], "champ_non_precise", "warning",
                                      "Ligne lue sur une page scannée (OCR) : vérifier chaque valeur sur le PDF",
                                      m.get("source_excerpt")))
    # Pièces : uniquement celles des lignes recensées (colonne localisation des tableaux), une fois chacune.
    # Les noms trouvés au fil du texte (bulletins, listes de locaux visités, légendes) donnaient des doublons.
    raw_rooms = list(raw_rooms) + [
        {"source_page": m.get("source_page"), "name": m.get("room"), "level": m.get("location"),
         "source_excerpt": m.get("source_excerpt"), "_from_material": True}
        for m in materials if m.get("room")
    ]
    seen_rooms: set[str] = set()
    rooms = []
    for r in raw_rooms:
        page = r.get("source_page")
        name = (r.get("name") or "").strip()
        if not isinstance(page, int) or page < first or page > last or not name:
            continue
        if not r.get("_from_material") and not text_contains(texts.get(page, ""), name):
            continue  # pièce non retrouvée dans le texte : jamais créée (celles des lignes sont déjà contrôlées)
        key = room_key(name)
        if not plausible_room(name) or key in seen_rooms:
            continue
        seen_rooms.add(key)
        rooms.append({
            "building_id": document["building_id"],
            "document_id": document["id"],
            "name": shorten(name, 120),
            "level": (r.get("level") or None) if text_contains(texts.get(page, ""), r.get("level")) else None,
            "marker": (r.get("marker") or None) if text_contains(texts.get(page, ""), r.get("marker")) else None,
            "source_page": page,
            "source_excerpt": shorten(r.get("source_excerpt"), 300),
        })

    # Idempotence : un lot rejoué remplace ses propres lignes
    (db.table("materials").delete().eq("document_id", document["id"]).eq("extraction_pass", 2)
       .gte("source_page", first).lte("source_page", last).execute())
    (db.table("rooms").delete().eq("document_id", document["id"])
       .gte("source_page", first).lte("source_page", last).execute())
    (db.table("anomalies").delete().eq("document_id", document["id"]).eq("pass_number", 2)
       .gte("page_number", first).lte("page_number", last).execute())

    db.insert_many("materials", materials)
    db.insert_many("rooms", rooms)
    ctx.log_anomaly(anomalies)

    return {
        "method": method,
        "materials": len(materials),
        "positives": sum(1 for m in materials if m["status"] == "AMIANTE"),
        "negatives": sum(1 for m in materials if m["status"] == "NON_AMIANTE"),
        "to_check": sum(1 for m in materials if m["status"] == "A_VERIFIER"),
        "rooms": len(rooms),
        "anomalies": len(anomalies),
    }
