#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
calibrer_previsions_v2.py
=========================
Modèle de prévision V2 — Architecture Conjointe en 2 Étapes DGCMEF + Régime Bimodal
(100% ex-ante, zéro fuite de données, 100% Python stdlib — prêt pour backend/scoring.py).

Fondements empiriques validés sur marches_publics_burkina.db (97 426 offres individuelles) :
  1. Formule DGCMEF exacte vérifiée (MdAPE 0,66%, w médian = 0,600) :
       M     = 0,60 * E + 0,40 * P
       B_inf = 0,85 * M = 0,51 * E + 0,34 * P
       Tol5  = 0,95 * B_inf
       B_sup = 1,15 * M
  2. Bimodalité structurelle de Win / E (n=383 lots liés propres) :
       - Mode 1 (Compétitif DGCMEF, ~75%) : pic autour du point fixe 0,773*E – 0,82*E
       - Vallée (0,86*E – 0,94*E) : faible densité
       - Mode 2 (Oligopole N<=2 ou budget sous-estimé, ~25%) : pic à 0,95*E – 1,00*E
  3. Contrainte absolue de crédibilité :
       prix_recommande >= B_inf_pred * (1 + delta_min)  (garanti à 100%, delta_min = 1,0%)
  4. Architecture V2 en 3 modules (100% ex-ante) :
       - Module 1 (Concurrence) : Régression Ridge (log N) + Logistique L2 IRLS (P(N<=2))
         sur 19 signaux ex-ante + Empirical Bayes Autorité (2 698 lots historiques).
       - Module 2 (Stage 1 — Seuils DGCMEF) : Empirical Bayes parcimonieux sur r_P = P/E
         issu des offres techniquement conformes (Secteur + Tranche budget) -> B_inf_pred.
       - Module 3 (Stage 2 — Prix recommandé & Fourchette) : Statistique d'ordre tronquée
         au seuil Tol5 (utilisant CV_secteur des 97 426 offres) + ajustements régularisés
         (Autorité, Secteur, Tranche, Lot unique vs Multi-lots) + activation bayésienne
         non-linéaire du régime Oligopole Mode 2 (p_low, Autorité M2, COMMUNE, G/E > 3,2%).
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


# =========================================================================
# 0. UTILITAIRES MATHEMATIQUES & ALGEBRE LINEAIRE 100% STDLIB
# =========================================================================
def quantile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    if len(s) == 1:
        return s[0]
    pos = p * (len(s) - 1)
    lo = int(math.floor(pos))
    hi = min(len(s) - 1, lo + 1)
    frac = pos - lo
    return s[lo] * (1.0 - frac) + s[hi] * frac


def shrink_median(vals: list[float], prior: float, k: float) -> float:
    if not vals:
        return prior
    n = len(vals)
    return (n * statistics.median(vals) + k * prior) / (n + k)


