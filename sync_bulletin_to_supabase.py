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
    return [r[0] for r in scur.execute(sql, params).fetchall()]


def _bulletin_exact_variants(bulletin: str) -> List[str]:
    """Variantes exactes du libellé de bulletin (empêche 4552 de matcher 4552_bis ou 45520)."""
    import re
    s = re.sub(r"[\s()]+", "_", str(bulletin or "").strip()).strip("_")
    s = re.sub(r"^(?:quotidien_?)?n[°o]?_?", "", s, flags=re.IGNORECASE)
    s = re.sub(r"[^\dA-Za-z_]", "", s) or str(bulletin).strip()
    variants = [
        f"Quotidien N°{s}",
        f"Quotidien N° {s}",
        f"Quotidien n°{s}",
        f"Quotidien n° {s}",
        s,
    ]
    m_bis = re.match(r"^(\d+)_(bis|ter|quater)$", s, re.IGNORECASE)
    if m_bis:
        base, suf = m_bis.group(1), m_bis.group(2).lower()
        variants.extend([
            f"Quotidien N°{base} ({suf})",
            f"Quotidien N°{base}({suf})",
            f"Quotidien N°{base} {suf}",
            f"Quotidien N° {base} ({suf})",
            f"Quotidien N° {base} {suf}",
        ])
    return list(dict.fromkeys(variants))


def _in_clause(col: str, values: List) -> Tuple[str, list]:
    """Clause « col IN (?,?,…) » SQLite ; vide -> condition fausse."""
    if not values:
        return "0=1", []
    marks = ",".join("?" for _ in values)
    return f"{col} IN ({marks})", list(values)


def compute_filters(scur, bulletin: str) -> Dict[str, Tuple[str, list]]:
    """WHERE SQLite par table pour ne retenir que les lignes exactes du bulletin."""
    bvars = _bulletin_exact_variants(bulletin)
    b_sql, b_params = _in_clause("numero_bulletin", bvars)
    r_sql, r_params = _in_clause("bulletin", bvars)
    annonce_ids = _ids(scur, f"SELECT id FROM annonces_avis WHERE {b_sql}", tuple(b_params))
    res_by_bull = _ids(scur, f"SELECT id FROM resultats_marches WHERE {r_sql}", tuple(r_params))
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
    f["annonces_avis"] = (b_sql, b_params)
    f["detail_lots"] = _in_clause("annonce_id", annonce_ids)
    f["resultats_marches"] = _in_clause("id", resultat_ids)
    f["resultats_lots"] = _in_clause("resultat_id", resultat_ids)
    f["resultats_soumissionnaires"] = _in_clause("resultat_id", resultat_ids)
    f["entreprises"] = _in_clause("nom_canonique", ent_names)
    f["communiques"] = (b_sql, b_params)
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
        except Exception as e:
            print(f"  [{table}] réalignement séquence '{idcol}' ignoré : {e}")
    print(f"  [{table}] {ok}/{len(rows)} upsert.")
    return ok


def _sqlite_pk(scur, table: str) -> List[str]:
    scur.execute(f'PRAGMA table_info("{table}")')
    pks = [(r[5], r[1]) for r in scur.fetchall() if r[5] > 0]
    pks.sort()
    return [name for _, name in pks]


