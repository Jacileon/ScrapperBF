#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/enrich_lots_and_financials.py
=====================================
Extrait de manière déterministe les lots individuels (titre, budget, caution),
la somme exacte des budgets multi-lots, la somme exacte des garanties de soumission,
et le coût d'achat du dossier (DAO) depuis les fichiers .md sources pour tous les
avis de annonces_avis qui en manquent.
"""

import re
import sqlite3
from pathlib import Path

DB_PATH = Path("marches_publics_burkina.db")
AMT_RE = r"(?:\d{1,3}(?:[ \xa0.]\d{3})+|\d{5,13})"


def _to_int(s: str) -> int:
    if not s:
        return 0
    d = re.sub(r"[^\d]", "", s)
    return int(d) if d else 0


def parse_lots_and_financials(txt: str):
    txt = txt[:15000]
    lots = {}  # num -> {"titre": str, "montant": int, "caution": int}

    # 1. Titres de lots : "Lot 1 : Fourniture de cosses... ;"
    for m in re.finditer(r"(?m)^\s*Lot\s*(\d{1,2})\s*:\s*([^\n;]{5,220})", txt, re.I):
        ln = int(m.group(1))
        desc = m.group(2).strip().rstrip(".;")
        # Exclure si c'est une ligne purement financière ("un milliard...")
        if re.search(r"\(\s*" + AMT_RE + r"\s*\)\s*(?:f\s*cfa|fcfa|francs)", desc, re.I):
            continue
        if ln not in lots:
            lots[ln] = {"titre": desc, "montant": None, "caution": None}

    # 2. Budgets et cautions par lot (sans backtracking)
    for m in re.finditer(rf"(?i)lot\s*(\d{{1,2}})\s*:([^\n]{{0,180}})", txt):
        ln = int(m.group(1))
        tail = m.group(2)
        m_amt = re.search(rf"\(({AMT_RE})\)\s*(?:de\s*)?(?:f\s*cfa|fcfa|francs)", tail, re.I)
        if not m_amt:
            continue
        val = _to_int(m_amt.group(1))
        if val < 50000:
            continue
        ctx_before = txt[max(0, m.start() - 350):m.start()].lower()
        is_caution = ("garantie" in ctx_before or "caution" in ctx_before) and (
            ctx_before.rfind("garantie") > max(ctx_before.rfind("budget"), ctx_before.rfind("prévisionnel"), ctx_before.rfind("enveloppe"), -1)
            or ctx_before.rfind("caution") > max(ctx_before.rfind("budget"), ctx_before.rfind("prévisionnel"), ctx_before.rfind("enveloppe"), -1)
        )
        if ln not in lots:
            lots[ln] = {"titre": None, "montant": None, "caution": None}
        if is_caution:
            lots[ln]["caution"] = val
        elif val > 500000:
            if not lots[ln]["montant"] or val > lots[ln]["montant"]:
                lots[ln]["montant"] = val

    # 3. Sommes globales
    lot_budgets = [v["montant"] for v in lots.values() if v.get("montant")]
    total_budget = sum(lot_budgets) if len(lot_budgets) >= 2 else None

    lot_cautions = [v["caution"] for v in lots.values() if v.get("caution")]
    total_caution = sum(lot_cautions) if len(lot_cautions) >= 2 else None

    # 4. Coût d'achat du dossier (DAO) - ligne par ligne (aucun backtracking)
    cout_dao = None
    for line in txt.splitlines():
        ll = line.lower()
        if "non remboursable" in ll or "coût d’achat" in ll or "coût d'achat" in ll or "cout d'achat" in ll:
            m_dao = re.search(rf"\(({AMT_RE})\)", line)
            if m_dao:
                dv = _to_int(m_dao.group(1))
                if 5000 <= dv <= 1000000:
                    cout_dao = dv
                    break

    # 5. Caution unique si pas multi-lots - ligne par ligne
    if not total_caution:
        for line in txt.splitlines():
            ll = line.lower()
            if "garantie de soumission" in ll or "caution de soumission" in ll or "garantie d'offre" in ll or "garantie d’offre" in ll:
                m_c = re.search(rf"\(({AMT_RE})\)", line)
                if m_c:
                    cv = _to_int(m_c.group(1))
                    if cv > 50000:
                        total_caution = cv
                        break

    return lots, total_budget, total_caution, cout_dao


def main():
    conn = sqlite3.connect(DB_PATH, timeout=60)
    c = conn.cursor()
    rows = c.execute("""
        SELECT id, source_file, budget_previsionnel_fcfa, garantie_soumission_fcfa, cout_acquisition_dossier_fcfa
        FROM annonces_avis
        WHERE source_file IS NOT NULL
    """).fetchall()

    updated_avis = 0
    inserted_lots = 0

    for idx, (aid, sf, cur_bg, cur_caut, cur_dao) in enumerate(rows, 1):
        p = Path(sf)
        if not p.exists():
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        lots, tot_bg, tot_caut, dao = parse_lots_and_financials(txt)

        sets = []
        params = []
        if tot_bg and (not cur_bg or tot_bg > cur_bg):
            sets.append("budget_previsionnel_fcfa = ?")
            params.append(tot_bg)
        if tot_caut and (not cur_caut or tot_caut > cur_caut):
            sets.append("garantie_soumission_fcfa = ?")
            params.append(tot_caut)
        if dao and not cur_dao:
            sets.append("cout_acquisition_dossier_fcfa = ?")
            params.append(dao)
        if len(lots) > 1:
            sets.append("nombre_lots = ?")
            params.append(len(lots))
            sets.append("allotissement_type = ?")
            params.append("Lots multiples")

        if sets:
            params.append(aid)
            c.execute(f"UPDATE annonces_avis SET {', '.join(sets)} WHERE id = ?", params)
            updated_avis += 1

        if len(lots) >= 2:
            existing_lots = c.execute("SELECT COUNT(*) FROM detail_lots WHERE annonce_id = ?", (aid,)).fetchone()[0]
            if existing_lots == 0:
                for ln in sorted(lots.keys()):
                    linfo = lots[ln]
                    c.execute(
                        "INSERT INTO detail_lots (annonce_id, numero_lot, titre, montant_fcfa, caution_fcfa) VALUES (?, ?, ?, ?, ?)",
                        (aid, f"Lot {ln}", linfo["titre"], linfo["montant"], linfo["caution"]),
                    )
                    inserted_lots += 1

        if idx % 1000 == 0:
            conn.commit()
            print(f"  ... {idx}/{len(rows)} traités (maj={updated_avis}, lots={inserted_lots})", flush=True)

    conn.commit()
    conn.close()
    print(f"[Enrichissement terminé] Avis mis à jour : {updated_avis} | Lots détaillés insérés : {inserted_lots}")


if __name__ == "__main__":
    main()