def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def norm_ppf(p: float) -> float:
    """Inverse de la CDF normale standard (Acklam, précision < 1e-9, stdlib pur)."""
    p = max(1e-9, min(1.0 - 1e-9, p))
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
         -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00,
         3.754408661907416e+00]
    plow = 0.02425
    phigh = 1.0 - plow
    if p < plow:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1.0)
    if p <= phigh:
        q = p - 0.5
        r = q * q
        return (((((a[0]*r+a[1])*r+a[2])*r+a[3])*r+a[4])*r+a[5])*q / (((((b[0]*r+b[1])*r+b[2])*r+b[3])*r+b[4])*r+1.0)
    q = math.sqrt(-2.0 * math.log(1.0 - p))
    return -(((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1.0)


def _dot(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def _solve_linear(A: list[list[float]], b: list[float]) -> list[float]:
    """Résolution linéaire A x = b par élimination de Gauss avec pivot partiel (petite dim p<=25)."""
    n = len(b)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(M[r][col]))
        if abs(M[piv][col]) < 1e-12:
            continue
        M[col], M[piv] = M[piv], M[col]
        div = M[col][col]
        for j in range(col, n + 1):
            M[col][j] /= div
        for r in range(n):
            if r != col and M[r][col] != 0.0:
                fac = M[r][col]
                for j in range(col, n + 1):
                    M[r][j] -= fac * M[col][j]
    return [M[i][n] for i in range(n)]


def _invert_matrix(A: list[list[float]]) -> list[list[float]]:
    """Inverse d'une petite matrice symétrique définie positive (p<=25)."""
    n = len(A)
    M = [A[i][:] + [1.0 if i == j else 0.0 for j in range(n)] for i in range(n)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(M[r][col]))
        M[col], M[piv] = M[piv], M[col]
        div = M[col][col]
        for j in range(2 * n):
            M[col][j] /= div
        for r in range(n):
            if r != col and M[r][col] != 0.0:
                fac = M[r][col]
                for j in range(2 * n):
                    M[r][j] -= fac * M[col][j]
    return [row[n:] for row in M]


def _mat_vec(A: list[list[float]], v: list[float]) -> list[float]:
    return [_dot(row, v) for row in A]


# =========================================================================
# 1. NORMALISATION TEXTE & FEATURES 100% EX-ANTE
# =========================================================================
def tokenize(text: str) -> set[str]:
    words = re.findall(r"[a-zA-ZéèêàùôîçÉÈÊÀÙÔÎÇ]{4,}", (text or "").lower())
    out = set()
    for w in words:
        w = (w.replace("é", "e").replace("è", "e").replace("ê", "e")
             .replace("à", "a").replace("ù", "u").replace("ô", "o")
             .replace("î", "i").replace("ç", "c"))
        if w not in STOPWORDS:
            out.add(w)
    return out


def jaccard_similarity(text_a: str, text_b: str) -> float:
    if not text_a or not text_b:
        return 1.0
    ta, tb = tokenize(text_a), tokenize(text_b)
    if not ta or not tb:
        return 1.0
    return len(ta & tb) / len(ta | tb)


def norm_lot_num(s) -> str:
    if s is None:
        return ""
    m = re.search(r"(\d+)", str(s))
    return m.group(1) if m else str(s).strip().lower()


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
    if "demande de prix" in s or s.strip() == "dp":
        return "DP"
    if "appel" in s and "offre" in s:
        return "AO"
    if "proposition" in s:
        return "DP_PRO"
    return "AUTRE"


def classify_authority_type(auth: str) -> str:
    a = (auth or "").upper()
    if any(k in a for k in ("COMMUNE", "MAIRIE", "ARRONDISSEMENT")):
        return "COMMUNE"
    if any(k in a for k in ("REGION", "RÉGION", "CONSEIL REGIONAL", "CONSEIL RÉGIONAL", "GOUVERNORAT")):
        return "REGION"
    if any(k in a for k in ("MINISTERE", "MINISTÈRE")):
        return "MINISTERE"
    if any(k in a for k in (
        "UNIVERSITE", "UNIVERSITÉ", "ECOLE", "ÉCOLE", "INSTITUT",
        "CENTRE HOSPITALIER", "CHU", "CHR", "HOPITAL", "HÔPITAL", "CNRST"
    )):
        return "UNIV_HOPITAL"
    if any(k in a for k in (
        "SONABEL", "ONEA", "SONABHY", "SOFITEX", "LONAB", "CNSS", "CARFO",
        "BUMIGEB", "CAMEG", "BAGREPOLE", "ARCEP", "SONATUR", "SOCIETE", "SOCIÉTÉ",
        "OFFICE", "AGENCE", "CAISSE", "FONDS", "CHAMBRE", "AUTORITE", "AUTORITÉ"
    )):
        return "EP_SOC_ETAT"
    return "AUTRE_AUTH"


def detect_financement_type(fin: str) -> str:
    f = (fin or "").lower()
    if any(k in f for k in (
        "banque", "ida", "bad", "uemoa", "afd", "union", "ue", "boad",
        "pnud", "unicef", "bid", "jica", "coop", "bailleur", "fonds mondial",
        "don ", "prêt", "pret", "fida", "oms", "fao", "usaid", "giz", "lux"
    )):
        return "BAILLEUR"
    if any(k in f for k in ("etat", "état", "budget", "trésor", "tresor", "propre", "commune", "région", "region", "fmdl", "minier")):
        return "ETAT_LOCAL"
    return "AUTRE"


def detect_nature_objet(objet: str) -> str:
    s = (objet or "").lower()
    if "commande" in s or "accord-cadre" in s or "accord cadre" in s:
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


def detect_htva_exante(budget_raw: float) -> tuple[float, bool]:
    """
    Normalisation 100% EX-ANTE (ne consulte jamais le résultat ni l'attributaire) :
    détecte la signature arithmétique exacte d'un budget TTC rond divisé par 1,18
    (ex : 59 322 034 * 1,18 = 70 000 000).
    """
    b = float(budget_raw or 0)
    if b <= 0:
        return b, False
    if int(round(b)) % 1000 != 0:
        b_ttc = b * TVA_BF
        if abs(b_ttc - round(b_ttc, -3)) <= 15:
            return round(b_ttc), True
    return b, False


# =========================================================================
# 2. MODULE 1 : MODELE EX-ANTE DE CONCURRENCE (RIDGE log N + LOGIT L2 IRLS)
# =========================================================================
class CompetitionModelV2:
    """
    Prédit en 100% ex-ante (implémentation 100% stdlib, LOO exact par downdate) :
      - n_pred : nombre attendu de plis
      - p_low  : probabilité calibrée P(N <= 2) (risque de régime oligopole)
    """

    def __init__(self, comp_all: list[dict], lam_ridge: float = 20.0, lam_logit: float = 15.0):
        self.lam_ridge = lam_ridge
        self.lam_logit = lam_logit
        self.comp_linked = [c for c in comp_all if c["has_avis"]]

        self.by_auth_all = defaultdict(list)
        for c in comp_all:
            if c["autorite"]:
                self.by_auth_all[c["autorite"]].append(
                    (c["res_id"], c["avis_id"], math.log(c["n_bids"]), float(c["is_low_comp"]))
                )
        self.g_ln_all = statistics.mean([math.log(c["n_bids"]) for c in comp_all]) if comp_all else math.log(5.0)
        self.g_lw_all = statistics.mean([float(c["is_low_comp"]) for c in comp_all]) if comp_all else 0.25

        self.X: list[list[float]] = []
        self.y_ln: list[float] = []
        self.y_lw: list[float] = []
        self.idx_res = defaultdict(list)
        self.idx_avis = defaultdict(list)

        for i, c in enumerate(self.comp_linked):
            a_ln, a_lw = self._auth_prior(c["autorite"], c["res_id"], c["avis_id"])
            self.X.append(self._features(c, a_ln, a_lw))
            self.y_ln.append(math.log(c["n_bids"]))
            self.y_lw.append(float(c["is_low_comp"]))
            self.idx_res[c["res_id"]].append(i)
            if c["avis_id"] is not None:
                self.idx_avis[c["avis_id"]].append(i)

        self.p = len(self.X[0]) if self.X else 19
        self._fit_global()

    def _auth_prior(self, autorite: str, excl_res_id=None, excl_avis_id=None, k: float = 6.0) -> tuple[float, float]:
        if not autorite:
            return 0.0, 0.0
        vals = [
            (ln, lw) for r0, a0, ln, lw in self.by_auth_all.get(autorite, [])
            if (excl_res_id is None or r0 != excl_res_id) and (excl_avis_id is None or a0 != excl_avis_id)
        ]
        if not vals:
            return 0.0, 0.0
        n = len(vals)
        m_ln = (sum(v[0] for v in vals) + k * self.g_ln_all) / (n + k) - self.g_ln_all
        m_lw = (sum(v[1] for v in vals) + k * self.g_lw_all) / (n + k) - self.g_lw_all
        return m_ln, m_lw

    @staticmethod
    def _features(r: dict, a_ln: float, a_lw: float) -> list[float]:
        d = r.get("delai_jours")
        dao = r.get("cout_dao") or 0
        tier = r.get("tier_exante") or r.get("tier") or "NC"
        nl = r.get("nb_lots") or r.get("nb_lots_avis") or 1
        sect = r.get("secteur") or ""
        return [
            1.0,
            a_ln,
            a_lw,
            1.0 if r.get("auth_type") in ("REGION", "COMMUNE") else 0.0,
            1.0 if r.get("auth_type") == "MINISTERE" else 0.0,
            1.0 if tier == "<10M" else 0.0,
            1.0 if tier == ">=100M" else 0.0,
            1.0 if r.get("tp_norm") == "AO" else 0.0,
            1.0 if r.get("has_agr") else 0.0,
            1.0 if r.get("fin_type") == "BAILLEUR" else 0.0,
            1.0 if (d is not None and d >= 21) else 0.0,
            1.0 if (0 < dao <= 20000) else 0.0,
            1.0 if (dao > 50000) else 0.0,
            1.0 if nl <= 1 else 0.0,
            1.0 if sect == "Santé, Médical & Pharmacie" else 0.0,
            1.0 if sect == "Mobilier & Fournitures de Bureau" else 0.0,
            1.0 if sect == "Gardiennage & Sécurité" else 0.0,
            1.0 if sect == "Informatique & Télécoms" else 0.0,
            1.0 if sect == "BTP, Génie Civil & Construction" else 0.0,
        ]

    def _fit_global(self):
        p = self.p
        # 1. Ridge fermé pour log(N)
        XtX = [[self.lam_ridge if (i == j and i > 0) else 0.0 for j in range(p)] for i in range(p)]
        Xty = [0.0] * p
        for x, y in zip(self.X, self.y_ln):
            for i in range(p):
                xi = x[i]
                if xi != 0.0:
                    Xty[i] += xi * y
                    row = XtX[i]
                    for j in range(p):
                        row[j] += xi * x[j]
        self.XtX = XtX
        self.Xty = Xty
        self.w_ridge = _solve_linear(XtX, Xty)

        # 2. Logistic L2 par Newton-Raphson / IRLS (converge en 6-8 itérations exactes!)
        w = [0.0] * p
        for _ in range(10):
            H = [[self.lam_logit if (i == j and i > 0) else 0.0 for j in range(p)] for i in range(p)]
            g = [self.lam_logit * w[i] if i > 0 else 0.0 for i in range(p)]
            for x, y in zip(self.X, self.y_lw):
                z = max(-15.0, min(15.0, _dot(x, w)))
                pr = 1.0 / (1.0 + math.exp(-z))
                wt = pr * (1.0 - pr)
                diff = pr - y
                for i in range(p):
                    xi = x[i]
                    if xi != 0.0:
                        g[i] += xi * diff
                        row = H[i]
                        wxi = wt * xi
                        for j in range(p):
                            row[j] += wxi * x[j]
            step = _solve_linear(H, g)
            max_step = max(abs(s) for s in step)
            w = [wi - si for wi, si in zip(w, step)]
            if max_step < 1e-6:
                break

        self.w_logit = w
        self.pr_g = [1.0 / (1.0 + math.exp(-max(-15.0, min(15.0, _dot(x, w))))) for x in self.X]
        H_fin = [[self.lam_logit if (i == j and i > 0) else 0.0 for j in range(p)] for i in range(p)]
        for x, pr in zip(self.X, self.pr_g):
            wt = pr * (1.0 - pr)
            for i in range(p):
                xi = x[i]
                if xi != 0.0:
                    wxi = wt * xi
                    row = H_fin[i]
                    for j in range(p):
                        row[j] += wxi * x[j]
        self.H_inv = _invert_matrix(H_fin)

    def predict(self, rec: dict, exclude_res_id=None, exclude_avis_id=None) -> tuple[float, float]:
        ex = set()
        if exclude_res_id is not None:
            ex.update(self.idx_res.get(exclude_res_id, []))
        if exclude_avis_id is not None:
            ex.update(self.idx_avis.get(exclude_avis_id, []))

        if ex:
            p = self.p
            XtX_d = [row[:] for row in self.XtX]
            Xty_d = self.Xty[:]
            grad_e = [0.0] * p
            for idx in ex:
                x = self.X[idx]
                yln = self.y_ln[idx]
                diff_l = self.pr_g[idx] - self.y_lw[idx]
                for i in range(p):
                    xi = x[i]
                    if xi != 0.0:
                        Xty_d[i] -= xi * yln
                        grad_e[i] += xi * diff_l
                        row = XtX_d[i]
                        for j in range(p):
                            row[j] -= xi * x[j]
            w_r = _solve_linear(XtX_d, Xty_d)
            delta_wl = _mat_vec(self.H_inv, grad_e)
            w_l = [wi + di for wi, di in zip(self.w_logit, delta_wl)]
        else:
            w_r = self.w_ridge
            w_l = self.w_logit

        a_ln, a_lw = self._auth_prior(rec.get("autorite", ""), exclude_res_id, exclude_avis_id)
        x = self._features(rec, a_ln, a_lw)
        n_pred = max(1.1, min(25.0, math.exp(_dot(x, w_r))))
        p_low = 1.0 / (1.0 + math.exp(-max(-15.0, min(15.0, _dot(x, w_l)))))
        return n_pred, p_low


# =========================================================================
# 3. MODULES 2 & 3 : CALIBRATEUR BIMODAL DGCMEF V2 (STAGE 1 + STAGE 2)
# =========================================================================
class BimodalDGCMEFCalibratorV2:
    """
    Modèle final V2 (Architecture 2 étapes DGCMEF + Activation Bimodale Oligopole) :
      - Stage 1 : r_P = P/E (Empirical Bayes parcimonieux sur offres réelles : Secteur + Tranche budget)
                  -> M = (0,60 + 0,40 * r_P) * E
                  -> B_inf_pred = 0,85 * M, Tol5_pred = 0,95 * B_inf_pred, B_sup_pred = 1,15 * M
      - Stage 2 : prix_recommande = max(B_inf_pred * (1 + delta_min), ratio_bimodal * E)
                  avec garantie absolue prix_recommande >= B_inf_pred (100% crédible).
    """

    def __init__(
        self,
        train_rows: list[dict],
        sector_cv_rows: list[tuple],
        delta_base: float = 0.020,
        delta_min: float = 0.010,
        single_lot_boost: float = 0.012,
        oligo_thresh: float = 0.40,
        oligo_slope: float = 14.0,
        oligo_cap: float = 0.945,
        band_quantiles: tuple[float, float] = (0.24, 0.76),
    ):
        self.delta_base = delta_base
        self.delta_min = delta_min
        self.single_lot_boost = single_lot_boost
        self.oligo_thresh = oligo_thresh
        self.oligo_slope = oligo_slope
        self.oligo_cap = oligo_cap
        self.band_quantiles = band_quantiles

        # Statistiques Stage 1 (r_P = P/E issu des offres individuelles / B_inf réelles)
        self.rp_all: list[float] = []
        self.rp_by_sect = defaultdict(list)
        self.rp_by_tier = defaultdict(list)

        # Statistiques Stage 2 (Win/E et fréquence Mode 2 par autorité / secteur / tranche)
        self.w_all: list[float] = []
        self.w_by_sect = defaultdict(list)
        self.w_by_tier = defaultdict(list)
        self.w_by_auth = defaultdict(list)
        self.oligo_by_auth = defaultdict(list)

        for t in train_rows:
            rt = t["ratio_exante"]
            self.w_all.append(rt)
            self.w_by_sect[t["secteur"]].append(rt)
            self.w_by_tier[t["tier_exante"]].append(rt)
            if t["autorite"]:
                self.w_by_auth[t["autorite"]].append(rt)
                self.oligo_by_auth[t["autorite"]].append(1.0 if rt >= 0.92 else 0.0)
            if t.get("rP_train") is not None:
                rp = t["rP_train"]
                self.rp_all.append(rp)
                self.rp_by_sect[t["secteur"]].append(rp)
                self.rp_by_tier[t["tier_exante"]].append(rp)

        self.g_rp = statistics.median(self.rp_all) if self.rp_all else 0.845
        self.g_w = statistics.median(self.w_all) if self.w_all else 0.820

        # Dispersion sectorielle CV issue des ~97 426 offres (LOO-safe)
        self.global_cv = statistics.median([x[3] for x in sector_cv_rows]) if sector_cv_rows else 0.093
        self.cv_by_sect = defaultdict(list)
        for sect, rid, aid, cv, pw, nb in sector_cv_rows:
            self.cv_by_sect[sect].append((rid, aid, cv))

    def _get_sector_cv(self, sect: str, excl_res_id=None, excl_avis_id=None) -> float:
        vals = [
            cv for r0, a0, cv in self.cv_by_sect.get(sect, [])
            if (excl_res_id is None or r0 != excl_res_id) and (excl_avis_id is None or a0 != excl_avis_id)
        ]
        if len(vals) >= 10:
            return (len(vals) * statistics.median(vals) + 10.0 * self.global_cv) / (len(vals) + 10.0)
        return self.global_cv

    def predict(self, rec: dict, n_pred: float, p_low: float, exclude_res_id=None, exclude_avis_id=None) -> dict:
        E = float(rec["budget_exante"])
        sect = rec["secteur"]
        tier = rec["tier_exante"]
        auth = rec.get("autorite") or ""

        # --- STAGE 1 : Estimation exacte DGCMEF (M = 0.60*E + 0.40*P) ---
        rP = shrink_median(self.rp_by_sect.get(sect, []), self.g_rp, 12.0)
        rP += 0.25 * (shrink_median(self.rp_by_tier.get(tier, []), self.g_rp, 18.0) - self.g_rp)
        rP = max(0.70, min(1.03, rP))

        M_pred = (0.60 + 0.40 * rP) * E
        binf_pred = 0.85 * M_pred
        tol5_pred = 0.95 * binf_pred
        bsup_pred = 1.15 * M_pred
        binf_ratio = binf_pred / E  # = 0.51 + 0.34 * rP

        # --- STAGE 2A : Cible Mode 1 (Compétitif DGCMEF + Statistique d'ordre tronquée à Tol5) ---
        sigma = self._get_sector_cv(sect, exclude_res_id, exclude_avis_id)
        tol5_e = 0.95 * binf_ratio
        sd = max(0.03, sigma * rP)
        z0 = (tol5_e - rP) / sd
        p_surv = max(0.05, 1.0 - norm_cdf(z0))
        n_surv = max(1.0, max(3.0, n_pred) * p_surv)
        q_eff = max(0.001, min(0.999, norm_cdf(z0) + (1.0 / (n_surv + 1.0)) * p_surv))
        rW_os = rP + sd * norm_ppf(q_eff)
        delta_os = max(0.0, rW_os / binf_ratio - 1.0)

        shift = 0.0
        a_vals = self.w_by_auth.get(auth, [])
        if len(a_vals) >= 2:
            shift += 0.40 * (shrink_median(a_vals, self.g_w, 6.0) - self.g_w)
        s_vals = self.w_by_sect.get(sect, [])
        if len(s_vals) >= 5:
            shift += 0.25 * (shrink_median(s_vals, self.g_w, 15.0) - self.g_w)
        t_vals = self.w_by_tier.get(tier, [])
        if len(t_vals) >= 5:
            shift += 0.15 * (shrink_median(t_vals, self.g_w, 18.0) - self.g_w)

        is_single = (rec.get("nb_lots_avis", 1) <= 1) and rec.get("single_lot", True)
        sl_adj = self.single_lot_boost if is_single else -0.5 * self.single_lot_boost

        delta_m1 = max(self.delta_min, self.delta_base + sl_adj + 0.20 * (delta_os - 0.02) + shift / binf_ratio)
        ratio_m1 = max(binf_ratio * (1.0 + self.delta_min), min(0.92, binf_ratio * (1.0 + delta_m1)))

        # --- STAGE 2B : Activation bayésienne non-linéaire du Régime Oligopole (Mode 2) ---
        s_oligo = p_low
        oa = self.oligo_by_auth.get(auth, [])
        if len(oa) >= 2:
            p_auth_m2 = (sum(oa) + 4.0 * 0.25) / (len(oa) + 4.0)
            s_oligo = 0.65 * s_oligo + 0.35 * p_auth_m2
        if rec.get("auth_type") == "COMMUNE":
            s_oligo += 0.14
        if rec.get("gar_ratio") is not None and rec["gar_ratio"] > 0.032:
            s_oligo += 0.25

        gate = 1.0 / (1.0 + math.exp(-self.oligo_slope * (s_oligo - self.oligo_thresh)))
        gate0 = 1.0 / (1.0 + math.exp(-self.oligo_slope * (0.20 - self.oligo_thresh)))
        gate_eff = max(0.0, (gate - gate0) / max(1e-6, 1.0 - gate0))

        ratio_m2 = max(ratio_m1, self.oligo_cap)
        ratio_final = ratio_m1 + gate_eff * (ratio_m2 - ratio_m1)

        # --- CONTRAINTE ABSOLUE DE CREDIBILITE : prix_recommande >= B_inf_pred * (1 + delta_min) ---
        p50 = max(binf_pred * (1.0 + self.delta_min), min(E * 1.01, ratio_final * E))

        # --- Fourchette [P25, P75] calibrée & profils tactiques ---
        seg_vals = s_vals if len(s_vals) >= 12 else self.w_all
        seg_med = statistics.median(seg_vals) if seg_vals else 0.82
        rel_lo = max(0.05, (seg_med - quantile(seg_vals, self.band_quantiles[0])) / seg_med)
        rel_hi = max(0.08, (quantile(seg_vals, self.band_quantiles[1]) - seg_med) / seg_med)
        rel_hi = min(0.22, rel_hi + 0.06 * min(1.0, max(0.0, s_oligo - 0.22) / 0.25))

        p25 = max(tol5_pred * 0.95, min(binf_pred, p50 * (1.0 - rel_lo)))
        p75 = min(E * 1.01, max(p50 * (1.0 + rel_hi), binf_pred * 1.11))

        # Profils tactiques prêts pour market.html (tous >= borne_inf_pred!)
        prix_agressif = round(max(binf_pred * 1.005, min(p50, binf_pred * 1.015)))
        prix_recommande = round(p50)
        prix_prudent = round(min(E * 1.00, max(prix_recommande * 1.03, p75)))

        # Régime & Indice de confiance
        if gate_eff >= 0.45:
            regime = "Oligopole / Faible concurrence"
        elif gate_eff >= 0.15:
            regime = "Intermédiaire"
        else:
            regime = "Compétitif DGCMEF"

        n_rp_sect = len(self.rp_by_sect.get(sect, []))
        if n_rp_sect >= 20 and (len(a_vals) >= 3 or len(s_vals) >= 30):
            confiance = "Élevé"
        elif n_rp_sect >= 8 or len(s_vals) >= 12:
            confiance = "Moyen"
        else:
            confiance = "Faible"

        return {
            "prix_recommande": prix_recommande,
            "prix_agressif": prix_agressif,
            "prix_prudent": prix_prudent,
            "pred_p50": prix_recommande,
            "pred_p25": round(p25),
            "pred_p75": round(p75),
            "borne_inf_pred": round(binf_pred),
            "tol5_pred": round(tol5_pred),
            "borne_sup_pred": round(bsup_pred),
            "moyenne_ponderee_pred": round(M_pred),
            "ratio_p_moyen_pred": round(rP, 4),
            "delta_vs_binf_pct": round(100.0 * (prix_recommande / binf_pred - 1.0), 2),
            "concurrents_attendus": round(n_pred, 1),
            "prob_faible_concurrence": round(p_low, 3),
            "score_oligopole": round(s_oligo, 3),
            "regime": regime,
            "confiance": confiance,
            "sigma_secteur": round(sigma, 4),
        }


# =========================================================================
# 4. CHARGEMENT PROPRE DES DONNEES DEPUIS SQLITE & BACKTESTING LOO STRICT
# =========================================================================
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
                        parts[1], parts[2],
                        int(parts[3].replace(",", "")),
                        int(parts[4].replace(",", "")),
                    ))
    return items


