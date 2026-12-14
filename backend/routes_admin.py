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

import json

from backend.db import IS_POSTGRES, get_db
from backend.deps import require_admin, resolve_opaque_user_int
from backend.plans import (
    EDITABLE_FEATURE_KEYS,
    EDITABLE_PRICE_KEYS,
    EDITABLE_QUOTA_KEYS,
    PLAN_ORDER,
    PLANS,
    get_plan,
    invalidate_overrides_cache,
)
from backend.security import encode_opaque_id

# Clés d'affichage (limites) éditables par l'admin.
_EDITABLE_LIMITE_KEYS = (
    "utilisateurs", "historique", "bulletins_pdf", "recherches_jour", "fiches_jour",
    "radar_concurrents", "radar_opportunites", "radar_mots_cles", "canal_email",
)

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


# ── Offres : limites / prix / features éditables par l'admin ─────────────────
class PlanConfigIn(BaseModel):
    prix: Optional[dict] = None       # {prix_mensuel_fcfa, prix_trimestriel_fcfa, prix_annuel_fcfa}
    quotas: Optional[dict] = None     # {recherches_par_jour, ..., radar_*_max}  (-1 = illimité)
    features: Optional[dict] = None   # {resultats: bool, alertes: bool, ...}
    limites: Optional[dict] = None    # textes d'affichage {utilisateurs, historique, ...}


@router.get("/plans")
def admin_list_plans(admin: dict = Depends(require_admin)):
    """Configuration effective (défauts + surcharges) de chaque offre, pour l'éditeur admin."""
    conn = get_db()
    try:
        raw = {r["plan_id"]: r["data_json"] for r in
               conn.execute("SELECT plan_id, data_json FROM plan_overrides").fetchall()}
    finally:
        conn.close()
    out = []
    for pid in PLAN_ORDER:
        p = get_plan(pid)
        try:
            override = json.loads(raw.get(pid) or "{}")
        except Exception:
            override = {}
        out.append({
            "id": p["id"], "nom": p["nom"],
            "prix": {k: p.get(k, 0) for k in EDITABLE_PRICE_KEYS},
            "quotas": {k: p.get("quotas", {}).get(k, 0) for k in EDITABLE_QUOTA_KEYS},
            "features": {k: bool(p.get("features", {}).get(k, False)) for k in EDITABLE_FEATURE_KEYS},
            "limites": {k: p.get("limites", {}).get(k, "") for k in _EDITABLE_LIMITE_KEYS},
            "override": override,
        })
    return {"results": out,
            "quota_keys": list(EDITABLE_QUOTA_KEYS),
            "feature_keys": list(EDITABLE_FEATURE_KEYS),
            "price_keys": list(EDITABLE_PRICE_KEYS),
            "limite_keys": list(_EDITABLE_LIMITE_KEYS)}


@router.put("/plans/{plan_id}")
def admin_update_plan(plan_id: str, body: PlanConfigIn, admin: dict = Depends(require_admin)):
    plan_id = (plan_id or "").lower()
    if plan_id not in PLANS:
        raise HTTPException(status_code=404, detail="Offre inconnue.")
    override: dict = {}
    # Prix (entiers >= 0)
    if body.prix:
        for k in EDITABLE_PRICE_KEYS:
            if k in body.prix and body.prix[k] is not None:
                try:
                    v = int(body.prix[k])
                except (TypeError, ValueError):
                    raise HTTPException(status_code=400, detail=f"Prix invalide : {k}")
                if v < 0:
                    raise HTTPException(status_code=400, detail=f"Prix négatif interdit : {k}")
                override[k] = v
    # Quotas (entiers, -1 = illimité)
    if body.quotas:
        q = {}
        for k in EDITABLE_QUOTA_KEYS:
            if k in body.quotas and body.quotas[k] is not None:
                try:
                    v = int(body.quotas[k])
                except (TypeError, ValueError):
                    raise HTTPException(status_code=400, detail=f"Quota invalide : {k}")
                if v < -1:
                    raise HTTPException(status_code=400, detail=f"Quota invalide (< -1) : {k}")
                q[k] = v
        if q:
            override["quotas"] = q
    # Features (booléens)
    if body.features:
        f = {k: bool(body.features[k]) for k in EDITABLE_FEATURE_KEYS if k in body.features}
        if f:
            override["features"] = f
    # Limites (textes d'affichage, bornés)
    if body.limites:
        lim = {}
        for k in _EDITABLE_LIMITE_KEYS:
            if k in body.limites and body.limites[k] is not None:
                lim[k] = str(body.limites[k])[:60]
        if lim:
            override["limites"] = lim

    conn = get_db()
    try:
        payload = json.dumps(override, ensure_ascii=False)
        if IS_POSTGRES:
            conn.execute(
                "INSERT INTO plan_overrides (plan_id, data_json, maj_le) VALUES (?, ?, now()) "
                "ON CONFLICT (plan_id) DO UPDATE SET data_json = EXCLUDED.data_json, maj_le = now()",
                (plan_id, payload),
            )
        else:
            conn.execute(
                "INSERT INTO plan_overrides (plan_id, data_json) VALUES (?, ?) "
                "ON CONFLICT(plan_id) DO UPDATE SET data_json = excluded.data_json",
                (plan_id, payload),
            )
        conn.commit()
    finally:
        conn.close()
    invalidate_overrides_cache()
    return {"ok": True, "plan_id": plan_id, "plan": get_plan(plan_id)}


