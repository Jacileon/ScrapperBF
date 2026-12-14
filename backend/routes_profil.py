#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backend/routes_profil.py
========================
Profil de candidature, scoring « Mes chances », fil personnalisé et
tableau de bord personnel de l'utilisateur.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from backend.db import get_db
from backend.deps import plan_of, require_user, resolve_opaque_str
from backend.plans import FEAT_PREVISIONS, get_quota, has_feature
from backend.scoring import score_marche
from backend.security import encode_opaque_id

router = APIRouter(prefix="/api", tags=["profil"])


# --------------------------------------------------------------------------- #
# Profil de candidature
# --------------------------------------------------------------------------- #
class ProfilIn(BaseModel):
    secteurs: Optional[List[str]] = None
    region: Optional[str] = None
    budget_min: Optional[int] = None
    budget_max: Optional[int] = None
    agrements: Optional[str] = None
    anciennete_annees: Optional[int] = None
    en_groupement: Optional[bool] = None
    marches_soumis: Optional[int] = None
    marches_gagnes: Optional[int] = None


def _ensure_user_details(conn) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS user_details (
            user_id INTEGER PRIMARY KEY,
            nom_entreprise TEXT,
            secteur_principal TEXT,
            secteurs_secondaires TEXT,
            annee_creation INTEGER,
            ville TEXT,
            pays TEXT DEFAULT 'Burkina Faso',
            ifu TEXT,
            rccm TEXT,
            forme_juridique TEXT,
            fonction_poste TEXT,
            maj_le TEXT
        )
    """)
    conn.commit()


def _load_profil(conn, user_id: int) -> Optional[dict]:
    row = conn.execute("SELECT * FROM profils_candidature WHERE user_id = ?", (user_id,)).fetchone()
    if not row:
        return None
    d = dict(row)
    try:
        d["secteurs"] = json.loads(d.get("secteurs") or "[]")
    except Exception:
        d["secteurs"] = []
    d["en_groupement"] = bool(d.get("en_groupement"))
    return d


class IdentiteIn(BaseModel):
    nom_entreprise: Optional[str] = None
    secteur_principal: Optional[str] = None
    secteurs_secondaires: Optional[str] = None
    annee_creation: Optional[int] = None
    ville: Optional[str] = None
    pays: Optional[str] = "Burkina Faso"
    ifu: Optional[str] = None
    rccm: Optional[str] = None
    forme_juridique: Optional[str] = None
    nom_complet: Optional[str] = None
    organisation: Optional[str] = None
    fonction_poste: Optional[str] = None
    telephone: Optional[str] = None


@router.get("/entreprises/search")
def search_entreprises_autocomplete(q: str = ""):
    q = (q or "").strip()
    if len(q) < 2:
        return {"results": []}
    conn = get_db()
    try:
        rows = conn.execute(
            """SELECT nom_canonique, ifu, rccm, telephone, email, ville, secteurs_json, nb_soumissions, nb_gagnes
               FROM entreprises
               WHERE nom_canonique LIKE ? OR ifu LIKE ? OR rccm LIKE ?
               ORDER BY nb_gagnes DESC, nb_soumissions DESC
               LIMIT 12""",
            (f"%{q}%", f"%{q}%", f"%{q}%"),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                secs = json.loads(d.get("secteurs_json") or "[]")
            except Exception:
                secs = []
            nom_up = (d.get("nom_canonique") or "").upper()
            forme = "SARL" if "SARL" in nom_up else ("SUARL" if "SUARL" in nom_up else ("SAS" if " SAS" in nom_up else ("SA" if " SA" in nom_up or nom_up.endswith(" SA") else ("GIE" if "GIE" in nom_up else ""))))
            out.append({
                "nom": d.get("nom_canonique"),
                "ifu": d.get("ifu") or "",
                "rccm": d.get("rccm") or "",
                "telephone": d.get("telephone") or "",
                "ville": d.get("ville") or "",
                "secteurs": secs,
                "forme_juridique": forme,
                "nb_soumissions": d.get("nb_soumissions") or 0,
                "nb_gagnes": d.get("nb_gagnes") or 0,
            })
        return {"results": out}
    finally:
        conn.close()


@router.get("/profil")
def get_profil(user: dict = Depends(require_user)):
    conn = get_db()
    try:
        _ensure_user_details(conn)
        p = _load_profil(conn, user["id"])
        u_row = conn.execute(
            "SELECT id, email, nom, organisation, telephone, plan_id, role, cree_le FROM users WHERE id = ?",
            (user["id"],),
        ).fetchone()
        det_row = conn.execute("SELECT * FROM user_details WHERE user_id = ?", (user["id"],)).fetchone()
        return {
            "profil": p,
            "complet": bool(p and p.get("secteurs")),
            "user": dict(u_row) if u_row else user,
            "details": dict(det_row) if det_row else {},
        }
    finally:
        conn.close()


@router.put("/profil/identite")
def put_identite(body: IdentiteIn, user: dict = Depends(require_user)):
    conn = get_db()
    try:
        _ensure_user_details(conn)
        if body.nom_complet is not None or body.organisation is not None or body.telephone is not None:
            conn.execute(
                """UPDATE users
                   SET nom = COALESCE(?, nom),
                       organisation = COALESCE(?, organisation),
                       telephone = COALESCE(?, telephone)
                   WHERE id = ?""",
                (
                    body.nom_complet.strip() if body.nom_complet else None,
                    body.organisation.strip() if body.organisation is not None else None,
                    body.telephone.strip() if body.telephone is not None else None,
                    user["id"],
                ),
            )
        conn.execute(
            """INSERT INTO user_details
                 (user_id, nom_entreprise, secteur_principal, secteurs_secondaires, annee_creation,
                  ville, pays, ifu, rccm, forme_juridique, fonction_poste, maj_le)
               VALUES (?,?,?,?,?,?,?,?,?,?,?, CURRENT_TIMESTAMP)
               ON CONFLICT(user_id) DO UPDATE SET
                 nom_entreprise=excluded.nom_entreprise,
                 secteur_principal=excluded.secteur_principal,
                 secteurs_secondaires=excluded.secteurs_secondaires,
                 annee_creation=excluded.annee_creation,
                 ville=excluded.ville,
                 pays=excluded.pays,
                 ifu=excluded.ifu,
                 rccm=excluded.rccm,
                 forme_juridique=excluded.forme_juridique,
                 fonction_poste=excluded.fonction_poste,
                 maj_le=CURRENT_TIMESTAMP""",
            (
                user["id"],
                body.nom_entreprise,
                body.secteur_principal,
                body.secteurs_secondaires,
                body.annee_creation,
                body.ville,
                body.pays or "Burkina Faso",
                body.ifu,
                body.rccm,
                body.forme_juridique,
                body.fonction_poste,
            ),
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@router.put("/profil")
def put_profil(body: ProfilIn, user: dict = Depends(require_user)):
    conn = get_db()
    try:
        secteurs_json = json.dumps(body.secteurs or [], ensure_ascii=False)
        conn.execute(
            """INSERT INTO profils_candidature
                 (user_id, secteurs, region, budget_min, budget_max, agrements,
                  anciennete_annees, en_groupement, marches_soumis, marches_gagnes, maj_le)
               VALUES (?,?,?,?,?,?,?,?,?,?, CURRENT_TIMESTAMP)
               ON CONFLICT(user_id) DO UPDATE SET
                 secteurs=excluded.secteurs, region=excluded.region,
                 budget_min=excluded.budget_min, budget_max=excluded.budget_max,
                 agrements=excluded.agrements, anciennete_annees=excluded.anciennete_annees,
                 en_groupement=excluded.en_groupement, marches_soumis=excluded.marches_soumis,
                 marches_gagnes=excluded.marches_gagnes, maj_le=CURRENT_TIMESTAMP""",
            (user["id"], secteurs_json, body.region, body.budget_min, body.budget_max,
             body.agrements, body.anciennete_annees, int(bool(body.en_groupement)),
             body.marches_soumis or 0, body.marches_gagnes or 0),
        )
        conn.commit()
        return {"ok": True, "profil": _load_profil(conn, user["id"])}
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# Scoring « Mes chances » & prévisions mensuelles (3/mois en Gratuit)
# --------------------------------------------------------------------------- #
def _ensure_previsions_table(conn) -> None:
    from backend.db import IS_POSTGRES
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS previsions_mensuelles (
            user_id INTEGER NOT NULL,
            mois TEXT NOT NULL,
            avis_id TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (user_id, mois, avis_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS simulations_mensuelles (
            user_id INTEGER NOT NULL,
            mois TEXT NOT NULL,
            avis_id TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (user_id, mois, avis_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS adequation_mensuelles (
            user_id INTEGER NOT NULL,
            mois TEXT NOT NULL,
            avis_id TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (user_id, mois, avis_id)
        )
        """
    )
    if IS_POSTGRES:
        conn.execute("ALTER TABLE previsions_mensuelles ENABLE ROW LEVEL SECURITY;")
        conn.execute("ALTER TABLE simulations_mensuelles ENABLE ROW LEVEL SECURITY;")
        conn.execute("ALTER TABLE adequation_mensuelles ENABLE ROW LEVEL SECURITY;")


