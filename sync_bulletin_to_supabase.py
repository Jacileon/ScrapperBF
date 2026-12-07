#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sync_bulletin_to_supabase.py
============================
Synchronisation INCRÉMENTALE et CIBLÉE d'UN bulletin : pousse les lignes de
contenu (avis, lots, résultats, soumissionnaires, communiqués, entreprises
référencées) de la base SQLite locale vers Supabase (Postgres), en UPSERT.

Garde-fous (critiques) :
  - Ensemble de tables FIXE et limité au CONTENU. Les tables SaaS
    (users, subscriptions, payments, alertes, api_keys, …) ne sont JAMAIS
    listées : impossible de les toucher.
  - Schéma introspecté à l'exécution (colonnes, types, clé primaire, identité) :
    rien de codé en dur, aucune dépendance à un DDL figé.
  - UPSERT « ON CONFLICT (pk) DO UPDATE » : met bien à jour les colonnes de
    contenu existantes (dont criteres_eligibilite), contrairement au migrateur
    initial (DO NOTHING).
  - Repli ligne par ligne via SAVEPOINT : une ligne fautive est sautée sans
    casser le lot.
  - Idempotent et transactionnel (un seul commit en fin).

Secret : la connexion vient de PG_DSN (environnement), jamais codée en dur.

Usage :
    $env:PG_DSN = "host=... port=5432 user=postgres.<ref> password=<pwd> dbname=postgres sslmode=require"
    python sync_bulletin_to_supabase.py --bulletin 4547
    python sync_bulletin_to_supabase.py --bulletin 4547 --dry-run
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

BASE = Path(__file__).resolve().parent
SQLITE_PATH = BASE / "marches_publics_burkina.db"

# --- Tables de CONTENU autorisées, dans l'ordre sûr vis-à-vis des clés
# étrangères (parent avant enfant). AUCUNE table SaaS ici, par conception. ---
CONTENT_ORDER = [
    "annonces_avis",
    "detail_lots",
    "resultats_marches",
    "resultats_lots",
    "entreprises",
    "resultats_soumissionnaires",
    "communiques",
]

INT_TYPES = {"smallint", "integer", "bigint"}
FLOAT_TYPES = {"double precision", "real", "numeric"}


def coerce(val, t):
    if val is None or val == "":
        return None
    if t in INT_TYPES:
        if isinstance(val, bool):
            return int(val)
        if isinstance(val, int):
            return val
        try:
            return int(float(val))
        except (TypeError, ValueError):
            return None
    if t in FLOAT_TYPES:
        try:
            return float(val)
        except (TypeError, ValueError):
            return None
    return val


def pg_columns(pcur, table) -> Tuple[List[str], Dict[str, str], set]:
    """Renvoie (colonnes, {col: type_pg}, {colonnes_identité}) pour la table PG."""
    pcur.execute(
        """
        SELECT column_name, data_type, is_identity
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = %s
        ORDER BY ordinal_position
        """,
        (table,),
    )
    cols, types, identity = [], {}, set()
    for name, dtype, is_id in pcur.fetchall():
        cols.append(name)
        types[name] = dtype
        if is_id == "YES":
            identity.add(name)
    return cols, types, identity


def pg_primary_key(pcur, table) -> List[str]:
    pcur.execute(
        """
        SELECT a.attname
        FROM pg_index i
        JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey)
        WHERE i.indrelid = ('public.' || %s)::regclass AND i.indisprimary
        ORDER BY a.attnum
        """,
        (table,),
    )
    return [r[0] for r in pcur.fetchall()]


def sqlite_cols(scur, table) -> List[str]:
    scur.execute(f'PRAGMA table_info("{table}")')
    return [r[1] for r in scur.fetchall()]


def _ids(scur, sql, params) -> List:
    try:
        return [r[0] for r in scur.execute(sql, params).fetchall()]
    except Exception:
        return []


def _in_clause(col: str, values: List) -> Tuple[str, list]:
    """Clause « col IN (?,?,…) » SQLite ; vide -> condition fausse."""
    if not values:
        return "0=1", []
    marks = ",".join("?" for _ in values)
    return f"{col} IN ({marks})", list(values)


def compute_filters(scur, bulletin: str) -> Dict[str, Tuple[str, list]]:
    """WHERE SQLite par table pour ne retenir que les lignes du bulletin."""
    like = f"%{bulletin}%"
    annonce_ids = _ids(scur, "SELECT id FROM annonces_avis WHERE numero_bulletin LIKE ?", (like,))
    res_by_bull = _ids(scur, "SELECT id FROM resultats_marches WHERE bulletin LIKE ?", (like,))
    res_by_fk = _ids(
        scur,
        "SELECT id FROM resultats_marches WHERE " + _in_clause("annonce_avis_id", annonce_ids)[0],
        _in_clause("annonce_avis_id", annonce_ids)[1],
    ) if annonce_ids else []
    resultat_ids = sorted(set(res_by_bull) | set(res_by_fk))
    # entreprises référencées par les soumissionnaires de ce bulletin
    ent_names = _ids(
        scur,
        "SELECT DISTINCT nom_canonique FROM resultats_soumissionnaires WHERE "
        + _in_clause("resultat_id", resultat_ids)[0],
        _in_clause("resultat_id", resultat_ids)[1],
    ) if resultat_ids else []
    ent_names = [n for n in ent_names if n]

    f: Dict[str, Tuple[str, list]] = {}
    f["annonces_avis"] = ("numero_bulletin LIKE ?", [like])
    f["detail_lots"] = _in_clause("annonce_id", annonce_ids)
    f["resultats_marches"] = _in_clause("id", resultat_ids)
    f["resultats_lots"] = _in_clause("resultat_id", resultat_ids)
    f["resultats_soumissionnaires"] = _in_clause("resultat_id", resultat_ids)
    f["entreprises"] = _in_clause("nom_canonique", ent_names)
    f["communiques"] = ("numero_bulletin LIKE ?", [like])
    return f


