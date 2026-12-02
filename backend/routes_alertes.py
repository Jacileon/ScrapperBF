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
from backend.deps import require_user, resolve_opaque_user_int
from backend.security import encode_opaque_id

router = APIRouter(prefix="/api/alertes", tags=["alertes"])

_CANAUX = {"email", "whatsapp"}


class AlerteIn(BaseModel):
    secteur: Optional[str] = None
    type_marche: Optional[str] = None
    region: Optional[str] = None
    canal: str = "email"
    cible: str


@router.post("")
def creer_alerte(body: AlerteIn, user: dict = Depends(require_user)):
    canal = body.canal if body.canal in _CANAUX else "email"
    cible = (body.cible or "").strip()
    if len(cible) < 4:
        raise HTTPException(status_code=400, detail="Email ou numéro requis.")
    conn = get_db()
    try:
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
def mes_alertes(user: dict = Depends(require_user)):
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
def supprimer_alerte(alerte_ref: str, user: dict = Depends(require_user)):
    alerte_id = resolve_opaque_user_int(alerte_ref, "al", user["id"], "Alerte introuvable.")
    conn = get_db()
    try:
        conn.execute("DELETE FROM alertes WHERE id = ? AND user_id = ?", (alerte_id, user["id"]))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()