def _load_adequation_context(conn, user: dict) -> dict:
    """Charge alertes Radar, profil entreprise et historique soumissionnaire réel."""
    ctx: dict = {"user_details": None, "alertes": [], "radar_concurrents": [], "entreprise_history": None}
    uid = user["id"]
    try:
        ud_row = conn.execute("SELECT * FROM user_details WHERE user_id = ?", (uid,)).fetchone()
        if ud_row:
            ctx["user_details"] = dict(ud_row)
    except Exception:
        pass
    try:
        al_rows = conn.execute(
            "SELECT secteur, type_marche, region FROM alertes WHERE user_id = ? AND COALESCE(actif, 1) = 1",
            (uid,),
        ).fetchall()
        ctx["alertes"] = [dict(r) for r in al_rows]
    except Exception:
        pass
    try:
        rc_rows = conn.execute(
            "SELECT entreprise_nom FROM radar_concurrents WHERE user_id = ?",
            (uid,),
        ).fetchall()
        ctx["radar_concurrents"] = [str(r[0]) for r in rc_rows if r and r[0]]
    except Exception:
        pass

    ent_name = ""
    if ctx["user_details"] and ctx["user_details"].get("nom_entreprise"):
        ent_name = str(ctx["user_details"]["nom_entreprise"]).strip()
    elif user.get("organisation"):
        ent_name = str(user.get("organisation")).strip()
    if len(ent_name) >= 3:
        try:
            er = conn.execute(
                "SELECT nom_canonique, nb_soumissions, nb_gagnes, montant_total_gagne_fcfa, secteurs_json FROM entreprises WHERE nom_canonique LIKE ? ORDER BY nb_soumissions DESC LIMIT 1",
                (f"%{ent_name}%",),
            ).fetchone()
            if er:
                ed = dict(er)
                canon = ed["nom_canonique"]
                sub_rows = conn.execute(
                    """SELECT m.secteur_activite, m.autorite_contractante,
                              COALESCE(s.montant_corrige_ttc_max, s.montant_lu_ttc_max, s.montant_lu_htva_max) AS mt
                       FROM resultats_soumissionnaires s
                       JOIN resultats_marches m ON m.id = s.resultat_id
                       WHERE s.nom_canonique = ? LIMIT 80""",
                    (canon,),
                ).fetchall()
                mts = [float(sr["mt"]) for sr in sub_rows if sr["mt"] and float(sr["mt"]) > 0]
                ctx["entreprise_history"] = {
                    "nom_entreprise": canon,
                    "nb_soumissions": ed.get("nb_soumissions") or len(sub_rows),
                    "nb_gagnes": ed.get("nb_gagnes") or 0,
                    "ticket_moyen_fcfa": (sum(mts) / len(mts)) if mts else None,
                    "secteurs": sorted({str(sr["secteur_activite"]) for sr in sub_rows if sr["secteur_activite"]}),
                    "autorites": sorted({str(sr["autorite_contractante"]) for sr in sub_rows if sr["autorite_contractante"]}),
                }
        except Exception:
            pass
    return ctx


