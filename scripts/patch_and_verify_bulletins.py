#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/patch_and_verify_bulletins.py
======================================
Script d'audit, de réparation automatique et de consolidation financière pérenne
pour l'ensemble des bulletins, avis et résultats de marchés publics.

Rôle :
  1. Détecte et extrait les budgets prévisionnels et cautions manquants dans les avis (annonces_avis).
  2. Détecte et extrait les montants de lots manquants dans les résultats (resultats_lots).
  3. Met à jour la base SQLite marches_publics_burkina.db.
  4. Reconstruit les exports frontend synchronisés (data.js, data_bulletins.js).
  5. S'exécute automatiquement après chaque cycle de scraping quotidien pour éviter toute régression.
"""

import os
import re
import json
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "marches_publics_burkina.db"

def clean_amount(val_str):
    if not val_str:
        return 0
    s = str(val_str).replace(' ', '').replace('\xa0', '').replace('.', '').replace(',', '').replace('\n', '').strip()
    try:
        return int(s)
    except:
        return 0

def extract_avis_financials(txt: str):
    """Extrait avec haute précision le budget prévisionnel et la caution à partir du texte d'une annonce."""
    budget = None
    caution = None
    cout_dao = None

    # 1. Somme multi-lots si plusieurs lots chiffrés
    lot_matches = re.findall(
        r'lot\s*(\d+)\s*:[^\n]*?(?:(?:htva[^\n]*?ttc\s*:?|ttc\s*:?)[^\n]*?\((\d[\d\s]{4,}\d)\)|\((\d[\d\s]{4,}\d)\)\s*(?:de\s*)?(?:f\s*cfa|fcfa|francs?\s*cfa)?\s*ttc)',
        txt, re.I
    )
    if len(lot_matches) >= 2:
        lot_sums = sum(clean_amount(b[1] or b[2]) for b in lot_matches)
        if lot_sums > 500000:
            budget = lot_sums

    # 2. Maximum dans les demandes de prix à commandes
    if not budget:
        m_max = re.search(r'maximum\s*:[^\n]*?\((\d[\d\s]{4,}\d)\)\s*(?:de\s*)?(?:f\s*cfa|fcfa|francs?\s*cfa)?\s*ttc', txt, re.I)
        if m_max:
            val = clean_amount(m_max.group(1))
            if val > 500000:
                budget = val

    # 3. Lignes mentionnant expressément prévisionnel / enveloppe
    if not budget:
        lines = txt.splitlines()
        for idx, l in enumerate(lines):
            l_lower = l.lower()
            if any(k in l_lower for k in ['prévisionnel', 'previsionnel', 'enveloppe financière', 'enveloppe prévisionnelle']):
                block = ' '.join(lines[max(0, idx-1):min(len(lines), idx+6)])
                # Chercher TTC en priorité
                m = re.findall(r'\(?(\d[\d\s]{4,}\d)\)?\s*(?:de\s*)?(?:f\s*cfa|fcfa|francs?\s*cfa)?\s*ttc', block, re.I)
                if m:
                    nums = [clean_amount(x) for x in m if clean_amount(x) > 500000]
                    if nums:
                        budget = max(nums)
                        break
                # Chercher F CFA générique
                m2 = re.findall(r'\(?(\d[\d\s]{4,}\d)\)?\s*(?:de\s*)?(?:f\s*cfa|fcfa|francs?\s*cfa)', block, re.I)
                if m2:
                    nums = [clean_amount(x) for x in m2 if clean_amount(x) > 500000]
                    if nums:
                        budget = max(nums)
                        break

    # 4. Extraction caution / garantie de soumission
    m_caut = re.findall(r'(?:garantie|caution)\s*(?:de\s*soumission|d[\'’]offre)[^\n]*?\(?(\d[\d\s]{4,}\d)\)?\s*(?:f\s*cfa|fcfa|francs)', txt, re.I)
    if m_caut:
        caut_nums = [clean_amount(x) for x in m_caut if clean_amount(x) > 50000]
        if caut_nums:
            caution = max(caut_nums)

    # 5. Extraction coût d'acquisition dossier (DAO)
    m_dao = re.search(r'(?:non\s*remboursable|dossier)[^\n]*?\(?(\d[\d\s]{3,}\d)\)?\s*(?:f\s*cfa|fcfa|francs)', txt, re.I)
    if m_dao:
        d_val = clean_amount(m_dao.group(1))
        if 5000 <= d_val <= 500000:
            cout_dao = d_val

    return budget, caution, cout_dao

