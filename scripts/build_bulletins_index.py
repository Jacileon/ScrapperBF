import os
import re
import json
import sqlite3
from pathlib import Path
from datetime import date
import pdfplumber

MOIS_FR = {
    'janvier': 1, 'fevrier': 2, 'février': 2, 'mars': 3, 'avril': 4,
    'mai': 5, 'juin': 6, 'juillet': 7, 'aout': 8, 'août': 8,
    'septembre': 9, 'octobre': 10, 'novembre': 11, 'decembre': 12, 'décembre': 12
}
JOURS_FR = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"]
MOIS_NOMS_FR = ["", "Janvier", "Février", "Mars", "Avril", "Mai", "Juin", "Juillet", "Août", "Septembre", "Octobre", "Novembre", "Décembre"]

date_pattern = re.compile(
    r'(?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)?\s*(\d{1,2})(?:er)?\s+([a-zéûë]+)\s+(\d{4})',
    re.IGNORECASE
)

def parse_date_str(s):
    if not s: return None
    s = s.strip()
    m_iso = re.search(r'(\d{4})-(\d{2})-(\d{2})', s)
    if m_iso:
        y, m, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        if y >= 2020 and 1 <= m <= 12 and 1 <= d <= 31:
            if not (m == 1 and d == 1 and y >= 2025):
                return f"{y:04d}-{m:02d}-{d:02d}"
    
    m_fr = date_pattern.search(s)
    if m_fr:
        d = int(m_fr.group(1))
        mois_name = m_fr.group(2).lower()
        y = int(m_fr.group(3))
        m = MOIS_FR.get(mois_name)
        if m and 1 <= d <= 31 and y >= 2020:
            return f"{y:04d}-{m:02d}-{d:02d}"

    m_slash = re.search(r'(\d{1,2})/(\d{1,2})/(\d{4})', s)
    if m_slash:
        d, m, y = int(m_slash.group(1)), int(m_slash.group(2)), int(m_slash.group(3))
        if y >= 2020 and 1 <= m <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{m:02d}-{d:02d}"
    return None

def extract_num(text):
    if not text: return ""
    m = re.search(r'(\d{4})', text)
    if m:
        num = m.group(1)
        if "bis" in text.lower():
            return f"{num} (bis)"
        return num
    return text.strip()

def extract_pdf_date(filepath):
    try:
        with pdfplumber.open(filepath) as pdf:
            txt = pdf.pages[0].extract_text() or ""
            for line in txt.splitlines()[:25]:
                m = date_pattern.search(line)
                if m:
                    j = int(m.group(1))
                    m_name = m.group(2).lower()
                    y = int(m.group(3))
                    mois = MOIS_FR.get(m_name)
                    if mois and 1 <= j <= 31 and 2020 <= y <= date.today().year + 1:
                        return f"{y:04d}-{mois:02d}-{j:02d}"
    except Exception:
        pass
    return None

