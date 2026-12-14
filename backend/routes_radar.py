#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backend/routes_radar.py — Radar concurrent : surveiller des entreprises
et être alerté quand elles remportent un marché (notifications type 'radar').
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import Optional

from backend.db import get_db
from backend.deps import plan_of, require_user, resolve_opaque_str
from backend.plans import get_quota
from backend.security import encode_opaque_id

router = APIRouter(prefix="/api/radar", tags=["radar"])


class RadarIn(BaseModel):
    entreprise_nom: Optional[str] = None
    tok: Optional[str] = None


@router.get("")
def list_radar(user: dict = Depends(require_user)):
    conn = get_db()
    try:
        noms = [r["entreprise_nom"] for r in conn.execute(
            "SELECT entreprise_nom FROM radar_concurrents WHERE user_id = ? ORDER BY cree_le DESC",
            (user["id"],),
        ).fetchall()]
        out = []
        for nom in noms:
            stats = conn.execute(
                """SELECT COUNT(*) AS wins,
                          COALESCE(SUM(CASE WHEN est_attributaire=1 THEN 1 ELSE 0 END),0) AS gagnes
                   FROM resultats_soumissionnaires WHERE nom_canonique = ?""",
                (nom,),
            ).fetchone()
            last = conn.execute(
                """SELECT m.objet, m.date_parution AS date, m.annonce_avis_id AS avis_id
                   FROM resultats_soumissionnaires s
                   JOIN resultats_marches m ON m.id = s.resultat_id
                   WHERE s.nom_canonique = ? AND s.est_attributaire = 1
                   ORDER BY m.date_extraction DESC LIMIT 1""",
                (nom,),
            ).fetchone()
            last_dict = dict(last) if last else None
            if last_dict and last_dict.get("avis_id"):
                last_dict["avis_tok"] = encode_opaque_id("mkt", last_dict["avis_id"])
            out.append({
                "tok": encode_opaque_id("ent", nom),
                "entreprise_nom": nom,
                "soumissions": stats["wins"] or 0,
                "marches_gagnes": stats["gagnes"] or 0,
                "dernier_gain": last_dict,
            })
        return {
            "results": out,
            "total": len(out),
            "quotas": {
                "concurrents_max": get_quota(plan_of(user), "radar_concurrents_max"),
                "opportunites_max": get_quota(plan_of(user), "radar_opportunites_max"),
                "mots_cles_max": get_quota(plan_of(user), "radar_mots_cles_max"),
            },
        }
    finally:
        conn.close()


@router.get("/opportunites")
def radar_opportunites(user: dict = Depends(require_user)):
    """Opportunités récentes correspondant aux alertes/secteurs de l'utilisateur, plafonnées selon l'offre."""
    max_opp = get_quota(plan_of(user), "radar_opportunites_max")
    if max_opp is not None and int(max_opp) == 0:
        raise HTTPException(
            status_code=402,
            detail={
                "code": "upgrade_required",
                "feature": "radar_opportunites",
                "plan_actuel": plan_of(user),
                "message": "La détection d'opportunités Radar nécessite l'offre Pro (10) ou Entreprise (illimité).",
            },
        )
    limit_sql = 50 if (max_opp is None or int(max_opp) < 0) else int(max_opp)
    conn = get_db()
    try:
        rows = conn.execute(
            """SELECT id, objet_marche, autorite_contractante, secteur_activite,
                      budget_previsionnel_fcfa, date_limite_depot, date_parution_iso
               FROM annonces_avis
               ORDER BY COALESCE(date_parution_iso, substr(date_extraction, 1, 10)) DESC, id DESC
               LIMIT ?""",
            (limit_sql,),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["tok"] = encode_opaque_id("mkt", d.pop("id"))
            out.append(d)
        return {"results": out, "total": len(out), "opportunites_max": max_opp}
    finally:
        conn.close()


@router.get("/ids")
def radar_ids(user: dict = Depends(require_user)):
    conn = get_db()
    try:
        return [r[0] for r in conn.execute(
            "SELECT entreprise_nom FROM radar_concurrents WHERE user_id = ?", (user["id"],)
        ).fetchall()]
    finally:
        conn.close()


@router.post("")
def add_radar(body: RadarIn, user: dict = Depends(require_user)):
    nom = resolve_opaque_str(body.tok, "ent", "Entreprise introuvable.") if body.tok else (body.entreprise_nom or "").strip()
    if len(nom) < 2:
        raise HTTPException(status_code=400, detail="Nom d'entreprise invalide.")
    conn = get_db()
    try:
        exists = conn.execute(
            "SELECT 1 FROM resultats_soumissionnaires WHERE nom_canonique = ? LIMIT 1", (nom,)
        ).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail="Entreprise introuvable dans l'historique.")

        # Limite de concurrents surveillés selon l'offre (gratuit=1, pro=5, entreprise=illimité).
        # L'ajout d'une entreprise déjà suivie reste idempotent et ne consomme pas de quota.
        limit = get_quota(plan_of(user), "radar_concurrents_max")
        if limit >= 0:
            already = conn.execute(
                "SELECT 1 FROM radar_concurrents WHERE user_id = ? AND entreprise_nom = ?",
                (user["id"], nom),
            ).fetchone()
            if not already:
                used = conn.execute(
                    "SELECT COUNT(*) AS n FROM radar_concurrents WHERE user_id = ?",
                    (user["id"],),
                ).fetchone()["n"]
                if used >= limit:
                    raise HTTPException(
                        status_code=402,
                        detail={
                            "code": "quota_depasse",
                            "quota": "radar_concurrents_max",
                            "limite": limit,
                            "plan_actuel": plan_of(user),
                            "message": f"Votre offre permet de surveiller {limit} concurrent(s). Passez à une offre supérieure pour en suivre davantage.",
                        },
                    )
        conn.execute(
            "INSERT OR IGNORE INTO radar_concurrents (user_id, entreprise_nom) VALUES (?, ?)",
            (user["id"], nom),
        )
        conn.commit()
        return {"ok": True, "tok": encode_opaque_id("ent", nom), "entreprise_nom": nom}
    finally:
        conn.close()


@router.delete("/{ent_ref}")
def remove_radar(ent_ref: str, user: dict = Depends(require_user)):
    nom = resolve_opaque_str(ent_ref, "ent", "Entreprise introuvable sur votre radar.")
    conn = get_db()
    try:
        conn.execute(
            "DELETE FROM radar_concurrents WHERE user_id = ? AND entreprise_nom = ?",
            (user["id"], nom),
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()
