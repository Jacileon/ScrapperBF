#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/tools/upload_bulletins_to_r2.py
=======================================
Téléverse les PDF officiels des bulletins (telechargements_pdf/*.pdf, ~1,67 Go)
dans un bucket PRIVÉ Cloudflare R2. La prod les sert ensuite via des URLs
présignées (route /bulletins_pdf, gating Entreprise conservé).

Sécurité : les clés R2 ne sont JAMAIS codées en dur — lues depuis l'environnement.
Ne jamais committer ces clés.

Pré-requis :
    pip install boto3
    variables d'environnement :
        R2_ACCOUNT_ID         identifiant de compte Cloudflare (sous-domaine R2)
        R2_ACCESS_KEY_ID      Access Key du token R2
        R2_SECRET_ACCESS_KEY  Secret du token R2
        R2_BUCKET             optionnel (défaut: bulletins-pdf)

Usage (PowerShell) :
    $env:R2_ACCOUNT_ID="..."; $env:R2_ACCESS_KEY_ID="..."; $env:R2_SECRET_ACCESS_KEY="..."
    python scripts/tools/upload_bulletins_to_r2.py            # tout, reprise auto
    python scripts/tools/upload_bulletins_to_r2.py --dry-run
    python scripts/tools/upload_bulletins_to_r2.py --force    # ré-uploade même si présent
    python scripts/tools/upload_bulletins_to_r2.py --only 4547
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
PDF_DIR = BASE / "telechargements_pdf"

ACCOUNT = os.getenv("R2_ACCOUNT_ID", "").strip()
ACCESS = os.getenv("R2_ACCESS_KEY_ID", "").strip()
SECRET = os.getenv("R2_SECRET_ACCESS_KEY", "").strip()
BUCKET = os.getenv("R2_BUCKET", "bulletins-pdf").strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true", help="Ré-uploade même si l'objet existe déjà.")
    ap.add_argument("--only", help="N'envoyer que les fichiers dont le nom contient ce texte.")
    args = ap.parse_args()

    if not (ACCOUNT and ACCESS and SECRET):
        print("ERREUR : définissez R2_ACCOUNT_ID, R2_ACCESS_KEY_ID et "
              "R2_SECRET_ACCESS_KEY dans l'environnement.", file=sys.stderr)
        return 2
    if not PDF_DIR.is_dir():
        print(f"ERREUR : dossier introuvable : {PDF_DIR}", file=sys.stderr)
        return 2

    try:
        import boto3  # noqa: WPS433
        from botocore.config import Config
    except ImportError:
        print("ERREUR : boto3 requis -> pip install boto3", file=sys.stderr)
        return 2

    files = sorted(PDF_DIR.glob("*.pdf"))
    if args.only:
        files = [p for p in files if args.only in p.name]
    total = len(files)
    size_go = sum(p.stat().st_size for p in files) / (1024 ** 3)
    print(f"{total} PDF ({size_go:.2f} Go) -> bucket R2 « {BUCKET} ».")
    if args.dry_run:
        for p in files[:10]:
            print("  (dry-run)", p.name)
        print("  … (dry-run, rien envoyé)")
        return 0

    s3 = boto3.client(
        "s3",
        endpoint_url=f"https://{ACCOUNT}.r2.cloudflarestorage.com",
        aws_access_key_id=ACCESS,
        aws_secret_access_key=SECRET,
        region_name="auto",
        config=Config(retries={"max_attempts": 3, "mode": "standard"}),
    )

    # Bucket (ignore si déjà présent).
    try:
        s3.create_bucket(Bucket=BUCKET)
        print(f"[bucket] créé : {BUCKET}")
    except Exception as e:  # noqa: BLE001
        print(f"[bucket] (déjà présent ou non créable ici) {type(e).__name__}")

    def exists(key: str) -> bool:
        try:
            s3.head_object(Bucket=BUCKET, Key=key)
            return True
        except Exception:
            return False

    ok = skipped = failed = 0
    for i, p in enumerate(files, 1):
        key = p.name
        mo = p.stat().st_size / (1024 ** 2)
        print(f"  [{i}/{total}] {key} ({mo:.1f} Mo) … ", end="", flush=True)
        if not args.force and exists(key):
            skipped += 1
            print("déjà présent", flush=True)
        else:
            try:
                s3.upload_file(str(p), BUCKET, key,
                               ExtraArgs={"ContentType": "application/pdf"})
                ok += 1
                print("OK", flush=True)
            except Exception as e:  # noqa: BLE001
                failed += 1
                print(f"ÉCHEC: {type(e).__name__} {e}", flush=True)
        if i % 25 == 0 or i == total:
            print(f"  --- {i}/{total} (envoyés {ok}, déjà là {skipped}, échecs {failed}) ---", flush=True)

    print(f"Terminé : {ok} envoyés, {skipped} déjà présents, {failed} échecs sur {total}.")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
