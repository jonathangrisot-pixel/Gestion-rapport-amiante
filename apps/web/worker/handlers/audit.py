"""Passe 3 : audit croisé du document (et du bâtiment).

- tableaux coupés entre pages, pages tableau sans ligne extraite
- numéros tronqués
- prélèvements présents en page labo mais non recensés (anti-oubli) et inversement
- statut complété par la page labo quand il manquait (avec extrait)
- champs obligatoires manquants selon le mode de conclusion
- cohérence chronologique DTA/RAT/RAD et contradictions entre rapports
- candidats doublons (jamais fusionnés automatiquement)
- isolement des croquis/plans (rendu PNG -> bucket croquis)
"""
from __future__ import annotations

import logging
import re
from collections import Counter
from datetime import date
from typing import Any

from ..context import WorkerContext
from ..pdf_utils import open_pdf, render_png
from ..text_utils import (
    find_sample_refs,
    SKETCH_KEYWORDS,
    VISITED_PARTS_PATTERN,
    detect_status,
    norm,
    norm_ref,
    shorten,
    similarity,
    text_contains,
)

log = logging.getLogger(__name__)


def _page_text(row: dict[str, Any]) -> str:
    return row.get("vision_text") or row.get("ocr_text") or row.get("native_text") or ""


def _shape(ref: str) -> str:
    return re.sub(r"[0-9]", "9", re.sub(r"[A-Za-z]", "A", ref.strip()))


class Audit:
    def __init__(self, ctx: WorkerContext, task: dict[str, Any], document: dict[str, Any]) -> None:
        self.ctx = ctx
        self.task = task
        self.document = document
        self.anomalies: list[dict[str, Any]] = []

    def add(self, category: str, severity: str, reason: str, page: int | None = None,
            excerpt: str | None = None, material_id: str | None = None, document_id: str | None = None) -> None:
        self.anomalies.append({
            "building_id": self.document["building_id"],
            "document_id": document_id or self.document["id"],
            "job_id": self.task["job_id"],
            "material_id": material_id,
            "pass_number": 3,
            "page_number": page,
            "category": category,
            "severity": severity,
            "reason": reason,
            "excerpt": shorten(excerpt, 1000),
        })


def _fill_from_document(ctx: WorkerContext, document: dict[str, Any]) -> None:
    for field in ("report_date", "dossier_number"):
        if document.get(field):
            (ctx.db.table("materials").update({field: document[field]})
             .eq("document_id", document["id"]).is_(field, "null").execute())
    if document.get("report_type") and document["report_type"] != "A_VERIFIER":
        (ctx.db.table("materials").update({"report_type": document["report_type"]})
         .eq("document_id", document["id"]).eq("report_type", "A_VERIFIER").execute())


RESULT_LINE = re.compile(
    r"amiante|chrysotile|amosite|crocidolite|actinolite|anthophyllite|tr[ée]molite|d[ée]tect|positif|n[ée]gatif|fibres?",
    re.IGNORECASE,
)


def _ranges(numbers: list[int]) -> str:
    """[21, 22, 23, 30] -> « pages 21–23, 30 »."""
    parts: list[str] = []
    start = prev = None
    for n in sorted(numbers):
        if start is None:
            start = prev = n
        elif n == prev + 1:
            prev = n
        else:
            parts.append(f"{start}–{prev}" if start != prev else str(start))
            start = prev = n
    if start is not None:
        parts.append(f"{start}–{prev}" if start != prev else str(start))
    return "pages " + ", ".join(parts)


