#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/sync_all_avis_to_db.py
==============================
Synchronise l'ensemble des fichiers .md unitaires (03_avis_decoupes / 03_avis)
de telechargements_pdf_classes (2024, 2025, 2026) vers marches_publics_burkina.db,
en corrigeant les artefacts de template (N°3827, N°4106) via le dossier parent
et data_bulletins_calendrier.json, puis reconstruit data.js et data_bulletins.js.
"""

import os
import re
import sys
import json
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from sector_classifier import classify_sector

DB_PATH = BASE_DIR / "marches_publics_burkina.db"
CAL_JSON = BASE_DIR / "data_bulletins_calendrier.json"

AMT_NUM_RE = r"(?:\d{1,3}(?:[ \xa0.]\d{3})+|\d{5,13})"


def _to_int(s: str) -> int:
    if not s:
        return 0
    d = re.sub(r"[^\d]", "", s)
    return int(d) if d else 0


def extract_avis_financials_safe(txt: str):
    """Extraction déterministe rapide et sans backtracking des montants financiers."""
    txt = txt[:8000]
    budget = None
    caution = None
    cout_dao = None

    # 1. Somme multi-lots
    lot_matches = re.findall(
        rf"lot\s*\d+\s*:[^\n]{{0,120}}?\(({AMT_NUM_RE})\)\s*(?:de\s*)?(?:f\s*cfa|fcfa|francs?\s*cfa)?\s*ttc",
        txt, re.I,
    )
    if len(lot_matches) >= 2:
        s_lots = sum(_to_int(x) for x in lot_matches)
        if s_lots > 500000:
            budget = s_lots

    # 2. Enveloppe / montant prévisionnel / maximum
    if not budget:
        for idx, l in enumerate(txt.splitlines()[:60]):
            ll = l.lower()
            if any(k in ll for k in ("prévisionnel", "previsionnel", "enveloppe", "montant maximum", "maximum")):
                block = " ".join(txt.splitlines()[max(0, idx - 1):idx + 4])
                m_ttc = re.findall(rf"\(?({AMT_NUM_RE})\)?\s*(?:de\s*)?(?:f\s*cfa|fcfa|francs?\s*cfa)?\s*ttc", block, re.I)
                nums = [_to_int(x) for x in m_ttc if _to_int(x) > 500000]
                if nums:
                    budget = max(nums)
                    break
                m_gen = re.findall(rf"\(?({AMT_NUM_RE})\)?\s*(?:de\s*)?(?:f\s*cfa|fcfa|francs?\s*cfa)", block, re.I)
                nums2 = [_to_int(x) for x in m_gen if _to_int(x) > 500000]
                if nums2:
                    budget = max(nums2)
                    break

    # 3. Caution / garantie de soumission
    m_caut = re.findall(
        rf"(?:garantie|caution)\s*(?:de\s*soumission|d['’]offre)[^\n]{{0,100}}?\(?({AMT_NUM_RE})\)?\s*(?:f\s*cfa|fcfa|francs)",
        txt, re.I,
    )
    if m_caut:
        cnums = [_to_int(x) for x in m_caut if _to_int(x) > 50000]
        if cnums:
            caution = max(cnums)

    # 4. Coût DAO
    m_dao = re.search(
        rf"(?:non\s*remboursable|dossier)[^\n]{{0,80}}?\(?({AMT_NUM_RE})\)?\s*(?:f\s*cfa|fcfa|francs)",
        txt, re.I,
    )
    if m_dao:
        dv = _to_int(m_dao.group(1))
        if 5000 <= dv <= 500000:
            cout_dao = dv

    return budget, caution, cout_dao


def parse_yaml_and_body(text: str):
    """Sépare le frontmatter YAML et le corps Markdown."""
    meta = {}
    body = text
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            yaml_block = parts[1]
            body = parts[2]
            for line in yaml_block.splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip().strip('"').strip("'")
    # Extraire la section contenu intégral si présente
    idx = body.find("## Contenu intégral")
    if idx != -1:
        body_clean = body[idx:]
    else:
        body_clean = body
    return meta, body_clean


def detect_type_procedure(body: str) -> str:
    head = body[:700].lower()
    if "manifestation" in head and ("intérêt" in head or "interet" in head):
        return "Manifestation d’intérêt"
    if "appel d’offres" in head or "appel d'offres" in head:
        if "accélér" in head or "acceler" in head:
            return "Appel d’offres accéléré"
        return "Appel d’offres ouvert"
    if "demande de propositions" in head or "demande de proposition" in head:
        return "Demande de propositions"
    if "demande de prix" in head:
        return "Demande de prix"
    if "recrutement" in head:
        return "Avis de recrutement"
    return "Demande de prix"


def extract_reference(body: str):
    lines = [l.strip() for l in body.splitlines()[:25] if l.strip()]
    joined = "\n".join(lines)
    m = re.search(
        r"(?:Avis[^\n]*?\n)?N\s*[°o]\s*:?\s*([0-9A-Z][0-9A-Z/\-_.() ]{3,55}?)(?=\s+du\s+|\s+relatif|\s+pour|\s*\n|$)",
        joined,
        re.I,
    )
    if m:
        ref = re.sub(r"\s+", " ", m.group(1)).strip(" :.-")
        if len(ref) >= 4 and not ref.isdigit():
            return f"N°{ref}"
    # Fallback line starting with N°
    for l in lines:
        m2 = re.match(r"^N\s*[°o]?\s*:?\s*(\d{4}[-/][^\s,;.]{3,45})", l, re.I)
        if m2:
            return f"N°{m2.group(1)}"
    return None


def extract_financement(body: str, fallback_year: str):
    m = re.search(r"Financement\s*:\s*([^\n]+)", body, re.I)
    fin = m.group(1).strip().rstrip(".") if m else None
    yr = fallback_year
    if fin:
        my = re.search(r"\b(202[3-7])\b", fin)
        if my:
            yr = my.group(1)
    return fin, yr


def extract_deadline(body: str):
    # Chercher la date limite autour de "au plus tard" / "date limite" / "remise des offres"
    date_str = None
    heure_str = None
    for pat in [
        r"(?:au\s+plus\s+tard\s+(?:le\s+)?|date\s+limite[^\n:]*?:?\s*(?:le\s+)?)((?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)?\s*\d{1,2}(?:er)?\s+[a-zéûë]+\s+\d{4}|\d{1,2}[/-]\d{1,2}[/-]\d{4})",
        r"(?:dépôt\s+des\s+offres|remises?\s+des\s+offres|plis\s+doivent)[^\n]{0,80}?(\d{1,2}(?:er)?\s+[a-zéûë]+\s+\d{4}|\d{1,2}[/-]\d{1,2}[/-]\d{4})",
    ]:
        m = re.search(pat, body, re.I)
        if m:
            date_str = re.sub(r"\s+", " ", m.group(1)).strip()
            # Chercher l'heure dans les 120 chars suivants
            tail = body[m.end():m.end() + 140]
            mh = re.search(r"(\d{1,2})\s*[hH:]\s*(\d{2})?\s*(?:TU|GMT|heures?)?", tail, re.I)
            if mh:
                hh = int(mh.group(1))
                mm = int(mh.group(2) or 0)
                if 6 <= hh <= 20:
                    heure_str = f"{hh:02d}:{mm:02d} TU"
            break
    return date_str, heure_str


def extract_delai_execution(body: str):
    m = re.search(
        r"d[ée]lai\s+d[’']ex[ée]cution[^\n.]{0,60}?(?:\((\d{1,4})\)\s*jours|\b(\d{1,4})\s*jours|\((\d{1,2})\)\s*mois|\b(\d{1,2})\s*mois)",
        body,
        re.I,
    )
    if m:
        if m.group(1) or m.group(2):
            return int(m.group(1) or m.group(2))
        if m.group(3) or m.group(4):
            return int(m.group(3) or m.group(4)) * 30
    return None


def extract_extra_fields(body: str, autorite: str):
    # Marché réservé
    reserved = None
    mr = re.search(r"(réservé(?:e|s)?\s+aux\s+[^\n.]{5,90})", body, re.I)
    if mr:
        reserved = re.sub(r"\s+", " ", mr.group(1)).strip().rstrip(".")

    # Qualifications / agréments
    qual = None
    mq = re.search(r"((?:agrément|agrement)\s+technique[^\n.]{3,90}|catégorie\s+[A-Z0-9]{1,4}\s*(?:minimum|requis|ou\s+plus)?)", body, re.I)
    if mq:
        qual = re.sub(r"\s+", " ", mq.group(1)).strip().rstrip(".")

    # Lieu de dépôt
    depot = None
    md = re.search(r"(?:déposées?|remises?|parvenir)\s+(?:à|au|dans|en)\s+([^\n.]{8,140})", body, re.I)
    if md:
        depot = re.sub(r"\s+", " ", md.group(1)).strip().rstrip(".")

    # Contacts / Tél
    contacts = None
    mc = re.search(r"(?:Tél|Téléphone|Tel)\s*:?\s*([0-9\s/().+-]{8,45})", body, re.I)
    if mc:
        contacts = "Tél : " + re.sub(r"\s+", " ", mc.group(1)).strip()

    # Nombre de lots
    lots_cnt = 1
    lot_nums = set(re.findall(r"\blot\s*(\d{1,2})\b", body, re.I))
    if len(lot_nums) > 1:
        lots_cnt = len(lot_nums)
    else:
        ml = re.search(r"\((\d{1,2})\)\s*lots", body, re.I)
        if ml:
            lots_cnt = int(ml.group(1))
    allot_type = "Lots multiples" if lots_cnt > 1 else "Lot unique"

    # Ministère tutelle
    ministere = None
    if autorite and "MINISTERE" in autorite.upper():
        ministere = autorite.strip()

    return reserved, qual, depot, contacts, lots_cnt, allot_type, ministere


def main():
    print("=" * 70)
    print("   SYNCHRONISATION COMPLÈTE DES AVIS (.md -> SQLite -> Front)")
    print("=" * 70)

    # Charger calendrier de référence pour dates exactes
    cal_map = {}
    if CAL_JSON.exists():
        cal = json.loads(CAL_JSON.read_text(encoding="utf-8"))
        for b in cal:
            num = re.search(r"(\d{4})", str(b.get("num", "")))
            if num:
                cal_map[num.group(1)] = b

    conn = sqlite3.connect(DB_PATH, timeout=60)
    c = conn.cursor()

    # 1. Nettoyage des 7 lignes parasites 02_sections_md et normalisation N°4513 / N°4514
    c.execute("DELETE FROM detail_lots WHERE annonce_id IN (SELECT id FROM annonces_avis WHERE source_file LIKE '%02_sections_md%')")
    c.execute("DELETE FROM annonces_avis WHERE source_file LIKE '%02_sections_md%'")
    deleted_sec = c.rowcount
    c.execute("UPDATE annonces_avis SET numero_bulletin = 'Quotidien N°4513' WHERE numero_bulletin = 'N°4513'")
    c.execute("UPDATE annonces_avis SET numero_bulletin = 'Quotidien N°4514' WHERE numero_bulletin = 'N°4514'")
    conn.commit()
    print(f"[Nettoyage] Lignes 02_sections_md supprimées : {deleted_sec} | N°4513/4514 normalisés")

    # IDs déjà présents en base (pour préserver les extractions LLM existantes 4503..4540)
    existing_ids = set(r[0] for r in c.execute("SELECT id FROM annonces_avis").fetchall())
    # Suivre aussi quels bulletins ont déjà des annonces propres en base
    existing_by_num = {}
    for (nb,) in c.execute("SELECT numero_bulletin FROM annonces_avis WHERE numero_bulletin IS NOT NULL").fetchall():
        mn = re.search(r"(\d{4})", str(nb))
        if mn:
            existing_by_num[mn.group(1)] = existing_by_num.get(mn.group(1), 0) + 1

    print(f"[Base actuelle] {len(existing_ids)} annonces sur {len(existing_by_num)} bulletins.")

    # 2. Parcourir tous les dossiers 03_avis* de 2024, 2025, 2026
    avis_folders = []
    for avis_dir in sorted(Path("telechargements_pdf_classes").glob("*/*/*/03_avis*")):
        for sub in sorted(avis_dir.iterdir()):
            if sub.is_dir():
                avis_folders.append(sub)

    inserted = 0
    skipped_existing_id = 0
    skipped_artifact = 0
    bulletins_touched = set()

    for sub in avis_folders:
        mn_dir = re.search(r"(\d{4})", sub.name)
        if not mn_dir:
            continue
        real_num = mn_dir.group(1)
        is_bis = "bis" in sub.name.lower()
        real_label = f"Quotidien N°{real_num}" + (" (bis)" if is_bis else "")

        md_files = sorted([f for f in sub.iterdir() if f.suffix == ".md" and not f.name.startswith("_")])
        if not md_files:
            continue

        # Vérifier si ce dossier contient des fichiers portant déjà le vrai numéro
        # (ex: Quotidien N°4517 contient 16 fichiers N4517 + 214 vieux résidus N3827)
        matching_files = [f for f in md_files if f"N{real_num}" in f.name or f"N°{real_num}" in f.name]
        if matching_files:
            chosen_files = matching_files
            skipped_artifact += (len(md_files) - len(matching_files))
        else:
            # Tous les fichiers du dossier sont mal nommés (ex: N3827 dans Quotidien n°4494) -> tous appartiennent à real_num !
            chosen_files = md_files

        # Récupérer date de parution de référence
        cal_info = cal_map.get(real_num, {})
        ref_date_fr = cal_info.get("date_fr") or cal_info.get("date")
        ref_year = str(cal_info.get("year") or "2026")
        if ref_date_fr:
            ref_date_fr = ref_date_fr[0].upper() + ref_date_fr[1:]

        for seq_idx, md_path in enumerate(chosen_files, 1):
            raw_txt = md_path.read_text(encoding="utf-8", errors="ignore")
            meta, body = parse_yaml_and_body(raw_txt)

            # Construire un ID garanti unique et fidèle au vrai bulletin
            raw_id = meta.get("id") or md_path.stem
            # Si raw_id mentionne un faux numéro (3827, 4106) alors que real_num est différent, réécrire l'ID
            m_id_num = re.search(r"(\d{4})", raw_id)
            if m_id_num and m_id_num.group(1) != real_num:
                aid = f"Quotidien_N{real_num}_avis_{seq_idx:03d}"
            else:
                aid = raw_id

            if aid in existing_ids:
                skipped_existing_id += 1
                continue

            # Vérifier la date_parution : éviter "lundi 04 Mars 2024" ou "28 mars 2025" si le bulletin est de 2025/2026
            dp = meta.get("date_parution") or ""
            if not dp or ("3827" in (meta.get("bulletin") or "")) or ("4106" in (meta.get("bulletin") or "")) or (ref_year not in dp):
                dp = ref_date_fr or dp or f"Année {ref_year}"

            autorite = meta.get("autorite_contractante") or "Autorité contractante"
            objet = meta.get("objet") or "Avis de marché public"
            categorie = meta.get("categorie") or "Fournitures et Services courants"
            pages = meta.get("pages") or "p. 1"

            type_proc = detect_type_procedure(body)
            ref_dossier = extract_reference(body)
            financement, ex_budg = extract_financement(body, ref_year)
            budget, caution, cout_dao = extract_avis_financials_safe(body)
            dl_date, dl_heure = extract_deadline(body)
            delai_exec = extract_delai_execution(body)
            reserved, qual, depot, contacts, lots_cnt, allot_type, ministere = extract_extra_fields(body, autorite)
            secteur = classify_sector(objet=objet, categorie=categorie, autorite=autorite)

            c.execute("""
                INSERT OR IGNORE INTO annonces_avis (
                    id, source_file, numero_bulletin, date_parution, pages,
                    categorie_marche, type_procedure, reference_dossier, autorite_contractante,
                    ministere_tutelle, objet_marche, allotissement_type, nombre_lots,
                    budget_previsionnel_fcfa, garantie_soumission_fcfa, cout_acquisition_dossier_fcfa,
                    source_financement, exercice_budgetaire, date_limite_depot, heure_limite_depot,
                    delai_execution_jours, lieu_depot_offres, marche_reserve,
                    qualifications_ou_agrement, contacts_renseignements, secteur_activite
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                aid, str(md_path), real_label, dp, pages,
                categorie, type_proc, ref_dossier, autorite,
                ministere, objet, allot_type, lots_cnt,
                budget, caution, cout_dao,
                financement, ex_budg, dl_date, dl_heure,
                delai_exec, depot, reserved,
                qual, contacts, secteur
            ))
            existing_ids.add(aid)
            inserted += 1
            bulletins_touched.add(real_num)

        if inserted % 1000 == 0 and inserted > 0:
            conn.commit()
            print(f"  ... {inserted} avis insérés ({len(bulletins_touched)} bulletins)", flush=True)

    conn.commit()
    total_final = c.execute("SELECT COUNT(*) FROM annonces_avis").fetchone()[0]
    distinct_b = c.execute("SELECT COUNT(DISTINCT numero_bulletin) FROM annonces_avis").fetchone()[0]
    conn.close()

    print(f"[Insertion terminée] Nouveaux avis insérés : {inserted} sur {len(bulletins_touched)} bulletins")
    print(f"[Ignorés] Déjà en base : {skipped_existing_id} | Résidus artefacts filtrés : {skipped_artifact}")
    print(f"[Total SQLite] {total_final} annonces réparties sur {distinct_b} bulletins distincts !")


if __name__ == "__main__":
    main()
