#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
link_avis_resultats.py
======================
Rattache automatiquement les résultats (`resultats_marches.annonce_avis_id`)
aux avis d'origine (`annonces_avis.id`) par référence normalisée puis par
couple (autorité contractante + objet du marché).
"""

import re
import sqlite3
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

DB_PATH = Path("marches_publics_burkina.db")


def norm_ref(s: str) -> str:
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii").upper().strip()
    pat = re.compile(
        r"^(?:AVIS\s+D['’]APPEL\s+D['’]OFFRES(?:\s+OUVERT)?|APPEL\s+D['’]OFFRES(?:\s+OUVERT)?|"
        r"DEMANDE\s+DE\s+(?:PRIX|COTATIONS?)|MANIFESTATION\s+D['’]INTERET|AVIS\s+A\s+MANIFESTATION|"
        r"AOO|AOI|DP|DC|AMI|N°|NO\.?|N\s*[°º]|NUM\.?)\s*[:\-]?\s*"
    )
    while True:
        ns = pat.sub("", s, count=1).strip()
        if ns == s:
            break
        s = ns
    return re.sub(r"[^A-Z0-9]", "", s)


def norm_txt(s: str) -> str:
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def main():
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    cur.execute(
        "SELECT id, reference_dossier, autorite_contractante, objet_marche FROM annonces_avis"
    )
    avis_by_ref = {}
    avis_by_ao = {}
    avis_obj = {}
    for aid, ref, auth, obj in cur.fetchall():
        nr = norm_ref(ref or "")
        na, no = norm_txt(auth or ""), norm_txt(obj or "")
        avis_obj[aid] = no
        if len(nr) >= 8:
            avis_by_ref.setdefault(nr, []).append((aid, na))
        if len(na) >= 5 and len(no) >= 20:
            avis_by_ao.setdefault((na[:30], no[:60]), []).append(aid)

    cur.execute(
        "SELECT id, reference_dossier, autorite_contractante, objet, annonce_avis_id FROM resultats_marches"
    )
    updates = []
    by_ref_cnt = 0
    by_ao_cnt = 0
    already = 0
    for rid, ref, auth, obj, cur_aid in cur.fetchall():
        if cur_aid:
            already += 1
            continue
        nr = norm_ref(ref or "")
        na = norm_txt(auth or "")
        no = norm_txt(obj or "")
        chosen = None
        if nr in avis_by_ref:
            cands = avis_by_ref[nr]
            compat = [
                (aid, a_auth)
                for aid, a_auth in cands
                if not no or not avis_obj.get(aid) or SequenceMatcher(None, no[:100], avis_obj[aid][:100]).ratio() >= 0.40
            ]
            # Préférer un candidat dont l'autorité partage un préfixe
            for aid, a_auth in compat:
                if na[:12] and a_auth[:12] == na[:12]:
                    chosen = aid
                    break
            if not chosen and compat:
                chosen = compat[-1][0]
            if chosen:
                by_ref_cnt += 1
        if not chosen and len(na) >= 5 and len(no) >= 20 and (na[:30], no[:60]) in avis_by_ao:
            chosen = avis_by_ao[(na[:30], no[:60])][-1]
            by_ao_cnt += 1
        if chosen:
            updates.append((chosen, rid))

    if updates:
        cur.executemany(
            "UPDATE resultats_marches SET annonce_avis_id = ? WHERE id = ?", updates
        )
        con.commit()

    cur.execute(
        "SELECT COUNT(*), SUM(CASE WHEN annonce_avis_id IS NOT NULL AND annonce_avis_id != '' THEN 1 ELSE 0 END) FROM resultats_marches"
    )
    tot, linked = cur.fetchone()
    con.close()
    pct = round(100 * linked / tot, 1) if tot else 0.0
    print(
        f"Liaison terminée : {already} déjà liés + {by_ref_cnt} par référence + {by_ao_cnt} par autorité/objet = {linked} / {tot} liés ({pct}%)."
    )


if __name__ == "__main__":
    main()
