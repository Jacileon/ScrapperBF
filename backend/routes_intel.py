#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backend/routes_intel.py — Intelligence de marché (autorité, prix, tendances, prédictif).
Routes ouvertes en lecture (vitrine) ; le détail fin pourra être gated plus tard.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from backend import intelligence
from backend.db import get_db
from backend.deps import require_user, resolve_opaque_str

router = APIRouter(prefix="/api/intel", tags=["intelligence"])


@router.get("/autorite")
def get_autorite(
    t: str = Query(..., min_length=4),
    user: dict = Depends(require_user),
):
    nom = resolve_opaque_str(t, "aut", "Autorité inconnue.")
    conn = get_db()
    try:
        data = intelligence.autorite_intel(conn, nom)
        if not data["marches_publies"] and not data["lots_attribues"]:
            raise HTTPException(status_code=404, detail="Autorité inconnue.")
        return data
    finally:
        conn.close()


@router.get("/prix")
def get_prix(
    secteur: str = Query(..., min_length=2),
    type_marche: Optional[str] = Query(None),
    user: dict = Depends(require_user),
):
    conn = get_db()
    try:
        return intelligence.prix_intel(conn, secteur, type_marche)
    finally:
        conn.close()


@router.get("/tendances")
def get_tendances(user: dict = Depends(require_user)):
    conn = get_db()
    try:
        return intelligence.tendances(conn)
    finally:
        conn.close()


@router.get("/predictions")
def get_predictions(
    limit: int = Query(30, ge=1, le=100),
    user: dict = Depends(require_user),
):
    conn = get_db()
    try:
        return intelligence.predictions(conn, limit)
    finally:
        conn.close()
