#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/submit_indexnow.py
==========================
Soumet les URLs publiques canoniques de Veille BF à l'API IndexNow
(Bing, ChatGPT Search, Yandex, Seznam, Naver) après un déploiement.

Usage :
  python scripts/submit_indexnow.py
  python scripts/submit_indexnow.py --dry-run
"""

from __future__ import annotations

import argparse
import json
import os
import urllib.error
import urllib.request

SITE_HOST = os.getenv("VEILLEBF_HOST", "veillebf.site")
SITE_BASE = f"https://{SITE_HOST}"
INDEXNOW_KEY = os.getenv("VEILLEBF_INDEXNOW_KEY", "8f4e2b9c7a1d6035e8b4c2a9f1d7306e")

PUBLIC_URLS = [
    f"{SITE_BASE}/",
    f"{SITE_BASE}/tarifs",
    f"{SITE_BASE}/quotidien-dgcmef",
    f"{SITE_BASE}/estimation-prix-marches",
    f"{SITE_BASE}/glossaire-marches-publics",
    f"{SITE_BASE}/llms.txt",
    f"{SITE_BASE}/llms-full.txt",
]


def submit(dry_run: bool = False) -> int:
    payload = {
        "host": SITE_HOST,
        "key": INDEXNOW_KEY,
        "keyLocation": f"{SITE_BASE}/{INDEXNOW_KEY}.txt",
        "urlList": PUBLIC_URLS,
    }
    if dry_run:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    req = urllib.request.Request(
        "https://api.indexnow.org/indexnow",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            print(f"IndexNow HTTP {resp.status}: {len(PUBLIC_URLS)} URLs soumises.")
            return 0
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        print(f"IndexNow HTTP {exc.code}: {body}")
        return 1
    except Exception as exc:
        print(f"Erreur IndexNow: {exc}")
        return 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Soumission IndexNow pour Veille BF")
    parser.add_argument("--dry-run", action="store_true", help="Affiche le payload JSON sans l'envoyer")
    args = parser.parse_args()
    raise SystemExit(submit(dry_run=args.dry_run))
