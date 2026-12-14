#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backend/plans.py
================
SOURCE DE VÉRITÉ des offres (tiers) du SaaS Veille BF.

Prix PROVISOIRES — ajustez librement ici (ou en base via migrate_saas.py).
Les capacités (`features`) sont vérifiées côté serveur (deps.require_feature)
et reflétées côté front.
"""

from __future__ import annotations

# Capacités connues (clés de features)
FEAT_RECHERCHE = "recherche"             # recherche de marchés
FEAT_FICHES = "fiches"                   # fiches marché détaillées
FEAT_RESULTATS = "resultats"             # section Résultats / attributaires (complet)
FEAT_ENTREPRISES = "entreprises"         # répertoire Entreprises (CRM soumissionnaires)
FEAT_ALERTES = "alertes"                 # alertes email/WhatsApp
FEAT_EXPORT = "export"                   # export CSV / Excel
FEAT_API = "api"                         # accès API + clés
FEAT_EQUIPE = "equipe"                   # multi-utilisateurs
FEAT_TEXTE_SOURCE = "texte_source"       # lire le texte intégral (MD) des avis & communiqués — Pro+
FEAT_ARCHIVES_PDF = "archives_pdf"       # télécharger le PDF officiel du bulletin — Entreprise
FEAT_RADAR_NOTIF = "radar_notifications" # notifications quand un concurrent surveillé gagne
FEAT_ALERTE_WHATSAPP = "alerte_whatsapp" # canal WhatsApp direct (< 10 min)
FEAT_ALERTE_SMS = "alerte_sms"           # canal SMS d'urgence — désactivé pour tous (non disponible)
FEAT_PREVISIONS = "previsions"           # prévisions de prix & seuils DGCMEF (illimité Pro+, 3/mois Gratuit)

# -1 = illimité
PLANS: dict[str, dict] = {
    "gratuit": {
        "id": "gratuit",
        "nom": "Gratuit",
        "sous_titre": "Pour découvrir la veille des marchés publics",
        "prix_mensuel_fcfa": 0,
        "prix_trimestriel_fcfa": 0,
        "prix_annuel_fcfa": 0,
        "ordre": 0,
        "features": {
            FEAT_RECHERCHE: True,
            FEAT_FICHES: True,
            FEAT_RESULTATS: False,   # aperçu flouté seulement
            FEAT_ENTREPRISES: False,
            FEAT_ALERTES: False,
            FEAT_EXPORT: False,
            FEAT_API: False,
            FEAT_EQUIPE: False,
            FEAT_TEXTE_SOURCE: False,   # pas de texte intégral (avis/communiqués)
            FEAT_ARCHIVES_PDF: False,
            FEAT_RADAR_NOTIF: False,   # pas de notification concurrent
            FEAT_ALERTE_WHATSAPP: False,
            FEAT_ALERTE_SMS: False,
            FEAT_PREVISIONS: False,  # 3 prévisions offertes/mois (montants masqués sinon)
        },
        "quotas": {
            "recherches_par_jour": 10,
            "fiches_par_jour": 10,
            "previsions_par_mois": 1,
            "simulations_par_mois": 1,
            "adequation_par_mois": 3,
            "suivis_max": 1,
            "radar_concurrents_max": 1,    # 1 concurrent pour tester, sans notification
            "radar_opportunites_max": 0,
            "radar_mots_cles_max": 0,
        },
        "support": "Communauté",
        "limites": {
            "utilisateurs": "1",
            "historique": "30 derniers jours",
            "bulletins_pdf": "Mois en cours uniquement",
            "recherches_jour": "10 / jour",
            "fiches_jour": "10 / jour",
            "suivis": "1 marché suivi",
            "previsions": "1 / mois (concurrents visibles)",
            "radar_concurrents": "1 (sans alerte)",
            "radar_opportunites": "—",
            "radar_mots_cles": "—",
            "canal_email": "Synthèse",
        },
        "mise_en_avant": [
            "Recherche de base dans les marchés",
            "Jusqu'à 10 fiches détaillées par jour",
            "Bulletins PDF officiels du mois en cours",
            "Aperçu des résultats d'attribution",
        ],
    },
    "pro": {
        "id": "pro",
        "nom": "Pro",
        "sous_titre": "Pour les entreprises qui répondent aux appels d'offres",
        "prix_mensuel_fcfa": 10000,
        "prix_trimestriel_fcfa": 27000,
        "prix_annuel_fcfa": 96000,
        "ordre": 1,
        "features": {
            FEAT_RECHERCHE: True,
            FEAT_FICHES: True,
            FEAT_RESULTATS: True,
            FEAT_ENTREPRISES: True,
            FEAT_ALERTES: True,
            FEAT_EXPORT: True,
            FEAT_API: False,
            FEAT_EQUIPE: False,
            FEAT_TEXTE_SOURCE: True,    # lecture du texte intégral (avis + communiqués)
            FEAT_ARCHIVES_PDF: False,   # téléchargement PDF réservé à l'offre Entreprise
            FEAT_RADAR_NOTIF: True,
            FEAT_ALERTE_WHATSAPP: False,  # WhatsApp prioritaire réservé à Entreprise
            FEAT_ALERTE_SMS: False,       # SMS d'urgence non disponible
            FEAT_PREVISIONS: True,
        },
        "quotas": {
            "recherches_par_jour": -1,
            "fiches_par_jour": -1,
            "previsions_par_mois": 15,
            "simulations_par_mois": 10,
            "adequation_par_mois": 15,
            "suivis_max": 10,
            "radar_concurrents_max": 5,
            "radar_opportunites_max": 10,
            "radar_mots_cles_max": 2,
        },
        "support": "Email sous 48 h",
        "limites": {
            "utilisateurs": "1",
            "historique": "Complet",
            "bulletins_pdf": "Lecture du texte extrait uniquement",
            "recherches_jour": "Illimité",
            "fiches_jour": "Illimité",
            "suivis": "Jusqu'à 10 marchés suivis",
            "previsions": "15 prévisions + 10 simulations / mois",
            "radar_concurrents": "5",
            "radar_opportunites": "10",
            "radar_mots_cles": "2",
            "canal_email": "Synthèse + temps réel",
        },
        "mise_en_avant": [
            "Recherche et fiches illimitées",
            "Résultats et attributaires complets",
            "Lecture du texte extrait des bulletins",
            "15 prévisions V2 & 10 simulations / mois",
            "Jusqu'à 10 marchés suivis & Export CSV simple",
            "Radar (5 concurrents, 2 mots-clés, 10 opportunités) + Email",
        ],
    },
    "entreprise": {
        "id": "entreprise",
        "nom": "Entreprise",
        "sous_titre": "Pour les équipes et les intégrations sur mesure",
        "prix_mensuel_fcfa": 15000,
        "prix_trimestriel_fcfa": 40500,
        "prix_annuel_fcfa": 144000,
        "ordre": 2,
        "features": {
            FEAT_RECHERCHE: True,
            FEAT_FICHES: True,
            FEAT_RESULTATS: True,
            FEAT_ENTREPRISES: True,
            FEAT_ALERTES: True,
            FEAT_EXPORT: True,
            FEAT_API: True,
            FEAT_EQUIPE: True,
            FEAT_TEXTE_SOURCE: True,    # lecture du texte intégral (avis + communiqués)
            FEAT_ARCHIVES_PDF: True,    # + téléchargement du PDF officiel du bulletin
            FEAT_RADAR_NOTIF: True,
            FEAT_ALERTE_WHATSAPP: True,
            FEAT_ALERTE_SMS: False,    # SMS d'urgence non disponible
            FEAT_PREVISIONS: True,
        },
        "quotas": {
            "recherches_par_jour": -1,
            "fiches_par_jour": -1,
            "previsions_par_mois": -1,
            "simulations_par_mois": -1,
            "adequation_par_mois": -1,
            "suivis_max": -1,
            "radar_concurrents_max": -1,
            "radar_opportunites_max": -1,
            "radar_mots_cles_max": -1,
        },
        "support": "Prioritaire",
        "limites": {
            "utilisateurs": "Jusqu'à 5 (suivi partagé)",
            "historique": "Complet",
            "bulletins_pdf": "Téléchargement illimité PDF (toutes années)",
            "recherches_jour": "Illimité",
            "fiches_jour": "Illimité",
            "suivis": "Illimité + suivi partagé collaborateurs",
            "previsions": "Illimité + 3 postures + Simulateur illimité",
            "radar_concurrents": "Illimité",
            "radar_opportunites": "Illimité",
            "radar_mots_cles": "Illimité",
            "canal_email": "Synthèse + temps réel",
        },
        "mise_en_avant": [
            "Téléchargement illimité des PDFs officiels (toutes années)",
            "Dossier complet imprimable (lots, prévisions V2, checklist)",
            "Prévisions V2 & Simulateur illimités (3 postures tactiques)",
            "Radar illimité + WhatsApp prioritaire + Alertes communiqués",
            "Rappels pièces ASF/CNSS/DRT (J-15/J-5) & Profil Autorités",
            "Jusqu'à 5 utilisateurs + Suivi partagé + API + Support prioritaire",
        ],
    },
}

DEFAULT_PLAN = "gratuit"
PLAN_ORDER = ["gratuit", "pro", "entreprise"]

# Clés surchargeables par l'admin (garde-fou : on ignore toute autre clé).
EDITABLE_PRICE_KEYS = ("prix_mensuel_fcfa", "prix_trimestriel_fcfa", "prix_annuel_fcfa")
EDITABLE_QUOTA_KEYS = (
    "recherches_par_jour", "fiches_par_jour",
    "radar_concurrents_max", "radar_opportunites_max", "radar_mots_cles_max",
)
EDITABLE_FEATURE_KEYS = (
    FEAT_RECHERCHE, FEAT_FICHES, FEAT_RESULTATS, FEAT_ENTREPRISES, FEAT_ALERTES,
    FEAT_EXPORT, FEAT_API, FEAT_EQUIPE, FEAT_TEXTE_SOURCE, FEAT_ARCHIVES_PDF,
    FEAT_RADAR_NOTIF, FEAT_ALERTE_WHATSAPP, FEAT_ALERTE_SMS,
)

# --------------------------------------------------------------------------- #
# Surcharges admin (table plan_overrides) — fusionnées par-dessus PLANS.
# Cache process court (TTL) pour propager les changements entre workers sans
# alourdir les démarrages à froid Vercel.
# --------------------------------------------------------------------------- #
import time as _time  # noqa: E402

_OVERRIDES_CACHE: dict = {"ts": 0.0, "data": {}}
_OVERRIDES_TTL = 60.0


def _load_overrides() -> dict:
    now = _time.time()
    if (now - _OVERRIDES_CACHE["ts"]) < _OVERRIDES_TTL:
        return _OVERRIDES_CACHE["data"]
    data: dict = {}
    try:
        import json as _json

        from backend.db import get_db
        conn = get_db()
        try:
            rows = conn.execute("SELECT plan_id, data_json FROM plan_overrides").fetchall()
            for r in rows:
                try:
                    data[r["plan_id"]] = _json.loads(r["data_json"] or "{}")
                except Exception:
                    pass
        finally:
            conn.close()
    except Exception:
        # Table absente ou base indisponible : on garde la dernière valeur connue.
        return _OVERRIDES_CACHE["data"]
    _OVERRIDES_CACHE["ts"] = now
    _OVERRIDES_CACHE["data"] = data
    return data


def invalidate_overrides_cache() -> None:
    """Force le rechargement des surcharges au prochain accès (après édition admin)."""
    _OVERRIDES_CACHE["ts"] = 0.0


def _deep_merge(base: dict, over: dict | None) -> dict:
    if not over:
        return base
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = {**out[k], **v}
        else:
            out[k] = v
    return out


def get_plan(plan_id: str | None) -> dict:
    """Renvoie la définition d'un plan (surcharges admin appliquées)."""
    base = PLANS.get((plan_id or "").lower(), PLANS[DEFAULT_PLAN])
    return _deep_merge(base, _load_overrides().get(base["id"]))


