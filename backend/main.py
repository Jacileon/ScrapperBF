#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backend/main.py
===============
Assemble l'application FastAPI du SaaS Veille BF :
  - CORS (restreint, credentials activés pour les cookies de session)
  - routers : auth, billing, données métier
  - service des pages HTML statiques + assets
"""

from __future__ import annotations

import json
import mimetypes
from datetime import datetime
from urllib.parse import quote, unquote

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.config import CORS_ORIGINS, WEB_DIR
from backend.db import init_saas_schema
from backend.deps import get_current_user_optional, plan_of
from backend.plans import plan_at_least
from backend.routes_admin import router as admin_router
from backend.routes_auth import router as auth_router
from backend.routes_billing import router as billing_router
from backend.routes_alertes import router as alertes_router
from backend.routes_api import router as api_v1_router
from backend.routes_coffre import router as coffre_router
from backend.routes_data import router as data_router
from backend.routes_dossiers import router as dossiers_router
from backend.routes_equipe import router as equipe_router
from backend.routes_groupements import router as groupements_router
from backend.routes_intel import router as intel_router
from backend.routes_notifications import router as notifications_router
from backend.routes_profil import router as profil_router
from backend.routes_public import router as public_router
from backend.routes_radar import router as radar_router
from backend.routes_suivis import router as suivis_router
from backend.routes_support import router as support_router
from backend.security_mw import security_hardening_middleware

app = FastAPI(
    title="Veille BF",
    version="3.0.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-API-Key", "Authorization", "X-Requested-With"],
)
app.middleware("http")(security_hardening_middleware)


@app.exception_handler(RequestValidationError)
async def _validation_exc(request: Request, exc: RequestValidationError):
    return JSONResponse({"detail": "Requête invalide."}, status_code=422)


@app.exception_handler(StarletteHTTPException)
async def _http_exc(request: Request, exc: StarletteHTTPException):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)
    if exc.status_code == 404:
        return PlainTextResponse("Introuvable", status_code=404)
    return PlainTextResponse("Accès refusé" if exc.status_code in (401, 403) else "Erreur", status_code=exc.status_code)


@app.exception_handler(Exception)
async def _unhandled_exc(request: Request, exc: Exception):
    return JSONResponse({"detail": "Une erreur interne est survenue."}, status_code=500)


@app.on_event("startup")
def _startup() -> None:
    # Garantit la présence des tables SaaS même si migrate_saas.py n'a pas été lancé.
    init_saas_schema()
    from backend.routes_data import warm_caches_bg
    warm_caches_bg()


# ----------------- Routers API -----------------
app.include_router(auth_router)
app.include_router(admin_router)
app.include_router(billing_router)
app.include_router(data_router)
app.include_router(suivis_router)
app.include_router(notifications_router)
app.include_router(profil_router)
app.include_router(intel_router)
app.include_router(radar_router)
app.include_router(dossiers_router)
app.include_router(alertes_router)
app.include_router(groupements_router)
app.include_router(equipe_router)
app.include_router(coffre_router)
app.include_router(api_v1_router)
app.include_router(public_router)
app.include_router(support_router)


# ----------------- Routes sans extension (.html banni + garde auth serveur) -----------------
PUBLIC_ROUTES = {
    "accueil": "accueil",
    "offres": "pricing",
    "tarifs": "pricing",
    "connexion": "login",
    "inscription": "register",
    "mot-de-passe-oublie": "forgot-password",
    "auth-callback": "auth-callback",
}

PROTECTED_ROUTES = {
    "tableau-de-bord": "dashboard",
    "marches": "markets",
    "fiche": "market",
    "resultats": "resultats",
    "entreprises": "entreprises",
    "radar": "radar",
    "autorites": "authorities",
    "mes-marches": "suivis",
    "espace": "profil",
    "profil": "profil",
    "mon-espace": "profil",
    "compte": "account",
    "paiement": "checkout",
    "aide": "support",
    "preferences": "settings",
    "bulletins": "dashboard",
}

STEALTH_ADMIN_SLUG = "vbf-ops-9f4c"

_BLOCKED_ASSETS = {"data.js", "data.json", "data_bulletins.js", "data_resultats.js"}
_AUTH_ONLY_ASSETS = {"live-data.js", "shell.js", "ui.js"}


def _serve_page(page: str):
    file_path = WEB_DIR / f"{page}.html"
    if file_path.exists():
        return FileResponse(file_path, media_type="text/html; charset=utf-8")
    raise HTTPException(status_code=404, detail="Introuvable")


def _safe_next(request: Request) -> str:
    raw = request.url.path + (("?" + request.url.query) if request.url.query else "")
    return raw if raw.startswith("/") and not raw.startswith("//") else "/tableau-de-bord"


@app.get("/")
def index():
    return _serve_page("accueil")


@app.get("/assets/{asset_path:path}")
def serve_protected_asset(asset_path: str, request: Request):
    clean = unquote(asset_path).strip().lstrip("/")
    low = clean.lower()
    if not clean or low in _BLOCKED_ASSETS or low.endswith((".html", ".htm", ".map", ".bak", ".sql", ".db", ".py", ".env")):
        raise HTTPException(status_code=404, detail="Introuvable")
    if low in _AUTH_ONLY_ASSETS and not get_current_user_optional(request):
        raise HTTPException(status_code=404, detail="Introuvable")
    assets_root = (WEB_DIR / "assets").resolve()
    target = (assets_root / clean).resolve()
    if not target.exists() or not target.is_file() or not target.is_relative_to(assets_root):
        raise HTTPException(status_code=404, detail="Introuvable")
    mtype, _ = mimetypes.guess_type(str(target))
    headers = {"Cache-Control": "no-cache"} if low.endswith((".css", ".js")) else {}
    return FileResponse(target, media_type=mtype or "application/octet-stream", headers=headers)


@app.get("/{page}.html")
def block_html_extensions(page: str):
    # Interdit explicitement tout accès direct ou cartographie par extension .html
    raise HTTPException(status_code=404, detail="Introuvable")


@app.get("/{slug}")
def serve_clean_route(slug: str, request: Request):
    if slug in PUBLIC_ROUTES:
        return _serve_page(PUBLIC_ROUTES[slug])

    if slug == STEALTH_ADMIN_SLUG:
        user = get_current_user_optional(request)
        if not user or user.get("role") != "admin":
            raise HTTPException(status_code=404, detail="Introuvable")
        return _serve_page("admin")

    if slug in PROTECTED_ROUTES:
        user = get_current_user_optional(request)
        if not user:
            return RedirectResponse(url=f"/connexion?next={quote(_safe_next(request), safe='/%?=&')}", status_code=302)
        return _serve_page(PROTECTED_ROUTES[slug])

    raise HTTPException(status_code=404, detail="Introuvable")

PDF_DIR = WEB_DIR.parent.parent / "telechargements_pdf"
CALENDAR_FILE = WEB_DIR.parent.parent / "data_bulletins_calendrier.json"

_CALENDAR_CACHE: dict = {"mtime": 0, "map": {}}

def _lookup_bulletin_date(filename: str) -> tuple[int | None, int | None, str | None]:
    """Extrait l'année, le mois et la date d'un bulletin PDF depuis data_bulletins_calendrier.json."""
    if not CALENDAR_FILE.exists():
        return None, None, None
    try:
        cur_mtime = CALENDAR_FILE.stat().st_mtime
        if cur_mtime != _CALENDAR_CACHE["mtime"]:
            data = json.loads(CALENDAR_FILE.read_text(encoding="utf-8"))
            m = {}
            for b in data:
                fn = (b.get("pdf_filename") or "").strip().lower()
                if fn:
                    m[fn] = (b.get("year"), b.get("month"), b.get("date"))
            _CALENDAR_CACHE["mtime"] = cur_mtime
            _CALENDAR_CACHE["map"] = m
        clean_key = filename.strip().lower()
        return _CALENDAR_CACHE["map"].get(clean_key, (None, None, None))
    except Exception:
        return None, None, None


@app.get("/bulletins_pdf/{filename:path}")
def serve_bulletin_pdf(filename: str, request: Request):
    """
    Sert les bulletins PDF officiels avec contrôle d'accès SaaS.
    """
    user = get_current_user_optional(request)
    if not user:
        accept = request.headers.get("accept", "")
        if "text/html" in accept:
            return RedirectResponse(url="/connexion?next=/tableau-de-bord", status_code=303)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Connexion requise pour consulter les bulletins PDF officiels.",
        )

    clean_fn = unquote(filename).strip()
    pdf_path = (PDF_DIR / clean_fn).resolve()

    # Contrôle de sécurité contre le directory traversal
    if not pdf_path.exists() or not pdf_path.is_file() or not pdf_path.is_relative_to(PDF_DIR.resolve()):
        raise HTTPException(status_code=404, detail="Bulletin PDF introuvable.")

    b_year, b_month, b_date = _lookup_bulletin_date(clean_fn)
    now = datetime.now()
    current_year, current_month = now.year, now.month

    # Si le bulletin est du mois en cours, accès libre aux comptes connectés
    is_current_month = (b_year == current_year and b_month == current_month)

    if not is_current_month:
        user_plan = plan_of(user)

        if not plan_at_least(user_plan, "pro"):
            accept = request.headers.get("accept", "")
            if "text/html" in accept:
                return RedirectResponse(
                    url="/tarifs?gate=archives_pdf",
                    status_code=303,
                )
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail={
                    "code": "upgrade_required",
                    "feature": "archives_pdf",
                    "bulletin": clean_fn,
                    "bulletin_date": b_date,
                    "plan_requis": "pro",
                    "plan_actuel": user_plan,
                    "message": (
                        "L'accès aux archives PDF des mois précédents est réservé aux offres Pro et Entreprise. "
                        "L'offre gratuite permet de consulter les bulletins officiels du mois en cours."
                    ),
                },
            )

    return FileResponse(
        path=pdf_path,
        media_type="application/pdf",
        filename=clean_fn,
        content_disposition_type="inline",
    )



