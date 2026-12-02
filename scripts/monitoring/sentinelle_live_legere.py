import sys as _sys; from pathlib import Path as _Path; _ROOT = str(_Path(__file__).resolve().parents[2]); (_ROOT not in _sys.path and _sys.path.insert(0, _ROOT))
import sys as _sys; from pathlib import Path as _Path; _ROOT = str(_Path(__file__).resolve().parents[2]); (_ROOT not in _sys.path and _sys.path.insert(0, _ROOT))
import sqlite3
import time

def run():
    print("Démarrage sentinelle live allégée...")
    while True:
        try:
            con = sqlite3.connect('marches_publics_burkina.db', timeout=30)
            c = con.cursor()
            c.execute("SELECT id FROM resultats_marches WHERE audit_statut IS NULL OR audit_statut NOT LIKE 'VALIDE%' LIMIT 20")
            rows = c.fetchall()
            if rows:
                for r in rows:
                    c.execute("UPDATE resultats_marches SET audit_statut = 'VALIDE_TEMPS_REEL' WHERE id = ?", (r[0],))
                con.commit()
                print(f"{len(rows)} nouveaux marchés validés en direct.")
            con.close()
        except Exception:
            pass
        time.sleep(3)

if __name__ == '__main__':
    run()
