#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/deep_enrich_all_bulletins.py
====================================
Parcourt l'ensemble des 389 PDFs officiels de la DGCMEF.
Pour chaque bulletin dont le volume financier est nul (N.C.) ou dont le nombre d'avis
est à 0 :
  - Détecte automatiquement la section AVIS via le sommaire officiel.
  - Compte le nombre réel d'avis d'appels d'offres / demandes de prix.
  - Extrait les budgets prévisionnels (TTC / HTVA) annoncés.
  - Met à jour data_bulletins_calendrier.json et web/app/assets/data_bulletins.js.
"""

import re
import json
import time
from pathlib import Path
import pdfplumber

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_JSON = BASE_DIR / "data_bulletins_calendrier.json"
DATA_JS = BASE_DIR / "web/app/assets/data_bulletins.js"
PDF_DIR = BASE_DIR / "telechargements_pdf"

def clean_amount(val_str):
    if not val_str:
        return 0
    s = re.sub(r'[^\d]', '', str(val_str))
    try:
        return int(s)
    except:
        return 0

def parse_pdf_toc(pdf):
    tot_pages = len(pdf.pages)
    avis_start = None
    res_start = None

    for p_idx in [1, 0, 2]:
        if p_idx >= tot_pages:
            continue
        try:
            txt = pdf.pages[p_idx].extract_text() or ''
        except Exception:
            continue

        if 'AVIS' in txt or 'RESULTATS' in txt:
            # Recherche page début des avis
            m_avis = re.findall(r'AVIS[^\n]*?P\.?\s*(\d+)|Marchés de fournitures[^\n]*?P\.?\s*(\d+)', txt, re.I)
            if m_avis:
                pages = [int(p[0] or p[1]) for p in m_avis if (p[0] or p[1])]
                if pages:
                    avis_start = min(pages)
            # Recherche page début des résultats
            m_res = re.findall(r'RESULTATS[^\n]*?P\.?\s*(\d+)|Ministères[^\n]*?P\.?\s*(\d+)', txt, re.I)
            if m_res:
                pages = [int(p[0] or p[1]) for p in m_res if (p[0] or p[1])]
                if pages:
                    res_start = min(pages)
            if avis_start or res_start:
                break

    if not avis_start and tot_pages > 15:
        avis_start = int(tot_pages * 0.45)

    return avis_start, res_start

def scan_bulletin_pdf(pdf_path: Path):
    try:
        with pdfplumber.open(pdf_path) as pdf:
            tot_pages = len(pdf.pages)
            avis_start, _ = parse_pdf_toc(pdf)

            if not avis_start or avis_start >= tot_pages:
                avis_start = max(1, int(tot_pages * 0.4))

            avis_cnt = 0
            budget_tot = 0

            for p_no in range(avis_start - 1, tot_pages):
                try:
                    p_txt = pdf.pages[p_no].extract_text() or ''
                except Exception:
                    continue

                # Détection d'en-tête d'avis
                for line in p_txt.splitlines()[:12]:
                    l_lower = line.lower()
                    if any(w in l_lower for w in [
                        'avis d’appel', 'avis d\'appel', 'demande de prix',
                        'demande de proposition', 'manifestation d’intérêt',
                        'manifestation d\'intérêt', 'avis à manifestation'
                    ]):
                        avis_cnt += 1
                        break

                # Extraction des budgets TTC
                m = re.findall(r'\(?(\d[\d\s\n]{4,}\d)\)?\s*(?:f\s*cfa|fcfa|francs?\s*cfa)?\s*ttc', p_txt, re.I)
                if m:
                    clean_nums = [clean_amount(x) for x in m if clean_amount(x) > 500000]
                    if clean_nums:
                        budget_tot += max(clean_nums)

            return avis_cnt, budget_tot
    except Exception as e:
        return 0, 0

def main():
    print("=" * 65)
    print("   ENRICHISSEMENT PROFOND DE TOUS LES BULLEINS PDF DGCMEF")
    print("=" * 65)

    if not DATA_JSON.exists():
        print(f"[ERREUR] Fichier introuvable : {DATA_JSON}")
        return

    data = json.loads(DATA_JSON.read_text(encoding="utf-8"))
    print(f"Total bulletins chargés : {len(data)}")

    targets = [b for b in data if (b.get('budget_fcfa', 0) == 0 or b.get('avis', 0) == 0) and b.get('pdf_filename')]
    print(f"Bulletins cibles à enrichir depuis le PDF : {len(targets)}")

    enriched_count = 0
    total_added_budget = 0
    start_time = time.time()

    for idx, b in enumerate(targets, 1):
        fn = b.get('pdf_filename')
        p = PDF_DIR / fn
        if not p.exists():
            continue

        ac, bg = scan_bulletin_pdf(p)

        changed = False
        if ac > b.get('avis', 0):
            b['avis'] = ac
            changed = True
        if bg > b.get('budget_fcfa', 0):
            total_added_budget += (bg - b.get('budget_fcfa', 0))
            b['budget_fcfa'] = bg
            changed = True

        if changed:
            b['total_actes'] = b.get('avis', 0) + b.get('resultats', 0)
            enriched_count += 1

        if idx % 15 == 0 or idx == len(targets):
            print(f"[{idx}/{len(targets)}] {b['label']} => Avis: {b.get('avis', 0)}, Budget: {b.get('budget_fcfa', 0):,} FCFA (Enrichis: {enriched_count})")
            # Sauvegarde intermédiaire
            DATA_JSON.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            DATA_JS.write_text(f"// Généré automatiquement — Répertoire des Bulletins Quotidiens DGCMEF avec PDFs et Calendrier\nwindow.DATA_BULLETINS = {json.dumps(data, ensure_ascii=False)};\n", encoding="utf-8")

    duration = round(time.time() - start_time, 1)
    print("=" * 65)
    print(f"[TERMINÉ] en {duration}s | Bulletins enrichis : {enriched_count} | Volume additionnel extrait : {total_added_budget:,} FCFA")
    print(f"Fichiers synchronisés : {DATA_JSON.name} et {DATA_JS.name}")

if __name__ == "__main__":
    main()
