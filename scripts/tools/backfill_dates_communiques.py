#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/tools/backfill_dates_communiques.py
============================================
Corrige `communiques.date_parution` (+ `date_parution_iso` si la colonne existe)
en les dérivant du NUMÉRO DE BULLETIN via data_bulletins_calendrier.json.

Pourquoi : le pied de page des PDF du Quotidien contient une ligne template
figée (« N°3827 – lundi 04 Mars 2024 ») superposée à la vraie ligne
(« N° 4546 – Vendredi 04 decembre 2026 »). L'OCR de l'extracteur attrapait la
mauvaise → toutes les dates de communiqués valaient « lundi 04 Mars 2024 ».
La source fiable est le numéro de bulletin → calendrier.

Pour les bulletins absents du calendrier, on tente un repli : lire dans
`texte_integral`/source la vraie ligne « N°<même_num> – <date> » (année ≠ 2024).

Usage :
    python scripts/tools/backfill_dates_communiques.py            # SQLite local
    python scripts/tools/backfill_dates_communiques.py --dry-run  # aperçu
    python scripts/tools/backfill_dates_communiques.py --emit-values  # VALUES SQL (prod)
"""
from __future__ import annotations
import argparse, json, re, sqlite3, sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
DB = BASE / "marches_publics_burkina.db"
CAL = BASE / "data_bulletins_calendrier.json"

MONTHS = {m: i for i, m in enumerate(
    ["janvier","février","mars","avril","mai","juin","juillet","août",
     "septembre","octobre","novembre","décembre"], start=1)}


def load_cal() -> dict[str, dict]:
    out = {}
    for e in json.loads(CAL.read_text(encoding="utf-8")):
        key = re.sub(r"\D", "", str(e.get("num", "")))
        if key:
            out[key] = e
    return out


def fr_to_iso(date_fr: str) -> str | None:
    """'Vendredi 04 decembre 2026' -> '2026-12-04' (tolère sans accents)."""
    if not date_fr:
        return None
    m = re.search(r"(\d{1,2})\s+([A-Za-zÀ-ÿ]+)\s+(\d{4})", date_fr)
    if not m:
        return None
    day, mon, year = int(m.group(1)), m.group(2).lower(), m.group(3)
    mon = (mon.replace("decembre", "décembre").replace("fevrier", "février")
              .replace("aout", "août"))
    mi = MONTHS.get(mon)
    return f"{year}-{mi:02d}-{day:02d}" if mi else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--emit-values", action="store_true",
                    help="Imprime un mapping SQL VALUES (num,date_fr,iso) pour la prod.")
    args = ap.parse_args()

    cal = load_cal()

    if args.emit_values:
        rows = []
        for num, e in sorted(cal.items()):
            dfr = (e.get("date_fr") or "").replace("'", "''")
            iso = e.get("date") or fr_to_iso(e.get("date_fr") or "")
            if dfr and iso:
                rows.append(f"('{num}','{dfr}','{iso}')")
        print(",\n".join(rows))
        return 0

    conn = sqlite3.connect(DB)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(communiques)")}
    has_iso = "date_parution_iso" in cols
    rows = conn.execute(
        "SELECT id, numero_bulletin, date_parution, texte_integral FROM communiques"
    ).fetchall()
    n_fix = n_iso = n_skip = n_fallback = 0
    for cid, nb, dp, txt in rows:
        num = re.sub(r"\D", "", nb or "")
        e = cal.get(num)
        date_fr = e.get("date_fr") if e else None
        iso = (e.get("date") if e else None) or (fr_to_iso(date_fr) if date_fr else None)
        if not date_fr:
            # Repli : vraie ligne « N°<num> – <date> » (année ≠ 2024) dans le texte.
            for mm in re.finditer(
                r"N°?\s*%s\s*(?:[–\-]|du)\s*([A-Za-zÀ-ÿ]+\s+\d{1,2}\s+[A-Za-zÀ-ÿ]+\s+\d{4})" % re.escape(num),
                txt or "", re.I):
                cand = mm.group(1).strip()
                if not cand.endswith("2024"):
                    date_fr, iso = cand, fr_to_iso(cand); n_fallback += 1; break
        if not date_fr:
            n_skip += 1; continue
        if (dp or "").strip() != date_fr.strip():
            n_fix += 1
            if not args.dry_run:
                conn.execute("UPDATE communiques SET date_parution=? WHERE id=?", (date_fr, cid))
        if has_iso and iso:
            if not args.dry_run:
                conn.execute("UPDATE communiques SET date_parution_iso=? WHERE id=?", (iso, cid))
            n_iso += 1
    if not args.dry_run:
        conn.commit()
    conn.close()
    print(f"{'[DRY] ' if args.dry_run else ''}date_parution corrigées: {n_fix} | "
          f"iso posées: {n_iso} | repli texte: {n_fallback} | sans date: {n_skip} | total: {len(rows)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
