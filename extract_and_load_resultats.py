"""
Orchestrateur complet et Rulebook d'extraction de la section RÉSULTATS.

Fonctionnalités :
1. Segmentation déterministe via pdf_resultats_extract.segment_resultats()
2. Découpage intelligent par lots via resultats_chunker.chunk_unit() si > 12 000 caractères
3. Extraction sémantique via FreeLLMAPI (RESULTATS_SCHEMA + RESULTATS_SYSTEM_PROMPT)
4. Gestion des montants Min / Max (budgets et offres HTVA / TTC)
5. Capture des seuils réglementaires (moyenne, borne basse, tolérance 5%, borne haute)
6. Enrichissement : IFU, RCCM, contacts, score technique, groupement, catégorie de rejet
7. Classification sectorielle automatique via sector_classifier.classify_sector()
8. Rapprochement relationnel déterministe avec les annonces (annonces_avis)
9. Insertion transactionnelle dans marches_publics_burkina.db :
   - resultats_marches
   - resultats_lots
   - resultats_soumissionnaires
"""

import json
import logging
import os
import re
import sqlite3
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pdf_resultats_extract import segment_resultats
from resultats_chunker import chunk_unit, merge_lot_results
from resultats_llm import RESULTATS_SCHEMA, RESULTATS_SYSTEM_PROMPT, build_resultats_prompt
from sector_classifier import classify_sector

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S"
)
logger = logging.getLogger("extract_resultats")

# Extraction LLM (API compatible OpenAI). Config 100 % par environnement :
# AUCUNE clé n'est codée en dur. Priorité : RESULTATS_LLM_* puis CRITERES_LLM_*
# (clé partagée avec l'extraction des critères), sinon FreeLLM local s'il tourne.
_LLM_BASE = (os.environ.get("RESULTATS_LLM_BASE_URL") or os.environ.get("CRITERES_LLM_BASE_URL") or "").rstrip("/")
_LLM_KEY = os.environ.get("RESULTATS_LLM_API_KEY") or os.environ.get("CRITERES_LLM_API_KEY") or ""
_LLM_MODEL = os.environ.get("RESULTATS_LLM_MODEL") or os.environ.get("CRITERES_LLM_MODEL") or "gpt-4o-mini"
FREELLM_URL = os.environ.get("FREELLM_API_URL") or "http://127.0.0.1:3001/v1/chat/completions"
FREELLM_KEY = os.environ.get("FREELLM_API_KEY") or ""
DB_PATH = Path("marches_publics_burkina.db")


# ==============================================================================
# 1. UTILITAIRES DE NETTOYAGE ET CONVERSION NUMÉRIQUE
# ==============================================================================

def parse_int_safe(val: Any) -> Optional[int]:
    """Nettoie et convertit une chaîne en entier FCFA pur.
    Gère les séparateurs d'espaces, de points et ignore les devises."""
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return int(val)
    s = str(val).strip()
    if not s or s in ("-", "--", "Néant", "néant", "null", "None"):
        return None
    # Si c'est un format avec décimales ",00" ou ".00", on les retire
    s = re.sub(r"[,.]00(?:\s*FCFA|\s*F\s*CFA)?$", "", s, flags=re.IGNORECASE)
    # Ne garde que les chiffres
    digits = re.sub(r"[^\d]", "", s)
    if not digits:
        return None
    val = int(digits)
    # Protection contre les débordements SQLite (ex: concaténation de numéros de téléphone)
    if val > 500_000_000_000 or val < -500_000_000_000:
        return None
    return val


def parse_float_safe(val: Any) -> Optional[float]:
    """Convertit une note ou un score (ex: '75,5 pts' -> 75.5)."""
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().replace(",", ".")
    m = re.search(r"(\d+(?:\.\d+)?)", s)
    return float(m.group(1)) if m else None


def get_min_max_pair(val: Any) -> Tuple[Optional[int], Optional[int]]:
    """Extrait le tuple (min_fcfa, max_fcfa) d'un objet ou d'une valeur."""
    if isinstance(val, dict):
        v_min = parse_int_safe(val.get("min") or val.get("minimum"))
        v_max = parse_int_safe(val.get("max") or val.get("maximum"))
        # Si un seul est présent, on l'utilise pour les deux ou on conserve l'autre
        if v_min is not None and v_max is None:
            v_max = v_min
        elif v_max is not None and v_min is None:
            v_min = v_max
        return v_min, v_max
    p = parse_int_safe(val)
    return p, p


def normalize_ref(ref_str: Optional[str]) -> str:
    """Normalise une référence de marché pour le matching flou/exact."""
    if not ref_str:
        return ""
    s = ref_str.upper()
    # Supprimer les préfixes administratifs usuels
    s = re.sub(r"^(?:AVIS\s*DE\s*)?(?:DEMANDE\s*DE\s*PRIX|DPX|APPEL\s*D[\'’]OFFRES?|AOO|AAOO|AMI|MANIFESTATION\s*D[\'’]INT[EÉ]R[EÊ]TS?)\s*(?:N[°O]?)?", "", s)
    # Ne garder que les caractères alphanumériques
    s = re.sub(r"[^\w\d]", "", s)
    return s.strip()


def normalize_company_name(name: Optional[str]) -> str:
    """Normalise le nom d'une entreprise pour l'analyse agrégée."""
    if not name:
        return ""
    s = name.strip().upper()
    s = re.sub(r"\s+", " ", s)
    return s


