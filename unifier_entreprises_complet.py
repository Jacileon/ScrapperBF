#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
unifier_entreprises_complet.py
==============================
Algorithme de déduplication strict et haute précision :
- Toujours recalculé depuis nom_soumissionnaire (source brute inaltérée).
- Exclusions strictes des préfixes RCCM incomplets et des faux IFU.
- Protection stricte contre les fusions en chaîne (transitivité abusive) :
  aucun cluster ne peut dépasser 40 variantes, et les fusions par identifiant
  exigent une ressemblance lexicale forte ou une clé compacte partagée.
- Détection des acronymes stricts entre parenthèses (excluant les entités légales tierces).
"""

import functools
import sqlite3
import re
import json
import unicodedata
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path

DB_PATH = Path("marches_publics_burkina.db")

LEGAL_WORDS = {
    "SARL", "SUARL", "SA", "SAS", "ETS", "ETABLISSEMENT", "ETABLISSEMENTS",
    "SOCIETE", "STE", "CO", "LTD", "LIMITED", "CORP", "CORPORATION", "INC", "GIE",
    "SURL", "SNC", "GROUPEMENT"
}

GENERIC_FILLERS = {
    "BURKINA", "FASO", "AFRIQUE", "AFRICA", "WEST", "INTERNATIONAL", "INTERNATIONALE", "GROUPE", "GROUP",
    "SERVICES", "SERVICE", "PRESTATIONS", "PRESTATION", "COMMERCE", "GENERAL", "GENERALE",
    "TRADING", "CONSULTING", "ENGINEERING", "POWER", "ENERGY", "ENERGIE",
    "BTP", "CONSTRUCTION", "TECHNOLOGY", "TECHNOLOGIES", "TECH", "TECHNOLOGIE", "TECHNOLOGIQUES",
    "SOLUTIONS", "SOLUTION", "DISTRIBUTION", "EQUIPEMENT", "EQUIPEMENTS", "HOLDING", "INVESTMENT", "GLOBAL",
    "CONSORTIUM", "ENTREPRISE", "COMPAGNIE", "AGENCE", "BUREAU", "MULTISERVICES",
    "INFORMATIQUE", "INFORMATIQUES", "TELECOMS", "TELECOM", "COMMUNICATION",
    "MANAGEMENT", "DEVELOPPEMENT", "LOGISTIQUE", "LOGISTIQUES", "TRANSPORT",
    "FOURNITURES", "FOURNITURE", "SECURITE", "FORMATION", "IMPRIMERIE",
    "IMPORT", "EXPORT", "ETUDES", "ETUDE", "CONSEILS", "CONSEIL",
    "BIO", "MEDICAL", "SANTE", "PHARMA", "AGRO", "AGRICOLE",
    "PLUS", "MULTI", "PRO", "EXCELLENCE", "FRERES", "FILS", "PARTENAIRES"
}

NOISE_PATTERNS = [
    r"^(?:P\s*=\s*)?MOYENNE\s+DES\s+OFFRES",
    r"SOUMISSIONNAIRES?\s+(?:NE\s+)?SONT\s+PAS\s+CONFORME",
    r"^CLASSEMENT\s+(?:DES\s+OFFRES|GENERAL|G[ÉE]N[ÉE]RAL)",
    r"^OFFRE\s+(?:TECHNIQUE|FINANCI[EÈ]RE|CONFORME|NON\s+CONFORME)$",
    r"^\d{1,2}(?:ER|EME|È|E)?(?:\s*EX)?\s+NON\s+RETENU$",
    r"^SEUIL\s+DE\s+TOL[EÈ]RANCE",
    r"^TOTAL\s+G[ÉE]N[ÉE]RAL",
    r"^MONTANT\s+(?:LU|CORRIG[ÉE])\s+(?:HTVA|TTC)",
    r"^OFFRE\s+FINANCI[EÈ]RE\s+ANORMALEMENT\s+BASSE$",
    r"^(?:UN|DEUX|TROIS|QUATRE|CINQ|SIX|SEPT|HUIT|NEUF|DIX|VINGT|TRENTE|QUARANTE|CINQUANTE|SOIXANTE|CENT|MILLE|MILLIONS?)\b.*\(\s*\d[\d\s\.]+\s*\)",
    r"\bFCFA\s+(?:TTC|HTVA)\b"
]
NOISE_REGEX = re.compile("|".join(NOISE_PATTERNS), re.IGNORECASE)


def strip_accents(text: str) -> str:
    if not text:
        return ""
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def is_pure_noise(name: str) -> bool:
    if not name or len(name.strip()) <= 2:
        return True
    s = name.strip()
    if NOISE_REGEX.search(s):
        if not any(k in s.upper() for k in ["SARL", "SA", "ETS", "CO", "LTD", "GROUP"]):
            return True
    return False


def clean_company_name(name: str) -> str:
    if not name:
        return ""
    s = name.strip()
    s = re.sub(r"(?i)\s+\d{1,2}(?:er|ème|eme|è|e)?(?:\s*ex)?\s+non\s+retenu.*$", "", s)
    s = re.sub(r"(?i)\s+(?:non\s+retenu|retenu|non\s+conforme|conforme)$", "", s)
    s = re.sub(r"(?i)^(?:attributaire\s*:\s*|soumissionnaire\s*:\s*)", "", s)

    m_head = re.search(r"(?i)(?:montant\s+lu.*non|offre\s+financ.*non)\s+([A-ZÀ-ÿ0-9].*)$", s)
    if m_head:
        s = m_head.group(1).strip()

    m_bullet = re.match(r"^[A-Z][\.\)\-\s]+([A-ZÀ-ÿ0-9].*)$", s)
    if m_bullet and len(m_bullet.group(1).strip()) > 3:
        rest = m_bullet.group(1).strip()
        if any(w in rest.upper() for w in ["SARL", "SA", "ETS", "GROUP", "SERVICES", "ENTREPRISE", "NISSI"]):
            s = rest

    if s.upper().startswith("CJEHO NISSI"):
        s = "JEHO NISSI" + s[11:]
    if s.upper() == "JEHO NESSI SARL":
        s = "JEHO NISSI SARL"

    # Supprimer les mentions IFU / RCCM collées en fin de nom
    s = re.sub(r"(?i)\s*[-–/:,]?\s*(?:IFU|RCCM)\s*[:.]?\s*[A-Z0-9\s\-./]+$", "", s)
    # Supprimer les numéros de téléphone BF (8 chiffres) collés en fin de nom (sans quantifieur imbriqué anti-ReDoS)
    _tel_tail_re = re.compile(
        r"(?i)(?:\s*[-–/:,]?\s*(?:t[ée]l(?:ephone|[ée]phone)?\s*[:.]?\s*)?(?:\+?226[\s.-]*)?(?:0[1-7]|2[0-7]|5[0-8]|6\d|7\d)(?:[\s.-]?\d{2}){3})$"
    )
    for _ in range(4):
        s_new = _tel_tail_re.sub("", s)
        if s_new == s:
            break
        s = s_new
    s = re.sub(r"[\s\-–/:,]+$", "", s)

    return re.sub(r"\s+", " ", s).strip()


def get_tokens(name: str):
    s = strip_accents(name.upper())
    return re.findall(r"[A-Z0-9]+", s)


def get_core_tokens(name: str):
    tokens = get_tokens(name)
    all_stop = LEGAL_WORDS | GENERIC_FILLERS
    return [t for t in tokens if t not in all_stop and len(t) > 1 and not t.isdigit()]


_STOP_RE = None


@functools.lru_cache(maxsize=None)
def compact_key(name: str) -> str:
    global _STOP_RE
    if _STOP_RE is None:
        all_words = sorted(LEGAL_WORDS | GENERIC_FILLERS, key=len, reverse=True)
        _STOP_RE = re.compile(r"\b(?:" + "|".join(re.escape(w) for w in all_words) + r")\b")
    s = strip_accents(name.upper())
    s = re.sub(r"\s*&\s*", " ", s)
    s = re.sub(r"\bET\b", " ", s)
    s = _STOP_RE.sub("", s)
    s = re.sub(r"[^A-Z0-9]", "", s)
    return s


def full_alnum_key(name: str) -> str:
    s = strip_accents(name.upper())
    s = re.sub(r"\s*&\s*", " ", s)
    s = re.sub(r"\bET\b", " ", s)
    return re.sub(r"[^A-Z0-9]", "", s)


def extract_bf_phones(text: str):
    if not text:
        return []
    matches = re.findall(r"(?:0[1-7]|2[0-7]|5[0-8]|6\d|7\d)(?:[\s.-]?\d{2}){3}", str(text))
    return [re.sub(r"\D", "", m) for m in matches if len(re.sub(r"\D", "", m)) == 8]


def is_valid_rccm(rccm_str: str) -> bool:
    if not rccm_str:
        return False
    c = re.sub(r"[\s\.\-]+", "", str(rccm_str)).upper()
    if len(c) < 10 or "NEANT" in c or "NON" in c:
        return False
    # Doit impérativement comporter au moins 3 chiffres séquentiels en fin
    if not re.search(r"\d{3,}$", c):
        return False
    return True


def is_valid_ifu(ifu_str: str) -> bool:
    if not ifu_str:
        return False
    c = re.sub(r"\s+", "", str(ifu_str)).upper()
    if len(c) < 8 or c.startswith("0000000") or c in ("NON", "NEANT"):
        return False
    if re.match(r"^\d{7,8}[A-Z]$", c):
        return True
    return len(c) >= 8 and not c.isdigit()


def extract_clean_acronym(nom: str):
    m = re.search(r"^(.*?)\s*\(([^)]+)\)\s*(.*)$", nom)
    if not m:
        return None, None
    full = (m.group(1).strip() + " " + m.group(3).strip()).strip()
    acr = m.group(2).strip()
    if any(w in acr.upper().split() for w in LEGAL_WORDS) or len(acr) > 10:
        return None, None
    return acr, full


def are_really_same_company(nom1: str, nom2: str, strict_id: bool = False) -> bool:
    if nom1.upper() == nom2.upper():
        return True

    core1 = set(get_core_tokens(nom1))
    core2 = set(get_core_tokens(nom2))
    if core1 and core2 and core1 == core2:
        return True

    ck1 = compact_key(nom1)
    ck2 = compact_key(nom2)
    if ck1 and ck2 and len(ck1) >= 6 and ck1 == ck2:
        return True

    for a, b in [(nom1, nom2), (nom2, nom1)]:
        acr, full = extract_clean_acronym(a)
        if acr and acr.upper() == b.upper():
            return True

    if len(core1) >= 2 and core1.issubset(core2):
        return True
    if len(core2) >= 2 and core2.issubset(core1):
        return True

    if strict_id:
        fk1 = full_alnum_key(nom1)
        fk2 = full_alnum_key(nom2)
        if len(fk1) >= 5 and len(fk2) >= 5 and SequenceMatcher(None, fk1, fk2).ratio() >= 0.72:
            return True
        if len(ck1) >= 5 and len(ck2) >= 5 and SequenceMatcher(None, ck1, ck2).ratio() >= 0.72:
            return True
        # Acronyme / initiales (ex: EKL <=> ETABLISSEMENT KABRE LASSANE)
        for short, long_n in [(nom1, nom2), (nom2, nom1)]:
            s_clean = re.sub(r"[^A-Z0-9]", "", strip_accents(short.upper()))
            if 2 <= len(s_clean) <= 8:
                words = [w for w in get_tokens(long_n) if len(w) >= 2]
                ini_all = "".join(w[0] for w in words)
                ini_core = "".join(w[0] for w in get_core_tokens(long_n))
                if s_clean == ini_all or (len(ini_core) >= 2 and s_clean == ini_core):
                    return True

    return False


class DisjointSet:
    def __init__(self, max_cluster_size: int = 25):
        self.parent = {}
        self.size = {}
        self.max_cluster_size = max_cluster_size

    def find(self, item):
        if item not in self.parent:
            self.parent[item] = item
            self.size[item] = 1
            return item
        if self.parent[item] != item:
            self.parent[item] = self.find(self.parent[item])
        return self.parent[item]

    def union(self, a, b):
        root_a = self.find(a)
        root_b = self.find(b)
        if root_a != root_b:
            if self.size.get(root_a, 1) + self.size.get(root_b, 1) > self.max_cluster_size:
                return
            self.parent[root_b] = root_a
            self.size[root_a] = self.size.get(root_a, 1) + self.size.get(root_b, 1)


def looks_like_non_name(name: str) -> bool:
    s = name.strip()
    if not s or len(s) < 3:
        return True
    if re.match(r"^[^A-Za-zÀ-ÿ0-9]", s):
        return True
    if re.match(r"^(?:\d+\s+)?\d{7,8}\s*[A-Z]\b", s, re.I):
        return True
    if re.match(r"^BF[\s\-]?[A-Z]{2,4}[\s\-]?\d{2,4}", s, re.I):
        return True
    if re.match(r"^(?:\d{1,3}\s*)?BP\s*\d+", s, re.I):
        return True
    if re.match(r"^\d+[\s\.\-/]*$", s) or re.search(r"\d{2}/\d{2}/\d{4}", s):
        return True
    return False


def score_canonical_candidate(name: str, st: dict) -> float:
    if looks_like_non_name(name):
        return -10000.0 + len(name)

    is_acronym = len(name) <= 5 and name.isupper() and " " not in name
    length_bonus = 200 if not is_acronym and len(name) >= 6 else -150
    has_legal = 50 if any(lw in name.upper() for lw in LEGAL_WORDS) else 0
    has_paren = 80 if "(" in name and ")" in name else 0

    score = (
        (st["wins"] * 1000)
        + (st["max_amount"] / 1e7)
        + length_bonus
        + has_legal
        + has_paren
        + st["count"]
        + len(name)
    )
    return score


def main():
    if not DB_PATH.exists():
        print(f"Base {DB_PATH} introuvable.")
        return

    con = sqlite3.connect(DB_PATH, timeout=60)
    con.execute("PRAGMA journal_mode=WAL;")
    con.execute("PRAGMA busy_timeout=60000;")
    cur = con.cursor()

    print("1. Chargement des soumissionnaires depuis la source brute...")
    cur.execute("""
        SELECT s.id, s.nom_soumissionnaire, s.ifu, s.rccm, s.telephone, s.est_attributaire,
               s.montant_corrige_ttc_min, s.montant_lu_ttc_min, s.montant_corrige_htva_min
        FROM resultats_soumissionnaires s
    """)
    rows = cur.fetchall()
    print(f"   {len(rows)} lignes chargées.")

    name_stats = defaultdict(lambda: {
        "count": 0, "wins": 0, "max_amount": 0,
        "ifus": set(), "rccms": set(), "tels": set()
    })
    row_cleaned_map = {}

    for r in rows:
        _id, raw_soum, ifu, rccm, tel, est_attr, mt_c, mt_l, mt_h = r
        clean_name = clean_company_name(raw_soum or "")
        if not clean_name or is_pure_noise(clean_name):
            clean_name = "INCONNU"

        row_cleaned_map[_id] = clean_name
        st = name_stats[clean_name]
        st["count"] += 1
        if est_attr:
            st["wins"] += 1
            amt = max([v for v in [mt_c, mt_l, mt_h] if v] or [0])
            st["max_amount"] = max(st["max_amount"], amt)
        if ifu and is_valid_ifu(ifu):
            st["ifus"].add(re.sub(r"\s+", "", str(ifu)).upper())
        if rccm and is_valid_rccm(rccm):
            st["rccms"].add(re.sub(r"[\s\.\-]+", "", str(rccm)).upper())
        for ph in extract_bf_phones(tel or "") + extract_bf_phones(raw_soum or ""):
            st["tels"].add(ph)

    all_cleaned = sorted([k for k in name_stats.keys() if k != "INCONNU"])
    print(f"2. {len(all_cleaned)} noms distincts nettoyés. Démarrage de la déduplication stricte...")

    ds = DisjointSet()

    def _union_by_id_map(id_map):
        for _id_val, names in id_map.items():
            if not (1 < len(names) <= 15):
                continue
            real_names = [n for n in names if not looks_like_non_name(n)]
            non_names = [n for n in names if looks_like_non_name(n)]
            for i in range(len(real_names)):
                for j in range(i + 1, len(real_names)):
                    if are_really_same_company(real_names[i], real_names[j], strict_id=True):
                        ds.union(real_names[i], real_names[j])
            if len(real_names) == 1 and non_names:
                for nn in non_names:
                    ds.union(real_names[0], nn)

    # Règle 1 : Union par IFU strict et ressemblance lexicale / acronyme
    ifu_to_names = defaultdict(list)
    for nom, st in name_stats.items():
        if nom == "INCONNU" or "GROUPEMENT" in nom.upper(): continue
        for ifu in st["ifus"]: ifu_to_names[ifu].append(nom)
    _union_by_id_map(ifu_to_names)

    # Règle 2 : Union par RCCM strict et ressemblance lexicale / acronyme
    rccm_to_names = defaultdict(list)
    for nom, st in name_stats.items():
        if nom == "INCONNU" or "GROUPEMENT" in nom.upper(): continue
        for rccm in st["rccms"]: rccm_to_names[rccm].append(nom)
    _union_by_id_map(rccm_to_names)

    # Règle 2b : Union par Téléphone BF (8 chiffres) strict et ressemblance lexicale / acronyme
    tel_to_names = defaultdict(list)
    for nom, st in name_stats.items():
        if nom == "INCONNU" or "GROUPEMENT" in nom.upper(): continue
        for ph in st["tels"]: tel_to_names[ph].append(nom)
    _union_by_id_map(tel_to_names)

    # Règle 3 : Union par parenthèses (Acronyme <=> Nom complet)
    cleaned_set = set(all_cleaned)
    for nom in all_cleaned:
        acr, full = extract_clean_acronym(nom)
        if acr and len(acr) >= 2:
            for cand in [acr, acr + " SARL", acr + " SA"]:
                if cand in cleaned_set and cand != nom:
                    ds.union(nom, cand)
            if full and len(full) >= 5:
                for cand in [full, full + " SARL", full + " SA"]:
                    if cand in cleaned_set and cand != nom:
                        ds.union(nom, cand)

    # Règle 4 : Union par Clé Compacte
    ck_map = defaultdict(list)
    for nom in all_cleaned:
        ck = compact_key(nom)
        if len(ck) >= 6:
            ck_map[ck].append(nom)
    for ck, names in ck_map.items():
        if 1 < len(names) <= 10:
            for i in range(len(names) - 1):
                ds.union(names[0], names[i + 1])

    # Règle 5 : Union par Core Tokens Exact Match (e.g. "SHANDONG TAIKAI" <=> "SHANDONG TAIKAI POWER ENGINEERING CO")
    core_map = defaultdict(list)
    for nom in all_cleaned:
        core = tuple(get_core_tokens(nom))
        if len(core) >= 2 or (len(core) == 1 and len(core[0]) >= 8):
            core_map[core].append(nom)
    for core, names in core_map.items():
        if 1 < len(names) <= 10:
            for i in range(len(names) - 1):
                ds.union(names[0], names[i + 1])

    # 3. Élection des noms canoniques par cluster
    clusters = defaultdict(list)
    for nom in all_cleaned:
        root = ds.find(nom)
        clusters[root].append(nom)

    canon_map = {}
    for root, members in clusters.items():
        members_sorted = sorted(members, key=lambda m: score_canonical_candidate(m, name_stats[m]), reverse=True)
        chosen = members_sorted[0]
        for m in members:
            canon_map[m] = chosen

    print(f"3. {len(clusters)} clusters formés à partir de {len(all_cleaned)} variantes.")

    # 4. Mise à jour de resultats_soumissionnaires en base
    print("4. Application des noms canoniques dans resultats_soumissionnaires...")
    updates_soum = []
    for _id, clean_name in row_cleaned_map.items():
        final_canon = canon_map.get(clean_name, clean_name)
        updates_soum.append((final_canon, _id))

    cur.executemany("UPDATE resultats_soumissionnaires SET nom_canonique = ? WHERE id = ?", updates_soum)
    con.commit()
    print(f"   {len(updates_soum)} soumissionnaires mis à jour.")

    # 5. Harmonisation de resultats_lots.attributaire_nom
    print("5. Harmonisation des attributaires dans resultats_lots...")
    cur.execute("SELECT id, attributaire_nom FROM resultats_lots WHERE attributaire_nom IS NOT NULL")
    lots_rows = cur.fetchall()
    updates_lots = []
    for lot_id, attr_nom in lots_rows:
        cleaned_attr = clean_company_name(attr_nom)
        if cleaned_attr in canon_map:
            updates_lots.append((canon_map[cleaned_attr], lot_id))

    if updates_lots:
        cur.executemany("UPDATE resultats_lots SET attributaire_nom = ? WHERE id = ?", updates_lots)
        con.commit()
        print(f"   {len(updates_lots)} lots mis à jour.")

    # 6. Re-population complète de la table `entreprises`
    print("6. Reconstruction de la table master `entreprises`...")
    from export_resultats_to_front import clean_contact_field, detect_ville, best

    cur.execute("""
        SELECT s.*, m.secteur_activite AS secteur
        FROM resultats_soumissionnaires s
        LEFT JOIN resultats_marches m ON m.id = s.resultat_id
        WHERE s.nom_canonique IS NOT NULL AND s.nom_canonique != 'INCONNU'
    """)
    all_subs = [dict(zip([d[0] for d in cur.description], row)) for row in cur.fetchall()]

    ent_dict = {}
    for s in all_subs:
        nom = s["nom_canonique"].strip()
        e = ent_dict.setdefault(nom, {
            "nom": nom, "soumissions": 0, "gagnes": 0, "montant_gagne": 0,
            "conformes": 0, "secteurs": set(), "ifu": None, "rccm": None,
            "tel": None, "email": None, "adresse": None, "ville": None, "groupement": 0
        })
        e["soumissions"] += 1
        conf = (s.get("conformite") or "").lower()
        if "conform" in conf and "non conform" not in conf:
            e["conformes"] += 1
        if s.get("est_attributaire"):
            e["gagnes"] += 1
            mt = best(
                s.get("montant_corrige_ttc_min") or s.get("montant_lu_ttc_min") or s.get("montant_corrige_htva_min") or s.get("montant_lu_htva_min"),
                s.get("montant_corrige_ttc_max") or s.get("montant_lu_ttc_max") or s.get("montant_corrige_htva_max") or s.get("montant_lu_htva_max")
            )
            if mt:
                e["montant_gagne"] += mt
        if s.get("secteur"):
            e["secteurs"].add(s["secteur"])

        c_tel, c_bp = clean_contact_field(s.get("telephone"), s.get("adresse_bp"))
        if not e["ifu"] and s.get("ifu") and is_valid_ifu(s.get("ifu")):
            e["ifu"] = str(s["ifu"]).strip()
        if not e["rccm"] and s.get("rccm") and is_valid_rccm(s.get("rccm")):
            e["rccm"] = str(s["rccm"]).strip()
        if not e["tel"] and c_tel:
            e["tel"] = c_tel
        if not e["email"] and s.get("email"):
            e["email"] = str(s["email"]).strip()
        if not e["adresse"] and c_bp:
            e["adresse"] = c_bp
        if not e["ville"]:
            detected = detect_ville(c_bp) or detect_ville(s.get("telephone")) or detect_ville(s.get("observations_motifs"))
            if detected:
                e["ville"] = detected
        if s.get("est_groupement"):
            e["groupement"] = 1

    cur.execute("DELETE FROM entreprises")
    insert_ent = []
    for e in ent_dict.values():
        taux = round(100 * e["gagnes"] / e["soumissions"]) if e["soumissions"] else 0
        insert_ent.append((
            e["nom"], e["ifu"], e["rccm"], e["tel"], e["email"], e["adresse"], e["ville"],
            json.dumps(sorted(list(e["secteurs"])), ensure_ascii=False),
            e["groupement"], e["soumissions"], e["gagnes"], e["conformes"], taux, int(e["montant_gagne"])
        ))

    cur.executemany("""
        INSERT INTO entreprises (
            nom_canonique, ifu, rccm, telephone, email, adresse_bp, ville,
            secteurs_json, est_groupement, nb_soumissions, nb_gagnes, nb_conformes,
            taux_reussite, montant_total_gagne_fcfa
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, insert_ent)
    con.commit()
    con.close()
    print(f"   {len(insert_ent)} entreprises consolidées insérées dans la table master entreprises.")


if __name__ == "__main__":
    main()
