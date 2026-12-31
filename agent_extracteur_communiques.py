#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
agent_extracteur_communiques.py — SUPER AGENT 1 : Extracteur & Numéroteur (pdfplumber + Regex)
===============================================================================================
Rôle :
  1. Scanne les bulletins PDF DGCMEF disponibles (ou un bulletin ciblé).
  2. Pré-filtre les pages candidates avec pypdfium2 (vitesse C++), puis analyse
     chaque page candidate avec `pdfplumber` :
     - Détection géométrique des encarts crème / beige (`is_creme`) et crop exact.
     - Segmentation textuelle par Regex multi-motifs pour isoler chaque communiqué
       individuel (COMMUNIQUÉ, AVIS ADDITIF, RECTIFICATIF, REPORT DE DATE, PROROGATION,
       ANNULATION, ERRATUM, DÉCISION ARCOP).
     - Exclusion stricte des faux positifs (ex: "non communiqué", "communiqué par").
  3. Numérote séquentiellement chaque communiqué par bulletin (`numero_ordre` = 1, 2, ... ;
     ID = `Quotidien_N{num}_com_{ordre:03d}`).
  4. Stocke le texte intégral brut (`texte_integral`) et les métadonnées de position
     dans la table `communiques` de `marches_publics_burkina.db`.

Usage :
  python agent_extracteur_communiques.py --all
  python agent_extracteur_communiques.py --limit 30
  python agent_extracteur_communiques.py --bulletin 4538