def _extract_bids_rP(conn: sqlite3.Connection, lot_id: int, E: float) -> Optional[float]:
    rows = conn.execute("""
        SELECT
            COALESCE(montant_corrige_ttc_max, montant_corrige_ttc_min, montant_lu_ttc_max, montant_lu_ttc_min) AS m_ttc,
            COALESCE(montant_corrige_htva_max, montant_corrige_htva_min, montant_lu_htva_max, montant_lu_htva_min) AS m_ht,
            conformite, categorie_rejet, est_attributaire
        FROM resultats_soumissionnaires
        WHERE lot_id = ?
    """, (lot_id,)).fetchall()
    vals_all, vals_tech = [], []
    for s in rows:
        m = s["m_ttc"] or s["m_ht"]
        if not m or m <= 0:
            continue
        if s["m_ht"] and not s["m_ttc"] and 0.45 * E <= m * TVA_BF <= 1.45 * E and abs(m * TVA_BF - E) < abs(m - E):
            m = m * TVA_BF
        if not (0.40 * E <= m <= 1.45 * E):
            continue
        vals_all.append(m)
        conf_s = (s["conformite"] or "").lower()
        cat_s = (s["categorie_rejet"] or "").upper()
        is_tech_rej = cat_s in ("TECHNIQUE", "ADMINISTRATIF")
        is_oab = "ANORMALEMENT" in cat_s or "BASSE" in cat_s
        is_conf = conf_s.startswith("conf") or conf_s.startswith("ret") or s["est_attributaire"] == 1
        if (is_conf or is_oab) and not is_tech_rej:
            vals_tech.append(m)
    p_val = statistics.mean(vals_tech) if len(vals_tech) >= 2 else (statistics.mean(vals_all) if len(vals_all) >= 2 else None)
    return (p_val / E) if p_val else None


