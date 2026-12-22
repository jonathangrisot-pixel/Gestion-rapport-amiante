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

from ..bulletins import Bulletin, _tokens, location_score, match_bulletins, parse_bulletins, sample_ids_of
from .heuristics import PROSE
from .inventory import DTA_PAGE, SKIPPED_PAGES_PREFIX
from ..context import WorkerContext
from ..rooms_survey import survey_rooms
from ..zpso import is_zpso_report, zpso_numbers_listed
from ..zpso_lab import _report_key, guess_page, own_lab_rows, prior_pv_page
from ..pdf_utils import SAME_SKETCH_MAX_DISTANCE, hash_distance, image_hash, open_pdf, render_png
from ..text_utils import (
    find_sample_refs,
    SKETCH_KEYWORDS,
    VISITED_PARTS_PATTERN,
    detect_status,
    norm,
    canon_ref,
    norm_ref,
    plausible_room,
    room_key,
    shorten,
    similarity,
    text_contains,
)

log = logging.getLogger(__name__)


# Preuve qu'un matériau est postérieur à 1997 : date de pose / fabrication, facture, PV de réception, photo d'étiquette
_PROOF_1997 = re.compile(
    r"date\s+de\s+(?:pose|fabrication|mise\s+en\s+[œo]e?uvre|livraison|r[ée]ception\s+des\s+travaux)"
    r"|ann[ée]e\s+de\s+(?:pose|fabrication)|fabriqu[ée]e?s?\s+en\s+(?:19|20)\d\d|pos[ée]e?s?\s+en\s+(?:199[89]|20\d\d)"
    r"|\bfacture\b|proc[èe]s[-\s]verbal\s+de\s+r[ée]ception|attestation\s+de\s+(?:pose|fabrication)"
    r"|(?:photo|[ée]tiquette|marquage)[^\n]{0,60}(?:199[89]|20\d\d)",
    re.IGNORECASE,
)


def _post_1997_proof(audit: Audit, ctx: WorkerContext, pages: list[dict[str, Any]], materials: list[dict[str, Any]]) -> None:
    """Pour un matériau « postérieur à 1997 », page du rapport qui le prouve (photo, document, date de pose),
    seulement si elle cite aussi ce matériau. Rien n'est supposé : sans page, la preuve reste « non fournie »."""
    targets = [m for m in materials if m.get("conclusion_mode") == "POSTERIEUR_1997" and m.get("is_active", True)]
    if not targets:
        return
    texts = {p["page_number"]: _page_text(p) for p in pages}
    for m in targets:
        words = {w for w in _tokens(m.get("material")) if len(w) > 3}
        found = None
        for n, text in sorted(texts.items()):
            if n == m.get("source_page") or not _PROOF_1997.search(text):
                continue
            if words and words & _tokens(text):
                found = n
                break
        if found is None:
            audit.add("champ_non_precise", "info",
                      "Matériau déclaré postérieur à 1997 : aucune photo ni document de preuve trouvé dans le rapport",
                      m.get("source_page"), m.get("source_excerpt"), m["id"])
            continue
        ctx.db.table("materials").update({"justification_ref": f"Preuve postérieur 1997 p. {found}"}).eq("id", m["id"]).execute()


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


