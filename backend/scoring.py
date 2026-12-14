#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backend/scoring.py
==================
Scoring « Mes chances » GO / NO GO, et sa preuve (attributions comparables).

Principe : on n'invente rien. Les indicateurs (concurrents attendus, zone de
prix, montant probable) sont calculés à partir des **attributions réelles de
marchés comparables** déjà en base (resultats_marches / resultats_lots), et le
score est une heuristique transparente combinant ces faits et le profil de
l'entreprise. Honnêteté assumée : rien n'est une certitude (voir `disclaimer`).
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from statistics import mean, median
from typing import Optional

_ROOT_DIR = str(Path(__file__).resolve().parent.parent)
if _ROOT_DIR not in sys.path:
    sys.path.insert(0, _ROOT_DIR)

try:
    from calibrer_previsions_v2 import (
        CompetitionModelV2,
        BimodalDGCMEFCalibratorV2,
        load_database_for_v2,
        detect_htva_exante,
    )
    _V2_AVAILABLE = True
except Exception:
    _V2_AVAILABLE = False

_V2_CACHE_TTL = 6 * 3600  # 6 heures
_v2_lock = threading.Lock()
_v2_cache: dict = {"ts": 0.0, "comp": None, "cal": None}


def _get_v2_models(conn):
    """Retourne (CompetitionModelV2, BimodalDGCMEFCalibratorV2) depuis le cache mémoire (TTL 6h)."""
    if not _V2_AVAILABLE:
        return None, None
    now = time.monotonic()
    with _v2_lock:
        if _v2_cache["comp"] is not None and (now - _v2_cache["ts"]) < _V2_CACHE_TTL:
            return _v2_cache["comp"], _v2_cache["cal"]
        try:
            ds = load_database_for_v2(conn)
            if not ds.get("all_train") or not ds.get("comp_data"):
                return None, None
            comp = CompetitionModelV2(ds["comp_data"])
            cal = BimodalDGCMEFCalibratorV2(ds["all_train"], ds["sector_cv_rows"])
            _v2_cache["ts"] = now
            _v2_cache["comp"] = comp
            _v2_cache["cal"] = cal
            return comp, cal
        except Exception:
            return None, None


def _predict_v2(conn, avis: dict) -> Optional[dict]:
    """Calcule la prévision de prix V2 (DGCMEF + Régime Bimodal) pour un avis."""
    budget_raw = avis.get("budget_previsionnel_fcfa")
    if not budget_raw or float(budget_raw) <= 0:
        return None
    comp, cal = _get_v2_models(conn)
    if comp is None or cal is None:
        return None
    try:
        E, htva_norm = detect_htva_exante(float(budget_raw))
        if E <= 0:
            return None
        autorite = avis.get("autorite_contractante") or ""
        au = autorite.upper()
        a_type = "COMMUNE" if ("COMMUNE" in au or "MAIRIE" in au) else ("REGION" if "REGION" in au else ("MINISTERE" if "MINIST" in au else "AUTRE"))
        t_exante = "<10M" if E < 10_000_000 else ("10-30M" if E < 30_000_000 else ("30-100M" if E < 100_000_000 else ">=100M"))
        secteur = avis.get("secteur_activite") or "Autres"
        nb_lots = int(avis.get("nombre_lots") or 1)
        gar_raw = avis.get("garantie_soumission_fcfa")
        gar_ratio = (float(gar_raw) / E) if (gar_raw and float(gar_raw) > 0) else None
        proc = (avis.get("type_procedure") or "").upper()
        fin = (avis.get("source_financement") or "").upper()
        rec = {
            "budget_exante": E,
            "htva_normalise": htva_norm,
            "autorite": autorite,
            "auth_type": a_type,
            "secteur": secteur,
            "tier_exante": t_exante,
            "nb_lots_avis": nb_lots,
            "single_lot": nb_lots <= 1,
            "gar_ratio": gar_ratio,
            "is_ao": 1.0 if ("AO" in proc or "APPEL" in proc) else 0.0,
            "has_agr": 1.0 if "agr" in (avis.get("qualifications_ou_agrement") or "").lower() else 0.0,
            "is_bailleur": 1.0 if any(k in fin for k in ("BM", "BAD", "UE", "BOAD", "BID", "AFD", "BAILLEUR")) else 0.0,
            "delai_j": 21.0,
            "dao_fcfa": float(avis.get("cout_dao_fcfa") or 0),
        }
        n_pred, p_low = comp.predict(rec)
        pred = cal.predict(rec, n_pred, p_low)
        borne_inf = round(pred["borne_inf_pred"])
        prix_rec = max(borne_inf, round(pred["prix_recommande"]))
        return {
            "budget_reference_fcfa": round(E),
            "htva_normalise": bool(htva_norm),
            "borne_inf_pred": borne_inf,
            "tol5_pred": round(pred["tol5_pred"]),
            "borne_sup_pred": round(pred["borne_sup_pred"]),
            "moyenne_ponderee_pred": round(pred["moyenne_ponderee_pred"]),
            "prix_recommande": prix_rec,
            "prix_agressif": round(pred["prix_agressif"]),
            "prix_prudent": round(pred["prix_prudent"]),
            "fourchette_p25": round(pred["pred_p25"]),
            "fourchette_p75": round(pred["pred_p75"]),
            "delta_vs_binf_pct": round(100.0 * (prix_rec - borne_inf) / borne_inf, 2) if borne_inf > 0 else 0.0,
            "concurrents_attendus": round(n_pred, 1),
            "prob_faible_concurrence": round(p_low, 3),
            "regime": pred.get("regime", "Compétitif DGCMEF"),
            "confiance": pred.get("confiance", "Moyen"),
        }
    except Exception:
        return None

