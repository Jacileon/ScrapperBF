#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
audit_dates_prix.py
===================
Audit EN LECTURE SEULE de l'etat des dates et des montants dans la base
SQLite des marches publics (marches_publics_burkina.db).

Ne modifie RIEN. Produit un rapport chiffre :
  - pour chaque colonne de date : vides/NULL, ISO (AAAA-MM-JJ), FR numerique
    (JJ/MM/AAAA), FR texte ("20 novembre 2026"), multi-valeurs (| ou "et"),
    autre/non analysable, et nombre convertissables en ISO valide ;
  - pour chaque colonne de montant : NULL, zero, negatif, renseigne.

Usage :
  python scripts/tools/audit_dates_prix.py [--db chemin/vers.db]
"""

import argparse
import re
import sqlite3
import sys
from datetime import date
from pathlib import Path

# Reutilise EXACTEMENT le parseur de dates du front pour un audit coherent
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
try:
    from export_db_to_front import parse_date_to_iso  # type: ignore
except Exception:  # pragma: no cover - fallback minimal si import impossible
    parse_date_to_iso = None

ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
FR_NUM_RE = re.compile(r"^\s*\d{1,2}[/.-]\d{1,2}[/.-]\d{4}\s*$")
FR_TXT_RE = re.compile(r"\d{1,2}\s+[A-Za-zéûô]+\s+\d{4}")
EMPTY_TOKENS = {"", "null", "none", "n/a", "-", "—", "non précisée", "non precisee"}

# Colonnes de date a auditer, par table
DATE_COLS = {
    "annonces_avis": ["date_parution", "date_limite_depot", "date_heure_ouverture_plis"],
    "resultats_marches": ["date_parution", "date_iso", "date_depouillement", "date_deliberation"],
    "communiques": ["date_parution", "nouvelle_date_limite", "ancienne_date"],
}

# Colonnes de montant a auditer, par table
AMOUNT_COLS = {
    "annonces_avis": ["budget_previsionnel_fcfa", "garantie_soumission_fcfa", "cout_acquisition_dossier_fcfa"],
    "resultats_marches": ["budget_previsionnel_min_fcfa", "budget_previsionnel_max_fcfa"],
    "detail_lots": ["montant_fcfa", "caution_fcfa"],
}


def is_empty(v) -> bool:
    return v is None or str(v).strip().lower() in EMPTY_TOKENS


def classify_date(v):
    """Retourne (categorie, iso_ou_None)."""
    if is_empty(v):
        return "vide", None
    s = str(v).strip()
    iso = parse_date_to_iso(s) if parse_date_to_iso else None
    # Validite reelle de l'ISO obtenu
    valid_iso = None
    if iso and ISO_RE.match(iso):
        try:
            date.fromisoformat(iso)
            valid_iso = iso
        except ValueError:
            valid_iso = None
    if ("|" in s) or re.search(r"\bet\b", s, re.IGNORECASE):
        return "multi", valid_iso
    if ISO_RE.match(s):
        return "iso", valid_iso
    if FR_NUM_RE.match(s):
        return "fr_num", valid_iso
    if FR_TXT_RE.search(s):
        return "fr_txt", valid_iso
    return "autre", valid_iso


def table_exists(conn, name) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def audit_dates(conn):
    print("\n" + "=" * 72)
    print("DATES")
    print("=" * 72)
    cats = ["vide", "iso", "fr_num", "fr_txt", "multi", "autre"]
    for table, cols in DATE_COLS.items():
        if not table_exists(conn, table):
            print(f"\n[{table}] table absente -> ignoree")
            continue
        total = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        print(f"\n[{table}]  ({total} lignes)")
        existing = {c[1] for c in conn.execute(f"PRAGMA table_info({table})")}
        for col in cols:
            if col not in existing:
                print(f"  - {col}: colonne absente")
                continue
            counters = {k: 0 for k in cats}
            iso_valide = 0
            iso_mismatch = 0  # valeur deja ISO brut mais incorrecte vs reparse
            for (v,) in conn.execute(f"SELECT {col} FROM {table}"):
                cat, iso = classify_date(v)
                counters[cat] += 1
                if iso:
                    iso_valide += 1
                # detecter les ISO stockes mais faux (ex: date_iso -> 2026-01-01)
                if cat == "iso" and iso and str(v).strip() != iso:
                    iso_mismatch += 1
            parts = ", ".join(f"{k}={counters[k]}" for k in cats)
            print(f"  - {col}: {parts}")
            print(f"      -> convertissables en ISO valide : {iso_valide}/{total}")
            if iso_mismatch:
                print(f"      -> /!\\ {iso_mismatch} valeurs 'ISO' incoherentes avec un reparse (suspectes)")


def audit_amounts(conn):
    print("\n" + "=" * 72)
    print("MONTANTS")
    print("=" * 72)
    for table, cols in AMOUNT_COLS.items():
        if not table_exists(conn, table):
            print(f"\n[{table}] table absente -> ignoree")
            continue
        total = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        print(f"\n[{table}]  ({total} lignes)")
        existing = {c[1] for c in conn.execute(f"PRAGMA table_info({table})")}
        for col in cols:
            if col not in existing:
                print(f"  - {col}: colonne absente")
                continue
            nul = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {col} IS NULL").fetchone()[0]
            zero = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {col}=0").fetchone()[0]
            neg = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {col}<0").fetchone()[0]
            pos = total - nul - zero - neg
            print(f"  - {col}: NULL={nul}, zero={zero}, negatif={neg}, renseigne(>0)={pos}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "marches_publics_burkina.db"))
    args = ap.parse_args()

    db_path = Path(args.db)
    if not db_path.exists():
        print(f"[!] Base introuvable : {db_path}")
        sys.exit(1)

    print(f"Audit (lecture seule) de : {db_path}")
    if parse_date_to_iso is None:
        print("[!] Avertissement : parse_date_to_iso non importe, analyse ISO degradee.")
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        audit_dates(conn)
        audit_amounts(conn)
    finally:
        conn.close()
    print("\n[OK] Audit termine (aucune ecriture effectuee).")


if __name__ == "__main__":
    main()