def _check_pages(audit: Audit, pages: list[dict[str, Any]], materials: list[dict[str, Any]],
                 skipped: set[int] | None = None) -> None:
    """`skipped` : pages dont les lignes ont été volontairement écartées (reprises d'autres rapports, DTA)."""
    skipped = skipped or set()
    dta_doc = audit.document.get("report_type") == "DTA"
    by_page: dict[int, list[dict[str, Any]]] = {}
    for m in materials:
        if m.get("source_page"):
            by_page.setdefault(m["source_page"], []).append(m)
    numbers = {p["page_number"]: p for p in pages}
    # n° déjà recensés ailleurs dans le rapport (récapitulatif, photos, plan) : pas de ligne manquante
    known = {sid for m in materials for sid in sample_ids_of(m)}

    for p in pages:
        n = p["page_number"]
        text = _page_text(p)
        # Les références citées dans une phrase de commentaire ne sont pas des lignes de tableau
        refs = [r for r in find_sample_refs(_without_prose(text)) if canon_ref(r) not in known]
        if p.get("is_sketch_candidate"):
            refs = []  # plan de repérage : les n° y localisent des prélèvements déjà listés
        if n in skipped or dta_doc or DTA_PAGE.search(text[:800]):
            continue  # lignes écartées volontairement, ou DTA (récapitulatif sans matériau propre)
        if (p["has_table"] and not p["is_lab_page"] and not by_page.get(n) and refs
                and not VISITED_PARTS_PATTERN.search(text)):
            audit.add("lignes_non_extraites", "critical",
                      f"Page avec tableau et {len(refs)} référence(s) de prélèvement mais aucune ligne recensée",
                      n, ", ".join(sorted(set(refs))[:15]))
        nxt = numbers.get(n + 1)
        if nxt and p["has_table"] and nxt["has_table"] and n + 1 not in skipped:
            last_rows = sorted(by_page.get(n, []), key=lambda m: m.get("created_at") or "")
            first_next = by_page.get(n + 1, [])
            tail = last_rows[-1] if last_rows else None
            incomplete = tail is not None and (tail["status"] == "A_VERIFIER" or tail["material"].startswith("À vérifier"))
            next_text = _page_text(nxt) or ""
            next_refs = [r for r in find_sample_refs(next_text) if canon_ref(r) not in known]
            if incomplete or (not first_next and next_refs and not nxt.get("is_sketch_candidate")
                              and not VISITED_PARTS_PATTERN.search(next_text)):
                audit.add("tableau_coupe", "warning",
                          f"Tableau continu entre les pages {n} et {n + 1} : vérifier la ligne à cheval",
                          n, (tail or {}).get("source_excerpt") or shorten(text[-300:], 300))


def _skipped_pages(ctx: WorkerContext, document: dict[str, Any]) -> set[int]:
    notes = ctx.db.select("anomalies", "category, excerpt", document_id=document["id"], pass_number=2)
    pages: set[int] = set()
    for a in notes:
        excerpt = a.get("excerpt") or ""
        if a.get("category") in ("reprise_rapport", "reprise_dta") and excerpt.startswith(SKIPPED_PAGES_PREFIX):
            pages.update(int(x) for x in re.findall(r"\d+", excerpt[len(SKIPPED_PAGES_PREFIX):]))
    return pages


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


# « Rapport antérieur X » ou lien déjà posé « Bulletin d'analyse p. N (PV antérieur, rapport X) »
_ORIGIN = re.compile(r"^Rapport ant[ée]rieur\s+(.+)$|\(PV ant[ée]rieur, rapport (.+)\)$")


def _link_zpso_evidence(audit: Audit, ctx: WorkerContext, pages: list[dict[str, Any]],
                        materials: list[dict[str, Any]]) -> None:
    """Rapport par ZPSO : chaque fiche reçoit la page de son bulletin (labo du rapport ou PV antérieur annexé),
    pour ouvrir l'analyse depuis la liste. Le résultat de la fiche n'est pas remplacé par une lecture OCR :
    un désaccord est signalé, à contrôler sur le bulletin."""
    lab = {p["page_number"]: _page_text(p) for p in pages if p.get("is_lab_page")}
    if not lab:
        return
    rows = own_lab_rows(lab)
    # Références à jour : le recoupement des bulletins vient de relier certaines lignes
    fresh = {r["id"]: r.get("justification_ref") for r in ctx.db.select("materials", "id, justification_ref",
                                                                         document_id=audit.document["id"])}
    origins = [_ORIGIN.search(fresh.get(m["id"]) or "") for m in materials]
    per_report: dict[str, int] = {}
    for o in origins:
        if o:
            per_report[o[1] or o[2]] = per_report.get(o[1] or o[2], 0) + 1
    keys = {_report_key(r) for r in per_report}
    # PV antérieurs : toutes les pages après le rapport du labo (une page de garde de PV n'est pas toujours vue
    # comme page laboratoire)
    annex = {p["page_number"]: _page_text(p) for p in pages if p["page_number"] >= min(lab)}
    linked = prior = 0
    missing: list[str] = []
    for m in materials:
        m = {**m, "justification_ref": fresh.get(m["id"], m.get("justification_ref"))}
        # Lien déjà posé : on garde, sauf PV antérieur, recalculé à chaque relecture (règles améliorées)
        if (m.get("justification_ref") or "").startswith("Bulletin") and "(PV antérieur" not in m["justification_ref"] \
                and "(ou page suivante)" not in m["justification_ref"]:
            continue
        ref = (m.get("sample_ref") or "").strip()
        update: dict[str, Any] = {}
        own = re.fullmatch(r"P(\d{2,4})", ref, re.IGNORECASE)
        if own:
            row = rows.get(own.group(1).zfill(3))
            if row is None:
                guess = guess_page(rows, own.group(1).zfill(3), m.get("room"), lab)
                if guess is None:
                    missing.append(ref)
                    continue
                page, sure = guess
                update["justification_ref"] = (f"Bulletin d'analyse p. {page}" if sure
                                               else f"Bulletin d'analyse p. {page} (ou page suivante)")
                ctx.db.table("materials").update(update).eq("id", m["id"]).execute()
                linked += 1
                continue
            update["justification_ref"] = f"Bulletin d'analyse p. {row.page}"
            if row.status and row.status != m["status"]:
                audit.add("contradiction_bulletin", "warning",
                          f"{ref} : la fiche indique {m['status']}, le bulletin page {row.page} (lu par OCR) semble "
                          f"indiquer {row.status} : à contrôler sur le bulletin", m.get("source_page"),
                          m.get("source_excerpt"), m["id"])
            elif row.fiber and m["status"] == "AMIANTE" and not m.get("fiber_type"):
                update["fiber_type"] = row.fiber
            linked += 1
        else:
            origin = _ORIGIN.search(m.get("justification_ref") or "")
            report = (origin[1] or origin[2]) if origin else None
            page = (prior_pv_page(annex, report, ref, keys, per_report.get(report, 0) == 1)
                    if origin and ref else None)
            if page is None:
                continue
            update["justification_ref"] = f"Bulletin d'analyse p. {page} (PV antérieur, rapport {report})"
            prior += 1
        ctx.db.table("materials").update(update).eq("id", m["id"]).execute()
    audit.add("metadonnees", "info",
              f"Bulletins reliés : {linked} prélèvement(s) du rapport, {prior} reprise(s) de PV antérieur"
              + (f" ; sans ligne lisible dans le bulletin : {', '.join(missing[:20])}" if missing else ""))