# Seuils de verdict
GO_MIN = 70
ETUDE_MIN = 50

DISCLAIMER = ("Estimation indicative calculée sur des marchés comparables déjà "
             "attribués. Ce n'est pas une prévision certaine : vérifiez toujours "
             "le dossier d'appel d'offres avant de décider.")


def _amount(row) -> Optional[int]:
    return row["mt_max"] or row["mt_min"]


def _percentiles(values: list[int]) -> dict:
    if not values:
        return {"min": None, "q1": None, "median": None, "q3": None, "max": None}
    s = sorted(values)
    n = len(s)
    def pick(p):
        if n == 1:
            return s[0]
        idx = min(n - 1, max(0, int(round(p * (n - 1)))))
        return s[idx]
    return {"min": s[0], "q1": pick(0.25), "median": int(median(s)),
            "q3": pick(0.75), "max": s[-1]}


def _comparables(conn, secteur: Optional[str], autorite: Optional[str], limit: int = 400) -> list[dict]:
    """Lots attribués (non infructueux, montant connu) du même secteur."""
    if not secteur:
        return []
    rows = conn.execute(
        """
        SELECT l.montant_attribue_max_fcfa AS mt_max,
               l.montant_attribue_min_fcfa AS mt_min,
               l.nombre_plis_recus          AS plis,
               l.attributaire_nom           AS gagnant,
               m.objet AS objet, m.autorite_contractante AS autorite,
               m.date_parution AS date, m.annonce_avis_id AS avis_id,
               m.id AS resultat_id
        FROM resultats_lots l
        JOIN resultats_marches m ON m.id = l.resultat_id
        WHERE COALESCE(l.est_infructueux, 0) = 0
          AND (l.montant_attribue_max_fcfa IS NOT NULL OR l.montant_attribue_min_fcfa IS NOT NULL)
          AND m.secteur_activite = ?
        ORDER BY (m.autorite_contractante = ?) DESC, m.date_extraction DESC
        LIMIT ?
        """,
        (secteur, autorite or "", limit),
    ).fetchall()
    return [dict(r) for r in rows]


def _taux_infructueux(conn, secteur: Optional[str]) -> Optional[float]:
    if not secteur:
        return None
    row = conn.execute(
        """SELECT SUM(CASE WHEN COALESCE(l.est_infructueux,0)=1 THEN 1 ELSE 0 END) AS infr,
                  COUNT(*) AS tot
           FROM resultats_lots l JOIN resultats_marches m ON m.id = l.resultat_id
           WHERE m.secteur_activite = ?""",
        (secteur,),
    ).fetchone()
    if not row or not row["tot"]:
        return None
    return round(100.0 * (row["infr"] or 0) / row["tot"])