def _check_adequation_access(conn, user: dict, avis_id: str) -> tuple[bool, int, int, int, str]:
    """Vérifie le quota mensuel de scores d'adéquation précis (3 Gratuit, 15 Pro, illimité Entreprise)."""
    mois = datetime.utcnow().strftime("%Y-%m")
    plan = plan_of(user)
    limit = get_quota(plan, "adequation_par_mois")
    if limit is not None and int(limit) < 0:
        return (True, -1, 0, -1, mois)
    if limit is None:
        limit = 15 if plan == "pro" else 3
    _ensure_previsions_table(conn)
    rows = conn.execute(
        "SELECT avis_id FROM adequation_mensuelles WHERE user_id = ? AND mois = ?",
        (user["id"], mois),
    ).fetchall()
    unlocked = {str(r[0]) for r in rows}
    used = len(unlocked)
    restantes = max(0, int(limit) - used)
    is_unlocked = str(avis_id) in unlocked
    return (is_unlocked, restantes, used, int(limit), mois)


def _check_prevision_access(conn, user: dict, avis_id: str, auto_consume_pro: bool = False) -> tuple[bool, int, int, int, str]:
    mois = datetime.utcnow().strftime("%Y-%m")
    plan = plan_of(user)
    limit = get_quota(plan, "previsions_par_mois")
    if limit is not None and int(limit) < 0:
        return (True, -1, 0, -1, mois)
    if limit is None:
        limit = 15 if has_feature(plan, FEAT_PREVISIONS) else 1
    _ensure_previsions_table(conn)
    rows = conn.execute(
        "SELECT avis_id FROM previsions_mensuelles WHERE user_id = ? AND mois = ?",
        (user["id"], mois),
    ).fetchall()
    unlocked = {str(r[0]) for r in rows}
    used = len(unlocked)
    restantes = max(0, int(limit) - used)
    is_unlocked = str(avis_id) in unlocked
    if not is_unlocked and auto_consume_pro and plan == "pro" and restantes > 0:
        conn.execute(
            "INSERT OR IGNORE INTO previsions_mensuelles (user_id, mois, avis_id, created_at) VALUES (?, ?, ?, ?)",
            (user["id"], mois, str(avis_id), datetime.utcnow().isoformat(timespec="seconds")),
        )
        conn.commit()
        unlocked.add(str(avis_id))
        used = len(unlocked)
        restantes = max(0, int(limit) - used)
        is_unlocked = True
    return (is_unlocked, restantes, used, int(limit), mois)