def _check_zpso(audit: Audit, pages: list[dict[str, Any]], materials: list[dict[str, Any]]) -> None:
    """Rapport par ZPSO : chaque ZPSO de la liste récapitulative doit avoir sa ligne (une par fiche)."""
    listed = zpso_numbers_listed("\n".join(_page_text(p) for p in pages))
    read = {int(m.group(1)) for x in materials if (m := re.match(r"ZPSO #(\d+)", x.get("source_excerpt") or ""))}
    missing = sorted(listed - read)
    if missing:
        audit.add("pages_non_traitees", "critical",
                  f"{len(missing)} ZPSO de la liste sans fiche lue : n° {', '.join(map(str, missing[:40]))}"
                  + (" …" if len(missing) > 40 else "") + " : à reprendre à la main")
    else:
        audit.add("metadonnees", "info", f"Rapport par ZPSO : {len(read)} fiche(s) lue(s), une ligne par ZPSO")


def _survey_rooms(audit: Audit, ctx: WorkerContext, document: dict[str, Any], pages: list[dict[str, Any]]) -> None:
    """Pièces de la liste des locaux visités / non visités du rapport. Une pièce déjà connue (lignes du
    tableau) est seulement marquée ; les autres sont ajoutées. La mention « non visitée » garde son motif."""
    try:
        pdf = open_pdf(ctx.db.cached_pdf(document))
    except Exception:  # noqa: BLE001 - lecture du texte seul
        pdf = None
    try:
        found = survey_rooms(pdf, {p["page_number"]: _page_text(p) for p in pages})
    finally:
        if pdf is not None:
            pdf.close()
    ctx.db.table("rooms").delete().eq("document_id", document["id"]).eq("survey", "liste").execute()
    if not found:
        return
    existing = {room_key(r["name"]): r for r in ctx.db.select("rooms", "id, name", document_id=document["id"])}
    new_rows = []
    for r in found:
        known = existing.get(room_key(r.name))
        if known:
            ctx.db.table("rooms").update({"visited": r.visited, "visit_note": r.note}).eq("id", known["id"]).execute()
            continue
        new_rows.append({"building_id": document["building_id"], "document_id": document["id"], "name": r.name,
                         "level": r.level, "source_page": r.page, "source_excerpt": r.excerpt,
                         "visited": r.visited, "visit_note": r.note, "survey": "liste"})
        existing[room_key(r.name)] = {"id": None, "name": r.name}
    if new_rows:
        ctx.db.insert_many("rooms", new_rows)
    # La liste du rapport fait foi : une pièce lue ailleurs (croquis, tableau) qui porte le code d'une pièce
    # de la liste (« Vestiaire R09 » / « Vestiaires R09 ») est un doublon de celle-ci.
    if len(found) >= 5:
        code = re.compile(r"\b([A-Z]{1,2}\d{2,3})\b")
        listed = {c for r in found for c in code.findall(r.name)}
        for room in ctx.db.select("rooms", "id, name, survey", document_id=document["id"]):
            if room.get("survey") != "liste" and set(code.findall(room["name"] or "")) & listed:
                ctx.db.table("rooms").delete().eq("id", room["id"]).execute()
    not_visited = [r for r in found if not r.visited]
    if not_visited:
        audit.add("locaux_non_visites", "warning",
                  f"{len(not_visited)} local(aux) non visité(s) : "
                  + " ; ".join(f"{shorten(r.name, 60)}" + (f" ({shorten(r.note, 80)})" if r.note else "") for r in not_visited[:10]),
                  not_visited[0].page)


