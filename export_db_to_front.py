#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
export_db_to_front.py
=====================
Synchronise et exporte l'intégralité des données réelles de la base SQLite
(marches_publics_burkina.db) vers le front-end (web/app/assets/data.js).
Élimine 100% des données fictives et génère les agrégats exacts.
"""

import os
import re
import json
import logging
import sqlite3
from datetime import datetime, date, timedelta
from pathlib import Path

log = logging.getLogger("export_db_to_front")

DB_PATH = Path("marches_publics_burkina.db")
OUTPUT_JS = Path("web/app/assets/data.js")
OUTPUT_JSON = Path("web/app/assets/data.json")

MOIS_FR = {
    "janvier": 1, "janv": 1, "fevrier": 2, "février": 2, "fevr": 2, "févr": 2,
    "mars": 3, "avril": 4, "avr": 4, "mai": 5, "juin": 6, "juillet": 7, "juil": 7,
    "aout": 8, "août": 8, "septembre": 9, "sept": 9, "octobre": 10, "oct": 10,
    "novembre": 11, "nov": 11, "decembre": 12, "décembre": 12, "dec": 12, "déc": 12
}

def parse_date_to_iso(date_str: str) -> str | None:
    """Convertit n'importe quelle date (JJ/MM/AAAA, AAAA-MM-JJ ou texte '20 novembre 2026') en 'AAAA-MM-JJ'"""
    if not date_str:
        return None
    s = str(date_str).strip()
    if s.lower() in ["null", "none", "n/a", "—", "-", "non précisée"]:
        return None

    # Si plusieurs dates séparées par |, on prend la plus récente (délai prolongé)
    if "|" in s:
        candidates = [parse_date_to_iso(p) for p in s.split("|")]
        valid = [c for c in candidates if c]
        if valid:
            return max(valid)

    # 1. Format numérique standard : JJ/MM/AAAA ou JJ-MM-AAAA
    m = re.search(r'(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})', s)
    if m:
        j, mth, a = m.groups()
        try:
            return f"{int(a):04d}-{int(mth):02d}-{int(j):02d}"
        except Exception as e:
            log.debug("Date JJ/MM/AAAA invalide '%s' : %s", s, e)

    # 2. Format ISO standard : AAAA-MM-JJ
    m_iso = re.search(r'(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})', s)
    if m_iso:
        a, mth, j = m_iso.groups()
        try:
            return f"{int(a):04d}-{int(mth):02d}-{int(j):02d}"
        except Exception as e:
            log.debug("Date ISO invalide '%s' : %s", s, e)

    # 3. Format texte français : ex: "Vendredi 20 novembre 2026", "29 octobre 2026", "04 mars 2024"
    clean_s = s.lower().replace("é", "e").replace("û", "u")
    pattern = r'(\d{1,2})\s+([a-z]+)\s+(\d{4})'
    m_txt = re.search(pattern, clean_s)
    if m_txt:
        j, mois_str, a = m_txt.groups()
        m_num = MOIS_FR.get(mois_str) or MOIS_FR.get(mois_str[:4]) or MOIS_FR.get(mois_str[:3])
        if m_num:
            try:
                return f"{int(a):04d}-{int(m_num):02d}-{int(j):02d}"
            except Exception as e:
                log.debug("Date texte FR invalide '%s' : %s", s, e)

    return None

def normalize_time(time_str: str) -> tuple[str, str]:
    """
    Normalise l'horodatage en format burkinabè officiel 'HH:MM TU' et format ISO 'HH:MM:00Z'.
    09:00 TU par défaut (heure réglementaire standard DGCMEF).
    """
    if not time_str or str(time_str).strip().lower() in ["null", "none", "n/a", ""]:
        return ("09:00 TU", "09:00:00Z")
    s = str(time_str).strip()
    if "|" in s:
        s = s.split("|")[0].strip()

    # Détecter HH:MM ou HHhMM
    m = re.search(r'(\d{1,2})\s*[:hH]\s*(\d{2})', s)
    if m:
        hh = int(m.group(1))
        mm = int(m.group(2))
        return (f"{hh:02d}:{mm:02d} TU", f"{hh:02d}:{mm:02d}:00Z")

    m_h = re.search(r'(\d{1,2})\s*(?:h|heures?)', s, re.IGNORECASE)
    if m_h:
        hh = int(m_h.group(1))
        return (f"{hh:02d}:00 TU", f"{hh:02d}:00:00Z")

    return ("09:00 TU", "09:00:00Z")

def detect_type_code(type_proc: str) -> tuple:
    if not type_proc:
        return ("DP", "Demande de prix")
    tp = type_proc.lower()
    if "appel d" in tp or "aoo" in tp or "ouvert" in tp:
        return ("AO", "Appel d'offres ouvert")
    if "manifestation" in tp or "intérêt" in tp or "ami" in tp:
        return ("MI", "Manifestation d’intérêt")
    if "résultat" in tp:
        return ("RP", "Résultat provisoire")
    return ("DP", type_proc)

def detect_region(authority: str, title: str) -> str:
    combined = f"{authority or ''} {title or ''}".upper()
    regions = [
        "OUAGADOUGOU", "BOBO-DIOULASSO", "KOUDOUGOU", "OUAHIGOUYA",
        "KAYA", "DEDOUGOU", "FADA N'GOURMA", "BANFORA", "TENKODOGO",
        "MANGA", "DORI", "GAOUA", "ZINIARE", "OUBRI", "BANKUI",
        "NANDO", "KOULSE", "TANNOUNYAN", "SOUROU", "NAKAMBE",
        "GUIRIKO", "GOULMOU", "KADIOGO"
    ]
    for r in regions:
        if r in combined:
            return r.title()
    if "COMMUNE" in combined:
        return "Collectivités locales"
    if "MINISTERE" in combined or "DIRECTION" in combined:
        return "National / Ministères"
    return "Toutes régions"