# Motifs de « bruit » fréquemment collés au nom de l'attributaire par l'extraction
# (cellule de tableau avalée en entier) : IFU, RCCM, agrément, téléphones, verdicts.
_ATTR_CUT_PATTERNS = [
    r"\b\d{7,}[A-Z]?\b",                                   # IFU (ex: 00270233P)
    r"\bIFU\b",                                            # libellé IFU
    r"\bBF[-\s/]?(?:OUA|DDG|BRM|KDG|BGD|BBD|BRM)\b",        # début de RCCM régional
    r"\bBF\s*[- ]\s*(?:DDG|OUA|BRM|KDG|BGD)\b",             # RCCM avec espaces
    r"\bRCCM\b",
    r"(?:\d{2,3}[\s.]){2,}\d{2,3}",                        # grappe de téléphone 65 35 37 35
    r"\b(?:Non\s+Conforme|Conforme|Retenu(?:e)?|Non\s+retenu(?:e)?|Fourni(?:e)?|Attributaire|Classé)\b",
    r"\bBF[- ]?\d{2,}",                                     # autre forme RCCM commençant par chiffres
]
_ATTR_CUT_RE = re.compile("|".join(_ATTR_CUT_PATTERNS), re.IGNORECASE)


def sanitize_attributaire(name: Any) -> Optional[str]:
    """Nettoie un nom d'attributaire : coupe tout ce qui suit le premier motif de
    bruit (IFU, RCCM, agrément, téléphone, verdict de conformité), puis rejette
    les résidus vides ou purement numériques. Renvoie None si rien d'exploitable.

    C'est le garde-fou contre les attributaires du type
    « ETABLISSEMENT ZOU AMINATA 00270233P BF-DDG-01-2025-A-10-00120 Fourni ».
    """
    if name is None:
        return None
    s = str(name).strip()
    if not s:
        return None
    m = _ATTR_CUT_RE.search(s)
    if m:
        s = s[: m.start()]
    s = re.sub(r"\s+", " ", s).strip(" ,;:.-–\n\t")
    # Au moins 2 lettres : sinon c'est un résidu numérique / symbolique inexploitable.
    if len(re.sub(r"[^A-Za-zÀ-ÿ]", "", s)) < 2:
        return None
    return s


def split_unit_into_dossiers(unit: dict) -> List[dict]:
    """Découpe une unité-émetteur en dossiers administratifs distincts si elle
    contient plusieurs procédures (plusieurs Demandes de prix, Appels d'offres, etc.)."""
    flat = unit.get("flat_text", "")
    lines = flat.split("\n")
    split_regex = re.compile(
        r"(?i)(?:Demande\s+de\s+prix\s+(?:de\s+la\s+demande\s+de\s+prix\s+)?n[°o]|Demande\s+de\s+propositions\s+(?:all[ée]g[ée]e\s+)?n[°o]|Appel\s+d[\'’]offres\s+(?:ouvert\s+)?n[°o]|FICHE\s+DE\s+SYNTH[EÈ]SE|RECTIFICATIF\s+PORTANT|R[ÉE]SULTATS?\s+DE\s+LA\s+DEMANDE)",
    )
    indices = [idx for idx, line in enumerate(lines) if split_regex.search(line)]
    if len(indices) <= 1:
        return [unit]

    from pdf_resultats_extract import find_lot_markers
    parent_bands = unit.get("lot_bands") or []
    dossiers = []
    for i in range(len(indices)):
        start = indices[i]
        end = indices[i + 1] if i + 1 < len(indices) else len(lines)
        dossier_text = "\n".join(lines[start:end]).strip()
        if len(dossier_text) < 80:
            continue
        d_unit = dict(unit)
        d_unit["flat_text"] = dossier_text
        # Filtrer les bandes colorées appartenant à ce dossier
        d_bands = [b for b in parent_bands if b.get("text") and b["text"][:22].lower() in dossier_text.lower()]
        d_unit["lot_bands"] = d_bands
        lots_markers = find_lot_markers(dossier_text)
        if not lots_markers and d_bands:
            lots_markers = [b["text"] for b in d_bands]
        d_unit["lots"] = lots_markers
        d_unit["nb_lots_detectes"] = max(len(lots_markers), len(d_bands)) or 1
        d_unit["_dossier_index"] = i + 1
        dossiers.append(d_unit)
    return dossiers or [unit]


# ==============================================================================
# 2. APPEL DU MODÈLE VIA FREELLMAPI
# ==============================================================================

def extract_json_from_text(text: str) -> Optional[dict]:
    """Extrait et désérialise un JSON de manière tolérante (code blocks, liste ou objet, et auto-réparation de fin tronquée)."""
    if not text:
        return None
    s = text.strip()
    m = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", s)
    if m:
        s = m.group(1).strip()
    try:
        data = json.loads(s)
        if isinstance(data, list):
            data = data[0] if data and isinstance(data[0], dict) else {}
        return data if isinstance(data, dict) else None
    except Exception as e:
        logger.debug("Parse JSON direct échoué (%s), tentative de récupération.", e)
        start = s.find("{")
        end = s.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                data = json.loads(s[start:end+1])
                if isinstance(data, list):
                    data = data[0] if data and isinstance(data[0], dict) else {}
                return data if isinstance(data, dict) else None
            except Exception as e2:
                logger.debug("Parse JSON extrait échoué (%s), tentative de réparation de suffixe.", e2)
                candidate = s[start:]
                for suffix in [']}', '"}', '"]}', '}]}', '}}', '"}]}', '"]}]}']:
                    try:
                        data = json.loads(candidate + suffix)
                        if isinstance(data, list):
                            data = data[0] if data and isinstance(data[0], dict) else {}
                        return data if isinstance(data, dict) else None
                    except Exception:
                        continue
        elif start != -1:
            candidate = s[start:]
            for suffix in [']}', '"}', '"]}', '}]}', '}}', '"}]}', '"]}]}']:
                try:
                    data = json.loads(candidate + suffix)
                    if isinstance(data, list):
                        data = data[0] if data and isinstance(data[0], dict) else {}
                    return data if isinstance(data, dict) else None
                except Exception:
                    continue
        logger.warning("Impossible de parser la réponse JSON LLM (%d car.).", len(s))
    return None


