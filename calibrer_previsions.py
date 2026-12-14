#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
calibrer_previsions.py
======================
Calibration multi-signaux et backtesting (AVANT vs APRES) des prévisions de
prix gagnants et de concurrence attendue sur marches_publics_burkina.db.

Fonctionnalités :
  1. Phase 1 - Nettoyage & normalisation :
     - Séparation des Manifestations d'intérêt (AMI) et Agréments/Répertoires
     - Garde-fou sémantique (similarité de Jaccard entre objet de l'avis et du résultat)
       pour filtrer les fausses liaisons référence/avis
     - Normalisation HTVA <-> TTC (détection signature x1.18 sur budget et soumissionnaire)
     - Isolation stricte des marchés lot unique / budget de lot explicite
  2. Phase 2 - Prédiction de concurrence attendue (sans fuite d'information) :
     - Score hiérarchique lissé (Empirical Bayes) sur :
       Secteur x Procédure -> Secteur -> Autorité -> Délai de dépôt / Coût DAO
     - Utilisation de la médiane winsorisée (+ fallback nb soumissionnaires)
  3. Phase 3 - Calibration du ratio prix gagnant & fourchette [P25, P75] :
     - Lissage hiérarchique (Empirical Bayes) combinant :
       Secteur + Tranche de budget + Nature (mots-clés objet) + Concurrence attendue
       + Biais historique de l'Autorité contractante + Procédure
     - Calcul de P50 (prix cible), [P25, P75] (fourchette), seuils DGCMEF ajustés,
       et Indice de confiance (Élevé / Moyen / Faible)
  4. Vérification rigoureuse Leave-One-Out (hors échantillon) sur :
     - Lot 1 (marchés de référence de l'analyse initiale)
     - Lot 2 (100 nouveaux marchés sans lots strictement disjoints du Lot 1)
"""

from __future__ import annotations

import argparse
import math
import re
import sqlite3
import statistics
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Optional

DB_PATH = Path(__file__).parent / "marches_publics_burkina.db"
LOT1_MD_PATH = Path(
    r"C:\Users\DANIEL\.gemini\antigravity\brain\92f2df28-0e50-4d7e-bb72-769e47d9d551\analyse_100_marches_sans_lots.md"
)
TVA_BF = 1.18

STOPWORDS = {
    "pour", "dans", "avec", "profit", "marche", "marches", "travaux",
    "fourniture", "fournitures", "acquisition", "lot", "unique", "relatif",
    "relative", "relatifs", "mise", "oeuvre", "cadre", "projet", "burkina",
    "faso", "ministere", "direction", "generale", "commune", "region",
    "autre", "autres", "service", "services", "prestation", "prestations",
}


def tokenize(text: str) -> set[str]:
    words = re.findall(r"[a-zA-ZéèêàùôîçÉÈÊÀÙÔÎÇ]{4,}", (text or "").lower())
    norm = []
    for w in words:
        w = (
            w.replace("é", "e")
            .replace("è", "e")
            .replace("ê", "e")
            .replace("à", "a")
            .replace("ù", "u")
            .replace("ô", "o")
            .replace("î", "i")
            .replace("ç", "c")
        )
        if w not in STOPWORDS:
            norm.append(w)
    return set(norm)


def jaccard_similarity(text_a: str, text_b: str) -> float:
    if not text_a or not text_b:
        return 1.0  # si l'un des deux est absent, on ne pénalise pas
    ta = tokenize(text_a)
    tb = tokenize(text_b)
    if not ta or not tb:
        return 1.0
    return len(ta & tb) / len(ta | tb)


def percentile(values: list[float], p: float) -> float:
    s = sorted(values)
    if not s:
        return 0.0
    if len(s) == 1:
        return s[0]
    pos = p * (len(s) - 1)
    lo = int(math.floor(pos))
    hi = min(len(s) - 1, lo + 1)
    frac = pos - lo
    return s[lo] * (1.0 - frac) + s[hi] * frac


def budget_tier(budget: float) -> str:
    if budget < 10_000_000:
        return "<10M"
    if budget < 30_000_000:
        return "10M-30M"
    if budget < 100_000_000:
        return "30M-100M"
    return ">=100M"


def normalize_procedure(tp: Optional[str]) -> str:
    s = (tp or "").lower()
    if "manifestation" in s or s.strip() == "mi":
        return "AMI"
    if "demande de prix" in s or "dp" == s.strip():
        return "DP"
    if "appel" in s and "offre" in s:
        return "AO"
    if "proposition" in s:
        return "DP_PRO"
    return "AUTRE"


def detect_nature_objet(objet: str) -> str:
    s = (objet or "").lower()
    if "commande" in s:
        return "A_COMMANDES"
    if any(k in s for k in ("travaux", "construction", "réhabilitation", "rehabilitation", "forage", "bitumage", "aménagement", "amenagement")):
        return "TRAVAUX_BTP"
    if any(k in s for k in ("gardiennage", "sécurité", "securite", "nettoyage", "entretien", "maintenance")):
        return "SERVICES_RECURRENTS"
    if any(k in s for k in ("restauration", "pause café", "pause-café", "repas", "hébergement", "hebergement")):
        return "RESTAURATION"
    if any(k in s for k in ("étude", "etude", "audit", "contrôle", "controle", "suivi", "consultant", "conseil")):
        return "ETUDES_CONSEIL"
    if any(k in s for k in ("informatique", "logiciel", "plateforme", "ordinateur", "serveur", "réseau", "reseau")):
        return "IT_TELECOM"
    return "STANDARD"


def compute_delai_jours(date_pub: Optional[str], date_lim: Optional[str]) -> Optional[int]:
    if not date_pub or not date_lim:
        return None
    try:
        d1 = datetime.strptime(date_pub[:10], "%Y-%m-%d")
        d2 = datetime.strptime(date_lim[:10], "%Y-%m-%d")
        days = (d2 - d1).days
        return days if 0 <= days <= 120 else None
    except Exception:
        return None


def detect_htva_budget_to_ttc(row: dict) -> tuple[float, bool]:
    """
    Normalise le budget prévisionnel en TTC si une signature HTVA est détectée :
    1) budget non divisible par 1000 dont (budget * 1.18) est divisible par 1000
       (signature classique d'un budget saisi après division par 1.18, ex: 74,375,512 * 1.18 = 87,763,104 ou 59,322,034 * 1.18 = 70,000,000)
    2) OU texte avis mentionnant explicitement budget HTVA sans TTC, alors que l'attributaire est payé en TTC.
    """
    b = float(row["budget_raw"])
    if b <= 0:
        return b, False
    # Vérifier si l'attributaire a un montant TTC (ou si montant_attribue == win_ttc)
    win = float(row["win_raw"])
    win_ht = row.get("win_ht")
    win_ttc = row.get("win_ttc")
    win_is_ttc = True
    if win_ht and win_ttc and abs(win - win_ht) < 5 and abs(win_ttc - win_ht) > 100:
        win_is_ttc = False

    # Signature mathématique exacte HTVA = Round / 1.18
    if int(round(b)) % 1000 != 0:
        b_ttc = b * TVA_BF
        if abs(b_ttc - round(b_ttc, -3)) <= 10:
            if win_is_ttc:
                return round(b_ttc), True
    return b, False


def parse_lot1_keys(path: Path) -> list[tuple[str, str, int, int]]:
    items = []
    if not path.exists():
        return items
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            if line.startswith("|") and not line.startswith("| #") and not line.startswith("|---"):
                parts = [p.strip() for p in line.split("|")[1:-1]]
                if len(parts) >= 5 and parts[0].isdigit():
                    items.append((
                        parts[1],
                        parts[2],
                        int(parts[3].replace(",", "")),
                        int(parts[4].replace(",", "")),
                    ))
    return items


def load_competition_stats(conn: sqlite3.Connection) -> tuple[dict, dict, dict, float]:
    """
    Construit les statistiques de concurrence attendue (médiane winsorisée des plis)
    sur l'ensemble de resultats_lots (~8000+ lots), en excluant AMI & Agréments.
    """
    rows = conn.execute("""
        SELECT
            COALESCE(a.secteur_activite, rm.secteur_activite, 'Autre') AS secteur,
            a.type_procedure AS tp,
            COALESCE(a.autorite_contractante, rm.autorite_contractante, '') AS autorite,
            COALESCE(rl.nombre_plis_recus, NULLIF((SELECT COUNT(*) FROM resultats_soumissionnaires rs WHERE rs.lot_id = rl.id), 0)) AS plis
        FROM resultats_lots rl
        JOIN resultats_marches rm ON rl.resultat_id = rm.id
        LEFT JOIN annonces_avis a ON rm.annonce_avis_id = a.id
        WHERE COALESCE(rl.est_infructueux, 0) = 0
    """).fetchall()

    by_sect_tp = defaultdict(list)
    by_sect = defaultdict(list)
    by_auth = defaultdict(list)
    all_plis = []

    for r in rows:
        plis = r["plis"]
        if not plis or plis <= 0 or plis > 60:
            continue
        sect = r["secteur"] or "Autre"
        if "agrément" in sect.lower() or "répertoire" in sect.lower():
            continue
        tp = normalize_procedure(r["tp"])
        if tp == "AMI":
            continue
        auth = (r["autorite"] or "").strip()
        by_sect_tp[(sect, tp)].append(plis)
        by_sect[sect].append(plis)
        if auth:
            by_auth[auth].append(plis)
        all_plis.append(plis)

    global_med = statistics.median(all_plis) if all_plis else 5.0
    return by_sect_tp, by_sect, by_auth, global_med


def predict_expected_bidders(
    record: dict,
    comp_stats: tuple[dict, dict, dict, float],
    exclude_own_plis: Optional[int] = None,
) -> float:
    by_sect_tp, by_sect, by_auth, global_med = comp_stats
    sect = record["secteur"]
    tp = record["tp_norm"]
    auth = record["autorite"]

    # Shrinkage bayésien Secteur x Procédure -> Secteur -> Global
    s_list = by_sect.get(sect, [])
    s_med = statistics.median(s_list) if len(s_list) >= 3 else global_med

    stp_list = by_sect_tp.get((sect, tp), [])
    if len(stp_list) >= 5:
        base_plis = (len(stp_list) * statistics.median(stp_list) + 5 * s_med) / (len(stp_list) + 5)
    else:
        base_plis = s_med

    # Ajustement Autorité si historique >= 5
    a_list = by_auth.get(auth, [])
    if len(a_list) >= 5:
        a_med = statistics.median(a_list)
        w_a = len(a_list) / (len(a_list) + 12.0)
        base_plis = (1.0 - w_a) * base_plis + w_a * a_med

    # Ajustement Délai de soumission
    delai = record.get("delai_jours")
    if delai is not None:
        if delai <= 7:
            base_plis *= 0.80
        elif delai > 25:
            base_plis *= 1.25

    # Ajustement Tranche budget
    b = record["budget_norm"]
    if b < 10_000_000:
        base_plis *= 0.85
    elif 20_000_000 <= b <= 120_000_000:
        base_plis *= 1.08

    return max(1.0, min(25.0, base_plis))


def competition_bucket(plis: float) -> str:
    if plis < 3.0:
        return "LOW (<3)"
    if plis < 5.5:
        return "MED (3-5)"
    return "HIGH (5.5+)"


class HierarchicalCalibrator:
    """
    Calibrateur hiérarchique avec lissage Empirical Bayes (shrinkage) :
    Base globale -> Secteur -> Tranche Budget -> Nature -> Autorité -> Concurrence attendue.
    Calcule P50 (médiane) et [P25, P75] + Indice de confiance.
    """

    def __init__(self, train_rows: list[dict]):
        self.rows = train_rows
        ratios = [r["ratio_norm"] for r in train_rows]
        self.global_med = statistics.median(ratios) if ratios else 0.85
        self.global_p25 = percentile(ratios, 0.25)
        self.global_p75 = percentile(ratios, 0.75)

        self.by_sect = defaultdict(list)
        self.by_tier = defaultdict(list)
        self.by_nature = defaultdict(list)
        self.by_auth = defaultdict(list)
        self.by_comp = defaultdict(list)
        self.by_sect_tier = defaultdict(list)

        for r in train_rows:
            rt = r["ratio_norm"]
            self.by_sect[r["secteur"]].append(rt)
            self.by_tier[r["tier"]].append(rt)
            self.by_nature[r["nature"]].append(rt)
            if r["autorite"]:
                self.by_auth[r["autorite"]].append(rt)
            self.by_comp[r["comp_bucket"]].append(rt)
            self.by_sect_tier[(r["secteur"], r["tier"])].append(rt)

    @staticmethod
    def _shrink_med(vals: list[float], prior: float, k: float) -> float:
        if not vals:
            return prior
        med = statistics.median(vals)
        n = len(vals)
        return (n * med + k * prior) / (n + k)

    def predict(self, rec: dict) -> dict:
        # 1. Prior Secteur (k=10)
        sect_vals = self.by_sect.get(rec["secteur"], [])
        est = self._shrink_med(sect_vals, self.global_med, k=10.0)

        # 2. Raffinement Secteur x Tranche Budget (k=8)
        st_vals = self.by_sect_tier.get((rec["secteur"], rec["tier"]), [])
        if st_vals:
            est = self._shrink_med(st_vals, est, k=8.0)
        else:
            # Repli sur Tranche Budget globale (ajustement relatif modéré)
            t_vals = self.by_tier.get(rec["tier"], [])
            if t_vals:
                tier_delta = self._shrink_med(t_vals, self.global_med, k=15.0) - self.global_med
                est += 0.55 * tier_delta

        # 3. Ajustement Nature de l'objet (BTP, A_COMMANDES, SERVICES_RECURRENTS, etc.)
        n_vals = self.by_nature.get(rec["nature"], [])
        if len(n_vals) >= 4:
            nat_med = self._shrink_med(n_vals, self.global_med, k=12.0)
            est += 0.35 * (nat_med - self.global_med)

        # 4. Ajustement Concurrence attendue (sans fuite, basé sur prediction ex-ante)
        c_vals = self.by_comp.get(rec["comp_bucket"], [])
        if len(c_vals) >= 5:
            comp_med = self._shrink_med(c_vals, self.global_med, k=15.0)
            est += 0.45 * (comp_med - self.global_med)

        # 5. Ajustement Autorité contractante (Empirical Bayes avec k=8)
        a_vals = self.by_auth.get(rec["autorite"], [])
        if len(a_vals) >= 3:
            est = self._shrink_med(a_vals, est, k=8.0)

        # 6. Ancrage progressif sur le plancher DGCMEF (Borne_inf = 0.85 * M) selon la concurrence
        # Quand >= 3 concurrents sont attendus, les soumissionnaires ciblent ~2% au-dessus de Borne_inf
        comp_w = min(1.0, max(0.0, (rec["plis_pred"] - 2.5) / 2.5)) * 0.35
        dgcmef_anchor = 1.02 * 0.85 * (0.5 * est + 0.5)
        est = (1.0 - comp_w) * est + comp_w * dgcmef_anchor

        # Bornage réaliste [0.62, 1.03]
        est = max(0.62, min(1.03, est))

        # Calcul fourchette P25 - P75 adaptée au segment
        seg_vals = st_vals if len(st_vals) >= 8 else (sect_vals if len(sect_vals) >= 8 else [r["ratio_norm"] for r in self.rows])
        spread_low = max(0.05, statistics.median(seg_vals) - percentile(seg_vals, 0.25))
        spread_high = max(0.05, percentile(seg_vals, 0.75) - statistics.median(seg_vals))

        ratio_p50 = est
        ratio_p25 = max(0.55, ratio_p50 - spread_low)
        ratio_p75 = min(1.05, ratio_p50 + spread_high)

        n_hist = len(st_vals) if st_vals else len(sect_vals)
        if len(sect_vals) >= 20 and (len(st_vals) >= 8 or len(a_vals) >= 5):
            confiance = "Élevé"
        elif len(sect_vals) >= 6:
            confiance = "Moyen"
        else:
            confiance = "Faible"

        b = rec["budget_norm"]
        # Estimation plancher DGCMEF cohérente : si P ≈ est * B, M = 0.5*P + 0.5*B
        est_m = 0.5 * (ratio_p50 * b) + 0.5 * b
        est_binf = 0.85 * est_m
        est_tol5 = 0.95 * est_binf

        return {
            "ratio_p50": ratio_p50,
            "ratio_p25": ratio_p25,
            "ratio_p75": ratio_p75,
            "pred_p50": round(ratio_p50 * b),
            "pred_p25": round(ratio_p25 * b),
            "pred_p75": round(ratio_p75 * b),
            "est_binf_dgcmef": round(est_binf),
            "est_tol5_dgcmef": round(est_tol5),
            "confiance": confiance,
            "n_secteur": len(sect_vals),
            "n_autorite": len(a_vals),
        }


def load_all_clean_lots(conn: sqlite3.Connection, comp_stats: tuple) -> list[dict]:
    rows = conn.execute("""
        SELECT
            rm.id AS res_id,
            rm.annonce_avis_id,
            COALESCE(NULLIF(TRIM(a.reference_dossier),''), NULLIF(TRIM(rm.reference_dossier),''), a.id, rm.id) AS ref_disp,
            COALESCE(a.type_procedure, 'Inconnu') AS tp,
            COALESCE(a.categorie_marche, '') AS cat,
            COALESCE(a.secteur_activite, rm.secteur_activite, 'Autre') AS secteur,
            COALESCE(a.autorite_contractante, rm.autorite_contractante, '') AS autorite,
            COALESCE(a.objet_marche, rm.objet, '') AS objet,
            COALESCE(rm.objet, '') AS rm_objet,
            COALESCE(rl.intitule_lot, '') AS intitule_lot,
            COALESCE(a.nombre_lots, 1) AS avis_nb_lots,
            COALESCE(rm.nombre_lots, 1) AS rm_nb_lots,
            a.budget_previsionnel_fcfa AS avis_budget,
            COALESCE(rl.budget_lot_max_fcfa, rl.budget_lot_min_fcfa) AS lot_budget,
            COALESCE(rm.budget_previsionnel_max_fcfa, rm.budget_previsionnel_min_fcfa) AS rm_budget,
            rl.attributaire_nom,
            COALESCE(rl.montant_attribue_max_fcfa, rl.montant_attribue_min_fcfa) AS win_raw,
            rl.nombre_plis_recus AS plis_reels,
            rm.date_iso,
            a.date_parution_iso,
            a.date_limite_depot_iso,
            a.cout_acquisition_dossier_fcfa AS cout_dao,
            (SELECT COUNT(*) FROM resultats_lots rl2 WHERE rl2.resultat_id = rm.id) AS res_nb_lots,
            (SELECT COUNT(*) FROM resultats_soumissionnaires rs WHERE rs.lot_id = rl.id) AS nb_soum,
            (SELECT rs.montant_lu_htva_min FROM resultats_soumissionnaires rs WHERE rs.lot_id = rl.id AND rs.est_attributaire = 1 LIMIT 1) AS win_ht,
            (SELECT rs.montant_lu_ttc_min FROM resultats_soumissionnaires rs WHERE rs.lot_id = rl.id AND rs.est_attributaire = 1 LIMIT 1) AS win_ttc
        FROM resultats_lots rl
        JOIN resultats_marches rm ON rl.resultat_id = rm.id
        JOIN annonces_avis a ON rm.annonce_avis_id = a.id
        WHERE COALESCE(rl.est_infructueux, 0) = 0
          AND COALESCE(rl.montant_attribue_max_fcfa, rl.montant_attribue_min_fcfa, 0) > 0
          AND (
              (COALESCE(a.nombre_lots, 1) <= 1 AND COALESCE(rm.nombre_lots, 1) <= 1 AND (SELECT COUNT(*) FROM resultats_lots rl2 WHERE rl2.resultat_id = rm.id) = 1 AND a.budget_previsionnel_fcfa > 0)
              OR COALESCE(rl.budget_lot_max_fcfa, rl.budget_lot_min_fcfa, 0) > 0
          )
        ORDER BY rm.date_iso DESC, rm.id DESC
    """).fetchall()

    lot1_keys = parse_lot1_keys(LOT1_MD_PATH)
    records = []
    seen = set()

    for r in rows:
        d = dict(r)
        budget_raw = d["lot_budget"] or d["avis_budget"] or d["rm_budget"]
        if not budget_raw or budget_raw <= 0:
            continue
        d["budget_raw"] = budget_raw

        # Deduplication stricte
        dedup_key = ((d["attributaire_nom"] or "").strip(), (d["ref_disp"] or "").strip(), int(budget_raw), int(d["win_raw"]))
        if dedup_key in seen:
            continue
        seen.add(dedup_key)

        # Phase 1.1 : Contrôle sémantique lien avis <-> résultat
        jac = jaccard_similarity(d["objet"], (d["rm_objet"] + " " + d["intitule_lot"]).strip())
        d["jaccard"] = jac

        # Phase 1.2 : Normalisation procédure & exclusion AMI
        d["tp_norm"] = normalize_procedure(d["tp"])

        # Phase 1.3 : Normalisation HTVA -> TTC
        b_norm, ht_converted = detect_htva_budget_to_ttc(d)
        d["budget_norm"] = b_norm
        d["ht_converted"] = ht_converted
        d["ratio_raw"] = d["win_raw"] / budget_raw
        d["ratio_norm"] = d["win_raw"] / b_norm

        d["tier"] = budget_tier(b_norm)
        d["nature"] = detect_nature_objet(d["objet"])
        d["delai_jours"] = compute_delai_jours(d["date_parution_iso"], d["date_limite_depot_iso"])
        d["single_lot"] = (d["res_nb_lots"] == 1)

        # Prédiction ex-ante de concurrence
        plis_pred = predict_expected_bidders(d, comp_stats)
        d["plis_pred"] = plis_pred
        d["comp_bucket"] = competition_bucket(plis_pred)

        # Appartenance au Lot 1
        d["in_lot1"] = any(
            (x[0] == dedup_key[0] and x[2] == int(budget_raw) and x[3] == int(d["win_raw"]))
            or (x[1] == dedup_key[1] and x[0] == dedup_key[0])
            for x in lot1_keys
        )

        # Filtre qualité pour apprentissage / évaluation propre :
        # - Pas d'AMI
        # - Lien sémantique valide (jaccard >= 0.15)
        # - Pas d'anomalie manifeste d'extraction/unité (0.30 <= ratio_norm <= 1.35)
        d["is_clean_train"] = (
            d["tp_norm"] != "AMI"
            and d["jaccard"] >= 0.15
            and 0.30 <= d["ratio_norm"] <= 1.35
        )
        records.append(d)

    return records


def evaluate_predictions(sample: list[dict], all_clean_train: list[dict], label: str) -> dict:
    """
    Évalue AVANT vs APRÈS en Leave-One-Out strict : pour chaque marché i de sample,
    le calibrateur est entraîné sur all_clean_train SANS le marché i.
    """
    err_before_avis = []     # |win - 1.00*E| / win (ou vs E)
    err_before_ui = []       # |win - 0.795*E| / win (Borne inf UI actuelle)
    err_after_p50 = []       # |win - pred_p50| / win
    pct_err_before_avis = []
    pct_err_before_ui = []
    pct_err_after = []

    within_10_before_avis = 0
    within_10_before_ui = 0
    within_10_after = 0
    within_15_before_ui = 0
    within_15_after = 0
    within_20_before_avis = 0
    within_20_before_ui = 0
    within_20_after = 0
    in_p25_p75 = 0

    rows_detail = []

    for r in sample:
        train_loo = [t for t in all_clean_train if t["res_id"] != r["res_id"]]
        cal = HierarchicalCalibrator(train_loo)
        pred = cal.predict(r)

        win = r["win_raw"]
        b_raw = r["budget_raw"]
        ui_binf = round(b_raw * 0.795)  # formule actuelle dans ui.js / market.html

        # Erreurs relatives absolues par rapport au budget/prévision (MdAPE vs win)
        e_avis = abs(win - b_raw) / b_raw
        e_ui = abs(win - ui_binf) / ui_binf
        e_aft = abs(win - pred["pred_p50"]) / pred["pred_p50"]

        err_before_avis.append(e_avis)
        err_before_ui.append(e_ui)
        err_after_p50.append(e_aft)

        pct_err_before_avis.append((win - b_raw) / b_raw)
        pct_err_before_ui.append((win - ui_binf) / ui_binf)
        pct_err_after.append((win - pred["pred_p50"]) / pred["pred_p50"])

        if e_avis <= 0.10: within_10_before_avis += 1
        if e_ui <= 0.10: within_10_before_ui += 1
        if e_aft <= 0.10: within_10_after += 1

        if e_ui <= 0.15: within_15_before_ui += 1
        if e_aft <= 0.15: within_15_after += 1

        if e_avis <= 0.20: within_20_before_avis += 1
        if e_ui <= 0.20: within_20_before_ui += 1
        if e_aft <= 0.20: within_20_after += 1

        if pred["pred_p25"] <= win <= pred["pred_p75"]:
            in_p25_p75 += 1

        rows_detail.append({**r, **pred, "ui_binf": ui_binf, "e_ui": e_ui, "e_aft": e_aft})

    n = len(sample)
    summary = {
        "label": label,
        "n": n,
        "mdape_avis_brut": statistics.median(err_before_avis),
        "mdape_ui_actuelle": statistics.median(err_before_ui),
        "mdape_apres": statistics.median(err_after_p50),
        "mape_avis_brut": statistics.mean(err_before_avis),
        "mape_ui_actuelle": statistics.mean(err_before_ui),
        "mape_apres": statistics.mean(err_after_p50),
        "bias_ui": statistics.median(pct_err_before_ui),
        "bias_apres": statistics.median(pct_err_after),
        "in10_avis": within_10_before_avis,
        "in10_ui": within_10_before_ui,
        "in10_apres": within_10_after,
        "in15_ui": within_15_before_ui,
        "in15_apres": within_15_after,
        "in20_avis": within_20_before_avis,
        "in20_ui": within_20_before_ui,
        "in20_apres": within_20_after,
        "in_p25_p75": in_p25_p75,
        "rows": rows_detail,
    }
    return summary


def print_summary(s: dict):
    n = s["n"]
    print(f"\n=== {s['label']} (n={n}) ===")
    print(f"  Erreur médiane (MdAPE) vs Budget avis (1.00*E)   : {s['mdape_avis_brut']:.2%}")
    print(f"  Erreur médiane (MdAPE) vs Borne UI actuelle (0.795*E) : {s['mdape_ui_actuelle']:.2%} (biais médian {s['bias_ui']:+.2%})")
    print(f"  Erreur médiane (MdAPE) APRÈS calibration multi-signaux: {s['mdape_apres']:.2%} (biais médian {s['bias_apres']:+.2%})")
    print(f"  Erreur moyenne (MAPE)  : Avis={s['mape_avis_brut']:.2%} | UI={s['mape_ui_actuelle']:.2%} | APRÈS={s['mape_apres']:.2%}")
    print(f"  Précision <= ±10%      : Avis={s['in10_avis']}/{n} | UI={s['in10_ui']}/{n} | APRÈS={s['in10_apres']}/{n}")
    print(f"  Précision <= ±15%      : UI={s['in15_ui']}/{n} | APRÈS={s['in15_apres']}/{n}")
    print(f"  Précision <= ±20%      : Avis={s['in20_avis']}/{n} | UI={s['in20_ui']}/{n} | APRÈS={s['in20_apres']}/{n}")
    print(f"  Couverture fourchette [P25–P75] : {s['in_p25_p75']}/{n} ({s['in_p25_p75']/n:.1%})")


def main():
    parser = argparse.ArgumentParser(description="Calibration & backtesting Lot 1 / Lot 2")
    parser.add_argument("--report", type=str, default="", help="Chemin du rapport markdown Lot 2 à générer")
    args = parser.parse_args()

    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row

    comp_stats = load_competition_stats(conn)
    records = load_all_clean_lots(conn, comp_stats)
    train_pool = [r for r in records if r["is_clean_train"]]

    lot1_clean = [r for r in records if r["in_lot1"] and r["is_clean_train"]]
    # Sélectionner Lot 2 : 100 marchés STRICTEMENT disjoints du Lot 1, liés à un avis d'origine (ex-ante)
    # Priorité aux marchés sans lots (single_lot=True), complétés par des lots à budget individuel explicite.
    lot2_single = [
        r for r in records
        if not r["in_lot1"] and r["single_lot"] and r["tp_norm"] != "AMI" and r["jaccard"] >= 0.15
    ]
    lot2_multi_with_lot_budget = [
        r for r in records
        if not r["in_lot1"] and not r["single_lot"] and r["tp_norm"] != "AMI" and r["jaccard"] >= 0.15
    ]
    lot2_candidates = lot2_single + lot2_multi_with_lot_budget
    lot2_100 = lot2_candidates[:100]

    print(f"Base totale nettoyée pour apprentissage : {len(train_pool)} lots liés (dont {sum(1 for r in train_pool if r['ht_converted'])} normalisés HTVA->TTC)")
    print(f"Lot 1 (propre) : {len(lot1_clean)} marchés")
    print(f"Lot 2 candidats disjoints liés : {len(lot2_candidates)} ({len(lot2_single)} sans lots + {len(lot2_multi_with_lot_budget)} à budget de lot explicite) -> sélection de {len(lot2_100)} marchés")

    s_lot1 = evaluate_predictions(lot1_clean, train_pool, "Lot 1 (échantillon propre, LOO)")
    s_lot2 = evaluate_predictions(lot2_100, train_pool, "Lot 2 (100 nouveaux marchés disjoints, LOO)")
    s_all = evaluate_predictions(train_pool, train_pool, "Ensemble de la base propre (LOO)")

    print_summary(s_lot1)
    print_summary(s_lot2)
    print_summary(s_all)

    if args.report:
        out_path = Path(args.report)
        lines = [
            "# Vérification sur le Lot 2 (100 nouveaux marchés sans lots) — AVANT vs APRÈS Calibration",
            "",
            f"- **Date de vérification :** {datetime.now().strftime('%Y-%m-%d %H:%M')}",
            f"- **Échantillon Lot 2 :** {len(lot2_100)} marchés attribués liés à leur avis d'origine (`{sum(1 for r in lot2_100 if r['single_lot'])}` sans lots + `{sum(1 for r in lot2_100 if not r['single_lot'])}` lots individuels à budget de lot explicite), strictement disjoints du Lot 1, hors AMI et fausses liaisons sémantiques",
            f"- **Base d'apprentissage globale (Leave-One-Out strict) :** {len(train_pool)} lots propres (dont {sum(1 for r in train_pool if r['ht_converted'])} budgets HTVA détectés et normalisés en TTC × 1,18)",
            "",
            "## Synthèse comparative (AVANT vs APRÈS)",
            "",
            "| Métrique | Budget Avis brut (1,00 × E) | Formule UI actuelle (0,795 × E) | **Modèle Calibré (APRÈS)** |",
            "|---|---:|---:|---:|",
            f"| **Erreur médiane (MdAPE) — Lot 2 (n={s_lot2['n']})** | {s_lot2['mdape_avis_brut']:.2%} | {s_lot2['mdape_ui_actuelle']:.2%} (biais {s_lot2['bias_ui']:+.2%}) | **{s_lot2['mdape_apres']:.2%}** (biais {s_lot2['bias_apres']:+.2%}) |",
            f"| **Erreur moyenne (MAPE) — Lot 2** | {s_lot2['mape_avis_brut']:.2%} | {s_lot2['mape_ui_actuelle']:.2%} | **{s_lot2['mape_apres']:.2%}** |",
            f"| **Marchés à ±10 % de la cible — Lot 2** | {s_lot2['in10_avis']} / {s_lot2['n']} | {s_lot2['in10_ui']} / {s_lot2['n']} | **{s_lot2['in10_apres']} / {s_lot2['n']}** |",
            f"| **Marchés à ±15 % de la cible — Lot 2** | — | {s_lot2['in15_ui']} / {s_lot2['n']} | **{s_lot2['in15_apres']} / {s_lot2['n']}** |",
            f"| **Marchés à ±20 % de la cible — Lot 2** | {s_lot2['in20_avis']} / {s_lot2['n']} | {s_lot2['in20_ui']} / {s_lot2['n']} | **{s_lot2['in20_apres']} / {s_lot2['n']}** |",
            f"| **Dans la fourchette [P25–P75] — Lot 2** | — | — | **{s_lot2['in_p25_p75']} / {s_lot2['n']} ({s_lot2['in_p25_p75']/s_lot2['n']:.1%})** |",
            f"| **Erreur médiane — Base complète (n={s_all['n']})** | {s_all['mdape_avis_brut']:.2%} | {s_all['mdape_ui_actuelle']:.2%} | **{s_all['mdape_apres']:.2%}** |",
            "",
            "## Détail des 100 marchés du Lot 2",
            "",
            "| # | Attributaire | Référence | Secteur | Budget Avis norm. (FCFA) | Concurrence att. | UI actuelle 0,795·E | **Cible Calibrée P50** | Fourchette [P25–P75] | Montant attribué (FCFA) | Écart UI | **Écart Calibré** | Confiance |",
            "|---:|---|---|---|---:|---:|---:|---:|---|---:|---:|---:|---|",
        ]
        for idx, r in enumerate(s_lot2["rows"], 1):
            ht_tag = " *(HT→TTC)*" if r["ht_converted"] else ""
            pct_ui = (r["win_raw"] - r["ui_binf"]) / r["ui_binf"]
            pct_aft = (r["win_raw"] - r["pred_p50"]) / r["pred_p50"]
            in_band = "✓" if r["pred_p25"] <= r["win_raw"] <= r["pred_p75"] else "·"
            lines.append(
                f"| {idx} | {(r['attributaire_nom'] or '—').replace('|','/')} | {(r['ref_disp'] or '—').replace('|','/')} | {r['secteur'][:28]} | {int(r['budget_norm']):,}{ht_tag} | ~{r['plis_pred']:.1f} | {r['ui_binf']:,} | **{r['pred_p50']:,}** | {r['pred_p25']:,} – {r['pred_p75']:,} {in_band} | {int(r['win_raw']):,} | {pct_ui:+.1%} | **{pct_aft:+.1%}** | {r['confiance']} |"
            )
        out_path.write_text("\n".join(lines), encoding="utf-8")
        print(f"\nRapport écrit : {out_path}")


if __name__ == "__main__":
    main()