def _check_pages(audit: Audit, pages: list[dict[str, Any]], materials: list[dict[str, Any]]) -> None:
    by_page: dict[int, list[dict[str, Any]]] = {}
    for m in materials:
        if m.get("source_page"):
            by_page.setdefault(m["source_page"], []).append(m)
    numbers = {p["page_number"]: p for p in pages}

    for p in pages:
        n = p["page_number"]
        text = _page_text(p)
        refs = find_sample_refs(text)
        if (p["has_table"] and not p["is_lab_page"] and not by_page.get(n) and refs
                and not VISITED_PARTS_PATTERN.search(text)):
            audit.add("lignes_non_extraites", "critical",
                      f"Page avec tableau et {len(refs)} référence(s) de prélèvement mais aucune ligne recensée",
                      n, ", ".join(sorted(set(refs))[:15]))
        nxt = numbers.get(n + 1)
        if nxt and p["has_table"] and nxt["has_table"]:
            last_rows = sorted(by_page.get(n, []), key=lambda m: m.get("created_at") or "")
            first_next = by_page.get(n + 1, [])
            tail = last_rows[-1] if last_rows else None
            incomplete = tail is not None and (tail["status"] == "A_VERIFIER" or tail["material"].startswith("À vérifier"))
            next_text = _page_text(nxt) or ""
            if incomplete or (not first_next and find_sample_refs(next_text)
                              and not VISITED_PARTS_PATTERN.search(next_text)):
                audit.add("tableau_coupe", "warning",
                          f"Tableau continu entre les pages {n} et {n + 1} : vérifier la ligne à cheval",
                          n, (tail or {}).get("source_excerpt") or shorten(text[-300:], 300))


