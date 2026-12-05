#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backend/routes_billing.py
=========================
Offres, abonnements et paiements (/api/billing/*).

Parcours :
  GET  /plans                 -> grille publique des offres
  GET  /status                -> abonnement courant + historique paiements (connecté)
  POST /subscribe             -> crée un paiement 'pending' et initialise le fournisseur
  POST /confirm               -> (sandbox) confirme un paiement simulé et active l'offre
  POST /webhook               -> rappel serveur-à-serveur d'un vrai agrégateur
  GET/POST/DELETE /api-keys   -> gestion des clés API (offre Entreprise)
"""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel

from backend.config import PAYMENT_PROVIDER, LEEKPAY_PUBLIC_KEY
from backend.db import get_db
from backend.deps import require_feature, require_user, resolve_opaque_user_int
from backend.payments import get_provider
from backend.plans import PLANS, get_plan, public_plans
from backend.security import encode_opaque_id, generate_api_key

router = APIRouter(prefix="/api/billing", tags=["billing"])

VALID_CYCLES = ("mensuel", "trimestriel", "annuel")
VALID_OPERATEURS = ("orange", "moov", "wave", "carte")


class SubscribeIn(BaseModel):
    plan_id: str
    cycle: str = "mensuel"
    operateur: str = "orange"
    telephone: str | None = None
    coupon_code: str | None = None


class CouponValidateIn(BaseModel):
    code: str
    plan_id: str
    cycle: str = "mensuel"


class ConfirmIn(BaseModel):
    reference: str
    succes: bool = True   # sandbox : simuler succès ou échec


class VerifyIn(BaseModel):
    reference: str


class ApiKeyIn(BaseModel):
    label: str | None = None


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _amount_for(plan_id: str, cycle: str) -> int:
    p = get_plan(plan_id)
    if cycle == "annuel":
        return p["prix_annuel_fcfa"]
    if cycle == "trimestriel":
        return p["prix_trimestriel_fcfa"]
    return p["prix_mensuel_fcfa"]


def _activate_subscription(conn, user_id: int, plan_id: str, cycle: str,
                           duree_jours: int | None = None) -> int:
    """Clôture les abonnements actifs et en crée un nouveau. Met à jour users.plan_id.

    duree_jours permet de forcer la durée (ex : essai gratuit de 14 jours) ;
    sinon elle est déduite du cycle.
    """
    now = datetime.utcnow()
    if duree_jours is None:
        duree_jours = {"annuel": 365, "trimestriel": 90}.get(cycle, 30)
    fin = now + timedelta(days=duree_jours)
    conn.execute(
        "UPDATE subscriptions SET statut='expiree' WHERE user_id=? AND statut='active'",
        (user_id,),
    )
    cur = conn.execute(
        """INSERT INTO subscriptions (user_id, plan_id, statut, cycle, debut, fin)
           VALUES (?, ?, 'active', ?, ?, ?) RETURNING id""",
        (user_id, plan_id, cycle, now.isoformat(sep=" ", timespec="seconds"),
         fin.isoformat(sep=" ", timespec="seconds")),
    )
    sub_id = cur.fetchone()[0]
    conn.execute("UPDATE users SET plan_id=? WHERE id=?", (plan_id, user_id))
    conn.commit()
    return sub_id


# --------------------------------------------------------------------------- #
# Offres
# --------------------------------------------------------------------------- #
@router.get("/plans")
def list_plans():
    res = {"plans": public_plans(), "provider": PAYMENT_PROVIDER}
    if PAYMENT_PROVIDER == "leekpay":
        res["public_key"] = LEEKPAY_PUBLIC_KEY
    return res


@router.get("/status")
def status_(request: Request):
    user = require_user(request)
    conn = get_db()
    try:
        sub = conn.execute(
            "SELECT * FROM subscriptions WHERE user_id=? AND statut='active' "
            "ORDER BY id DESC LIMIT 1", (user["id"],),
        ).fetchone()
        pays = conn.execute(
            "SELECT id, plan_id, cycle, montant_fcfa, provider, operateur, statut, "
            "reference_interne, reference_externe, cree_le FROM payments WHERE user_id=? ORDER BY id DESC LIMIT 20",
            (user["id"],),
        ).fetchall()
    finally:
        conn.close()
    return {
        "plan_actuel": user.get("plan_id"),
        "abonnement": dict(sub) if sub else None,
        "paiements": [dict(p) for p in pays],
    }


# --------------------------------------------------------------------------- #
# Abonnement / paiement
# --------------------------------------------------------------------------- #
@router.post("/subscribe")
def subscribe(body: SubscribeIn, request: Request):
    user = require_user(request)
    plan_id = (body.plan_id or "").lower()
    if plan_id not in PLANS or plan_id == "gratuit":
        raise HTTPException(status_code=400, detail="Offre payante invalide.")
    if body.cycle not in VALID_CYCLES:
        raise HTTPException(status_code=400, detail="Cycle invalide (mensuel/trimestriel/annuel).")
    if body.operateur not in VALID_OPERATEURS:
        raise HTTPException(status_code=400, detail="Opérateur de paiement invalide.")

    montant = _amount_for(plan_id, body.cycle)
    reference = "VBF-" + datetime.utcnow().strftime("%Y%m%d") + "-" + secrets.token_hex(4).upper()

    conn = get_db()
    try:
        if body.coupon_code:
            c_row = conn.execute(
                "SELECT * FROM coupons WHERE code = ? AND actif = 1",
                (body.coupon_code.strip().upper(),),
            ).fetchone()
            if not c_row:
                raise HTTPException(status_code=400, detail="Code coupon invalide ou expiré.")
            if c_row["max_utilisations"] and c_row["utilisations"] >= c_row["max_utilisations"]:
                raise HTTPException(status_code=400, detail="Ce coupon a atteint sa limite d'utilisations.")
            if c_row["type_remise"] == "essai":
                raise HTTPException(status_code=400,
                                    detail="Ce code est un essai gratuit : utilisez « Appliquer le code » pour l'activer sans paiement.")
            if c_row["plan_id"] and c_row["plan_id"].lower() != plan_id:
                raise HTTPException(status_code=400, detail="Ce coupon ne s'applique pas à cette offre.")
            if c_row["cycle"] and c_row["cycle"] != body.cycle:
                raise HTTPException(status_code=400,
                                    detail=f"Ce coupon est réservé au cycle {c_row['cycle']}.")
            if c_row["type_remise"] == "pourcent":
                montant = max(0, int(montant * (100 - c_row["valeur"]) / 100))
            else:
                montant = max(0, montant - int(c_row["valeur"]))
            conn.execute("UPDATE coupons SET utilisations = utilisations + 1 WHERE id = ?", (c_row["id"],))
        conn.execute(
            """INSERT INTO payments (user_id, plan_id, cycle, montant_fcfa, provider,
                                     operateur, telephone, reference_interne, statut)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending')""",
            (user["id"], plan_id, body.cycle, montant, PAYMENT_PROVIDER,
             body.operateur, body.telephone, reference),
        )
        conn.commit()
    finally:
        conn.close()

    provider = get_provider()
    init = provider.init_payment(
        reference_interne=reference,
        montant_fcfa=montant,
        operateur=body.operateur,
        telephone=body.telephone or "",
        description=f"Abonnement Veille BF - {PLANS.get(plan_id, {}).get('nom', plan_id)} ({body.cycle})",
        metadata={
            "user_id": user["id"],
            "plan_id": plan_id,
            "cycle": body.cycle,
            "email": user.get("email"),
            "nom": user.get("nom"),
            "reference_interne": reference,
        },
    )
    # enregistre la référence externe si fournie
    if init.reference_externe or init.extra:
        conn = get_db()
        try:
            conn.execute(
                "UPDATE payments SET reference_externe=?, payload_json=? WHERE reference_interne=?",
                (init.reference_externe, json.dumps(init.extra, ensure_ascii=False), reference),
            )
            conn.commit()
        finally:
            conn.close()

    return {
        "reference": reference,
        "reference_externe": init.reference_externe,
        "montant_fcfa": montant,
        "plan_id": plan_id,
        "cycle": body.cycle,
        "mode": init.mode,
        "checkout_url": init.checkout_url,
        "confirm_url": init.confirm_url,
        "instructions": init.instructions,
        "extra": init.extra,
    }


@router.post("/verify")
def verify_payment(body: VerifyIn, request: Request):
    """
    Vérifie en direct l'état d'un paiement après redirection ou callback client.
    Interroge le provider et active l'abonnement si le paiement est confirmé.
    """
    user = require_user(request)
    ref = (body.reference or "").strip()
    if not ref:
        raise HTTPException(status_code=400, detail="Référence requise.")

    conn = get_db()
    try:
        pay = conn.execute(
            "SELECT * FROM payments WHERE (reference_interne=? OR reference_externe=?) AND user_id=?",
            (ref, ref, user["id"]),
        ).fetchone()
        if not pay:
            raise HTTPException(status_code=404, detail="Paiement introuvable.")

        if pay["statut"] == "paye":
            return {"statut": "paye", "message": "Paiement déjà validé.", "plan_id": pay["plan_id"]}

        provider = get_provider()
        vr = provider.verify(
            reference_interne=pay["reference_interne"],
            reference_externe=pay["reference_externe"],
        )

        if vr.statut == "paye":
            sub_id = _activate_subscription(conn, user["id"], pay["plan_id"], pay["cycle"])
            conn.execute(
                "UPDATE payments SET statut='paye', subscription_id=?, payload_json=?, maj_le=CURRENT_TIMESTAMP WHERE id=?",
                (sub_id, json.dumps(vr.raw, ensure_ascii=False), pay["id"]),
            )
            conn.commit()
            return {"statut": "paye", "message": "Paiement confirmé avec succès !", "plan_id": pay["plan_id"]}
        elif vr.statut == "echec":
            conn.execute(
                "UPDATE payments SET statut='echec', payload_json=?, maj_le=CURRENT_TIMESTAMP WHERE id=?",
                (json.dumps(vr.raw, ensure_ascii=False), pay["id"]),
            )
            conn.commit()
            return {"statut": "echec", "message": "Le paiement a été rejeté ou a expiré."}
        else:
            return {"statut": "pending", "message": "Paiement en cours de traitement."}
    finally:
        conn.close()


@router.post("/confirm")
def confirm(body: ConfirmIn, request: Request):
    """
    Confirmation en mode SANDBOX uniquement : simule le résultat d'un paiement.
    """
    if PAYMENT_PROVIDER not in ("sandbox",):
        raise HTTPException(status_code=403, detail="Confirmation manuelle réservée au mode sandbox. Utilisez /verify pour LeekPay.")
    user = require_user(request)
    conn = get_db()
    try:
        pay = conn.execute(
            "SELECT * FROM payments WHERE reference_interne=? AND user_id=?",
            (body.reference, user["id"]),
        ).fetchone()
        if not pay:
            raise HTTPException(status_code=404, detail="Paiement introuvable.")
        if pay["statut"] == "paye":
            return {"statut": "paye", "message": "Paiement déjà confirmé.", "plan_id": pay["plan_id"]}

        if not body.succes:
            conn.execute(
                "UPDATE payments SET statut='echec', maj_le=CURRENT_TIMESTAMP WHERE id=?",
                (pay["id"],),
            )
            conn.commit()
            return {"statut": "echec", "message": "Paiement simulé échoué."}

        sub_id = _activate_subscription(conn, user["id"], pay["plan_id"], pay["cycle"])
        conn.execute(
            "UPDATE payments SET statut='paye', subscription_id=?, maj_le=CURRENT_TIMESTAMP WHERE id=?",
            (sub_id, pay["id"]),
        )
        conn.commit()
    finally:
        conn.close()
    return {"statut": "paye", "message": "Abonnement activé.", "plan_id": pay["plan_id"]}


@router.post("/webhook")
async def webhook(request: Request):
    """
    Rappel serveur-à-serveur de l'agrégateur (LeekPay).
    Vérifie la signature HMAC-SHA256 (X-LeekPay-Signature-V2) et active l'abonnement.
    """
    provider = get_provider()
    body = await request.body()
    try:
        vr = provider.parse_webhook(headers=dict(request.headers), body=body)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except NotImplementedError:
        raise HTTPException(status_code=501, detail="Webhook non supporté pour ce fournisseur.")

    # Réconciliation du paiement en base de données
    conn = get_db()
    try:
        data_block = vr.raw.get("data", {}) if isinstance(vr.raw, dict) else {}
        meta = data_block.get("metadata", {}) or {}
        ref_int = meta.get("reference_interne")
        ref_ext = vr.reference_externe or data_block.get("checkout_id") or data_block.get("id")

        pay = None
        if ref_ext:
            pay = conn.execute("SELECT * FROM payments WHERE reference_externe=?", (ref_ext,)).fetchone()
        if not pay and ref_int:
            pay = conn.execute("SELECT * FROM payments WHERE reference_interne=?", (ref_int,)).fetchone()

        if pay:
            if vr.statut == "paye" and pay["statut"] != "paye":
                sub_id = _activate_subscription(conn, pay["user_id"], pay["plan_id"], pay["cycle"])
                conn.execute(
                    "UPDATE payments SET statut='paye', subscription_id=?, payload_json=?, maj_le=CURRENT_TIMESTAMP WHERE id=?",
                    (sub_id, json.dumps(vr.raw, ensure_ascii=False), pay["id"]),
                )
                conn.commit()
            elif vr.statut == "echec" and pay["statut"] != "paye":
                conn.execute(
                    "UPDATE payments SET statut='echec', payload_json=?, maj_le=CURRENT_TIMESTAMP WHERE id=?",
                    (json.dumps(vr.raw, ensure_ascii=False), pay["id"]),
                )
                conn.commit()
    finally:
        conn.close()

    return {"recu": True, "statut": vr.statut}


# --------------------------------------------------------------------------- #
# Clés API (offre Entreprise)
# --------------------------------------------------------------------------- #
@router.get("/api-keys")
def list_api_keys(user: dict = Depends(require_feature("api"))):
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT id, prefixe, label, actif, cree_le, derniere_utilisation "
            "FROM api_keys WHERE user_id=? ORDER BY id DESC", (user["id"],),
        ).fetchall()
    finally:
        conn.close()
    cles = []
    for r in rows:
        d = dict(r)
        rid = d.pop("id", None)
        d["tok"] = encode_opaque_id("key", rid, owner_id=user["id"]) if rid is not None else None
        cles.append(d)
    return {"cles": cles}


@router.post("/api-keys", status_code=status.HTTP_201_CREATED)
def create_api_key(body: ApiKeyIn, user: dict = Depends(require_feature("api"))):
    cle, prefixe, cle_hash = generate_api_key()
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO api_keys (user_id, cle_hash, prefixe, label) VALUES (?, ?, ?, ?)",
            (user["id"], cle_hash, prefixe, body.label),
        )
        conn.commit()
    finally:
        conn.close()
    # La clé claire n'est renvoyée qu'ici, une seule fois.
    return {"cle": cle, "prefixe": prefixe, "label": body.label,
            "message": "Conservez cette clé : elle ne sera plus affichée."}


@router.delete("/api-keys/{key_ref}")
def revoke_api_key(key_ref: str, user: dict = Depends(require_feature("api"))):
    key_id = resolve_opaque_user_int(key_ref, "key", user["id"], "Clé introuvable.")
    conn = get_db()
    try:
        cur = conn.execute(
            "DELETE FROM api_keys WHERE id=? AND user_id=?", (key_id, user["id"]),
        )
        conn.commit()
    finally:
        conn.close()
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="Clé introuvable.")
    return {"ok": True}


@router.post("/validate-coupon")
def validate_coupon(body: CouponValidateIn, request: Request):
    require_user(request)
    plan_id = (body.plan_id or "").lower()
    if plan_id not in PLANS or plan_id == "gratuit":
        raise HTTPException(status_code=400, detail="Offre invalide.")
    montant = _amount_for(plan_id, body.cycle if body.cycle in VALID_CYCLES else "mensuel")
    code = (body.code or "").strip().upper()
    conn = get_db()
    try:
        c_row = conn.execute("SELECT * FROM coupons WHERE code = ? AND actif = 1", (code,)).fetchone()
        if not c_row:
            raise HTTPException(status_code=404, detail="Coupon introuvable ou inactif.")
        if c_row["max_utilisations"] and c_row["utilisations"] >= c_row["max_utilisations"]:
            raise HTTPException(status_code=400, detail="Coupon épuisé.")
        if c_row["type_remise"] == "essai":
            return {"ok": True, "type": "essai", "code": code,
                    "message": "Code d'essai gratuit — activez-le via « Appliquer le code »."}
        if c_row["plan_id"] and c_row["plan_id"].lower() != plan_id:
            raise HTTPException(status_code=400, detail="Coupon non applicable à cette offre.")
        if c_row["cycle"] and c_row["cycle"] != (body.cycle if body.cycle in VALID_CYCLES else "mensuel"):
            raise HTTPException(status_code=400, detail=f"Coupon réservé au cycle {c_row['cycle']}.")
        if c_row["type_remise"] == "pourcent":
            nouveau = max(0, int(montant * (100 - c_row["valeur"]) / 100))
            label = f"-{c_row['valeur']}%"
        else:
            nouveau = max(0, montant - int(c_row["valeur"]))
            label = f"-{c_row['valeur']} FCFA"
        return {"ok": True, "type": "remise", "code": code, "remise": label,
                "montant_initial": montant, "montant_final": nouveau}
    finally:
        conn.close()


class RedeemIn(BaseModel):
    code: str


@router.post("/redeem-coupon")
def redeem_coupon(body: RedeemIn, request: Request):
    """
    Active un coupon d'essai gratuit (type_remise='essai') : accès offert à l'offre
    ciblée pendant `valeur` jours, sans paiement. Pour une remise classique, renvoie
    simplement le type afin que le front applique la réduction au paiement.
    """
    user = require_user(request)
    code = (body.code or "").strip().upper()
    if len(code) < 3:
        raise HTTPException(status_code=400, detail="Code requis.")
    conn = get_db()
    try:
        c_row = conn.execute("SELECT * FROM coupons WHERE code = ? AND actif = 1", (code,)).fetchone()
        if not c_row:
            raise HTTPException(status_code=404, detail="Code introuvable ou inactif.")
        if c_row["max_utilisations"] and c_row["utilisations"] >= c_row["max_utilisations"]:
            raise HTTPException(status_code=400, detail="Ce code a atteint sa limite d'utilisations.")

        if c_row["type_remise"] != "essai":
            # Remise classique : à appliquer au moment du paiement.
            return {"ok": True, "type": "remise", "code": code,
                    "message": "Code de réduction valide. Il sera appliqué au paiement."}

        plan_cible = (c_row["plan_id"] or "pro").lower()
        if plan_cible not in PLANS or plan_cible == "gratuit":
            raise HTTPException(status_code=400, detail="Coupon d'essai mal configuré.")
        jours = int(c_row["valeur"]) or 14

        # Un même utilisateur ne peut pas enchaîner deux fois le même essai.
        deja = conn.execute(
            "SELECT 1 FROM payments WHERE user_id = ? AND reference_externe = ? LIMIT 1",
            (user["id"], "COUPON:" + code),
        ).fetchone()
        if deja:
            raise HTTPException(status_code=400, detail="Vous avez déjà utilisé ce code d'essai.")

        sub_id = _activate_subscription(conn, user["id"], plan_cible, "essai", duree_jours=jours)
        reference = "ESSAI-" + datetime.utcnow().strftime("%Y%m%d") + "-" + secrets.token_hex(3).upper()
        conn.execute(
            """INSERT INTO payments (user_id, plan_id, cycle, montant_fcfa, provider,
                                     operateur, reference_interne, reference_externe, statut, subscription_id)
               VALUES (?, ?, 'essai', 0, 'coupon', 'coupon', ?, ?, 'paye', ?)""",
            (user["id"], plan_cible, reference, "COUPON:" + code, sub_id),
        )
        conn.execute("UPDATE coupons SET utilisations = utilisations + 1 WHERE id = ?", (c_row["id"],))
        conn.commit()
        return {
            "ok": True, "type": "essai", "activated": True,
            "plan_id": plan_cible, "jours": jours,
            "message": f"Essai gratuit activé : offre {PLANS[plan_cible]['nom']} pendant {jours} jours.",
        }
    finally:
        conn.close()
