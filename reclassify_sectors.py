"""Recalcule secteur_activite depuis l'objet principal des marchés."""
from pathlib import Path
import sqlite3

from sector_classifier import classify_sector

DB = Path("marches_publics_burkina.db")

def main() -> None:
    conn = sqlite3.connect(DB)
    rows = conn.execute("SELECT id, objet_marche, categorie_marche, secteur_activite FROM annonces_avis").fetchall()
    changes = []
    for market_id, title, category, current in rows:
        sector = classify_sector(title or "", category or "")
        if sector and sector != (current or ""):
            changes.append((sector, market_id, current or "", title or ""))
    with conn:
        conn.executemany("UPDATE annonces_avis SET secteur_activite = ? WHERE id = ?", [(s, i) for s, i, _, _ in changes])
    print(f"marchés analysés: {len(rows)}")
    print(f"secteurs corrigés: {len(changes)}")
    for sector, market_id, old, title in changes[:30]:
        print(f"{market_id}: {old} -> {sector} | {title[:140]}")
    conn.close()

if __name__ == "__main__":
    main()