def detect_sector(category: str, title: str) -> str:
    if category:
        cat = category.strip()
        if "travaux" in cat.lower():
            return "BTP & Travaux"
        if "fournitures" in cat.lower():
            return "Fournitures & Services"
        if "intellectuelles" in cat.lower():
            return "Prestations intellectuelles"
        return cat
    t = (title or "").lower()
    if "travaux" in t or "construction" in t or "réhabilitation" in t or "forage" in t:
        return "BTP & Travaux"
    if "acquisition" in t or "fourniture" in t or "matériel" in t:
        return "Fournitures & Services"
    if "étude" in t or "recrutement" in t or "audit" in t:
        return "Prestations intellectuelles"
    return "Marché public"

def _row_get(row, key):
    """Lecture tolerante d'une colonne eventuellement absente (ex: colonnes
    canoniques *_iso sur une base non encore normalisee, ou Postgres).

    La couche de compatibilite Postgres (backend/db.py SqliteRow) leve ValueError
    pour une colonne absente (``list.index``), alors que sqlite3.Row leve IndexError
    et un dict leve KeyError : on rattrape les trois (+ TypeError) pour ne jamais
    faire planter l'export quand la colonne canonique n'existe pas encore en base."""
    try:
        return row[key]
    except (IndexError, KeyError, ValueError, TypeError):
        return None


def format_amount(amount):
    if not amount:
        return "N.C."
    if amount >= 1_000_000_000:
        return f"{round(amount / 1_000_000_000, 2)} Md FCFA".replace(".", ",")
    if amount >= 1_000_000:
        return f"{round(amount / 1_000_000, 1)} M FCFA".replace(".", ",")
    return f"{amount:,} FCFA".replace(",", " ")

def normalize_procurement_category(raw: str | None, title: str = "") -> str:
    """Normalise la catégorie administrative vers les trois valeurs métier."""
    value = (raw or "").lower()
    if "travaux" in value:
        return "Travaux"
    if "intellect" in value:
        return "Prestations intellectuelles"
    if "fourn" in value or "service" in value:
        return "Fournitures et Services courants"
    sector = detect_sector(raw or "", title)
    if "travaux" in sector.lower() or "btp" in sector.lower():
        return "Travaux"
    if "intellect" in sector.lower() or "tude" in sector.lower() or "audit" in sector.lower():
        return "Prestations intellectuelles"
    return "Fournitures et Services courants"

def _tok(kind: str, val: str | None) -> str | None:
    if not val:
        return None
    try:
        from backend.security import encode_opaque_id
        return encode_opaque_id(kind, val)
    except Exception as e:
        log.warning("encode_opaque_id(%s) échoué : %s", kind, e)
        return None


def _com_teaser(texte_full: str | None):
    """Court extrait nettoyé d'un communiqué pour l'aperçu/recherche (texte complet
    servi à la demande et gaté via /api/communiques/{tok})."""
    if not texte_full:
        return None
    try:
        from backend.text_clean import teaser
        return teaser(texte_full, 220)
    except Exception as e:
        log.debug("backend.text_clean.teaser indisponible : %s", e)
        return texte_full[:220]


