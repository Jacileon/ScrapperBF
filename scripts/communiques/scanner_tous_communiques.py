# -*- coding: utf-8 -*-
import sys as _sys; from pathlib import Path as _Path; _ROOT = str(_Path(__file__).resolve().parents[2]); (_ROOT not in _sys.path and _sys.path.insert(0, _ROOT))
"""
scanner_tous_communiques.py
Scanne séquentiellement l'intégralité des 375 bulletins DGCMEF :
1. Extraction texte par pypdfium2.
2. Détection précise des pages de communiqués, additifs, rectificatifs, reports et annulations.
3. Pour chaque page détectée, analyse fine :
   - Numéro de page physique
   - Type : COMMUNIQUÉ, ADDITIF, RECTIFICATIF, REPORT DE DATE, ANNULATION, PROROGATION
   - Titre / Autorité émettrice
   - Extrait du texte (contenant la référence du marché et la nouvelle date si report)
4. Sauvegarde dans `rapport_communiques_detectes.json`.
"""

import os
import re
import sys
import json
import glob
import time
from pathlib import Path
import pypdfium2 as pdfium

KW_PATTERNS = [
    ("REPORT_DE_DATE", re.compile(r'\b(REPORT\s+DE\s+DATE|AVIS\s+DE\s+REPORT|PROROGATION\s+DE\s+D[EÉ]LAI)\b', re.I)),
    ("ANNULATION", re.compile(r'\b(ANNULATION|AVIS\s+D.ANNULATION|D[EÉ]CLAR[EÉ]\s+INFRUCTUEUX)\b', re.I)),
    ("RECTIFICATIF", re.compile(r'\b(RECTIFICATIF|ERRATUM|AVIS\s+RECTIFICATIF)\b', re.I)),
    ("ADDITIF", re.compile(r'\b(ADDITIF|AVIS\s+ADDITIF)\b', re.I)),
    ("COMMUNIQUE", re.compile(r'\b(COMMUNIQU[ÉE]|COMMUNICATION\s+IMPORTANTE)\b', re.I)),
]

def extraire_details_page(txt, p_num):
    # Trouver le type dominant
    type_trouve = None
    for nom_type, pat in KW_PATTERNS:
        if pat.search(txt):
            type_trouve = nom_type
            break
    if not type_trouve:
        return None

    # Nettoyage des lignes
    lignes = [l.strip() for l in txt.splitlines() if l.strip()]
    if not lignes:
        return None

    # Chercher le titre ou l'autorité dans les 6 premières lignes
    titre = "COMMUNIQUÉ OFFICIEL"
    for l in lignes[:6]:
        if len(l) > 10 and not l.isdigit() and not re.search(r'sommaire|quotidien|page', l, re.I):
            titre = l[:130]
            break

    # Chercher mention d'une référence dossier (ex: N°2024-...)
    ref_match = re.search(r'(N°\s*[\d\w\-\/]+)', txt, re.I)
    reference = ref_match.group(1) if ref_match else None

    # Chercher date reportée (ex: reporté au 15 novembre 2024)
    date_report_match = re.search(r'(?:report[ée][es]?|prorog[ée][es]?|nouvelle\s+date)\s+(?:au|pour\s+le)\s+([A-Za-z0-9\s,]+(?:202[456]))', txt, re.I)
    date_report = date_report_match.group(1).strip() if date_report_match else None

    extrait = " ".join(lignes[:5])[:300]

    return {
        "page": p_num,
        "type": type_trouve,
        "titre": titre,
        "reference": reference,
        "date_report": date_report,
        "extrait": extrait,
        "longueur_caracteres": len(txt)
    }

def main():
    t0 = time.time()
    pdf_dict = {}
    for pattern in ['telechargements_pdf_classes/**/*.pdf', 'bulletins_pdf/*.pdf', '*.pdf']:
        for p in glob.glob(pattern, recursive=True):
            if '01_sections_pdf' in p:
                continue
            fname = os.path.basename(p)
            m = re.search(r'(?:N°?|n°?|\s)(\d{4})', fname, re.I)
            if m:
                num = int(m.group(1))
                if num not in pdf_dict:
                    pdf_dict[num] = os.path.abspath(p)

    sorted_nums = sorted(pdf_dict.keys())
    total_docs = len(sorted_nums)
    print(f"Lancement de l'analyse sur {total_docs} bulletins (N°{sorted_nums[0]} à N°{sorted_nums[-1]})...", flush=True)

    tous_resultats = []
    bulletins_avec_com = 0
    total_com_count = 0

    for i, num in enumerate(sorted_nums):
        path = pdf_dict[num]
        fname = os.path.basename(path)
        item = {
            "bulletin_num": num,
            "fichier": fname,
            "chemin": path,
            "total_pages": 0,
            "nb_communiques_trouves": 0,
            "communiques": []
        }

        try:
            doc = pdfium.PdfDocument(path)
            item["total_pages"] = len(doc)
            
            for idx in range(len(doc)):
                p_num = idx + 1
                # Ignorer la couverture (page 1) et le sommaire (page 2)
                if p_num <= 2:
                    continue
                txt = doc[idx].get_textpage().get_text_range()
                det = extraire_details_page(txt, p_num)
                if det:
                    item["communiques"].append(det)

            doc.close()
            item["nb_communiques_trouves"] = len(item["communiques"])
            if item["nb_communiques_trouves"] > 0:
                bulletins_avec_com += 1
                total_com_count += item["nb_communiques_trouves"]

        except Exception as e:
            item["erreur"] = str(e)

        tous_resultats.append(item)

        if (i + 1) % 50 == 0 or (i + 1) == total_docs:
            print(f"[{i+1}/{total_docs}] Bulletins scannés... (Communiqués trouvés : {total_com_count})", flush=True)

    duree = round(time.time() - t0, 2)
    synthese = {
        "date_audit": time.strftime("%Y-%m-%d %H:%M:%S"),
        "duree_secondes": duree,
        "total_bulletins_scannes": total_docs,
        "bulletins_avec_communiques": bulletins_avec_com,
        "total_communiques_detectes": total_com_count,
        "resultats": tous_resultats
    }

    with open("rapport_communiques_detectes.json", "w", encoding="utf-8") as fp:
        json.dump(synthese, fp, ensure_ascii=False, indent=2)

    print(f"\nAUDIT TERMINE en {duree}s !", flush=True)
    print(f"- Bulletins analysés : {total_docs}", flush=True)
    print(f"- Bulletins avec communiqués : {bulletins_avec_com}", flush=True)
    print(f"- Total communiqués répertoriés : {total_com_count}", flush=True)

if __name__ == "__main__":
    main()