def upsert_table(scur, pconn, pcur, table, where_sql, where_params, dry_run) -> int:
    scols = set(sqlite_cols(scur, table))
    if not scols:
        return 0
    pcols, ptypes, identity = pg_columns(pcur, table)
    pk = pg_primary_key(pcur, table)
    if not pk:
        print(f"  [{table}] pas de clé primaire PG détectée — ignoré.")
        return 0
    # Colonnes communes SQLite <-> Postgres, en respectant l'ordre PG.
    use = [c for c in pcols if c in scols]
    if not all(k in use for k in pk):
        print(f"  [{table}] clé primaire {pk} absente des colonnes communes — ignoré.")
        return 0

    rows = scur.execute(
        f'SELECT {",".join(chr(34)+c+chr(34) for c in use)} FROM "{table}" WHERE {where_sql}',
        where_params,
    ).fetchall()
    if not rows:
        print(f"  [{table}] 0 ligne.")
        return 0
    if dry_run:
        print(f"  [{table}] {len(rows)} ligne(s) (dry-run, rien écrit).")
        return len(rows)

    collist = ",".join(f'"{c}"' for c in use)
    overriding = " OVERRIDING SYSTEM VALUE" if (identity & set(use)) else ""
    set_cols = [c for c in use if c not in pk]
    conflict = ",".join(f'"{c}"' for c in pk)
    if set_cols:
        setclause = ",".join(f'"{c}"=EXCLUDED."{c}"' for c in set_cols)
        tail = f" ON CONFLICT ({conflict}) DO UPDATE SET {setclause}"
    else:
        tail = f" ON CONFLICT ({conflict}) DO NOTHING"

    placeholders = "(" + ",".join("%s" for _ in use) + ")"
    base_sql = f'INSERT INTO "{table}" ({collist}){overriding} VALUES {placeholders}{tail}'

    ok = 0
    for r in rows:
        vals = [coerce(r[i], ptypes[use[i]]) for i in range(len(use))]
        try:
            pcur.execute("SAVEPOINT sp")
            pcur.execute(base_sql, vals)
            pcur.execute("RELEASE SAVEPOINT sp")
            ok += 1
        except Exception as e:  # noqa: BLE001
            pcur.execute("ROLLBACK TO SAVEPOINT sp")
            print(f"  [{table}] ligne sautée : {type(e).__name__} {str(e)[:120]}")
    # Réalignement des séquences d'identité (id max).
    for idcol in (identity & set(use)):
        try:
            pcur.execute(
                f"SELECT setval(pg_get_serial_sequence('public.{table}', %s), "
                f"GREATEST((SELECT COALESCE(MAX(\"{idcol}\"),1) FROM \"{table}\"),1))",
                (idcol,),
            )
        except Exception:
            pass
    print(f"  [{table}] {ok}/{len(rows)} upsert.")
    return ok


def sync_bulletin(bulletin: str, dry_run: bool = False) -> int:
    """Synchronise le bulletin. Renvoie le nb de lignes upsert. No-op (0) si
    PG_DSN absent ou base SQLite introuvable."""
    dsn = os.environ.get("PG_DSN", "").strip()
    if not dsn:
        print("[sync Supabase] PG_DSN absent — étape ignorée.")
        return 0
    if not SQLITE_PATH.exists():
        print("[sync Supabase] base SQLite introuvable — étape ignorée.")
        return 0
    try:
        import psycopg2  # noqa: WPS433
    except Exception:
        print("[sync Supabase] psycopg2 requis -> pip install psycopg2-binary.")
        return 0

    sconn = sqlite3.connect(str(SQLITE_PATH))
    scur = sconn.cursor()
    pconn = psycopg2.connect(dsn)
    pconn.autocommit = False
    pcur = pconn.cursor()
    total = 0
    try:
        filters = compute_filters(scur, bulletin)
        print(f"[sync Supabase] bulletin {bulletin} ({'dry-run' if dry_run else 'écriture'}).")
        for table in CONTENT_ORDER:
            where_sql, where_params = filters[table]
            total += upsert_table(scur, pconn, pcur, table, where_sql, where_params, dry_run)
        if dry_run:
            pconn.rollback()
        else:
            pconn.commit()
    except Exception as e:  # noqa: BLE001
        pconn.rollback()
        print(f"[sync Supabase] échec, rollback : {type(e).__name__} {e}", file=sys.stderr)
        total = 0
    finally:
        try:
            pconn.close()
        except Exception:
            pass
        sconn.close()
    print(f"[sync Supabase] terminé : {total} ligne(s).")
    return total


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bulletin", required=True, help="Numéro de bulletin (ex. 4547).")
    ap.add_argument("--dry-run", action="store_true", help="Compte sans écrire.")
    args = ap.parse_args()
    sync_bulletin(args.bulletin, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