def _check_and_consume_simulation(conn, user: dict, avis_id: str) -> tuple[int, int]:
    """Vérifie et enregistre l'usage mensuel du simulateur (1 Gratuit, 10 Pro, illimité Entreprise)."""
    mois = datetime.utcnow().strftime("%Y-%m")
    plan = plan_of(user)
    limit = get_quota(plan, "simulations_par_mois")
    if limit is not None and int(limit) < 0:
        return (-1, -1)
    if limit is None:
        limit = 10 if plan == "pro" else 1
    _ensure_previsions_table(conn)
    rows = conn.execute(
        "SELECT avis_id FROM simulations_mensuelles WHERE user_id = ? AND mois = ?",
        (user["id"], mois),
    ).fetchall()
    used_ids = {str(r[0]) for r in rows}
    if str(avis_id) not in used_ids:
        if len(used_ids) >= int(limit):
            raise HTTPException(
                status_code=402,
                detail=f"Quota de simulations mensuel atteint ({int(limit)}/mois en {plan.capitalize()}). Passez à Entreprise pour des simulations illimitées.",
            )
        conn.execute(
            "INSERT OR IGNORE INTO simulations_mensuelles (user_id, mois, avis_id, created_at) VALUES (?, ?, ?, ?)",
            (user["id"], mois, str(avis_id), datetime.utcnow().isoformat(timespec="seconds")),
        )
        conn.commit()
        used_ids.add(str(avis_id))
    return (max(0, int(limit) - len(used_ids)), int(limit))


def _filter_prevision_for_plan(res: dict, plan: str) -> None:
    """En Pro, conserve Prix recommandé & Borne inf., réserve les 3 postures et régime à Entreprise."""
    if plan == "pro" and isinstance(res.get("prevision_prix"), dict):
        res["prevision_prix"]["prix_agressif"] = None
        res["prevision_prix"]["prix_prudent"] = None
        res["prevision_prix"]["regime"] = None


