"""Appels Claude optionnels : transcription vision des pages scannées et recensement structuré.

Règles anti-hallucination (appliquées dans le prompt ET vérifiées ensuite en Python,
voir handlers/inventory.py) : aucune valeur hors du texte source, extrait obligatoire,
null + champ incertain quand l'information est absente.
"""
from __future__ import annotations

import base64
import json
import logging
from typing import Any

import anthropic

from .config import Settings

log = logging.getLogger(__name__)

_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class LlmUnavailable(Exception):
    """Claude a refusé ou n'a pas pu répondre : le worker bascule sur l'extraction par règles."""


def _nullable(schema: dict[str, Any]) -> dict[str, Any]:
    return {"anyOf": [schema, {"type": "null"}]}


STR = {"type": "string"}
NSTR = _nullable(STR)
NINT = _nullable({"type": "integer"})

INVENTORY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["materials", "rooms", "metadata", "notes"],
    "properties": {
        "materials": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "material", "material_type", "location", "room", "sample_ref", "lab_ref", "status",
                    "conclusion_mode", "justification", "justification_ref", "dossier_number",
                    "source_page", "source_excerpt", "uncertain_fields",
                ],
                "properties": {
                    "material": NSTR,
                    "material_type": NSTR,
                    "location": NSTR,
                    "room": NSTR,
                    "sample_ref": NSTR,
                    "lab_ref": NSTR,
                    "status": {"type": "string", "enum": ["AMIANTE", "NON_AMIANTE", "A_VERIFIER"]},
                    "conclusion_mode": {
                        "type": "string",
                        "enum": ["ANALYSE", "JUGEMENT_PERSONNEL", "DOCUMENT_TECHNIQUE", "POSTERIEUR_1997", "A_VERIFIER"],
                    },
                    "justification": NSTR,
                    "justification_ref": NSTR,
                    "dossier_number": NSTR,
                    "source_page": {"type": "integer"},
                    "source_excerpt": STR,
                    "uncertain_fields": {"type": "array", "items": STR},
                },
            },
        },
        "rooms": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "level", "marker", "source_page", "source_excerpt"],
                "properties": {
                    "name": STR,
                    "level": NSTR,
                    "marker": NSTR,
                    "source_page": {"type": "integer"},
                    "source_excerpt": STR,
                },
            },
        },
        "metadata": {
            "type": "object",
            "additionalProperties": False,
            "required": ["report_type", "dossier_number", "report_date_raw", "page", "excerpt"],
            "properties": {
                "report_type": {"anyOf": [{"type": "string", "enum": ["DTA", "RAT", "RAD", "AUTRE"]}, {"type": "null"}]},
                "dossier_number": NSTR,
                "report_date_raw": NSTR,
                "page": NINT,
                "excerpt": NSTR,
            },
        },
        "notes": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["page", "category", "reason", "excerpt"],
                "properties": {
                    "page": {"type": "integer"},
                    "category": {
                        "type": "string",
                        "enum": ["tableau_coupe", "numero_tronque", "champ_non_precise", "contradiction", "page_illisible"],
                    },
                    "reason": STR,
                    "excerpt": STR,
                },
            },
        },
    },
}