def load_database_for_v2(conn: sqlite3.Connection) -> dict:
    # A. Dispersion sectorielle depuis les 97 426 offres individuelles
    bid_rows = conn.execute("""
        SELECT
            rs.lot_id, rl.resultat_id AS res_id, rm.annonce_avis_id AS avis_id,
            COALESCE(rs.montant_corrige_ttc_max, rs.montant_corrige_ttc_min, rs.montant_lu_ttc_max, rs.montant_lu_ttc_min) AS m_ttc,
            COALESCE(rs.montant_corrige_htva_max, rs.montant_corrige_htva_min, rs.montant_lu_htva_max, rs.montant_lu_htva_min) AS m_ht,
            COALESCE(rl.montant_attribue_max_fcfa, rl.montant_attribue_min_fcfa) AS win,
            COALESCE(a.secteur_activite, rm.secteur_activite, 'Autre') AS secteur
        FROM resultats_soumissionnaires rs
        JOIN resultats_lots rl ON rs.lot_id = rl.id
        JOIN resultats_marches rm ON rl.resultat_id = rm.id
        LEFT JOIN annonces_avis a ON rm.annonce_avis_id = a.id
        WHERE COALESCE(rl.est_infructueux, 0) = 0
          AND COALESCE(rl.montant_attribue_max_fcfa, rl.montant_attribue_min_fcfa, 0) > 0
    """).fetchall()
    by_lot = defaultdict(list)
    meta = {}
    for s in bid_rows:
        win = s["win"]
        m = s["m_ttc"] or s["m_ht"]
        if not m or m <= 0:
            continue
        rat = m / win
        if s["m_ht"] and not s["m_ttc"] and 0.78 <= (m * TVA_BF) / win <= 1.25 and abs(m * TVA_BF - win) < abs(m - win):
            rat = (m * TVA_BF) / win
        if 0.50 <= rat <= 1.80:
            by_lot[s["lot_id"]].append(rat)
            meta[s["lot_id"]] = (s["secteur"], s["res_id"], s["avis_id"])
    sector_cv_rows = []
    for lid, vals in by_lot.items():
        if len(vals) >= 3:
            mr = statistics.mean(vals)
            cv = statistics.stdev(vals) / mr
            sect, rid, aid = meta[lid]
            sector_cv_rows.append((sect, rid, aid, cv, mr, len(vals)))

    # B. Base concurrence (tous lots attribués avec N réel connu)
    c_rows = conn.execute("""
        SELECT
            rl.id AS lot_id, rm.id AS res_id, rm.annonce_avis_id AS avis_id,
            COALESCE(rl.nombre_plis_recus, NULLIF((SELECT COUNT(*) FROM resultats_soumissionnaires rs WHERE rs.lot_id = rl.id), 0)) AS n_bids,
            COALESCE(a.secteur_activite, rm.secteur_activite, 'Autre') AS secteur,
            COALESCE(a.autorite_contractante, rm.autorite_contractante, '') AS autorite,
            a.type_procedure AS tp, a.categorie_marche AS cat,
            COALESCE(a.objet_marche, rm.objet, '') AS objet, COALESCE(rm.objet, '') AS rm_objet,
            a.budget_previsionnel_fcfa AS avis_budget,
            COALESCE(rl.budget_lot_max_fcfa, rl.budget_lot_min_fcfa) AS lot_budget,
            a.cout_acquisition_dossier_fcfa AS cout_dao,
            COALESCE(a.source_financement, rm.financement, '') AS financement,
            a.date_parution_iso, a.date_limite_depot_iso,
            a.qualifications_ou_agrement AS qualif,
            COALESCE(a.nombre_lots, rm.nombre_lots, 1) AS nb_lots
        FROM resultats_lots rl
        JOIN resultats_marches rm ON rl.resultat_id = rm.id
        LEFT JOIN annonces_avis a ON rm.annonce_avis_id = a.id
        WHERE COALESCE(rl.est_infructueux, 0) = 0
    """).fetchall()
    comp_data = []
    for r in c_rows:
        nb = r["n_bids"]
        if not nb or nb <= 0 or nb > 60:
            continue
        sect = r["secteur"] or "Autre"
        if "agrément" in sect.lower() or "répertoire" in sect.lower():
            continue
        tp = normalize_procedure(r["tp"])
        if tp == "AMI":
            continue
        if r["avis_id"] is not None and jaccard_similarity(r["objet"], r["rm_objet"]) < 0.15:
            continue
        b = r["lot_budget"] or r["avis_budget"] or 0
        comp_data.append({
            "lot_id": r["lot_id"], "res_id": r["res_id"], "avis_id": r["avis_id"],
            "n_bids": int(nb), "is_low_comp": 1 if nb <= 2 else 0,
            "secteur": sect, "autorite": (r["autorite"] or "").strip(),
            "auth_type": classify_authority_type(r["autorite"] or ""),
            "tp_norm": tp, "tier": budget_tier(b) if b > 0 else "NC",
            "cout_dao": r["cout_dao"],
            "fin_type": detect_financement_type(r["financement"] or ""),
            "delai_jours": compute_delai_jours(r["date_parution_iso"], r["date_limite_depot_iso"]),
            "has_agr": bool(r["qualif"] and len(r["qualif"].strip()) > 3 and "null" not in r["qualif"].lower()),
            "nb_lots": int(r["nb_lots"] or 1),
            "has_avis": r["avis_id"] is not None,
        })

    # C. Lots liés V1 (exactement alignés sur Lot 1 / Lot 2) + Extension detail_lots + Unlinked priors
    lot1_keys = parse_lot1_keys(LOT1_MD_PATH)
    rows_v1 = conn.execute("""
        SELECT
            rl.id AS lot_id, rm.id AS res_id, rm.annonce_avis_id,
            COALESCE(NULLIF(TRIM(a.reference_dossier),''), NULLIF(TRIM(rm.reference_dossier),''), a.id, rm.id) AS ref_disp,
            COALESCE(a.type_procedure, 'Inconnu') AS tp,
            COALESCE(a.secteur_activite, rm.secteur_activite, 'Autre') AS secteur,
            COALESCE(a.autorite_contractante, rm.autorite_contractante, '') AS autorite,
            COALESCE(a.objet_marche, rm.objet, '') AS objet,
            COALESCE(rm.objet, '') AS rm_objet, COALESCE(rl.intitule_lot, '') AS intitule_lot,
            COALESCE(a.nombre_lots, 1) AS nb_lots_avis,
            a.budget_previsionnel_fcfa AS avis_budget,
            COALESCE(rl.budget_lot_max_fcfa, rl.budget_lot_min_fcfa) AS lot_budget,
            COALESCE(rm.budget_previsionnel_max_fcfa, rm.budget_previsionnel_min_fcfa) AS rm_budget,
            rl.attributaire_nom,
            COALESCE(rl.montant_attribue_max_fcfa, rl.montant_attribue_min_fcfa) AS win_raw,
            rl.borne_inf_basse_fcfa, rl.seuil_tolerance_5pct_fcfa,
            rl.nombre_plis_recus AS plis_reels,
            a.date_parution_iso, a.date_limite_depot_iso,
            a.cout_acquisition_dossier_fcfa AS cout_dao,
            a.garantie_soumission_fcfa AS garantie_avis,
            COALESCE(a.source_financement, rm.financement, '') AS financement,
            a.qualifications_ou_agrement AS qualif,
            (SELECT COUNT(*) FROM resultats_lots rl2 WHERE rl2.resultat_id = rm.id) AS res_nb_lots,
            (SELECT COUNT(*) FROM resultats_soumissionnaires rs WHERE rs.lot_id = rl.id) AS nb_soum
        FROM resultats_lots rl
        JOIN resultats_marches rm ON rl.resultat_id = rm.id
        JOIN annonces_avis a ON rm.annonce_avis_id = a.id
        WHERE COALESCE(rl.est_infructueux, 0) = 0
          AND COALESCE(rl.montant_attribue_max_fcfa, rl.montant_attribue_min_fcfa, 0) > 0
          AND (
              (COALESCE(a.nombre_lots, 1) <= 1 AND COALESCE(rm.nombre_lots, 1) <= 1
               AND (SELECT COUNT(*) FROM resultats_lots rl2 WHERE rl2.resultat_id = rm.id) = 1
               AND a.budget_previsionnel_fcfa > 0)
              OR COALESCE(rl.budget_lot_max_fcfa, rl.budget_lot_min_fcfa, 0) > 0
          )
        ORDER BY rm.date_iso DESC, rm.id DESC
    """).fetchall()

    def finalize_record(base: dict, gar_lot: Optional[float], real_binf_raw, real_tol5_raw) -> dict:
        b_ex, ht_ex = detect_htva_exante(base["budget_raw"])
        base["budget_exante"] = b_ex
        base["ht_exante"] = ht_ex
        base["ratio_exante"] = base["win_raw"] / b_ex
        base["tier_exante"] = budget_tier(b_ex)
        base["auth_type"] = classify_authority_type(base["autorite"])
        base["gar_ratio"] = (gar_lot / b_ex) if (gar_lot and gar_lot > 0 and b_ex > 0) else None
        # Real DGCMEF thresholds (for evaluation and Stage 1 training r_P only)
        rb = float(real_binf_raw) if (real_binf_raw and real_binf_raw > 0) else None
        rt5 = float(real_tol5_raw) if (real_tol5_raw and real_tol5_raw > 0) else None
        if rb:
            rt5 = rt5 or (0.95 * rb)
        elif rt5:
            rb = rt5 / 0.95
        if rb and not (0.40 <= rb / b_ex <= 1.30):
            rb, rt5 = None, None
        base["real_binf"] = rb
        base["real_tol5"] = rt5

        rp_bids = _extract_bids_rP(conn, base["lot_id"], b_ex) if base.get("lot_id") else None
        rp_binf = None
        if rb:
            imp = (rb / b_ex - 0.51) / 0.34
            if 0.40 <= imp <= 1.35:
                rp_binf = imp
        base["rP_train"] = rp_bids or rp_binf
        return base

    v1_all, seen_v1, seen_lot_ids, seen_res_win = [], set(), set(), set()
    for r in rows_v1:
        b_raw = r["lot_budget"] or r["avis_budget"] or r["rm_budget"]
        if not b_raw or b_raw <= 0:
            continue
        dk = ((r["attributaire_nom"] or "").strip(), (r["ref_disp"] or "").strip(), int(b_raw), int(r["win_raw"]))
        if dk in seen_v1:
            continue
        seen_v1.add(dk)
        seen_lot_ids.add(r["lot_id"])
        seen_res_win.add((r["res_id"], int(r["win_raw"])))
        jac = jaccard_similarity(r["objet"], (r["rm_objet"] + " " + r["intitule_lot"]).strip())
        tp_norm = normalize_procedure(r["tp"])
        single = (r["res_nb_lots"] == 1)
        gar_lot = r["garantie_avis"] if single else None
        rec = finalize_record({
            "lot_id": r["lot_id"], "res_id": r["res_id"], "annonce_avis_id": r["annonce_avis_id"],
            "ref_disp": r["ref_disp"], "tp_norm": tp_norm, "secteur": r["secteur"],
            "autorite": (r["autorite"] or "").strip(), "objet": r["objet"],
            "attributaire_nom": r["attributaire_nom"], "budget_raw": float(b_raw),
            "win_raw": float(r["win_raw"]), "single_lot": single,
            "nb_lots_avis": int(r["nb_lots_avis"] or 1), "jaccard": jac,
            "delai_jours": compute_delai_jours(r["date_parution_iso"], r["date_limite_depot_iso"]),
            "cout_dao": r["cout_dao"], "fin_type": detect_financement_type(r["financement"]),
            "has_agr": bool(r["qualif"] and len(r["qualif"].strip()) > 3 and "null" not in r["qualif"].lower()),
            "nature": detect_nature_objet(r["objet"]),
            "in_lot1": any((x[0] == dk[0] and x[2] == int(b_raw) and x[3] == int(r["win_raw"])) or (x[1] == dk[1] and x[0] == dk[0]) for x in lot1_keys),
            "source_pool": "v1",
        }, gar_lot, r["borne_inf_basse_fcfa"], r["seuil_tolerance_5pct_fcfa"])
        rec["is_clean_train"] = (tp_norm != "AMI" and jac >= 0.15 and 0.30 <= rec["ratio_exante"] <= 1.35)
        v1_all.append(rec)

    v1_clean = [r for r in v1_all if r["is_clean_train"]]
    lot1_clean = [r for r in v1_all if r["in_lot1"] and r["is_clean_train"]]
    lot2_100 = (
        [r for r in v1_all if not r["in_lot1"] and r["single_lot"] and r["tp_norm"] != "AMI" and r["jaccard"] >= 0.15]
        + [r for r in v1_all if not r["in_lot1"] and not r["single_lot"] and r["tp_norm"] != "AMI" and r["jaccard"] >= 0.15]
    )[:100]

    # Extension propre 100% ex-ante via detail_lots
    dl_rows = conn.execute("""
        SELECT
            rl.id AS lot_id, rm.id AS res_id, a.id AS annonce_avis_id,
            COALESCE(NULLIF(TRIM(a.reference_dossier),''), NULLIF(TRIM(rm.reference_dossier),''), a.id, rm.id) AS ref_disp,
            COALESCE(a.type_procedure, 'Inconnu') AS tp,
            COALESCE(a.secteur_activite, rm.secteur_activite, 'Autre') AS secteur,
            COALESCE(a.autorite_contractante, rm.autorite_contractante, '') AS autorite,
            COALESCE(a.objet_marche, rm.objet, '') AS objet, COALESCE(rm.objet, '') AS rm_objet,
            COALESCE(rl.intitule_lot, '') AS intitule_lot,
            rl.numero_lot AS rl_num, dl.numero_lot AS dl_num,
            COALESCE(dl.titre, '') AS dl_titre, COALESCE(dl.description, '') AS dl_desc,
            dl.montant_fcfa AS dl_budget, dl.caution_fcfa AS dl_caution,
            rl.attributaire_nom,
            COALESCE(rl.montant_attribue_max_fcfa, rl.montant_attribue_min_fcfa) AS win_raw,
            rl.borne_inf_basse_fcfa, rl.seuil_tolerance_5pct_fcfa,
            COALESCE(a.nombre_lots, 1) AS nb_lots_avis,
            a.date_parution_iso, a.date_limite_depot_iso,
            a.cout_acquisition_dossier_fcfa AS cout_dao,
            COALESCE(a.source_financement, rm.financement, '') AS financement,
            a.qualifications_ou_agrement AS qualif,
            (SELECT COUNT(*) FROM resultats_lots rl2 WHERE rl2.resultat_id = rm.id) AS res_nb_lots
        FROM resultats_lots rl
        JOIN resultats_marches rm ON rl.resultat_id = rm.id
        JOIN annonces_avis a ON rm.annonce_avis_id = a.id
        JOIN detail_lots dl ON dl.annonce_id = a.id
        WHERE COALESCE(rl.est_infructueux, 0) = 0
          AND COALESCE(rl.montant_attribue_max_fcfa, rl.montant_attribue_min_fcfa, 0) > 0
          AND dl.montant_fcfa > 0
    """).fetchall()
    dl_new, seen_dl = [], set()
    for r in dl_rows:
        if r["lot_id"] in seen_lot_ids:
            continue
        if norm_lot_num(r["rl_num"]) != norm_lot_num(r["dl_num"]) or not norm_lot_num(r["rl_num"]):
            continue
        tp_norm = normalize_procedure(r["tp"])
        if tp_norm == "AMI":
            continue
        jac_o = jaccard_similarity(r["objet"], r["rm_objet"])
        dl_txt = (r["dl_titre"] + " " + r["dl_desc"]).strip()
        jac_l = jaccard_similarity(r["intitule_lot"], dl_txt) if (r["intitule_lot"] and dl_txt) else jac_o
        if jac_o < 0.15 or (r["intitule_lot"] and dl_txt and jac_l < 0.15):
            continue
        if (r["res_id"], int(r["win_raw"])) in seen_res_win:
            continue
        dk = ((r["attributaire_nom"] or "").strip(), (r["ref_disp"] or "").strip(), int(r["dl_budget"]), int(r["win_raw"]))
        if dk in seen_dl:
            continue
        b_ex, _ = detect_htva_exante(r["dl_budget"])
        if not (0.30 <= r["win_raw"] / b_ex <= 1.35):
            continue
        seen_dl.add(dk)
        seen_lot_ids.add(r["lot_id"])
        rec = finalize_record({
            "lot_id": r["lot_id"], "res_id": r["res_id"], "annonce_avis_id": r["annonce_avis_id"],
            "ref_disp": r["ref_disp"], "tp_norm": tp_norm, "secteur": r["secteur"],
            "autorite": (r["autorite"] or "").strip(), "objet": (r["objet"] + " " + r["dl_titre"]).strip(),
            "attributaire_nom": r["attributaire_nom"], "budget_raw": float(r["dl_budget"]),
            "win_raw": float(r["win_raw"]), "single_lot": (r["res_nb_lots"] == 1),
            "nb_lots_avis": int(r["nb_lots_avis"] or 1), "jaccard": jac_o,
            "delai_jours": compute_delai_jours(r["date_parution_iso"], r["date_limite_depot_iso"]),
            "cout_dao": r["cout_dao"], "fin_type": detect_financement_type(r["financement"]),
            "has_agr": bool(r["qualif"] and len(r["qualif"].strip()) > 3 and "null" not in r["qualif"].lower()),
            "nature": detect_nature_objet(r["objet"] + " " + r["dl_titre"]),
            "in_lot1": False, "is_clean_train": True, "source_pool": "detail_lots",
        }, r["dl_caution"], r["borne_inf_basse_fcfa"], r["seuil_tolerance_5pct_fcfa"])
        dl_new.append(rec)

    ext_clean = v1_clean + dl_new

    # Lots non liés avec budget explicite dans resultats (pour enrichir les priors d'entraînement uniquement)
    unl_rows = conn.execute("""
        SELECT
            rl.id AS lot_id, rm.id AS res_id,
            COALESCE(NULLIF(TRIM(rm.reference_dossier),''), rm.id) AS ref_disp,
            COALESCE(rm.secteur_activite, 'Autre') AS secteur,
            COALESCE(rm.autorite_contractante, '') AS autorite,
            COALESCE(rm.objet, '') AS objet, COALESCE(rl.intitule_lot, '') AS intitule_lot,
            COALESCE(rl.budget_lot_max_fcfa, rl.budget_lot_min_fcfa,
                     CASE WHEN (SELECT COUNT(*) FROM resultats_lots rl2 WHERE rl2.resultat_id = rm.id) = 1
                          THEN COALESCE(rm.budget_previsionnel_max_fcfa, rm.budget_previsionnel_min_fcfa)
                     END) AS E,
            COALESCE(rl.montant_attribue_max_fcfa, rl.montant_attribue_min_fcfa) AS win_raw,
            rl.borne_inf_basse_fcfa, rl.seuil_tolerance_5pct_fcfa,
            rl.attributaire_nom, rm.financement,
            (SELECT COUNT(*) FROM resultats_lots rl2 WHERE rl2.resultat_id = rm.id) AS res_nb_lots
        FROM resultats_lots rl
        JOIN resultats_marches rm ON rl.resultat_id = rm.id
        WHERE rm.annonce_avis_id IS NULL
          AND COALESCE(rl.est_infructueux, 0) = 0
          AND COALESCE(rl.montant_attribue_max_fcfa, rl.montant_attribue_min_fcfa, 0) > 0
    """).fetchall()
    unlinked_clean = []
    for r in unl_rows:
        if not r["E"] or r["E"] <= 0:
            continue
        b_ex, _ = detect_htva_exante(r["E"])
        if not (0.30 <= r["win_raw"] / b_ex <= 1.35):
            continue
        rec = finalize_record({
            "lot_id": r["lot_id"], "res_id": r["res_id"], "annonce_avis_id": None,
            "ref_disp": r["ref_disp"], "tp_norm": "DP", "secteur": r["secteur"],
            "autorite": (r["autorite"] or "").strip(), "objet": (r["objet"] + " " + r["intitule_lot"]).strip(),
            "attributaire_nom": r["attributaire_nom"], "budget_raw": float(r["E"]),
            "win_raw": float(r["win_raw"]), "single_lot": (r["res_nb_lots"] == 1),
            "nb_lots_avis": int(r["res_nb_lots"] or 1), "jaccard": 1.0,
            "delai_jours": None, "cout_dao": None, "fin_type": detect_financement_type(r["financement"] or ""),
            "has_agr": False, "nature": detect_nature_objet(r["objet"] + " " + r["intitule_lot"]),
            "in_lot1": False, "is_clean_train": True, "source_pool": "unlinked",
        }, None, r["borne_inf_basse_fcfa"], r["seuil_tolerance_5pct_fcfa"])
        unlinked_clean.append(rec)

    all_train = ext_clean + unlinked_clean
    real_dgcmef = [r for r in all_train if r["real_binf"] is not None]

    return {
        "lot1": lot1_clean,
        "lot2": lot2_100,
        "v1_clean": v1_clean,
        "ext_clean": ext_clean,
        "all_train": all_train,
        "real_dgcmef": real_dgcmef,
        "comp_data": comp_data,
        "sector_cv_rows": sector_cv_rows,
    }


