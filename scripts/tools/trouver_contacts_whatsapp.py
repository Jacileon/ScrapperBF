#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
trouver_contacts_whatsapp.py
============================
Retrouve des entreprises / soumissionnaires par nom (et prénom) et renvoie
leur numéro de téléphone, en signalant lesquels sont des numéros mobiles
joignables sur WhatsApp, avec le lien wa.me prêt à cliquer.

Source de données : la base du projet via backend.db (SQLite en local, ou
Postgres/Supabase si DATABASE_URL / les variables d'environnement PG sont
configurées). Aucune donnée n'est envoyée à l'extérieur.

Exemples :
    python scripts/tools/trouver_contacts_whatsapp.py SODEREC
    python scripts/tools/trouver_contacts_whatsapp.py "pro business"
    python scripts/tools/trouver_contacts_whatsapp.py ouedraogo jean --csv contacts.csv
    python scripts/tools/trouver_contacts_whatsapp.py batiplus --tous   # inclut les fixes

Chaque terme passé doit être présent dans le nom (recherche « ET »), ce qui
permet de chercher un nom + prénom à la fois.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

# Permet d'exécuter le script directement (python scripts/tools/....py)
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# Console Windows : forcer UTF-8 pour les accents et « » · .
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from backend.db import get_db  # noqa: E402

PAYS_INDICATIF = "226"  # Burkina Faso


def extraire_numeros(brut: str | None) -> list[str]:
    """Extrait les numéros à 8 chiffres d'un champ pouvant en contenir plusieurs."""
    if not brut:
        return []
    # Un champ peut contenir « 70228679 / 78074883 », « +226 76..", etc.
    nums = []
    for frag in re.split(r"[\/,;]+", str(brut)):
        chiffres = re.sub(r"\D", "", frag)
        # Retire un éventuel indicatif pays (226 / 00226).
        if chiffres.startswith("00226"):
            chiffres = chiffres[5:]
        elif chiffres.startswith("226") and len(chiffres) > 8:
            chiffres = chiffres[3:]
        if len(chiffres) == 8:
            nums.append(chiffres)
    return nums


def est_mobile_whatsapp(num8: str) -> bool:
    """Au Burkina, les mobiles (joignables sur WhatsApp) commencent par 5, 6 ou 7.
    Les numéros fixes commencent par 2. On tolère un éventuel 0 de préfixe."""
    n = num8
    if n.startswith("0") and len(n) == 9:
        n = n[1:]
    return len(n) == 8 and n[0] in {"5", "6", "7"}


def lien_wa(num8: str) -> str:
    return f"https://wa.me/{PAYS_INDICATIF}{num8}"


def chercher(termes: list[str], ville: str | None, limite: int):
    conn = get_db()
    resultats = []
    try:
        # 1) Table entreprises (répertoire consolidé).
        where = ["LOWER(nom_canonique) LIKE LOWER(?)" for _ in termes]
        params = [f"%{t}%" for t in termes]
        if ville:
            where.append("LOWER(COALESCE(ville,'')) LIKE LOWER(?)")
            params.append(f"%{ville}%")
        clause = (" AND " + " AND ".join(where)) if where else ""
        sql = (
            "SELECT nom_canonique AS nom, telephone, email, ville, nb_soumissions, nb_gagnes "
            "FROM entreprises WHERE telephone IS NOT NULL AND telephone <> ''"
            + clause + " ORDER BY nb_gagnes DESC NULLS LAST LIMIT ?"
        )
        try:
            rows = conn.execute(sql, (*params, limite)).fetchall()
        except Exception:
            # NULLS LAST non supporté (SQLite ancien) : repli sans.
            sql2 = sql.replace(" NULLS LAST", "")
            rows = conn.execute(sql2, (*params, limite)).fetchall()
        for r in rows:
            d = dict(r)
            d["source"] = "entreprises"
            resultats.append(d)

        # 2) Table resultats_soumissionnaires (noms tels qu'écrits dans les PV).
        where2 = ["LOWER(nom_soumissionnaire) LIKE LOWER(?)" for _ in termes]
        params2 = [f"%{t}%" for t in termes]
        clause2 = (" AND " + " AND ".join(where2)) if where2 else ""
        sql3 = (
            "SELECT DISTINCT nom_soumissionnaire AS nom, telephone, email, NULL AS ville, "
            "NULL AS nb_soumissions, NULL AS nb_gagnes "
            "FROM resultats_soumissionnaires WHERE telephone IS NOT NULL AND telephone <> ''"
            + clause2 + " LIMIT ?"
        )
        for r in conn.execute(sql3, (*params2, limite)).fetchall():
            d = dict(r)
            d["source"] = "resultats"
            resultats.append(d)
    finally:
        conn.close()
    return resultats


def main():
    ap = argparse.ArgumentParser(description="Retrouver des entreprises et leur numéro WhatsApp par nom.")
    ap.add_argument("termes", nargs="*", help="Mots du nom (tous doivent correspondre). Vide = tout exporter.")
    ap.add_argument("--ville", help="Filtrer par ville (optionnel).")
    ap.add_argument("--tous", action="store_true", help="Inclure aussi les numéros fixes (non WhatsApp).")
    ap.add_argument("--limit", type=int, default=100, help="Nombre max de résultats par table.")
    ap.add_argument("--csv", help="Exporter le résultat vers un fichier CSV.")
    args = ap.parse_args()

    lignes = chercher(args.termes, args.ville, args.limit)

    # Aplatit : une ligne par (entreprise, numéro), dédupliquée par numéro.
    vus = set()
    sortie = []
    for e in lignes:
        for num in extraire_numeros(e.get("telephone")):
            wa = est_mobile_whatsapp(num)
            if not wa and not args.tous:
                continue
            cle = (e.get("nom"), num)
            if cle in vus:
                continue
            vus.add(cle)
            sortie.append({
                "nom": e.get("nom") or "",
                "numero": num,
                "whatsapp": "oui" if wa else "non",
                "lien_whatsapp": lien_wa(num) if wa else "",
                "email": e.get("email") or "",
                "ville": e.get("ville") or "",
                "soumissions": e.get("nb_soumissions") if e.get("nb_soumissions") is not None else "",
                "gagnes": e.get("nb_gagnes") if e.get("nb_gagnes") is not None else "",
                "source": e.get("source"),
            })

    # Les contacts WhatsApp d'abord.
    sortie.sort(key=lambda x: (x["whatsapp"] != "oui", x["nom"].lower()))

    if not sortie:
        print("Aucune entreprise trouvée pour :", " ".join(args.termes))
        return

    print(f"\n{len(sortie)} contact(s) trouvé(s) pour « {' '.join(args.termes)} » :\n")
    for s in sortie:
        tag = "[WhatsApp]" if s["whatsapp"] == "oui" else "[fixe]    "
        ville = f" · {s['ville']}" if s["ville"] else ""
        print(f"  {tag}  {s['nom']}{ville}")
        print(f"          {s['numero']}" + (f"   {s['lien_whatsapp']}" if s['lien_whatsapp'] else ""))
        if s["email"]:
            print(f"          {s['email']}")
    print()

    if args.csv:
        champs = ["nom", "numero", "whatsapp", "lien_whatsapp", "email", "ville",
                  "soumissions", "gagnes", "source"]
        with open(args.csv, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=champs)
            w.writeheader()
            w.writerows(sortie)
        print(f"→ Export CSV : {args.csv} ({len(sortie)} lignes)")


if __name__ == "__main__":
    main()