@router.get("/scoring/{avis_ref}")
def get_scoring(avis_ref: str, user: dict = Depends(require_user)):
    avis_id = resolve_opaque_str(avis_ref, "mkt", "Marché introuvable.")
    conn = get_db()
    try:
        avis = conn.execute("SELECT * FROM annonces_avis WHERE id = ?", (avis_id,)).fetchone()
        if not avis:
            raise HTTPException(status_code=404, detail="Marché introuvable.")
        profil = _load_profil(conn, user["id"])
        extra_ctx = _load_adequation_context(conn, user)
        res = score_marche(conn, dict(avis), profil, extra_ctx=extra_ctx)
        plan = plan_of(user)
        authorized, restantes, used, limit, mois = _check_prevision_access(conn, user, avis_id, auto_consume_pro=True)
        res["previsions_autorisees"] = authorized
        res["previsions_restantes"] = restantes
        res["previsions_utilisees"] = used
        res["previsions_quota_mensuel"] = limit
        res["previsions_mois"] = mois
        if not authorized:
            res["zone_prix"] = None
            res["montant_probable"] = None
            res["prevision_prix"] = None
        else:
            _filter_prevision_for_plan(res, plan)

        adq_ok, adq_rest, adq_used, adq_lim, adq_mois = _check_adequation_access(conn, user, avis_id)
        res["adequation_unlocked"] = adq_ok
        res["adequation_restantes"] = adq_rest
        res["adequation_utilisees"] = adq_used
        res["adequation_quota_mensuel"] = adq_lim
        res["adequation_mois"] = adq_mois
        if not adq_ok:
            res["score"] = None
            res["verdict"] = None
            res["verdict_label"] = "Fourchette indicative"
            res["points_forts"] = []
            res["points_vigilance"] = []
        return res
    finally:
        conn.close()


@router.post("/scoring/{avis_ref}/unlock-adequation")
def unlock_scoring_adequation(avis_ref: str, user: dict = Depends(require_user)):
    """Débloque le score d'adéquation précis multi-signaux (3/mois Gratuit, 15/mois Pro, illimité Entreprise)."""
    avis_id = resolve_opaque_str(avis_ref, "mkt", "Marché introuvable.")
    conn = get_db()
    try:
        avis = conn.execute("SELECT * FROM annonces_avis WHERE id = ?", (avis_id,)).fetchone()
        if not avis:
            raise HTTPException(status_code=404, detail="Marché introuvable.")
        adq_ok, adq_rest, adq_used, adq_lim, adq_mois = _check_adequation_access(conn, user, avis_id)
        if not adq_ok:
            if adq_rest <= 0:
                raise HTTPException(
                    status_code=402,
                    detail={
                        "code": "adequation_quota_exceeded",
                        "plan_actuel": plan_of(user),
                        "adequation_restantes": 0,
                        "adequation_quota_mensuel": adq_lim,
                        "adequation_mois": adq_mois,
                        "message": f"Vos {adq_lim} analyses d'adéquation précises du mois sont épuisées. Passez à l'offre supérieure pour continuer.",
                    },
                )
            conn.execute(
                "INSERT OR IGNORE INTO adequation_mensuelles (user_id, mois, avis_id, created_at) VALUES (?, ?, ?, ?)",
                (user["id"], adq_mois, str(avis_id), datetime.utcnow().isoformat(timespec="seconds")),
            )
            conn.commit()
            adq_ok, adq_rest, adq_used, adq_lim, adq_mois = _check_adequation_access(conn, user, avis_id)

        profil = _load_profil(conn, user["id"])
        extra_ctx = _load_adequation_context(conn, user)
        res = score_marche(conn, dict(avis), profil, extra_ctx=extra_ctx)
        plan = plan_of(user)
        authorized, restantes, used, limit, mois = _check_prevision_access(conn, user, avis_id, auto_consume_pro=True)
        res["previsions_autorisees"] = authorized
        res["previsions_restantes"] = restantes
        res["previsions_utilisees"] = used
        res["previsions_quota_mensuel"] = limit
        res["previsions_mois"] = mois
        if not authorized:
            res["zone_prix"] = None
            res["montant_probable"] = None
            res["prevision_prix"] = None
        else:
            _filter_prevision_for_plan(res, plan)
        res["adequation_unlocked"] = True
        res["adequation_restantes"] = adq_rest
        res["adequation_utilisees"] = adq_used
        res["adequation_quota_mensuel"] = adq_lim
        res["adequation_mois"] = adq_mois
        return res
    finally:
        conn.close()