def _purge_stale_rest(sb_url: str, headers: dict, scur, filters: dict, bulletin: str, dry_run: bool) -> None:
    """Supprime en prod REST les avis/résultats de ce bulletin absents de SQLite (fantômes regex/doublons)."""
    from urllib.parse import quote as _q
    import requests
    get_hdrs = {"apikey": headers["apikey"], "Authorization": headers["Authorization"]}
    specs = [
        ("resultats_marches", "bulletin", [
            ("resultats_soumissionnaires", "resultat_id"),
            ("resultats_lots", "resultat_id"),
            ("resultats_marches", "id"),
        ]),
        ("annonces_avis", "numero_bulletin", [
            ("detail_lots", "annonce_id"),
            ("annonces_avis", "id"),
        ]),
    ]
    for main_tbl, bcol, del_targets in specs:
        where_sql, where_params = filters[main_tbl]
        local_ids = {r[0] for r in scur.execute(f'SELECT id FROM "{main_tbl}" WHERE {where_sql}', where_params).fetchall()}
        # Garde-fou anti-destruction massive : ne jamais purger toute la prod si la vue locale est vide.
        if not local_ids:
            print(f"  [purge REST] {main_tbl} ignoré : local_ids vide (protection anti-suppression prod).")
            continue
        try:
            bvars = _bulletin_exact_variants(bulletin)
            in_b = "(" + ",".join('"' + _q(str(v), safe="") + '"' for v in bvars) + ")"
            resp = requests.get(f"{sb_url}/rest/v1/{main_tbl}?{bcol}=in.{in_b}&select=id&limit=1000", headers=get_hdrs, timeout=20)
            if not resp.ok:
                print(f"  [purge REST] {main_tbl} GET HTTP {resp.status_code}: {resp.text[:120]}")
                continue
            prod_ids = {row["id"] for row in resp.json() if isinstance(row, dict) and row.get("id")}
        except Exception as e:
            print(f"  [purge REST] {main_tbl} erreur GET: {e}")
            continue
        stale = sorted(str(x) for x in (prod_ids - local_ids))
        if not stale:
            continue
        if dry_run:
            print(f"  [{main_tbl}] {len(stale)} fantôme(s) à purger (dry-run).")
            continue
        purged = 0
        for i in range(0, len(stale), 50):
            in_expr = "(" + ",".join('"' + _q(str(x), safe="") + '"' for x in stale[i : i + 50]) + ")"
            for dtbl, fk_col in del_targets:
                try:
                    rd = requests.delete(f"{sb_url}/rest/v1/{dtbl}?{fk_col}=in.{in_expr}", headers=get_hdrs, timeout=20)
                    if not rd.ok:
                        print(f"  [purge REST] {dtbl} HTTP {rd.status_code}: {rd.text[:120]}")
                except requests.RequestException as exc:
                    print(f"  [purge REST] {dtbl} erreur réseau: {exc}")
            purged += len(stale[i : i + 50])
        print(f"  [{main_tbl}] {purged} fantôme(s) purgé(s) en prod (REST).")


