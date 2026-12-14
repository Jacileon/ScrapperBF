#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backend/avis_validator.py
=========================
Validateur et assainisseur post-extraction pour les avis (``annonces_avis`` & ``detail_lots``).
Contrôle les invariants définis dans ``.agent/rules/extraction_avis_max.md`` sans effectuer
d'extraction regex de champs métier.

Usage CLI (lecture seule sur la base locale) :
    python -m backend.avis_validator --audit-recent 30
"""

from __future__ import annotations

import argparse
import copy
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

_DECREE_MARKERS = (
    "2024-1748",
    "PRES/PM/MEF",
    "PRES/PM/MINEFID",
    "2017-0049",
    "2017-0050",
    "2008-173",
)

# Faux numéros de téléphone issus d'années ou références (ex. Tél: 2024-1748, Tél: 2026-0236, Tél: 2027-0000)
_FAKE_TEL_RE = re.compile(
    r"(?:T[ée]l\s*[:\.]?\s*)?(?:20[2-3]\d[-\s]\d{4})\b",
    re.IGNORECASE,
)

# Vérification de mention explicite de budget dans texte_integral (sans extraction de montant)
_BUDGET_TEXT_HINT_RE = re.compile(
    r"(?:montant\s+pr[ée]visionnel|budget\s+pr[ée]visionnel|enveloppe\s+pr[ée]visionnelle)"
    r".{0,180}?(?:fcfa|francs\s+cfa|htva|ttc)",
    re.IGNORECASE | re.DOTALL,
)

# Débordement d'un communiqué dans le corps d'un avis multi-pages
_COMMUNIQUE_SPILL_RE = re.compile(
    r"(?:^|\n)\s*(?:COMMUNIQU[ÉE]\b|AVIS\s+DE\s+VISITE\s+DE\s+SITE\b|RECTIFICATIF\b)"
    r"|a\s+l[’']honneur\s+de\s+porter\s+[àa]\s+la\s+connaissance\s+des\s+soumissionnaires",
    re.IGNORECASE,
)

_LOT_MENTION_RE = re.compile(r"\b(?:lot\s*(?:n[°*o]?\s*)?1|lot\s+unique)\b", re.IGNORECASE)
_CANONICAL_ID_RE = re.compile(r"^Quotidien_N\d+.*_avis_\d+", re.IGNORECASE)
_LIEU_DEPOT_HINT_RE = re.compile(
    r"(?:offres\s+devront\s+(?:être|etre)\s+(?:remises|soumises|déposées)|devront\s+parvenir\s+ou\s+(?:être|etre)\s+remises|déposées\s+sous\s+plis\s+fermés)",
    re.IGNORECASE,
)
_OUVERTURE_HINT_RE = re.compile(r"ouverture\s+des\s+(?:plis|offres)", re.IGNORECASE)
_DELAI_EXEC_HINT_RE = re.compile(r"d[ée]lai\s+d[’'](?:ex[ée]cution|livraison)", re.IGNORECASE)
_PURE_COMMUNIQUE_RE = re.compile(
    r"(?:^|\b)(?:avis\s+de\s+visite\s+de\s+site|avis\s+d[’']annulation|annulation\s+de\s+l[’']avis|"
    r"report\s+de\s+(?:la\s+)?date|communiqu[ée]\s+(?:portant|relatif|de\s+report|d[’']annulation))",
    re.IGNORECASE,
)


def _strip_yaml_frontmatter(text: str) -> str:
    """Retire l'en-tête YAML éventuel pour mesurer le contenu utile de l'avis."""
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            return parts[2].strip()
    return text.strip()


def _sanitize_contacts(raw_contacts: Optional[str], errors: List[str], warnings: List[str]) -> Optional[str]:
    """Détecte et retire les faux numéros de téléphone de type année/décret (2024-1748, etc.)."""
    if not raw_contacts:
        return raw_contacts
    text = str(raw_contacts).strip()
    if not _FAKE_TEL_RE.search(text):
        return text

    errors.append("contacts_renseignements contient un faux numéro type année/décret (ex. 2024-1748)")
    cleaned = _FAKE_TEL_RE.sub("", text)
    cleaned = re.sub(r"\s*,\s*,+", ", ", cleaned)
    cleaned = re.sub(r"^\s*[,;·\-]+\s*|\s*[,;·\-]+\s*$", "", cleaned).strip()
    if not cleaned:
        warnings.append("contacts_renseignements vidé après retrait du faux téléphone")
        return None
    return cleaned


def _validate_reference(
    ref: Optional[str],
    errors: List[str],
    warnings: List[str],
    *,
    is_ami_or_bdd: bool = False,
) -> None:
    """Vérifie la validité et la complétude de reference_dossier."""
    val = (ref or "").strip()
    if not val or val.upper() in {"N/A", "N.C.", "NC", "NONE", "NULL"}:
        if is_ami_or_bdd:
            warnings.append("reference_dossier absente (AMI / base de données sans numéro explicite)")
        else:
            errors.append("reference_dossier manquante ou N/A")
        return

    up = val.upper()
    if any(marker in up for marker in _DECREE_MARKERS):
        errors.append(f"reference_dossier polluée par une référence de décret ({val})")

    if val.endswith("/"):
        errors.append(f"reference_dossier tronquée se terminant par '/' ({val})")
    elif "/" not in val and len(val) <= 12:
        warnings.append(f"reference_dossier possiblement incomplète sans sigle ({val})")


def _validate_amounts(avis: Dict[str, Any], lots: Optional[List[Dict[str, Any]]], errors: List[str], warnings: List[str]) -> None:
    """Vérifie les montants (budget, garantie, coût DAO) et leur cohérence."""
    budget = avis.get("budget_previsionnel_fcfa")
    garantie = avis.get("garantie_soumission_fcfa")
    dao = avis.get("cout_acquisition_dossier_fcfa")
    body = _strip_yaml_frontmatter(str(avis.get("texte_integral") or ""))

    lots_with_budget = [l for l in (lots or []) if (l.get("montant_fcfa") or 0) > 0]
    has_budget = (budget is not None and float(budget) > 0) or bool(lots_with_budget)

    if not has_budget and body and _BUDGET_TEXT_HINT_RE.search(body):
        errors.append("budget_previsionnel_fcfa manquant alors que le texte mentionne un montant prévisionnel")

    if budget is not None and float(budget) > 0:
        if garantie is not None and float(garantie) > float(budget):
            errors.append(
                f"garantie_soumission_fcfa ({garantie}) supérieure au budget_previsionnel_fcfa ({budget})"
            )

    if dao is not None and float(dao) > 2_000_000:
        errors.append(f"cout_acquisition_dossier_fcfa aberrant (> 2 000 000 FCFA : {dao})")
    elif dao is not None and float(dao) > 500_000:
        warnings.append(f"cout_acquisition_dossier_fcfa élevé à vérifier ({dao})")


def _validate_lots(avis: Dict[str, Any], lots: Optional[List[Dict[str, Any]]], errors: List[str], warnings: List[str]) -> None:
    """Vérifie la cohérence entre nombre_lots, le texte intégral et detail_lots."""
    nb_lots = avis.get("nombre_lots")
    body = _strip_yaml_frontmatter(str(avis.get("texte_integral") or ""))

    if nb_lots is None:
        if body and _LOT_MENTION_RE.search(body):
            errors.append("nombre_lots NULL alors que le texte mentionne explicitement un ou plusieurs lots")
        else:
            warnings.append("nombre_lots non renseigné")
        return

    try:
        nb_int = int(nb_lots)
    except (TypeError, ValueError):
        errors.append(f"nombre_lots invalide ({nb_lots})")
        return

    if nb_int > 1 and lots is not None and len(lots) != nb_int:
        errors.append(f"Incohérence lots : nombre_lots={nb_int} mais detail_lots contient {len(lots)} ligne(s)")
    elif nb_int >= 1 and lots is not None and len(lots) == 0:
        warnings.append(f"detail_lots vide alors que nombre_lots={nb_int}")


def _validate_operational_fields(
    avis: Dict[str, Any], body: str, errors: List[str], warnings: List[str]
) -> None:
    """Vérifie que les champs opérationnels clés ne sont pas omis quand présents dans le texte."""
    if not body:
        return
    if not (avis.get("lieu_depot_offres") or "").strip() and _LIEU_DEPOT_HINT_RE.search(body):
        errors.append("lieu_depot_offres manquant alors que le texte précise un lieu de dépôt")
    if not (avis.get("date_heure_ouverture_plis") or "").strip() and _OUVERTURE_HINT_RE.search(body):
        errors.append("date_heure_ouverture_plis manquant alors que le texte mentionne l'ouverture des plis")
    if (avis.get("delai_execution_jours") is None or int(avis.get("delai_execution_jours") or 0) <= 0) and _DELAI_EXEC_HINT_RE.search(body):
        errors.append("delai_execution_jours manquant alors que le texte mentionne un délai d'exécution/livraison")
    if not (avis.get("signataire_nom_fonction") or "").strip():
        warnings.append("signataire_nom_fonction non renseigné")


def validate_avis(avis: Dict[str, Any], lots: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """
    Valide et assainit un dictionnaire avis (+ ses lots optionnels).

    Retourne :
        {
            "ok": bool,          # True si aucune erreur bloquante
            "errors": list[str],
            "warnings": list[str],
            "sanitized": dict,   # Copie de `avis` avec nettoyage sûr (ex. faux téléphones retirés)
        }
    """
    errors: List[str] = []
    warnings: List[str] = []
    sanitized = copy.deepcopy(avis)

    aid = str(avis.get("id") or "")
    if aid and not _CANONICAL_ID_RE.match(aid):
        errors.append(f"Identifiant non canonique (attendu Quotidien_NXXXX_avis_YYY, reçu : {aid})")

    raw_text = str(avis.get("texte_integral") or "")
    body = _strip_yaml_frontmatter(raw_text)
    if len(body) < 150:
        errors.append(f"texte_integral trop court ({len(body)} car. < 150)")
    else:
        spill = _COMMUNIQUE_SPILL_RE.search(body)
        # Un vrai débordement survient après l'en-tête et l'ouverture de l'avis (> 35% du texte),
        # pas lorsque l'avis lui-même s'ouvre par « RECTIFICATIF PORTANT SUR... ».
        if spill and spill.start() > max(650, int(0.35 * len(body))):
            errors.append("texte_integral semble contenir un communiqué ou rectificatif collé en fin d'avis")

    meta_blob = f"{avis.get('type_procedure') or ''} {avis.get('categorie_marche') or ''} {avis.get('objet_marche') or ''}".lower()
    if _PURE_COMMUNIQUE_RE.search(f"{avis.get('type_procedure') or ''} {avis.get('objet_marche') or ''}"):
        errors.append(
            "Document mal classé : communiqué pur (visite de site / annulation / report) à router vers 'communiques', pas 'annonces_avis'"
        )
    is_ami_or_bdd = (
        "manifestation" in meta_blob
        or "base de données" in meta_blob
        or "base de donnees" in meta_blob
        or "répertoire" in meta_blob
    )
    _validate_reference(avis.get("reference_dossier"), errors, warnings, is_ami_or_bdd=is_ami_or_bdd)
    sanitized["contacts_renseignements"] = _sanitize_contacts(
        avis.get("contacts_renseignements"), errors, warnings
    )
    _validate_amounts(avis, lots, errors, warnings)
    _validate_lots(avis, lots, errors, warnings)
    _validate_operational_fields(avis, body, errors, warnings)

    if not (avis.get("date_limite_depot") or "").strip():
        warnings.append("date_limite_depot manquante")
    elif not (avis.get("heure_limite_depot") or "").strip():
        warnings.append("heure_limite_depot manquante")

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "sanitized": sanitized,
    }


def audit_recent_avis(limit: int = 30, db_path: str = "marches_publics_burkina.db") -> Dict[str, Any]:
    """Audite en lecture seule les N derniers avis enregistrés dans la base SQLite locale."""
    path = Path(db_path)
    if not path.is_file():
        raise FileNotFoundError(f"Base SQLite introuvable : {db_path}")

    conn = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT * FROM annonces_avis
            ORDER BY COALESCE(date_parution_iso, substr(date_extraction, 1, 10), '') DESC, id DESC
            LIMIT ?
            """,
            (int(limit),),
        ).fetchall()

        flagged: List[Dict[str, Any]] = []
        ok_count = 0
        for row in rows:
            avis = dict(row)
            lots = [
                dict(l)
                for l in conn.execute(
                    "SELECT numero_lot, titre, montant_fcfa, caution_fcfa FROM detail_lots WHERE annonce_id = ?",
                    (avis["id"],),
                ).fetchall()
            ]
            res = validate_avis(avis, lots)
            if res["ok"]:
                ok_count += 1
            if res["errors"] or res["warnings"]:
                flagged.append(
                    {
                        "id": avis["id"],
                        "bulletin": avis.get("numero_bulletin"),
                        "pages": avis.get("pages"),
                        "ok": res["ok"],
                        "errors": res["errors"],
                        "warnings": res["warnings"],
                    }
                )
        return {
            "checked": len(rows),
            "ok_count": ok_count,
            "error_count": sum(1 for f in flagged if not f["ok"]),
            "flagged": flagged,
        }
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit qualité post-extraction des avis DGCMEF")
    parser.add_argument("--audit-recent", type=int, default=30, help="Nombre d'avis récents à auditer")
    parser.add_argument("--db", default="marches_publics_burkina.db", help="Chemin de la base SQLite")
    args = parser.parse_args()

    report = audit_recent_avis(limit=args.audit_recent, db_path=args.db)
    print(
        f"Audit sur {report['checked']} avis récents : "
        f"{report['ok_count']} conformes, {report['error_count']} en erreur bloquante."
    )
    for item in report["flagged"]:
        status = "OK*" if item["ok"] else "ERREUR"
        print(f"\n[{status}] {item['id']} ({item['bulletin']} · {item['pages']})")
        for err in item["errors"]:
            print(f"  - [ERR]  {err}")
        for warn in item["warnings"]:
            print(f"  - [WARN] {warn}")


if __name__ == "__main__":
    main()