def evaluate_loo_v2(
    sample: list[dict],
    all_train: list[dict],
    comp_model: CompetitionModelV2,
    sector_cv_rows: list[tuple],
    label: str,
) -> dict:
    err_ui_p, err_v2_p, err_v2_w, pct_v2 = [], [], [], []
    in10_ui = in15_ui = in20_ui = 0
    in10_v2 = in15_v2 = in20_v2 = 0
    in_band = cred_ok = 0
    dg_err_ui, dg_err_v2 = [], []
    dg_t5_ui = dg_b_ui = dg_t5_v2 = dg_b_v2 = dg_n = 0
    details = []

    for r in sample:
        rid, aid = r["res_id"], r.get("annonce_avis_id")
        train_loo = [
            t for t in all_train
            if t["res_id"] != rid and (aid is None or t.get("annonce_avis_id") != aid)
        ]
        n_pred, p_low = comp_model.predict(r, exclude_res_id=rid, exclude_avis_id=aid)
        cal = BimodalDGCMEFCalibratorV2(train_loo, sector_cv_rows)
        pred = cal.predict(r, n_pred, p_low, exclude_res_id=rid, exclude_avis_id=aid)

        win = r["win_raw"]
        ui_p = round(0.795 * r["budget_raw"])
        p50 = pred["prix_recommande"]

        e_ui = abs(win - ui_p) / ui_p
        e_v2 = abs(win - p50) / p50
        ew_v2 = abs(win - p50) / win
        err_ui_p.append(e_ui)
        err_v2_p.append(e_v2)
        err_v2_w.append(ew_v2)
        pct_v2.append((win - p50) / p50)

        if e_ui <= 0.10: in10_ui += 1
        if e_ui <= 0.15: in15_ui += 1
        if e_ui <= 0.20: in20_ui += 1
        if e_v2 <= 0.10: in10_v2 += 1
        if e_v2 <= 0.15: in15_v2 += 1
        if e_v2 <= 0.20: in20_v2 += 1
        if pred["pred_p25"] <= win <= pred["pred_p75"]: in_band += 1
        if p50 >= pred["borne_inf_pred"]: cred_ok += 1

        if r.get("real_binf"):
            dg_n += 1
            rb, rt5 = r["real_binf"], r["real_tol5"]
            dg_err_ui.append(abs(ui_p - rb) / rb)
            dg_err_v2.append(abs(pred["borne_inf_pred"] - rb) / rb)
            if ui_p >= rt5: dg_t5_ui += 1
            if ui_p >= rb: dg_b_ui += 1
            if p50 >= rt5: dg_t5_v2 += 1
            if p50 >= rb: dg_b_v2 += 1

        details.append({**r, **pred, "ui_p": ui_p, "e_ui": e_ui, "e_v2": e_v2})

    n = len(sample)
    return {
        "label": label, "n": n,
        "mdape_ui": quantile(err_ui_p, 0.5), "mape_ui": statistics.mean(err_ui_p),
        "mdape_v2": quantile(err_v2_p, 0.5), "mdape_v2_win": quantile(err_v2_w, 0.5),
        "mape_v2": statistics.mean(err_v2_p), "bias_v2": quantile(pct_v2, 0.5),
        "in10_ui": in10_ui / n, "in15_ui": in15_ui / n, "in20_ui": in20_ui / n,
        "in10_v2": in10_v2 / n, "in15_v2": in15_v2 / n, "in20_v2": in20_v2 / n,
        "in10_n": in10_v2, "in15_n": in15_v2, "in20_n": in20_v2,
        "band_cov": in_band / n, "cred_ok": cred_ok / n,
        "dg_n": dg_n,
        "dg_binf_ui": quantile(dg_err_ui, 0.5) if dg_err_ui else None,
        "dg_binf_v2": quantile(dg_err_v2, 0.5) if dg_err_v2 else None,
        "dg_t5_ui": dg_t5_ui / dg_n if dg_n else None,
        "dg_t5_v2": dg_t5_v2 / dg_n if dg_n else None,
        "dg_b_ui": dg_b_ui / dg_n if dg_n else None,
        "dg_b_v2": dg_b_v2 / dg_n if dg_n else None,
        "details": details,
    }


