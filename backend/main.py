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
import os
from datetime import datetime
from urllib.parse import quote, unquote

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.config import CORS_ORIGINS, PUBLIC_URL, WEB_DIR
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
    "quotidien-dgcmef": "quotidien-dgcmef",
    "estimation-prix-marches": "estimation-prix-marches",
    "glossaire-marches-publics": "glossaire-marches-publics",
    "connexion": "login",
    "inscription": "register",
    "mot-de-passe-oublie": "forgot-password",
    "auth-callback": "auth-callback",
}

PROTECTED_ROUTES = {
    "tableau-de-bord": "dashboard",
    "marches": "markets",
    "communiques": "communiques",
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


# ----------------- SEO : robots, sitemap, llms, IndexNow (pages publiques uniquement) -----------------
CANONICAL_PUBLIC_URL = "https://veillebf.site"
INDEXNOW_KEY = os.getenv("VEILLEBF_INDEXNOW_KEY", "8f4e2b9c7a1d6035e8b4c2a9f1d7306e").strip()


def _public_base(request: Request) -> str:
    """Origine canonique publique : garantit https://veillebf.site en production sans fuite .vercel.app."""
    host = (request.headers.get("host") or "").split(":")[0].strip().lower()
    if host in ("127.0.0.1", "localhost"):
        proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").split(",")[0].strip()
        raw_host = (request.headers.get("host") or "127.0.0.1:8000").strip()
        return f"{proto}://{raw_host}"
    pub = (PUBLIC_URL or "").strip().rstrip("/")
    if pub.startswith("https://") and "vercel.app" not in pub:
        return pub
    return CANONICAL_PUBLIC_URL


# Pages publiques indexables : (chemin canonique, changefreq, priorité). Aucune donnée gatée.
_SEO_PUBLIC_URLS = (
    ("/", "daily", "1.0"),
    ("/tarifs", "weekly", "0.9"),
    ("/quotidien-dgcmef", "daily", "0.9"),
    ("/estimation-prix-marches", "weekly", "0.8"),
    ("/glossaire-marches-publics", "monthly", "0.8"),
)

_AI_CRAWLERS = (
    "Googlebot",
    "Bingbot",
    "GPTBot",
    "OAI-SearchBot",
    "ChatGPT-User",
    "PerplexityBot",
    "ClaudeBot",
    "anthropic-ai",
    "Google-Extended",
    "Applebot-Extended",
)


@app.get("/robots.txt")
def robots_txt(request: Request):
    base = _public_base(request)
    # Chemins privés à ne jamais indexer (routes applicatives + auth + admin + API + assets données)
    disallow = sorted({f"/{slug}" for slug in PROTECTED_ROUTES})
    disallow += [
        "/admin", "/connexion", "/inscription", "/mot-de-passe-oublie", "/auth-callback",
        "/api/", "/assets/data", "/bulletins_pdf/",
    ]
    disallow = sorted(set(disallow))
    allow_public = [
        "Allow: /$",
        "Allow: /accueil",
        "Allow: /offres",
        "Allow: /tarifs",
        "Allow: /quotidien-dgcmef",
        "Allow: /estimation-prix-marches",
        "Allow: /glossaire-marches-publics",
        "Allow: /llms.txt",
        "Allow: /llms-full.txt",
    ]
    disallow_lines = [f"Disallow: {p}" for p in disallow]
    lines = ["User-agent: *", *allow_public, *disallow_lines]
    for bot in _AI_CRAWLERS:
        lines += ["", f"User-agent: {bot}", *allow_public, *disallow_lines]
    lines += ["", f"Sitemap: {base}/sitemap.xml", ""]
    return PlainTextResponse("\n".join(lines), media_type="text/plain; charset=utf-8")


@app.get("/sitemap.xml")
def sitemap_xml(request: Request):
    base = _public_base(request)
    today = datetime.now().strftime("%Y-%m-%d")
    entries = "".join(
        f"<url><loc>{base}{path}</loc><lastmod>{today}</lastmod>"
        f"<changefreq>{freq}</changefreq><priority>{prio}</priority></url>"
        for path, freq, prio in _SEO_PUBLIC_URLS
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f"{entries}</urlset>"
    )
    return Response(content=xml, media_type="application/xml; charset=utf-8")


@app.get("/llms.txt")
def llms_txt(request: Request):
    llms_file = WEB_DIR / "llms.txt"
    if llms_file.is_file():
        return PlainTextResponse(llms_file.read_text(encoding="utf-8"), media_type="text/plain; charset=utf-8")
    base = _public_base(request)
    body = f"""# Veille BF

> Plateforme de veille des marchés publics du Burkina Faso : appels d'offres DGCMEF, ARCOP, sociétés d'État et bailleurs internationaux, actualisés chaque jour.

## Pages publiques
- [Accueil]({base}/)
- [Quotidien DGCMEF]({base}/quotidien-dgcmef)
- [Estimation de prix & Résultats]({base}/estimation-prix-marches)
- [Glossaire des marchés publics]({base}/glossaire-marches-publics)
- [Offres & tarifs]({base}/tarifs)
- [Documentation complète IA]({base}/llms-full.txt)
"""
    return PlainTextResponse(body, media_type="text/plain; charset=utf-8")


@app.get("/llms-full.txt")
def llms_full_txt(request: Request):
    llms_full_file = WEB_DIR / "llms-full.txt"
    if llms_full_file.is_file():
        return PlainTextResponse(llms_full_file.read_text(encoding="utf-8"), media_type="text/plain; charset=utf-8")
    raise HTTPException(status_code=404, detail="Introuvable")


@app.get(f"/{INDEXNOW_KEY}.txt")
def indexnow_key_txt():
    key_file = WEB_DIR / f"{INDEXNOW_KEY}.txt"
    if key_file.is_file():
        return PlainTextResponse(key_file.read_text(encoding="utf-8").strip(), media_type="text/plain; charset=utf-8")
    return PlainTextResponse(INDEXNOW_KEY, media_type="text/plain; charset=utf-8")


@app.get("/manifest.webmanifest")
def pwa_manifest():
    mf = WEB_DIR / "manifest.webmanifest"
    if mf.is_file():
        return Response(
            content=mf.read_text(encoding="utf-8"),
            media_type="application/manifest+json; charset=utf-8",
            headers={"Cache-Control": "public, max-age=3600"},
        )
    raise HTTPException(status_code=404, detail="Manifest introuvable")


@app.get("/sw.js")
def pwa_service_worker():
    sw = WEB_DIR / "sw.js"
    if sw.is_file():
        return Response(
            content=sw.read_text(encoding="utf-8"),
            media_type="application/javascript; charset=utf-8",
            headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
        )
    raise HTTPException(status_code=404, detail="Service Worker introuvable")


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


def _r2_presigned_url(key_name: str, expires: int | None = None) -> str | None:
    """Génère une URL GET présignée (AWS SigV4) vers un objet du bucket PRIVÉ
    Cloudflare R2, valable `expires` secondes. 100 % stdlib (aucune dépendance
    ajoutée à la fonction Vercel). Les clés restent côté serveur ; seule l'URL
    courte est renvoyée au client. None si R2 n'est pas configuré."""
    from backend.config import (R2_ACCESS_KEY_ID, R2_ACCOUNT_ID, R2_BUCKET,
                                R2_SECRET_ACCESS_KEY, R2_URL_TTL, r2_configured)
    if not r2_configured():
        return None
    import datetime as _dt
    import hashlib
    import hmac
    import urllib.parse

    expires = expires or R2_URL_TTL
    host = f"{R2_ACCOUNT_ID}.r2.cloudflarestorage.com"
    region, service = "auto", "s3"
    now = _dt.datetime.now(_dt.timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    datestamp = now.strftime("%Y%m%d")
    # URI canonique : /<bucket>/<clé>, chaque segment encodé (slashs préservés).
    canonical_uri = "/" + urllib.parse.quote(R2_BUCKET, safe="") + "/" + urllib.parse.quote(key_name.lstrip("/"), safe="/")
    scope = f"{datestamp}/{region}/{service}/aws4_request"
    qp = {
        "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
        "X-Amz-Credential": f"{R2_ACCESS_KEY_ID}/{scope}",
        "X-Amz-Date": amz_date,
        "X-Amz-Expires": str(expires),
        "X-Amz-SignedHeaders": "host",
    }
    canonical_qs = "&".join(
        f"{urllib.parse.quote(k, safe='')}={urllib.parse.quote(v, safe='')}"
        for k, v in sorted(qp.items())
    )
    canonical_request = "\n".join([
        "GET", canonical_uri, canonical_qs, f"host:{host}\n", "host", "UNSIGNED-PAYLOAD",
    ])
    string_to_sign = "\n".join([
        "AWS4-HMAC-SHA256", amz_date, scope,
        hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
    ])

    def _hmac(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

    k_date = _hmac(("AWS4" + R2_SECRET_ACCESS_KEY).encode("utf-8"), datestamp)
    k_region = _hmac(k_date, region)
    k_service = _hmac(k_region, service)
    k_signing = _hmac(k_service, "aws4_request")
    signature = hmac.new(k_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"https://{host}{canonical_uri}?{canonical_qs}&X-Amz-Signature={signature}"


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

    # FastAPI décode déjà `filename` : ne pas double-décoder avec unquote().
    clean_fn = filename.strip()
    if (
        not clean_fn
        or "/" in clean_fn
        or "\\" in clean_fn
        or ".." in clean_fn
        or not clean_fn.lower().endswith(".pdf")
    ):
        raise HTTPException(status_code=404, detail="Bulletin PDF introuvable.")
    pdf_path = (PDF_DIR / clean_fn).resolve()

    # Contrôle de sécurité contre le directory traversal (sans exiger que le
    # fichier existe en local : en prod il est servi depuis Cloudflare R2).
    if not pdf_path.is_relative_to(PDF_DIR.resolve()):
        raise HTTPException(status_code=404, detail="Bulletin PDF introuvable.")

    b_year, b_month, b_date = _lookup_bulletin_date(clean_fn)

    # Règle de téléchargement des PDF officiels : réservé à l'offre ENTREPRISE.
    #   - Gratuit : ni texte intégral, ni PDF ;
    #   - Pro     : lecture du texte intégral (avis + communiqués), PAS le PDF ;
    #   - Entreprise : lecture du texte intégral + téléchargement du PDF officiel.
    user_plan = plan_of(user)
    if not plan_at_least(user_plan, "entreprise"):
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
                "plan_requis": "entreprise",
                "plan_actuel": user_plan,
                "message": (
                    "Le téléchargement des PDF officiels des bulletins est réservé à l'offre Entreprise. "
                    "L'offre Pro donne accès au texte intégral de chaque avis et communiqué, "
                    "mais pas au téléchargement du PDF."
                ),
            },
        )

    # Service du contenu :
    #   - en local (dev) : le fichier est sur le disque -> FileResponse ;
    #   - en prod : le dossier n'est pas déployé -> redirection vers une URL
    #     présignée Cloudflare R2 (téléchargement direct user↔R2, egress gratuit,
    #     URL à durée de vie courte ; le gating Entreprise a déjà été vérifié).
    if pdf_path.is_file():
        return FileResponse(
            path=pdf_path,
            media_type="application/pdf",
            filename=clean_fn,
            content_disposition_type="inline",
        )

    try:
        from backend import r2_storage as _r2_mod
        if _r2_mod.available():
            st = _r2_mod.object_status(clean_fn)
            if st == "missing":
                raise HTTPException(status_code=404, detail="Bulletin PDF introuvable.")
    except HTTPException:
        raise
    except Exception:
        pass

    signed = _r2_presigned_url(clean_fn)
    if signed:
        return RedirectResponse(
            url=signed,
            status_code=307,
            headers={"Cache-Control": "private, no-store"},
        )

    raise HTTPException(status_code=404, detail="Bulletin PDF introuvable.")