"""

import os
import re
import sys
import json
import glob
import logging
import time
import sqlite3
import argparse
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple

log = logging.getLogger("agent_extracteur_communiques")

import pypdfium2 as pdfium
import pdfplumber

DB_PATH = Path("marches_publics_burkina.db")

# ==============================================================================
# PATTERNS REGEX DE DÉTECTION ET SEGMENTATION DES COMMUNIQUÉS
# ==============================================================================

# Mots-clés forts d'ouverture / présence d'un vrai communiqué (exclut "non communiqué")
STRONG_TRIGGER_RE = re.compile(
    r'(?:'
    r'(?<!non\s)(?<!non-)\bCOMMUNIQU[ÉE]S?\b(?!\s+(?:dans|par|au\s+public|à\s+la\s+presse))'
    r'|\bAVIS\s+(?:ADDITIF|RECTIFICATIF|DE\s+REPORT|D[\'’]ANNULATION|DE\s+PROROGATION)\b'
    r'|\bRECTIFICATIF\s+(?:PORTANT\s+SUR|DES\s+R[EÉ]SULTATS|DU\s+R[EÉ]SULTAT|DE\s+L[\'’]AVIS|DE\s+LA\s+SYNTH[ÈE]SE|N°|À\s+L[\'’]AVIS|AU\s+R[EÉ]SULTAT)\b'
    r'|\b(?:PROROGATION|REPORT)\s+(?:DE\s+D[EÉ]LAI|DE\s+DATE|D[\'’]OUVERTURE)\b'
    r'|\bERRATUM\b'
    r'|\bD[EÉ]CISION\s+(?:N°\s*\d+[^\n]*ARCOP|DE\s+L[\'’]ARCOP)\b'
    r')',
    re.IGNORECASE
)

# Faux positifs fréquents dans les résultats ou avis standards
FALSE_POSITIVE_LINE_RE = re.compile(
    r'(?:'
    r'\bnon\s+communiqu[ée]s?\b'
    r'|\bmontant\s+(?:non\s+)?communiqu[ée]s?\b'
    r'|\b[ée]t[ée]\s+communiqu[ée]s?\s+(?:aux|à\s+la|au)\b'
    r'|\bcommuniqu[ée]s?\s+à\s+la\s+commission\b'
    r'|\bpubli[ée]\s+par\s+erreur\s+par\s+communiqu[ée]\b'
    r')',
    re.IGNORECASE
)

# Début d'un bloc communiqué en texte structuré (pour découper plusieurs communiqués sur une page)
BLOCK_START_RE = re.compile(
    r'^\s*(?:'
    r'COMMUNIQU[ÉE](?:\s+(?:DE\s+PRESSE|OFFICIEL|N°\s*[\w\-\/]+|RELATIF|PORTANT))?'
    r'|AVIS\s+(?:ADDITIF|RECTIFICATIF|DE\s+REPORT|D[\'’]ANNULATION|DE\s+PROROGATION)[^\n]*'
    r'|RECTIFICATIF\s+(?:PORTANT\s+SUR|DES\s+R[EÉ]SULTATS|DU\s+R[EÉ]SULTAT|DE\s+L[\'’]AVIS|DE\s+LA\s+SYNTH[ÈE]SE|N°|À\s+L[\'’]AVIS|AU\s+R[EÉ]SULTAT)[^\n]*'
    r'|(?:AVIS\s+DE\s+)?(?:PROROGATION|REPORT)\s+(?:DE\s+D[EÉ]LAI|DE\s+DATE)[^\n]*'
    r'|ERRATUM[^\n]*'
    r')\s*$',
    re.IGNORECASE | re.MULTILINE
)

# En-tête d'autorité administrative (souvent 1 à 2 lignes juste au-dessus du titre COMMUNIQUÉ)
AUTORITE_HEADER_RE = re.compile(
    r'^(?:MINIST[ÈE]RE|REGION|R[EÉ]GION|PROVINCE|COMMUNE|MAIRIE|AUTORIT[EÉ]|AGENCE|OFFICE|CAISSE|'
    r'CENTRE\s+HOSPITALIER|UNIVERSIT[EÉ]|INSTITUT|DIRECTION|SOCI[EÉ]T[EÉ]|FONDS|PROJET|PROGRAMME|'
    r'CONSEIL|PR[EÉ]SIDENCE|ASSEMBL[EÉ]E|SECR[EÉ]TARIAT|COUR\s+D|ARCOP|DGCMEF)\b',
    re.IGNORECASE
)

# En-têtes/pieds de page DGCMEF à nettoyer
NOISE_LINE_RE = re.compile(
    r'^(?:N°\s*\d{4}\s*[–\-].*|www\.dgcmef\.gov\.bf.*|www\.finances\.gov\.bf.*|\d{1,3})$',
    re.IGNORECASE
)


def is_creme(col: Any) -> bool:
    """Détecte la couleur crème / beige des encarts officiels DGCMEF."""
    if not col or not isinstance(col, (tuple, list)) or len(col) != 3:
        return False
    r, g, b = col
    return r >= 0.88 and g >= 0.83 and 0.60 <= b <= 0.96 and (r - b) >= 0.02


def clean_page_lines(raw_text: str) -> List[str]:
    """Nettoie les en-têtes répétitifs et pieds de page DGCMEF."""
    cleaned = []
    for line in (raw_text or "").splitlines():
        s = line.strip()
        if not s:
            continue
        if NOISE_LINE_RE.match(s):
            continue
        if "www.dgcmef.gov.bf" in s.lower() or "www.finances.gov.bf" in s.lower():
            # Retirer seulement si c'est la ligne d'entête complète
            if len(s) < 120:
                continue
        cleaned.append(s)
    return cleaned


_CALENDRIER_CACHE: dict | None = None


def date_fr_du_bulletin(num_bulletin) -> str:
    """Date de parution FR autoritative, lue depuis data_bulletins_calendrier.json
    par numéro de bulletin. C'est la SEULE source fiable : le pied de page des PDF
    contient une ligne template jamais mise à jour (« N°3827 – lundi 04 Mars 2024 »)
    superposée à la vraie (« N° 4546 – Vendredi 04 decembre 2026 »), et l'OCR
    attrape souvent la mauvaise. Retourne '' si le bulletin est absent du calendrier."""
    global _CALENDRIER_CACHE
    import re as _re
    if _CALENDRIER_CACHE is None:
        _CALENDRIER_CACHE = {}
        try:
            from pathlib import Path
            p = Path(__file__).resolve().parent / "data_bulletins_calendrier.json"
            for e in json.loads(p.read_text(encoding="utf-8")):
                raw_k = str(e.get("num", "")).strip()
                norm_k = _re.sub(r"[\s()\-]+", "_", raw_k).strip("_").lower()
                if norm_k:
                    _CALENDRIER_CACHE[norm_k] = e.get("date_fr") or ""
                dig_k = _re.sub(r"\D", "", raw_k)
                if dig_k and dig_k == norm_k:
                    _CALENDRIER_CACHE[dig_k] = e.get("date_fr") or ""
        except Exception as e:
            log.warning("Calendrier communiqués illisible (%s).", e)
            _CALENDRIER_CACHE = {}
    raw = str(num_bulletin or "").strip()
    key = _re.sub(r"[\s()\-]+", "_", raw).strip("_").lower()
    if key in _CALENDRIER_CACHE:
        return _CALENDRIER_CACHE[key]
    return ""


def extraire_date_parution(pdf_path: str, first_page_text: str) -> str:
    """Extrait la date de parution depuis la page 1 du bulletin.

    Repli uniquement : on privilégie `date_fr_du_bulletin`. Ici on ignore la ligne
    template (année 2024) pour ne pas renvoyer « lundi 04 Mars 2024 »."""
    txt = first_page_text or ""
    for m_pat, m_rep in [
        (r'j\s+anvier', 'janvier'), (r'f\s+[ée]vrier', 'février'), (r'm\s+ars', 'mars'),
        (r'a\s+vril', 'avril'), (r'm\s+ai', 'mai'), (r'j\s+uin', 'juin'),
        (r'j\s+uillet', 'juillet'), (r'a\s+o[ûu]t', 'août'), (r's\s+eptembre', 'septembre'),
        (r'o\s+ctobre', 'octobre'), (r'n\s+ovembre', 'novembre'), (r'd\s+[ée]cembre', 'décembre'),
    ]:
        txt = re.sub(m_pat, m_rep, txt, flags=re.I)

    # Toutes les occurrences « N°<num> – <date> » ; on ignore la ligne template
    # (année 2024 = pied de page figé du Quotidien).
    for mm in re.finditer(
        r'N°\s*\d{4}(?:\s*\(bis\))?\s*(?:[–\-]|du)\s*([A-Za-zÀ-ÿ]+\s+\d{1,2}\s+[A-Za-zÀ-ÿ]+\s+\d{4})',
        txt, re.IGNORECASE
    ):
        cand = mm.group(1).strip()
        if not cand.endswith("2024"):
            return cand
    for mm in re.finditer(
        r'(\d{1,2}\s+(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[ûu]t|septembre|octobre|novembre|d[ée]cembre)\s+20\d{2})',
        txt,
        re.IGNORECASE,
    ):
        cand = mm.group(1).strip()
        if not cand.endswith("2024"):
            return cand
    return ""


def classify_raw_type(text: str) -> str:
    """Détermine le type brut dominant du communiqué."""
    t = text.upper()
    if re.search(r'\b(REPORT\s+DE\s+DATE|AVIS\s+DE\s+REPORT|PROROGATION)\b', t):
        return "REPORT_DE_DATE"
    if re.search(r'\b(ANNULATION|EST\s+ANNUL[ÉE]E?|D[EÉ]CLAR[ÉE]E?\s+SANS\s+SUITE)\b', t):
        return "ANNULATION"
    if re.search(r'\b(AVIS\s+ADDITIF|ADDITIF)\b', t):
        return "ADDITIF"
    if re.search(r'\b(RECTIFICATIF|ERRATUM)\b', t):
        return "RECTIFICATIF"
    if re.search(r'\bD[EÉ]CISION\b.*\bARCOP\b', t):
        return "DECISION_ARCOP"
    return "COMMUNIQUE"


def segment_text_communiques(lines: List[str]) -> List[str]:
    """
    Découpe intelligemment une liste de lignes nettoyées en 1 ou plusieurs blocs de communiqués.
    Gère le rattachement de la ligne d'autorité juste au-dessus du mot-clé COMMUNIQUÉ / RECTIFICATIF / ADDITIF.
    """
    if not lines:
        return []

    # Repérer les indices de lignes déclenchant un communiqué
    trigger_indices = []
    for idx, line in enumerate(lines):
        if FALSE_POSITIVE_LINE_RE.search(line):
            continue
        if BLOCK_START_RE.match(line) or (
            STRONG_TRIGGER_RE.search(line) and len(line) < 180
        ):
            # Éviter de re-déclencher sur une ligne juste après un déclencheur déjà pris
            if trigger_indices and (idx - trigger_indices[-1]) <= 2:
                continue
            trigger_indices.append(idx)

    if not trigger_indices:
        return []

    # Remonter de 1 à 2 lignes si l'autorité émettrice est juste au-dessus du titre
    start_indices = []
    for tidx in trigger_indices:
        start = tidx
        for back in (1, 2):
            if tidx - back >= 0:
                prev_line = lines[tidx - back]
                if AUTORITE_HEADER_RE.match(prev_line) or (
                    prev_line.isupper() and 5 <= len(prev_line) <= 110 and not prev_line.startswith("N°")
                ):
                    start = tidx - back
                else:
                    break
        start_indices.append(start)

    # Extraire chaque segment jusqu'au segment suivant (ou fin de page / nouvelle section)
    blocks = []
    for i, st in enumerate(start_indices):
        end = start_indices[i + 1] if (i + 1) < len(start_indices) else len(lines)
        seg_lines = lines[st:end]
        # Si le segment est trop court (< 2 lignes ou < 60 chars), ignorer
        seg_text = "\n".join(seg_lines).strip()
        if len(seg_text) >= 60:
            blocks.append(seg_text)

    return blocks


def _normalize_bulletin_key(raw: str) -> str:
    """Normalise un identifiant de bulletin (ex: '4552 (bis)' -> '4552_bis', '4560-4561' -> '4560_4561')."""
    if not isinstance(raw, str):
        return ""
    val = raw.replace("\x00", "")
    val = re.sub(r"[\s()\-]+", "_", val.strip()).strip("_").lower()
    val = re.sub(r"^(?:quotidien_?)?(?:n[°oº]_?|n[°oº](?=\d))", "", val, flags=re.I)
    val = re.sub(r"[^\dA-Za-z_]", "", val).strip("_")
    return val


def extract_communiques_from_pdf(pdf_path: str, num_bulletin) -> List[Dict[str, Any]]:
    """
    Extrait tous les communiqués d'un bulletin PDF donné en combinant :
    - Pré-filtrage rapide pypdfium2
    - Inspection géométrique (encarts crème) et extraction textuelle pdfplumber
    """
    num_key = _normalize_bulletin_key(str(num_bulletin))
    m_bn = re.search(r"(\d+)", num_key)
    bulletin_num_val = int(m_bn.group(1)) if m_bn else None
    results = []

    # 1. Passe rapide pypdfium2 pour trouver les pages candidates et la date de parution
    doc = pdfium.PdfDocument(pdf_path)
    total_pages = len(doc)
    first_page_txt = doc[0].get_textpage().get_text_range() if total_pages > 0 else ""
    # Source prioritaire = calendrier (par numéro de bulletin) ; repli = page 1.
    date_parution = date_fr_du_bulletin(num_bulletin) or extraire_date_parution(pdf_path, first_page_txt)

    candidate_pages = []
    for idx in range(2, total_pages):  # Ignorer couverture (0) et sommaire (1)
        txt = doc[idx].get_textpage().get_text_range()
        if STRONG_TRIGGER_RE.search(txt):
            candidate_pages.append(idx)
    doc.close()

    if not candidate_pages:
        return []

    # 2. Passe détaillée avec pdfplumber sur les pages candidates uniquement
    seen_fingerprints = set()
    with pdfplumber.open(pdf_path) as pdf:
        for idx in candidate_pages:
            if idx >= len(pdf.pages):
                continue
            p_num = idx + 1
            page = pdf.pages[idx]

            # 2a. Détection géométrique des boîtes crème
            creme_boxes = []
            for s in (page.rects + page.curves):
                col = s.get("fill_color") or s.get("non_stroke_color") or s.get("non_stroking_color")
                if is_creme(col):
                    w = s.get("width", 0)
                    h = s.get("height", 0)
                    if w > 100 and h > 35:
                        x0 = round(s.get("x0", 0), 1)
                        top = round(s.get("top", 0), 1)
                        x1 = round(s.get("x1", x0 + w), 1)
                        bottom = round(s.get("bottom", top + h), 1)
                        creme_boxes.append({"x0": x0, "top": top, "x1": x1, "bottom": bottom})

            extracted_from_creme = False
            for box in creme_boxes:
                try:
                    crop = page.crop((box["x0"], box["top"], box["x1"], box["bottom"]))
                    raw_box_txt = crop.extract_text() or ""
                    lines = clean_page_lines(raw_box_txt)
                    txt_clean = "\n".join(lines).strip()
                    if len(txt_clean) >= 60 and STRONG_TRIGGER_RE.search(txt_clean):
                        fp = txt_clean[:120]
                        if fp not in seen_fingerprints:
                            seen_fingerprints.add(fp)
                            results.append({
                                "numero_bulletin": f"Quotidien N°{num_key}",
                                "bulletin_num": bulletin_num_val,
                                "date_parution": date_parution,
                                "page": p_num,
                                "methode_detection": "ENCART_CREME",
                                "bbox_json": json.dumps(box),
                                "type_brut": classify_raw_type(txt_clean),
                                "texte_integral": txt_clean,
                                "source_file": pdf_path,
                            })
                            extracted_from_creme = True
                except Exception as e:
                    log.debug("Crop encart crème p.%s ignoré (%s).", p_num, e)

            # 2b. Extraction textuelle structurée par Regex via pdfplumber
            if not extracted_from_creme:
                raw_page_txt = page.extract_text() or ""
                lines = clean_page_lines(raw_page_txt)
                blocks = segment_text_communiques(lines)
                for blk in blocks:
                    fp = blk[:120]
                    if fp not in seen_fingerprints:
                        seen_fingerprints.add(fp)
                        results.append({
                            "numero_bulletin": f"Quotidien N°{num_key}",
                            "bulletin_num": bulletin_num_val,
                            "date_parution": date_parution,
                            "page": p_num,
                            "methode_detection": "REGEX_BLOC",
                            "bbox_json": None,
                            "type_brut": classify_raw_type(blk),
                            "texte_integral": blk,
                            "source_file": pdf_path,
                        })

    # Numérotation séquentielle par bulletin
    for ordre, item in enumerate(results, start=1):
        item["numero_ordre"] = ordre
        item["id"] = f"Quotidien_N{num_key}_com_{ordre:03d}"

    return results


def discover_pdfs() -> Dict[str, str]:
    """Recense tous les bulletins PDF uniques indexés par identifiant (ex: '4552', '4552_bis', '4560_4561')."""
    pdf_dict: Dict[str, str] = {}
    for pattern in ["telechargements_pdf_classes/**/*.pdf", "telechargements_pdf/*.pdf", "bulletins_pdf/*.pdf", "*.pdf"]:
        for p in glob.glob(pattern, recursive=True):
            if "01_sections_pdf" in p:
                continue
            fname = os.path.basename(p)
            m = re.search(
                r"(?:N°?|n°?|\s)(\d{3,4}(?:[_\s]*(?:\d{3,4}|bis|ter|quater|part\d+))?)(?=\b|\.pdf|[_\s(])",
                fname,
                re.I,
            )
            if m:
                key = _normalize_bulletin_key(m.group(1))
                # Inclure '(bis)' éventuel juste après les chiffres
                if key.isdigit() and re.search(rf"{re.escape(key)}\s*\(?\s*(bis|ter|quater)\s*\)?", fname, re.I):
                    m_suf = re.search(rf"{re.escape(key)}\s*\(?\s*(bis|ter|quater)\s*\)?", fname, re.I)
                    key = f"{key}_{m_suf.group(1).lower()}"
                if key not in pdf_dict:
                    pdf_dict[key] = os.path.abspath(p)
    return pdf_dict


def store_communiques(conn: sqlite3.Connection, items: List[Dict[str, Any]]):
    """Insère ou met à jour les communiqués dans SQLite en préservant texte_integral."""
    c = conn.cursor()
    for it in items:
        c.execute(
            """
            INSERT INTO communiques (
                id, numero_bulletin, bulletin_num, numero_ordre, date_parution,
                page, methode_detection, bbox_json, type_brut, texte_integral,
                source_file, statut_extraction
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'BRUT')
            ON CONFLICT(id) DO UPDATE SET
                date_parution=excluded.date_parution,
                page=excluded.page,
                methode_detection=excluded.methode_detection,
                bbox_json=excluded.bbox_json,
                type_brut=excluded.type_brut,
                texte_integral=excluded.texte_integral,
                source_file=excluded.source_file
            """,
            (
                it["id"], it["numero_bulletin"], it["bulletin_num"], it["numero_ordre"],
                it["date_parution"], it["page"], it["methode_detection"], it["bbox_json"],
                it["type_brut"], it["texte_integral"], it["source_file"]
            ),
        )
    conn.commit()


def main():
    parser = argparse.ArgumentParser(description="Super Agent 1 : Extracteur & Numéroteur de Communiqués (pdfplumber + Regex)")
    parser.add_argument("--all", action="store_true", help="Traiter tous les PDF disponibles")
    parser.add_argument("--limit", type=int, default=0, help="Limiter le nombre de bulletins récents à traiter")
    parser.add_argument("--bulletin", type=str, default="", help="Traiter un identifiant de bulletin précis (ex: 4552, 4552_bis, 4560_4561)")
    args = parser.parse_args()

    if not DB_PATH.exists():
        print("[ERREUR] Base de données introuvable. Exécutez d'abord database_schema.py.")
        sys.exit(1)

    pdf_dict = discover_pdfs()
    sorted_nums = sorted(pdf_dict.keys())

    if args.bulletin:
        target_key = _normalize_bulletin_key(args.bulletin)
        if target_key not in pdf_dict:
            print(f"[ERREUR] Bulletin N°{target_key} introuvable.")
            sys.exit(1)
        targets = [target_key]
    elif args.limit > 0:
        targets = sorted_nums[-args.limit:]
    else:
        targets = sorted_nums

    print(f"[Agent 1 - Extracteur] Démarrage sur {len(targets)} bulletin(s)...", flush=True)
    t0 = time.time()

    conn = sqlite3.connect(DB_PATH)
    total_extracted = 0
    bulletins_with_com = 0

    for i, num in enumerate(targets, start=1):
        items = extract_communiques_from_pdf(pdf_dict[num], num)
        if items:
            store_communiques(conn, items)
            bulletins_with_com += 1
            total_extracted += len(items)
        if i % 25 == 0 or i == len(targets):
            print(f"  [{i}/{len(targets)}] Bulletins traités | Communiqués extraits & stockés : {total_extracted}", flush=True)

    conn.close()
    duree = round(time.time() - t0, 2)
    print(f"\n[Agent 1 - TERMINÉ] en {duree}s :", flush=True)
    print(f"  - Bulletins traités : {len(targets)}", flush=True)
    print(f"  - Bulletins avec communiqués : {bulletins_with_com}", flush=True)
    print(f"  - Total communiqués numérotés & stockés en base : {total_extracted}", flush=True)


if __name__ == "__main__":
    main()
