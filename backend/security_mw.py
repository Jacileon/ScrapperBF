#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backend/security_mw.py
======================
Couche de durcissement applicatif :
  - Suppression complète des signatures serveur/framework (Server, X-Powered-By)
  - En-têtes de sécurité stricts (CSP, X-Frame-Options, nosniff, Referrer-Policy, Permissions-Policy)
  - Limitation de débit (anti brute-force & anti-scan) par IP et endpoint
  - Vérification CSRF (Origin / Referer + Content-Type JSON) sur mutations API
"""

from __future__ import annotations

import os
import threading
import time
from collections import deque
from urllib.parse import urlparse

from fastapi import Request
from fastapi.responses import JSONResponse

from backend.config import CORS_ORIGINS, PUBLIC_URL, SESSION_COOKIE, SUPABASE_URL
from backend.security import decode_token, hash_api_key

_RATE_LOCK = threading.Lock()
_RATE_BUCKETS: dict[tuple[str, str], deque[float]] = {}

_AUTH_STRICT_PATHS = {
    "/api/auth/login",
    "/api/auth/register",
    "/api/auth/forgot-password",
    "/api/auth/supabase",
}
_WEBHOOK_EXEMPT_PATHS = {
    "/api/billing/webhook",
    "/api/whatsapp/webhook",
}
_MUTATION_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

# --------------------------------------------------------------------------- #
# Anti-extraction : seuils PAR COMPTE (en plus des seuils par IP) sur les
# endpoints de données en masse + détection d'aspiration (fenêtre longue).
# Ajustables par variables d'environnement sans redéploiement de code.
# --------------------------------------------------------------------------- #
_ACCOUNT_LIMITS = {
    # catégorie -> (nb max de requêtes, fenêtre en secondes)
    "bulk": (int(os.getenv("VBF_RL_BULK", "6")), 60),        # bootstrap / résultats-live
    "fiche": (int(os.getenv("VBF_RL_FICHE", "60")), 60),     # fiche marché / entreprise / résultat
    "search": (int(os.getenv("VBF_RL_SEARCH", "45")), 60),   # listes, recherches & API v1
    "pdf": (int(os.getenv("VBF_RL_PDF", "10")), 300),        # fair-use téléchargement PDF (max 10 / 5 min)
    "export": (int(os.getenv("VBF_RL_EXPORT", "10")), 300),  # fair-use export CSV / dossiers (max 10 / 5 min)
}
# Détection d'aspiration : volume total anormal, tous endpoints data confondus.
_ASPIRATION_LIMIT = int(os.getenv("VBF_RL_ASPIRATION", "180"))
_ASPIRATION_WINDOW = int(os.getenv("VBF_RL_ASPIRATION_WINDOW", "300"))
_BLOCK_DURATION_SEC = int(os.getenv("VBF_BLOCK_DURATION", "600"))
_BLOCKED_ACCOUNTS: dict[str, float] = {}

# Anti-spam du journal : on n'enregistre qu'un incident par compte+type toutes
# les N secondes (évite de noyer la table lors d'une aspiration soutenue).
_ABUSE_LOG_LOCK = threading.Lock()
_ABUSE_LOG_LAST: dict[str, float] = {}
_ABUSE_LOG_THROTTLE_SEC = 120.0

_CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' https://cdn.tailwindcss.com https://cdn.jsdelivr.net https://leekpay.fr; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' data: https://fonts.gstatic.com; "
    "img-src 'self' data: https:; "
    f"connect-src 'self' {SUPABASE_URL} https://*.supabase.co https://cdn.jsdelivr.net https://leekpay.fr; "
    "frame-src 'self' https://leekpay.fr; "
    "frame-ancestors 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


def _client_ip(request: Request) -> str:
    # `x-real-ip` est posé par la plateforme (Vercel) et n'est PAS transmis par
    # le client : on le préfère au premier maillon de `x-forwarded-for`, qui est
    # falsifiable par l'attaquant (il suffit d'envoyer son propre en-tête) et
    # permettrait de contourner le rate-limit par IP et de polluer le journal
    # anti-aspiration avec des adresses arbitraires.
    real = request.headers.get("x-real-ip", "").strip()
    if real:
        return real
    # Repli : adresse de connexion directe (dev local sans proxy).
    direct = (request.client.host if request.client else "").strip()
    if direct:
        return direct
    xff = request.headers.get("x-forwarded-for", "").strip()
    if xff:
        parts = [p.strip() for p in xff.split(",") if p.strip()]
        if parts:
            return parts[-1]  # dernier maillon = proxy de confiance le plus proche
    return "unknown"


def _allow_request(bucket: str, ip: str, limit: int, window_sec: int = 60) -> bool:
    now = time.monotonic()
    cutoff = now - window_sec
    key = (bucket, ip)
    with _RATE_LOCK:
        dq = _RATE_BUCKETS.get(key)
        if dq is None:
            dq = deque()
            _RATE_BUCKETS[key] = dq
        while dq and dq[0] < cutoff:
            dq.popleft()
        if len(dq) >= limit:
            return False
        dq.append(now)
        if len(_RATE_BUCKETS) > 10000:
            stale = [k for k, v in _RATE_BUCKETS.items() if not v or v[-1] < cutoff]
            for k in stale[:2000]:
                _RATE_BUCKETS.pop(k, None)
        return True


def _data_category(path: str, method: str) -> str | None:
    """Classe un endpoint de données en masse, ou None s'il n'est pas concerné."""
    if method != "GET":
        return None
    if path.startswith("/bulletins_pdf/"):
        return "pdf"
    if path == "/api/export/csv" or (path.startswith("/api/suivis/") and path.endswith("/export")):
        return "export"
    if path in ("/api/data/bootstrap", "/api/data/resultats-live"):
        return "bulk"
    if path in ("/api/data/entreprise", "/api/data/resultat", "/api/data/item"):
        return "fiche"
    if path in ("/api/markets", "/api/resultats", "/api/entreprises", "/api/authorities") or path.startswith("/api/v1/"):
        return "search"
    if path.startswith("/api/markets/"):  # fiche marché (+ /similar-open)
        return "fiche"
    return None


def _account_identity(request: Request) -> tuple[str | None, int | None, str | None]:
    """
    Identité du compte à partir du cookie de session, du Bearer ou de la clé d'API.
    Renvoie (identifiant_pour_quota, user_id | None, email | None). Aucune requête
    base (décodage du jeton signé uniquement) : apte à tourner dans le middleware.
    """
    api_key = request.headers.get("X-API-Key")
    if api_key:
        return "k:" + hash_api_key(api_key)[:24], None, None

    tok = request.cookies.get(SESSION_COOKIE)
    if not tok:
        auth = request.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            tok = auth[7:].strip()
    if not tok:
        return None, None, None
    payload = decode_token(tok)
    if not payload:
        return None, None, None
    sub = payload.get("sub")
    if sub is None:
        return None, None, None
    try:
        uid = int(sub)
    except (TypeError, ValueError):
        uid = None
    return f"u:{sub}", uid, payload.get("email")


def _ddl_scraping_log() -> str:
    from backend.db import IS_POSTGRES
    if IS_POSTGRES:
        return (
            "CREATE TABLE IF NOT EXISTS scraping_log ("
            "id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,"
            "user_id BIGINT, user_email TEXT, ip TEXT, categorie TEXT,"
            "chemin TEXT, methode TEXT, compteur INTEGER, fenetre_sec INTEGER,"
            "seuil INTEGER, cree_le TIMESTAMPTZ DEFAULT now())"
        )
    return (
        "CREATE TABLE IF NOT EXISTS scraping_log ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "user_id INTEGER, user_email TEXT, ip TEXT, categorie TEXT,"
        "chemin TEXT, methode TEXT, compteur INTEGER, fenetre_sec INTEGER,"
        "seuil INTEGER, cree_le TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
    )


def ensure_scraping_table(conn) -> None:
    """Garantit la présence de la table de journal (idempotent, tolérant)."""
    from backend.db import IS_POSTGRES
    try:
        conn.execute(_ddl_scraping_log())
        if IS_POSTGRES:
            conn.execute("ALTER TABLE scraping_log ENABLE ROW LEVEL SECURITY;")
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass


def record_scraping_event(
    user_id: int | None, user_email: str | None, ip: str, categorie: str,
    chemin: str, methode: str, seuil: int, fenetre_sec: int,
) -> None:
    """Enregistre un incident d'aspiration/sur-sollicitation. N'échoue jamais bruyamment."""
    from backend.db import get_db
    try:
        conn = get_db()
    except Exception:
        return
    try:
        ensure_scraping_table(conn)
        conn.execute(
            "INSERT INTO scraping_log (user_id, user_email, ip, categorie, chemin, "
            "methode, compteur, fenetre_sec, seuil) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, user_email, ip, categorie, chemin, methode, seuil, fenetre_sec, seuil),
        )
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
    # Alerte poussée aux administrateurs (en plus du journal /vbf-ops → Sécurité).
    try:
        _notify_admins_abuse(conn, user_id, user_email, ip, categorie, chemin, seuil, fenetre_sec)
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _notify_admins_abuse(
    conn, user_id: int | None, user_email: str | None, ip: str,
    categorie: str, chemin: str, seuil: int, fenetre_sec: int,
) -> None:
    """Crée une notification 'securite' pour chaque administrateur, avec les
    mesures recommandées contre le compte à l'origine de l'activité suspecte."""
    admins = conn.execute("SELECT id FROM users WHERE role = 'admin'").fetchall()
    if not admins:
        return
    cible = user_email or (f"compte #{user_id}" if user_id else f"IP {ip}")
    is_aspiration = categorie == "aspiration"
    titre = ("🚨 Aspiration de données détectée" if is_aspiration
             else "⚠️ Activité anormale détectée")
    message = (
        f"{cible} a dépassé le seuil « {categorie} » "
        f"({seuil} requêtes / {fenetre_sec}s) sur {chemin} — IP {ip}.\n\n"
        "Mesures recommandées :\n"
        "• Ouvrir la console admin → Sécurité pour voir l'historique du compte ;\n"
        "• Si l'abus persiste : rétrograder l'offre ou réduire ses quotas, "
        "ou supprimer/suspendre le compte (onglet Utilisateurs) ;\n"
        "• Contacter l'abonné si l'usage peut être légitime (intégration/API)."
    )
    for a in admins:
        try:
            conn.execute(
                "INSERT INTO notifications (user_id, type, titre, message) VALUES (?, ?, ?, ?)",
                (a["id"] if not isinstance(a, (tuple, list)) else a[0], "securite", titre, message),
            )
        except Exception:
            pass
    conn.commit()
    if is_aspiration:
        try:
            from backend.notifications import send_email
            admin_emails = conn.execute(
                "SELECT email FROM users WHERE role = 'admin' AND email IS NOT NULL"
            ).fetchall()
            for ae in admin_emails:
                em = ae["email"] if not isinstance(ae, (tuple, list)) else ae[0]
                if em:
                    send_email(em, f"[VeilleBF Sécurité] {titre}", message)
        except Exception:
            pass


def _maybe_log_abuse(
    user_id: int | None, user_email: str | None, ip: str, categorie: str,
    chemin: str, methode: str, seuil: int, fenetre_sec: int,
) -> None:
    key = f"{user_id if user_id is not None else (user_email or ip)}:{categorie}"
    now = time.monotonic()
    with _ABUSE_LOG_LOCK:
        if now - _ABUSE_LOG_LAST.get(key, 0.0) < _ABUSE_LOG_THROTTLE_SEC:
            return
        _ABUSE_LOG_LAST[key] = now
    record_scraping_event(user_id, user_email, ip, categorie, chemin, methode, seuil, fenetre_sec)


def _origin_of(url_val: str) -> str:
    try:
        p = urlparse(url_val)
        if p.scheme and p.netloc:
            return f"{p.scheme.lower()}://{p.netloc.lower()}"
    except Exception:
        pass
    return ""


def _is_allowed_origin(origin: str, request: Request) -> bool:
    if not origin:
        return True
    norm = origin.rstrip("/").lower()
    host = (request.headers.get("host") or "").strip().lower()
    scheme = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").lower()
    allowed = {o.rstrip("/").lower() for o in CORS_ORIGINS if o}
    pub = PUBLIC_URL.rstrip("/").lower()
    if pub:
        allowed.add(pub)
    if host:
        allowed.add(f"{scheme}://{host}")
        allowed.add(f"http://{host}")
        allowed.add(f"https://{host}")
    return norm in allowed


async def security_hardening_middleware(request: Request, call_next):
    path = request.url.path.lower()
    ip = _client_ip(request)

    # 1. Anti-brute-force / Rate Limiting
    if path in _AUTH_STRICT_PATHS:
        if not _allow_request(f"auth:{path}", ip, limit=15, window_sec=60):
            return JSONResponse(
                {"detail": "Trop de tentatives. Veuillez patienter avant de réessayer."},
                status_code=429,
                headers={"Retry-After": "60"},
            )
    elif path.startswith("/api/support"):
        if not _allow_request("support", ip, limit=20, window_sec=60):
            return JSONResponse(
                {"detail": "Trop de requêtes envoyées."},
                status_code=429,
                headers={"Retry-After": "60"},
            )
    elif path.startswith("/api/"):
        if not _allow_request("api_global", ip, limit=300, window_sec=60):
            return JSONResponse(
                {"detail": "Limite de requêtes atteinte."},
                status_code=429,
                headers={"Retry-After": "60"},
            )

    # 1b. Seuils PAR COMPTE sur les endpoints de données + détection d'aspiration.
    #     (complète le rate-limit par IP : repère un abonné unique qui aspire tout).
    data_cat = _data_category(path, request.method)
    if data_cat:
        ident, uid, uemail = _account_identity(request)
        if ident:
            now_mono = time.monotonic()
            blocked_until = _BLOCKED_ACCOUNTS.get(ident, 0.0)
            if blocked_until > now_mono:
                rem = max(1, int(blocked_until - now_mono))
                return JSONResponse(
                    {"detail": "Accès temporairement bloqué suite à une activité d'aspiration détectée."},
                    status_code=403,
                    headers={"Retry-After": str(rem)},
                )
            limit, window = _ACCOUNT_LIMITS[data_cat]
            if not _allow_request(f"acct:{data_cat}", ident, limit=limit, window_sec=window):
                _maybe_log_abuse(uid, uemail, ip, data_cat, path, request.method, limit, window)
                return JSONResponse(
                    {"detail": "Trop de requêtes sur votre compte. Merci de ralentir."},
                    status_code=429,
                    headers={"Retry-After": "60"},
                )
            if not _allow_request("acct:aspiration", ident, limit=_ASPIRATION_LIMIT, window_sec=_ASPIRATION_WINDOW):
                _BLOCKED_ACCOUNTS[ident] = now_mono + _BLOCK_DURATION_SEC
                _maybe_log_abuse(uid, uemail, ip, "aspiration", path, request.method, _ASPIRATION_LIMIT, _ASPIRATION_WINDOW)
                return JSONResponse(
                    {"detail": "Activité anormale détectée sur votre compte. Accès temporairement restreint."},
                    status_code=429,
                    headers={"Retry-After": str(_BLOCK_DURATION_SEC)},
                )

    # 2. Protection CSRF sur les mutations API
    if (
        request.method in _MUTATION_METHODS
        and path.startswith("/api/")
        and path not in _WEBHOOK_EXEMPT_PATHS
        and not request.headers.get("x-api-key")
    ):
        origin = request.headers.get("origin", "").strip()
        referer = request.headers.get("referer", "").strip()
        check_origin = origin or _origin_of(referer)
        if check_origin and not _is_allowed_origin(check_origin, request):
            return JSONResponse({"detail": "Origine non autorisée."}, status_code=403)
        ctype = (request.headers.get("content-type") or "").lower().split(";")[0].strip()
        if ctype in ("application/x-www-form-urlencoded", "text/plain", "multipart/form-data"):
            return JSONResponse({"detail": "Type de contenu non autorisé."}, status_code=415)

    response = await call_next(request)

    # 3. Masquage complet des empreintes techniques + en-têtes défensifs
    for hdr in ("server", "x-powered-by"):
        if hdr in response.headers:
            del response.headers[hdr]

    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = _CSP

    req_host = (request.headers.get("host") or "").split(":")[0].strip().lower()
    if (
        req_host.endswith(".vercel.app")
        or path.startswith("/api/")
        or path in (
            "/connexion", "/inscription", "/mot-de-passe-oublie", "/auth-callback",
            "/vbf-ops-9f4c", "/admin", "/tableau-de-bord", "/marches", "/communiques",
            "/fiche", "/resultats", "/entreprises", "/radar", "/autorites",
            "/mes-marches", "/espace", "/profil", "/mon-espace", "/compte",
            "/paiement", "/aide", "/preferences", "/bulletins",
        )
    ):
        response.headers["X-Robots-Tag"] = "noindex, nofollow"

    if (
        path.startswith("/api/")
        or "text/html" in (response.headers.get("content-type") or "").lower()
        or path.endswith(("shell.js", "ui.js", "live-data.js", "auth.js", "session.js"))
    ):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"

    return response
