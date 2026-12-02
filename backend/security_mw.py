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

import threading
import time
from collections import deque
from urllib.parse import urlparse

from fastapi import Request
from fastapi.responses import JSONResponse

from backend.config import CORS_ORIGINS, PUBLIC_URL, SUPABASE_URL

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
    xff = request.headers.get("x-forwarded-for", "").strip()
    if xff:
        return xff.split(",")[0].strip()
    return (request.client.host if request.client else "") or "unknown"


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

    if path.startswith("/api/") or path in (
        "/connexion", "/inscription", "/mot-de-passe-oublie", "/auth-callback", "/vbf-ops-9f4c"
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
