#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backend/routes_auth.py
======================
Inscription, connexion, déconnexion, profil (/api/auth/*).
Session via cookie httpOnly signé (voir security.create_token).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
import urllib.error
import urllib.request
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, field_validator

from backend.config import (ADMIN_EMAILS, COOKIE_SAMESITE, COOKIE_SECURE,
                            JWT_TTL_SECONDS, SESSION_COOKIE, SUPABASE_ANON_KEY,
                            SUPABASE_JWT_SECRET, SUPABASE_URL)
from backend.db import IS_POSTGRES, get_db
from backend.deps import require_user
from backend.plans import get_plan, get_quota
from backend.security import create_token, hash_password, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# --------------------------------------------------------------------------- #
# Schémas
# --------------------------------------------------------------------------- #
class RegisterIn(BaseModel):
    email: str
    password: str
    nom: str | None = None
    organisation: str | None = None
    telephone: str | None = None

    @field_validator("email")
    @classmethod
    def _email_ok(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if not EMAIL_RE.match(v):
            raise ValueError("Adresse email invalide.")
        return v

    @field_validator("password")
    @classmethod
    def _pwd_ok(cls, v: str) -> str:
        if not v or len(v) < 8:
            raise ValueError("Le mot de passe doit contenir au moins 8 caractères.")
        return v


class LoginIn(BaseModel):
    email: str
    password: str


class ForgotIn(BaseModel):
    email: str


class SupabaseAuthIn(BaseModel):
    access_token: str
    organisation: str | None = None
    telephone: str | None = None
    nom: str | None = None


def _ensure_supabase_cols(conn) -> None:
    if IS_POSTGRES:
        return
    for col in ("supabase_uid TEXT", "avatar_url TEXT"):
        try:
            conn.execute(f"ALTER TABLE users ADD COLUMN {col}")
            conn.commit()
        except Exception:
            pass


def _verify_supabase_token(access_token: str) -> dict:
    """Vérifie un access_token Supabase OAuth (API Supabase /auth/v1/user ou JWT HS256)."""
    tok = (access_token or "").strip()
    if not tok or "." not in tok:
        raise HTTPException(status_code=401, detail="Jeton Supabase manquant ou invalide.")

    if SUPABASE_URL and SUPABASE_ANON_KEY:
        req = urllib.request.Request(
            f"{SUPABASE_URL}/auth/v1/user",
            headers={
                "apikey": SUPABASE_ANON_KEY,
                "Authorization": f"Bearer {tok}",
                "Accept": "application/json",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if data and data.get("email"):
                return data
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise HTTPException(status_code=401, detail="Session Google/Supabase expirée ou invalide.")
        except Exception:
            if not SUPABASE_JWT_SECRET:
                raise HTTPException(status_code=503, detail="Impossible de joindre Supabase Auth.")

    if SUPABASE_JWT_SECRET:
        try:
            h_b64, p_b64, s_b64 = tok.split(".")
            sig_input = f"{h_b64}.{p_b64}".encode("utf-8")
            expected = hmac.new(SUPABASE_JWT_SECRET.encode("utf-8"), sig_input, hashlib.sha256).digest()
            got = base64.urlsafe_b64decode(s_b64 + "=" * (-len(s_b64) % 4))
            if not hmac.compare_digest(expected, got):
                raise ValueError("bad sig")
            payload = json.loads(base64.urlsafe_b64decode(p_b64 + "=" * (-len(p_b64) % 4)))
            if int(payload.get("exp", 0)) < int(time.time()):
                raise ValueError("expired")
            return {
                "id": payload.get("sub"),
                "email": payload.get("email"),
                "user_metadata": payload.get("user_metadata") or {},
            }
        except Exception:
            raise HTTPException(status_code=401, detail="Jeton Supabase invalide ou expiré.")

    raise HTTPException(
        status_code=503,
        detail="Authentification Supabase non configurée côté serveur (SUPABASE_ANON_KEY manquant).",
    )


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        max_age=JWT_TTL_SECONDS,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite=COOKIE_SAMESITE,
        path="/",
    )


def _public_user(row: sqlite3.Row | dict) -> dict:
    u = dict(row)
    u.pop("password_hash", None)
    u.pop("id", None)
    plan = get_plan(u.get("plan_id"))
    u["plan"] = {
        "id": plan["id"],
        "nom": plan["nom"],
        "features": plan["features"],
        "quotas": plan["quotas"],
    }
    return u


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #
@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(body: RegisterIn, response: Response):
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Inscription par email désactivée. Veuillez utiliser Google.",
    )
    conn = get_db()
    try:
        exists = conn.execute(
            "SELECT 1 FROM users WHERE email = ?", (body.email,)
        ).fetchone()
        if exists:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Un compte existe déjà avec cet email.",
            )
        cur = conn.execute(
            """INSERT INTO users (email, password_hash, nom, organisation, telephone, plan_id, role)
               VALUES (?, ?, ?, ?, ?, 'gratuit', 'user') RETURNING id""",
            (body.email, hash_password(body.password), body.nom,
             body.organisation, body.telephone),
        )
        user_id = cur.fetchone()[0]
        conn.commit()
        # abonnement gratuit par défaut
        conn.execute(
            "INSERT INTO subscriptions (user_id, plan_id, statut, cycle) "
            "VALUES (?, 'gratuit', 'active', 'mensuel')",
            (user_id,),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    finally:
        conn.close()

    token = create_token(user_id, body.email)
    _set_session_cookie(response, token)
    return {"user": _public_user(row), "is_new_user": True}


@router.get("/config")
def auth_config():
    """Configuration publique Auth (Google OAuth via Supabase) exposée au front."""
    enabled = bool(SUPABASE_URL and SUPABASE_ANON_KEY)
    return {
        "supabase_enabled": enabled,
        "google_enabled": enabled,
        "supabase_url": SUPABASE_URL if enabled else "",
        "supabase_anon_key": SUPABASE_ANON_KEY if enabled else "",
    }


@router.post("/supabase")
def auth_supabase(body: SupabaseAuthIn, response: Response):
    """Échange une session Google/Supabase valide contre une session httpOnly Veille BF."""
    sb_user = _verify_supabase_token(body.access_token)
    email = (sb_user.get("email") or "").strip().lower()
    if not email or not EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="Email Google/Supabase introuvable.")

    sb_uid = str(sb_user.get("id") or "").strip() or None
    meta = sb_user.get("user_metadata") or {}
    nom = (
        (body.nom or "").strip()
        or (meta.get("full_name") or meta.get("name") or "").strip()
        or email.split("@")[0]
    )
    avatar_url = (meta.get("avatar_url") or meta.get("picture") or "").strip() or None

    conn = get_db()
    is_new_user = False
    try:
        _ensure_supabase_cols(conn)
        row = None
        if sb_uid:
            row = conn.execute("SELECT * FROM users WHERE supabase_uid = ?", (sb_uid,)).fetchone()
        if not row:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()

        if row:
            user_id = int(row["id"])
            conn.execute(
                """UPDATE users
                   SET supabase_uid = COALESCE(supabase_uid, ?),
                       avatar_url = COALESCE(?, avatar_url),
                       nom = COALESCE(NULLIF(nom, ''), ?),
                       email_verifie = 1
                   WHERE id = ?""",
                (sb_uid, avatar_url, nom, user_id),
            )
            conn.commit()
        else:
            is_new_user = True
            random_pwd = hash_password(secrets.token_urlsafe(24))
            cur = conn.execute(
                """INSERT INTO users
                   (email, password_hash, nom, organisation, telephone, plan_id, role, email_verifie, supabase_uid, avatar_url)
                   VALUES (?, ?, ?, ?, ?, 'gratuit', 'user', 1, ?, ?) RETURNING id""",
                (
                    email,
                    random_pwd,
                    nom,
                    (body.organisation or "").strip() or None,
                    (body.telephone or "").strip() or None,
                    sb_uid,
                    avatar_url,
                ),
            )
            user_id = cur.fetchone()[0]
            conn.execute(
                "INSERT INTO subscriptions (user_id, plan_id, statut, cycle) "
                "VALUES (?, 'gratuit', 'active', 'mensuel')",
                (user_id,),
            )
            conn.commit()

        # Promotion automatique des adresses administrateurs (ex. propriétaire).
        if email in ADMIN_EMAILS:
            conn.execute("UPDATE users SET role = 'admin' WHERE id = ?", (user_id,))
            conn.commit()

        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    finally:
        conn.close()

    token = create_token(user_id, email)
    _set_session_cookie(response, token)
    return {"user": _public_user(row), "is_new_user": is_new_user}


@router.post("/login")
def login(body: LoginIn, response: Response):
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Connexion par email désactivée. Veuillez utiliser Google.",
    )
    email = (body.email or "").strip().lower()
    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    finally:
        conn.close()
    if not row or not verify_password(body.password, row["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Email ou mot de passe incorrect.",
        )
    token = create_token(row["id"], email)
    _set_session_cookie(response, token)
    return {"user": _public_user(row)}


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(request: Request):
    """Profil courant + usage des quotas du jour. 401 si non connecté."""
    user = require_user(request)
    pu = _public_user(user)

    # usage du jour
    periode = date.today().isoformat()
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT compteur_recherches, compteur_fiches FROM usage_counters "
            "WHERE user_id = ? AND periode = ?",
            (user["id"], periode),
        ).fetchone()
    finally:
        conn.close()
    used_rech = int(row["compteur_recherches"]) if row else 0
    used_fiches = int(row["compteur_fiches"]) if row else 0
    pu["usage"] = {
        "recherches": {"utilise": used_rech,
                       "limite": get_quota(user.get("plan_id"), "recherches_par_jour")},
        "fiches": {"utilise": used_fiches,
                   "limite": get_quota(user.get("plan_id"), "fiches_par_jour")},
    }
    return {"user": pu}


@router.post("/forgot-password")
def forgot_password():
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Connexion par Google uniquement.",
    )
def forgot_password(body: ForgotIn):
    """
    Stub : l'envoi d'email n'est pas branché dans cette itération.
    On répond toujours OK pour ne pas divulguer l'existence d'un compte.
    """
    return {
        "ok": True,
        "message": "Si un compte existe pour cet email, les instructions de "
                   "réinitialisation y seront envoyées.",
    }