INVENTORY_SYSTEM = """Tu es un assistant de reprise d'historique de diagnostics amiante français (DTA, repérage avant travaux RAT, repérage avant démolition RAD).
On te donne le texte de quelques pages consécutives d'UN rapport. Tu dois recenser de façon EXHAUSTIVE chaque matériau/produit repéré ou sondé, qu'il soit amianté ou non :
- les prélèvements analysés (positifs ET négatifs) : conclusion_mode = ANALYSE, avec le n° de prélèvement (sample_ref) et le n° d'analyse/laboratoire (lab_ref) s'ils sont écrits ;
- les conclusions hors analyse : JUGEMENT_PERSONNEL (jugement de l'opérateur, « sur décision de l'opérateur », « matériau présumé ») ou DOCUMENT_TECHNIQUE (fiche/notice/document technique, marquage) ou POSTERIEUR_1997 (matériau déclaré postérieur à 1997 / non susceptible de contenir de l'amiante) avec la justification telle qu'écrite ;
- tout cas ambigu : status et/ou conclusion_mode = A_VERIFIER.

RÈGLES ABSOLUES (anti-hallucination) :
1. N'invente JAMAIS une valeur : n° de dossier, date, n° de prélèvement, n° labo, statut, justification, pièce. Si l'information n'est pas écrite dans les pages fournies, mets null et ajoute le nom du champ dans uncertain_fields.
2. Recopie les références exactement comme écrites (pas de normalisation, pas de complétion d'un numéro tronqué : signale-le dans notes avec category numero_tronque).
3. source_page = numéro de la page où figure la ligne ; source_excerpt = extrait LITTÉRAL (copié mot pour mot, 300 caractères max) qui justifie la ligne.
4. Une ligne de tableau = un matériau. Ne fusionne pas deux lignes, même si elles se ressemblent : les doublons sont traités plus tard par l'utilisateur.
5. Les pages marquées CONTEXTE servent uniquement à comprendre un tableau coupé : n'extrais pas leurs lignes, sauf la suite d'une ligne commencée dans les pages à traiter. Si un tableau semble coupé entre deux pages, ajoute une note tableau_coupe.
6. rooms : liste des pièces/locaux/zones cités avec leur niveau et repère s'ils sont écrits.
7. metadata : type de rapport, n° de dossier et date du rapport UNIQUEMENT s'ils apparaissent explicitement dans ces pages (sinon null), avec la page et l'extrait.
8. status AMIANTE seulement si le texte dit présence d'amiante / matériau amianté / type de fibre détecté ; NON_AMIANTE seulement si le texte dit absence / non détecté / non amianté. Sinon A_VERIFIER."""

VISION_SYSTEM = """Tu transcris fidèlement une page scannée d'un rapport de diagnostic amiante (texte, tableaux, résultats de laboratoire).
Règles : recopie exactement ce qui est lisible, tableaux en Markdown (une ligne de tableau par ligne), sans rien corriger, compléter ni résumer.
Écris [illisible] à la place de tout passage que tu ne peux pas lire avec certitude. N'ajoute aucun commentaire."""


class ClaudeClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.client = anthropic.Anthropic(api_key=settings.anthropic_api_key, max_retries=3, timeout=600)

    def _create(self, **kwargs: Any) -> Any:
        try:
            response = self.client.beta.messages.create(
                model=self.settings.claude_model,
                betas=[_FALLBACK_BETA],
                fallbacks="default",
                **kwargs,
            )
        except anthropic.BadRequestError as exc:
            raise LlmUnavailable(f"Requête refusée par l'API : {exc.message}") from exc
        except anthropic.AuthenticationError as exc:
            raise LlmUnavailable("Clé ANTHROPIC_API_KEY invalide") from exc
        # RateLimitError / 5xx / coupure réseau : remontées telles quelles, la tâche est réessayée (backoff SQL)
        if response.stop_reason == "refusal":
            raise LlmUnavailable("Claude a décliné la requête")
        if response.stop_reason == "max_tokens":
            raise LlmUnavailable("Réponse tronquée (max_tokens) : lot trop volumineux")
        return response

    def transcribe_page(self, png: bytes) -> str:
        response = self._create(
            max_tokens=16000,
            output_config={"effort": "medium"},
            system=VISION_SYSTEM,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": "image/png",
                                "data": base64.standard_b64encode(png).decode("ascii"),
                            },
                        },
                        {"type": "text", "text": "Transcris cette page."},
                    ],
                }
            ],
        )
        return "".join(b.text for b in response.content if b.type == "text").strip()

    def extract_inventory(
        self,
        pages: list[tuple[int, str]],
        context_pages: list[tuple[int, str]],
        document_info: str,
    ) -> dict[str, Any]:
        parts = [f"Informations connues sur le rapport : {document_info}", ""]
        for number, text in pages:
            parts.append(f"=== PAGE {number} (À TRAITER) ===\n{text or '[page sans texte]'}")
        for number, text in context_pages:
            parts.append(f"=== PAGE {number} (CONTEXTE UNIQUEMENT) ===\n{text or '[page sans texte]'}")
        response = self._create(
            max_tokens=32000,
            output_config={
                "effort": self.settings.claude_effort,
                "format": {"type": "json_schema", "schema": INVENTORY_SCHEMA},
            },
            system=INVENTORY_SYSTEM,
            messages=[{"role": "user", "content": "\n\n".join(parts)}],
        )
        text = next((b.text for b in response.content if b.type == "text"), "")
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise LlmUnavailable(f"Réponse JSON invalide : {exc}") from exc
