#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backend/routes_coffre.py — Coffre documentaire (profil « coffre »).
Upload en base64 (aucune dépendance multipart), stockage sur disque,
liste, téléchargement, suppression. Réservé aux membres connectés.
"""

from __future__ import annotations

import base64
import re
import uuid
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from backend.db import get_db
from backend.deps import require_user, resolve_opaque_user_int
from backend.security import encode_opaque_id

router = APIRouter(prefix="/api/coffre", tags=["coffre"])

STORE = Path("data/coffre")
MAX_BYTES = 5 * 1024 * 1024  # 5 Mo


class DocIn(BaseModel):
    nom: str
    type: Optional[str] = None
    contenu_base64: str
    date_expiration: Optional[str] = None


def _ensure_coffre_exp_col(conn) -> None:
    try:
        conn.execute("ALTER TABLE coffre_documents ADD COLUMN date_expiration TEXT")
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", (name or "doc"))[:80]


@router.get("")
def liste(user: dict = Depends(require_user)):
    conn = get_db()
    try:
        _ensure_coffre_exp_col(conn)
        rows = conn.execute(
            "SELECT id, nom, type, taille, date_expiration, cree_le FROM coffre_documents WHERE user_id = ? ORDER BY cree_le DESC",
            (user["id"],),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["tok"] = encode_opaque_id("doc", d["id"], owner_id=user["id"])
            out.append(d)
        return {"results": out, "total": len(out)}
    finally:
        conn.close()


@router.post("")
def ajouter(body: DocIn, user: dict = Depends(require_user)):
    raw = body.contenu_base64 or ""
    if "," in raw and raw.strip().startswith("data:"):
        raw = raw.split(",", 1)[1]  # enlève le préfixe data:...;base64,
    try:
        data = base64.b64decode(raw, validate=False)
    except Exception:
        raise HTTPException(status_code=400, detail="Contenu base64 invalide.")
    if not data:
        raise HTTPException(status_code=400, detail="Fichier vide.")
    if len(data) > MAX_BYTES:
        raise HTTPException(status_code=413, detail="Fichier trop volumineux (max 5 Mo).")

    STORE.mkdir(parents=True, exist_ok=True)
    fname = f"{user['id']}_{uuid.uuid4().hex}_{_safe(body.nom)}"
    path = STORE / fname
    path.write_bytes(data)

    conn = get_db()
    try:
        _ensure_coffre_exp_col(conn)
        cur = conn.execute(
            "INSERT INTO coffre_documents (user_id, nom, type, taille, chemin, date_expiration) VALUES (?,?,?,?,?,?) RETURNING id",
            (user["id"], body.nom[:120], body.type, len(data), str(path), (body.date_expiration or "").strip()[:10] or None),
        )
        new_id = cur.fetchone()[0]
        conn.commit()
        return {"ok": True, "tok": encode_opaque_id("doc", new_id, owner_id=user["id"]), "taille": len(data)}
    finally:
        conn.close()


@router.get("/{doc_ref}/download")
def telecharger(doc_ref: str, user: dict = Depends(require_user)):
    doc_id = resolve_opaque_user_int(doc_ref, "doc", user["id"], "Document introuvable.")
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT nom, type, chemin FROM coffre_documents WHERE id = ? AND user_id = ?",
            (doc_id, user["id"]),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Document introuvable.")
    p = Path(row["chemin"])
    if not p.exists():
        raise HTTPException(status_code=410, detail="Fichier absent du stockage.")
    return Response(content=p.read_bytes(), media_type=row["type"] or "application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{_safe(row["nom"])}"'})


@router.delete("/{doc_ref}")
def supprimer(doc_ref: str, user: dict = Depends(require_user)):
    doc_id = resolve_opaque_user_int(doc_ref, "doc", user["id"], "Document introuvable.")
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT chemin FROM coffre_documents WHERE id = ? AND user_id = ?", (doc_id, user["id"])
        ).fetchone()
        if row:
            try:
                Path(row["chemin"]).unlink(missing_ok=True)
            except Exception:
                pass
            conn.execute("DELETE FROM coffre_documents WHERE id = ? AND user_id = ?", (doc_id, user["id"]))
            conn.commit()
        return {"ok": True}
    finally:
        conn.close()
