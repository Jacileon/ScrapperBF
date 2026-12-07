#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/tools/upload_bulletins_to_supabase.py
=============================================
Téléverse les PDF officiels des bulletins (telechargements_pdf/*.pdf) dans un
bucket PRIVÉ Supabase Storage, pour qu'ils soient téléchargeables en prod
(Vercel ne déploie pas ce dossier de 114 Mo). La route /bulletins_pdf les sert
ensuite en streaming via la clé service_role, en conservant le gating Entreprise.

Sécurité : la clé service_role n'est JAMAIS codée en dur — elle est lue depuis
l'environnement. Ne jamais committer cette clé.

Pré-requis (variables d'environnement) :
    SUPABASE_URL            ex. https://xuuxlgfarskzrttugrkh.supabase.co
    SUPABASE_SERVICE_KEY    clé service_role (Dashboard > Project Settings > API)
    VEILLEBF_PDF_BUCKET     optionnel (défaut: bulletins-pdf)

Usage :
    # PowerShell : $env:SUPABASE_SERVICE_KEY="..."; python scripts/tools/upload_bulletins_to_supabase.py
    python scripts/tools/upload_bulletins_to_supabase.py --dry-run
    python scripts/tools/upload_bulletins_to_supabase.py --only 4547     # un seul bulletin
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
PDF_DIR = BASE / "telechargements_pdf"

SUPABASE_URL = (os.getenv("SUPABASE_URL", "") or "").rstrip("/")
SERVICE_KEY = os.getenv("SUPABASE_SERVICE_KEY", "").strip()
BUCKET = os.getenv("VEILLEBF_PDF_BUCKET", "bulletins-pdf").strip()


def _req(method: str, path: str, data: bytes | None = None, ctype: str | None = None):
    url = f"{SUPABASE_URL}{path}"
    headers = {"Authorization": f"Bearer {SERVICE_KEY}"}
    if ctype:
        headers["Content-Type"] = ctype
    r = urllib.request.Request(url, data=data, headers=headers, method=method)
    return urllib.request.urlopen(r, timeout=120)  # noqa: S310 (URL Supabase interne)


def ensure_bucket() -> None:
    """Crée le bucket PRIVÉ s'il n'existe pas (ignore l'erreur « déjà existant »)."""
    body = json.dumps({"id": BUCKET, "name": BUCKET, "public": False}).encode()
    try:
        _req("POST", "/storage/v1/bucket", body, "application/json")
        print(f"[bucket] créé : {BUCKET} (privé)")
    except urllib.error.HTTPError as e:
        msg = e.read().decode("utf-8", "replace")
        if e.code in (400, 409) and ("exist" in msg.lower() or "duplicate" in msg.lower()):
            print(f"[bucket] déjà présent : {BUCKET}")
        else:
            raise


def upload_one(p: Path) -> bool:
    obj = urllib.parse.quote(p.name)
    data = p.read_bytes()
    r = urllib.request.Request(
        f"{SUPABASE_URL}/storage/v1/object/{BUCKET}/{obj}",
        data=data,
        headers={
            "Authorization": f"Bearer {SERVICE_KEY}",
            "Content-Type": "application/pdf",
            "x-upsert": "true",
        },
        method="POST",
    )
    try:
        urllib.request.urlopen(r, timeout=180)  # noqa: S310
        return True
    except urllib.error.HTTPError as e:
        print(f"  ! échec {p.name}: HTTP {e.code} {e.read().decode('utf-8','replace')[:120]}")
        return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only", help="N'envoyer que le bulletin dont le nom contient ce numéro.")
    args = ap.parse_args()

    if not SUPABASE_URL or not SERVICE_KEY:
        print("ERREUR : définissez SUPABASE_URL et SUPABASE_SERVICE_KEY dans l'environnement.",
              file=sys.stderr)
        return 2
    if not PDF_DIR.is_dir():
        print(f"ERREUR : dossier introuvable : {PDF_DIR}", file=sys.stderr)
        return 2

    files = sorted(PDF_DIR.glob("*.pdf"))
    if args.only:
        files = [p for p in files if args.only in p.name]
    total = len(files)
    size_mo = sum(p.stat().st_size for p in files) / (1024 * 1024)
    print(f"{total} PDF à envoyer vers bucket « {BUCKET} » ({size_mo:.1f} Mo).")
    if args.dry_run:
        for p in files[:10]:
            print("  (dry-run)", p.name)
        print("  … (dry-run, rien envoyé)")
        return 0

    ensure_bucket()
    ok = 0
    for i, p in enumerate(files, 1):
        if upload_one(p):
            ok += 1
        if i % 25 == 0 or i == total:
            print(f"  {i}/{total} envoyés ({ok} ok)")
    print(f"Terminé : {ok}/{total} PDF dans le bucket « {BUCKET} ».")
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.exit(main())
