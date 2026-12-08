#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Contrôle santé des résultats de marchés — détection des lignes « placeholder ».

Détecte deux pathologies héritées d'anciens pipelines d'index non sémantiques :
  1. Les marchés dont l'objet porte la signature synthétique « Marché / Répertoire ».
  2. Les marchés réduits à un seul lot sans attributaire, sans montant et non
     déclarés infructueux (coquille vide, aucune donnée d'attribution réelle).

Rappel règle projet : l'extraction des avis et des résultats doit être faite par
une IA / un agent cognitif qui comprend le texte, jamais par un index répertoire
ni par du regex de champ. Ce script ne corrige rien : il signale, pour qu'une
ré-extraction cognitive soit menée (voir AUDIT_DONNEES_NOV_DEC.md).

Usage :
    python scripts/audit_placeholders.py [--db marches_publics_burkina.db] [--cutoff 2026-11-15]

Code de sortie : 0 si aucune pathologie « récente » (>= cutoff), 1 sinon — utile en CI.
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

PLACEHOLDER_LIKE = "March% / R%pertoire%"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default="marches_publics_burkina.db", help="Base SQLite locale")
    ap.add_argument(
        "--cutoff",
        default="2026-11-15",
        help="Date ISO pivot : les lignes >= cutoff sont considérées 'récentes' (à ré-extraire).",
    )
    args = ap.parse_args()

    db_path = Path(args.db)
    if not db_path.exists():
        print(f"[ERREUR] Base introuvable : {db_path}", file=sys.stderr)
        return 2

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    c = conn.cursor()

    def buckets(where: str, params: tuple) -> dict:
        rows = c.execute(
            f"""
            SELECT CASE
                     WHEN date_iso IS NULL OR date_iso = '' THEN 'date_inconnue'
                     WHEN date_iso < ? THEN 'avant_cutoff'
                     ELSE 'depuis_cutoff'
                   END AS bucket,
                   COUNT(*) AS n
            FROM resultats_marches rm
            WHERE {where}
            GROUP BY 1
            """,
            (args.cutoff, *params),
        ).fetchall()
        return {r["bucket"]: r["n"] for r in rows}

    # 1. Objets placeholder « Répertoire »
    ph = buckets("objet LIKE ?", (PLACEHOLDER_LIKE,))

    # 2. Coquilles vides : 1 seul lot, sans attributaire, sans montant, non infructueux
    empty = buckets(
        """
        (SELECT COUNT(*) FROM resultats_lots rl WHERE rl.resultat_id = rm.id) = 1
        AND NOT EXISTS (
            SELECT 1 FROM resultats_lots rl
            WHERE rl.resultat_id = rm.id
              AND (
                   rl.attributaire_nom IS NOT NULL
                OR rl.montant_attribue_min_fcfa IS NOT NULL
                OR COALESCE(rl.est_infructueux, 0) = 1
              )
        )
        """,
        (),
    )

    def show(title: str, b: dict) -> int:
        recent = b.get("depuis_cutoff", 0)
        print(f"\n== {title} ==")
        for k in ("depuis_cutoff", "avant_cutoff", "date_inconnue"):
            if k in b:
                print(f"   {k:>14} : {b[k]}")
        print(f"   {'TOTAL':>14} : {sum(b.values())}")
        return recent

    print(f"Base : {db_path}  |  cutoff = {args.cutoff}")
    recent_ph = show("Objets placeholder « Marché / Répertoire »", ph)
    recent_empty = show("Coquilles vides (1 lot, sans attributaire/montant)", empty)

    recent_total = recent_ph + recent_empty
    print("\n---")
    if recent_total:
        print(
            f"[ATTENTION] {recent_total} marché(s) récent(s) (>= {args.cutoff}) à ré-extraire "
            f"par IA/agent cognitif. Les antérieurs peuvent rester en l'état (référence)."
        )
        return 1
    print("[OK] Aucun placeholder/coquille récent détecté.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