def print_summary(s: dict):
    n = s["n"]
    print(f"\n=== {s['label']} (n={n}) ===")
    print(f"  MdAPE (V1 def) : UI={s['mdape_ui']:.2%} -> V2={s['mdape_v2']:.2%} (vs Win={s['mdape_v2_win']:.2%}, biais={s['bias_v2']:+.2%})")
    print(f"  MAPE           : UI={s['mape_ui']:.2%} -> V2={s['mape_v2']:.2%}")
    print(f"  Précision ±10% : UI={s['in10_ui']:.1%} -> V2={s['in10_v2']:.1%} ({s['in10_n']}/{n})")
    print(f"  Précision ±15% : UI={s['in15_ui']:.1%} -> V2={s['in15_v2']:.1%} ({s['in15_n']}/{n})")
    print(f"  Précision ±20% : UI={s['in20_ui']:.1%} -> V2={s['in20_v2']:.1%} ({s['in20_n']}/{n})")
    print(f"  Couverture [P25–P75] : {s['band_cov']:.1%} | Cohérence prix >= B_inf_pred : {s['cred_ok']:.1%}")
    if s["dg_n"]:
        print(
            f"  DGCMEF réel (n={s['dg_n']}) : MdAPE B_inf UI={s['dg_binf_ui']:.2%} -> V2={s['dg_binf_v2']:.2%} | "
            f"Survie >= Tol5 : UI={s['dg_t5_ui']:.1%} -> V2={s['dg_t5_v2']:.1%} | "
            f"Survie >= B_inf : UI={s['dg_b_ui']:.1%} -> V2={s['dg_b_v2']:.1%}"
        )


