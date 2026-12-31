#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
llm_extract_bulletin.py
=======================
Extraction cognitive automatique via API LLM compatible OpenAI pour un bulletin
DGCMEF (Avis, Résultats, Communiqués), guidée par les fichiers de règles :
  - .agent/rules/extraction_avis_max.md
  - .agent/rules/extraction_resultats_max.md

Usage CLI :
    python llm_extract_bulletin.py --bulletin 4550
    python llm_extract_bulletin.py --bulletin 4550 --only avis --force
    python llm_extract_bulletin.py --bulletin 4550 --db path/to/copy.db
"""
from __future__ import annotations

import argparse
import glob
import json
import logging
import os
import re
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import llm_client
from backend.avis_validator import validate_avis
from backend.doc_kind import COMMUNIQUE_CATEGORY, is_communique

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB = BASE_DIR / "marches_publics_burkina.db"
RULES_AVIS_PATH = BASE_DIR / ".agent" / "rules" / "extraction_avis_max.md"
RULES_RES_PATH = BASE_DIR / ".agent" / "rules" / "extraction_resultats_max.md"
LOGS_DIR = BASE_DIR / "logs"

logger = logging.getLogger("llm_extract_bulletin")
if not logger.handlers:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

_AVIS_SCHEMA_HINT = """
{
  "est_communique": false,
  "type_communique": null,
  "reference_dossier": "string|null",
  "objet_marche": "string|null",
  "autorite_contractante": "string|null",
  "ministere_tutelle": "string|null",
  "type_procedure": "string|null",
  "categorie_marche": "string|null",
  "secteur_activite": "string|null",
  "budget_previsionnel_fcfa": null,
  "garantie_soumission_fcfa": null,
  "cout_acquisition_dossier_fcfa": null,
  "source_financement": "string|null",
  "exercice_budgetaire": "string|null",
  "date_limite_depot": "JJ/MM/AAAA|null",
  "date_limite_depot_iso": "AAAA-MM-JJ|null",
  "heure_limite_depot": "HH:MM|null",
  "allotissement_type": "Lot unique|Alloti",
  "nombre_lots": 1,
  "lieu_depot_offres": "string|null",
  "date_heure_ouverture_plis": "string|null",
  "lieu_ouverture_plis": "string|null",
  "delai_execution_jours": null,
  "delai_validite_offres_jours": null,
  "marche_reserve": "string|null",
  "qualifications_ou_agrement": "string|null",
  "criteres_eligibilite": "string|null",
  "contacts_renseignements": "string|null",
  "signataire_nom_fonction": "string|null",
  "remarque": "string|null",
  "lots": [
    {"numero_lot": "Lot 1", "titre": "string", "description": "string|null", "montant_fcfa": null, "caution_fcfa": null}
  ]
}
"""

_RES_SCHEMA_HINT = """
{
  "marche": {
    "reference_dossier": "string|null",
    "objet": "string|null",
    "autorite_contractante": "string|null",
    "secteur_activite": "string|null",
    "financement": "string|null",
    "methode_selection": "string|null",
    "score_technique_min_requis": null,
    "date_depouillement": "string|null",
    "date_deliberation": "string|null",
    "budget_previsionnel_min_fcfa": null,
    "budget_previsionnel_max_fcfa": null,
    "est_rectificatif": false,
    "decision_arcop_ref": "string|null"
  },
  "lots": [
    {
      "numero_lot": 1,
      "intitule_lot": "string|null",
      "nombre_plis_recus": null,
      "budget_lot_min_fcfa": null,
      "budget_lot_max_fcfa": null,
      "moyenne_offres_fcfa": null,
      "borne_inf_basse_fcfa": null,
      "seuil_tolerance_5pct_fcfa": null,
      "borne_sup_elevee_fcfa": null,
      "attributaire_nom": "string|null",
      "montant_attribue_min_fcfa": null,
      "montant_attribue_max_fcfa": null,
      "delai_execution": "string|null",
      "contacts_entreprises": "string|null",
      "remarques_autorite": "string|null",
      "est_infructueux": false,
      "motif_infructueux": "string|null",
      "soumissionnaires": [
        {
          "nom_soumissionnaire": "string",
          "montant_lu_htva_min": null,
          "montant_lu_htva_max": null,
          "montant_lu_ttc_min": null,
          "montant_lu_ttc_max": null,
          "montant_corrige_htva_min": null,
          "montant_corrige_htva_max": null,
          "montant_corrige_ttc_min": null,
          "montant_corrige_ttc_max": null,
          "conformite": "string|null",
          "classement": "string|null",
          "rang_numerique": null,
          "est_attributaire": false,
          "observations_motifs": "string|null"
        }
      ]
    }
  ]
}
"""

_COM_SCHEMA_HINT = """
{
  "type_communique": "Prorogation|Visite de site|Annulation|Additif|Rectificatif|Suspension|Autre",
  "autorite_emetteur": "string|null",
  "reference_marche_lie": "string|null",
  "reference_normalisee": "string|null",
  "objet_marche": "string|null",
  "nouvelle_date_limite": "AAAA-MM-JJ|null",
  "nouvelle_heure_limite": "HH:MM|null",
  "ancienne_date": "string|null",
  "motif_action": "string|null",
  "signataire": "string|null"
}
"""


def _read_rule(path: Path, fallback: str) -> str:
    if path.exists():
        return path.read_text(encoding="utf-8")
    return fallback


def _to_str(val: Any) -> Optional[str]:
    if val is None:
        return None
    if isinstance(val, (list, dict)):
        try:
            return json.dumps(val, ensure_ascii=False, allow_nan=False, default=str)
        except (TypeError, ValueError):
            return str(val)
    s = str(val)
    return s if s != "" else None


def _to_int(val: Any) -> Optional[int]:
    import math
    if val is None or isinstance(val, (bool, list, dict)):
        return None
    if isinstance(val, float):
        if not math.isfinite(val):
            return None
        v = int(round(val))
        return v if v >= 0 else None
    if isinstance(val, int):
        return val if val >= 0 else None
    s = str(val).strip()
    if not s or s.startswith("-"):
        return None
    # Refuser notation scientifique ambiguë et mélanges texte+lot ("Lot 1: 500 000")
    if re.search(r"[eE]", s) or re.search(r"\blot\s*\d+", s, re.I):
        return None
    # Format décimal propre (ex: "12.50" ou "12,500.00" -> tronquer les centimes)
    s_clean = re.sub(r"(?:FCFA|F\s*CFA|XOF|TTC|HTVA|HT|\s|\u00a0)", "", s, flags=re.I)
    m_dec = re.match(r"^(\d{1,3}(?:,\d{3})*|\d+)\.(\d{1,2})$", s_clean)
    if m_dec:
        return int(m_dec.group(1).replace(",", ""))
    digits = re.sub(r"[^\d]", "", s_clean)
    if not digits or len(digits) > 18:
        return None
    return int(digits)


def _lot_int(val: Any, default: int = 1) -> int:
    if isinstance(val, bool):
        return default
    if isinstance(val, int):
        return val if val > 0 else default
    s = str(val or "").strip()
    if not s or s.startswith("-"):
        return default
    m = re.search(r"\d+", s)
    if not m or len(m.group(0)) > 9:
        return default
    v = int(m.group(0))
    return v if v > 0 else default


def _bulletin_digits(num: Any) -> str:
    """Normalise l'identifiant du bulletin en préservant les suffixes (_bis, _4561, etc.)."""
    if num is None:
        return ""
    s = re.sub(r"[\s()\-]+", "_", str(num).strip()).strip("_")
    if not s:
        return ""
    s = re.sub(r"^(?:quotidien_?)?(?:n[°oº]_?|n[°oº](?=\d))", "", s, flags=re.IGNORECASE)
    s = re.sub(r"[^\dA-Za-z_]", "", s).strip("_")
    return s