def patch_annonces_avis(conn):
    """Répare les budgets et cautions manquants dans annonces_avis."""
    cur = conn.cursor()
    cur.execute("SELECT id, source_file, budget_previsionnel_fcfa, garantie_soumission_fcfa, cout_acquisition_dossier_fcfa FROM annonces_avis")
    rows = cur.fetchall()

    updated = 0
    recovered_budget = 0

    for aid, sf, bg, caut, dao in rows:
        needs_bg = not bg or bg == 0
        needs_caut = not caut or caut == 0
        needs_dao = not dao or dao == 0

        if not (needs_bg or needs_caut or needs_dao):
            continue

        p = Path(sf) if sf else None
        if not p or not p.exists():
            continue

        try:
            txt = p.read_text(encoding="utf-8")
        except Exception:
            continue

        ext_bg, ext_caut, ext_dao = extract_avis_financials(txt)

        set_clauses = []
        params = []

        if needs_bg and ext_bg:
            set_clauses.append("budget_previsionnel_fcfa = ?")
            params.append(ext_bg)
            recovered_budget += ext_bg

        if needs_caut and ext_caut:
            set_clauses.append("garantie_soumission_fcfa = ?")
            params.append(ext_caut)

        if needs_dao and ext_dao:
            set_clauses.append("cout_acquisition_dossier_fcfa = ?")
            params.append(ext_dao)

        if set_clauses:
            params.append(aid)
            cur.execute(f"UPDATE annonces_avis SET {', '.join(set_clauses)} WHERE id = ?", params)
            updated += 1

    conn.commit()
    print(f"[OK] Annonces avis auditées : {len(rows)} | Mises à jour : {updated} | Budget récupéré : {recovered_budget:,} FCFA")
    return updated, recovered_budget

def patch_resultats_lots(conn):
    """Répare les montants manquants dans resultats_lots extraits depuis intitule_lot."""
    cur = conn.cursor()
    cur.execute("""
        SELECT id, intitule_lot, montant_attribue_max_fcfa
        FROM resultats_lots
        WHERE montant_attribue_max_fcfa IS NULL OR montant_attribue_max_fcfa = 0
    """)
    rows = cur.fetchall()

    updated = 0
    for lid, intitule, amt in rows:
        if not intitule:
            continue
        # Chercher format (XX XXX XXX) FCFA TTC
        m = re.findall(r'\(?(\d[\d\s]{5,}\d)\)?\s*(?:f\s*cfa|fcfa|francs?\s*cfa)?\s*ttc', intitule, re.I)
        if m:
            nums = [clean_amount(x) for x in m if clean_amount(x) > 500000]
            if nums:
                val = max(nums)
                cur.execute("UPDATE resultats_lots SET montant_attribue_max_fcfa = ?, montant_attribue_min_fcfa = COALESCE(montant_attribue_min_fcfa, ?) WHERE id = ?", (val, val, lid))
                updated += 1

    conn.commit()
    print(f"[OK] Résultats lots audités : {len(rows)} | Lots complétés depuis l'intitulé : {updated}")
    return updated

def main():
    print("=" * 65)
    print("   VEILLE BF — PATCH & VÉRIFICATION DES BULLETINS ET MARCHÉS")
    print("=" * 65)

    if not DB_PATH.exists():
        print(f"[ERREUR] Base de données introuvable : {DB_PATH}")
        return

    conn = sqlite3.connect(DB_PATH)
    
    # 1. Patch annonces_avis
    up_avis, rec_bg = patch_annonces_avis(conn)

    # 2. Patch resultats_lots
    up_lots = patch_resultats_lots(conn)

    conn.close()

    # 3. Synchronisation Frontend
    print("\n--- Synchronisation des fichiers front-end ---")
    os.system("python export_db_to_front.py")
    os.system("python scratch/build_bulletins_index.py")

    print("\n[SUCCÈS] Vérification terminée et patch appliqué avec succès.")

if __name__ == "__main__":
    main()
