#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backend/routes_alertes.py — Souscription d'alertes (tunnel d'acquisition).
La création est ouverte (sans compte) pour servir de porte d'entrée ; la
gestion (liste, suppression) exige un compte.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.db import get_db
from backend.deps import plan_of, require_feature, require_user, resolve_opaque_user_int
from backend.plans import FEAT_ALERTE_WHATSAPP, get_quota, has_feature
from backend.security import encode_opaque_id

router = APIRouter(prefix="/api/alertes", tags=["alertes"])

# Canaux disponibles. Le SMS d'urgence n'est pas proposé (désactivé pour toutes les offres).
# L'email de synthèse est ouvert à toute offre disposant des alertes ; le WhatsApp direct
# est réservé aux offres Pro/Entreprise (feature alerte_whatsapp).
_CANAUX = {"email", "whatsapp"}


class AlerteIn(BaseModel):
    secteur: Optional[str] = None
    type_marche: Optional[str] = None
    region: Optional[str] = None
    canal: str = "email"
    cible: str


@router.post("")
def creer_alerte(body: AlerteIn, user: dict = Depends(require_feature("alertes"))):
    raw_canal = (body.canal or "email").strip().lower()
    # SMS d'urgence : non disponible (aucune offre).
    if raw_canal == "sms":
        raise HTTPException(
            status_code=402,
            detail={"code": "canal_indisponible", "canal": "sms",
                    "message": "Les alertes SMS d'urgence ne sont pas disponibles."},
        )
    canal = raw_canal if raw_canal in _CANAUX else "email"
    # WhatsApp direct : réservé aux offres Pro/Entreprise.
    if canal == "whatsapp" and not has_feature(plan_of(user), FEAT_ALERTE_WHATSAPP):
        raise HTTPException(
            status_code=402,
            detail={"code": "upgrade_required", "feature": FEAT_ALERTE_WHATSAPP,
                    "plan_actuel": plan_of(user),
                    "message": "Le canal WhatsApp direct nécessite l'offre Pro ou Entreprise."},
        )
    cible = (body.cible or "").strip()
    if len(cible) < 4:
        raise HTTPException(status_code=400, detail="Email ou numéro requis.")
    conn = get_db()
    try:
        max_kw = get_quota(plan_of(user), "radar_mots_cles_max")
        if max_kw is not None and max_kw >= 0:
            cur_kw = conn.execute("SELECT COUNT(*) FROM alertes WHERE user_id = ? AND actif = 1", (user["id"],)).fetchone()[0]
            if cur_kw >= int(max_kw):
                raise HTTPException(
                    status_code=402,
                    detail={
                        "code": "radar_mots_cles_quota_exceeded",
                        "plan_actuel": plan_of(user),
                        "limite": int(max_kw),
                        "message": f"Limite atteinte ({int(max_kw)} alertes / mots-clés actives en {plan_of(user).capitalize()}). Passez à Entreprise pour un suivi illimité.",
                    },
                )
        cur = conn.execute(
            """INSERT INTO alertes (user_id, secteur, type_marche, region, canal, cible)
               VALUES (?, ?, ?, ?, ?, ?) RETURNING id""",
            (user["id"], body.secteur, body.type_marche, body.region, canal, cible),
        )
        new_id = cur.fetchone()[0]
        conn.commit()
        return {"ok": True, "tok": encode_opaque_id("al", new_id, owner_id=user["id"]), "message": "Alerte créée. Vous recevrez les marchés correspondants."}
    finally:
        conn.close()


@router.get("")
def mes_alertes(user: dict = Depends(require_feature("alertes"))):
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT id, secteur, type_marche, region, canal, cible, actif, cree_le "
            "FROM alertes WHERE user_id = ? ORDER BY cree_le DESC",
            (user["id"],),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["tok"] = encode_opaque_id("al", d["id"], owner_id=user["id"])
            out.append(d)
        return {"results": out, "total": len(out)}
    finally:
        conn.close()


@router.delete("/{alerte_ref}")
def supprimer_alerte(alerte_ref: str, user: dict = Depends(require_feature("alertes"))):
    alerte_id = resolve_opaque_user_int(alerte_ref, "al", user["id"], "Alerte introuvable.")
    conn = get_db()
    try:
        conn.execute("DELETE FROM alertes WHERE id = ? AND user_id = ?", (alerte_id, user["id"]))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()
