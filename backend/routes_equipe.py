#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backend/routes_equipe.py — Espace équipe (offre Entreprise) :
- Invitation directe par email (crée le compte si inexistant, ou rattache un compte existant).
- Envoi de l'email d'invitation via backend.notifications._send_email.
- Règle stricte : chaque utilisateur est assigné à une seule entreprise.
- Maximum 5 membres par entreprise.
"""

from __future__ import annotations

import os
import re
import secrets
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.db import get_db
from backend.deps import require_feature, resolve_opaque_user_int
from backend.notifications import _send_email
from backend.security import encode_opaque_id, hash_password

router = APIRouter(prefix="/api/equipe", tags=["equipe"])

MAX_MEMBRES = 5
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class InviteIn(BaseModel):
    email: str
    role: str = "membre"


class RoleIn(BaseModel):
    role: str


def _get_owner_entreprise(conn, user: dict) -> str:
    """Récupère le nom officiel de l'entreprise du propriétaire de l'équipe."""
    row = conn.execute(
        "SELECT nom_entreprise FROM user_details WHERE user_id = ?",
        (user["id"],),
    ).fetchone()
    if row and row["nom_entreprise"]:
        return row["nom_entreprise"].strip()
    if user.get("organisation"):
        return str(user["organisation"]).strip()
    return f"Entreprise de {user.get('nom') or user.get('email')}"


@router.get("")
def liste_equipe(user: dict = Depends(require_feature("equipe"))):
    conn = get_db()
    try:
        owner_org = _get_owner_entreprise(conn, user)
        rows = conn.execute(
            """SELECT t.member_user_id, t.role, t.cree_le, u.nom, u.email, u.organisation
               FROM team_members t JOIN users u ON u.id = t.member_user_id
               WHERE t.owner_user_id = ? ORDER BY t.cree_le DESC""",
            (user["id"],),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["tok"] = encode_opaque_id("eq", d["member_user_id"], owner_id=user["id"])
            out.append(d)
        return {
            "entreprise": owner_org,
            "results": out,
            "total": len(out),
            "max": MAX_MEMBRES,
        }
    finally:
        conn.close()


@router.post("")
def inviter(body: InviteIn, user: dict = Depends(require_feature("equipe"))):
    email = (body.email or "").strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="Adresse email invalide.")

    role = body.role if body.role in ("membre", "admin") else "membre"
    conn = get_db()
    try:
        n = conn.execute(
            "SELECT COUNT(*) FROM team_members WHERE owner_user_id = ?", (user["id"],)
        ).fetchone()[0]
        if n >= MAX_MEMBRES:
            raise HTTPException(
                status_code=402,
                detail=f"Maximum {MAX_MEMBRES} membres atteint pour l'offre Entreprise.",
            )

        owner_org = _get_owner_entreprise(conn, user)
        membre = conn.execute(
            "SELECT id, nom, email, organisation FROM users WHERE lower(email) = ?",
            (email,),
        ).fetchone()

        created_account = False
        temp_password = None

        if membre:
            if membre["id"] == user["id"]:
                raise HTTPException(
                    status_code=400,
                    detail="Vous ne pouvez pas vous inviter vous-même.",
                )

            # Règle stricte : un utilisateur ne peut être assigné qu'à une seule entreprise
            other_team = conn.execute(
                "SELECT owner_user_id FROM team_members WHERE member_user_id = ? AND owner_user_id != ?",
                (membre["id"], user["id"]),
            ).fetchone()
            if other_team:
                raise HTTPException(
                    status_code=409,
                    detail="Cet utilisateur est déjà assigné à une autre entreprise.",
                )

            owns_team = conn.execute(
                "SELECT COUNT(*) FROM team_members WHERE owner_user_id = ?",
                (membre["id"],),
            ).fetchone()[0]
            if owns_team > 0:
                raise HTTPException(
                    status_code=409,
                    detail="Cet utilisateur gère déjà sa propre équipe d'entreprise.",
                )

            # Rattachement direct à l'entreprise unique
            conn.execute(
                "UPDATE users SET organisation = ? WHERE id = ?",
                (owner_org, membre["id"]),
            )
            membre_id = membre["id"]
            membre_nom = membre["nom"]
        else:
            # Création directe du compte collaborateur rattaché à l'entreprise
            temp_password = secrets.token_urlsafe(8)
            membre_nom = email.split("@")[0].replace(".", " ").title()
            cur = conn.execute(
                """INSERT INTO users (email, password_hash, nom, organisation, role)
                   VALUES (?, ?, ?, ?, 'user') RETURNING id""",
                (email, hash_password(temp_password), membre_nom, owner_org),
            )
            membre_id = cur.fetchone()[0]
            # Attribuer l'accès entreprise hérité de l'équipe (1 an)
            fin_entreprise = (datetime.utcnow() + timedelta(days=365)).isoformat(sep=" ", timespec="seconds")
            conn.execute(
                """INSERT INTO subscriptions (user_id, plan_id, statut, cycle, fin)
                   VALUES (?, 'entreprise', 'active', 'annuel', ?)""",
                (membre_id, fin_entreprise),
            )
            created_account = True

        # Enregistrement dans team_members
        conn.execute(
            """INSERT INTO team_members (owner_user_id, member_user_id, role) VALUES (?, ?, ?)
               ON CONFLICT(owner_user_id, member_user_id) DO UPDATE SET role = excluded.role""",
            (user["id"], membre_id, role),
        )
        conn.commit()

        # Envoi de l'email d'invitation / rattachement
        public_url = os.environ.get("VEILLEBF_PUBLIC_URL", "http://127.0.0.1:8000").rstrip("/")
        owner_name = user.get("nom") or user.get("email")
        if created_account:
            msg_body = (
                f"Bonjour {membre_nom},\n\n"
                f"{owner_name} vous a ajouté comme {role} de l'entreprise « {owner_org} » sur Veille BF.\n\n"
                f"Vos identifiants de connexion :\n"
                f"• Email : {email}\n"
                f"• Mot de passe temporaire : {temp_password}\n\n"
                f"Connectez-vous dès maintenant : {public_url}/connexion\n\n"
                f"L'équipe Veille BF"
            )
        else:
            msg_body = (
                f"Bonjour {membre_nom},\n\n"
                f"{owner_name} vous a rattaché à l'entreprise « {owner_org} » en tant que {role} sur Veille BF.\n\n"
                f"Accédez à votre espace : {public_url}/espace\n\n"
                f"L'équipe Veille BF"
            )

        email_res = _send_email(
            email,
            f"Invitation Veille BF — Équipe {owner_org}",
            msg_body,
        )

        return {
            "ok": True,
            "created_account": created_account,
            "email_sent": bool(email_res.get("ok")),
            "email_provider": email_res.get("provider", "log"),
            "membre": {
                "tok": encode_opaque_id("eq", membre_id, owner_id=user["id"]),
                "nom": membre_nom,
                "email": email,
                "organisation": owner_org,
                "role": role,
            },
        }
    finally:
        conn.close()


@router.patch("/{member_ref}")
def changer_role(member_ref: str, body: RoleIn, user: dict = Depends(require_feature("equipe"))):
    member_user_id = resolve_opaque_user_int(member_ref, "eq", user["id"], "Collaborateur introuvable dans votre équipe.")
    role = body.role if body.role in ("membre", "admin") else "membre"
    conn = get_db()
    try:
        cur = conn.execute(
            "UPDATE team_members SET role = ? WHERE owner_user_id = ? AND member_user_id = ?",
            (role, user["id"], member_user_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Collaborateur introuvable dans votre équipe.")
        conn.commit()
        return {"ok": True, "role": role}
    finally:
        conn.close()


@router.post("/{member_ref}/renvoyer")
def renvoyer_invitation(member_ref: str, user: dict = Depends(require_feature("equipe"))):
    member_user_id = resolve_opaque_user_int(member_ref, "eq", user["id"], "Collaborateur introuvable dans votre équipe.")
    conn = get_db()
    try:
        row = conn.execute(
            """SELECT u.id, u.nom, u.email, t.role
               FROM team_members t JOIN users u ON u.id = t.member_user_id
               WHERE t.owner_user_id = ? AND t.member_user_id = ?""",
            (user["id"], member_user_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Collaborateur introuvable dans votre équipe.")
        owner_org = _get_owner_entreprise(conn, user)
        public_url = os.environ.get("VEILLEBF_PUBLIC_URL", "http://127.0.0.1:8000").rstrip("/")
        owner_name = user.get("nom") or user.get("email")
        msg_body = (
            f"Bonjour {row['nom'] or row['email']},\n\n"
            f"Rappel : {owner_name} vous a rattaché à l'entreprise « {owner_org} » en tant que {row['role']} sur Veille BF.\n\n"
            f"Accédez à votre espace : {public_url}/espace\n\n"
            f"L'équipe Veille BF"
        )
        email_res = _send_email(row["email"], f"Rappel invitation Veille BF — {owner_org}", msg_body)
        return {"ok": True, "email_sent": bool(email_res.get("ok"))}
    finally:
        conn.close()


@router.delete("/{member_ref}")
def retirer(member_ref: str, user: dict = Depends(require_feature("equipe"))):
    member_user_id = resolve_opaque_user_int(member_ref, "eq", user["id"], "Collaborateur introuvable dans votre équipe.")
    conn = get_db()
    try:
        owner_org = _get_owner_entreprise(conn, user)
        conn.execute(
            "DELETE FROM team_members WHERE owner_user_id = ? AND member_user_id = ?",
            (user["id"], member_user_id),
        )
        conn.execute(
            "UPDATE users SET organisation = NULL WHERE id = ? AND organisation = ?",
            (member_user_id, owner_org),
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()
