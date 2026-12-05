#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backend/routes_admin.py
=======================
Console d'administration (réservée role='admin') :
  - Statistiques globales (utilisateurs, offres, revenus, usage, données)
  - Gestion des utilisateurs (rôle, offre, suppression)
  - Abonnements & paiements (activation manuelle)
Toutes les routes exigent un administrateur (deps.require_admin).
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.db import IS_POSTGRES, get_db
from backend.deps import require_admin, resolve_opaque_user_int
from backend.plans import PLAN_ORDER
from backend.security import encode_opaque_id

router = APIRouter(prefix="/api/admin", tags=["admin"])

_ROLES = {"user", "admin"}


class UserPatch(BaseModel):
    role: Optional[str] = None
    plan_id: Optional[str] = None


class PaymentPatch(BaseModel):
    statut: str


# --------------------------------------------------------------------------- #
# Statistiques
# --------------------------------------------------------------------------- #
@router.get("/stats")
def admin_stats(admin: dict = Depends(require_admin)):
    conn = get_db()
    try:
        def one(sql, params=()):
            r = conn.execute(sql, params).fetchone()
            return r[0] if r else 0

        users_total = one("SELECT COUNT(*) FROM users")
        admins = one("SELECT COUNT(*) FROM users WHERE role = 'admin'")
        by_plan = {r["plan_id"]: r["n"] for r in conn.execute(
            "SELECT plan_id, COUNT(*) AS n FROM users GROUP BY plan_id").fetchall()}
        subs_active = one("SELECT COUNT(*) FROM subscriptions WHERE statut = 'active'")
        revenus = one("SELECT COALESCE(SUM(montant_fcfa),0) FROM payments WHERE statut = 'paye'")
        paie_pending = one("SELECT COUNT(*) FROM payments WHERE statut = 'pending'")
        nouveaux_7j = one(
            "SELECT COUNT(*) FROM users WHERE cree_le >= now() - interval '7 days'"
            if IS_POSTGRES else
            "SELECT COUNT(*) FROM users WHERE cree_le >= datetime('now', '-7 days')"
        )
        suivis_total = one("SELECT COUNT(*) FROM suivis")
        data = {
            "annonces": one("SELECT COUNT(*) FROM annonces_avis"),
            "resultats": one("SELECT COUNT(*) FROM resultats_marches"),
            "entreprises": one("SELECT COUNT(*) FROM entreprises"),
        }
        return {
            "users_total": users_total,
            "admins": admins,
            "by_plan": by_plan,
            "subs_active": subs_active,
            "revenus_fcfa": int(revenus or 0),
            "paiements_en_attente": paie_pending,
            "nouveaux_7j": nouveaux_7j,
            "suivis_total": suivis_total,
            "data": data,
        }
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# Utilisateurs
# --------------------------------------------------------------------------- #
@router.get("/users")
def admin_users(q: str = "", limit: int = 100, admin: dict = Depends(require_admin)):
    limit = max(1, min(int(limit or 100), 500))
    conn = get_db()
    try:
        where, params = "", []
        if q:
            where = "WHERE u.email ILIKE ? OR u.nom ILIKE ? OR u.organisation ILIKE ?"
            like = f"%{q}%"
            params = [like, like, like]
        rows = conn.execute(
            f"""SELECT u.id, u.email, u.nom, u.organisation, u.telephone, u.plan_id,
                       u.role, u.email_verifie, u.cree_le,
                       (SELECT COUNT(*) FROM suivis s WHERE s.user_id = u.id) AS nb_suivis,
                       (SELECT COUNT(*) FROM radar_concurrents r WHERE r.user_id = u.id) AS nb_radar
                FROM users u {where}
                ORDER BY u.cree_le DESC LIMIT {limit}""",
            tuple(params),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            uid = d.pop("id", None)
            d["tok"] = encode_opaque_id("usr", uid, owner_id=admin["id"]) if uid is not None else None
            out.append(d)
        return {"results": out, "total": len(out)}
    finally:
        conn.close()


@router.patch("/users/{user_ref}")
def admin_update_user(user_ref: str, body: UserPatch, admin: dict = Depends(require_admin)):
    user_id = resolve_opaque_user_int(user_ref, "usr", admin["id"], "Utilisateur introuvable.")
    conn = get_db()
    try:
        target = conn.execute("SELECT id, role FROM users WHERE id = ?", (user_id,)).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="Utilisateur introuvable.")

        if body.role is not None:
            if body.role not in _ROLES:
                raise HTTPException(status_code=400, detail="Rôle invalide.")
            # Empêcher de retirer le dernier admin.
            if target["role"] == "admin" and body.role != "admin":
                n = conn.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'").fetchone()[0]
                if n <= 1:
                    raise HTTPException(status_code=400, detail="Impossible : dernier administrateur.")
            conn.execute("UPDATE users SET role = ? WHERE id = ?", (body.role, user_id))

        if body.plan_id is not None:
            if body.plan_id not in PLAN_ORDER:
                raise HTTPException(status_code=400, detail="Offre invalide.")
            conn.execute(
                "UPDATE subscriptions SET statut = 'expiree' WHERE user_id = ? AND statut = 'active'",
                (user_id,))
            conn.execute(
                "INSERT INTO subscriptions (user_id, plan_id, statut, cycle) "
                "VALUES (?, ?, 'active', 'mensuel')", (user_id, body.plan_id))
            conn.execute("UPDATE users SET plan_id = ? WHERE id = ?", (body.plan_id, user_id))

        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@router.delete("/users/{user_ref}")
