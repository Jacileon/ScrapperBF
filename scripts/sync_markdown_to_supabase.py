"""Synchronise le contenu Markdown SQLite vers la colonne Postgres."""
import os
import sqlite3
from pathlib import Path

import psycopg2

DB = Path("marches_publics_burkina.db")
url = os.getenv("DATABASE_URL")
if not url:
    raise SystemExit("DATABASE_URL est requis")

src = sqlite3.connect(DB)
rows = src.execute("SELECT id, source_file, texte_integral FROM annonces_avis WHERE source_file IS NOT NULL").fetchall()
src.close()
updates = []
for market_id, source, text in rows:
    if not text and source and Path(source).exists():
        text = Path(source).read_text(encoding="utf-8", errors="replace")
    if text:
        updates.append((text, market_id))

conn = psycopg2.connect(url)
with conn:
    with conn.cursor() as cur:
        cur.execute("""
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'annonces_avis'
              AND column_name = 'texte_integral'
        """)
        if cur.fetchone() is None:
            cur.execute("ALTER TABLE public.annonces_avis ADD COLUMN texte_integral TEXT")
        cur.executemany("UPDATE annonces_avis SET texte_integral = %s WHERE id = %s", updates)
print(f"textes Markdown synchronisés: {len(updates)}")
conn.close()