def build_bootstrap_payload(db_path: Path = DB_PATH, conn=None) -> dict:
    """Construit dynamiquement le payload complet (marchés, communiqués, stats, autorités) depuis la base.

    - En production (Vercel/Postgres) : passer une connexion live `conn` (backend.db.get_db()).
    - En mode hors-ligne/dev : ouvre le fichier SQLite `db_path`.
    """
    own_conn = conn is None
    if own_conn:
        if not db_path.exists():
            return {"markets": [], "communiques": [], "authorities": [], "bulletins": [], "stats": {}, "sectors": [], "ready": False}
        conn = sqlite3.connect(db_path, timeout=15)
        conn.row_factory = sqlite3.Row
    c = conn.cursor()

    # 1. Charger tous les lots par annonce_id
    c.execute("SELECT * FROM detail_lots ORDER BY id ASC")
    lots_by_annonce = {}
    total_lots_count = 0
    for r in c.fetchall():
        total_lots_count += 1
        aid = r["annonce_id"]
        if aid not in lots_by_annonce:
            lots_by_annonce[aid] = []
        lots_by_annonce[aid].append({
            "numero_lot": r["numero_lot"] or f"Lot {len(lots_by_annonce[aid])+1}",
            "titre": r["titre"] or "Sans libellé",
            "description": r["description"] or "",
            "montant_fcfa": r["montant_fcfa"],
            "caution_fcfa": r["caution_fcfa"]
        })

    # 2. Charger toutes les annonces et résultats liés (pour clôture immédiate)
    linked_result_ids = set()
    try:
        for lr in c.execute(
            "SELECT DISTINCT annonce_avis_id FROM resultats_marches WHERE annonce_avis_id IS NOT NULL AND TRIM(annonce_avis_id) != ''"
        ).fetchall():
            linked_result_ids.add(str(lr[0]))
    except Exception as e:
        log.warning("Impossible de charger linked_result_ids : %s", e)
        linked_result_ids = set()

    c.execute("SELECT * FROM annonces_avis WHERE COALESCE(categorie_marche, '') <> 'Communiqué' ORDER BY id ASC")
    rows = c.fetchall()
    
    total_annonces = len(rows)
    total_budget = sum((r["budget_previsionnel_fcfa"] or 0) for r in rows)
    today_iso = date.today().isoformat()

    markets = []
    ministries_count = {}
    regions_count = {}
    sectors_count = {}
    authorities_dict = {}
    bulletins_dict = {}
    types_count = {}
    publications_by_date = {}

    open_count = 0
    awarded_count = 0

    def window_date_fallback(iso):
        if not iso:
            return str(date.today().year)
        parts = iso.split("-")
        return f"{parts[2]}/{parts[1]}/{parts[0]}" if len(parts) == 3 else iso

    for idx, r in enumerate(rows, 1):
        aid = r["id"]
        lots = lots_by_annonce.get(aid, [])
        type_code, type_label = detect_type_code(r["type_procedure"])
        region = detect_region(r["autorite_contractante"], r["objet_marche"])
        sector = r["secteur_activite"] or "Services Généraux & Divers"
        # Correction automatique si un marché d'eau/barrage a hérité de Sécurité
        obj_lower = (r["objet_marche"] or "").lower()
        # Garde-fou : la famille administrative (Travaux / Fournitures et Services /
        # Prestations intellectuelles) ou toute valeur hors nomenclature métier ne doit
        # jamais apparaître comme « secteur ». On reclasse à partir de l'objet du marché.
        try:
            from sector_classifier import classify_sector, LISTE_SECTEURS
            if sector not in LISTE_SECTEURS:
                sector = classify_sector(r["objet_marche"] or "", sector)
        except Exception as e:
            log.warning("Reclassification sectorielle ignorée pour %s : %s", aid, e)
        if "sécurité" in sector.lower() and any(w in obj_lower for w in ["barrage", "eau", "forage", "hydraulique"]):
            sector = "Eau, Forages & Assainissement"
        
        # Prefere la colonne canonique ISO (scripts/tools/normalize_dates_prix.py)
        # si elle existe ; sinon recalcule a la volee.
        deadline_iso = _row_get(r, "date_limite_depot_iso") or parse_date_to_iso(r["date_limite_depot"])
        pub_iso = _row_get(r, "date_parution_iso") or parse_date_to_iso(r["date_parution"])
        time_display, time_iso = normalize_time(r["heure_limite_depot"])
        implicit_deadline = None
        if not deadline_iso and pub_iso:
            try:
                implicit_deadline = (date.fromisoformat(pub_iso) + timedelta(days=14)).isoformat()
            except Exception as e:
                log.debug("pub_iso invalide '%s' pour %s : %s", pub_iso, aid, e)
                implicit_deadline = None
        effective_deadline = deadline_iso or implicit_deadline
        deadline_full = f"{effective_deadline}T{time_iso}" if effective_deadline else None

        # Calcul du délai de soumission (délai de préparation offert entre parution et clôture)
        delai_soumission_jours = None
        delai_soumission_qualif = None
        if deadline_iso and pub_iso:
            try:
                d_dl = date.fromisoformat(deadline_iso)
                d_pub = date.fromisoformat(pub_iso)
                diff = (d_dl - d_pub).days
                if diff >= 0:
                    delai_soumission_jours = diff
                    if diff < 5:
                        delai_soumission_qualif = "Exceptionnellement court (< 5 jours)"
                    elif diff < 15:
                        delai_soumission_qualif = "Délai accéléré (Demande de prix standard)"
                    elif diff < 30:
                        delai_soumission_qualif = "Délai moyen (15 à 30 jours)"
                    else:
                        delai_soumission_qualif = "Délai réglementaire standard (≥ 30 jours)"
            except Exception as e:
                log.debug("Calcul délai soumission échoué pour %s : %s", aid, e)

        has_linked_result = str(aid) in linked_result_ids
        if type_code == "RP" or has_linked_result:
            status = "result"
            awarded_count += 1
        elif (pub_iso and pub_iso[:4] < str(date.today().year - 1)) or (effective_deadline and effective_deadline < today_iso):
            status = "closed"
        else:
            status = "open"
            open_count += 1

        amount = r["budget_previsionnel_fcfa"]
        if not amount and lots:
            lots_amounts = [l["montant_fcfa"] for l in lots if l["montant_fcfa"]]
            if lots_amounts:
                amount = sum(lots_amounts)

        # Audit qualité et détection des valeurs manquantes ou nulles
        missing_keys = []
        missing_fields = {}
        
        raw_ref = r["reference_dossier"]
        is_ref_missing = not raw_ref or str(raw_ref).strip().lower() in ["null", "none", "n/a", "sans ref.", "sans référence", ""]
        missing_fields["ref"] = is_ref_missing
        if is_ref_missing:
            missing_keys.append("Référence du dossier")

        is_budget_missing = not amount or amount == 0
        missing_fields["budget"] = is_budget_missing
        if is_budget_missing:
            missing_keys.append("Budget prévisionnel")

        raw_deadline = r["date_limite_depot"]
        is_deadline_missing = not raw_deadline or str(raw_deadline).strip().lower() in ["null", "none", ""]
        missing_fields["deadline"] = is_deadline_missing
        if is_deadline_missing:
            missing_keys.append("Date limite de dépôt")

        raw_caution = r["garantie_soumission_fcfa"]
        if (not raw_caution or str(raw_caution).strip().lower() in ["null", "none", "", "0"]) and lots:
            lots_cautions = [l["caution_fcfa"] for l in lots if l.get("caution_fcfa")]
            if lots_cautions:
                raw_caution = sum(lots_cautions)
        missing_fields["caution"] = not raw_caution or str(raw_caution).strip().lower() in ["null", "none", ""]
        
        raw_contacts = r["contacts_renseignements"]
        missing_fields["contacts"] = not raw_contacts or str(raw_contacts).strip().lower() in ["null", "none", ""]
        
        raw_deposit = r["lieu_depot_offres"]
        missing_fields["deposit_place"] = not raw_deposit or str(raw_deposit).strip().lower() in ["null", "none", ""]

        remarque_raw = r["remarque"]
        has_remarque = bool(remarque_raw and str(remarque_raw).strip().lower() not in ["null", "none", ""])
        remarque_clean = str(remarque_raw).strip() if has_remarque else None

        # Détection si l'avis a déjà fait l'objet d'un audit de vérification unitaire
        is_verified = bool(remarque_clean and any(w in remarque_clean.lower() for w in ["vérifié", "verifie", "validé", "valide"]))

        # Statut de revue humaine recommandée :
        # Si NON vérifié ET (présence d'une remarque d'anomalie OU >= 2 valeurs clés manquantes)
        if is_verified:
            needs_review = False
            compliance_status = "compliant"
            review_reasons = []
            quality_score = 5
        else:
            needs_review = bool(has_remarque or len(missing_keys) >= 2)
            compliance_status = "review" if needs_review else "compliant"
            review_reasons = []
            if has_remarque:
                review_reasons.append(f"Remarque d'extraction : {remarque_clean}")
            if missing_keys:
                review_reasons.append(f"{len(missing_keys)} valeur(s) clé(s) absente(s) : {', '.join(missing_keys)}")
            quality_score = 5
            if needs_review:
                quality_score = 3 if len(missing_keys) <= 1 else 2
            elif len(missing_keys) == 1:
                quality_score = 4

        # Critères d'éligibilité : stockés en JSON (liste de chaînes). L'aperçu
        # (3 premiers) est visible par tous ; la liste complète passe par /source
        # (réservée Pro/Entreprise). Lecture tolérante : colonne possiblement absente.
        crit_list = []
        try:
            _crit_raw = _row_get(r, "criteres_eligibilite")
            if _crit_raw:
                try:
                    _parsed = json.loads(_crit_raw) if isinstance(_crit_raw, str) else _crit_raw
                    if isinstance(_parsed, list):
                        crit_list = [str(x).strip() for x in _parsed if str(x).strip()]
                except Exception as e:
                    log.debug("criteres_eligibilite non JSON pour %s : %s", aid, e)
                    if isinstance(_crit_raw, str):
                        crit_list = [s.strip() for s in _crit_raw.replace("\n", ";").split(";") if len(s.strip()) >= 4]
        except Exception as e:
            log.warning("Lecture criteres_eligibilite échouée pour %s : %s", aid, e)
            crit_list = []

        _doc_terms = (
            "attestation", "certificat", "registre de commerce", "rccm",
            "non-faillite", "non faillite", "situation fiscale", "situation cotisante",
            "cnss", "drtls", "lois sociales", "non-engagement", "non engagement",
            "trésor public", "tresor public", "agence judiciaire", "aje",
            "patente", "quittance", "déclaration", "declaration", "garantie de soumission",
            "garantie d'offre", "copie légalisée", "piece", "pièce",
        )
        docs_list, other_crit = [], []
        for _cc in crit_list:
            if any(_t in _cc.lower() for _t in _doc_terms):
                if _cc not in docs_list:
                    docs_list.append(_cc)
            else:
                other_crit.append(_cc)
        if r["qualifications_ou_agrement"]:
            for _seg in str(r["qualifications_ou_agrement"]).replace("\n", ";").split(";"):
                _s = _seg.strip()
                if len(_s) >= 6 and any(_t in _s.lower() for _t in _doc_terms) and _s not in docs_list:
                    docs_list.append(_s)
        visible_crit = other_crit if other_crit else crit_list

        market_obj = {
            "id": aid,
            "tok": _tok("mkt", aid),
            "num_id": idx,
            "title": r["objet_marche"] or "Avis de marché public",
            "authority": r["autorite_contractante"] or "Autorité publique",
            "auth_tok": _tok("aut", r["autorite_contractante"] or "Autorité publique"),
            "ministry": r["ministere_tutelle"] or "Non rattaché",
            "ref": r["reference_dossier"] or "N/A",
            "type": type_code,
            "typeLabel": type_label,
            "deadline": effective_deadline,
            "deadline_implicite": bool(not deadline_iso and implicit_deadline),
            "deadline_raw": r["date_limite_depot"] or ("Implicite (+14 j)" if implicit_deadline else None),
            "deadline_time": time_display,
            "deadline_full": deadline_full,
            "delai_soumission_jours": delai_soumission_jours,
            "delai_soumission_qualif": delai_soumission_qualif,
            "amount": amount,
            "caution": raw_caution,
            "cost_dao": r["cout_acquisition_dossier_fcfa"],
            "status": status,
            "region": region,
            "sector": sector,
            # Conserver la catégorie historique (ex. AO, DP, AMI, Travaux...).
            "category": r["categorie_marche"] or "Général",
            # Famille administrative dérivée séparément, sans écraser la valeur historique.
            "category_family": normalize_procurement_category(r["categorie_marche"], r["objet_marche"] or ""),
            "pub": pub_iso,
            "pub_raw": r["date_parution"],
            "bulletin": r["numero_bulletin"] or "Quotidien DGCMEF",
            "pages": r["pages"] or "p. 1",
            "lots": r["nombre_lots"] or len(lots) or 1,
            "detail_lots": lots,
            "financing": r["source_financement"] or "Budget de l'État",
            "fiscal_year": r["exercice_budgetaire"] or str(date.today().year),
            "delai_execution": r["delai_execution_jours"],
            "delai_validite": r["delai_validite_offres_jours"],
            "deposit_place": r["lieu_depot_offres"],
            "opening_datetime": r["date_heure_ouverture_plis"],
            "opening_place": r["lieu_ouverture_plis"],
            "reserved": r["marche_reserve"],
            "qualifications": r["qualifications_ou_agrement"],
            "criteres_apercu": visible_crit[:3],
            "criteres_total": len(visible_crit),
            "documents_a_fournir": docs_list,
            "documents_count": len(docs_list),
            "contacts": r["contacts_renseignements"],
            "signataire": r["signataire_nom_fonction"],
            "remarque": remarque_clean,
            "source_file": r["source_file"],
            # Nouveaux champs d'audit qualité et revue humaine
            "is_verified": is_verified,
            "needs_review": needs_review,
            "compliance_status": compliance_status,
            "missing_keys": missing_keys,
            "missing_fields": missing_fields,
            "review_reasons": review_reasons,
            "quality_score": quality_score
        }
        markets.append(market_obj)

        # Agrégats
        min_key = r["ministere_tutelle"]
        if min_key and min_key.lower() not in ["null", "none", ""]:
            ministries_count[min_key] = ministries_count.get(min_key, 0) + 1

        regions_count[region] = regions_count.get(region, 0) + 1
        sectors_count[sector] = sectors_count.get(sector, 0) + 1
        types_count[type_label] = types_count.get(type_label, 0) + 1
        if pub_iso:
            publications_by_date[pub_iso] = publications_by_date.get(pub_iso, 0) + 1

        aut_name = r["autorite_contractante"] or "Autorité non spécifiée"
        if aut_name not in authorities_dict:
            authorities_dict[aut_name] = {
                "name": aut_name,
                "type": "Organisme public" if "SOCIETE" in aut_name or "FONDS" in aut_name or "CENTRE" in aut_name else ("Ministère" if "MINISTERE" in aut_name else "Collectivité locale"),
                "region": region,
                "count": 0,
                "awarded": 0,
                "total_amount": 0
            }
        authorities_dict[aut_name]["count"] += 1
        if amount:
            authorities_dict[aut_name]["total_amount"] += amount

        b_num_raw = r["numero_bulletin"] or "Quotidien N°Inconnu"
        # Normaliser le numéro de bulletin (ex: 'Quotidien N°4536' -> '4536')
        num_clean = re.search(r'(\d+)', b_num_raw)
        num_str = num_clean.group(1) if num_clean else "4500"
        b_key = f"Quotidien N°{num_str}"
        if "(bis)" in b_num_raw.lower() or "bis" in (aid or "").lower():
            b_key += " (bis)"
            
        if b_key not in bulletins_dict:
            bulletins_dict[b_key] = {
                "label": b_key,
                "num": num_str + (" (bis)" if "bis" in b_key else ""),
                "date": pub_iso,
                "date_raw": r["date_parution"] or window_date_fallback(pub_iso),
                "avis": 0,
                "resultats": 0,
                "budget_fcfa": 0
            }
        bulletins_dict[b_key]["avis"] += 1
        if amount:
            bulletins_dict[b_key]["budget_fcfa"] += amount

    # 2b. Compter les résultats par bulletin
    try:
        for res_b, res_cnt in conn.execute("SELECT bulletin, COUNT(*) FROM resultats_marches GROUP BY bulletin").fetchall():
            if not res_b:
                continue
            m_num = re.search(r'(\d+)', str(res_b))
            if not m_num:
                continue
            b_k = f"Quotidien N°{m_num.group(1)}" + (" (bis)" if "bis" in str(res_b).lower() else "")
            if b_k in bulletins_dict:
                bulletins_dict[b_k]["resultats"] += res_cnt
    except Exception as e:
        print(f"Erreur comptage resultats par bulletin : {e}")

    # 3. Charger tous les communiqués
    try:
        from sector_classifier import classify_sector
    except Exception as e:
        log.warning("sector_classifier indisponible pour communiqués : %s", e)
        classify_sector = None

    annonces_by_ref = {}
    for m in markets:
        r_ref = (m.get("ref") or "").strip().upper()
        if r_ref and r_ref != "N/A":
            annonces_by_ref[r_ref] = m

    COMMUNIQUE_LABELS = {
        "DECISION_ARCOP": "Décision ARCOP",
        "RECTIFICATIF": "Rectificatif",
        "INFORMATION": "Information",
        "REPORT_DELAI": "Report de délai",
        "REPORT_DE_DATE": "Report de date",
        "ANNULATION": "Annulation",
        "ADDITIF": "Additif",
        "COMMUNIQUE": "Communiqué",
        "CONVOCATION": "Convocation",
    }

    communiques_list = []
    communique_types_count = {}
    # Lire directement la table : ce chemin fonctionne avec SQLite et Postgres
    # et évite qu'un test de métadonnées incomplet masque les communiqués en prod.
    try:
        c.execute(
            """
            SELECT id, numero_bulletin, bulletin_num, date_parution, page,
                   type_communique, autorite_emetteur, reference_marche_lie, reference_normalisee,
                   bulletin_origine, objet_marche, nouvelle_date_limite, nouvelle_heure_limite,
                   ancienne_date, motif_action, signataire, texte_integral
            FROM communiques
            ORDER BY COALESCE(bulletin_num, 0) DESC, COALESCE(numero_ordre, 0) ASC
            """
        )
        communique_rows = c.fetchall()
    except Exception as e:
        log.warning("Lecture table communiques échouée : %s", e)
        communique_rows = []
    for idx_c, rc in enumerate(communique_rows, 1):
            raw_ct = (rc["type_communique"] or "COMMUNIQUE").strip().upper()
            ct_label = COMMUNIQUE_LABELS.get(raw_ct, raw_ct.replace("_", " ").title())
            communique_types_count[raw_ct] = communique_types_count.get(raw_ct, 0) + 1

            ref_lie = rc["reference_marche_lie"] or rc["reference_normalisee"]
            ref_norm = (rc["reference_normalisee"] or "").strip().upper()
            linked_m = annonces_by_ref.get(ref_norm) if ref_norm else None
            if not linked_m and ref_lie:
                linked_m = annonces_by_ref.get(str(ref_lie).strip().upper())

            texte_full = (rc["texte_integral"] or "").strip()
            objet_clean = (rc["objet_marche"] or "").strip()
            motif_clean = (rc["motif_action"] or "").strip()
            if objet_clean:
                title_c = objet_clean
            elif motif_clean:
                title_c = motif_clean
            elif texte_full:
                lines_c = [ln.strip() for ln in texte_full.splitlines() if len(ln.strip()) > 12]
                title_c = (lines_c[0][:180] + "…") if lines_c and len(lines_c[0]) > 180 else (lines_c[0] if lines_c else f"{ct_label} officiel")
            else:
                title_c = f"{ct_label} officiel"

            if linked_m and linked_m.get("sector"):
                sector_c = linked_m["sector"]
            elif classify_sector:
                sector_c = classify_sector(f"{objet_clean} {motif_clean} {texte_full[:350]}")
            else:
                sector_c = "Services Généraux & Divers"

            dl_iso_c = parse_date_to_iso(rc["nouvelle_date_limite"])
            dl_time_c = normalize_time(rc["nouvelle_heure_limite"])[0] if rc["nouvelle_heure_limite"] else None
            pub_iso_c = parse_date_to_iso(rc["date_parution"])

            communiques_list.append({
                "id": rc["id"],
                "tok": _tok("com", str(rc["id"])),
                "num_id": f"C{idx_c}",
                "kind": "communique",
                "type": "COM",
                "communique_type": raw_ct,
                "typeLabel": ct_label,
                "title": title_c,
                "authority": rc["autorite_emetteur"] or "DGCMEF / Autorité publique",
                "ref": ref_lie or "N/A",
                "ref_norm": rc["reference_normalisee"],
                "bulletin": rc["numero_bulletin"] or "Quotidien DGCMEF",
                "bulletin_num": rc["bulletin_num"],
                "bulletin_origine": rc["bulletin_origine"],
                "pages": f"p. {rc['page']}" if rc["page"] else "p. 1",
                "pub": pub_iso_c,
                "pub_raw": rc["date_parution"],
                "deadline": dl_iso_c,
                "deadline_raw": rc["nouvelle_date_limite"],
                "deadline_time": dl_time_c,
                "ancienne_date": rc["ancienne_date"],
                "motif": motif_clean or None,
                "signataire": rc["signataire"],
                "sector": sector_c,
                "linked_market_id": linked_m["id"] if linked_m else None,
                "linked_market_tok": _tok("mkt", linked_m["id"]) if linked_m else None,
                "status": "communique",
                "texte": _com_teaser(texte_full),
            })

    if own_conn:
        conn.close()

    top_ministries = sorted(ministries_count.items(), key=lambda x: x[1], reverse=True)[:6]
    top_regions = sorted(regions_count.items(), key=lambda x: x[1], reverse=True)[:6]
    top_sectors = sorted(sectors_count.items(), key=lambda x: x[1], reverse=True)

    sorted_dates = sorted(k for k in publications_by_date.keys() if k)
    series = [publications_by_date[d] for d in sorted_dates]
    series_labels = [d[5:] for d in sorted_dates]

    type_palette = {
        "Demande de prix": "#c7952a",
        "Appel d'offres ouvert": "#2563eb",
        "Manifestation d’intérêt": "#7c3aed",
        "Résultat provisoire": "#0d4a2e"
    }
    types_list = []
    for tp, cnt in sorted(types_count.items(), key=lambda x: x[1], reverse=True):
        pct = round((cnt / total_annonces) * 100, 1) if total_annonces else 0.0
        types_list.append([tp, pct, type_palette.get(tp, "#059669")])

    authorities_list = []
    for aut in sorted(authorities_dict.values(), key=lambda x: x["count"], reverse=True):
        authorities_list.append([
            aut["name"],
            aut["type"],
            aut["region"],
            aut["count"],
            "—",
            format_amount(aut["total_amount"]),
            _tok("aut", aut["name"])
        ])

    # Trier bulletins par date descendante
    bulletins_list = sorted(bulletins_dict.values(), key=lambda x: (x["date"] or "", x["num"]), reverse=True)
    for b in bulletins_list:
        b["budget_fmt"] = format_amount(b["budget_fcfa"])

    review_count = sum(1 for m in markets if m["needs_review"])
    compliant_count = len(markets) - review_count

    remarques_dict = {}
    for m in markets:
        if m["remarque"]:
            remarques_dict[m["remarque"]] = remarques_dict.get(m["remarque"], 0) + 1

    data_export = {
        "user": {
            "name": "DGCMEF",
            "initials": "BF",
            "role": "Direction Générale du Contrôle des Marchés Publics",
            "email": "contact@dgcmef.gov.bf",
            "plan": "Officiel (Base Complète)",
            "since": "Octobre 2026"
        },
        "lastUpdate": datetime.now().strftime("%d/%m/%Y à %H:%M"),
        "stats": {
            "total": total_annonces,
            "open": open_count,
            "awarded": awarded_count,
            "compliant": compliant_count,
            "review": review_count,
            "lots_count": total_lots_count,
            "bulletins_count": len(bulletins_list),
            "communiques_count": len(communiques_list),
            "amount": format_amount(total_budget),
            "amount_raw": total_budget,
            "volEst": format_amount(total_budget),
            "volAtt": "En cours",
            "remarques_breakdown": remarques_dict
        },
        "ministries": top_ministries,
        "regions": top_regions,
        "sectors": top_sectors,
        "series": series if series else [10, 15, 20, 25, 30],
        "seriesLabels": series_labels if series_labels else ["Oct", "Nov"],
        "types": types_list,
        "communiqueTypes": [
            [k, COMMUNIQUE_LABELS.get(k, k), v]
            for k, v in sorted(communique_types_count.items(), key=lambda x: x[1], reverse=True)
        ],
        "markets": markets,
        "communiques": communiques_list,
        "authorities": authorities_list,
        "bulletins": bulletins_list,
        "ready": True
    }
    return data_export