def admin_delete_user(user_ref: str, admin: dict = Depends(require_admin)):
    user_id = resolve_opaque_user_int(user_ref, "usr", admin["id"], "Utilisateur introuvable.")
    if int(user_id) == int(admin["id"]):
        raise HTTPException(status_code=400, detail="Vous ne pouvez pas supprimer votre propre compte.")
    conn = get_db()
    try:
        row = conn.execute("SELECT role FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Utilisateur introuvable.")
        if row["role"] == "admin":
            n = conn.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'").fetchone()[0]
            if n <= 1:
                raise HTTPException(status_code=400, detail="Impossible : dernier administrateur.")
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# Abonnements & paiements
# --------------------------------------------------------------------------- #
@router.get("/subscriptions")
def admin_subscriptions(limit: int = 100, admin: dict = Depends(require_admin)):
    limit = max(1, min(int(limit or 100), 500))
    conn = get_db()
    try:
        rows = conn.execute(
            f"""SELECT s.id, u.email, s.plan_id, s.statut, s.cycle, s.debut, s.fin
                FROM subscriptions s LEFT JOIN users u ON u.id = s.user_id
                ORDER BY s.cree_le DESC LIMIT {limit}""").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            sid = d.pop("id", None)
            d["tok"] = encode_opaque_id("sub", sid, owner_id=admin["id"]) if sid is not None else None
            out.append(d)
        return {"results": out, "total": len(out)}
    finally:
        conn.close()


@router.get("/payments")
def admin_payments(limit: int = 100, admin: dict = Depends(require_admin)):
    limit = max(1, min(int(limit or 100), 500))
    conn = get_db()
    try:
        rows = conn.execute(
            f"""SELECT p.id, u.email, p.plan_id, p.cycle, p.montant_fcfa,
                       p.provider, p.operateur, p.statut, p.reference_interne, p.cree_le
                FROM payments p LEFT JOIN users u ON u.id = p.user_id
                ORDER BY p.cree_le DESC LIMIT {limit}""").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            pid = d.pop("id", None)
            d["tok"] = encode_opaque_id("pay", pid, owner_id=admin["id"]) if pid is not None else None
            out.append(d)
        return {"results": out, "total": len(out)}
    finally:
        conn.close()


@router.patch("/payments/{payment_ref}")
def admin_update_payment(payment_ref: str, body: PaymentPatch, admin: dict = Depends(require_admin)):
    payment_id = resolve_opaque_user_int(payment_ref, "pay", admin["id"], "Paiement introuvable.")
    if body.statut not in {"pending", "paye", "echec", "annule"}:
        raise HTTPException(status_code=400, detail="Statut invalide.")
    conn = get_db()
    try:
        cur = conn.execute(
            "UPDATE payments SET statut = ?, maj_le = CURRENT_TIMESTAMP WHERE id = ?",
            (body.statut, payment_id))
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Paiement introuvable.")
        return {"ok": True}
    finally:
        conn.close()


# ── Coupons de réduction ──────────────────────────────────────────────────────
class CouponIn(BaseModel):
    code: str
    type_remise: str = "pourcent"  # 'pourcent' | 'montant'
    valeur: int
    plan_id: Optional[str] = None
    max_utilisations: int = 0
    expire_le: Optional[str] = None


class CouponPatch(BaseModel):
    actif: Optional[bool] = None


@router.get("/coupons")
def admin_list_coupons(admin: dict = Depends(require_admin)):
    conn = get_db()
    try:
        rows = conn.execute("SELECT * FROM coupons ORDER BY id DESC").fetchall()
        return {"results": [dict(r) for r in rows]}
    finally:
        conn.close()