def _check_refs(audit: Audit, materials: list[dict[str, Any]]) -> None:
    refs = [m["sample_ref"] for m in materials if m.get("sample_ref")]
    if len(refs) >= 3:
        shapes = Counter(_shape(r) for r in refs)
        common, freq = shapes.most_common(1)[0]
        if freq >= max(3, len(refs) // 2):
            for m in materials:
                r = m.get("sample_ref")
                if r and len(r.strip()) < len(common) - 1:
                    audit.add("numero_tronque", "warning",
                              f"N° de prélèvement « {r} » plus court que le format habituel du rapport ({common}) : possiblement tronqué",
                              m.get("source_page"), m.get("source_excerpt"), m["id"])
    for m in materials:
        for field in ("sample_ref", "lab_ref", "dossier_number"):
            v = m.get(field) or ""
            if v and (v.endswith(("-", "/", "…", ".")) or "?" in v or "[illisible]" in v):
                audit.add("numero_tronque", "warning", f"{field} « {v} » incomplet ou illisible",
                          m.get("source_page"), m.get("source_excerpt"), m["id"])
    counts = Counter(norm_ref(r) for r in refs)
    for ref, count in counts.items():
        if count > 1:
            pages = sorted({m.get("source_page") for m in materials if norm_ref(m.get("sample_ref")) == ref})
            audit.add("champ_non_precise", "info",
                      f"N° de prélèvement présent sur {count} lignes du même rapport (pages {', '.join(map(str, pages))}) : "
                      "prélèvement représentatif de plusieurs matériaux ou doublon (voir file des doublons)",
                      pages[0] if pages else None)


def _check_lab(audit: Audit, ctx: WorkerContext, pages: list[dict[str, Any]], materials: list[dict[str, Any]]) -> int:
    lab_pages = [p for p in pages if p["is_lab_page"]]
    if not lab_pages:
        return 0
    lab_text = {p["page_number"]: _page_text(p) for p in lab_pages}
    ocr_pages = {p["page_number"] for p in lab_pages if p.get("text_source") == "ocr"}
    known = {norm_ref(m["sample_ref"]) for m in materials if m.get("sample_ref")}
    for m in materials:  # n° d'analyse (« 12 » ou « 12, 13 ») : connus aussi
        for part in re.split(r"[,;\s]+", m.get("lab_ref") or ""):
            if part:
                known.add(norm_ref(part))
    completed = 0

    for m in materials:
        ref = m.get("sample_ref")
        if not ref or m["conclusion_mode"] not in ("ANALYSE", "A_VERIFIER"):
            continue
        hits = [(n, t) for n, t in lab_text.items() if text_contains(t, ref)]
        if not hits and len(norm_ref(ref)) >= 2:
            audit.add("analyse_introuvable", "warning",
                      f"Prélèvement « {ref} » sans résultat retrouvé dans les pages laboratoire du rapport",
                      m.get("source_page"), m.get("source_excerpt"), m["id"])
            continue
        if m["status"] == "A_VERIFIER" and hits:
            for n, t in hits:
                for line in t.splitlines():
                    if text_contains(line, ref):
                        status = detect_status(line)
                        if status != "A_VERIFIER":
                            uncertain = [f for f in (m.get("uncertain_fields") or []) if f != "status"]
                            from_ocr = n in ocr_pages
                            if from_ocr:
                                # Lecture OCR : valeur reprise mais signalée comme incertaine
                                uncertain.append("status")
                            ctx.db.table("materials").update({
                                "status": status,
                                "conclusion_mode": "ANALYSE",
                                "lab_ref": m.get("lab_ref"),
                                "justification": f"Statut repris de la page laboratoire {n}"
                                + (" (page scannée lue par OCR : à vérifier)" if from_ocr else ""),
                                "uncertain_fields": uncertain,
                            }).eq("id", m["id"]).execute()
                            audit.add("champ_non_precise", "warning" if from_ocr else "info",
                                      f"Statut de « {ref} » complété depuis la page laboratoire {n} : {status}"
                                      + (" (lu par OCR, à vérifier sur le PDF)" if from_ocr else ""),
                                      n, line, m["id"])
                            completed += 1
                            break
                else:
                    continue
                break

    for n, t in lab_text.items():
        # Seules les lignes de résultat comptent (pas les références de normes ou de décrets)
        result_lines = "\n".join(l for l in t.splitlines() if RESULT_LINE.search(l))
        for ref in sorted(set(find_sample_refs(result_lines))):
            if norm_ref(ref) not in known and len(norm_ref(ref)) >= 2:
                line = next((l for l in t.splitlines() if ref in l), "")
                if n in ocr_pages:
                    # Le texte OCR peut déformer une référence : alerte non bloquante
                    audit.add("prelevement_non_recense", "warning",
                              f"Référence « {ref} » lue par OCR en page laboratoire mais absente du recensement : "
                              "vérifier sur le PDF (erreur de lecture possible)", n, line)
                else:
                    audit.add("prelevement_non_recense", "critical",
                              f"Référence « {ref} » présente en page laboratoire mais absente du recensement : à reprendre",
                              n, line)
    return completed


def _check_required(audit: Audit, materials: list[dict[str, Any]]) -> None:
    for m in materials:
        mode, status = m["conclusion_mode"], m["status"]
        missing: list[str] = []
        if status == "A_VERIFIER":
            missing.append("statut")
        if mode == "A_VERIFIER":
            missing.append("mode de conclusion")
        if mode == "ANALYSE" and not (m.get("sample_ref") or m.get("lab_ref")):
            missing.append("n° de prélèvement / labo")
        if mode in ("JUGEMENT_PERSONNEL", "DOCUMENT_TECHNIQUE") and not (m.get("justification") or m.get("justification_ref")):
            missing.append("justification")
        if not m.get("room") and not m.get("location"):
            missing.append("emplacement")
        if missing:
            audit.add("champ_non_precise", "warning", "Non précisé : " + ", ".join(missing),
                      m.get("source_page"), m.get("source_excerpt"), m["id"])


def _check_chronology(audit: Audit, ctx: WorkerContext) -> None:
    building_id = audit.document["building_id"]
    docs = ctx.db.select("documents", "id, file_name, report_type, report_date, dossier_number", building_id=building_id)
    today = date.today().isoformat()
    me = audit.document
    if me.get("report_date"):
        if me["report_date"] > today:
            audit.add("chronologie", "critical", f"Date du rapport ({me['report_date']}) postérieure à aujourd'hui")
        elif me["report_date"] < "1996-01-01":
            audit.add("chronologie", "warning",
                      f"Date du rapport ({me['report_date']}) antérieure à la réglementation des repérages amiante (1996) : vérifier la lecture")
    else:
        audit.add("metadonnees", "warning", "Date du rapport non précisée : chronologie DTA/RAT/RAD impossible à établir")
    if me.get("dossier_number"):
        for d in docs:
            if d["id"] != me["id"] and norm_ref(d.get("dossier_number")) == norm_ref(me["dossier_number"]):
                if d.get("report_date") and me.get("report_date") and d["report_date"] != me["report_date"]:
                    audit.add("chronologie", "warning",
                              f"N° de dossier {me['dossier_number']} partagé avec « {d['file_name']} » mais dates différentes "
                              f"({me['report_date']} / {d['report_date']}) : version ou avenant ?")

    # Contradictions entre rapports : même prélèvement ou même matériau/pièce, statuts opposés
    mats = ctx.db.select(
        "materials",
        "id, document_id, material, room, location, sample_ref, status, conclusion_mode, report_date, source_page, source_excerpt",
        building_id=building_id, is_active=True,
    )
    mine = [m for m in mats if m["document_id"] == me["id"]]
    others = [m for m in mats if m["document_id"] != me["id"]]
    for a in mine:
        for b in others:
            if a["status"] == "A_VERIFIER" or b["status"] == "A_VERIFIER" or a["status"] == b["status"]:
                continue
            same_ref = a.get("sample_ref") and norm_ref(a["sample_ref"]) == norm_ref(b.get("sample_ref"))
            same_place = similarity(a["material"], b["material"]) > 0.7 and (
                norm(a.get("room") or a.get("location")) and norm(a.get("room") or a.get("location")) == norm(b.get("room") or b.get("location"))
            )
            if same_ref or same_place:
                newer, older = (a, b) if (a.get("report_date") or "") >= (b.get("report_date") or "") else (b, a)
                severity = "critical" if older["status"] == "AMIANTE" and newer["status"] == "NON_AMIANTE" else "warning"
                audit.add("contradiction", severity,
                          f"Statuts opposés entre rapports pour « {shorten(a['material'], 80)} » : "
                          f"{older['status']} ({older.get('report_date') or 'date non précisée'}) puis "
                          f"{newer['status']} ({newer.get('report_date') or 'date non précisée'})",
                          a.get("source_page"), a.get("source_excerpt"), a["id"])


def _find_duplicates(ctx: WorkerContext, document: dict[str, Any]) -> int:
    mats = ctx.db.select(
        "materials",
        "id, document_id, material, room, location, sample_ref, lab_ref, status, report_date, source_page",
        building_id=document["building_id"], is_active=True,
    )
    mine = [m for m in mats if m["document_id"] == document["id"]]
    existing = ctx.db.select("duplicate_candidates", "material_a, material_b", building_id=document["building_id"])
    seen = {(e["material_a"], e["material_b"]) for e in existing}
    rows: list[dict[str, Any]] = []
    for a in mine:
        for b in mats:
            if a["id"] == b["id"]:
                continue
            key = tuple(sorted((a["id"], b["id"])))
            if key in seen:
                continue
            reasons: list[str] = []
            score = 0.0
            if a.get("sample_ref") and norm_ref(a["sample_ref"]) == norm_ref(b.get("sample_ref")):
                if a["document_id"] == b["document_id"]:
                    reasons.append("Même n° de prélèvement dans le même rapport")
                    score += 0.6
                else:
                    reasons.append("Même n° de prélèvement dans deux rapports")
                    score += 0.45
            if a.get("lab_ref") and norm_ref(a["lab_ref"]) == norm_ref(b.get("lab_ref")):
                reasons.append("Même n° d'analyse laboratoire")
                score += 0.4
            sim = similarity(a["material"], b["material"])
            place_a, place_b = norm(a.get("room") or a.get("location")), norm(b.get("room") or b.get("location"))
            if sim >= 0.75 and place_a and place_a == place_b:
                reasons.append(f"Matériau similaire ({round(sim * 100)} %) au même emplacement")
                score += 0.4
            elif sim >= 0.9 and a["document_id"] != b["document_id"]:
                reasons.append(f"Désignation quasi identique ({round(sim * 100)} %)")
                score += 0.2
            if score >= 0.4:
                seen.add(key)
                rows.append({
                    "building_id": document["building_id"],
                    "material_a": key[0],
                    "material_b": key[1],
                    "score": min(1.0, round(score, 3)),
                    "reasons": reasons,
                })
    ctx.db.insert_many("duplicate_candidates", rows)
    return len(rows)


def _extract_sketches(ctx: WorkerContext, document: dict[str, Any], pages: list[dict[str, Any]]) -> int:
    candidates = [p for p in pages if p["is_sketch_candidate"]]
    if not candidates:
        return 0
    pdf = open_pdf(ctx.db.cached_pdf(document))
    rows: list[dict[str, Any]] = []
    uploaded: list[str] = []
    try:
        for p in candidates:
            ctx.keepalive()
            n = p["page_number"]
            png, width, height = render_png(pdf[n - 1], dpi=110)
            path = f"{document['building_id']}/{document['id']}/p{n:04d}.png"
            ctx.db.upload("croquis", path, png, "image/png")
            uploaded.append(path)
            text = _page_text(p)
            caption_line = next((l.strip() for l in text.splitlines() if SKETCH_KEYWORDS.search(l)), None)
            rows.append({
                "building_id": document["building_id"],
                "document_id": document["id"],
                "page_number": n,
                "storage_path": path,
                "caption": shorten(caption_line, 200),
                "width": width,
                "height": height,
            })
    finally:
        pdf.close()
    try:
        ctx.db.upsert_many("sketches", rows, on_conflict="storage_path")
    except Exception:
        # Bâtiment supprimé pendant le traitement : ne pas laisser d'objets orphelins
        ctx.db.remove("croquis", uploaded)
        raise
    return len(rows)


def run_audit(ctx: WorkerContext, task: dict[str, Any]) -> dict[str, Any]:
    db = ctx.db
    document = db.get_document(task["document_id"])
    audit = Audit(ctx, task, document)

    _fill_from_document(ctx, document)
    pages = sorted(
        db.select("document_pages", "page_number, native_text, ocr_text, vision_text, text_source, has_table, is_lab_page, is_sketch_candidate, needs_vision",
                  document_id=document["id"]),
        key=lambda p: p["page_number"],
    )
    materials = db.select(
        "materials",
        "id, material, room, location, sample_ref, lab_ref, status, conclusion_mode, justification, justification_ref, "
        "dossier_number, source_page, source_excerpt, uncertain_fields, created_at",
        document_id=document["id"], is_active=True,
    )
    expected = set(range(1, (document.get("page_count") or 0) + 1))
    missing = sorted(expected - {p["page_number"] for p in pages})
    if missing:
        audit.add("pages_non_traitees", "critical",
                  f"{len(missing)} page(s) sans extraction : {', '.join(map(str, missing[:50]))}"
                  + (" …" if len(missing) > 50 else ""), missing[0])

    unread = [p["page_number"] for p in pages if p.get("needs_vision") and not p.get("vision_text")]
    if unread:
        audit.add("pages_scannees_non_lues", "critical",
                  f"{len(unread)} page(s) scannée(s) dont le contenu n'a pas pu être lu ({_ranges(unread)}) : "
                  "bulletins d'analyse ou tableaux éventuels à contrôler visuellement "
                  "(l'OCR du navigateur les lit tant que l'appli reste ouverte)", unread[0])

    ctx.keepalive()
    _check_pages(audit, pages, materials)
    _check_refs(audit, materials)
    completed = _check_lab(audit, ctx, pages, materials)
    materials = db.select(
        "materials",
        "id, material, room, location, sample_ref, lab_ref, status, conclusion_mode, justification, justification_ref, "
        "dossier_number, source_page, source_excerpt, uncertain_fields, created_at",
        document_id=document["id"], is_active=True,
    )
    _check_required(audit, materials)
    ctx.keepalive()
    _check_chronology(audit, ctx)
    duplicates = _find_duplicates(ctx, document)
    sketches = _extract_sketches(ctx, document, pages)

    db.table("anomalies").delete().eq("document_id", document["id"]).eq("pass_number", 3).execute()
    ctx.log_anomaly(audit.anomalies)
    return {
        "anomalies": len(audit.anomalies),
        "duplicates": duplicates,
        "sketches": sketches,
        "status_completed_from_lab": completed,
        "materials": len(materials),
    }
