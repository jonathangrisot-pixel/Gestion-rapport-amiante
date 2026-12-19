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

from ..bulletins import Bulletin, location_score, match_bulletins, parse_bulletin
from .heuristics import PROSE
from ..context import WorkerContext
from ..pdf_utils import SAME_SKETCH_MAX_DISTANCE, hash_distance, image_hash, open_pdf, render_png
from ..text_utils import (
    find_sample_refs,
    SKETCH_KEYWORDS,
    VISITED_PARTS_PATTERN,
    detect_status,
    norm,
    norm_ref,
    plausible_room,
    room_key,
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


def _without_prose(text: str) -> str:
    """Retire les phrases de commentaire (et leur suite sur la ligne d'après) avant de chercher des références."""
    kept: list[str] = []
    in_sentence = False
    for line in text.splitlines():
        stripped = line.strip()
        if PROSE.search(stripped):
            in_sentence = not stripped.endswith(".")
            continue
        if in_sentence:
            in_sentence = not stripped.endswith(".")
            continue
        kept.append(line)
    return "\n".join(kept)


def _check_pages(audit: Audit, pages: list[dict[str, Any]], materials: list[dict[str, Any]]) -> None:
    by_page: dict[int, list[dict[str, Any]]] = {}
    for m in materials:
        if m.get("source_page"):
            by_page.setdefault(m["source_page"], []).append(m)
    numbers = {p["page_number"]: p for p in pages}

    for p in pages:
        n = p["page_number"]
        text = _page_text(p)
        # Les références citées dans une phrase de commentaire ne sont pas des lignes de tableau
        refs = find_sample_refs(_without_prose(text))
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


_RESOLVED_BY_BULLETIN = {"status", "sample_ref", "lab_ref", "conclusion_mode", "material"}


def _common_room_prefix(names: list[str]) -> list[str]:
    """Mots répétés en tête de la plupart des pièces (« école Chambord Salle M19 ») : nom du site, pas de la pièce."""
    split = [n.split() for n in names if n]
    if len(split) < 4:
        return []
    prefix: list[str] = []
    for i in range(3):
        words = [w[i] for w in split if len(w) > i + 1]
        if not words:
            break
        keys = [room_key(w) for w in words]
        top = max(set(keys), key=keys.count)
        if keys.count(top) < 0.6 * len(split) or top in ("salle", "salles", "bureau", "sanitaires"):
            break
        prefix.append(top)
    return prefix


def _dedupe_rooms(ctx: WorkerContext, document: dict[str, Any]) -> int:
    """Une pièce par nom dans un rapport : retire le nom du site répété en tête, puis les doublons."""
    rooms = ctx.db.select("rooms", "id, name, source_page, created_at", document_id=document["id"])
    rooms.sort(key=lambda r: (r.get("source_page") or 10**6, r.get("created_at") or ""))
    prefix = _common_room_prefix([r["name"] for r in rooms])
    seen: set[str] = set()
    remove: list[str] = []
    for r in rooms:
        words = r["name"].split()
        n = 0  # (le nom du site peut n'être repris qu'en partie : « Chambord Salle Rased »)
        while n < len(words) - 1 and room_key(words[n]) in prefix:
            n += 1
        name = " ".join(words[n:]) if n else r["name"]
        key = room_key(name)
        if key in seen or not plausible_room(name):
            remove.append(r["id"])
            continue
        seen.add(key)
        if name != r["name"]:
            ctx.db.table("rooms").update({"name": name}).eq("id", r["id"]).execute()
    for i in range(0, len(remove), 100):
        ctx.db.table("rooms").delete().in_("id", remove[i:i + 100]).execute()
    return len(remove)


def _check_bulletins(audit: Audit, ctx: WorkerContext, pages: list[dict[str, Any]],
                     materials: list[dict[str, Any]]) -> tuple[set[str], set[int]]:
    """Recoupe chaque ligne avec son bulletin d'analyse. Retourne (lignes rattachées, pages bulletin)."""
    # Un audit rejoué remplace les lignes qu'il avait créées depuis les bulletins
    ctx.db.table("materials").delete().eq("document_id", audit.document["id"]).eq("extraction_pass", 3).execute()
    materials = [m for m in materials if m.get("extraction_pass") != 3]
    bulletins = []
    for p in pages:
        b = parse_bulletin(p["page_number"], _page_text(p))
        if b is not None:
            bulletins.append(b)
    if not bulletins:
        return set(), set()
    ocr_pages = {p["page_number"] for p in pages if p.get("text_source") == "ocr"}
    candidates = [m for m in materials if m["conclusion_mode"] in ("ANALYSE", "A_VERIFIER")]
    matches = match_bulletins(bulletins, candidates)
    by_id = {m["id"]: m for m in candidates}

    for material_id, (b, how) in matches.items():
        m = by_id[material_id]
        table_status = m["status"]
        lab_ref = m.get("lab_ref") or b.sample_id
        how_txt = {
            "numero": "n° d'échantillon",
            "renvoi": f"renvoi de la ligne à l'échantillon {b.sample_id}",
        }.get(how, "localisation et nature identiques")
        source = f"bulletin d'analyse page {b.page} ({b.label} : {', '.join(b.results)})"
        uncertain = [f for f in (m.get("uncertain_fields") or []) if f not in _RESOLVED_BY_BULLETIN]
        update: dict[str, Any] = {"conclusion_mode": "ANALYSE", "lab_ref": lab_ref,
                                  "justification_ref": f"Bulletin d'analyse p. {b.page}"}
        if b.fiber_type and b.status == "AMIANTE" and table_status in ("AMIANTE", "A_VERIFIER"):
            update["fiber_type"] = b.fiber_type
        if table_status == b.status:
            update.update({
                "justification": f"Résultat confirmé par le {source}, rattaché par {how_txt}",
                "uncertain_fields": uncertain,
                "confidence": 0.95,
            })
        elif table_status == "A_VERIFIER":
            # Rattachement par n° : le mot POSITIF / NEGATIF du bulletin suffit, même lu par OCR
            from_ocr = b.page in ocr_pages and how == "localisation"
            update.update({
                "status": b.status,
                "justification": f"Statut repris du {source}, rattaché par {how_txt}",
                "uncertain_fields": uncertain + (["status"] if from_ocr else []),
            })
            audit.add("champ_non_precise", "warning" if from_ocr else "info",
                      f"Statut complété depuis le bulletin page {b.page} : {b.status}"
                      + (" (bulletin scanné lu par OCR, à confirmer)" if from_ocr else ""),
                      b.page, b.label, material_id)
        elif how != "localisation":
            # Règle retenue : le résultat du bulletin d'analyse prime sur le tableau du rapport
            if b.fiber_type and b.status == "AMIANTE":
                update["fiber_type"] = b.fiber_type
            update.update({
                "status": b.status,
                "justification": f"Statut du {source} retenu (le tableau du rapport indiquait {table_status}), "
                                 f"rattaché par {how_txt}",
                "uncertain_fields": uncertain,
            })
            audit.add("contradiction_bulletin", "warning",
                      f"Le tableau indiquait {table_status}, le bulletin page {b.page} indique {b.status} : "
                      "statut du bulletin retenu", m.get("source_page"),
                      f"{m.get('source_excerpt') or ''} | {b.label}", material_id)
        else:
            # Bulletin rattaché seulement par la pièce et la nature : on ne tranche pas seul
            update.update({
                "status": "A_VERIFIER",
                "justification": f"Contradiction : tableau {table_status}, {source}",
                "uncertain_fields": uncertain + ["status"],
            })
            audit.add("contradiction_bulletin", "critical",
                      f"Le tableau indique {table_status} mais le bulletin page {b.page} (rattaché par la pièce et "
                      f"la nature) indique {b.status} : statut à trancher", m.get("source_page"),
                      f"{m.get('source_excerpt') or ''} | {b.label}", material_id)
        ctx.db.table("materials").update(update).eq("id", material_id).execute()

    matched_pages = {b.page for b, _ in matches.values()}
    created: list[dict[str, Any]] = []
    for b in bulletins:
        if b.page in matched_pages:
            continue
        positive = b.status == "AMIANTE"
        # Une ligne de la même pièce existe déjà (nature écrite autrement) : on signale, on ne double pas
        near = max((location_score(b, m) for m in materials), default=0.0)
        if audit.document.get("report_type") != "DTA" and b.sample_id and near < BULLETIN_NEAR_SCORE:
            # Bulletin prioritaire : l'échantillon analysé devient une ligne, avec les valeurs du bulletin
            created.append(_material_from_bulletin(audit.document, b))
            continue
        reason = ("une ligne du tableau lui ressemble sans correspondre exactement" if near >= BULLETIN_NEAR_SCORE
                  else "bulletin sans n° d'échantillon lisible" if not b.sample_id
                  else "bulletin repris dans un DTA (repérage antérieur)")
        audit.add("bulletin_sans_ligne", "critical" if positive else "warning",
                  f"Bulletin d'analyse page {b.page} ({b.label} : {b.status}) non rattaché : {reason}"
                  + (" : matériau amianté à reprendre" if positive else " : vérifier qu'il ne manque pas une ligne"),
                  b.page, b.label)
    if created:
        ctx.db.insert_many("materials", created)
        audit.add("bulletin_sans_ligne", "info",
                  f"{len(created)} matériau(x) absent(s) du tableau créé(s) à partir de leur bulletin d'analyse "
                  f"(pages {', '.join(str(m['source_page']) for m in created)})")
    return set(matches), {b.page for b in bulletins}


# En dessous de ce score, aucune ligne du tableau ne ressemble au bulletin : il manque une ligne
BULLETIN_NEAR_SCORE = 0.75
_LEVEL_PREFIX = re.compile(r"^(rez[-\s]de[-\s]chauss[ée]e|r\+?\d+|\d+(?:er|e|ème)?\s*[ée]tage|sous[-\s]sol|niveau\s*\S+)\s*[-–:]\s*",
                           re.IGNORECASE)


def _material_from_bulletin(document: dict[str, Any], b: Bulletin) -> dict[str, Any]:
    level = _LEVEL_PREFIX.match(b.location or "")
    room = (b.location[level.end():] if level else b.location) or None
    return {
        "building_id": document["building_id"],
        "document_id": document["id"],
        "material": b.nature or "À vérifier / Non précisé",
        "location": b.location or None,
        "room": room,
        "sample_ref": b.sample_id,
        "lab_ref": b.sample_id,
        "fiber_type": b.fiber_type,
        "status": b.status,
        "conclusion_mode": "ANALYSE",
        "justification": f"Matériau repris du bulletin d'analyse page {b.page} (absent du tableau du rapport)",
        "justification_ref": f"Bulletin d'analyse p. {b.page}",
        "dossier_number": document.get("dossier_number"),
        "report_date": document.get("report_date"),
        "report_type": document.get("report_type") or "A_VERIFIER",
        "source_page": b.page,
        "source_excerpt": shorten(f"{b.label} | Résultat : {', '.join(b.results)}", 300),
        "extraction_pass": 3,
        "confidence": 0.9,
        "uncertain_fields": [] if b.location and b.nature else ["room" if not b.location else "material"],
    }


def _check_lab(audit: Audit, ctx: WorkerContext, pages: list[dict[str, Any]], materials: list[dict[str, Any]],
               matched: set[str] | None = None, bulletin_pages: set[int] | None = None) -> int:
    matched = matched or set()
    bulletin_pages = bulletin_pages or set()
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
        if m["id"] in matched or not ref or m["conclusion_mode"] not in ("ANALYSE", "A_VERIFIER"):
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
        if n in bulletin_pages:
            continue  # bulletin lu et recoupé par _check_bulletins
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
    # Un DTA récapitule des repérages antérieurs sans dire, ligne par ligne, comment chaque matériau a été
    # conclu : une seule note pour le document plutôt qu'une alerte par ligne.
    is_dta = audit.document.get("report_type") == "DTA"
    dta_without_mode = 0
    for m in materials:
        mode, status = m["conclusion_mode"], m["status"]
        missing: list[str] = []
        if status == "A_VERIFIER" and not (m.get("justification") or "").startswith("Contradiction"):
            missing.append("statut")  # (une contradiction tableau / bulletin a déjà sa propre alerte)
        if mode == "A_VERIFIER" and is_dta:
            dta_without_mode += 1
        elif mode == "A_VERIFIER":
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
    if dta_without_mode:
        audit.add("metadonnees", "info",
                  f"Le DTA n'indique pas le mode de conclusion (analyse, jugement…) de {dta_without_mode} matériau(x) : "
                  "il figure dans les rapports de repérage d'origine")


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


# Étiquette de pièce écrite sur un croquis vectoriel (« Salle M19 », « Local ATSEM M13 »…)
SKETCH_ROOM_LABEL = re.compile(
    r"^(?:salles?|bureau|local|locaux|sanitaires?|wc|circulation|couloir|hall|cuisine|restaurant|vestiaires?|"
    r"r[ée]serve|placard|chaufferie|atelier|d[ée]gagement|escalier|logement|chambre|pr[ée]au|entr[ée]e|lingerie|"
    r"biblioth[èe]que|dortoir|infirmerie|accueil|office|archives?|garage|cave|grenier|combles?|s[ée]jour|"
    r"buanderie|cellier|toilettes|douches?|laverie|plonge|r[ée]fectoire|cantine|classe|gymnase|tisanerie)\b.{0,40}$",
    re.IGNORECASE,
)
_SKETCH_HEADER = re.compile(r"contrat|rap\.?\s*n|^date\s*:|^page\s*:|m\.cdam|plan\s+de|croquis|localisation|l[ée]gende",
                            re.IGNORECASE)


def _sketch_room_labels(text: str) -> list[str]:
    labels = []
    for line in (text or "").splitlines():
        line = re.sub(r"\s{2,}", " ", line).strip(" .:-")
        if not line or _SKETCH_HEADER.search(line):
            continue
        if SKETCH_ROOM_LABEL.match(line) and plausible_room(line):
            labels.append(line)
    return labels


def _extract_sketches(audit: Audit, ctx: WorkerContext, document: dict[str, Any], pages: list[dict[str, Any]]) -> int:
    candidates = [p for p in pages if p["is_sketch_candidate"]]
    existing = ctx.db.select("sketches", "id, document_id, page_number, storage_path, image_hash",
                             building_id=document["building_id"])
    previous = [s for s in existing if s["document_id"] == document["id"]]
    if not candidates:
        _drop_stale_sketches(ctx, previous, set())
        return 0
    # Croquis déjà connus dans les autres rapports du bâtiment (un même plan est souvent repris)
    known = [s for s in existing if s.get("image_hash") and s["document_id"] != document["id"]]
    pdf = open_pdf(ctx.db.cached_pdf(document))
    rows: list[dict[str, Any]] = []
    uploaded: list[str] = []
    sketch_rooms: list[dict[str, Any]] = []
    try:
        for p in candidates:
            ctx.keepalive()
            n = p["page_number"]
            page = pdf[n - 1]
            fingerprint = image_hash(page)
            twin = next((k for k in known if hash_distance(k["image_hash"], fingerprint) <= SAME_SKETCH_MAX_DISTANCE), None)
            if twin is not None:
                audit.add("croquis_doublon", "info",
                          f"Croquis page {n} identique à un croquis déjà repris (page {twin['page_number']} d'un autre "
                          "rapport du bâtiment) : non repris une seconde fois", n)
                continue
            known.append({"document_id": document["id"], "page_number": n, "image_hash": fingerprint})
            png, width, height = render_png(page, dpi=110)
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
                "image_hash": fingerprint,
            })
            for label in _sketch_room_labels(page.get_text("text") or ""):
                sketch_rooms.append({"name": label, "source_page": n, "source_excerpt": f"Étiquette du croquis page {n}"})
    finally:
        pdf.close()
    try:
        ctx.db.upsert_many("sketches", rows, on_conflict="storage_path")
    except Exception:
        # Bâtiment supprimé pendant le traitement : ne pas laisser d'objets orphelins
        ctx.db.remove("croquis", uploaded)
        raise
    # Une analyse relancée remplace les croquis de l'analyse précédente (pages qui ne sont plus des croquis, doublons)
    _drop_stale_sketches(ctx, previous, {r["storage_path"] for r in rows})
    _rooms_from_sketches(audit, ctx, document, sketch_rooms)
    return len(rows)