def _check_bulletins(audit: Audit, ctx: WorkerContext, pages: list[dict[str, Any]],
                     materials: list[dict[str, Any]]) -> tuple[set[str], set[int]]:
    """Recoupe chaque ligne avec son bulletin d'analyse. Retourne (lignes rattachées, pages bulletin)."""
    # Un audit rejoué remplace les lignes qu'il avait créées depuis les bulletins
    ctx.db.table("materials").delete().eq("document_id", audit.document["id"]).eq("extraction_pass", 3).execute()
    materials = [m for m in materials if m.get("extraction_pass") != 3]
    ocr_pages = {p["page_number"] for p in pages if p.get("text_source") == "ocr"}
    parsed: list[Bulletin] = []
    for p in sorted(pages, key=lambda p: (p["page_number"] in ocr_pages, p["page_number"])):
        parsed.extend(parse_bulletins(p["page_number"], _page_text(p)))
    # Bulletin présent deux fois (copie scannée + version texte) : une seule fois, la version texte d'abord
    bulletins: list[Bulletin] = []
    seen_results: set[tuple[str, str]] = set()
    for b in parsed:
        if b.sample_id and (norm_ref(b.sample_id), b.status) in seen_results:
            continue
        if b.sample_id:
            seen_results.add((norm_ref(b.sample_id), b.status))
        bulletins.append(b)
    bulletin_pages = {b.page for b in parsed}
    if not bulletins:
        return set(), set()
    candidates = [m for m in materials if m["conclusion_mode"] in ("ANALYSE", "A_VERIFIER")]
    matches = match_bulletins(bulletins, candidates)
    # Bulletin resté seul et ligne non numérotée de la même pièce (nature écrite autrement) : on les relie
    taken = {b.key for b, _ in matches.values()}
    for b in bulletins:
        if b.key in taken or not b.sample_id:
            continue
        near = sorted(((location_score(b, m), m) for m in candidates
                       if m["id"] not in matches and not sample_ids_of(m)), key=lambda sm: sm[0], reverse=True)
        if near and near[0][0] >= BULLETIN_NEAR_SCORE and (len(near) == 1 or near[0][0] - near[1][0] >= 0.15):
            matches[near[0][1]["id"]] = (b, "localisation")
            taken.add(b.key)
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
        else:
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
                      f"statut du bulletin retenu (rattaché par {how_txt})", m.get("source_page"),
                      f"{m.get('source_excerpt') or ''} | {b.label}", material_id)
        ctx.db.table("materials").update(update).eq("id", material_id).execute()

    matched_keys = {b.key for b, _ in matches.values()}
    created: list[dict[str, Any]] = []
    zpso = is_zpso_report([_page_text(p) for p in pages])
    page_texts = {p["page_number"]: _page_text(p) for p in pages}
    annexed: list[Bulletin] = []
    for b in bulletins:
        if b.key in matched_keys:
            continue
        if zpso or _older_bulletin(page_texts.get(b.page, ""), audit.document.get("report_date")):
            # PV d'un rapport antérieur joint en annexe (résultat repris, déjà dans le rapport d'origine) ou
            # rapport par ZPSO, dont chaque fiche cite déjà son échantillon : jamais une ligne de plus.
            annexed.append(b)
            continue
        positive = b.status == "AMIANTE"
        # Une ligne libre de la même pièce existe (nature écrite autrement) : on signale, on ne double pas.
        # Les lignes déjà rattachées à un autre bulletin ne comptent pas (deux échantillons d'une même pièce).
        near = max((location_score(b, m) for m in materials if m["id"] not in matches), default=0.0)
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
    if annexed:
        audit.add("bulletin_annexe", "info",
                  f"{len(annexed)} bulletin(s) d'analyse non rattaché(s) à une ligne de ce rapport (PV de rapports "
                  f"antérieurs joints en annexe) : aucune ligne créée (pages {_ranges(sorted({b.page for b in annexed}))})",
                  annexed[0].page)
    if created:
        ctx.db.insert_many("materials", created)
        audit.add("bulletin_sans_ligne", "info",
                  f"{len(created)} matériau(x) absent(s) du tableau créé(s) à partir de leur bulletin d'analyse "
                  f"(pages {', '.join(str(m['source_page']) for m in created)})")
    return set(matches), bulletin_pages