def main():
    parser = argparse.ArgumentParser(description="Calibration & backtesting LOO strict du Modèle V2 (DGCMEF + Bimodal)")
    parser.add_argument("--db", type=str, default=str(DB_PATH), help="Chemin SQLite")
    args = parser.parse_args()

    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row

    ds = load_database_for_v2(conn)
    comp_model = CompetitionModelV2(ds["comp_data"])

    print(
        f"Base V2 chargée (100% ex-ante) : {len(ds['ext_clean'])} lots liés propres "
        f"(dont {len(ds['v1_clean'])} base V1 + {len(ds['ext_clean'])-len(ds['v1_clean'])} via detail_lots), "
        f"{len(ds['all_train'])} pool total priors, {len(ds['real_dgcmef'])} lots avec vraie borne DGCMEF, "
        f"{len(ds['comp_data'])} lots concurrence, {len(ds['sector_cv_rows'])} lots dispersion (>=3 offres)."
    )

    for label, sample in [
        ("Lot 1 (échantillon propre, LOO strict)", ds["lot1"]),
        ("Lot 2 (100 nouveaux marchés disjoints, LOO strict)", ds["lot2"]),
        ("Base V1 propre (LOO strict)", ds["v1_clean"]),
        ("Base Étendue + detail_lots (LOO strict)", ds["ext_clean"]),
        ("Benchmark DGCMEF Réel (vraie B_inf/Tol5 publiée, LOO strict)", ds["real_dgcmef"]),
    ]:
        s = evaluate_loo_v2(sample, ds["all_train"], comp_model, ds["sector_cv_rows"], label)
        print_summary(s)


if __name__ == "__main__":
    main()
