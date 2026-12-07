#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
analyser_contacts_entreprises.py
================================
Audit + nettoyage NON destructif de la table `entreprises`.

La colonne `nom_canonique` mélange souvent plusieurs choses :
  - une vraie raison sociale (« FASO NETTOYAGE & SERVICES »),
  - un identifiant IFU/RCCM collé dedans (« ... N :00034500A », « OUA012024M01876 »),
  - parfois des numéros de téléphone (« 73817981 78361751 ETABLISSEMENT ... »),
  - et pour les entreprises individuelles, un NOM + prénom de personne
    (« Inoussa OUEDRAOGO », « Ets ROLAND W. KABORE »).

Ce script lit la base (SQLite local ou Postgres via DATABASE_URL), et produit
pour chaque entreprise des colonnes séparées :
    nom_brut | nom_nettoye | ifu_detecte | est_personne | prenom | nom_famille
    | telephone | whatsapp | lien_whatsapp

Il n'écrit RIEN dans la base : c'est un export d'analyse (CSV) + un résumé.

Exemples :
    python scripts/tools/analyser_contacts_entreprises.py
    python scripts/tools/analyser_contacts_entreprises.py --personnes   # que les personnes
    python scripts/tools/analyser_contacts_entreprises.py --csv exports/contacts_clean.csv
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from backend.db import get_db  # noqa: E402

# Patrons bruyants collés dans les noms.
RE_IFU = re.compile(r"\b(?:OUA\d{4,}[A-Z]?\d*|\d{8}[A-Z])\b", re.I)          # IFU : 8 chiffres+lettre ou OUA...
RE_ID_MENTION = re.compile(r"\bN[°o]?\s*:?\s*[0-9A-Z]{5,}\b", re.I)          # « N :00034500A »
RE_RCCM = re.compile(r"\b(?:BF\s*)?[A-Z]{3}\s*\d{4,}\s*[A-Z]?\d*\b")          # codes RCCM style « OUA 20002220 B8506 »
RE_PHONE_RUN = re.compile(r"\b\d{6,}\b")                                      # suites de chiffres (tel/id résiduels)
RE_MULTISPACE = re.compile(r"\s{2,}")

# Mots-clés de forme sociale : si présents, ce n'est pas (que) une personne.
MOTS_SOCIETE = {
    "ETS", "ETABLISSEMENT", "ETABLISSEMENTS", "ENTREPRISE", "ENTREPRISES", "STE", "SOCIETE",
    "SARL", "SA", "SAS", "SURL", "GIE", "GROUPE", "GROUPEMENT", "CABINET", "BUREAU", "COMPANY",
    "SERVICES", "SERVICE", "GENERAL", "GENERALE", "CONSTRUCTION", "BTP", "NEGOCE", "COMMERCE",
    "DISTRIBUTION", "IMMO", "PHARMACIE", "CENTRE", "AGENCE", "FASO", "INTERNATIONAL", "CONSULTING",
}

# Noms de famille fréquents au Burkina Faso (liste indicative, extensible).
NOMS_FAMILLE = {
    "OUEDRAOGO", "SAWADOGO", "KABORE", "TRAORE", "ZONGO", "OUATTARA", "COMPAORE", "KONE",
    "NIKIEMA", "SANOU", "BANCE", "YAMEOGO", "NANA", "DIALLO", "BARRY", "SORE", "TAPSOBA",
    "ZOUNGRANA", "BAMBARA", "SANKARA", "ILBOUDO", "DABIRE", "SOME", "NEBIE", "KINDA",
    "NACOULMA", "SAWADGO", "OUEDRAOG", "GUIRE", "DICKO", "CISSE", "SAMANDOULGOU", "ZABRE",
    "KAFANDO", "OUILI", "TIENDREBEOGO", "BONKOUNGOU", "YAMEOGO", "ROUAMBA", "SEDOGO",
    "KOANDA", "SIMPORE", "LANKOANDE", "THIOMBIANO", "DJIGUEMDE", "OUOBA", "KABRE", "MAIGA",
}

PAYS = "226"


def detecter_ifu(nom: str):
    for rx in (RE_IFU, RE_ID_MENTION):
        m = rx.search(nom)
        if m:
            return m.group(0).strip()
    return ""


def nettoyer_nom(nom: str) -> str:
    s = nom
    s = RE_ID_MENTION.sub(" ", s)
    s = RE_IFU.sub(" ", s)
    s = RE_RCCM.sub(" ", s)
    s = RE_PHONE_RUN.sub(" ", s)
    s = s.replace("()", " ").replace("( )", " ")
    s = re.sub(r"[\s\-:,/]+$", "", s)
    s = re.sub(r"^[\s\-:,/]+", "", s)
    s = RE_MULTISPACE.sub(" ", s).strip()
    return s


def _prenom_depuis(tokens, idx_nom):
    """Prénom = 1er token valable APRÈS le nom (convention NOM Prénom), sinon avant."""
    for j in (idx_nom + 1, idx_nom - 1):
        if 0 <= j < len(tokens):
            cand = tokens[j]
            cu = cand.upper()
            if cu in MOTS_SOCIETE or cu in NOMS_FAMILLE:
                continue
            if cand.isdigit() or len(cand) < 2:
                continue
            return cand
    return ""


