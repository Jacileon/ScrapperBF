#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
export_resultats_to_front.py
============================
Exporte les RÉSULTATS (attributions) et les ENTREPRISES (soumissionnaires
agrégés) vers le front, dans un fichier séparé afin de ne pas interférer
avec export_db_to_front.py.

Lecture seule de marches_publics_burkina.db.
Génère web/app/assets/data_resultats.js : window.DATA_RESULTATS = {...}
"""
import sqlite3
import json
import re
from pathlib import Path

DB = Path("marches_publics_burkina.db")
OUT = Path("web/app/assets/data_resultats.js")


def rows(cur, sql, params=()):
    cur.execute(sql, params)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def best(a, b):
    vals = [v for v in (a, b) if v]
    return max(vals) if vals else None


_ADMIN_RE = re.compile(
    r"(?:confirmation|lettre\s+n[°o]|offre\s+(?:financière|technique|conforme|rejetée)|rabais|sous\s+réserve|variation.*constatée)",
    re.IGNORECASE,
)
_BP_RE = re.compile(r"((?:s/c\s*)?\d+\s*BP\s*\d+[^,\n]+)", re.IGNORECASE)
_TEL_PREFIX_RE = re.compile(r"^(?:,\s*)?(?:t[eé]l\s*[:\.]?\s*)+", re.IGNORECASE)
_TEL_NUM_RE = re.compile(r"(?:\+?226[\s\.-]*)?((?:0[1-7]|2[0-7]|5[0-8]|6\d|7\d)(?:[\s\.\-]?\d{2}){3})")
_NON_DIGIT_RE = re.compile(r"\D")

_VILLES_MAP = {
    "ouagadougou": "Ouagadougou", "ouaga": "Ouagadougou",
    "bobo-dioulasso": "Bobo-Dioulasso", "bobo": "Bobo-Dioulasso",
    "koudougou": "Koudougou", "ouahigouya": "Ouahigouya",
    "fada n'gourma": "Fada N'Gourma", "fada": "Fada N'Gourma",
    "dédougou": "Dédougou", "dedougou": "Dédougou",
    "banfora": "Banfora", "kaya": "Kaya", "tenkodogo": "Tenkodogo",
    "ziniaré": "Ziniaré", "ziniare": "Ziniaré",
    "manga": "Manga", "dori": "Dori", "gaoua": "Gaoua", "saaba": "Saaba",
    "pô": "Pô", "po": "Pô", "koupéla": "Koupéla", "koupela": "Koupéla",
}
_VILLES_RE = re.compile(r"\b(" + "|".join(sorted((re.escape(k) for k in _VILLES_MAP), key=len, reverse=True)) + r")\b", re.IGNORECASE)

_BAD_OBJET_RE = re.compile(
    r"^(?:portant\s+[«\"]|enveloppe\s+pr[ée]visionnelle|infructueux\s+pour|"
    r"pour\s+(?:absence\s+de\s+pli|offre\s+hors\s+enveloppe|le\s+d[ée]veloppement|"
    r"l[’']ouverture|un\s+montant|une\s+dur[ée]e|la\s+p[ée]riode|un\s+d[ée]lai|"
    r"le\s+d[ée]lai|l[’']analyse|les\s+[ée]l[èe]ves|la\s+p[ée]pini[èe]re|l[’']acquisition\s+de\s*:?\s*$))",
    re.IGNORECASE,
)
_DASHES_RE = re.compile(r"\s*-{3,}\s*")
_RCCM_IFU_TAIL_RE = re.compile(r"\s+(?:BF\s*[A-Z]{2,4}\s*\d{4}.*|00\d{5,8}\s*[A-Z]\b.*)$")
_BULL_NUM_RE = re.compile(r"(\d{4})")

_BAD_OBJET_RE = re.compile(
    r"^(?:portant\s+[«\"]|enveloppe\s+pr[ée]visionnelle|infructueux\s+pour|"
    r"pour\s+(?:absence\s+de\s+pli|offre\s+hors\s+enveloppe|le\s+d[ée]veloppement|"
    r"l[’']ouverture|un\s+montant|une\s+dur[ée]e|la\s+p[ée]riode|un\s+d[ée]lai|"
    r"le\s+d[ée]lai|l[’']analyse|les\s+[ée]l[èe]ves|la\s+p[ée]pini[èe]re|l[’']acquisition\s+de\s*:?\s*$))",
    re.IGNORECASE,
)
_DASHES_RE = re.compile(r"\s*-{3,}\s*")
_RCCM_IFU_TAIL_RE = re.compile(r"\s+(?:BF\s*[A-Z]{2,4}\s*\d{4}.*|00\d{5,8}\s*[A-Z]\b.*)$")
_BULL_NUM_RE = re.compile(r"(\d{4})")


def clean_contact_field(raw_tel, raw_bp):
    """
    Sépare et filtre les téléphones et adresses BP/ville.
    Élimine les notes administratives/procédurales.
    """
    tel_out = (raw_tel or "").strip()
    bp_out = (raw_bp or "").strip()

    if not tel_out:
        return None, (bp_out if bp_out else None)

    if _ADMIN_RE.search(tel_out):
        return None, (bp_out if bp_out else None)

    bp_match = _BP_RE.search(tel_out)
    if bp_match:
        found_bp = bp_match.group(1).strip()
        if not bp_out:
            bp_out = found_bp
        tel_out = tel_out.replace(bp_match.group(0), "")

    tel_out = _TEL_PREFIX_RE.sub("", tel_out).strip(" ,;:-")

    valid_nums = []
    for m_num in _TEL_NUM_RE.findall(tel_out):
        digits = _NON_DIGIT_RE.sub("", m_num)
        if len(digits) == 8 and not digits.startswith("00"):
            valid_nums.append(digits)
    tel_out = " / ".join(dict.fromkeys(valid_nums)) if valid_nums else ""

    return (tel_out if tel_out else None), (bp_out if bp_out else None)


def detect_ville(text):
    if not text:
        return None
    m = _VILLES_RE.search(text)
    return _VILLES_MAP.get(m.group(1).lower()) if m else None


def write(data):
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        "// Généré par export_resultats_to_front.py — ne pas éditer à la main\n"
        "window.DATA_RESULTATS = " + json.dumps(data, ensure_ascii=False) + ";\n",
        encoding="utf-8",
    )


def build_front_payload(db_path: Path = DB, con=None) -> dict:
    own_con = con is None
    if own_con:
        if not db_path.exists():
            return {"resultats": [], "entreprises": [], "stats": {}, "ready": False}
        con = sqlite3.connect(db_path, timeout=10)
        con.execute("PRAGMA journal_mode=WAL")
    cur = con.cursor()
    if not hasattr(con, "_raw"):
        tables = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    else:
        # Postgres (base live) : pas de sqlite_master ni de PRAGMA.
        tables = {r[0] for r in cur.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema='public'"
        ).fetchall()}
    need = {"resultats_marches", "resultats_lots", "resultats_soumissionnaires"}
    if not need.issubset(tables):
        if own_con:
            con.close()
        return {"resultats": [], "entreprises": [], "stats": {}, "ready": False}

    # Pré-charger budgets prévisionnels des annonces liées pour enrichir les résultats
    avis_budgets = {}
    if "annonces_avis" in tables:
        for a_id, a_bud in cur.execute("SELECT id, budget_previsionnel_fcfa FROM annonces_avis WHERE budget_previsionnel_fcfa IS NOT NULL").fetchall():
            avis_budgets[a_id] = a_bud

    marches = {m["id"]: m for m in rows(cur, "SELECT * FROM resultats_marches")}
    lots = rows(cur, "SELECT * FROM resultats_lots")

    # Noms canoniques et montants des attributaires par (résultat, lot)
    win_canons = {}
    win_amounts = {}
    for w in rows(cur, """
        SELECT resultat_id, lot_id, nom_canonique,
               COALESCE(NULLIF(montant_corrige_ttc_max,0), NULLIF(montant_corrige_ttc_min,0),
                        NULLIF(montant_lu_ttc_max,0), NULLIF(montant_lu_ttc_min,0),
                        NULLIF(montant_corrige_htva_max,0), NULLIF(montant_corrige_htva_min,0),
                        NULLIF(montant_lu_htva_max,0), NULLIF(montant_lu_htva_min,0), 0) AS mnt
        FROM resultats_soumissionnaires
        WHERE est_attributaire = 1
    """):
        if w["nom_canonique"]:
            win_canons.setdefault((w["resultat_id"], w["lot_id"]), []).append(w["nom_canonique"])
        if w["mnt"] and w["mnt"] > 0:
            cur_m = win_amounts.get((w["resultat_id"], w["lot_id"]), 0)
            if w["mnt"] > cur_m:
                win_amounts[(w["resultat_id"], w["lot_id"])] = w["mnt"]

    def _clean_objet(raw_obj, intitule, autorite):
        def _is_bad(s):
            if not s or len(s.strip()) < 15:
                return True
            return bool(_BAD_OBJET_RE.match(s.strip()))
        o = (raw_obj or "").strip()
        it = (intitule or "").strip()
        if _is_bad(o):
            if not _is_bad(it):
                return it
            return f"Délibération — {autorite or 'Marché public'}"
        return o

    _INVALID_ATTR = {
        "NON", "OUI", "OFFRE", "AUCUN", "NEANT", "NÉANT", "INCONNU",
        "RETENU", "NON RETENU", "CONFORME", "NON CONFORME", "RAS", "N/A", "NA", "-", "..."
    }

    def _clean_attr(raw_attr):
        if not raw_attr:
            return None
        s = _DASHES_RE.sub(" ", str(raw_attr)).strip()
        s = _RCCM_IFU_TAIL_RE.sub("", s).strip()
        if not s or s.upper() in _INVALID_ATTR or len(s) <= 1:
            return None
        return s

    def _bull_num(b_str, id_str):
        m_b = _BULL_NUM_RE.search(str(b_str or '') + ' ' + str(id_str or ''))
        return int(m_b.group(1)) if m_b else 0

    try:
        from backend.security import encode_opaque_id as _raw_enc_tok
    except Exception:
        _raw_enc_tok = None

    _tok_memo = {}

    def _enc_tok(kind, val):
        if not _raw_enc_tok or not val:
            return None
        k = (kind, val)
        res = _tok_memo.get(k)
        if res is None:
            res = _raw_enc_tok(kind, val)
            _tok_memo[k] = res
        return res

    # ---- COMPTE DES SOUMISSIONNAIRES PAR LOT (fallback pour nb_plis) ----
    soum_counts_rows = rows(cur, """
        SELECT resultat_id, lot_id, COUNT(*) AS cnt
        FROM resultats_soumissionnaires
        GROUP BY resultat_id, lot_id
    """)
    soum_counts = {(r["resultat_id"], r["lot_id"]): r["cnt"] for r in soum_counts_rows}

    # ---- RÉSULTATS : une entrée par lot (attribué ou infructueux) ----
    resultats = []
    for lot in lots:
        m = marches.get(lot["resultat_id"], {})
        lot_winners = list(dict.fromkeys(win_canons.get((lot["resultat_id"], lot["id"]), [])))
        attr_display = _clean_attr(lot["attributaire_nom"]) or (" ; ".join(lot_winners) if lot_winners else None)
        avis_id = m.get("annonce_avis_id")
        budget_prev = (
            best(lot.get("budget_lot_min_fcfa"), lot.get("budget_lot_max_fcfa"))
            or best(m.get("budget_previsionnel_min_fcfa"), m.get("budget_previsionnel_max_fcfa"))
            or (avis_budgets.get(avis_id) if avis_id else None)
        )
        b_inf = lot.get("borne_inf_basse_fcfa")
        tol_5 = lot.get("seuil_tolerance_5pct_fcfa") or (round(b_inf * 0.95) if b_inf else None)
        montant_val = (
            best(lot["montant_attribue_min_fcfa"], lot["montant_attribue_max_fcfa"])
            or win_amounts.get((lot["resultat_id"], lot["id"]))
        )
        clean_obj = _clean_objet(m.get("objet"), lot.get("intitule_lot"), m.get("autorite_contractante"))
        attr_canon = (lot_winners[0] if lot_winners else None) or lot["attributaire_nom"]
        resultats.append({
            "tok": _enc_tok("res", lot["resultat_id"]),
            "avis_tok": _enc_tok("mkt", avis_id),
            "attr_tok": _enc_tok("ent", attr_canon),
            "attributaire_canon": attr_canon,
            "attributaires_canons": lot_winners,
            "id": f'{lot["resultat_id"]}#{lot["numero_lot"]}',
            "marche_id": lot["resultat_id"],
            "avis_id": avis_id,
            "objet": clean_obj,
            "autorite": m.get("autorite_contractante"),
            "secteur": m.get("secteur_activite"),
            "bulletin": m.get("bulletin"),
            "b_num": _bull_num(m.get("bulletin"), lot["resultat_id"]),
            "pages": m.get("pages"),
            "date": m.get("date_parution"),
            "date_iso": m.get("date_iso"),
            "date_depouillement": m.get("date_depouillement"),
            "date_deliberation": m.get("date_deliberation"),
            "financement": m.get("financement"),
            "methode_selection": m.get("methode_selection"),
            "reference": m.get("reference_dossier"),
            "lot": lot["numero_lot"],
            "intitule": lot["intitule_lot"],
            "nb_plis": lot["nombre_plis_recus"] or soum_counts.get((lot["resultat_id"], lot["id"])) or None,
            "budget_prev": budget_prev,
            "moyenne_offres": lot.get("moyenne_offres_fcfa"),
            "borne_inf": b_inf,
            "seuil_tol": tol_5,
            "borne_sup": lot.get("borne_sup_elevee_fcfa"),
            "attributaire": attr_display,
            "montant": montant_val,
            "infructueux": bool(lot["est_infructueux"]),
            "motif": lot["motif_infructueux"],
            "delai": lot["delai_execution"],
        })
    resultats.sort(key=lambda x: (x.get("date_iso") or "", x.get("b_num") or 0), reverse=True)

    # ---- ENTREPRISES : agrégation des soumissionnaires par nom canonique ----
    subs = rows(cur, """
        SELECT s.*, m.secteur_activite AS secteur
        FROM resultats_soumissionnaires s
        LEFT JOIN resultats_marches m ON m.id = s.resultat_id
    """)
    _INVALID_NAMES = {
        "NON", "OUI", "OFFRE", "AUCUN", "NEANT", "NÉANT", "INCONNU",
        "SOUMISSIONNAIRE INCONNU", "RETENU", "NON RETENU", "CONFORME",
        "NON CONFORME", "ATTRIBUTAIRE", "RAS", "N/A", "NA", "-", "...",
        "PAS", "SANS", "BF", "RE (S)", "SOUMISSIONNAIRE", "ENTREPRISE",
    }
    ent = {}
    for s in subs:
        nom = (s["nom_canonique"] or s["nom_soumissionnaire"] or "").strip()
        nom_up = nom.upper()
        if not nom or len(nom) <= 2 or nom.isdigit() or nom_up in _INVALID_NAMES:
            continue
        e = ent.setdefault(nom, {
            "nom": nom, "soumissions": 0, "gagnes": 0, "montant_gagne": 0,
            "conformes": 0, "secteurs": set(), "ifu": None, "rccm": None,
            "tel": None, "email": None, "adresse": None, "ville": None, "groupement": False,
        })
        e["soumissions"] += 1
        conf = (s["conformite"] or "").lower()
        if "conform" in conf and "non conform" not in conf:
            e["conformes"] += 1
        if s["est_attributaire"]:
            e["gagnes"] += 1
            mt = best(
                s["montant_corrige_ttc_min"] or s["montant_lu_ttc_min"] or s["montant_corrige_htva_min"] or s["montant_lu_htva_min"],
                s["montant_corrige_ttc_max"] or s["montant_lu_ttc_max"] or s["montant_corrige_htva_max"] or s["montant_lu_htva_max"],
            )
            if mt:
                e["montant_gagne"] += mt
        if s["secteur"]:
            e["secteurs"].add(s["secteur"])

        # Coordonnées avec nettoyage
        c_tel, c_bp = clean_contact_field(s.get("telephone"), s.get("adresse_bp"))
        if not e["ifu"] and s.get("ifu"):
            e["ifu"] = str(s["ifu"]).strip()
        if not e["rccm"] and s.get("rccm"):
            e["rccm"] = str(s["rccm"]).strip()
        if not e["tel"] and c_tel:
            e["tel"] = c_tel
        if not e["email"] and s.get("email"):
            e["email"] = str(s["email"]).strip()
        if not e["adresse"] and c_bp:
            e["adresse"] = c_bp

        # Détection de ville
        if not e["ville"]:
            detected = detect_ville(c_bp) or detect_ville(s.get("telephone")) or detect_ville(s.get("observations_motifs"))
            if detected:
                e["ville"] = detected

        if s.get("est_groupement"):
            e["groupement"] = True

    entreprises = []
    villes_set = set()
    for e in ent.values():
        e["tok"] = _enc_tok("ent", e["nom"])
        e["secteurs"] = sorted(e["secteurs"])
        e["taux_reussite"] = round(100 * e["gagnes"] / e["soumissions"]) if e["soumissions"] else 0
        if e["ville"]:
            villes_set.add(e["ville"])
        entreprises.append(e)
    entreprises.sort(key=lambda x: (-x["gagnes"], -x["montant_gagne"], -x["soumissions"]))

    attributions = [r for r in resultats if r["attributaire"] and not r["infructueux"]]
    stats = {
        "nb_resultats": len(marches),
        "nb_attributions": len(attributions),
        "nb_infructueux": sum(1 for r in resultats if r["infructueux"]),
        "nb_entreprises": len(entreprises),
        "montant_total": sum((r["montant"] or 0) for r in attributions),
        "villes": sorted(villes_set),
    }

    payload = {"resultats": resultats, "entreprises": entreprises, "stats": stats, "ready": True}
    if own_con:
        con.close()
    return payload


def main():
    if not DB.exists():
        print(f"Base de données {DB} introuvable.")
        return
    payload = build_front_payload(DB)
    if not payload.get("ready"):
        write(payload)
        print("Tables de résultats absentes — fichier vide généré.")
        return
    write(payload)
    stats = payload["stats"]
    print(f"OK — {stats['nb_resultats']} résultats, {stats['nb_attributions']} attributions, "
          f"{stats['nb_entreprises']} entreprises, {stats['nb_infructueux']} infructueux, {len(stats['villes'])} villes.")


if __name__ == "__main__":
    main()