def _sync_via_rest(scur, bulletin: str, dry_run: bool = False) -> int:
    """Fallback via Supabase PostgREST (IPv4 HTTPS) si PG_DSN direct échoue (ex. DNS IPv6)."""
    try:
        from dotenv import load_dotenv
        load_dotenv(BASE / ".env", override=True)
    except Exception as e:
        print(f"[sync Supabase REST] dotenv non chargé ({e}).")
    sb_url = (os.environ.get("SUPABASE_URL") or os.environ.get("NEXT_PUBLIC_SUPABASE_URL") or "").rstrip("/")
    sb_key = (os.environ.get("SUPABASE_SECRET_KEY") or os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not sb_url or not sb_key:
        print("[sync Supabase REST] SUPABASE_URL ou SUPABASE_SECRET_KEY absent — étape ignorée.")
        return 0
    import requests
    filters = compute_filters(scur, bulletin)
    headers = {
        "apikey": sb_key,
        "Authorization": f"Bearer {sb_key}",
        "Content-Type": "application/json",
        "Prefer": "resolution=merge-duplicates,return=minimal",
    }
    total = 0
    had_errors = False
    print(f"[sync Supabase REST] bulletin {bulletin} ({'dry-run' if dry_run else 'écriture'}).")
    _purge_stale_rest(sb_url, headers, scur, filters, bulletin, dry_run)
    for table in CONTENT_ORDER:
        cols = sqlite_cols(scur, table)
        pk = _sqlite_pk(scur, table)
        if not cols or not pk:
            continue
        where_sql, where_params = filters[table]
        rows = scur.execute(
            f'SELECT {",".join(chr(34)+c+chr(34) for c in cols)} FROM "{table}" WHERE {where_sql}',
            where_params,
        ).fetchall()
        if not rows:
            print(f"  [{table}] 0 ligne.")
            continue
        if dry_run:
            print(f"  [{table}] {len(rows)} ligne(s) (dry-run, rien écrit).")
            total += len(rows)
            continue
        payload = [{cols[i]: r[i] for i in range(len(cols))} for r in rows]
        if table in ("resultats_lots", "detail_lots"):
            import re as _re
            for row in payload:
                nl = row.get("numero_lot")
                if isinstance(nl, str):
                    m = _re.search(r"(\d+)", nl)
                    row["numero_lot"] = int(m.group(1)) if m else 1
                elif nl is not None and not isinstance(nl, int):
                    try:
                        row["numero_lot"] = int(nl)
                    except (TypeError, ValueError):
                        row["numero_lot"] = 1
        url = f"{sb_url}/rest/v1/{table}?on_conflict={','.join(pk)}"
        ok = 0
        skip_cols: set = set()
        max_attempts = max(10, len(cols) + 5)
        for i in range(0, len(payload), 50):
            batch = [{k: v for k, v in row.items() if k not in skip_cols} for row in payload[i : i + 50]]
            for _attempt in range(max_attempts):
                try:
                    resp = requests.post(url, headers=headers, json=batch, timeout=30)
                except requests.RequestException as exc:
                    import time as _t
                    if _attempt < max_attempts - 1:
                        _t.sleep(min(10, 2 ** min(_attempt, 3)))
                        continue
                    print(f"  [{table}] erreur réseau REST définitive: {exc}")
                    had_errors = True
                    break
                if resp.status_code in (200, 201, 204):
                    ok += len(batch)
                    break
                if resp.status_code in (429, 500, 502, 503, 504):
                    import time as _t
                    if _attempt < max_attempts - 1:
                        _t.sleep(min(10, 2 ** min(_attempt, 3)))
                        continue
                    print(f"  [{table}] erreur REST {resp.status_code} après retries: {resp.text[:160]}")
                    had_errors = True
                    break
                if resp.status_code == 400 and "PGRST204" in resp.text and "Could not find the '" in resp.text:
                    missing_col = resp.text.split("Could not find the '", 1)[1].split("'", 1)[0]
                    skip_cols.add(missing_col)
                    batch = [{k: v for k, v in row.items() if k not in skip_cols} for row in batch]
                    continue
                if resp.status_code == 409 and "23503" in resp.text and table == "resultats_marches":
                    # Fallback ligne par ligne si un annonce_avis_id est absent en prod
                    for single in batch:
                        try:
                            r1 = requests.post(url, headers=headers, json=[single], timeout=30)
                        except requests.RequestException as exc:
                            print(f"  [{table}] erreur réseau ligne {single.get('id')}: {exc}")
                            had_errors = True
                            continue
                        if r1.status_code in (200, 201, 204):
                            ok += 1
                        elif r1.status_code == 409 and "23503" in r1.text and single.get("annonce_avis_id"):
                            single_no_fk = {**single, "annonce_avis_id": None}
                            try:
                                r2 = requests.post(url, headers=headers, json=[single_no_fk], timeout=30)
                                if r2.status_code in (200, 201, 204):
                                    ok += 1
                                else:
                                    had_errors = True
                            except requests.RequestException as exc:
                                print(f"  [{table}] erreur réseau fallback FK {single.get('id')}: {exc}")
                                had_errors = True
                        else:
                            had_errors = True
                    break
                print(f"  [{table}] erreur REST {resp.status_code}: {resp.text[:160]}")
                had_errors = True
                break
        if ok < len(rows):
            had_errors = True
        print(f"  [{table}] {ok}/{len(rows)} upsert (REST).")
        total += ok
    print(f"[sync Supabase REST] terminé : {total} ligne(s){' (avec erreurs)' if had_errors else ''}.")
    if had_errors:
        return -1
    return total


def sync_bulletin(bulletin: str, dry_run: bool = False) -> int:
    """Synchronise le bulletin. Renvoie le nb de lignes upsert. Bascule sur
    Supabase REST (HTTPS) si PG_DSN est absent ou injoignable (ex. DNS IPv6)."""
    if not SQLITE_PATH.exists():
        print("[sync Supabase] base SQLite introuvable — étape ignorée.")
        return 0
    dsn = os.environ.get("PG_DSN", "").strip()
    sconn = sqlite3.connect(str(SQLITE_PATH))
    scur = sconn.cursor()

    pconn = None
    if dsn:
        try:
            import psycopg2  # noqa: WPS433
            pconn = psycopg2.connect(dsn)
        except Exception as e:
            print(f"[sync Supabase] PG_DSN indisponible ({e}), bascule vers REST HTTPS...")
            pconn = None

    if pconn is None:
        try:
            return _sync_via_rest(scur, bulletin, dry_run=dry_run)
        finally:
            sconn.close()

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
        total = -1
    finally:
        try:
            pconn.close()
        except Exception as e:
            print(f"[sync Supabase] fermeture connexion ignorée ({e}).")
        sconn.close()
    print(f"[sync Supabase] terminé : {total} ligne(s).")
    return total


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bulletin", required=True, help="Numéro de bulletin (ex. 4547).")
    ap.add_argument("--dry-run", action="store_true", help="Compte sans écrire.")
    args = ap.parse_args()
    res = sync_bulletin(args.bulletin, dry_run=args.dry_run)
    return 0 if res >= 0 else 1


if __name__ == "__main__":
    sys.exit(main())