def main():
    conn = None
    try:
        conn = sqlite3.connect('marches_publics_burkina.db')
        c = conn.cursor()

        # 1. Annonces avis par numéro de bulletin
        c.execute("SELECT numero_bulletin, date_parution, budget_previsionnel_fcfa FROM annonces_avis WHERE numero_bulletin IS NOT NULL")
        ann_stats = {}
        for nb, dp, bg in c.fetchall():
            n = extract_num(nb)
            if not n: continue
            s = ann_stats.setdefault(n, {"count": 0, "budget": 0, "date": parse_date_str(dp)})
            s["count"] += 1
            if bg: s["budget"] += bg
            if not s["date"]: s["date"] = parse_date_str(dp)

        # 2. Résultats marchés et lots par bulletin
        # D'abord sommer les montants attribués ou budgets des lots et des soumissionnaires gagnants
        c.execute("""
            WITH LotsMontants AS (
                SELECT l.resultat_id, 
                       SUM(COALESCE(
                           NULLIF(l.montant_attribue_max_fcfa, 0),
                           NULLIF(l.montant_attribue_min_fcfa, 0),
                           NULLIF(s.montant_corrige_ttc_max, 0),
                           NULLIF(s.montant_corrige_ttc_min, 0),
                           NULLIF(s.montant_lu_ttc_max, 0),
                           NULLIF(s.montant_lu_ttc_min, 0),
                           NULLIF(l.budget_lot_max_fcfa, 0),
                           NULLIF(l.budget_lot_min_fcfa, 0),
                           0
                       )) as montant
                FROM resultats_lots l
                LEFT JOIN resultats_soumissionnaires s ON s.lot_id = l.id AND s.est_attributaire = 1
                GROUP BY l.resultat_id
            )
            SELECT lm.resultat_id, lm.montant
            FROM LotsMontants lm
        """)
        lots_by_res = dict(c.fetchall())

        c.execute("SELECT id, bulletin, date_parution, date_iso, budget_previsionnel_min_fcfa, budget_previsionnel_max_fcfa FROM resultats_marches WHERE bulletin IS NOT NULL")
        res_stats = {}
        for rid, b, dp, diso, bg_min, bg_max in c.fetchall():
            n = extract_num(b)
            if not n: continue
            s = res_stats.setdefault(n, {"count": 0, "budget": 0, "date": parse_date_str(dp) or parse_date_str(diso)})
            s["count"] += 1
            lot_amt = lots_by_res.get(rid, 0)
            if lot_amt > 0:
                s["budget"] += lot_amt
            elif bg_max or bg_min:
                s["budget"] += (bg_max or bg_min or 0)
            if not s["date"]: s["date"] = parse_date_str(dp) or parse_date_str(diso)

        # 3. Scanner telechargements_pdf
        pdf_dir = Path("telechargements_pdf")
        pdf_files = list(pdf_dir.glob("*.pdf"))
        pdf_map = {}
        for p in pdf_files:
            n = extract_num(p.name)
            if n:
                # Prioritize exact files over word/chunks
                if n not in pdf_map or ("_word" in pdf_map[n].name and "_word" not in p.name):
                    pdf_map[n] = p

        print(f"Total PDFs distincts trouvés: {len(pdf_map)}")

        # Combinaison de tous les numéros
        all_nums = sorted(set(list(ann_stats.keys()) + list(res_stats.keys()) + list(pdf_map.keys())), key=lambda x: (x[:4], x))

        bulletins = []
        missing_date_pdfs = []

        for n in all_nums:
            d = (ann_stats.get(n, {}).get("date") or 
                 res_stats.get(n, {}).get("date"))

            pdf_p = pdf_map.get(n)

            if not d and pdf_p:
                # Extraire date du PDF
                d = extract_pdf_date(pdf_p)
                if not d:
                    missing_date_pdfs.append((n, pdf_p))

            # Si toujours pas de date mais on connaît l'année par le numéro :
            # 4131-4240 ~ 2025 (mai-décembre), 4241-4540 ~ 2026
            if not d:
                cur_year = date.today().year
                try:
                    num_int = int(n[:4])
                    if num_int < 4241:
                        d = "2025-05-01"
                    else:
                        d = f"{cur_year}-01-01"
                except Exception:
                    d = f"{cur_year}-01-01"

            y, m, day = [int(x) for x in d.split("-")]
            try:
                dt = date(y, m, day)
                jour_fr = JOURS_FR[dt.weekday()]
                date_fr = f"{jour_fr} {day:02d} {MOIS_NOMS_FR[m].lower()} {y}"
            except:
                date_fr = d

            avis_cnt = ann_stats.get(n, {}).get("count", 0)
            res_cnt = res_stats.get(n, {}).get("count", 0)
            budget = ann_stats.get(n, {}).get("budget", 0) + res_stats.get(n, {}).get("budget", 0)

            pdf_fn = pdf_p.name if pdf_p else None
            pdf_size_mo = round(pdf_p.stat().st_size / (1024*1024), 2) if pdf_p else None

            # Détecter les bulletins doubles couvrant deux jours (ex: "Jeudi 10 & Vendredi 11 décembre 2026")
            dates_to_emit = [(d, date_fr, y, m, day, f"Quotidien N°{n}")]
            _bvars = [f"Quotidien N°{n}", f"Quotidien N° {n}", f"Quotidien n°{n}", f"Quotidien n° {n}", n]
            if "(bis)" in n.lower():
                _base = n[:4]
                _bvars.extend([f"Quotidien N°{_base}_bis", f"Quotidien N°{_base}(bis)", f"Quotidien N°{_base} bis"])
            _bmarks = ",".join("?" for _ in _bvars)
            raw_dp_row = c.execute(
                f"SELECT date_parution FROM annonces_avis WHERE numero_bulletin IN ({_bmarks}) AND (date_parution LIKE '%&%' OR date_parution LIKE '% et %') LIMIT 1",
                tuple(_bvars),
            ).fetchone()
            if not raw_dp_row:
                raw_dp_row = c.execute(
                    f"SELECT date_parution FROM resultats_marches WHERE bulletin IN ({_bmarks}) AND (date_parution LIKE '%&%' OR date_parution LIKE '% et %') LIMIT 1",
                    tuple(_bvars),
                ).fetchone()
            double_date_str = raw_dp_row[0] if raw_dp_row and raw_dp_row[0] else None
            if not double_date_str and pdf_p and pdf_p.exists():
                try:
                    with pdfplumber.open(pdf_p) as _pdf:
                        _txt = _pdf.pages[0].extract_text() or ""
                        for _line in _txt.splitlines()[:25]:
                            if "&" in _line or " et " in _line.lower():
                                double_date_str = _line
                                break
                except Exception:
                    pass
            if double_date_str:
                m_dbl = re.search(
                    r'(\d{1,2})\s*(?:&|et)\s*(?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)?\s*(\d{1,2})\s+([a-zéûë]+)\s+(\d{4})',
                    double_date_str.lower(),
                )
                if m_dbl:
                    d1, d2, mo_str, yr_str = int(m_dbl.group(1)), int(m_dbl.group(2)), m_dbl.group(3), int(m_dbl.group(4))
                    mo_num = MOIS_FR.get(mo_str)
                    if mo_num and d1 != d2:
                        try:
                            dt1 = date(yr_str, mo_num, d1)
                            dt2 = date(yr_str, mo_num, d2)
                            lbl_dbl = f"Quotidien N°{n} ({d1:02d} & {d2:02d} {MOIS_NOMS_FR[mo_num].lower()[:4]}.)"
                            dates_to_emit = [
                                (dt1.isoformat(), f"{JOURS_FR[dt1.weekday()]} {d1:02d} {MOIS_NOMS_FR[mo_num].lower()} {yr_str}", yr_str, mo_num, d1, lbl_dbl),
                                (dt2.isoformat(), f"{JOURS_FR[dt2.weekday()]} {d2:02d} {MOIS_NOMS_FR[mo_num].lower()} {yr_str}", yr_str, mo_num, d2, lbl_dbl),
                            ]
                        except ValueError:
                            pass

            for d_iso, d_fr, yr_i, mo_i, day_i, lbl in dates_to_emit:
                bulletins.append({
                    "num": n,
                    "label": lbl,
                    "date": d_iso,
                    "date_fr": d_fr,
                    "year": yr_i,
                    "month": mo_i,
                    "day": day_i,
                    "avis": avis_cnt,
                    "resultats": res_cnt,
                    "total_actes": avis_cnt + res_cnt,
                    "budget_fcfa": budget,
                    "pdf_filename": pdf_fn,
                    "pdf_size_mo": pdf_size_mo,
                    "has_pdf": pdf_fn is not None
                })

        bulletins.sort(key=lambda x: (x["date"], x["num"]), reverse=True)
        print(f"Total bulletins indexés : {len(bulletins)}")
        print(f"Bulletins avec PDF : {sum(1 for b in bulletins if b['has_pdf'])}")
        print(f"Bulletins avec date exacte non-fallback : {sum(1 for b in bulletins if not b['date'].endswith('-01-01'))}")

        # Exporter
        out_json = Path("data_bulletins_calendrier.json")
        out_json.write_text(json.dumps(bulletins, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Exporté dans {out_json}")

        out_js = Path("web/app/assets/data_bulletins.js")
        out_js.write_text(f"// Généré automatiquement — Répertoire des Bulletins Quotidiens DGCMEF avec PDFs et Calendrier\nwindow.DATA_BULLETINS = {json.dumps(bulletins, ensure_ascii=False)};\n", encoding="utf-8")
        print(f"Exporté dans {out_js}")
    finally:
        if conn is not None:
            conn.close()

if __name__ == "__main__":
    main()