@router.post("/scoring/{avis_ref}/unlock")
def unlock_scoring_previsions(avis_ref: str, user: dict = Depends(require_user)):
    """Consomme 1 des 3 prévisions gratuites du mois pour ce marché (illimité Pro/Entreprise)."""
    avis_id = resolve_opaque_str(avis_ref, "mkt", "Marché introuvable.")
    conn = get_db()
    try:
        avis = conn.execute("SELECT * FROM annonces_avis WHERE id = ?", (avis_id,)).fetchone()
        if not avis:
            raise HTTPException(status_code=404, detail="Marché introuvable.")
        authorized, restantes, used, limit, mois = _check_prevision_access(conn, user, avis_id)
        if not authorized:
            if restantes <= 0:
                raise HTTPException(
                    status_code=402,
                    detail={
                        "code": "previsions_quota_exceeded",
                        "plan_actuel": plan_of(user),
                        "previsions_restantes": 0,
                        "previsions_quota_mensuel": limit,
                        "previsions_mois": mois,
                        "message": f"Vos {limit} prévisions du mois sont épuisées. Passez à l'offre supérieure pour un accès illimité.",
                    },
                )
            conn.execute(
                "INSERT OR IGNORE INTO previsions_mensuelles (user_id, mois, avis_id, created_at) VALUES (?, ?, ?, ?)",
                (user["id"], mois, str(avis_id), datetime.utcnow().isoformat(timespec="seconds")),
            )
            conn.commit()
            authorized, restantes, used, limit, mois = _check_prevision_access(conn, user, avis_id)
        profil = _load_profil(conn, user["id"])
        res = score_marche(conn, dict(avis), profil)
        res["previsions_autorisees"] = authorized
        res["previsions_restantes"] = restantes
        res["previsions_utilisees"] = used
        res["previsions_quota_mensuel"] = limit
        res["previsions_mois"] = mois
        _filter_prevision_for_plan(res, plan_of(user))
        return res
    finally:
        conn.close()


class SimulerOffreIn(BaseModel):
    montant_fcfa: int