_DATE = re.compile(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b")


def _older_bulletin(text: str, report_date: str | None) -> bool:
    """Bulletin daté (édition, réception) de plus d'un an avant le rapport : PV d'un repérage antérieur."""
    if not report_date:
        return False
    try:
        report = date.fromisoformat(str(report_date)[:10])
    except ValueError:
        return False
    dates = []
    for d, m, y in _DATE.findall(text or ""):
        try:
            dates.append(date(int(y), int(m), int(d)))
        except ValueError:
            continue
    return bool(dates) and (report - max(dates)).days > 365


SAME_SAMPLE_MARK = "Même prélèvement que"
_PLACE_STOP = {"rez", "de", "chaussee", "ecole", "batiment", "le", "la", "les", "du", "des", "et"}


def _place_words(m: dict[str, Any]) -> set[str]:
    words = set(room_key(" ".join(str(m.get(k) or "") for k in ("room", "location"))).split())
    return {w for w in words if w not in _PLACE_STOP and len(w) > 1}


def _same_place(a: dict[str, Any], b: dict[str, Any]) -> bool:
    wa, wb = _place_words(a), _place_words(b)
    return bool(wa and wb) and len(wa & wb) / min(len(wa), len(wb)) >= 0.5


def _same_material(a: dict[str, Any], b: dict[str, Any]) -> bool:
    wa, wb = _tokens(a.get("material")), _tokens(b.get("material"))
    return bool(wa and wb) and len(wa & wb) / min(len(wa), len(wb)) >= 0.5


def _single_sample(m: dict[str, Any]) -> str | None:
    ids = sample_ids_of(m)
    return next(iter(ids)) if len(ids) == 1 else None


def _content_key(r: dict[str, Any]) -> frozenset[str]:
    return frozenset(_tokens(" ".join(str(r.get(k) or "") for k in ("material", "room", "location"))))


def _merge_within_document(ctx: WorkerContext, document: dict[str, Any], rows: list[dict[str, Any]]) -> int:
    """Doublons d'un même rapport : tableau de conclusion repris dans la liste détaillée (même matériau, même
    pièce, même résultat), et fiche d'identification d'un échantillon dont la ligne cite plusieurs n° (« P3, P5 »).
    La ligne gardée est celle qui porte les n° de prélèvement, sinon la première."""
    doc_rows = sorted((r for r in rows if r["document_id"] == document["id"] and r["is_active"]),
                      key=lambda r: (r.get("source_page") or 0, r.get("created_at") or ""))
    merged = 0

    def absorb(keeper: dict[str, Any], other: dict[str, Any], why: str) -> None:
        nonlocal merged
        note = (f"{SAME_SAMPLE_MARK} la ligne page {keeper.get('source_page')} "
                f"({keeper.get('room') or keeper.get('location') or 'pièce non précisée'}) : {why}")
        ctx.db.table("materials").update({"is_active": False, "merged_into": keeper["id"], "justification": note}) \
            .eq("id", other["id"]).execute()
        other["is_active"] = False
        other["justification"] = note
        merged += 1

    for i, r in enumerate(doc_rows):
        key = _content_key(r)
        if not r["is_active"] or not key:
            continue
        for o in doc_rows[i + 1:]:
            if not o["is_active"] or o["status"] != r["status"] or _content_key(o) != key:
                continue
            a, b = sample_ids_of(r), sample_ids_of(o)
            if a and b and a != b:
                continue
            keeper, other = (o, r) if b and not a else (r, o)
            absorb(keeper, other, "même matériau, même pièce et même résultat, recensé deux fois dans le rapport")
            if keeper is o:
                break
    for m in doc_rows:
        ids = sample_ids_of(m)
        if len(ids) < 2 or not m["is_active"]:
            continue
        for o in doc_rows:
            if o is not m and o["is_active"] and o["status"] == m["status"] and _single_sample(o) in ids:
                absorb(m, o, f"échantillon {_single_sample(o)} déjà cité par cette ligne")
    return merged


def _merge_same_sample(audit: Audit, ctx: WorkerContext, document: dict[str, Any]) -> None:
    """Un prélèvement = un matériau. Les lignes qui reprennent le résultat d'un même échantillon (« idem »,
    « dito », même n°) sont regroupées sous la ligne du prélèvement ; une ligne recopiée dans un autre rapport
    du bâtiment est regroupée sous celle du rapport qui contient le bulletin. Rien n'est supprimé : les lignes
    regroupées restent consultables (« afficher les écartés »)."""
    rows = ctx.db.select(
        "materials",
        "id, document_id, room, location, material, sample_ref, lab_ref, status, justification, justification_ref, "
        "source_page, report_date, dossier_number, is_active, merged_into, created_at, uncertain_fields, source_excerpt",
        building_id=document["building_id"],
    )
    rows = [r for r in rows if r["is_active"] or (r.get("justification") or "").startswith(SAME_SAMPLE_MARK)]
    merged_here = _merge_within_document(ctx, document, rows)
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in rows:
        sid = _single_sample(r)
        if not sid:
            continue
        if r["document_id"] == document["id"]:
            groups.setdefault((document["id"], sid), []).append(r)
    # Entre rapports : n° à préfixe (« B1 », « F3 », « W1 ») seulement, un n° nu (« 12 ») se répète d'un rapport à l'autre
    cross: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        sid = _single_sample(r)
        if sid and re.match(r"^[A-Z]{1,3}\d", sid, re.IGNORECASE):
            cross.setdefault(sid, []).append(r)

    def confirmed(r: dict[str, Any]) -> bool:
        return (r.get("justification_ref") or "").startswith("Bulletin")

    def merge(keeper: dict[str, Any], others: list[dict[str, Any]], where: str) -> None:
        for o in others:
            if o["id"] == keeper["id"]:
                continue
            note = (f"{SAME_SAMPLE_MARK} la ligne page {keeper.get('source_page')} "
                    f"({keeper.get('room') or keeper.get('location') or 'pièce non précisée'}) {where}")
            ctx.db.table("materials").update({"is_active": False, "merged_into": keeper["id"], "justification": note}) \
                .eq("id", o["id"]).execute()
            o["is_active"] = False

    for (_, sid), members in groups.items():
        live = [r for r in members if not (r.get("justification") or "").startswith(SAME_SAMPLE_MARK) or r["is_active"]]
        statuses = {r["status"] for r in members}
        if len(statuses) == 2 and "A_VERIFIER" in statuses:
            # Même n° sans résultat ailleurs dans le rapport (récapitulatif des prélèvements) : rejoint la ligne conclue,
            # sauf si le doute vient d'une contradiction (champ « status » incertain)
            if not any(r["status"] == "A_VERIFIER" and re.search(r"annotation|positif|n[ée]gatif|pr[ée]sence|absence|amiant",
                                                                  r.get("source_excerpt") or "", re.IGNORECASE)
                       for r in members):
                members = sorted(members, key=lambda r: r["status"] == "A_VERIFIER")
                statuses = {members[0]["status"]}
                members = [m for m in members if m["status"] == members[0]["status"]] + \
                          [m for m in members if m["status"] == "A_VERIFIER"]
                keeper = members[0]
                merge(keeper, members, f"(échantillon {sid}, résultat donné par cette ligne) : regroupée")
                merged_here += len(members) - 1
                continue
        if len(members) < 2 or len(statuses) != 1:
            continue
        # Ligne du prélèvement : rattachée au bulletin par son n° ou sa pièce, sinon la première du tableau
        keeper = sorted(members, key=lambda r: (
            "renvoi" in (r.get("justification") or ""),
            (r.get("justification") or "").startswith(SAME_SAMPLE_MARK),
            r.get("source_page") or 0, r.get("created_at") or ""))[0]
        if not live:
            continue
        merge(keeper, members, f"(échantillon {sid}) : regroupée")
        merged_here += len(members) - 1
    for sid, members in cross.items():
        docs = {r["document_id"] for r in members}
        if len(docs) < 2 or document["id"] not in docs or len({r["status"] for r in members}) != 1:
            continue
        originals = [r for r in members if confirmed(r)]
        if not originals:
            # Aucun bulletin lisible : la ligne du rapport le plus ancien est l'originale, si c'est bien la même pièce
            first = sorted(members, key=lambda r: (str(r.get("report_date") or "9999"), r.get("created_at") or ""))[0]
            if all(_same_place(first, r) for r in members):
                originals = [first]
            else:
                continue
        keeper = sorted(originals, key=lambda r: (str(r.get("report_date") or "9999"), r.get("created_at") or ""))[0]
        copies = [r for r in members if r["document_id"] != keeper["document_id"]
                  and (not confirmed(r) or norm_ref(r.get("dossier_number")) == norm_ref(keeper.get("dossier_number")))
                  # même n° ne suffit pas (« P1 » se répète d'un rapport à l'autre) : même pièce et même matériau
                  and _same_place(keeper, r) and _same_material(keeper, r)]
        if copies:
            merge(keeper, copies, f"d'un autre rapport du bâtiment (échantillon {sid}, bulletin dans le rapport "
                                  f"du {keeper.get('report_date') or 'date non précisée'}) : regroupée")
            if any(c["document_id"] == document["id"] for c in copies):
                audit.add("reprise_rapport", "info",
                          f"Échantillon {sid} déjà recensé dans un autre rapport du bâtiment (avec son bulletin) : "
                          "ligne regroupée sous l'originale")
    if merged_here:
        audit.add("prelevement_regroupe", "info",
                  f"{merged_here} ligne(s) reprenant le résultat d'un échantillon déjà listé (« idem », « dito », même n°) "
                  "regroupée(s) sous la ligne du prélèvement : un prélèvement = un matériau")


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


def _ref_in_lab_text(text: str, ref: str) -> bool:
    """Le n° de prélèvement (ou chacun des n° « P3, P5 ») figure dans la page du laboratoire, écrit tel quel ou
    complété de zéros (« P0003 »), en tolérant la lecture OCR du zéro en « O »."""
    parts = [p for p in re.split(r"[,;\s]+", ref or "") if p]
    if not parts:
        return False
    for part in parts:
        m = re.fullmatch(r"([A-Za-z]{1,3})-?0*(\d{1,4}[A-Za-z]?)", part)
        if m is None:
            if not text_contains(text, part):
                return False
            continue
        pattern = rf"(?<![A-Za-z0-9]){re.escape(m.group(1))}\s?[-_]?[0OoDQ]*{re.escape(m.group(2))}(?![0-9])"
        # « Référence échantillon : 002EW093509_003 » : n° de dossier suivi du rang de l'échantillon
        suffix = rf"[0-9A-Z]{{6,}}_0*{re.escape(m.group(2))}(?![0-9])"
        if not re.search(pattern, text, re.IGNORECASE) and not re.search(suffix, text, re.IGNORECASE):
            return False
    return True


def _check_lab(audit: Audit, ctx: WorkerContext, pages: list[dict[str, Any]], materials: list[dict[str, Any]],
               matched: set[str] | None = None, bulletin_pages: set[int] | None = None,
               zpso: bool = False) -> int:
    matched = matched or set()
    bulletin_pages = bulletin_pages or set()
    lab_pages = [p for p in pages if p["is_lab_page"] and not DTA_PAGE.search(_page_text(p)[:800])]
    if not lab_pages or audit.document.get("report_type") == "DTA":
        return 0
    lab_text = {p["page_number"]: _page_text(p) for p in lab_pages}
    ocr_pages = {p["page_number"] for p in lab_pages if p.get("text_source") == "ocr"}
    # n° de prélèvement et n° d'analyse (« 12 » ou « 12, 13 », « P3, P5 ») ; « P0003 » = « P3 »
    known = {sid for m in materials for sid in sample_ids_of(m)}
    completed = 0

    for m in materials:
        ref = m.get("sample_ref")
        if m["id"] in matched or not ref or m["conclusion_mode"] not in ("ANALYSE", "A_VERIFIER"):
            continue
        hits = [(n, t) for n, t in lab_text.items() if _ref_in_lab_text(t, ref)]
        if not hits and len(norm_ref(ref)) >= 2:
            # Pages du laboratoire lues par OCR seulement et résultat déjà donné par le rapport : n° mal lu probable
            ocr_only = bool(ocr_pages) and m["status"] != "A_VERIFIER"
            audit.add("analyse_introuvable", "info" if ocr_only else "warning",
                      f"Prélèvement « {ref} » sans résultat retrouvé dans les pages laboratoire du rapport"
                      + (" (pages scannées lues par OCR : n° probablement mal lu)" if ocr_only else ""),
                      m.get("source_page"), m.get("source_excerpt"), m["id"])
            continue
        if m["status"] == "A_VERIFIER" and hits:
            for n, t in hits:
                for line in t.splitlines():
                    if _ref_in_lab_text(line, ref):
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
        if zpso:
            break  # rapport par ZPSO : chaque fiche cite son échantillon, les PV annexés sont d'anciens rapports
        if n in bulletin_pages:
            continue  # bulletin lu et recoupé par _check_bulletins
        # Seules les lignes de résultat comptent (pas les références de normes ou de décrets)
        result_lines = "\n".join(l for l in t.splitlines() if RESULT_LINE.search(l))
        for ref in sorted(set(find_sample_refs(result_lines))):
            if re.search(rf"(?:ISO|NF\s*X?|EN)\s*{re.escape(ref)}", t, re.IGNORECASE):
                continue  # référence de norme (« NF ISO 22262-1 »), pas un échantillon
            if canon_ref(ref) not in known and len(norm_ref(ref)) >= 2:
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
        if mode in ("JUGEMENT_PERSONNEL", "DOCUMENT_TECHNIQUE", "POSTERIEUR_1997") and not (m.get("justification") or m.get("justification_ref")):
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


# Repérage avant travaux / démolition : « amianté » doit reposer sur un prélèvement analysé.
# (Dans un DTA, le jugement de l'opérateur suffit.) Le statut écrit par le diagnostiqueur est gardé.
NO_SAMPLE_FLAG = "amiante_sans_prelevement"


def _check_no_sample_before_works(audit: Audit, ctx: WorkerContext, document: dict[str, Any]) -> None:
    report_type = (ctx.db.get_document(document["id"]) or document).get("report_type")
    if report_type not in ("RAT", "RAD"):
        return
    rows = ctx.db.select(
        "materials", "id, status, conclusion_mode, uncertain_fields, justification, source_page, source_excerpt",
        document_id=document["id"], is_active=True,
    )
    for m in rows:
        if m["status"] != "AMIANTE" or m["conclusion_mode"] not in ("JUGEMENT_PERSONNEL", "DOCUMENT_TECHNIQUE"):
            continue
        uncertain = list(m.get("uncertain_fields") or [])
        if NO_SAMPLE_FLAG not in uncertain:
            uncertain.append(NO_SAMPLE_FLAG)
            ctx.db.table("materials").update({"uncertain_fields": uncertain}).eq("id", m["id"]).execute()
        how = (m.get("justification") or "").strip()
        audit.add("conclusion_non_conforme", "warning",
                  "Avant travaux : matériau déclaré amianté sans prélèvement"
                  + (f" (« {shorten(how, 80)} »)" if how else "")
                  + ". En repérage avant travaux, la présence d'amiante doit être confirmée par analyse : à contrôler",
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
                          f"Croquis page {n} identique à un croquis déjà repris (page {twin['page_number']} "
                          + ("de ce rapport" if twin["document_id"] == document["id"] else "d'un autre rapport du bâtiment")
                          + ") : non repris une seconde fois", n)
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
        "dossier_number, source_page, source_excerpt, uncertain_fields, extraction_pass, fiber_type, created_at",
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
    zpso = is_zpso_report([_page_text(p) for p in pages])
    if zpso:
        _check_zpso(audit, pages, materials)
    else:
        _check_pages(audit, pages, materials, _skipped_pages(ctx, document))
    _check_refs(audit, materials)
    _dedupe_rooms(ctx, document)
    matched, bulletin_pages = _check_bulletins(audit, ctx, pages, materials)
    if zpso:
        _link_zpso_evidence(audit, ctx, pages, materials)
    completed = _check_lab(audit, ctx, pages, materials, matched, bulletin_pages, zpso)
    _merge_same_sample(audit, ctx, document)
    _post_1997_proof(audit, ctx, pages, materials)
    materials = db.select(
        "materials",
        "id, material, room, location, sample_ref, lab_ref, status, conclusion_mode, justification, justification_ref, "
        "dossier_number, source_page, source_excerpt, uncertain_fields, created_at",
        document_id=document["id"], is_active=True,
    )
    _check_required(audit, materials)
    _check_no_sample_before_works(audit, ctx, document)
    ctx.keepalive()
    _check_chronology(audit, ctx)
    duplicates = _find_duplicates(ctx, document)
    sketches = _extract_sketches(audit, ctx, document, pages)
    # Après les croquis : leurs étiquettes remplacent les pièces du rapport, la liste des locaux s'y ajoute
    _survey_rooms(audit, ctx, document, pages)

    db.table("anomalies").delete().eq("document_id", document["id"]).eq("pass_number", 3).execute()
    ctx.log_anomaly(audit.anomalies)
    return {
        "anomalies": len(audit.anomalies),
        "duplicates": duplicates,
        "sketches": sketches,
        "status_completed_from_lab": completed,
        "materials": len(materials),
    }