def _adequation_range(score: int) -> str:
    """Calcule une fourchette vague (±10 pts arrondie aux 5 %) pour l'aperçu bridé."""
    low = max(5, 5 * (max(0, score - 10) // 5))
    high = min(95, 5 * (((score + 10) + 4) // 5))
    if high <= low:
        high = min(95, low + 15)
    return f"{low}% – {high}%"


def score_marche(conn, avis: dict, profil: Optional[dict] = None, extra_ctx: Optional[dict] = None) -> dict:
    """Calcule le scoring d'un marché (avis = ligne annonces_avis sous forme dict)."""
    secteur = avis.get("secteur_activite")
    autorite = avis.get("autorite_contractante")
    budget = avis.get("budget_previsionnel_fcfa")
    objet_l = (avis.get("objet_marche") or "").lower()
    proc_l = (avis.get("type_procedure") or "").lower()

    comps = _comparables(conn, secteur, autorite)
    amounts = [a for a in (_amount(r) for r in comps) if a]
    plis = [r["plis"] for r in comps if r["plis"]]

    nb_concurrents = round(mean(plis)) if plis else None
    prevision_v2 = _predict_v2(conn, avis)
    if prevision_v2 and prevision_v2.get("concurrents_attendus") is not None:
        nb_concurrents = prevision_v2["concurrents_attendus"]
    prix = _percentiles(amounts)
    montant_probable = prevision_v2["prix_recommande"] if prevision_v2 else prix["median"]
    taux_infr = _taux_infructueux(conn, secteur)

    # Preuve : 5 attributions comparables récentes (priorité même autorité)
    comparables_preuve = []
    for r in comps[:5]:
        comparables_preuve.append({
            "objet": r["objet"], "autorite": r["autorite"], "gagnant": r["gagnant"],
            "montant": _amount(r), "plis": r["plis"], "date": r["date"],
            "avis_id": r["avis_id"],
        })

    # --- Heuristique de score ---
    score = 50.0
    forts, vigilance = [], []
    personnalise = bool(profil)

    if profil:
        secteurs_profil = profil.get("secteurs") or []
        if secteur and secteurs_profil:
            if secteur in secteurs_profil:
                score += 15; forts.append("Le marché est dans votre secteur d'activité.")
            else:
                score -= 10; vigilance.append("Hors de vos secteurs déclarés.")
        # Agrément
        requis_agr = bool((avis.get("qualifications_ou_agrement") or "").lower().find("agr") >= 0)
        a_agr = bool((profil.get("agrements") or "").strip())
        if requis_agr:
            if a_agr:
                score += 8; forts.append("Vous déclarez un agrément, exigé par ce marché.")
            else:
                score -= 18; vigilance.append("Un agrément semble exigé — vérifiez que vous l'avez.")
        # Budget
        bmin, bmax = profil.get("budget_min"), profil.get("budget_max")
        if budget and (bmin or bmax):
            if (not bmin or budget >= bmin) and (not bmax or budget <= bmax):
                score += 8; forts.append("Le montant est dans votre fourchette habituelle.")
            else:
                score -= 6; vigilance.append("Le montant sort de votre fourchette habituelle.")
        if (profil.get("marches_gagnes") or 0) > 0:
            score += 5; forts.append("Votre historique de marchés gagnés joue en votre faveur.")

    # Signaux avancés : Radar / Alertes utilisateur + historique entreprise réel en base
    signaux_radar: list[str] = []
    ctx = extra_ctx or {}
    alertes = ctx.get("alertes") or []
    radar_concs = ctx.get("radar_concurrents") or []
    ent_hist = ctx.get("entreprise_history") or None

    if alertes or ent_hist or ctx.get("user_details"):
        personnalise = True

    if alertes and secteur:
        matched_sec = any((a.get("secteur") or "").strip().lower() == secteur.lower() for a in alertes)
        matched_type = any(
            (a.get("type_marche") or "").strip()
            and (a.get("type_marche") or "").strip().lower() in proc_l
            for a in alertes
        )
        if matched_sec:
            score += 6
            msg = f"Correspond à votre alerte Radar secteur ({secteur})."
            forts.append(msg)
            signaux_radar.append(msg)
        if matched_type:
            score += 3
            signaux_radar.append("Type de procédure suivi dans vos alertes Radar.")

    if ent_hist:
        nb_s = int(ent_hist.get("nb_soumissions") or 0)
        nb_g = int(ent_hist.get("nb_gagnes") or 0)
        secs_h = [s.lower() for s in (ent_hist.get("secteurs") or [])]
        auths_h = [a.lower() for a in (ent_hist.get("autorites") or [])]
        ticket_h = ent_hist.get("ticket_moyen_fcfa")
        if secteur and secteur.lower() in secs_h:
            score += 7
            msg = f"Votre historique réel ({nb_s} soumissions, {nb_g} gagnées) couvre ce secteur."
            forts.append(msg)
            signaux_radar.append(msg)
        if autorite and autorite.lower() in auths_h:
            score += 5
            msg = "Vous avez déjà soumissionné auprès de cette autorité contractante."
            forts.append(msg)
            signaux_radar.append(msg)
        if budget and ticket_h and ticket_h > 0:
            ratio = float(budget) / float(ticket_h)
            if 0.25 <= ratio <= 3.0:
                score += 4
                signaux_radar.append("Montant cohérent avec votre ticket moyen attribué.")
            elif ratio > 4.0:
                score -= 4
                vigilance.append("Budget > 4x votre montant moyen habituel en base.")

    if radar_concs and comparables_preuve:
        watched_up = {c.strip().upper() for c in radar_concs if c and c.strip()}
        active_rivals = {
            str(cp.get("gagnant") or "").strip()
            for cp in comparables_preuve
            if str(cp.get("gagnant") or "").strip().upper() in watched_up
        }
        if active_rivals:
            msg = f"Concurrent(s) surveillé(s) actifs sur ce segment : {', '.join(sorted(active_rivals)[:2])}."
            vigilance.append(msg)
            signaux_radar.append(msg)

    # Mots-clés secteur de user_details si profil candidature absent
    ud = ctx.get("user_details") or {}
    if ud and not profil:
        sp = (ud.get("secteur_principal") or "").strip()
        if sp and secteur and sp.lower() == secteur.lower():
            score += 12
            forts.append(f"Correspond à votre secteur principal ({sp}).")

    # Concurrence attendue
    if nb_concurrents is not None:
        if nb_concurrents <= 2:
            score += 10; forts.append(f"Peu de concurrents attendus (~{nb_concurrents}).")
        elif nb_concurrents <= 4:
            score += 4
        elif nb_concurrents >= 8:
            score -= 6; vigilance.append(f"Forte concurrence attendue (~{nb_concurrents} offres).")
        else:
            vigilance.append(f"Concurrence modérée (~{nb_concurrents} offres).")

    # Taux d'infructueux du secteur
    if taux_infr is not None and taux_infr >= 25:
        score -= 5
        vigilance.append(f"{taux_infr}% des lots de ce secteur finissent infructueux.")

    # Données disponibles
    if len(comps) < 5:
        vigilance.append("Peu de marchés comparables en base : estimation fragile.")

    score = int(max(5, min(95, round(score))))
    score_range = _adequation_range(score)
    if score >= GO_MIN:
        verdict, verdict_label = "GO", "Favorable"
    elif score >= ETUDE_MIN:
        verdict, verdict_label = "ETUDE", "À étudier"
    else:
        verdict, verdict_label = "NOGO", "Risqué"

    if not forts:
        forts.append("Marché ouvert : à évaluer selon votre capacité.")

    return {
        "avis_id": avis.get("id"),
        "score": score,
        "adequation_range": score_range,
        "verdict": verdict,
        "verdict_label": verdict_label,
        "personnalise": personnalise,
        "signaux_radar": signaux_radar,
        "concurrents_attendus": nb_concurrents,
        "zone_prix": prix,
        "montant_probable": montant_probable,
        "prevision_prix": prevision_v2,
        "budget_previsionnel": budget,
        "taux_infructueux_secteur": taux_infr,
        "nb_comparables": len(comps),
        "points_forts": forts,
        "points_vigilance": vigilance,
        "comparables": comparables_preuve,
        "disclaimer": DISCLAIMER,
    }