def has_feature(plan_id: str | None, feature: str) -> bool:
    """Le plan donne-t-il accès à la capacité demandée ?"""
    return bool(get_plan(plan_id).get("features", {}).get(feature, False))


def get_quota(plan_id: str | None, quota_key: str) -> int:
    """Quota numérique d'un plan (-1 = illimité, 0 par défaut si inconnu)."""
    return int(get_plan(plan_id).get("quotas", {}).get(quota_key, 0))


def plan_rank(plan_id: str | None) -> int:
    """Rang hiérarchique d'un plan (gratuit=0 < pro=1 < entreprise=2)."""
    pid = (plan_id or DEFAULT_PLAN).lower()
    return PLAN_ORDER.index(pid) if pid in PLAN_ORDER else 0


def plan_at_least(plan_id: str | None, minimum: str) -> bool:
    """Vrai si le plan courant est >= au plan minimum requis."""
    return plan_rank(plan_id) >= plan_rank(minimum)


def public_plans() -> list[dict]:
    """Représentation publique des offres pour le front (page Tarifs)."""
    out = []
    for pid in PLAN_ORDER:
        p = get_plan(pid)
        out.append({
            "id": p["id"],
            "nom": p["nom"],
            "sous_titre": p["sous_titre"],
            "prix_mensuel_fcfa": p["prix_mensuel_fcfa"],
            "prix_trimestriel_fcfa": p["prix_trimestriel_fcfa"],
            "prix_annuel_fcfa": p["prix_annuel_fcfa"],
            "features": p["features"],
            "quotas": p["quotas"],
            "support": p.get("support", ""),
            "limites": p.get("limites", {}),
            "mise_en_avant": p["mise_en_avant"],
        })
    return out