@router.post("/scoring/{avis_ref}/simuler")
def simuler_offre_marche(avis_ref: str, body: SimulerOffreIn, user: dict = Depends(require_user)):
    """Évalue une offre financière envisagée par rapport aux seuils DGCMEF et au modèle V2."""
    montant = int(body.montant_fcfa or 0)
    if montant <= 0:
        raise HTTPException(status_code=400, detail="Veuillez saisir un montant valide supérieur à 0 FCFA.")

    avis_id = resolve_opaque_str(avis_ref, "mkt", "Marché introuvable.")
    conn = get_db()
    try:
        avis = conn.execute("SELECT * FROM annonces_avis WHERE id = ?", (avis_id,)).fetchone()
        if not avis:
            raise HTTPException(status_code=404, detail="Marché introuvable.")

        authorized, _, _, _, _ = _check_prevision_access(conn, user, avis_id, auto_consume_pro=True)
        if not authorized:
            raise HTTPException(
                status_code=402,
                detail="Quota mensuel atteint pour les prévisions/simulations. Passez à Entreprise pour un accès illimité.",
            )
        sim_restantes, sim_quota = _check_and_consume_simulation(conn, user, avis_id)

        profil = _load_profil(conn, user["id"])
        res = score_marche(conn, dict(avis), profil)
        prev = res.get("prevision_prix")
        if not prev or not prev.get("borne_inf_pred"):
            raise HTTPException(
                status_code=400,
                detail="Budget prévisionnel absent sur cet avis : impossible de simuler les bornes DGCMEF.",
            )

        tol5 = float(prev["tol5_pred"])
        binf = float(prev["borne_inf_pred"])
        p_agr = float(prev.get("prix_agressif") or binf)
        p_rec = float(prev["prix_recommande"])
        p_pru = float(prev.get("prix_prudent") or p_rec * 1.05)
        bsup = float(prev.get("borne_sup_pred") or p_rec * 1.25)

        ecart_pct = round((montant - p_rec) / p_rec * 100.0, 2)
        ecart_binf_pct = round((montant - binf) / binf * 100.0, 2)

        # Position relative sur l'échelle [0.85 * tol5 .. 1.10 * bsup] -> 0..100
        low_anchor = tol5 * 0.88
        high_anchor = bsup * 1.08
        pos_pct = round(max(2.0, min(98.0, (montant - low_anchor) / max(1.0, high_anchor - low_anchor) * 100.0)), 1)

        if montant < tol5:
            statut = "danger_oab"
            label = "Risque élevé de rejet (Offre Anormalement Basse)"
            couleur = "#dc2626"
            conseil = f"Votre offre est à {abs(round((montant - tol5) / tol5 * 100.0, 1))}% sous le seuil de tolérance 5 % ({int(round(tol5)):,} FCFA). Remontez au moins vers la borne inférieure ({int(round(binf)):,} FCFA).".replace(",", " ")
        elif montant < binf:
            statut = "zone_risque"
            label = "Zone de tolérance critique (entre Tolérance 5% et Borne inf.)"
            couleur = "#d97706"
            conseil = "Votre offre passe de justesse le seuil de tolérance 5 % estimé, mais reste exposée si la moyenne des concurrents monte légèrement. Prévoyez un justificatif solide ou remontez légèrement."
        elif montant <= p_pru:
            statut = "zone_gagnante"
            label = "Zone gagnante optimale (Confortable & Compétitif)"
            couleur = "#059669"
            conseil = f"Excellent positionnement : au-dessus de la borne inférieure ({int(round(binf)):,} FCFA) et aligné sur le cœur compétitif ({prev.get('regime', 'DGCMEF')}).".replace(",", " ")
        elif montant <= bsup:
            statut = "cher"
            label = "Position prudente / marge élevée (moins compétitif)"
            couleur = "#0284c7"
            conseil = "Votre offre reste dans les bornes réglementaires, mais risque d'être battue si plusieurs concurrents se positionnent près du prix recommandé."
        else:
            statut = "anormalement_elevee"
            label = "Au-dessus de la borne supérieure estimée"
            couleur = "#dc2626"
            conseil = f"Votre offre dépasse la borne supérieure estimée ({int(round(bsup)):,} FCFA) et risque d'être écartée ou dépassée par l'enveloppe budgétaire.".replace(",", " ")

        return {
            "ok": True,
            "montant_simule": montant,
            "statut": statut,
            "label": label,
            "couleur": couleur,
            "conseil": conseil,
            "ecart_recommande_pct": ecart_pct,
            "ecart_binf_pct": ecart_binf_pct,
            "position_pct": pos_pct,
            "simulations_restantes": sim_restantes,
            "simulations_quota_mensuel": sim_quota,
            "seuils": {
                "tol5_pred": int(round(tol5)),
                "borne_inf_pred": int(round(binf)),
                "prix_agressif": int(round(p_agr)),
                "prix_recommande": int(round(p_rec)),
                "prix_prudent": int(round(p_pru)),
                "borne_sup_pred": int(round(bsup)),
                "regime": prev.get("regime"),
                "confiance": prev.get("confiance"),
                "concurrents_attendus": res.get("concurrents_attendus"),
            },
        }
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# Fil personnalisé « fait pour moi »
# --------------------------------------------------------------------------- #
def _days_left(date_limite: Optional[str]) -> Optional[int]:
    if not date_limite:
        return None
    try:
        import re
        s = date_limite.strip()
        m = re.search(r'(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})', s)
        if m:
            d = datetime(int(m.group(3)), int(m.group(2)), int(m.group(1))).date()
            return (d - datetime.now().date()).days
        m_iso = re.search(r'(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})', s)
        if m_iso:
            d = datetime(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))).date()
            return (d - datetime.now().date()).days
    except Exception:
        pass
    return None