@router.delete("/plans/{plan_id}")
def admin_reset_plan(plan_id: str, admin: dict = Depends(require_admin)):
    """Réinitialise l'offre aux valeurs par défaut (supprime la surcharge)."""
    plan_id = (plan_id or "").lower()
    conn = get_db()
    try:
        conn.execute("DELETE FROM plan_overrides WHERE plan_id = ?", (plan_id,))
        conn.commit()
    finally:
        conn.close()
    invalidate_overrides_cache()
    return {"ok": True}


# ── Coupons de réduction ──────────────────────────────────────────────────────
class CouponIn(BaseModel):
    code: str
    type_remise: str = "pourcent"  # 'pourcent' | 'montant' | 'essai'
    valeur: int                    # % | FCFA | (essai) nombre de jours
    plan_id: Optional[str] = None  # requis pour 'essai' (offre offerte)
    cycle: Optional[str] = None    # None = tous ; sinon 'mensuel'|'trimestriel'|'annuel'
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
    if body.type_remise not in {"pourcent", "montant", "essai"}:
        raise HTTPException(status_code=400, detail="Type de remise invalide.")
    if body.valeur <= 0:
        raise HTTPException(status_code=400, detail="Valeur doit être > 0.")
    plan_cible = (body.plan_id or "").lower() or None
    if body.type_remise == "essai":
        if not plan_cible or plan_cible not in PLANS or plan_cible == "gratuit":
            raise HTTPException(status_code=400,
                                detail="Un coupon d'essai doit cibler une offre payante (pro / entreprise).")
    elif plan_cible and plan_cible not in PLANS:
        raise HTTPException(status_code=400, detail="Offre ciblée inconnue.")
    cycle_cible = (body.cycle or "").lower() or None
    if cycle_cible and cycle_cible not in {"mensuel", "trimestriel", "annuel"}:
        raise HTTPException(status_code=400, detail="Cycle ciblé invalide.")
    conn = get_db()
    try:
        conn.execute(
            """INSERT INTO coupons (code, type_remise, valeur, plan_id, cycle, max_utilisations, expire_le)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (code, body.type_remise, body.valeur, plan_cible, cycle_cible, body.max_utilisations or 0, body.expire_le or None),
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
    from backend.routes_auth import ensure_login_logs_table

    limit = max(1, min(int(limit or 100), 500))
    conn = get_db()
    try:
        ensure_scraping_table(conn)  # tolère l'absence d'incident (table vide)
        ensure_login_logs_table(conn)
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
        try:
            logins = [dict(l) for l in conn.execute(
                f"""SELECT id, user_id, email, ip, user_agent, methode, succes, cree_le
                    FROM login_logs ORDER BY id DESC LIMIT {limit}"""
            ).fetchall()]
        except Exception:
            conn.rollback()
            logins = []
        return {"results": out, "total": len(out), "top": top, "logins": logins}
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


# --------------------------------------------------------------------------- #
# Gestion des témoignages (page d'accueil)
# --------------------------------------------------------------------------- #
class TemoignageIn(BaseModel):
    auteur_nom: str
    auteur_role: str = ""
    citation: str
    note: int = 5
    ordre: int = 0


class TemoignagePatch(BaseModel):
    actif: Optional[int] = None
    ordre: Optional[int] = None


@router.get("/temoignages")
def admin_list_temoignages(admin: dict = Depends(require_admin)):
    from backend.routes_public import ensure_temoignages_table
    conn = get_db()
    try:
        ensure_temoignages_table(conn)
        rows = conn.execute("SELECT * FROM temoignages ORDER BY ordre ASC, id DESC").fetchall()
        return {"results": [dict(r) for r in rows]}
    finally:
        conn.close()


@router.post("/temoignages")
def admin_create_temoignage(body: TemoignageIn, admin: dict = Depends(require_admin)):
    from datetime import datetime as _dt
    from backend.routes_public import ensure_temoignages_table
    nom = (body.auteur_nom or "").strip()
    role = (body.auteur_role or "").strip()
    cit = (body.citation or "").strip()
    if not nom or not cit:
        raise HTTPException(status_code=400, detail="Nom et témoignage requis.")
    note = min(max(int(body.note or 5), 1), 5)
    conn = get_db()
    try:
        ensure_temoignages_table(conn)
        conn.execute(
            "INSERT INTO temoignages (auteur_nom, auteur_role, citation, note, actif, ordre, created_at) VALUES (?, ?, ?, ?, 1, ?, ?)",
            (nom, role, cit, note, int(body.ordre or 0), _dt.utcnow().isoformat(timespec="seconds")),
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@router.patch("/temoignages/{tid}")
def admin_patch_temoignage(tid: int, body: TemoignagePatch, admin: dict = Depends(require_admin)):
    from backend.routes_public import ensure_temoignages_table
    conn = get_db()
    try:
        ensure_temoignages_table(conn)
        if body.actif is not None:
            conn.execute("UPDATE temoignages SET actif = ? WHERE id = ?", (1 if body.actif else 0, tid))
        if body.ordre is not None:
            conn.execute("UPDATE temoignages SET ordre = ? WHERE id = ?", (int(body.ordre), tid))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@router.delete("/temoignages/{tid}")
def admin_delete_temoignage(tid: int, admin: dict = Depends(require_admin)):
    from backend.routes_public import ensure_temoignages_table
    conn = get_db()
    try:
        ensure_temoignages_table(conn)
        conn.execute("DELETE FROM temoignages WHERE id = ?", (tid,))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()
