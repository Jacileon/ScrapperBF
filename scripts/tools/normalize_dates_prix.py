#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
normalize_dates_prix.py
=======================
Normalisation IDEMPOTENTE des dates et des montants de la base SQLite des
marches publics (marches_publics_burkina.db).

Principes :
  - DATES : on ne touche PAS aux colonnes brutes (l'affichage FR du front en
    depend). On alimente une colonne canonique ISO `*_iso` (AAAA-MM-JJ) par
    date, calculee avec le meme parseur que le front (export_db_to_front).
    Les dates vides ou non analysables restent NULL (rien n'est invente).
      * annonces_avis   : date_parution_iso, date_limite_depot_iso
      * communiques     : date_parution_iso
      * resultats_marches : date_iso est RECALCULEE depuis date_parution
        (la valeur existante etait erronee : annee correcte mais 01-01).
  - MONTANTS : aucune valeur n'est fabriquee. Les montants stockes a 0
    (= "non chiffre") sont ramenes a NULL pour que le front affiche "N.C."
    au lieu de 0. Les valeurs renseignees ne sont jamais modifiees.

Idempotent : relancer le script deux fois produit exactement le meme etat.

Usage :
  python scripts/tools/normalize_dates_prix.py --db CHEMIN [--apply] [--quiet]
  (sans --apply : simulation seche "dry-run", aucune ecriture)
"""

import argparse
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from export_db_to_front import parse_date_to_iso  # type: ignore  # noqa: E402

# Colonne brute -> colonne canonique ISO (meme colonne pour resultats.date_iso)
ISO_MAP = {
    "annonces_avis": [("date_parution", "date_parution_iso"),
                      ("date_limite_depot", "date_limite_depot_iso")],
    "communiques": [("date_parution", "date_parution_iso")],
    "resultats_marches": [("date_parution", "date_iso")],
}

# Colonnes de montant ou 0 doit devenir NULL (0 == "non chiffre")
ZERO_TO_NULL = {
    "annonces_avis": ["budget_previsionnel_fcfa", "garantie_soumission_fcfa",
                      "cout_acquisition_dossier_fcfa"],
    "resultats_marches": ["budget_previsionnel_min_fcfa", "budget_previsionnel_max_fcfa"],
    "detail_lots": ["montant_fcfa", "caution_fcfa"],
}


def table_exists(conn, name):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                        (name,)).fetchone() is not None


def column_exists(conn, table, col):
    return any(c[1] == col for c in conn.execute(f"PRAGMA table_info({table})"))


def normalize_dates(conn, apply, log):
    changed_total = 0
    for table, pairs in ISO_MAP.items():
        if not table_exists(conn, table):
            log(f"[dates] {table}: absente -> ignoree")
            continue
        for raw_col, iso_col in pairs:
            if not column_exists(conn, table, raw_col):
                log(f"[dates] {table}.{raw_col}: colonne source absente -> ignoree")
                continue
            created = False
            if not column_exists(conn, table, iso_col):
                if apply:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {iso_col} TEXT")
                created = True
            # Recalculer entierement la colonne ISO (idempotent), cle = rowid
            updates = 0
            rows = conn.execute(f"SELECT rowid, {raw_col} FROM {table}").fetchall()
            cur_iso = {}
            if column_exists(conn, table, iso_col):
                for k, v in conn.execute(f"SELECT rowid, {iso_col} FROM {table}"):
                    cur_iso[k] = v
            for key, raw in rows:
                new_iso = parse_date_to_iso(raw) if raw not in (None, "") else None
                # colonne absente (dry-run) == baseline NULL : NULL->NULL ne compte pas
                if cur_iso.get(key) != new_iso:
                    updates += 1
                    if apply:
                        conn.execute(
                            f"UPDATE {table} SET {iso_col}=? WHERE rowid=?",
                            (new_iso, key))
            tag = " (colonne creee)" if created else ""
            log(f"[dates] {table}.{iso_col}{tag}: {updates} valeur(s) (re)calculee(s)")
            changed_total += updates
    return changed_total


def normalize_amounts(conn, apply, log):
    changed_total = 0
    for table, cols in ZERO_TO_NULL.items():
        if not table_exists(conn, table):
            log(f"[montants] {table}: absente -> ignoree")
            continue
        for col in cols:
            if not column_exists(conn, table, col):
                log(f"[montants] {table}.{col}: colonne absente -> ignoree")
                continue
            n = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {col}=0").fetchone()[0]
            if n and apply:
                conn.execute(f"UPDATE {table} SET {col}=NULL WHERE {col}=0")
            log(f"[montants] {table}.{col}: {n} valeur(s) 0 -> NULL")
            changed_total += n
    return changed_total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "marches_publics_burkina.db"))
    ap.add_argument("--apply", action="store_true",
                    help="Applique les changements (sinon dry-run)")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    db_path = Path(args.db)
    if not db_path.exists():
        print(f"[!] Base introuvable : {db_path}")
        sys.exit(1)

    def log(msg):
        if not args.quiet:
            print(msg)

    mode = "APPLICATION" if args.apply else "DRY-RUN (simulation, aucune ecriture)"
    print(f"Normalisation dates & montants [{mode}] : {db_path}")
    conn = sqlite3.connect(db_path)
    try:
        d = normalize_dates(conn, args.apply, log)
        a = normalize_amounts(conn, args.apply, log)
        if args.apply:
            conn.commit()
        print(f"\nResume : {d} date(s) ISO (re)calculee(s), {a} montant(s) 0->NULL.")
        if not args.apply:
            print("-> Dry-run : relancer avec --apply pour ecrire.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
