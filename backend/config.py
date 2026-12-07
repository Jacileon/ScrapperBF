#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backend/config.py
=================
Configuration centrale du SaaS Veille BF. Tout est pilotable par variables
d'environnement (voir .env.example). Des valeurs de secours raisonnables sont
fournies pour le développement local.
"""

import os
import secrets
from pathlib import Path

# Racine du projet (…/ScrapperBF)
BASE_DIR = Path(__file__).resolve().parent.parent

# --- Chargement du fichier .env en local ---
# En prod (Vercel), aucun .env n'est présent : les vraies variables d'environnement
# de la plateforme sont utilisées. load_dotenv n'écrase pas une variable déjà définie.
try:
    from dotenv import load_dotenv
    load_dotenv(BASE_DIR / ".env", override=False)
except Exception:
    pass

# --- Base de données ---
# Postgres (Supabase) en production/SaaS : chaîne de connexion libpq ou URI.
#   ex : postgresql://user:pwd@host:6543/postgres?sslmode=require
# Fournie par VEILLEBF_DATABASE_URL (ou DATABASE_URL). Si absente, on retombe
# sur la base SQLite locale (pipeline / dev hors-ligne).
DATABASE_URL = os.getenv("VEILLEBF_DATABASE_URL") or os.getenv("DATABASE_URL", "")
# Base SQLite historique (pipeline d'ingestion + repli dev si DATABASE_URL vide).
DB_PATH = Path(os.getenv("VEILLEBF_DB", BASE_DIR / "marches_publics_burkina.db"))

# --- Dossier du front statique ---
WEB_DIR = Path(os.getenv("VEILLEBF_WEB_DIR", BASE_DIR / "web" / "app"))

# --- Sécurité / JWT ---
# Si VEILLEBF_JWT_SECRET n'est pas défini, génère et persiste un secret aléatoire local (64 octets).
def _load_or_create_secret() -> str:
    env_sec = os.getenv("VEILLEBF_JWT_SECRET", "").strip()
    if env_sec and "CHANGEZ-MOI" not in env_sec:
        return env_sec
    key_file = BASE_DIR / ".vbf_secret.key"
    try:
        if key_file.exists():
            val = key_file.read_text(encoding="utf-8").strip()
            if len(val) >= 32:
                return val
        val = secrets.token_urlsafe(64)
        key_file.write_text(val, encoding="utf-8")
        try:
            os.chmod(key_file, 0o600)
        except Exception:
            pass
        return val
    except Exception:
        return secrets.token_urlsafe(64)

JWT_SECRET = _load_or_create_secret()
JWT_ALGO = "HS256"
JWT_TTL_SECONDS = int(os.getenv("VEILLEBF_JWT_TTL", str(60 * 60 * 24 * 7)))  # 7 jours

# Nom du cookie de session et options
SESSION_COOKIE = "veillebf_session"
# Secure=True exige HTTPS. En prod (URL publique https) on l'active par défaut ;
# en dev local (http) il reste désactivé pour que le cookie de session passe.
_default_cookie_secure = "1" if os.getenv("VEILLEBF_PUBLIC_URL", "http://").lower().startswith("https") else "0"
COOKIE_SECURE = os.getenv("VEILLEBF_COOKIE_SECURE", _default_cookie_secure) == "1"
COOKIE_SAMESITE = os.getenv("VEILLEBF_COOKIE_SAMESITE", "lax")

# --- URL publique (pour les retours de paiement) ---
PUBLIC_URL = os.getenv("VEILLEBF_PUBLIC_URL", "http://127.0.0.1:8000")

# --- CORS ---
# Liste d'origines séparées par des virgules. Jamais "*" avec cookies.
_cors = os.getenv("VEILLEBF_CORS_ORIGINS", PUBLIC_URL)
CORS_ORIGINS = [o.strip() for o in _cors.split(",") if o.strip() and o.strip() != "*"]

# --- Fournisseur de paiement ---
# "leekpay" (Mobile Money & Carte), "sandbox" (simulation), "manual" (activation manuelle).
PAYMENT_PROVIDER = os.getenv("VEILLEBF_PAYMENT_PROVIDER", "leekpay").lower()

# LeekPay (Agrégateur Mobile Money Orange / Moov / Wave / Carte)
# IMPORTANT : ne JAMAIS coder les clés en dur ici. Elles viennent uniquement de
# l'environnement (.env en local, variables d'environnement Vercel en prod).
LEEKPAY_PUBLIC_KEY = os.getenv("LEEKPAY_PUBLIC_KEY", "")
LEEKPAY_SECRET_KEY = os.getenv("LEEKPAY_SECRET_KEY", "")
LEEKPAY_WEBHOOK_SECRET = os.getenv("LEEKPAY_WEBHOOK_SECRET", "")
LEEKPAY_BASE_URL = os.getenv("LEEKPAY_BASE_URL", "https://leekpay.fr").rstrip("/")

# Clés du fournisseur générique (compatibilité)
PROVIDER_API_KEY = os.getenv("VEILLEBF_PROVIDER_API_KEY", LEEKPAY_SECRET_KEY)
PROVIDER_SITE_ID = os.getenv("VEILLEBF_PROVIDER_SITE_ID", LEEKPAY_PUBLIC_KEY)
PROVIDER_SECRET = os.getenv("VEILLEBF_PROVIDER_SECRET", LEEKPAY_WEBHOOK_SECRET)

# --- Divers ---
IS_DEV = os.getenv("VEILLEBF_ENV", "dev").lower() in ("dev", "development", "local")

# --- Supabase Auth (OAuth Google & gestion de session) ---
SUPABASE_URL = os.getenv("SUPABASE_URL", "https://xuuxlgfarskzrttugrkh.supabase.co").rstrip("/")
SUPABASE_ANON_KEY = os.getenv("SUPABASE_ANON_KEY", "").strip()
SUPABASE_JWT_SECRET = os.getenv("SUPABASE_JWT_SECRET", "").strip()

# --- Supabase Storage (hébergement des PDF officiels des bulletins) ---
# Les PDF (telechargements_pdf/, ~114 Mo) ne sont pas déployés sur Vercel. En
# prod, la route /bulletins_pdf les récupère depuis un bucket PRIVÉ Supabase
# Storage, en streaming via la clé service_role (jamais exposée au client — le
# gating Entreprise reste appliqué côté app). Non configuré => repli local seul.
SUPABASE_SERVICE_KEY = os.getenv("SUPABASE_SERVICE_KEY", "").strip()
BULLETINS_PDF_BUCKET = os.getenv("VEILLEBF_PDF_BUCKET", "bulletins-pdf").strip()

# --- Administrateurs ---
# Ces adresses sont automatiquement promues au rôle "admin" à la connexion.
# Surchargeable via VEILLEBF_ADMIN_EMAILS (liste séparée par des virgules).
_DEFAULT_ADMIN_EMAILS = "jacileonayedji@gmail.com"
ADMIN_EMAILS = {
    e.strip().lower()
    for e in os.getenv("VEILLEBF_ADMIN_EMAILS", _DEFAULT_ADMIN_EMAILS).split(",")
    if e.strip()
}
