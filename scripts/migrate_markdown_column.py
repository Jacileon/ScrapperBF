import os
import psycopg2

conn = psycopg2.connect(os.environ["DATABASE_URL"], connect_timeout=30)
conn.set_session(autocommit=True)
with conn.cursor() as cur:
    cur.execute("SET statement_timeout = 0")
    cur.execute("SET lock_timeout = '10s'")
    cur.execute("""
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = 'annonces_avis'
          AND column_name = 'texte_integral'
    """)
    if cur.fetchone() is None:
        cur.execute("ALTER TABLE public.annonces_avis ADD COLUMN texte_integral TEXT")
print("colonne texte_integral présente")
conn.close()