def _bulletin_exact_variants(num: str) -> List[str]:
    """Variantes exactes du libellé de bulletin (empêche 4552 de matcher 4552_bis ou 45520)."""
    s = _bulletin_digits(num)
    if not s:
        return []
    variants = [
        f"Quotidien N°{s}",
        f"Quotidien N° {s}",
        f"Quotidien n°{s}",
        f"Quotidien n° {s}",
        s,
    ]
    m_bis = re.match(r"^(\d+)_(bis|ter|quater)$", s, re.IGNORECASE)
    if m_bis:
        base, suf = m_bis.group(1), m_bis.group(2).lower()
        variants.extend([
            f"Quotidien N°{base} ({suf})",
            f"Quotidien N°{base}({suf})",
            f"Quotidien N°{base} {suf}",
            f"Quotidien N° {base} ({suf})",
            f"Quotidien N° {base} {suf}",
        ])
    return list(dict.fromkeys(variants))


def _bulletin_patterns(num: str) -> List[str]:
    d = _bulletin_digits(num)
    return _bulletin_exact_variants(d)


def _read_avis_source(row: sqlite3.Row) -> str:
    txt = (row["texte_integral"] or "").strip()
    if len(txt) >= 150:
        return txt
    src = row["source_file"]
    if src:
        p = Path(src)
        if not p.is_absolute():
            p = BASE_DIR / p
        if p.exists():
            md_txt = p.read_text(encoding="utf-8", errors="ignore").strip()
            if len(md_txt) > len(txt):
                return md_txt
    return txt


def _route_avis_to_communique(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    extracted: Dict[str, Any],
    num_digits: str,
) -> None:
    """Déplace un faux avis (pur communiqué) vers `communiques` et supprime de `annonces_avis`."""
    aid = row["id"]
    cid = f"COM_FROM_{aid}"
    conn.execute(
        """
        INSERT OR REPLACE INTO communiques (
            id, numero_bulletin, bulletin_num, date_parution, date_parution_iso,
            texte_integral, source_file, type_communique, autorite_emetteur,
            reference_marche_lie, objet_marche, signataire, statut_extraction
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'VALIDE_AUTO_LLM')
        """,
        (
            cid,
            row["numero_bulletin"] or f"Quotidien N°{num_digits}",
            int(num_digits) if num_digits.isdigit() else None,
            row["date_parution"],
            row["date_parution_iso"],
            row["texte_integral"],
            row["source_file"],
            extracted.get("type_communique") or COMMUNIQUE_CATEGORY,
            extracted.get("autorite_contractante") or row["autorite_contractante"],
            extracted.get("reference_dossier") or row["reference_dossier"],
            extracted.get("objet_marche") or row["objet_marche"],
            extracted.get("signataire_nom_fonction") or row["signataire_nom_fonction"],
        ),
    )
    conn.execute("DELETE FROM detail_lots WHERE annonce_id = ?", (aid,))
    conn.execute("DELETE FROM annonces_avis WHERE id = ?", (aid,))


def _check_extra_invariants(data: Dict[str, Any], lots: List[Dict[str, Any]]) -> List[str]:
    errs: List[str] = []
    ref = (data.get("reference_dossier") or "").strip()
    if ref.endswith("/"):
        errs.append(f"reference_dossier tronquée se terminant par '/': {ref}")
    budget = _to_int(data.get("budget_previsionnel_fcfa"))
    garantie = _to_int(data.get("garantie_soumission_fcfa"))
    dao = _to_int(data.get("cout_acquisition_dossier_fcfa"))
    if budget and garantie and garantie >= budget:
        errs.append(f"garantie_soumission_fcfa ({garantie}) >= budget_previsionnel_fcfa ({budget})")
    if dao and dao > 2_000_000:
        errs.append(f"cout_acquisition_dossier_fcfa aberrant ({dao} > 2 000 000)")
    nb_lots = _to_int(data.get("nombre_lots")) or 0
    if nb_lots >= 1 and lots and len(lots) != nb_lots:
        errs.append(f"nombre_lots ({nb_lots}) != len(lots) ({len(lots)})")
    contacts = str(data.get("contacts_renseignements") or "")
    if re.search(r"\b202[0-9]-\d{4}\b", contacts):
        errs.append("Faux téléphone de type année/décret 202X-xxxx détecté dans contacts_renseignements")
    return errs


def _get_llm_workers() -> int:
    try:
        return max(1, int(os.getenv("EXTRACT_LLM_WORKERS", "4")))
    except ValueError:
        return 4