@router.post("/coupons")
def admin_create_coupon(body: CouponIn, admin: dict = Depends(require_admin)):
    code = (body.code or "").strip().upper()
    if not code or len(code) < 3:
        raise HTTPException(status_code=400, detail="Code coupon invalide (min 3 caractères).")
    if body.type_remise not in {"pourcent", "montant"}:
        raise HTTPException(status_code=400, detail="Type de remise invalide.")
    if body.valeur <= 0:
        raise HTTPException(status_code=400, detail="Valeur de remise doit être > 0.")
    conn = get_db()
    try:
        conn.execute(
            """INSERT INTO coupons (code, type_remise, valeur, plan_id, max_utilisations, expire_le)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (code, body.type_remise, body.valeur, body.plan_id or None, body.max_utilisations or 0, body.expire_le or None),
        )
        conn.commit()
        return {"ok": True, "code": code}
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Impossible de créer le coupon : {e}")
    finally:
        conn.close()


@router.patch("/coupons/{coupon_id}")
def admin_toggle_coupon(coupon_id: int, body: CouponPatch, admin: dict = Depends(require_admin)):
    conn = get_db()
    try:
        if body.actif is not None:
            conn.execute("UPDATE coupons SET actif = ? WHERE id = ?", (1 if body.actif else 0, coupon_id))
            conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@router.delete("/coupons/{coupon_id}")
def admin_delete_coupon(coupon_id: int, admin: dict = Depends(require_admin)):
    conn = get_db()
    try:
        conn.execute("DELETE FROM coupons WHERE id = ?", (coupon_id,))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


# ── Journal anti-extraction (activité suspecte par compte) ────────────────────
@router.get("/securite")
def admin_securite(limit: int = 100, admin: dict = Depends(require_admin)):
    """
    Journal des comptes ayant déclenché une sur-sollicitation ou une aspiration
    des données (rate-limit par compte dépassé). Alimenté par security_mw.
    """
    from backend.security_mw import ensure_scraping_table

    limit = max(1, min(int(limit or 100), 500))
    conn = get_db()
    try:
        ensure_scraping_table(conn)  # tolère l'absence d'incident (table vide)
        rows = conn.execute(
            f"""SELECT s.id, s.user_id, s.user_email, s.ip, s.categorie, s.chemin,
                       s.methode, s.compteur, s.fenetre_sec, s.seuil, s.cree_le,
                       u.email AS compte_email, u.plan_id, u.role
                FROM scraping_log s LEFT JOIN users u ON u.id = s.user_id
                ORDER BY s.id DESC LIMIT {limit}"""
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            sid = d.pop("id", None)
            d["tok"] = encode_opaque_id("sec", sid, owner_id=admin["id"]) if sid is not None else None
            out.append(d)

        since_sql = "now() - interval '24 hours'" if IS_POSTGRES else "datetime('now','-1 day')"
        try:
            top = [dict(t) for t in conn.execute(
                f"""SELECT user_id, user_email, categorie, COUNT(*) AS n,
                           MAX(cree_le) AS dernier
                    FROM scraping_log WHERE cree_le >= {since_sql}
                    GROUP BY user_id, user_email, categorie
                    ORDER BY n DESC LIMIT 20"""
            ).fetchall()]
        except Exception:
            conn.rollback()
            top = []
        return {"results": out, "total": len(out), "top": top}
    finally:
        conn.close()


# ── Messagerie Admin -> Clients ───────────────────────────────────────────────
class AdminMessageIn(BaseModel):
    user_id: Optional[int] = None  # None = broadcast à tous les utilisateurs
    titre: str
    message: str
    type_notif: str = "info"


@router.get("/messages")
def admin_list_messages(limit: int = 50, admin: dict = Depends(require_admin)):
    conn = get_db()
    try:
        rows = conn.execute(
            """SELECT n.*, u.email AS user_email, u.nom AS user_nom
               FROM notifications n LEFT JOIN users u ON u.id = n.user_id
               ORDER BY n.id DESC LIMIT ?""",
            (min(max(limit, 1), 200),),
        ).fetchall()
        return {"results": [dict(r) for r in rows]}
    finally:
        conn.close()


@router.post("/messages")
def admin_send_message(body: AdminMessageIn, admin: dict = Depends(require_admin)):
    titre = (body.titre or "").strip()
    msg = (body.message or "").strip()
    if not titre or not msg:
        raise HTTPException(status_code=400, detail="Titre et message requis.")
    conn = get_db()
    try:
        if body.user_id:
            u = conn.execute("SELECT id FROM users WHERE id = ?", (body.user_id,)).fetchone()
            if not u:
                raise HTTPException(status_code=404, detail="Utilisateur introuvable.")
            conn.execute(
                "INSERT INTO notifications (user_id, type, titre, message) VALUES (?, ?, ?, ?)",
                (body.user_id, body.type_notif, titre, msg),
            )
            sent = 1
        else:
            users = conn.execute("SELECT id FROM users WHERE actif = 1").fetchall()
            for u in users:
                conn.execute(
                    "INSERT INTO notifications (user_id, type, titre, message) VALUES (?, ?, ?, ?)",
                    (u["id"], body.type_notif, titre, msg),
                )
            sent = len(users)
        conn.commit()
        return {"ok": True, "sent": sent}
    finally:
        conn.close()
