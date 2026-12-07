"""Ajoute et remplit l'index Markdown des avis existants."""
from pathlib import Path
import sqlite3

DB = Path("marches_publics_burkina.db")
conn = sqlite3.connect(DB)
cols = {r[1] for r in conn.execute("PRAGMA table_info(annonces_avis)")}
if "texte_integral" not in cols:
    conn.execute("ALTER TABLE annonces_avis ADD COLUMN texte_integral TEXT")
rows = conn.execute("SELECT id, source_file FROM annonces_avis WHERE source_file IS NOT NULL").fetchall()
updates = []
for market_id, source in rows:
    path = Path(source)
    if not path.exists():
        continue
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        continue
    updates.append((text, market_id))
with conn:
    conn.executemany("UPDATE annonces_avis SET texte_integral = ? WHERE id = ?", updates)
    conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS annonces_avis_fts USING fts5(id UNINDEXED, objet_marche, texte_integral)")
    conn.execute("DELETE FROM annonces_avis_fts")
    conn.execute("INSERT INTO annonces_avis_fts(id, objet_marche, texte_integral) SELECT id, objet_marche, COALESCE(texte_integral, '') FROM annonces_avis")
print(f"avis analysés: {len(rows)}")
print(f"textes Markdown indexés: {len(updates)}")
conn.close()