def _drop_stale_sketches(ctx: WorkerContext, previous: list[dict[str, Any]], kept_paths: set[str]) -> None:
    stale = [s for s in previous if s["storage_path"] not in kept_paths]
    if not stale:
        return
    ids = [s["id"] for s in stale]
    for i in range(0, len(ids), 100):
        ctx.db.table("sketches").delete().in_("id", ids[i:i + 100]).execute()
    ctx.db.remove("croquis", [s["storage_path"] for s in stale])


SKETCH_ROOMS_MIN = 3  # en dessous, le croquis n'est pas lisible : les pièces des tableaux sont gardées


def _rooms_from_sketches(audit: Audit, ctx: WorkerContext, document: dict[str, Any], labels: list[dict[str, Any]]) -> None:
    """Pièces = noms écrits sur les croquis quand ils sont lisibles (texte du PDF), une seule fois chacune."""
    unique: dict[str, dict[str, Any]] = {}
    for r in labels:
        unique.setdefault(room_key(r["name"]), r)
    if len(unique) < SKETCH_ROOMS_MIN:
        audit.add("pieces_croquis", "info",
                  "Noms de pièces non lisibles sur les croquis (plans scannés) : pièces reprises des tableaux du rapport")
        return
    ctx.db.table("rooms").delete().eq("document_id", document["id"]).execute()
    ctx.db.insert_many("rooms", [
        {"building_id": document["building_id"], "document_id": document["id"], "name": shorten(r["name"], 120),
         "source_page": r["source_page"], "source_excerpt": r["source_excerpt"]}
        for r in unique.values()
    ])
    audit.add("pieces_croquis", "info", f"{len(unique)} pièce(s) reprise(s) des étiquettes des croquis")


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
        "dossier_number, source_page, source_excerpt, uncertain_fields, extraction_pass, created_at",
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
    _dedupe_rooms(ctx, document)
    matched, bulletin_pages = _check_bulletins(audit, ctx, pages, materials)
    completed = _check_lab(audit, ctx, pages, materials, matched, bulletin_pages)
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
    sketches = _extract_sketches(audit, ctx, document, pages)

    db.table("anomalies").delete().eq("document_id", document["id"]).eq("pass_number", 3).execute()
    ctx.log_anomaly(audit.anomalies)
    return {
        "anomalies": len(audit.anomalies),
        "duplicates": duplicates,
        "sketches": sketches,
        "status_completed_from_lab": completed,
        "materials": len(materials),
    }
