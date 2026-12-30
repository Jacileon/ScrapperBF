#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/ci_state.py
===================
Persistance de l'ÉTAT du pipeline (base SQLite de travail) dans R2, pour les
exécutions sur un runner ÉPHÉMÈRE (GitHub Actions). Sans cela, chaque passe
repartirait d'une base vide et perdrait les liaisons inter-bulletins
(link_avis_resultats, agrégats entreprises…).

  - pull : télécharge l'état depuis R2 vers le fichier local (no-op si absent,
           la 1re passe démarre alors sur la base versionnée / vide).
  - push : téléverse l'état local vers R2 en fin de passe.

Clé R2 de l'état : « state/marches_publics_burkina.db » (hors arborescence des
bulletins). Les secrets R2 viennent de l'environnement (jamais codés en dur).

Usage :
    python scripts/ci_state.py pull
    python scripts/ci_state.py push
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

DB_LOCAL = BASE / "marches_publics_burkina.db"
STATE_KEY = "state/marches_publics_burkina.db"


def _client():
    try:
        from backend import r2_storage as r2
    except Exception as e:  # noqa: BLE001
        print(f"[ci_state] r2_storage indisponible : {e}")
        return None
    if not r2.available():
        print("[ci_state] R2 non configuré — étape ignorée.")
        return None
    return r2


def pull() -> int:
    r2 = _client()
    if r2 is None:
        return 0
    if not r2.object_exists(STATE_KEY):
        print("[ci_state] aucun état distant — démarrage sur la base locale/vide.")
        return 0
    s3 = r2._client()  # noqa: SLF001 — réutilise le client mémoïsé
    try:
        s3.download_file(r2._cfg.R2_BUCKET, STATE_KEY, str(DB_LOCAL))  # noqa: SLF001
        mo = DB_LOCAL.stat().st_size / (1024 ** 2)
        print(f"[ci_state] état restauré depuis R2 ({mo:.1f} Mo).")
        return 1
    except Exception as e:  # noqa: BLE001
        print(f"[ci_state] échec pull : {type(e).__name__} {e}", file=sys.stderr)
        return -1


def _checkpoint_and_check_db(db_path: Path) -> bool:
    """Checkpoint WAL et vérifie que la base locale contient au moins 1 avis avant push."""
    con = sqlite3.connect(str(db_path), timeout=30)
    try:
        con.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        has_tbl = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='annonces_avis'"
        ).fetchone()
        if not has_tbl:
            print("[ci_state] refus de push : table annonces_avis absente.", file=sys.stderr)
            return False
        cnt = con.execute("SELECT COUNT(*) FROM annonces_avis").fetchone()[0]
        if cnt == 0:
            print("[ci_state] refus de push : annonces_avis vide (protection anti-écrasement R2).", file=sys.stderr)
            return False
        return True
    except Exception as e:  # noqa: BLE001
        print(f"[ci_state] échec vérification/checkpoint SQLite : {type(e).__name__} {e}", file=sys.stderr)
        return False
    finally:
        con.close()


def push() -> int:
    r2 = _client()
    if r2 is None:
        return 0
    if not DB_LOCAL.is_file():
        print("[ci_state] pas de base locale à pousser.")
        return 0
    if not _checkpoint_and_check_db(DB_LOCAL):
        return -1
    if r2.upload_file(DB_LOCAL, STATE_KEY, force=True):
        mo = DB_LOCAL.stat().st_size / (1024 ** 2)
        print(f"[ci_state] état sauvegardé dans R2 ({mo:.1f} Mo).")
        return 1
    print("[ci_state] échec push.", file=sys.stderr)
    return -1


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in ("pull", "push"):
        print("usage: ci_state.py [pull|push]", file=sys.stderr)
        return 2
    return 0 if (pull() if sys.argv[1] == "pull" else push()) >= 0 else 1


if __name__ == "__main__":
    sys.exit(main())