def _extract_avis_for_bulletin(
    conn: sqlite3.Connection,
    num_digits: str,
    force: bool,
    stats: Dict[str, Any],
) -> None:
    rules = _read_rule(RULES_AVIS_PATH, "Extraire tous les champs de l'avis en JSON.")
    system_prompt = (
        f"{rules}\n\n"
        "CONSIGNES STRICTES DE SORTIE :\n"
        "- Réponds UNIQUEMENT en JSON valide conforme au schéma.\n"
        "- Mets `null` si une information est réellement absente du texte.\n"
        "- Tous les montants doivent être des entiers en FCFA (sans espaces ni texte).\n"
        "- Les dates ISO doivent être au format `AAAA-MM-JJ`.\n"
        "- Si le texte est uniquement un communiqué (visite de site, prorogation, annulation, additif sans nouveau DAO), mets `\"est_communique\": true`."
    )

    _bvars = _bulletin_exact_variants(num_digits)
    _bmarks = ",".join("?" for _ in _bvars)
    rows = conn.execute(
        f"SELECT * FROM annonces_avis WHERE id LIKE ? OR numero_bulletin IN ({_bmarks}) ORDER BY id",
        (f"Quotidien_N{num_digits}_avis_%", *_bvars),
    ).fetchall()

    pending: List[Tuple[sqlite3.Row, str, str]] = []
    for row in rows:
        remarque_cur = str(row["remarque"] or "")
        if not force and any(
            tag in remarque_cur
            for tag in ("[VALIDE_AUTO_LLM]", "[VALIDE_CERTIFIE_COGNITIF]", "Vérifié conforme")
        ):
            stats["avis_skipped"] += 1
            continue

        source_txt = _read_avis_source(row)
        if len(source_txt) < 50:
            stats["anomalies"].append({"id": row["id"], "type": "avis", "reason": "texte_integral trop court"})
            continue

        user_msg = (
            f"ID Avis : {row['id']}\n"
            f"Bulletin : {row['numero_bulletin']} | Parution : {row['date_parution']}\n\n"
            f"TEXTE INTÉGRAL :\n{source_txt}"
        )
        pending.append((row, source_txt, user_msg))

    if not pending:
        return

    workers = _get_llm_workers()
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            executor.submit(llm_client.chat_json, system_prompt, user_msg, _AVIS_SCHEMA_HINT): (
                row,
                source_txt,
                user_msg,
            )
            for row, source_txt, user_msg in pending
        }

        for fut in as_completed(futures):
            row, source_txt, user_msg = futures[fut]
            try:
                data = fut.result()
            except Exception as exc:
                logger.warning("Extraction avis %s exception worker : %s", row["id"], exc)
                data = None
            if not data:
                stats["anomalies"].append({"id": row["id"], "type": "avis", "reason": "échec appel LLM"})
                continue

            if (
                data.get("est_communique")
                or bool(data.get("type_communique"))
                or is_communique(
                    data.get("type_procedure"), data.get("objet_marche"), data.get("categorie_marche")
                )
            ):
                _route_avis_to_communique(conn, row, data, num_digits)
                conn.commit()
                stats["avis_routed_communiques"] += 1
                continue

            lots = data.get("lots") if isinstance(data.get("lots"), list) else []

            def _lots_valid(ls: List[Any]) -> bool:
                if not ls:
                    return True
                for item in ls:
                    if not isinstance(item, dict):
                        return False
                    if not str(item.get("titre") or "").strip():
                        return False
                    if any(str(k).startswith(">") or k in ("How", "type") for k in item.keys()):
                        return False
                return True

            if not _lots_valid(lots) or ((_to_int(data.get("nombre_lots")) or 1) > max(1, len(lots))):
                retry_data = llm_client.chat_json(
                    system_prompt,
                    user_msg + "\n\nIMPORTANT : chaque élément de 'lots' doit être un objet JSON valide avec 'titre' non vide, sans clés parasites. Si le marché comporte plusieurs lots, liste CHAQUE lot séparément dans 'lots'.",
                    _AVIS_SCHEMA_HINT,
                )
                if retry_data and isinstance(retry_data.get("lots"), list) and _lots_valid(retry_data["lots"]) and len(retry_data["lots"]) >= len(lots):
                    data = retry_data
                    lots = data["lots"]
            candidate = dict(row)
            for key in (
                "reference_dossier", "objet_marche", "autorite_contractante", "ministere_tutelle",
                "type_procedure", "categorie_marche", "secteur_activite", "allotissement_type",
                "source_financement", "exercice_budgetaire", "date_limite_depot",
                "date_limite_depot_iso", "heure_limite_depot", "lieu_depot_offres",
                "date_heure_ouverture_plis", "lieu_ouverture_plis", "marche_reserve",
                "qualifications_ou_agrement", "criteres_eligibilite", "contacts_renseignements",
                "signataire_nom_fonction", "remarque",
            ):
                if data.get(key) not in (None, ""):
                    candidate[key] = data[key]
            for ikey in (
                "budget_previsionnel_fcfa", "garantie_soumission_fcfa", "cout_acquisition_dossier_fcfa",
                "nombre_lots", "delai_execution_jours", "delai_validite_offres_jours",
            ):
                v = _to_int(data.get(ikey))
                if v is not None and not (ikey.endswith("_fcfa") and v == 0):
                    candidate[ikey] = v
            candidate["texte_integral"] = source_txt

            val_res = validate_avis(candidate, lots)
            extra_errs = _check_extra_invariants(candidate, lots)
            all_errs = list(val_res.get("errors") or []) + extra_errs

            def _apply_and_revalidate(new_data: Dict[str, Any], new_lots: List[Any]) -> None:
                nonlocal data, lots, val_res, extra_errs, all_errs
                data = new_data
                lots = new_lots
                for key in (
                    "reference_dossier", "objet_marche", "autorite_contractante", "ministere_tutelle",
                    "type_procedure", "categorie_marche", "secteur_activite", "allotissement_type",
                    "source_financement", "exercice_budgetaire", "date_limite_depot",
                    "date_limite_depot_iso", "heure_limite_depot", "lieu_depot_offres",
                    "date_heure_ouverture_plis", "lieu_ouverture_plis", "marche_reserve",
                    "qualifications_ou_agrement", "criteres_eligibilite", "contacts_renseignements",
                    "signataire_nom_fonction", "remarque",
                ):
                    if data.get(key) not in (None, ""):
                        candidate[key] = data[key]
                for ikey in (
                    "budget_previsionnel_fcfa", "garantie_soumission_fcfa", "cout_acquisition_dossier_fcfa",
                    "nombre_lots", "delai_execution_jours", "delai_validite_offres_jours",
                ):
                    v = _to_int(data.get(ikey))
                    if v is not None and not (ikey.endswith("_fcfa") and v == 0):
                        candidate[ikey] = v
                val_res = validate_avis(candidate, lots)
                extra_errs = _check_extra_invariants(candidate, lots)
                all_errs = list(val_res.get("errors") or []) + extra_errs

            # Une tentative de relance LLM en cas d'erreur de validation
            if all_errs:
                retry_msg = (
                    f"{user_msg}\n\n"
                    f"CORRECTION REQUISE — ta précédente extraction contenait ces erreurs :\n"
                    + "\n".join(f"- {e}" for e in all_errs)
                )
                retry_data = llm_client.chat_json(system_prompt, retry_msg, _AVIS_SCHEMA_HINT)
                if retry_data:
                    new_lots = retry_data.get("lots") if isinstance(retry_data.get("lots"), list) else []
                    _apply_and_revalidate(retry_data, new_lots)

            # Ne pas écraser une liste JSON criteres_eligibilite déjà extraite par extract_criteres_llm.py
            existing_crit = str(row["criteres_eligibilite"] or "").strip() if "criteres_eligibilite" in row.keys() else ""
            if existing_crit.startswith("[") and existing_crit.endswith("]") and existing_crit != "[]":
                if isinstance(val_res.get("sanitized"), dict):
                    val_res["sanitized"]["criteres_eligibilite"] = None
                else:
                    candidate["criteres_eligibilite"] = None

            sanitized = val_res.get("sanitized") or candidate
            rem_text = str(sanitized.get("remarque") or "").strip()
            if all_errs:
                err_tag = f"[AUTO-VALIDATION ÉCHOUÉE: {'; '.join(all_errs[:3])}]"
                rem_text = f"{rem_text} {err_tag}".strip()
                stats["anomalies"].append({"id": row["id"], "type": "avis", "reason": "; ".join(all_errs)})
            else:
                if "[VALIDE_AUTO_LLM]" not in rem_text:
                    rem_text = f"{rem_text} [VALIDE_AUTO_LLM]".strip()

            # Mise à jour ciblée : ne jamais écraser une valeur non-null par null
            conn.execute(
                """
                UPDATE annonces_avis SET
                    reference_dossier = COALESCE(?, reference_dossier),
                    objet_marche = COALESCE(?, objet_marche),
                    autorite_contractante = COALESCE(?, autorite_contractante),
                    ministere_tutelle = COALESCE(?, ministere_tutelle),
                    type_procedure = COALESCE(?, type_procedure),
                    categorie_marche = COALESCE(?, categorie_marche),
                    secteur_activite = COALESCE(?, secteur_activite),
                    allotissement_type = COALESCE(?, allotissement_type),
                    nombre_lots = COALESCE(?, nombre_lots),
                    budget_previsionnel_fcfa = COALESCE(?, budget_previsionnel_fcfa),
                    garantie_soumission_fcfa = COALESCE(?, garantie_soumission_fcfa),
                    cout_acquisition_dossier_fcfa = COALESCE(?, cout_acquisition_dossier_fcfa),
                    source_financement = COALESCE(?, source_financement),
                    exercice_budgetaire = COALESCE(?, exercice_budgetaire),
                    date_limite_depot = COALESCE(?, date_limite_depot),
                    date_limite_depot_iso = COALESCE(?, date_limite_depot_iso),
                    heure_limite_depot = COALESCE(?, heure_limite_depot),
                    delai_execution_jours = COALESCE(?, delai_execution_jours),
                    delai_validite_offres_jours = COALESCE(?, delai_validite_offres_jours),
                    lieu_depot_offres = COALESCE(?, lieu_depot_offres),
                    date_heure_ouverture_plis = COALESCE(?, date_heure_ouverture_plis),
                    lieu_ouverture_plis = COALESCE(?, lieu_ouverture_plis),
                    marche_reserve = COALESCE(?, marche_reserve),
                    qualifications_ou_agrement = COALESCE(?, qualifications_ou_agrement),
                    criteres_eligibilite = COALESCE(?, criteres_eligibilite),
                    contacts_renseignements = COALESCE(?, contacts_renseignements),
                    signataire_nom_fonction = COALESCE(?, signataire_nom_fonction),
                    remarque = ?,
                    json_brut = ?
                WHERE id = ?
                """,
                (
                    _to_str(sanitized.get("reference_dossier")),
                    _to_str(sanitized.get("objet_marche")),
                    _to_str(sanitized.get("autorite_contractante")),
                    _to_str(sanitized.get("ministere_tutelle")),
                    _to_str(sanitized.get("type_procedure")),
                    _to_str(sanitized.get("categorie_marche")),
                    _to_str(sanitized.get("secteur_activite")),
                    _to_str(sanitized.get("allotissement_type")),
                    _to_int(sanitized.get("nombre_lots")),
                    _to_int(sanitized.get("budget_previsionnel_fcfa")),
                    _to_int(sanitized.get("garantie_soumission_fcfa")),
                    _to_int(sanitized.get("cout_acquisition_dossier_fcfa")),
                    _to_str(sanitized.get("source_financement")),
                    _to_str(sanitized.get("exercice_budgetaire")),
                    _to_str(sanitized.get("date_limite_depot")),
                    _to_str(sanitized.get("date_limite_depot_iso")),
                    _to_str(sanitized.get("heure_limite_depot")),
                    _to_int(sanitized.get("delai_execution_jours")),
                    _to_int(sanitized.get("delai_validite_offres_jours")),
                    _to_str(sanitized.get("lieu_depot_offres")),
                    _to_str(sanitized.get("date_heure_ouverture_plis")),
                    _to_str(sanitized.get("lieu_ouverture_plis")),
                    _to_str(sanitized.get("marche_reserve")),
                    _to_str(sanitized.get("qualifications_ou_agrement")),
                    _to_str(sanitized.get("criteres_eligibilite")),
                    _to_str(sanitized.get("contacts_renseignements")),
                    _to_str(sanitized.get("signataire_nom_fonction")),
                    rem_text,
                    json.dumps(data, ensure_ascii=False),
                    row["id"],
                ),
            )

            if lots:
                conn.execute("DELETE FROM detail_lots WHERE annonce_id = ?", (row["id"],))
                for idx, lot in enumerate(lots, 1):
                    if not isinstance(lot, dict):
                        continue
                    conn.execute(
                        """
                        INSERT INTO detail_lots (annonce_id, numero_lot, titre, description, montant_fcfa, caution_fcfa)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            row["id"],
                            str(lot.get("numero_lot") or f"Lot {idx}"),
                            lot.get("titre"),
                            lot.get("description"),
                            _to_int(lot.get("montant_fcfa")) or None,
                            _to_int(lot.get("caution_fcfa")) or None,
                        ),
                    )
            conn.commit()
            stats["avis_updated"] += 1


def _split_md_batches(files: List[Path], max_chars: int) -> List[str]:
    """Regroupe les fichiers MD en lots <= max_chars (chaque lot contient >= 1 fichier)."""
    batches: List[str] = []
    cur_parts: List[str] = []
    cur_len = 0
    for fp in files:
        part = f"### FICHIER : {fp.name}\n{fp.read_text(encoding='utf-8', errors='ignore')}"
        part_len = len(part)
        if cur_parts and cur_len + part_len + 7 > max_chars:
            batches.append("\n\n---\n\n".join(cur_parts))
            cur_parts = []
            cur_len = 0
        cur_parts.append(part)
        cur_len += part_len + 7
    if cur_parts:
        batches.append("\n\n---\n\n".join(cur_parts))
    return batches


def _merge_resultat_chunks(chunks: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Fusionne plusieurs extractions JSON partielles d'un même dossier résultat."""
    valid = [c for c in chunks if isinstance(c, dict) and isinstance(c.get("marche"), dict)]
    if not valid:
        return None
    if len(valid) == 1:
        return valid[0]

    merged_marche: Dict[str, Any] = {}
    for ch in valid:
        for k, v in (ch.get("marche") or {}).items():
            if merged_marche.get(k) in (None, "", 0) and v not in (None, ""):
                merged_marche[k] = v

    lots_by_num: Dict[int, Dict[str, Any]] = {}
    soum_seen: Dict[int, Dict[str, Dict[str, Any]]] = {}

    def _richness(d: Dict[str, Any]) -> int:
        return sum(1 for v in d.values() if v not in (None, "", False))

    for ch in valid:
        for idx, lot in enumerate(ch.get("lots") or [], 1):
            if not isinstance(lot, dict):
                continue
            lnum = _lot_int(lot.get("numero_lot"), idx)
            if lnum not in lots_by_num:
                lots_by_num[lnum] = {k: v for k, v in lot.items() if k != "soumissionnaires"}
                lots_by_num[lnum]["numero_lot"] = lnum
                soum_seen[lnum] = {}
            else:
                target = lots_by_num[lnum]
                for k, v in lot.items():
                    if k == "soumissionnaires":
                        continue
                    if target.get(k) in (None, "", 0) and v not in (None, ""):
                        target[k] = v
            for s in (lot.get("soumissionnaires") or []):
                if not isinstance(s, dict) or not s.get("nom_soumissionnaire"):
                    continue
                skey = re.sub(r"[^a-z0-9]+", " ", str(s["nom_soumissionnaire"]).lower()).strip()
                if not skey:
                    continue
                prev = soum_seen[lnum].get(skey)
                if prev is None or _richness(s) > _richness(prev):
                    soum_seen[lnum][skey] = s

    merged_lots: List[Dict[str, Any]] = []
    for lnum in sorted(lots_by_num.keys()):
        lot_obj = dict(lots_by_num[lnum])
        lot_obj["soumissionnaires"] = list(soum_seen[lnum].values())
        merged_lots.append(lot_obj)

    return {"marche": merged_marche, "lots": merged_lots}


def _extract_resultats_for_bulletin(
    conn: sqlite3.Connection,
    num_digits: str,
    force: bool,
    stats: Dict[str, Any],
) -> None:
    import os as _os
    md_paths = sorted(glob.glob(str(BASE_DIR / "resultats_decoupes_md" / "**" / f"N{num_digits}_RES_*.md"), recursive=True))
    if not md_paths:
        return

    # Regrouper par uXXX ; si un uXXX contient plusieurs sous-dossiers dXX, découper par uXXX_dXX
    raw_by_u: Dict[str, List[Path]] = {}
    for mp in md_paths:
        p = Path(mp)
        m = re.search(rf"N{re.escape(num_digits)}_RES_(u\d+)", p.name, re.IGNORECASE)
        uk = m.group(1).lower() if m else p.stem
        raw_by_u.setdefault(uk, []).append(p)

    groups: Dict[str, List[Path]] = {}
    for uk, ufiles in sorted(raw_by_u.items()):
        dkeys = {
            (md.group(1).lower() if (md := re.search(rf"N{re.escape(num_digits)}_RES_{re.escape(uk)}_(d\d+)", fp.name, re.IGNORECASE)) else "d01")
            for fp in ufiles
        }
        if len(dkeys) > 1:
            for fp in ufiles:
                md = re.search(rf"N{re.escape(num_digits)}_RES_{re.escape(uk)}_(d\d+)", fp.name, re.IGNORECASE)
                dk = md.group(1).lower() if md else "d01"
                groups.setdefault(f"{uk}_{dk}", []).append(fp)
        else:
            groups[uk] = ufiles

    # Skip par unité (et non tout-ou-rien) pour permettre les reprises incrémentales
    candidate_ids = [f"RES_N{num_digits}_{ukey}" for ukey in sorted(groups.keys())]
    existing_statuts: Dict[str, Optional[str]] = {}
    if candidate_ids:
        _idmarks = ",".join("?" for _ in candidate_ids)
        for r in conn.execute(
            f"SELECT id, audit_statut FROM resultats_marches WHERE id IN ({_idmarks})",
            tuple(candidate_ids),
        ).fetchall():
            existing_statuts[r["id"]] = r["audit_statut"]

    rules = _read_rule(RULES_RES_PATH, "Extraire tous les champs résultats, lots et soumissionnaires en JSON.")
    system_prompt = (
        f"{rules}\n\n"
        "CONSIGNES STRICTES DE SORTIE :\n"
        "- Réponds UNIQUEMENT en JSON valide conforme au schéma.\n"
        "- `numero_lot` doit être un entier strict (1, 2, ...).\n"
        "- Si `est_infructueux` est vrai, mets `attributaire_nom`, `montant_attribue_min_fcfa` et `montant_attribue_max_fcfa` à `null`.\n"
        "- NE JAMAIS mettre le montant HTVA dans `montant_attribue_min_fcfa` et le montant TTC dans `montant_attribue_max_fcfa` : `min`/`max` servent UNIQUEMENT aux marchés à commandes/fourchette (sinon mets le même montant TTC, ou HTVA si seul HTVA est disponible, dans `min` et `max` ou laisse `max` à `null`).\n"
        "- Remplis `montant_lu_*_max` et `montant_corrige_*_max` dès que le texte mentionne un montant maximum distinct.\n"
        "- Tous les montants sont en entiers FCFA ou `null`."
    )

    bulletin_label = f"Quotidien N°{num_digits}"
    try:
        max_res_chars = max(8000, int(_os.getenv("EXTRACT_LLM_MAX_RES_CHARS", "24000")))
    except ValueError:
        max_res_chars = 24000

    pending: List[Tuple[str, List[Path], List[str]]] = []
    for ukey, files in sorted(groups.items()):
        res_id = f"RES_N{num_digits}_{ukey}"
        if not force and existing_statuts.get(res_id) in ("VALIDE_AUTO_LLM", "VALIDE_CERTIFIE_COGNITIF"):
            stats["resultats_skipped"] += 1
            continue
        batches = _split_md_batches(files, max_res_chars)
        pending.append((ukey, files, batches))

    if pending:
        workers = _get_llm_workers()
        # Dispatch de tous les chunks en parallèle sur le pool
        chunk_results: Dict[str, List[Optional[Dict[str, Any]]]] = {
            ukey: [None] * len(batches) for ukey, _, batches in pending
        }
        chunk_expected: Dict[str, int] = {ukey: len(batches) for ukey, _, batches in pending}
        chunk_done: Dict[str, int] = {ukey: 0 for ukey, _, _ in pending}
        files_by_key: Dict[str, List[Path]] = {ukey: files for ukey, files, _ in pending}

        def _persist_unit(ukey: str) -> None:
            files = files_by_key[ukey]
            raw_chunks = [c for c in chunk_results[ukey] if isinstance(c, dict)]
            failed_chunks = chunk_expected[ukey] - len(raw_chunks)
            data = _merge_resultat_chunks(raw_chunks)
            if not data or not isinstance(data.get("marche"), dict):
                stats["anomalies"].append({"id": f"N{num_digits}_{ukey}", "type": "resultats", "reason": "échec appel LLM"})
                return
            if failed_chunks > 0:
                stats["anomalies"].append({
                    "id": f"N{num_digits}_{ukey}",
                    "type": "resultats",
                    "reason": f"extraction partielle ({failed_chunks}/{chunk_expected[ukey]} chunks en échec)",
                })

            marche = data["marche"]
            lots = data.get("lots") if isinstance(data.get("lots"), list) else []
            res_id = f"RES_N{num_digits}_{ukey}"
            conn.execute("DELETE FROM resultats_soumissionnaires WHERE resultat_id = ?", (res_id,))
            conn.execute("DELETE FROM resultats_lots WHERE resultat_id = ?", (res_id,))
            conn.execute("DELETE FROM resultats_marches WHERE id = ?", (res_id,))
            # Si on sauvegarde un sous-dossier uXXX_dXX, purger l'ancien éventuel enregistrement fusionné uXXX
            m_sub = re.match(r"^(u\d+)_d\d+$", ukey, re.IGNORECASE)
            if m_sub:
                parent_id = f"RES_N{num_digits}_{m_sub.group(1)}"
                conn.execute("DELETE FROM resultats_soumissionnaires WHERE resultat_id = ?", (parent_id,))
                conn.execute("DELETE FROM resultats_lots WHERE resultat_id = ?", (parent_id,))
                conn.execute("DELETE FROM resultats_marches WHERE id = ?", (parent_id,))

            conn.execute(
                """
                INSERT OR REPLACE INTO resultats_marches (
                    id, bulletin, autorite_contractante, reference_dossier, objet,
                    secteur_activite, financement, date_depouillement, date_deliberation,
                    nombre_lots, budget_previsionnel_min_fcfa, budget_previsionnel_max_fcfa,
                    source_file, json_brut, methode_selection, score_technique_min_requis,
                    decision_arcop_ref, est_rectificatif, audit_statut
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'VALIDE_AUTO_LLM')
                """,
                (
                    res_id,
                    bulletin_label,
                    marche.get("autorite_contractante"),
                    marche.get("reference_dossier"),
                    marche.get("objet"),
                    marche.get("secteur_activite"),
                    marche.get("financement"),
                    marche.get("date_depouillement"),
                    marche.get("date_deliberation"),
                    len(lots) or 1,
                    _to_int(marche.get("budget_previsionnel_min_fcfa")),
                    _to_int(marche.get("budget_previsionnel_max_fcfa")),
                    str(files[0].relative_to(BASE_DIR)),
                    json.dumps(data, ensure_ascii=False),
                    marche.get("methode_selection"),
                    marche.get("score_technique_min_requis"),
                    marche.get("decision_arcop_ref"),
                    1 if marche.get("est_rectificatif") else 0,
                ),
            )

            for idx, lot in enumerate(lots, 1):
                if not isinstance(lot, dict):
                    continue
                infruct = 1 if lot.get("est_infructueux") else 0
                attr = None if infruct else lot.get("attributaire_nom")
                m_min = None if infruct else _to_int(lot.get("montant_attribue_min_fcfa"))
                m_max = None if infruct else _to_int(lot.get("montant_attribue_max_fcfa"))
                cur_lot = conn.execute(
                    """
                    INSERT INTO resultats_lots (
                        resultat_id, numero_lot, intitule_lot, nombre_plis_recus,
                        budget_lot_min_fcfa, budget_lot_max_fcfa, moyenne_offres_fcfa,
                        borne_inf_basse_fcfa, seuil_tolerance_5pct_fcfa, borne_sup_elevee_fcfa,
                        attributaire_nom, montant_attribue_min_fcfa, montant_attribue_max_fcfa,
                        delai_execution, est_infructueux, motif_infructueux,
                        contacts_entreprises, remarques_autorite, audit_statut
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'VALIDE_AUTO_LLM')
                    """,
                    (
                        res_id,
                        _lot_int(lot.get("numero_lot"), idx),
                        lot.get("intitule_lot"),
                        _to_int(lot.get("nombre_plis_recus")),
                        _to_int(lot.get("budget_lot_min_fcfa")),
                        _to_int(lot.get("budget_lot_max_fcfa")),
                        _to_int(lot.get("moyenne_offres_fcfa")),
                        _to_int(lot.get("borne_inf_basse_fcfa")),
                        _to_int(lot.get("seuil_tolerance_5pct_fcfa")),
                        _to_int(lot.get("borne_sup_elevee_fcfa")),
                        attr,
                        m_min,
                        m_max,
                        lot.get("delai_execution"),
                        infruct,
                        lot.get("motif_infructueux"),
                        lot.get("contacts_entreprises"),
                        lot.get("remarques_autorite"),
                    ),
                )
                lot_id = cur_lot.lastrowid
                soums = lot.get("soumissionnaires") if isinstance(lot.get("soumissionnaires"), list) else []
                for s in soums:
                    if not isinstance(s, dict) or not s.get("nom_soumissionnaire"):
                        continue
                    conn.execute(
                        """
                        INSERT INTO resultats_soumissionnaires (
                            resultat_id, lot_id, nom_soumissionnaire,
                            montant_lu_htva_min, montant_lu_htva_max,
                            montant_lu_ttc_min, montant_lu_ttc_max,
                            montant_corrige_htva_min, montant_corrige_htva_max,
                            montant_corrige_ttc_min, montant_corrige_ttc_max,
                            conformite, classement, rang_numerique, est_attributaire, observations_motifs
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            res_id,
                            lot_id,
                            s.get("nom_soumissionnaire"),
                            _to_int(s.get("montant_lu_htva_min")),
                            _to_int(s.get("montant_lu_htva_max")),
                            _to_int(s.get("montant_lu_ttc_min")),
                            _to_int(s.get("montant_lu_ttc_max")),
                            _to_int(s.get("montant_corrige_htva_min")),
                            _to_int(s.get("montant_corrige_htva_max")),
                            _to_int(s.get("montant_corrige_ttc_min")),
                            _to_int(s.get("montant_corrige_ttc_max")),
                            s.get("conformite"),
                            s.get("classement"),
                            _to_int(s.get("rang_numerique")),
                            1 if (not infruct and s.get("est_attributaire")) else 0,
                            s.get("observations_motifs"),
                        ),
                    )
            conn.commit()
            stats["resultats_updated"] += 1

        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = {}
            for ukey, _, batches in pending:
                for b_idx, batch_txt in enumerate(batches):
                    fut = executor.submit(llm_client.chat_json, system_prompt, batch_txt, _RES_SCHEMA_HINT)
                    futures[fut] = (ukey, b_idx)

            for fut in as_completed(futures):
                ukey, b_idx = futures[fut]
                try:
                    chunk_results[ukey][b_idx] = fut.result()
                except Exception as exc:
                    logger.warning("Chunk %s[%d] échoué : %s", ukey, b_idx, exc)
                    chunk_results[ukey][b_idx] = None
                chunk_done[ukey] += 1
                if chunk_done[ukey] == chunk_expected[ukey]:
                    _persist_unit(ukey)

    if stats.get("resultats_updated", 0) > 0:
        old_res = conn.execute(
            "SELECT id FROM resultats_marches WHERE id LIKE ?",
            (f"Quotidien_N_{num_digits}_res_%",),
        ).fetchall()
        for r_old in old_res:
            conn.execute("DELETE FROM resultats_soumissionnaires WHERE resultat_id = ?", (r_old[0],))
            conn.execute("DELETE FROM resultats_lots WHERE resultat_id = ?", (r_old[0],))
            conn.execute("DELETE FROM resultats_marches WHERE id = ?", (r_old[0],))
        if old_res:
            conn.commit()


def _extract_communiques_for_bulletin(
    conn: sqlite3.Connection,
    num_digits: str,
    force: bool,
    stats: Dict[str, Any],
) -> None:
    _bvars = _bulletin_exact_variants(num_digits)
    _bmarks = ",".join("?" for _ in _bvars)
    if num_digits.isdigit():
        rows = conn.execute(
            f"SELECT * FROM communiques WHERE numero_bulletin IN ({_bmarks}) "
            f"OR (bulletin_num = ? AND (numero_bulletin IS NULL OR numero_bulletin = '' "
            f"OR (LOWER(numero_bulletin) NOT LIKE '%bis%' AND LOWER(numero_bulletin) NOT LIKE '%ter%' "
            f"AND LOWER(numero_bulletin) NOT LIKE '%quater%' AND numero_bulletin NOT LIKE '%-%' "
            f"AND numero_bulletin NOT LIKE '%\\_%' ESCAPE '\\'))) "
            f"ORDER BY id",
            (*_bvars, int(num_digits)),
        ).fetchall()
    else:
        rows = conn.execute(
            f"SELECT * FROM communiques WHERE numero_bulletin IN ({_bmarks}) ORDER BY id",
            tuple(_bvars),
        ).fetchall()
    if not rows:
        return

    system_prompt = (
        "Tu es un expert en marchés publics burkinabè (DGCMEF).\n"
        "Structure ce communiqué officiel en JSON strict (réponds UNIQUEMENT en JSON valide)."
    )
    for row in rows:
        if not force and row["statut_extraction"] in ("VALIDE_AUTO_LLM", "VALIDE_CERTIFIE_COGNITIF"):
            stats["communiques_skipped"] += 1
            continue
        txt = (row["texte_integral"] or "").strip()
        if len(txt) < 30:
            continue
        data = llm_client.chat_json(system_prompt, txt, _COM_SCHEMA_HINT)
        if not data:
            stats["anomalies"].append({"id": row["id"], "type": "communique", "reason": "échec appel LLM"})
            continue
        if (
            not (data.get("autorite_emetteur") or "").strip()
            and not (data.get("reference_marche_lie") or "").strip()
            and not (data.get("signataire") or "").strip()
        ):
            conn.execute("DELETE FROM communiques WHERE id = ?", (row["id"],))
            conn.commit()
            continue
        conn.execute(
            """
            UPDATE communiques SET
                type_communique = COALESCE(?, type_communique),
                autorite_emetteur = COALESCE(?, autorite_emetteur),
                reference_marche_lie = COALESCE(?, reference_marche_lie),
                reference_normalisee = COALESCE(?, reference_normalisee),
                objet_marche = COALESCE(?, objet_marche),
                nouvelle_date_limite = COALESCE(?, nouvelle_date_limite),
                nouvelle_heure_limite = COALESCE(?, nouvelle_heure_limite),
                ancienne_date = COALESCE(?, ancienne_date),
                motif_action = COALESCE(?, motif_action),
                signataire = COALESCE(?, signataire),
                statut_extraction = 'VALIDE_AUTO_LLM'
            WHERE id = ?
            """,
            (
                data.get("type_communique") or None,
                data.get("autorite_emetteur") or None,
                data.get("reference_marche_lie") or None,
                data.get("reference_normalisee") or None,
                data.get("objet_marche") or None,
                data.get("nouvelle_date_limite") or None,
                data.get("nouvelle_heure_limite") or None,
                data.get("ancienne_date") or None,
                data.get("motif_action") or None,
                data.get("signataire") or None,
                row["id"],
            ),
        )
        stats["communiques_updated"] += 1


def _write_extract_hook(
    num_digits: str,
    status: str,
    stats: Dict[str, Any],
    error: Optional[str] = None,
) -> None:
    """Hook de suivi en temps réel de l'état de l'extraction (logs/extract_hook.json)."""
    try:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        hook_path = LOGS_DIR / "extract_hook.json"
        payload = {
            "bulletin": num_digits,
            "status": status,
            "avis_updated": stats.get("avis_updated", 0),
            "resultats_updated": stats.get("resultats_updated", 0),
            "communiques_updated": stats.get("communiques_updated", 0),
            "anomalies_count": len(stats.get("anomalies", [])),
            "error": error,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        hook_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:
        logger.warning("Écriture extract_hook.json ignorée (%s).", e)


def extract_bulletin(
    num: str,
    force: bool = False,
    only: Optional[str] = None,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Point d'entrée programmatique : extrait cognitivement avis/résultats/communiqués d'un bulletin."""
    num_digits = _bulletin_digits(num)
    stats: Dict[str, Any] = {
        "bulletin": num_digits,
        "skipped_no_llm": False,
        "avis_updated": 0,
        "avis_skipped": 0,
        "avis_deduped": 0,
        "avis_routed_communiques": 0,
        "resultats_updated": 0,
        "resultats_skipped": 0,
        "communiques_updated": 0,
        "communiques_skipped": 0,
        "anomalies": [],
        "llm_usage": {},
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }

    if not llm_client.available():
        logger.info("LLM non configuré, étape ignorée (bulletin N°%s).", num_digits)
        stats["skipped_no_llm"] = True
        return stats

    target_db = Path(db_path) if db_path else DEFAULT_DB
    if not target_db.exists():
        logger.warning("Base SQLite introuvable : %s", target_db)
        return stats

    conn = sqlite3.connect(target_db, timeout=30)
    conn.row_factory = sqlite3.Row
    _write_extract_hook(num_digits, "running", stats)
    try:
        if only in (None, "avis"):
            _extract_avis_for_bulletin(conn, num_digits, force, stats)
            # Par défaut, si date_limite_depot est absente, fixer à +21 jours (3 semaines)
            rows_no_dl = conn.execute(
                "SELECT id, date_parution_iso FROM annonces_avis WHERE id LIKE ? AND (date_limite_depot IS NULL OR date_limite_depot = '')",
                (f"Quotidien_N{num_digits}_avis_%",),
            ).fetchall()
            for aid, dp_iso in rows_no_dl:
                try:
                    base_dt = date.fromisoformat(dp_iso[:10]) if dp_iso else date.today()
                except ValueError:
                    base_dt = date.today()
                dl_dt = base_dt + timedelta(days=21)
                conn.execute(
                    "UPDATE annonces_avis SET date_limite_depot = ?, date_limite_depot_iso = ? WHERE id = ?",
                    (dl_dt.strftime("%d/%m/%Y"), dl_dt.isoformat(), aid),
                )
            _write_extract_hook(num_digits, "running_avis_done", stats)
        if only in (None, "resultats"):
            _extract_resultats_for_bulletin(conn, num_digits, force, stats)
            row_dp = conn.execute(
                "SELECT date_parution, date_parution_iso FROM annonces_avis WHERE id LIKE ? AND date_parution IS NOT NULL AND date_parution != '' LIMIT 1",
                (f"Quotidien_N{num_digits}_avis_%",),
            ).fetchone()
            fallback_dp = (row_dp[0] if row_dp else None) or date.today().strftime("%d/%m/%Y")
            fallback_iso = (row_dp[1] if (row_dp and row_dp[1]) else None)
            if not fallback_iso:
                m_sl = re.search(r"(\d{2})/(\d{2})/(\d{4})", fallback_dp)
                fallback_iso = f"{m_sl.group(3)}-{m_sl.group(2)}-{m_sl.group(1)}" if m_sl else date.today().isoformat()
            conn.execute(
                "UPDATE resultats_marches SET date_parution = COALESCE(NULLIF(date_parution, ''), ?), date_iso = COALESCE(NULLIF(date_iso, ''), ?) WHERE id LIKE ? OR id LIKE ?",
                (fallback_dp, fallback_iso, f"RES_N{num_digits}_u%", f"Quotidien_N_{num_digits}_res_%"),
            )
            _write_extract_hook(num_digits, "running_resultats_done", stats)
        if only in (None, "communiques"):
            _extract_communiques_for_bulletin(conn, num_digits, force, stats)
            _write_extract_hook(num_digits, "running_communiques_done", stats)
        conn.commit()
    except Exception as exc:
        conn.rollback()
        _write_extract_hook(num_digits, "error", stats, error=str(exc))
        raise
    finally:
        conn.close()

    stats["llm_usage"] = llm_client.get_stats()
    _write_extract_hook(num_digits, "done", stats)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    report_path = LOGS_DIR / f"llm_extract_{num_digits}.json"
    report_path.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info(
        "Extraction LLM N°%s terminée : avis=%d, res=%d, com=%d, anomalies=%d (tokens=%d)",
        num_digits,
        stats["avis_updated"],
        stats["resultats_updated"],
        stats["communiques_updated"],
        len(stats["anomalies"]),
        stats["llm_usage"].get("total_tokens", 0),
    )
    return stats


def main() -> int:
    parser = argparse.ArgumentParser(description="Extraction cognitive LLM d'un bulletin Quotidien DGCMEF.")
    parser.add_argument("--bulletin", required=True, help="Numéro du bulletin (ex: 4550)")
    parser.add_argument("--only", choices=["avis", "resultats", "communiques"], default=None)
    parser.add_argument("--force", action="store_true", help="Ré-extraire même les lignes déjà validées")
    parser.add_argument("--db", type=Path, default=None, help="Chemin vers la base SQLite (défaut: marches_publics_burkina.db)")
    args = parser.parse_args()

    extract_bulletin(args.bulletin, force=args.force, only=args.only, db_path=args.db)
    return 0


if __name__ == "__main__":
    sys.exit(main())
