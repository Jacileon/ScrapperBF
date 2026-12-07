"""Corrige uniquement les conflits manifestes du secteur informatique."""
import re
import sqlite3

from sector_classifier import classify_sector

conn = sqlite3.connect("marches_publics_burkina.db")
conn.row_factory = sqlite3.Row
rows = conn.execute("SELECT id, objet_marche, categorie_marche, secteur_activite FROM annonces_avis").fetchall()
changes = []
for row in rows:
    current = row["secteur_activite"] or ""
    title = row["objet_marche"] or ""
    norm = title.lower()
    if "informatique" not in current.lower():
        continue
    # Construction/rÃ©habilitation de bÃ¢timents ou d'infrastructures : BTP.
    if re.search(r"\b(construction|reconstruction|réhabilitation|rehabilitation|réfection|refection|travaux de .*bâtiment|travaux de .*batiment|local informatique|salle informatique)\b", norm) and not re.search(r"\b(logiciel|logiciels|matériel informatique|materiel informatique|consommables informatiques|interconnexion|réseau|reseau|fibre optique)\b", norm):
        new_sector = classify_sector(title, row["categorie_marche"] or "")
        if "btp" in new_sector.lower() or "génie civil" in new_sector.lower() or "genie civil" in new_sector.lower():
            changes.append((new_sector, row["id"], current, title))
with conn:
    conn.executemany("UPDATE annonces_avis SET secteur_activite = ? WHERE id = ?", [(s, i) for s, i, _, _ in changes])
print(f"conflits corrigés: {len(changes)}")
for sector, market_id, old, title in changes:
    print(f"{market_id}: {old} -> {sector} | {title[:140]}")
conn.close()