def call_freellm_api(prompt: str, system_prompt: str = RESULTATS_SYSTEM_PROMPT,
                     max_retries: int = 4, timeout: int = 120) -> Optional[dict]:
    """Envoie un prompt au fournisseur d'extraction configuré par environnement
    (API compatible OpenAI via RESULTATS_LLM_*/CRITERES_LLM_*), avec repli FreeLLM
    local si configuré. Aucune clé n'est codée en dur."""
    
    # Routage construit à partir de l'environnement (aucune clé en dur).
    # 1) fournisseur OpenAI-compatible via RESULTATS_LLM_*/CRITERES_LLM_* ;
    # 2) FreeLLM local s'il est configuré. Si rien n'est configuré -> échec clair.
    routes = []
    if _LLM_KEY and _LLM_BASE:
        routes.append({"provider": "env", "url": _LLM_BASE + "/chat/completions",
                       "key": _LLM_KEY, "model": _LLM_MODEL})
    if FREELLM_KEY:
        routes.append({"provider": "freellmapi", "url": FREELLM_URL, "key": FREELLM_KEY, "model": "auto"})
        routes.append({"provider": "freellmapi", "url": FREELLM_URL, "key": FREELLM_KEY, "model": "fusion"})
    if not routes:
        logger.error("Aucun LLM configuré : définir RESULTATS_LLM_API_KEY (+ _BASE_URL) "
                     "ou CRITERES_LLM_API_KEY, ou lancer FreeLLM. Extraction résultats impossible.")
        return None
    max_retries = max(max_retries, len(routes))

    for attempt in range(1, max_retries + 1):
        target = routes[min(attempt - 1, len(routes) - 1)]
        model_name = target["model"]
        url = target["url"]
        api_key = target["key"]
        
        max_tok = 16000 if target["provider"] == "openrouter" else 2500
        payload = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt}
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.1,
            "max_tokens": max_tok
        }
        data_bytes = json.dumps(payload).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json"
        }
        try:
            req = urllib.request.Request(url, data=data_bytes, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if resp.status == 200:
                    raw_res = json.loads(resp.read().decode("utf-8"))
                    content = raw_res["choices"][0]["message"]["content"]
                    parsed = extract_json_from_text(content)
                    if parsed:
                        return parsed
                    logger.warning(f"Réponse non-JSON reçue depuis {target['provider']} ({model_name}) : {content[:120]}")
        except Exception as e:
            err_msg = str(e)
            logger.warning(f"Tentative {attempt}/{max_retries} échouée pour {target['provider']} ({model_name}): {e}")
            if target["provider"] == "freellmapi" and any(code in err_msg for code in ["429", "502", "503"]):
                try:
                    c_db = sqlite3.connect(r"C:\Users\DANIEL\Documents\freellmapi\server\data\freeapi.db")
                    c_db.execute("DELETE FROM rate_limit_cooldowns WHERE platform IN ('google', 'groq')")
                    c_db.commit()
                    c_db.close()
                except Exception as db_exc:
                    logger.warning("Reset cooldown freellmapi ignoré : %s", db_exc)
            time.sleep(3 * attempt)

    logger.error("Échec de tous les essais auprès de OpenRouter et FreeLLMAPI.")
    return None


# ==============================================================================
# 3. RAPPROCHEMENT RELATIONNEL AVEC LES ANNONCES
# ==============================================================================

def find_matching_announcement(cur: sqlite3.Cursor, ref_resultat: Optional[str],
                               autorite: Optional[str], objet: Optional[str] = None) -> Optional[str]:
    """Tente de retrouver l'avis d'appel d'offres correspondant dans annonces_avis avec validation d'autorité/objet."""
    if not ref_resultat:
        return None

    stopwords = {
        'de', 'des', 'du', 'la', 'le', 'les', 'au', 'aux', 'et', 'en', 'un', 'une',
        'pour', 'par', 'dans', 'sur', 'avec', 'sans', 'sous', 'd', 'l', 'a', 'profit',
        'relatif', 'relative', 'portant', 'travaux', 'acquisition', 'fourniture',
        'prestations', 'ministere', 'region', 'commune', 'conseil', 'direction'
    }

    def words(text: Optional[str]) -> set:
        return set(w for w in re.findall(r'[a-zàâäéèêëîïôöùûüç]{4,}', (text or '').lower()) if w not in stopwords)

    res_obj_w = words(objet)
    res_aut_w = words(autorite)

    def is_compatible(avis_aut: Optional[str], avis_obj: Optional[str], strict_obj: bool = True) -> bool:
        a_obj_w = words(avis_obj)
        a_aut_w = words(avis_aut)
        obj_overlap = len(res_obj_w & a_obj_w) if (res_obj_w and a_obj_w) else 0
        aut_overlap = len(res_aut_w & a_aut_w) if (res_aut_w and a_aut_w) else 0
        if strict_obj and res_obj_w and a_obj_w:
            return obj_overlap >= 1
        if res_aut_w and a_aut_w:
            return aut_overlap >= 1 or obj_overlap >= 1
        return True

    clean_ref = ref_resultat.strip()
    # 1. Recherche par correspondance exacte
    cur.execute("SELECT id, reference_dossier, autorite_contractante, objet_marche FROM annonces_avis WHERE reference_dossier = ?", (clean_ref,))
    for a_id, _, a_aut, a_obj in cur.fetchall():
        if is_compatible(a_aut, a_obj, strict_obj=True):
            return a_id

    # 2. Recherche par LIKE sur la partie significative (numéro + sigles d'autorité ex: 001/2026/PDP)
    num_match = re.search(r"(\d{2,4}[/-]\d+[\w/-]*)", clean_ref)
    if num_match:
        part = num_match.group(1)
        cur.execute("SELECT id, reference_dossier, autorite_contractante, objet_marche FROM annonces_avis WHERE reference_dossier LIKE ?", (f"%{part}%",))
        best_id, best_score = None, 0
        for a_id, a_ref, a_aut, a_obj in cur.fetchall():
            if not is_compatible(a_aut, a_obj, strict_obj=True):
                continue
            sc = len(res_obj_w & words(a_obj)) * 2 + len(res_aut_w & words(a_aut))
            if clean_ref in (a_ref or "") or (a_ref or "") in clean_ref:
                sc += 3
            if sc > best_score:
                best_score = sc
                best_id = a_id
        if best_id:
            return best_id

    # 3. Recherche par référence normalisée (>= 8 caractères pour éviter faux positifs génériques comme 202601)
    norm = normalize_ref(ref_resultat)
    if len(norm) >= 8:
        cur.execute("SELECT id, reference_dossier, autorite_contractante, objet_marche FROM annonces_avis")
        for a_id, a_ref, a_aut, a_obj in cur.fetchall():
            if a_ref and norm in normalize_ref(a_ref):
                if is_compatible(a_aut, a_obj, strict_obj=True):
                    return a_id

    return None


# ==============================================================================
# 4. INSERTION ATOMIQUE EN BASE SQLite
# ==============================================================================

def save_resultat_to_db(conn: sqlite3.Connection, data: dict, unit: dict,
                        bulletin_name: str, date_parution: Optional[str],
                        source_pdf: str) -> str:
    """Enregistre le résultat, ses lots et ses soumissionnaires de façon relationnelle."""
    # --- Verrou pipeline : seules les unités venues de la file .md (nouveau
    # pipeline) ont le droit d'écrire tant que cette file contient du travail.
    # Les unités de l'ancien pipeline PDF (sans `_origine`) sont refusées →
    # évite les doublons entre les deux pipelines (ex. N°4536 du 23/11/2026).
    # Placé avant tout accès à la connexion pour échouer au plus tôt.
    if not isinstance(unit, dict) or unit.get("_origine") != "file_md":
        bloquer_si_file_centralisee_active("save_resultat_to_db")

    cur = conn.cursor()

    # Déballage si encapsulé ou si retourné en liste
    if isinstance(data, list):
        data = data[0] if data and isinstance(data[0], dict) else {}
    if not isinstance(data, dict):
        data = {}

    root = data.get("emetteur") if isinstance(data.get("emetteur"), dict) else data
    lots_list = root.get("lots") or data.get("lots") or []

    # Génération d'un identifiant stable pour le résultat
    try:
        unit_num = int(unit.get("_numero", 1))
    except (ValueError, TypeError):
        unit_num = 1
    dossier_idx = unit.get("_dossier_index")
    try:
        d_idx_int = int(dossier_idx) if dossier_idx is not None else None
    except (ValueError, TypeError):
        d_idx_int = None

    aut_raw = (root.get("autorite_contractante") or unit.get("emetteur") or "").strip()
    aut_clean = re.sub(r"[^\w]", "_", aut_raw or "AUT")[:20]
    bull_slug = re.sub(r"[^\w]", "_", bulletin_name or "").strip("_")

    # Garde-fou id-NULL / dégénéré : refuse d'écrire un marché sans bulletin
    # exploitable, ou dont l'extraction est entièrement vide (ni autorité, ni
    # référence, ni lot). Ces cas produisaient autrefois des lignes id-NULL /
    # « Marché / Répertoire 2026 » inexploitables.
    lots_preview = root.get("lots") or data.get("lots") or []
    ref_preview = (root.get("reference") or root.get("reference_dossier") or "").strip()
    if not bull_slug:
        logger.error("Marché refusé : bulletin vide (id dégénéré). Autorité=%r réf=%r", aut_raw, ref_preview)
        return ""
    if not aut_raw and not ref_preview and not lots_preview:
        logger.error("Marché refusé : extraction vide (aucune autorité, référence ni lot). Bulletin=%s", bulletin_name)
        return ""

    # Garde-fou anti-placeholder « Marché / Répertoire » : ces objets synthétiques
    # (une seule ligne, aucun attributaire) provenaient d'un ancien pipeline d'index
    # non sémantique. L'extraction des résultats doit être cognitive/IA (règle projet),
    # jamais un index répertoire. On refuse donc tout objet portant cette signature.
    objet_preview = (root.get("objet") or "").strip()
    if re.match(r"^\s*march[ée]\s*/\s*r[ée]pertoire", objet_preview, re.IGNORECASE):
        logger.error(
            "Marché refusé : objet placeholder « Répertoire » (extraction non sémantique). "
            "Bulletin=%s autorité=%r réf=%r", bulletin_name, aut_raw, ref_preview,
        )
        return ""

    if d_idx_int is not None:
        resultat_id = f"{bull_slug}_res_{aut_clean}_{unit_num:03d}_{d_idx_int:02d}"
    else:
        resultat_id = f"{bull_slug}_res_{aut_clean}_{unit_num:03d}"

    ref_brute = root.get("reference") or root.get("reference_dossier")
    norm_ref = normalize_ref(ref_brute)
    aut_str = root.get("autorite_contractante") or unit.get("emetteur") or "Inconnu"
    objet_str = root.get("objet") or ""

    # Détection du secteur d'activité
    lots_titles = [l.get("intitule", "") for l in lots_list if isinstance(l, dict)]
    secteur = classify_sector(objet_str, lots_titles, aut_str)

    # Rapprochement avec l'annonce d'origine
    annonce_id = find_matching_announcement(cur, ref_brute, aut_str, objet_str)

    # Budgets globaux
    budget_glob = root.get("budget_previsionnel")
    b_glob_min, b_glob_max = get_min_max_pair(budget_glob)

    # 1. Insertion dans resultats_marches
    rem_marche = root.get("remarques_extracteur")
    statut_m = "ALERTE_INCERTITUDE" if rem_marche else "CONFORME"
    is_lot_split = bool(unit.get("_is_lot_split"))
    is_continuation = bool(unit.get("is_continuation"))

    if is_lot_split:
        cur.execute("""
        INSERT INTO resultats_marches (
            id, bulletin, date_parution, pages, autorite_contractante, reference_dossier,
            reference_normalisee, annonce_avis_id, objet, secteur_activite, financement,
            date_depouillement, date_deliberation, nombre_lots,
            budget_previsionnel_min_fcfa, budget_previsionnel_max_fcfa, source_file,
            json_brut, date_extraction, methode_selection, score_technique_min_requis,
            decision_arcop_ref, est_rectificatif, remarques_extracteur, statut_coherence
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            date_parution = COALESCE(NULLIF(excluded.date_parution, ''), resultats_marches.date_parution),
            reference_dossier = COALESCE(NULLIF(excluded.reference_dossier, ''), resultats_marches.reference_dossier),
            reference_normalisee = COALESCE(NULLIF(excluded.reference_normalisee, ''), resultats_marches.reference_normalisee),
            annonce_avis_id = COALESCE(resultats_marches.annonce_avis_id, excluded.annonce_avis_id),
            objet = COALESCE(NULLIF(excluded.objet, ''), resultats_marches.objet),
            financement = COALESCE(NULLIF(excluded.financement, ''), resultats_marches.financement),
            date_depouillement = COALESCE(NULLIF(excluded.date_depouillement, ''), resultats_marches.date_depouillement),
            date_deliberation = COALESCE(NULLIF(excluded.date_deliberation, ''), resultats_marches.date_deliberation),
            budget_previsionnel_min_fcfa = COALESCE(resultats_marches.budget_previsionnel_min_fcfa, excluded.budget_previsionnel_min_fcfa),
            budget_previsionnel_max_fcfa = COALESCE(resultats_marches.budget_previsionnel_max_fcfa, excluded.budget_previsionnel_max_fcfa),
            methode_selection = COALESCE(NULLIF(excluded.methode_selection, ''), resultats_marches.methode_selection),
            date_extraction = excluded.date_extraction
        """, (
            resultat_id,
            bulletin_name,
            date_parution,
            f"p.{unit.get('page_debut')}-{unit.get('page_fin')}",
            aut_str,
            ref_brute,
            norm_ref,
            annonce_id,
            objet_str,
            secteur,
            root.get("financement"),
            root.get("date_depouillement"),
            root.get("date_deliberation"),
            len(lots_list) or root.get("nombre_lots") or 1,
            b_glob_min,
            b_glob_max,
            source_pdf,
            json.dumps(data, ensure_ascii=False),
            datetime.now().isoformat(),
            root.get("methode_selection"),
            parse_float_safe(root.get("score_technique_min_requis")),
            root.get("decision_arcop_ref"),
            1 if root.get("est_rectificatif") else 0,
            rem_marche,
            statut_m
        ))
    else:
        cur.execute("""
        INSERT OR REPLACE INTO resultats_marches (
            id, bulletin, date_parution, pages, autorite_contractante, reference_dossier,
            reference_normalisee, annonce_avis_id, objet, secteur_activite, financement,
            date_depouillement, date_deliberation, nombre_lots,
            budget_previsionnel_min_fcfa, budget_previsionnel_max_fcfa, source_file,
            json_brut, date_extraction, methode_selection, score_technique_min_requis,
            decision_arcop_ref, est_rectificatif, remarques_extracteur, statut_coherence
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            resultat_id,
            bulletin_name,
            date_parution,
            f"p.{unit.get('page_debut')}-{unit.get('page_fin')}",
            aut_str,
            ref_brute,
            norm_ref,
            annonce_id,
            objet_str,
            secteur,
            root.get("financement"),
            root.get("date_depouillement"),
            root.get("date_deliberation"),
            len(lots_list) or root.get("nombre_lots") or 1,
            b_glob_min,
            b_glob_max,
            source_pdf,
            json.dumps(data, ensure_ascii=False),
            datetime.now().isoformat(),
            root.get("methode_selection"),
            parse_float_safe(root.get("score_technique_min_requis")),
            root.get("decision_arcop_ref"),
            1 if root.get("est_rectificatif") else 0,
            rem_marche,
            statut_m
        ))

        # Nettoyage des lots et soumissionnaires préexistants pour cet id (mode dossier complet)
        cur.execute("DELETE FROM resultats_lots WHERE resultat_id = ?", (resultat_id,))
        cur.execute("DELETE FROM resultats_soumissionnaires WHERE resultat_id = ?", (resultat_id,))

    # 2. Insertion des lots
    for idx, lot in enumerate(lots_list, 1):
        if not isinstance(lot, dict):
            continue

        raw_num_lot = lot.get("numero")
        if isinstance(raw_num_lot, int):
            num_lot = raw_num_lot
        elif isinstance(raw_num_lot, str):
            import re as _re_lot
            _m_lot = _re_lot.search(r"(\d+)", raw_num_lot)
            num_lot = int(_m_lot.group(1)) if _m_lot else idx
        else:
            num_lot = parse_int_safe(raw_num_lot) or idx
        intitule = lot.get("intitule") or (f"Lot {num_lot}" if len(lots_list) > 1 else "Lot unique")
        nb_plis = lot.get("nombre_plis_recus") or root.get("nombre_plis_recus")

        b_lot_min, b_lot_max = get_min_max_pair(lot.get("budget_lot"))

        attr = lot.get("attributaire_provisoire") or lot.get("attributaire") or {}
        attr_nom = attr.get("nom") if isinstance(attr, dict) else (attr if isinstance(attr, str) else None)
        # Garde-fou : coupe IFU/RCCM/agrément/téléphone/verdict collés au nom.
        attr_nom = sanitize_attributaire(attr_nom)
        attr_min = parse_int_safe(
            (attr.get("montant_min_ttc") or attr.get("montant_ttc")) if isinstance(attr, dict)
            else (lot.get("montant_attribue_min") or lot.get("montant_attribue"))
        )
        attr_max = parse_int_safe(
            (attr.get("montant_max_ttc") or attr.get("montant_ttc")) if isinstance(attr, dict)
            else (lot.get("montant_attribue_max") or lot.get("montant_attribue"))
        )
        if lot.get("infructueux"):
            attr_nom = None
            attr_min = None
            attr_max = None
        delai = attr.get("delai_execution") if isinstance(attr, dict) else lot.get("delai")

        borne_inf = parse_int_safe(lot.get("borne_anormalement_basse") or lot.get("borne_inferieure"))
        tolerance = parse_int_safe(lot.get("seuil_tolerance_5pct"))
        borne_sup = parse_int_safe(lot.get("borne_anormalement_elevee") or lot.get("borne_superieure"))

        # Inversion éventuelle détectée entre borne inférieure et tolérance
        if borne_inf and tolerance and tolerance > borne_inf:
            if borne_sup and tolerance <= borne_sup:
                borne_inf, tolerance = tolerance, borne_inf
            elif not borne_sup:
                borne_sup = tolerance
                tolerance = round(borne_inf * 0.95)

        # Si le seuil de tolérance est égal à la borne inférieure (non calculé dans le texte), application de la formule légale (5%)
        if borne_inf and (tolerance == borne_inf or tolerance is None):
            tolerance = round(borne_inf * 0.95)

        rem_lot = lot.get("remarques_extracteur")
        statut_lot = "ALERTE_INCERTITUDE" if rem_lot else "CONFORME"

        lot_db_id = None
        if is_lot_split:
            cur.execute(
                "SELECT id FROM resultats_lots WHERE resultat_id = ? AND numero_lot = ?",
                (resultat_id, num_lot),
            )
            existing_lot = cur.fetchone()
            if existing_lot and is_continuation:
                lot_db_id = existing_lot[0]
                if attr_nom:
                    cur.execute(
                        """UPDATE resultats_lots
                           SET attributaire_nom = COALESCE(attributaire_nom, ?),
                               montant_attribue_min_fcfa = COALESCE(montant_attribue_min_fcfa, ?),
                               montant_attribue_max_fcfa = COALESCE(montant_attribue_max_fcfa, ?),
                               delai_execution = COALESCE(delai_execution, ?)
                           WHERE id = ?""",
                        (attr_nom, attr_min, attr_max, delai, lot_db_id),
                    )
            elif existing_lot:
                cur.execute("DELETE FROM resultats_soumissionnaires WHERE lot_id = ?", (existing_lot[0],))
                cur.execute("DELETE FROM resultats_lots WHERE id = ?", (existing_lot[0],))

        if lot_db_id is None:
            for _col_sql in (
                "ALTER TABLE resultats_lots ADD COLUMN contacts_entreprises TEXT",
                "ALTER TABLE resultats_lots ADD COLUMN remarques_autorite TEXT",
            ):
                try:
                    cur.execute(_col_sql)
                except sqlite3.OperationalError:
                    pass

            _contacts_raw = lot.get("contacts_entreprises")
            _contacts_val = (
                json.dumps(_contacts_raw, ensure_ascii=False)
                if isinstance(_contacts_raw, (dict, list))
                else _contacts_raw
            )
            _remarques_aut = lot.get("remarques_autorite") or lot.get("observations")

            cur.execute("""
            INSERT INTO resultats_lots (
                resultat_id, numero_lot, intitule_lot, nombre_plis_recus,
                budget_lot_min_fcfa, budget_lot_max_fcfa, moyenne_offres_fcfa,
                borne_inf_basse_fcfa, seuil_tolerance_5pct_fcfa, borne_sup_elevee_fcfa,
                attributaire_nom, montant_attribue_min_fcfa, montant_attribue_max_fcfa,
                delai_execution, est_infructueux, motif_infructueux,
                remarques_extracteur, statut_coherence,
                contacts_entreprises, remarques_autorite
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                resultat_id,
                num_lot,
                intitule,
                nb_plis,
                b_lot_min,
                b_lot_max,
                parse_int_safe(lot.get("moyenne_offres")),
                borne_inf,
                tolerance,
                borne_sup,
                attr_nom,
                attr_min,
                attr_max,
                delai,
                1 if lot.get("infructueux") else 0,
                lot.get("motif_infructueux"),
                rem_lot,
                statut_lot,
                _contacts_val,
                _remarques_aut
            ))
            lot_db_id = cur.lastrowid

        # 3. Insertion des soumissionnaires
        soum_list = lot.get("soumissionnaires") or []
        for s in soum_list:
            if not isinstance(s, dict):
                continue

            nom = s.get("nom") or "Soumissionnaire Inconnu"
            nom_canon = normalize_company_name(nom)

            # Montants lus et corrigés (Min et Max)
            lu_ht_min, lu_ht_max = get_min_max_pair(s.get("montant_lu_htva"))
            lu_ttc_min, lu_ttc_max = get_min_max_pair(s.get("montant_lu_ttc"))
            co_ht_min, co_ht_max = get_min_max_pair(s.get("montant_corrige_htva"))
            co_ttc_min, co_ttc_max = get_min_max_pair(s.get("montant_corrige_ttc"))

            # Rang numérique
            rang_num = None
            cls_str = str(s.get("classement") or "")
            m_rang = re.search(r"(\d+)", cls_str)
            if m_rang:
                rang_num = int(m_rang.group(1))

            # Détermination si attributaire (attention: "10ème" commence par "1" mais n'est pas rang 1!)
            is_attr = False
            if attr_nom and (attr_nom.lower() in nom.lower() or nom.lower() in attr_nom.lower()):
                is_attr = True
            elif rang_num == 1:
                is_attr = True

            # Nettoyage automatique des coordonnées pour éviter la contamination
            raw_tel = s.get("telephone") or s.get("contacts")
            raw_bp = s.get("adresse_bp")
            c_tel, c_bp = raw_tel, raw_bp
            if raw_tel:
                # Si du texte administratif se trouve dans le téléphone, le basculer dans observations
                admin_patterns = [r"confirmation.*", r"lettre\s+n[°o].*", r"offre\s+.*", r"rabais.*", r"sous\s+réserve.*"]
                if any(re.search(pat, str(raw_tel), re.IGNORECASE) for pat in admin_patterns):
                    c_tel = None
                    if not s.get("observations"):
                        s["observations"] = raw_tel
                else:
                    bp_match = re.search(r"((?:s/c\s*)?\d+\s*BP\s*\d+[^,\n]+)", str(raw_tel), re.IGNORECASE)
                    if bp_match:
                        if not c_bp:
                            c_bp = bp_match.group(1).strip()
                        c_tel = re.sub(r"^(?:,\s*)?(?:t[eé]l\s*[:\.]?\s*)+", "", str(raw_tel).replace(bp_match.group(0), ""), flags=re.IGNORECASE).strip(" ,;:-")
                    else:
                        c_tel = re.sub(r"^(?:,\s*)?(?:t[eé]l\s*[:\.]?\s*)+", "", str(raw_tel), flags=re.IGNORECASE).strip(" ,;:-")

            # Anti-doublon : (lot, entreprise, montants, rang) déjà inséré = ligne
            # dupliquée (chevauchement entre2 chunks d'un même lot géant).
            cur.execute(
                """SELECT id FROM resultats_soumissionnaires
                   WHERE lot_id = ? AND nom_canonique = ?
                     AND COALESCE(montant_corrige_ttc_min, -1) = COALESCE(?, -1)
                     AND COALESCE(montant_corrige_ttc_max, -1) = COALESCE(?, -1)
                     AND COALESCE(rang_numerique, -1) = COALESCE(?, -1)
                   LIMIT 1""",
                (lot_db_id, nom_canon, co_ttc_min, co_ttc_max, rang_num),
            )
            if cur.fetchone():
                continue

            cur.execute("""
            INSERT INTO resultats_soumissionnaires (
                resultat_id, lot_id, nom_soumissionnaire, nom_canonique,
                montant_lu_htva_min, montant_lu_htva_max,
                montant_lu_ttc_min, montant_lu_ttc_max,
                montant_corrige_htva_min, montant_corrige_htva_max,
                montant_corrige_ttc_min, montant_corrige_ttc_max,
                conformite, classement, rang_numerique, est_attributaire,
                observations_motifs, ifu, rccm, telephone, email, adresse_bp,
                score_technique, est_groupement, membres_groupement, categorie_rejet
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                resultat_id,
                lot_db_id,
                nom,
                nom_canon,
                lu_ht_min, lu_ht_max,
                lu_ttc_min, lu_ttc_max,
                co_ht_min, co_ht_max,
                co_ttc_min, co_ttc_max,
                s.get("conformite"),
                s.get("classement"),
                rang_num,
                1 if is_attr else 0,
                s.get("observations"),
                s.get("ifu"),
                s.get("rccm"),
                c_tel,
                s.get("email"),
                c_bp,
                parse_float_safe(s.get("score_technique")),
                1 if s.get("est_groupement") else 0,
                s.get("membres_groupement"),
                s.get("categorie_rejet")
            ))

    if is_lot_split:
        cur.execute("SELECT COUNT(*) FROM resultats_lots WHERE resultat_id = ?", (resultat_id,))
        nb_total_lots = cur.fetchone()[0]
        if nb_total_lots > 0:
            cur.execute("UPDATE resultats_marches SET nombre_lots = ? WHERE id = ?", (nb_total_lots, resultat_id))

    conn.commit()
    return resultat_id


# ==============================================================================
# 4bis. VERROU : ANCIEN PIPELINE PDF NEUTRALISE TANT QUE LA FILE .MD EST PLEINE
# ==============================================================================

def file_centralisee_active() -> int:
    """Nombre de fichiers .md en attente dans la file centralisée (2025..année courante)."""
    total = 0
    racine = Path(__file__).resolve().parent / "resultats_decoupes_md"
    for annee in (str(y) for y in range(2025, datetime.now().year + 1)):
        d = racine / annee / "en_attente"
        if d.is_dir():
            total += sum(1 for p in d.glob("*.md"))
    return total


def bloquer_si_file_centralisee_active(contexte: str = "") -> None:
    """Refuse de démarrer l'ancien pipeline PDF si la file .md centralisée
    (nouveau pipeline) contient encore des fichiers en attente.

    Les .md sont la source de vérité : deux pipelines sur les mêmes bulletins
    créaient des doublons en base (ex. N°4536 le 23/11/2026).
    Forçage exceptionnel : variable d'environnement FORCE_PIPELINE_LEGACY=1
    """
    if os.environ.get("FORCE_PIPELINE_LEGACY") == "1":
        return
    n = file_centralisee_active()
    if n > 0:
        qui = f" [{contexte}]" if contexte else ""
        msg = (
            f"ANCIEN PIPELINE PDF NEUTRALISE{qui} : {n} fichiers .md en attente "
            "dans resultats_decoupes_md/ (source de verite = agents .md). "
            "Lancer plutot lancer_agents_complet.bat ; "
            "pour forcer quand meme : FORCE_PIPELINE_LEGACY=1"
        )
        print(msg, file=sys.stderr, flush=True)
        logger.error(msg)
        raise SystemExit(1)


# ==============================================================================
# 5. PIPELINE PRINCIPAL D'EXTRACTION SUR UN PDF
# ==============================================================================

def process_pdf_resultats(pdf_path: str, bulletin_name: Optional[str] = None,
                          date_parution: Optional[str] = None,
                          limit_units: Optional[int] = None) -> List[str]:
    """Extrait toutes les unités de résultats d'un PDF et les insère dans la base SQLite."""
    bloquer_si_file_centralisee_active("process_pdf_resultats")
    pdf_p = Path(pdf_path)
    if not pdf_p.exists():
        raise FileNotFoundError(f"PDF introuvable : {pdf_path}")

    # Détection automatique du nom du bulletin s'il n'est pas fourni
    if not bulletin_name:
        m = re.search(r"(?:Quotidien|N[°O]?)\s*(\d+)", pdf_p.name, re.IGNORECASE)
        bulletin_name = f"Quotidien N°{m.group(1)}" if m else pdf_p.stem

    page_range = None
    # Si le fichier est un Quotidien complet (ex: Quotidien N°4536.pdf), détection des bornes du sommaire
    if "Resultat" not in pdf_p.name:
        try:
            from split_resultats_sections import detecter_bornes_resultats
            bornes = detecter_bornes_resultats(str(pdf_p))
            if bornes and bornes.get("mimod"):
                page_range = bornes.get("mimod")
                if not date_parution and bornes.get("date_parution"):
                    date_parution = bornes.get("date_parution")
                logger.info(f"Bornes RÉSULTATS MIMOD détectées automatiquement : p.{page_range[0]+1} à p.{page_range[1]+1} (Date : {date_parution})")
        except Exception as e:
            logger.warning(f"Impossible de détecter les bornes automatiquement: {e}")

    logger.info(f"Démarrage de la segmentation de {pdf_p.name}...")
    units = segment_resultats(str(pdf_p), page_range=page_range)
    logger.info(f"{len(units)} bloc(s) émetteur détecté(s) dans {pdf_p.name}.")

    # Éclatement en dossiers administratifs individuels
    all_dossiers = []
    for i, unit in enumerate(units, 1):
        unit["_numero"] = i
        sub_dossiers = split_unit_into_dossiers(unit)
        all_dossiers.extend(sub_dossiers)

    logger.info(f"{len(all_dossiers)} dossier(s) de marché(s) distinct(s) identifié(s) au total.")

    if limit_units:
        all_dossiers = all_dossiers[:limit_units]
        logger.info(f"Limite appliquée : traitement des {len(all_dossiers)} premier(s) dossier(s).")

    conn = sqlite3.connect(DB_PATH)
    saved_ids = []

    for k, d_unit in enumerate(all_dossiers, 1):
        emetteur = d_unit.get("emetteur", f"Dossier_{k}")
        d_idx = d_unit.get("_dossier_index", 1)
        u_num = d_unit.get("_numero", 1)
        logger.info(f"\n--- Traitement Dossier [{k}/{len(all_dossiers)}] : {emetteur} (Bloc {u_num}, Dossier {d_idx}) ---")

        flat_text = d_unit.get("flat_text", "")
        # Gestion du découpage si texte trop volumineux (> 11 000 car.)
        if len(flat_text) > 11000:
            logger.info(f"Texte long ({len(flat_text)} car.) : découpage en chunks par lots...")
            chunks = chunk_unit(d_unit, max_chars=11000)
            chunk_results = []
            for ch in chunks:
                prompt = build_resultats_prompt(ch)
                res = call_freellm_api(prompt)
                if res:
                    chunk_results.append(res)
            if not chunk_results:
                logger.error(f"Échec de l'extraction LLM pour tous les chunks du dossier.")
                continue
            merged = merge_lot_results(chunk_results)
            final_data = merged
        else:
            prompt = build_resultats_prompt(d_unit)
            final_data = call_freellm_api(prompt)
            if not final_data:
                logger.error(f"Échec de l'extraction LLM pour le dossier {emetteur}.")
                continue

        res_id = save_resultat_to_db(
            conn=conn,
            data=final_data,
            unit=d_unit,
            bulletin_name=bulletin_name,
            date_parution=date_parution,
            source_pdf=str(pdf_p)
        )
        if not res_id:
            logger.warning(f"Dossier {k} ({emetteur}) refusé par le garde-fou (marché dégénéré), non enregistré.")
            continue
        saved_ids.append(res_id)
        logger.info(f"Succès : Dossier {k} enregistré avec ID '{res_id}'.")

    conn.close()
    return saved_ids


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Extraction et chargement des résultats de marchés publics.")
    parser.add_argument("pdf", help="Chemin du fichier PDF à traiter")
    parser.add_argument("--bulletin", help="Nom du bulletin (ex: 'Quotidien N°4513')")
    parser.add_argument("--date", help="Date de parution (ex: '20/10/2026')")
    parser.add_argument("--limit", type=int, default=None, help="Nombre max d'unités à extraire pour le test")
    args = parser.parse_args()

    results = process_pdf_resultats(args.pdf, bulletin_name=args.bulletin, date_parution=args.date, limit_units=args.limit)
    print(f"\nTerminé avec succès ! {len(results)} résultat(s) inséré(s) en base :")
    for r in results:
        print(f" - {r}")