@router.get("/moi/fil")
def fil_personnalise(user: dict = Depends(require_user)):
    conn = get_db()
    try:
        profil = _load_profil(conn, user["id"])
        if not profil or not profil.get("secteurs"):
            return {"profil_requis": True, "results": []}
        secteurs = profil["secteurs"]
        placeholders = ",".join("?" * len(secteurs))
        params = list(secteurs)
        budget_sql = ""
        if profil.get("budget_min"):
            budget_sql += " AND budget_previsionnel_fcfa >= ?"; params.append(profil["budget_min"])
        if profil.get("budget_max"):
            budget_sql += " AND budget_previsionnel_fcfa <= ?"; params.append(profil["budget_max"])
        rows = conn.execute(
            f"""SELECT id, objet_marche AS objet, autorite_contractante AS autorite,
                       secteur_activite AS secteur, type_procedure AS type,
                       date_limite_depot AS date_limite, budget_previsionnel_fcfa AS budget
                FROM annonces_avis
                WHERE secteur_activite IN ({placeholders}) {budget_sql}
                ORDER BY id DESC LIMIT 400""",
            params,
        ).fetchall()
        # Garder les marchés dont la date limite est future (ou inconnue), trier par urgence
        out = []
        for r in rows:
            d = dict(r)
            d["tok"] = encode_opaque_id("mkt", d["id"])
            dl = _days_left(d["date_limite"])
            d["jours_restants"] = dl
            if dl is None or dl >= 0:
                out.append(d)
        out.sort(key=lambda x: (x["jours_restants"] is None, x["jours_restants"] if x["jours_restants"] is not None else 9999))
        return {"profil_requis": False, "total": len(out), "results": out[:40]}
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# Tableau de bord personnel
# --------------------------------------------------------------------------- #
@router.get("/moi/stats")
def mes_stats(user: dict = Depends(require_user)):
    conn = get_db()
    uid = user["id"]
    try:
        suivis = conn.execute("SELECT COUNT(*) FROM suivis WHERE user_id=?", (uid,)).fetchone()[0]
        radar = conn.execute("SELECT COUNT(*) FROM radar_concurrents WHERE user_id=?", (uid,)).fetchone()[0]
        non_lus = conn.execute("SELECT COUNT(*) FROM notifications WHERE user_id=? AND lu=0", (uid,)).fetchone()[0]
        dstats = {r["statut"]: r["n"] for r in conn.execute(
            "SELECT statut, COUNT(*) AS n FROM dossiers WHERE user_id=? GROUP BY statut", (uid,)
        ).fetchall()}
        deposes = (dstats.get("depose", 0) + dstats.get("gagne", 0) + dstats.get("perdu", 0))
        gagnes = dstats.get("gagne", 0)
        en_cours = dstats.get("a_preparer", 0) + dstats.get("en_cours", 0) + dstats.get("pret", 0)
        taux = round(100.0 * gagnes / deposes) if deposes else None

        # Prochaines échéances parmi les marchés suivis
        suivis_rows = conn.execute(
            """SELECT a.id, a.objet_marche AS objet, a.autorite_contractante AS autorite,
                      a.date_limite_depot AS date_limite
               FROM suivis s
               JOIN annonces_avis a ON a.id = s.avis_id
               WHERE s.user_id = ?
               ORDER BY s.cree_le DESC LIMIT 50""",
            (uid,),
        ).fetchall()
        echeances = []
        for sr in suivis_rows:
            sd = dict(sr)
            raw_id = sd.pop("id", None)
            sd["tok"] = encode_opaque_id("mkt", raw_id) if raw_id else None
            dl = _days_left(sd.get("date_limite"))
            if dl is not None and dl >= 0:
                sd["jours_restants"] = dl
                echeances.append(sd)
        echeances.sort(key=lambda x: x["jours_restants"])

        return {
            "suivis": suivis,
            "radar": radar,
            "notifications_non_lues": non_lus,
            "dossiers": dstats,
            "dossiers_en_cours": en_cours,
            "soumissions": deposes,
            "gagnes": gagnes,
            "taux_reussite": taux,
            "prochaines_echeances": echeances[:4],
        }
    finally:
        conn.close()
