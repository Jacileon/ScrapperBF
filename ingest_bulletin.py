#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ingest_bulletin.py
==================
Ingère les avis (.md dans telechargements_pdf/03_avis_decoupes/Quotidien N°<num>)
et les résultats (.md dans resultats_decoupes_md/*/en_attente/*<num>*.md)
d'un bulletin donné dans marches_publics_burkina.db.
"""

import argparse
import glob
import json
import os
import re
import shutil
import sqlite3
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

sys.path.insert(0, os.getcwd())

from coherence_resultats import verifier_et_corriger_dossier
from extract_and_load_resultats import DB_PATH, save_resultat_to_db
try:
    from scratch.ingest_all_week48_results import parse_dossier_from_chunks
except ImportError:
    parse_dossier_from_chunks = None
from sector_classifier import classify_sector


def parse_frontmatter(raw: str) -> dict:
    if not isinstance(raw, str):
        return {}
    clean = raw.lstrip("\ufeff")
    m = re.match(r"^---\s*\n(.*?)\n---", clean, re.S)
    meta = {}
    if not m:
        return meta
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            key = k.strip()
            if key and " " not in key:
                meta[key] = v.strip().strip('"').strip("'")
    return meta


def detect_type_procedure(text: str) -> str:
    if not isinstance(text, str):
        return "Demande de prix"
    t = text.lower()
    if "manifestation d'intérêt" in t or "manifestation d’intérêt" in t or "manifestation d'interet" in t or re.search(r"(?<!d')(?<!d’)\bami\b", t):
        return "Avis à manifestation d'intérêt"
    if "appel d'offres ouvert international" in t or "appel d’offres ouvert international" in t or "appel d'offres international" in t or "appel d’offres international" in t:
        return "Appel d'offres ouvert international"
    if "appel d'offres" in t or "appel d’offres" in t:
        return "Appel d'offres ouvert"
    return "Demande de prix"


def ingest_avis(conn: sqlite3.Connection, num: str, date_fr: str, date_iso: str = "") -> int:
    bulletin_label = f"Quotidien N°{num}"
    avis_dir = Path("telechargements_pdf/03_avis_decoupes") / bulletin_label
    if not avis_dir.exists():
        matches = list(Path("telechargements_pdf_classes").glob(f"**/03_avis_decoupes/{bulletin_label}"))
        if matches:
            avis_dir = matches[0]
    if not avis_dir.exists():
        print(f"[INFO] Aucun dossier avis découpés pour {bulletin_label}")
        return 0

    inserted = 0
    for md_path in sorted(avis_dir.glob("*.md")):
        raw = md_path.read_text(encoding="utf-8", errors="ignore")
        meta = parse_frontmatter(raw)
        aid = meta.get("id") or md_path.stem[:30]
        body = raw.split("## Contenu intégral de l'annonce")[-1]
        objet = meta.get("objet") or "Avis de marché public"
        autorite = meta.get("autorite_contractante") or "Autorité publique"
        categorie = meta.get("categorie") or "Fournitures et Services courants"
        bulletin = meta.get("bulletin") or bulletin_label
        date_par = meta.get("date_parution") or date_fr
        pages = meta.get("pages") or "p. 1"
        type_proc = detect_type_procedure(body)
        try:
            from backend.doc_kind import COMMUNIQUE_CATEGORY, canonical_category, is_communique
            if is_communique(type_proc, objet, categorie):
                categorie = COMMUNIQUE_CATEGORY
            else:
                categorie = canonical_category(categorie) or "Fournitures et Services courants"
        except Exception:
            pass
        secteur = classify_sector(f"{objet} {body[:500]}")

        cols_avis = {r[1] for r in conn.execute("PRAGMA table_info(annonces_avis)").fetchall()}
        if "date_parution_iso" in cols_avis and date_iso:
            conn.execute(
                """
                INSERT OR REPLACE INTO annonces_avis (
                    id, source_file, numero_bulletin, date_parution, date_parution_iso, pages,
                    categorie_marche, type_procedure, autorite_contractante,
                    objet_marche, secteur_activite, texte_integral, json_brut
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    aid,
                    str(md_path),
                    bulletin,
                    date_par,
                    date_iso,
                    pages,
                    categorie,
                    type_proc,
                    autorite,
                    objet,
                    secteur,
                    raw,
                    json.dumps({"source": "segment_and_crop"}, ensure_ascii=False),
                ),
            )
        else:
            conn.execute(
                """
                INSERT OR REPLACE INTO annonces_avis (
                    id, source_file, numero_bulletin, date_parution, pages,
                    categorie_marche, type_procedure, autorite_contractante,
                    objet_marche, secteur_activite, texte_integral, json_brut
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    aid,
                    str(md_path),
                    bulletin,
                    date_par,
                    pages,
                    categorie,
                    type_proc,
                    autorite,
                    objet,
                    secteur,
                    raw,
                    json.dumps({"source": "segment_and_crop"}, ensure_ascii=False),
                ),
            )
        inserted += 1
    conn.commit()
    print(f"[OK] Avis {num} insérés : {inserted}")
    return inserted


def ingest_resultats(conn: sqlite3.Connection, num: str, date_fr: str, date_iso: str, year: int) -> int:
    # Recherche dans toutes les années (certains PDF portent un en-tête 2025 par erreur DGCMEF)
    files = sorted(set(glob.glob(f"resultats_decoupes_md/*/en_attente/*{num}*.md")))
    if not files:
        print(f"[INFO] Aucun fichier résultat {num} en attente.")
        return 0

    termine_dir = Path("resultats_decoupes_md") / str(year) / "termine"
    termine_dir.mkdir(parents=True, exist_ok=True)

    groups = defaultdict(list)
    for f in files:
        fname = os.path.basename(f)
        m = re.match(r"(N\d+_RES_u\d+_d\d+)", fname)
        key = m.group(1) if m else fname
        groups[key].append(f)

    bulletin_label = f"Quotidien N°{num}"
    total = 0
    if parse_dossier_from_chunks is None:
        return 0
    for d_key, d_files in sorted(groups.items()):
        try:
            data, u0 = parse_dossier_from_chunks(d_files)
            u0["_date_parution"] = date_fr
            u0["_bulletin_nom"] = bulletin_label
            res_id = save_resultat_to_db(
                conn=conn,
                data=data,
                unit=u0,
                bulletin_name=bulletin_label,
                date_parution=date_fr,
                source_pdf=f"telechargements_pdf/Quotidien N°{num}.pdf",
            )
            conn.execute(
                "UPDATE resultats_marches SET annee = ?, date_iso = ? WHERE id = ?",
                (year, date_iso, res_id),
            )
            conn.commit()
            verifier_et_corriger_dossier(conn, res_id)
            conn.commit()
            total += 1
            for f in d_files:
                shutil.move(f, str(termine_dir / os.path.basename(f)))
        except Exception as e:
            print(f"[ERR] {d_key}: {e}")
    print(f"[OK] Résultats {num} insérés : {total} dossiers")
    return total


def main():
    parser = argparse.ArgumentParser(description="Ingère avis et résultats découpés d'un bulletin.")
    parser.add_argument("--bulletin", required=True, help="Numéro du bulletin (ex: 4541)")
    parser.add_argument("--date-fr", default="", help="Date parution en français")
    parser.add_argument("--date-iso", default="", help="Date ISO YYYY-MM-DD")
    parser.add_argument("--year", type=int, default=date.today().year, help="Année du bulletin")
    args = parser.parse_args()

    raw_b = re.sub(r"[\s()]+", "_", str(args.bulletin).strip()).strip("_")
    raw_b = re.sub(r"^(?:quotidien_?)?n[°o]?_?", "", raw_b, flags=re.I)
    num = re.sub(r"[^\dA-Za-z_-]", "", raw_b) or args.bulletin
    date_iso = args.date_iso or f"{args.year}-01-01"
    date_fr = args.date_fr or date_iso

    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode=WAL;")
    try:
        ingest_avis(conn, num, date_fr, date_iso=date_iso)
        ingest_resultats(conn, num, date_fr, date_iso, args.year)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