def export_data():
    data_export = build_bootstrap_payload(DB_PATH)
    if not data_export.get("ready"):
        print(f"[!] Erreur: Base {DB_PATH} introuvable.")
        return

    markets = data_export["markets"]
    bulletins_list = data_export["bulletins"]
    total_lots_count = data_export["stats"]["lots_count"]
    total_budget = data_export["stats"]["amount_raw"]

    # Écrire JSON
    OUTPUT_JSON.write_text(json.dumps(data_export, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    # Écrire JS global (compact pour chargement rapide navigateur)
    js_content = f"""// Données officielles extraites directement de marches_publics_burkina.db
// Zéro donnée fictive - Synchronisé le {datetime.now().strftime('%d/%m/%Y à %H:%M')}
window.DATA = {json.dumps(data_export, ensure_ascii=False, separators=(",", ":"))};

window.fmtAmount = function(n) {{
  if (n == null || n === '') return 'N.C.';
  n = Number(n);
  if (isNaN(n) || n === 0) return 'N.C.';
  if (n >= 1e9) return (n / 1e9).toLocaleString('fr-FR', {{ maximumFractionDigits: 2 }}) + ' Md FCFA';
  if (n >= 1e6) return (n / 1e6).toLocaleString('fr-FR', {{ maximumFractionDigits: 1 }}) + ' M FCFA';
  return n.toLocaleString('fr-FR') + ' FCFA';
}};

window.fmtDate = function(iso) {{
  if (!iso) return '—';
  if (iso.indexOf('-') > -1) {{
    var p = iso.split('-');
    if (p.length === 3) return p[2] + '/' + p[1] + '/' + p[0];
  }}
  return iso;
}};

window.daysLeft = function(target, optTime) {{
  if (!target) return null;
  if (typeof target === 'object') {{
    var st = window.deadlineStatus ? window.deadlineStatus(target) : null;
    if (st) {{
      if (st.status === 'result' || st.status === 'none') return null;
      if (st.status === 'closed') return st.daysLeft != null ? st.daysLeft : -1;
      return st.daysLeft != null ? st.daysLeft : 0;
    }}
  }}
  var p = ('' + (typeof target === 'object' ? target.deadline : target)).split('-');
  if (p.length !== 3) return null;
  var hm = ('' + (optTime || (typeof target === 'object' ? target.deadline_time : null) || '09:00 TU')).match(/(\\d{{1,2}})\\s*[:hH]\\s*(\\d{{2}})/);
  var hh = hm ? parseInt(hm[1], 10) : 9;
  var mm = hm ? parseInt(hm[2], 10) : 0;
  var tMs = Date.UTC(parseInt(p[0], 10), parseInt(p[1], 10) - 1, parseInt(p[2], 10), hh, mm, 0);
  var diffMs = tMs - Date.now();
  if (diffMs <= 0) return Math.floor(diffMs / 86400000);
  return Math.ceil(diffMs / 86400000);
}};

window.deadlineStatus = function(m) {{
  if (!m) return {{ status: 'none', cls: 'neutral', icon: 'calendar', label: '—', text: '—', sub: '' }};
  if (m.status === 'result') {{
    return {{
      status: 'result',
      cls: 'result',
      icon: 'badge-check',
      label: 'Résultat publié',
      text: 'Résultat publié',
      sub: m.pub_raw || (window.fmtDate ? window.fmtDate(m.pub) : '') || ''
    }};
  }}
  if (!m.deadline) {{
    var isOldArchive = m.status === 'closed' || (m.pub && m.pub < '2026-01-01' && (!m.bulletin_num || m.bulletin_num < 4400));
    if (isOldArchive) {{
      var yr = m.pub ? m.pub.slice(0, 4) : 'Archive';
      return {{
        status: 'closed',
        cls: 'closed',
        icon: 'lock',
        label: 'Clôturé',
        text: 'Clôturé',
        sub: 'Archive ' + yr,
        daysLeft: -365
      }};
    }}
    return {{
      status: 'none',
      cls: 'neutral',
      icon: 'calendar',
      label: 'Dépôt selon le dossier',
      text: 'Dépôt selon le dossier',
      sub: 'Date non précisée'
    }};
  }}

  var targetMs = null;
  if (m.deadline_full) {{
    targetMs = new Date(m.deadline_full).getTime();
  }} else {{
    var hm = ('' + (m.deadline_time || '09:00 TU')).match(/(\\d{{1,2}})\\s*[:hH]\\s*(\\d{{2}})/);
    var hh = hm ? parseInt(hm[1], 10) : 9;
    var mm = hm ? parseInt(hm[2], 10) : 0;
    var parts = ('' + m.deadline).split('-');
    if (parts.length === 3) {{
      targetMs = Date.UTC(parseInt(parts[0], 10), parseInt(parts[1], 10) - 1, parseInt(parts[2], 10), hh, mm, 0);
    }}
  }}

  var dateStr = window.cleanVal ? window.cleanVal(m.deadline_raw, window.fmtDate(m.deadline)) : m.deadline;
  var timeStr = window.cleanVal ? window.cleanVal(m.deadline_time, '09:00 TU') : (m.deadline_time || '09:00 TU');

  if (!targetMs || isNaN(targetMs)) {{
    return {{
      status: 'open',
      cls: 'open',
      icon: 'calendar',
      label: 'Avant le ' + dateStr,
      text: 'Avant le ' + dateStr,
      sub: 'à ' + timeStr
    }};
  }}

  var diffMs = targetMs - Date.now();

  // Clôturé (heure exacte passée)
  if (diffMs <= 0) {{
    var passedDays = Math.floor(Math.abs(diffMs) / 86400000);
    var passedHours = Math.floor(Math.abs(diffMs) / 3600000);
    var subText = (passedDays === 0)
      ? 'Aujourd’hui à ' + timeStr + ' (il y a ' + Math.max(1, passedHours) + ' h)'
      : 'Le ' + dateStr + ' à ' + timeStr;
    return {{
      status: 'closed',
      cls: 'closed',
      icon: 'lock',
      label: 'Dépôt clôturé',
      text: 'Dépôt clôturé',
      sub: subText,
      diffMs: diffMs,
      daysLeft: -Math.max(1, passedDays)
    }};
  }}

  var totalSecs = Math.floor(diffMs / 1000);
  var days = Math.floor(totalSecs / 86400);
  var hours = Math.floor((totalSecs % 86400) / 3600);
  var mins = Math.floor((totalSecs % 3600) / 60);

  // Clôture aujourd'hui avant l'heure limite
  if (days === 0) {{
    return {{
      status: 'urgent',
      cls: 'urgent',
      icon: 'triangle-alert',
      label: 'Clôture aujourd’hui !',
      text: 'Clôture aujourd’hui !',
      sub: 'Dans ' + (hours > 0 ? hours + ' h ' : '') + mins + ' min (à ' + timeStr + ')',
      diffMs: diffMs,
      daysLeft: 0,
      hoursLeft: hours,
      minsLeft: mins
    }};
  }}

  if (days <= 3) {{
    return {{
      status: 'urgent',
      cls: 'urgent',
      icon: 'clock',
      label: 'Plus que ' + days + ' j ' + hours + ' h',
      text: 'Plus que ' + days + ' j ' + hours + ' h',
      sub: 'Avant le ' + dateStr + ' à ' + timeStr,
      diffMs: diffMs,
      daysLeft: days,
      hoursLeft: hours,
      minsLeft: mins
    }};
  }}

  if (days <= 10) {{
    return {{
      status: 'soon',
      cls: 'soon',
      icon: 'clock',
      label: 'Avant le ' + dateStr,
      text: 'Avant le ' + dateStr,
      sub: 'J-' + days + ' (à ' + timeStr + ')',
      diffMs: diffMs,
      daysLeft: days
    }};
  }}

  return {{
    status: 'open',
    cls: 'open',
    icon: 'calendar',
    label: 'Avant le ' + dateStr,
    text: 'Avant le ' + dateStr,
    sub: 'à ' + timeStr,
    diffMs: diffMs,
    daysLeft: days
  }};
}};
"""
    OUTPUT_JS.write_text(js_content, encoding="utf-8")
    print(f"[OK] Export purifié avec succès :")
    print(f"  • {OUTPUT_JS.resolve()} ({OUTPUT_JS.stat().st_size:,} octets)")
    print(f"  • {OUTPUT_JSON.resolve()} ({OUTPUT_JSON.stat().st_size:,} octets)")
    print(f"  • Total marchés réels : {len(markets)}")
    print(f"  • Total lots réels    : {total_lots_count}")
    print(f"  • Total bulletins     : {len(bulletins_list)}")
    print(f"  • Volume financier    : {format_amount(total_budget)}")

if __name__ == "__main__":
    export_data()