def extraire_personne(nom_nettoye: str):
    """Renvoie (est_personne, prenom, nom_famille, raison_sociale).

    Priorité : le gérant entre parenthèses « (NOM Prénom) », très courant ici.
    """
    # 1) Bloc entre parenthèses contenant un patronyme.
    for grp in re.findall(r"\(([^)]+)\)", nom_nettoye):
        toks = [t for t in re.split(r"[\s.]+", grp) if t]
        maj = [t.upper() for t in toks]
        idx = next((i for i, t in enumerate(maj) if t in NOMS_FAMILLE), None)
        if idx is not None:
            prenom = _prenom_depuis(toks, idx)
            if prenom:
                raison = re.sub(r"\s*\([^)]*\)\s*", " ", nom_nettoye).strip()
                return (True, prenom, toks[idx], raison or nom_nettoye)

    # 2) Nom "nu" du type « Prénom NOM » / « NOM Prénom » sans forme sociale forte.
    tokens = [t for t in re.split(r"[\s().]+", nom_nettoye) if t]
    if not tokens:
        return (False, "", "", nom_nettoye)
    maj = [t.upper() for t in tokens]
    idx_nom = next((i for i, t in enumerate(maj) if t in NOMS_FAMILLE), None)
    if idx_nom is None:
        return (False, "", "", nom_nettoye)
    prenom = _prenom_depuis(tokens, idx_nom)
    societe_tokens = sum(1 for t in maj if t in MOTS_SOCIETE)
    # "Personne" probable seulement si pas noyée dans une raison sociale (<=1 mot société).
    est_personne = bool(prenom) and societe_tokens <= 1
    return (est_personne, prenom, tokens[idx_nom], nom_nettoye)


def numeros(brut: str | None):
    if not brut:
        return []
    out = []
    for frag in re.split(r"[\/,;]+", str(brut)):
        d = re.sub(r"\D", "", frag)
        if d.startswith("00226"):
            d = d[5:]
        elif d.startswith("226") and len(d) > 8:
            d = d[3:]
        if len(d) == 8:
            out.append(d)
    return out


def est_whatsapp(n: str) -> bool:
    return len(n) == 8 and n[0] in {"5", "6", "7"}


def main():
    ap = argparse.ArgumentParser(description="Audit/nettoyage des contacts entreprises.")
    ap.add_argument("--personnes", action="store_true", help="Ne garder que les entreprises individuelles (personnes).")
    ap.add_argument("--whatsapp", action="store_true", help="Ne garder que celles avec un numéro WhatsApp.")
    ap.add_argument("--csv", default="exports/contacts_entreprises_clean.csv", help="Fichier CSV de sortie.")
    args = ap.parse_args()

    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT nom_canonique, ifu, telephone, email, ville FROM entreprises "
            "WHERE nom_canonique IS NOT NULL AND nom_canonique <> ''"
        ).fetchall()
    finally:
        conn.close()

    lignes = []
    stats = {"total": 0, "personnes": 0, "ifu_dans_nom": 0, "nom_corrige": 0, "avec_whatsapp": 0}
    for r in rows:
        stats["total"] += 1
        brut = r["nom_canonique"]
        ifu_nom = detecter_ifu(brut)
        propre = nettoyer_nom(brut)
        est_pers, prenom, nomf, raison = extraire_personne(propre)
        nums = numeros(r["telephone"])
        nums_wa = [n for n in nums if est_whatsapp(n)]
        if ifu_nom:
            stats["ifu_dans_nom"] += 1
        if propre != brut:
            stats["nom_corrige"] += 1
        if est_pers:
            stats["personnes"] += 1
        if nums_wa:
            stats["avec_whatsapp"] += 1

        if args.personnes and not est_pers:
            continue
        if args.whatsapp and not nums_wa:
            continue
        lignes.append({
            "nom_brut": brut,
            "nom_nettoye": propre,
            "ifu_detecte": ifu_nom or (r["ifu"] or ""),
            "raison_sociale": raison,
            "est_personne": "oui" if est_pers else "non",
            "prenom": prenom,
            "nom_famille": nomf,
            "telephone": r["telephone"] or "",
            "whatsapp": "oui" if nums_wa else "non",
            "lien_whatsapp": f"https://wa.me/{PAYS}{nums_wa[0]}" if nums_wa else "",
            "email": r["email"] or "",
            "ville": r["ville"] or "",
        })

    print("\n=== Audit table entreprises ===")
    print(f"  Total entreprises .............. {stats['total']}")
    print(f"  Nom pollué (IFU/RCCM dans nom) . {stats['ifu_dans_nom']}")
    print(f"  Nom corrigé par nettoyage ...... {stats['nom_corrige']}")
    print(f"  Entreprises individuelles (pers) {stats['personnes']}")
    print(f"  Avec numéro WhatsApp ........... {stats['avec_whatsapp']}")
    print(f"  Lignes exportées ............... {len(lignes)}\n")

    champs = ["nom_brut", "nom_nettoye", "raison_sociale", "ifu_detecte", "est_personne",
              "prenom", "nom_famille", "telephone", "whatsapp", "lien_whatsapp", "email", "ville"]
    Path(args.csv).parent.mkdir(parents=True, exist_ok=True)
    with open(args.csv, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=champs)
        w.writeheader()
        w.writerows(lignes)
    print(f"→ Export : {args.csv} ({len(lignes)} lignes)")

    print("\nExemples de personnes détectées :")
    for s in [x for x in lignes if x["est_personne"] == "oui"][:12]:
        wa = f"  {s['lien_whatsapp']}" if s["lien_whatsapp"] else ""
        print(f"  • {s['prenom']} {s['nom_famille']}  (brut: {s['nom_brut'][:45]}){wa}")


if __name__ == "__main__":
    main()
