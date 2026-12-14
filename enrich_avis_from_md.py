#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
enrich_avis_from_md.py
=====================
Patch permanent : complète automatiquement les métadonnées manquantes dans
`annonces_avis` (référence, budget, caution, coût DAO, date/heure limite,
délais, financement, contacts, secteur) à partir des fichiers `.md` découpés.
"""

import argparse
import re
import sqlite3
from pathlib import Path

from sector_classifier import classify_sector

DB_PATH = Path("marches_publics_burkina.db")

MONTHS = {
    "janvier": "01", "février": "02", "fevrier": "02", "mars": "03", "avril": "04",
    "mai": "05", "juin": "06", "juillet": "07", "août": "08", "aout": "08",
    "septembre": "09", "octobre": "10", "novembre": "11", "décembre": "12", "decembre": "12",
}


def parse_amt(txt_pattern: str, text: str):
    m = re.search(txt_pattern, text, re.I | re.S)
    if not m:
        return None
    nums = re.findall(r"\(\s*(\d[\d\s\.]{3,})\s*\)", m.group(0))
    if not nums:
        nums = re.findall(r"\b(\d[\d\s\.]{4,})\s*(?:FCFA|F\s*CFA)\b", m.group(0), re.I)
    if nums:
        v = int(re.sub(r"\D", "", nums[-1]))
        return v if v >= 1000 else None
    return None


def main(bulletin: str | None = None):
    if not DB_PATH.exists():
        print("Base introuvable.")
        return

    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    cur = con.cursor()

    sql = """
        SELECT * FROM annonces_avis
        WHERE source_file IS NOT NULL AND source_file != ''
          AND (
            json_brut LIKE '%segment_and_crop%'
            OR date_limite_depot IS NULL OR date_limite_depot = ''
            OR reference_dossier IS NULL OR reference_dossier = ''
          )
    """
    params: tuple = ()
    if bulletin:
        # Filtre ciblé : n'enrichit qu'un bulletin donné (ex. "4546"),
        # quelle que soit la forme stockée ("Quotidien N°4546" ou "4546").
        sql += " AND numero_bulletin LIKE ?"
        params = (f"%{bulletin}%",)

    rows = cur.execute(sql, params).fetchall()

    updated = 0
    errors = 0
    for r in rows:
      try:
        sf = Path(r["source_file"])
        if not sf.exists():
            continue
        raw = sf.read_text(encoding="utf-8", errors="ignore")
        body = raw.split("## Contenu intégral de l'annonce")[-1]
        body_flat = re.sub(r"\s+", " ", body)

        ref = r["reference_dossier"]
        if not ref:
            m = re.search(
                r"(?:Avis\s+d[e'’]\s*(?:demande\s+de\s+prix|appel\s+d['’]offres[^:\n]*)|Demande\s+de\s+prix|Appel\s+d['’]offres)\s*(?:à\s+commandes\s*)?n°\s*[:.]?\s*([0-9]{4}\s*[-/]\s*[A-Z0-9\-/\.]+)",
                body_flat,
                re.I,
            )
            if not m:
                m = re.search(r"\bN°\s*[:.]?\s*(\d{4}\s*[-/]\s*\d+[A-Z0-9\-/\.]{3,})", body_flat, re.I)
            if m:
                ref = re.sub(r"\s*-\s*", "-", m.group(1).strip())

        # Montants : terminateur de devise tolérant « F CFA » (avec espace),
        # « FCFA », TTC/HTVA et « francs CFA ». On autorise tout caractère
        # (non-greedy) jusqu'à la 1re devise rencontrée après le mot-clé, ce qui
        # rattrape le montant entre parenthèses même à travers des virgules.
        _CUR = r"(?:F\s*CFA|FCFA|francs?\s+CFA)"
        budget = r["budget_previsionnel_fcfa"] or parse_amt(
            r"(?:Montant|Enveloppe|Budget)\s+pr[eé]visionnel.{0,260}?(?:" + _CUR + r"|TTC|HTVA)", body_flat
        )
        caution = r["garantie_soumission_fcfa"] or parse_amt(
            r"(?:garantie\s+de\s+soumission|caution\s+(?:de\s+soumission|provisoire)).{0,260}?" + _CUR, body_flat
        )
        cout_dao = r["cout_acquisition_dossier_fcfa"] or parse_amt(
            r"(?:moyennant\s+paiement|contre\s+paiement|(?:somme\s+)?non\s+remboursable|co[uû]t\s+(?:d['’]achat|du\s+dossier)).{0,200}?" + _CUR, body_flat
        )

        dl = r["date_limite_depot"]
        hl = r["heure_limite_depot"]
        if not dl:
            m = re.search(
                r"(?:avant\s+le|au\s+plus\s+tard\s+le|date\s+limite[^:]*:)\s*(?:[a-zà-ÿ]+\s+)?(\d{1,2})/(\d{1,2})/(\d{4})",
                body_flat,
                re.I,
            )
            if m:
                dl = f"{int(m.group(1)):02d}/{int(m.group(2)):02d}/{m.group(3)}"
            else:
                m2 = re.search(
                    r"(?:avant\s+le|au\s+plus\s+tard\s+le)\s*(?:[a-zà-ÿ]+\s+)?(\d{1,2})\s+([a-zà-ÿ]+)\s+(\d{4})",
                    body_flat,
                    re.I,
                )
                if m2 and m2.group(2).lower() in MONTHS:
                    dl = f"{int(m2.group(1)):02d}/{MONTHS[m2.group(2).lower()]}/{m2.group(3)}"

        # Heure limite : extraite INDÉPENDAMMENT de la date (correctif d'un bug
        # où l'heure n'était cherchée que si la date manquait). Gère les formats
        # « 09h 00 mn », « 09:00 » ET « 09 heures 00 minutes [TU] » (dominant).
        if not hl:
            mh = re.search(
                r"(?:au\s+plus\s+tard|avant)\s+le.{0,90}?(\d{1,2})\s*(?:h|H|heures?|:)\s*(\d{2})",
                body_flat, re.I,
            )
            if not mh:
                mh = re.search(
                    r"\b(\d{1,2})\s*(?:heures?|h|H)\s*(\d{2})\s*(?:mn|min|minutes?)?\b",
                    body_flat, re.I,
                )
            if mh:
                hl = f"{int(mh.group(1)):02d}:{mh.group(2)}"

        delai_ex = r["delai_execution_jours"]
        if not delai_ex:
            m = re.search(r"d[eé]lai\s+d['’]ex[eé]cution[^.]{0,90}?\(\s*(\d{1,4})\s*\)\s*jours", body_flat, re.I)
            if m:
                delai_ex = int(m.group(1))

        delai_val = r["delai_validite_offres_jours"]
        if not delai_val:
            m = re.search(r"engag[eé]s\s+par\s+leurs\s+offres[^.]{0,100}?\(\s*(\d{1,4})\s*\)\s*jours", body_flat, re.I)
            if m:
                delai_val = int(m.group(1))

        fin = r["source_financement"]
        if not fin:
            m = re.search(r"Financement\s*:\s*([^\n]+)", body, re.I)
            if m:
                fin = m.group(1).strip()[:160]

        contacts = r["contacts_renseignements"]
        if not contacts:
            tels = re.findall(r"(?:\+?226[\s.-]*)?(?:2[0-7]|5\d|6\d|7\d)(?:[\s.-]?\d{2}){3}", body_flat)
            emails = re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", body_flat)
            parts = []
            if tels:
                parts.append("Tél: " + tels[0])
            if emails:
                parts.append("Email: " + emails[0])
            if parts:
                contacts = ", ".join(parts)

        secteur = r["secteur_activite"] or classify_sector(r["objet_marche"], r["categorie_marche"], r["autorite_contractante"])
        cat = r["categorie_marche"]
        try:
            from backend.doc_kind import COMMUNIQUE_CATEGORY, canonical_category, is_communique
            if is_communique(r["type_procedure"], r["objet_marche"], cat):
                cat = COMMUNIQUE_CATEGORY
            else:
                cat = canonical_category(cat) or cat
        except Exception:
            pass

        if (
            ref != r["reference_dossier"]
            or budget != r["budget_previsionnel_fcfa"]
            or caution != r["garantie_soumission_fcfa"]
            or cout_dao != r["cout_acquisition_dossier_fcfa"]
            or dl != r["date_limite_depot"]
            or hl != r["heure_limite_depot"]
            or delai_ex != r["delai_execution_jours"]
            or delai_val != r["delai_validite_offres_jours"]
            or fin != r["source_financement"]
            or contacts != r["contacts_renseignements"]
            or secteur != r["secteur_activite"]
            or cat != r["categorie_marche"]
        ):
            cur.execute(
                """
                UPDATE annonces_avis
                SET reference_dossier = ?, budget_previsionnel_fcfa = ?, garantie_soumission_fcfa = ?,
                    cout_acquisition_dossier_fcfa = ?, date_limite_depot = ?, heure_limite_depot = ?,
                    delai_execution_jours = ?, delai_validite_offres_jours = ?, source_financement = ?,
                    contacts_renseignements = ?, secteur_activite = ?, categorie_marche = ?
                WHERE id = ?
                """,
                (ref, budget, caution, cout_dao, dl, hl, delai_ex, delai_val, fin, contacts, secteur, cat, r["id"]),
            )
            updated += 1
      except Exception as e:
        # Une annonce au format inattendu ne doit jamais faire échouer tout
        # le lot (sinon un bulletin entier reste NULL en budget/date).
        errors += 1
        print(f"  [WARN] enrich: avis {r['id']} ignoré ({e})")

    con.commit()
    con.close()
    print(f"enrich_avis_from_md : {updated} avis enrichis, {errors} ignorés.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--bulletin", help="Numéro de bulletin à cibler (ex. 4546).")
    args = ap.parse_args()
    main(bulletin=args.bulletin)
