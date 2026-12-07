"""Restore sectors from the last generated frontend snapshot before recalculation."""
import json
import re
import sqlite3

with open("web/app/assets/data.js", encoding="utf-8") as f:
    raw = f.read()
start = raw.index("window.DATA = ") + len("window.DATA = ")
end = raw.index(";\n\nwindow.fmtAmount", start)
payload = json.loads(raw[start:end])
markets = {m["id"]: m.get("sector") for m in payload.get("markets", [])}
conn = sqlite3.connect("marches_publics_burkina.db")
with conn:
    conn.executemany("UPDATE annonces_avis SET secteur_activite = ? WHERE id = ?", [(sector, market_id) for market_id, sector in markets.items() if sector])
print(f"secteurs restaurés: {len(markets)}")
conn.close()
