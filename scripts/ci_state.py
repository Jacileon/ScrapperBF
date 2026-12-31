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

import datetime
import os
import sqlite3
import sys
import time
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


def _quick_check_db(db_path: Path) -> bool:
    """Vérifie l'intégrité SQLite via PRAGMA quick_check."""
    con = sqlite3.connect(str(db_path), timeout=30)
    try:
        row = con.execute("PRAGMA quick_check;").fetchone()
        ok = bool(row and str(row[0]).lower() == "ok")
        if not ok:
            print(f"[ci_state] PRAGMA quick_check invalide sur {db_path.name} : {row}", file=sys.stderr)
        return ok
    except Exception as e:  # noqa: BLE001
        print(f"[ci_state] échec PRAGMA quick_check sur {db_path.name} : {type(e).__name__} {e}", file=sys.stderr)
        return False
    finally:
        con.close()


def _remove_wal_sidecars(db_path: Path) -> None:
    """Supprime les fichiers -wal/-shm résiduels pour éviter la corruption après remplacement."""
    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(db_path) + suffix)
        try:
            if sidecar.exists():
                sidecar.unlink()
        except Exception as e:  # noqa: BLE001
            print(f"[ci_state] impossible de supprimer {sidecar.name} : {e}", file=sys.stderr)


def pull() -> int:
    r2 = _client()
    if r2 is None:
        return 0
    s3 = r2._client()  # noqa: SLF001 — réutilise le client mémoïsé
    tmp = DB_LOCAL.with_suffix(".db.tmp")
    try:
        DB_LOCAL.parent.mkdir(parents=True, exist_ok=True)
        s3.download_file(r2._cfg.R2_BUCKET, STATE_KEY, str(tmp))  # noqa: SLF001
    except Exception as e:  # noqa: BLE001
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
        code = ""
        resp = getattr(e, "response", None)
        if isinstance(resp, dict):
            code = str((resp.get("Error") or {}).get("Code") or "")
        if code in ("404", "NoSuchKey", "NotFound"):
            print("[ci_state] aucun état distant (404) — démarrage sur la base locale/vide.")
            return 0
        print(f"[ci_state] échec pull : {type(e).__name__} {e}", file=sys.stderr)
        return -1

    if not tmp.is_file() or tmp.stat().st_size <= 0 or not _quick_check_db(tmp):
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
        print("[ci_state] état distant téléchargé invalide ou corrompu — abandon pull.", file=sys.stderr)
        return -1

    _remove_wal_sidecars(DB_LOCAL)
    os.replace(tmp, DB_LOCAL)
    mo = DB_LOCAL.stat().st_size / (1024 ** 2)
    print(f"[ci_state] état restauré et vérifié depuis R2 ({mo:.1f} Mo).")
    return 1


def _checkpoint_and_check_db(db_path: Path) -> bool:
    """Checkpoint WAL strict, quick_check et vérification non-vide avant push."""
    con = sqlite3.connect(str(db_path), timeout=30)
    try:
        ck = None
        for attempt in range(1, 6):
            ck = con.execute("PRAGMA wal_checkpoint(TRUNCATE);").fetchone()
            if ck is None or ck[0] == 0:
                break
            print(f"[ci_state] wal_checkpoint occupé (busy={ck[0]}, essai {attempt}/5)...", file=sys.stderr)
            if attempt < 5:
                time.sleep(min(attempt, 4))
        if ck is not None and ck[0] != 0:
            print(f"[ci_state] refus de push : wal_checkpoint occupé (busy={ck[0]}).", file=sys.stderr)
            return False
        qc = con.execute("PRAGMA quick_check;").fetchone()
        if not qc or str(qc[0]).lower() != "ok":
            print(f"[ci_state] refus de push : PRAGMA quick_check invalide ({qc}).", file=sys.stderr)
            return False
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


def _backup_remote_state(r2) -> None:
    """Archive la base distante actuelle avant écrasement (non bloquant)."""
    try:
        s3 = r2._client()  # noqa: SLF001
        if s3 is None or not hasattr(s3, "copy_object"):
            return
        if not r2.object_exists(STATE_KEY):
            return
        ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d_%H%M")
        bkey = f"state/backups/marches_publics_burkina_{ts}.db"
        s3.copy_object(
            Bucket=r2._cfg.R2_BUCKET,  # noqa: SLF001
            CopySource={"Bucket": r2._cfg.R2_BUCKET, "Key": STATE_KEY},  # noqa: SLF001
            Key=bkey,
        )
        print(f"[ci_state] backup distant créé : {bkey}")
    except Exception as e:  # noqa: BLE001
        print(f"[ci_state] backup distant ignoré : {type(e).__name__} {e}", file=sys.stderr)


def push() -> int:
    r2 = _client()
    if r2 is None:
        return 0
    if not DB_LOCAL.is_file():
        print("[ci_state] pas de base locale à pousser.")
        return 0
    if not _checkpoint_and_check_db(DB_LOCAL):
        return -1
    _backup_remote_state(r2)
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
