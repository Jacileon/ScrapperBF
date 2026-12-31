#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
recuperer_nouveaux_pdf_quotidien.py
===================================
Script d'automatisation quotidienne pour la veille des Marchés Publics du Burkina Faso.

Rôles :
1. Interroge l'API officielle SECOP (Ministère des Finances du Burkina Faso).
2. Détecte automatiquement les nouveaux Quotidiens publiés non encore téléchargés.
3. Télécharge résolument les PDF originaux et les archive dans :
   - telechargements_pdf/
   - telechargements_pdf_classes/YYYY/MM/Semaine_WW/
4. Déclenche automatiquement le pipeline de traitement complet :
   - Extraction des Avis d'appels d'offres (annonces_avis).
   - Extraction des Résultats et Soumissionnaires (resultats_marches, resultats_lots, resultats_soumissionnaires).
   - Consolidation du référentiel Entreprises (unifier_entreprises_complet.py).
   - Régénération des exports frontend (calendrier des bulletins, data_resultats.js, data.js).
   - Pousse des alertes automatiques aux utilisateurs abonnés (backend/jobs.py).

Modes d'utilisation :
- Exécution unique (idéale pour Planificateur de tâches Windows ou Cron) :
    python recuperer_nouveaux_pdf_quotidien.py

- Exécution en veille permanente (vérification toutes les heures) :
    python recuperer_nouveaux_pdf_quotidien.py --loop --intervalle 3600

- Exécution chaque jour à heure fixe (ex: tous les matins à 07h30) :
    python recuperer_nouveaux_pdf_quotidien.py --loop --heure 07:30

- Téléchargement seul (sans extraction) :
    python recuperer_nouveaux_pdf_quotidien.py --download-only
"""

import argparse
import datetime
import json
import logging
import os
import re
import shutil
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Configuration du répertoire racine
BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

# Répertoires de travail
DOWNLOAD_DIR = BASE_DIR / "telechargements_pdf"
CLASSES_DIR = BASE_DIR / "telechargements_pdf_classes"
LOGS_DIR = BASE_DIR / "logs"
LOGS_DIR.mkdir(parents=True, exist_ok=True)
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
CLASSES_DIR.mkdir(parents=True, exist_ok=True)

# Configuration Logging (Console + Fichier rotatif journalier)
log_file = LOGS_DIR / f"veille_quotidienne_{datetime.date.today().strftime('%Y%m')}.log"
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(str(log_file), encoding="utf-8", mode="a"),
    ],
)
logger = logging.getLogger("VeilleQuotidienne")

SECOP_API_URL = "https://secop-gateway.finances.bf/api/revue/publications/quotidiens?page=0&size={size}&service=revue-ms"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
}


def get_ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


# ---------------------------------------------------------------------------
# Stockage Cloudflare R2 (PDF + MD classés). Totalement optionnel et NON
# bloquant : si R2 n'est pas configuré (clés absentes) ou si boto3 manque,
# toutes ces fonctions sont des no-op et le pipeline continue en local.
# Il suffit de renseigner R2_ACCOUNT_ID / R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY
# dans l'environnement pour activer l'upload automatique — rien d'autre à changer.
# ---------------------------------------------------------------------------
def _r2():
    try:
        from backend import r2_storage as _r2mod
        return _r2mod if _r2mod.available() else None
    except Exception as e:  # noqa: BLE001
        logger.debug("R2 indisponible (%s).", e)
        return None


def _r2_upload_pdf(raw_path: Path, classified_path: Path, num: str) -> bool:
    """Téléverse le PDF d'un bulletin dans R2 : clé plate (servie en prod) +
    clé classée (archive miroir de l'arborescence locale). Retourne True si la
    clé plate est bien téléversée (ou si R2 est désactivé)."""
    r2 = _r2()
    if r2 is None:
        return True
    try:
        flat_ok = r2.upload_file(raw_path, raw_path.name)
        ckey = r2.classified_key(classified_path, CLASSES_DIR)
        class_ok = r2.upload_file(classified_path, ckey) if ckey else False
        if not flat_ok:
            logger.error("R2: ÉCHEC upload clé plate PDF Quotidien N°%s (%s) !", num, raw_path.name)
        else:
            logger.info("R2: PDF Quotidien N°%s -> plate=OK, classée=%s",
                        num, "OK" if class_ok else "KO")
        return bool(flat_ok)
    except Exception as e:  # noqa: BLE001
        logger.error("R2: upload PDF en erreur pour N°%s (%s).", num, e)
        return False


def _r2_upload_md(num: str, pdf_path: Path, dt: datetime.date) -> None:
    """Téléverse les .md « page source » des avis du bulletin dans R2, sous un
    préfixe classé miroir de la semaine ISO. No-op si R2 off ou dossier absent.

    Avis MD (sans --out) : telechargements_pdf/03_avis_decoupes/<stem>/*.md
    Clé R2 : <AAAA>/<MM>/Semaine_SS/md_avis/<stem>/<fichier>.md
    """
    r2 = _r2()
    if r2 is None:
        return
    md_dir = pdf_path.parent / "03_avis_decoupes" / pdf_path.stem
    if not md_dir.is_dir():
        logger.debug("R2: pas de dossier MD avis pour N°%s (%s).", num, md_dir)
        return
    isocal = dt.isocalendar()
    prefix = f"{dt.year}/{dt.month:02d}/Semaine_{isocal[1]:02d}/md_avis/{pdf_path.stem}"
    try:
        n = 0
        for p in sorted(md_dir.rglob("*")):
            if p.is_file():
                rel = p.relative_to(md_dir).as_posix()
                if r2.upload_file(p, f"{prefix}/{rel}"):
                    n += 1
        logger.info("R2: %d fichier(s) MD avis du bulletin N°%s téléversé(s).", n, num)
    except Exception as e:  # noqa: BLE001
        logger.warning("R2: upload MD ignoré (%s).", e)


def interrogater_secop(taille_page: int = 15) -> List[Dict]:
    """Interroge l'API SECOP pour obtenir la liste des dernières parutions."""
    url = SECOP_API_URL.format(size=taille_page)
    ctx = get_ssl_context()
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=25) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            items = data.get("content", [])
            logger.info("API SECOP : %d publication(s) reçue(s).", len(items))
            return items
    except Exception as e:
        logger.error("Erreur de connexion à l'API SECOP (%s) : %s", url, e)
        return []


def extraire_numero_bulletin(titre: Any) -> Optional[str]:
    """Extrait le numéro de quotidien depuis le titre (ex: 'Quotidien n° 4539 bis' -> '4539_bis')."""
    if not isinstance(titre, str) or not titre.strip():
        return None
    clean = titre.replace("\x00", " ")
    # 1. Motif explicite N° / n° / num + numéro (supporte bis/ter/quater et doubles 4565-4566)
    m = re.search(
        r"\b[Nn][°oº]\s*(\d{3,4}(?:[-_]\d{3,4}|\s*\(?(?:bis|ter|quater)\)?)?)(?!\d)",
        clean,
        re.IGNORECASE,
    )
    if m:
        val = re.sub(r"[\s()\-]+", "_", m.group(1)).strip("_").lower()
        return val if val != "0000" else None
    # 2. Numéro isolé à 4 chiffres qui n'est PAS une année 2020..2035
    for m2 in re.finditer(r"(?<!\d)(\d{4})(?!\d)", clean):
        cand = m2.group(1)
        if not (2020 <= int(cand) <= 2035):
            return cand
    return None


def telecharger_un_bulletin(item: Dict) -> List[Tuple[str, Path, Path, datetime.date]]:
    """
    Télécharge et classe tous les PDF d'une parution SECOP s'ils ne sont pas déjà présents.
    Retourne la liste des (numero, raw_path, classified_path, date_publication) téléchargés.
    """
    if not isinstance(item, dict):
        logger.warning("Item SECOP invalide (type %s) — ignoré.", type(item).__name__)
        return []
    pub_id = item.get("id")
    if pub_id is None or not re.fullmatch(r"\d+", str(pub_id).strip()):
        logger.warning("pub_id SECOP invalide (%r) — ignoré.", pub_id)
        return []
    pub_id = str(pub_id).strip()
    raw_titre = item.get("titre")
    titre = raw_titre.strip() if isinstance(raw_titre, str) else ""
    date_pub_str = item.get("datePublication")
    pdfs = item.get("pdfs")
    if not isinstance(pdfs, list) or not pdfs:
        logger.warning("Aucun fichier PDF rattaché à la parution : %s (ID: %s)", titre, pub_id)
        return []

    # Date de parution
    dt = None
    if isinstance(date_pub_str, str) and date_pub_str.strip():
        try:
            dt = datetime.datetime.fromisoformat(date_pub_str.split("T")[0]).date()
        except Exception as e:
            logger.warning("Date de publication SECOP invalide (%r) pour '%s' : %s", date_pub_str, titre, e)
    if not dt:
        dt = datetime.date.today()

    isocal = dt.isocalendar()
    dest_folder = CLASSES_DIR / str(dt.year) / f"{dt.month:02d}" / f"Semaine_{isocal[1]:02d}"
    dest_folder.mkdir(parents=True, exist_ok=True)

    resultats: List[Tuple[str, Path, Path, datetime.date]] = []
    ctx = get_ssl_context()
    _r2mod = _r2()
    base_num = extraire_numero_bulletin(titre)

    for pdf_info in pdfs:
        if not isinstance(pdf_info, dict):
            continue
        raw_rang = pdf_info.get("rang", 1)
        try:
            rang = int(raw_rang)
        except (TypeError, ValueError):
            logger.warning("Rang PDF invalide (%r) pour ID %s — ignoré.", raw_rang, pub_id)
            continue
        if rang < 1:
            logger.warning("Rang PDF hors borne (%d) pour ID %s — ignoré.", rang, pub_id)
            continue
        raw_nom = pdf_info.get("nom")
        pdf_nom = raw_nom.strip() if isinstance(raw_nom, str) else ""
        num = extraire_numero_bulletin(pdf_nom) or base_num
        if not num:
            logger.warning("Impossible d'extraire le numéro depuis '%s' / '%s'", pdf_nom, titre)
            continue
        if rang > 1 and num == base_num:
            num = f"{num}_part{rang}"

        nom_fichier = f"Quotidien N°{num}.pdf"
        raw_path = DOWNLOAD_DIR / nom_fichier
        classified_path = dest_folder / nom_fichier

        if raw_path.exists() and raw_path.stat().st_size > 50000:
            if not classified_path.exists():
                shutil.copy2(str(raw_path), str(classified_path))
            logger.debug("Quotidien N°%s déjà téléchargé (%s).", num, raw_path)
            continue

        if _r2mod is not None:
            r2_st = _r2mod.object_status(nom_fichier) if hasattr(_r2mod, "object_status") else (
                "exists" if _r2mod.object_exists(nom_fichier) else "missing"
            )
            if r2_st == "exists":
                logger.info("Quotidien N°%s déjà présent dans R2 — ignoré (dédup CI).", num)
                continue
            if r2_st == "error":
                logger.warning("R2: statut inconnu pour %s (erreur réseau/droits) — dédup ignorée par prudence.", nom_fichier)

        pdf_url = f"https://secop-gateway.finances.bf/api/revue/publications/quotidiens/{pub_id}/pdfs/{rang}?service=revue-ms"
        logger.info("Nouveau Quotidien détecté : %s (Numéro: %s, ID: %s, rang: %s)", pdf_nom or titre, num, pub_id, rang)
        logger.info("  Téléchargement en cours depuis %s...", pdf_url)

        req = urllib.request.Request(pdf_url, headers=HEADERS)
        downloaded = False
        for tentative in range(1, 4):
            try:
                with urllib.request.urlopen(req, context=ctx, timeout=120) as resp:
                    content = resp.read()
                    if len(content) < 10000:
                        logger.warning("Fichier reçu trop petit (%d octets), nouvel essai...", len(content))
                        time.sleep(3)
                        continue
                    if not content.startswith(b"%PDF-"):
                        logger.warning("Contenu reçu invalide (en-tête %r != %%PDF-), nouvel essai...", content[:16])
                        time.sleep(3)
                        continue
                    if b"%%EOF" not in content[-1024:]:
                        logger.warning("PDF reçu tronqué (%%EOF absent), nouvel essai...")
                        time.sleep(3)
                        continue

                    raw_path.write_bytes(content)
                    shutil.copy2(str(raw_path), str(classified_path))
                    taille_mo = round(len(content) / (1024 * 1024), 2)
                    logger.info(
                        "  [OK] Quotidien N°%s téléchargé avec succès (%s Mo) -> %s",
                        num,
                        taille_mo,
                        raw_path.name,
                    )
                    # L'upload R2 (clé de dédup CI) est effectué APRÈS le succès du traitement
                    # afin qu'un crash ne fasse jamais ignorer définitivement le bulletin.
                    resultats.append((num, raw_path, classified_path, dt))
                    downloaded = True
                    break
            except Exception as e:
                logger.warning("Tentative %d/3 échouée pour Quotidien N°%s : %s", tentative, num, e)
                time.sleep(4 * tentative)

        if not downloaded:
            logger.error("Échec définitif du téléchargement pour %s (rang %s) après 3 tentatives.", titre, rang)

    return resultats


def executer_script_pipeline(script_name: str, args: List[str] = None) -> bool:
    """Exécute un script Python du projet avec capture des logs."""
    script_path = BASE_DIR / script_name
    if not script_path.exists():
        logger.error("Script introuvable : %s", script_path)
        return False

    step_timeout = int(os.getenv("PIPELINE_STEP_TIMEOUT", "2400"))
    cmd = [sys.executable, str(script_path)] + (args or [])
    logger.info("Exécution du sous-processus : %s (timeout=%ds)", " ".join(cmd), step_timeout)
    try:
        res = subprocess.run(
            cmd,
            cwd=str(BASE_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=step_timeout,
        )
        if res.returncode == 0:
            logger.info("  [OK] %s terminé avec succès.", script_name)
            return True
        else:
            logger.warning("  [WARN] %s code sortie %d : %s", script_name, res.returncode, res.stdout[-400:])
            return False
    except subprocess.TimeoutExpired:
        logger.error("ERREUR CRITIQUE : %s a dépassé le timeout de %ds.", script_name, step_timeout)
        return False
    except Exception as e:
        logger.error("Erreur lors de l'exécution de %s : %s", script_name, e)
        return False


_JOURS_FR = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
_MOIS_FR = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet",
            "août", "septembre", "octobre", "novembre", "décembre"]


def _date_fr(dt: "datetime.date") -> str:
    """'Mardi 06 octobre 2026' — même style que les dates d'avis en base."""
    return f"{_JOURS_FR[dt.weekday()].capitalize()} {dt.day:02d} {_MOIS_FR[dt.month - 1]} {dt.year}"


def _bulletin_exact_variants(num: str) -> List[str]:
    """Variantes exactes du libellé de bulletin (empêche 4552 de matcher 4552_bis ou 45520)."""
    s = re.sub(r"[\s()]+", "_", str(num or "").strip()).strip("_")
    s = re.sub(r"^(?:quotidien_?)?n[°o]?_?", "", s, flags=re.IGNORECASE)
    s = re.sub(r"[^\dA-Za-z_]", "", s) or str(num).strip()
    variants = [
        f"Quotidien N°{s}",
        f"Quotidien N° {s}",
        f"Quotidien n°{s}",
        f"Quotidien n° {s}",
        s,
    ]
    m_bis = re.match(r"^(\d+)_(bis|ter|quater)$", s, re.IGNORECASE)
    if m_bis:
        base, suf = m_bis.group(1), m_bis.group(2).lower()
        variants.extend([
            f"Quotidien N°{base} ({suf})",
            f"Quotidien N°{base}({suf})",
            f"Quotidien N°{base} {suf}",
            f"Quotidien N° {base} ({suf})",
            f"Quotidien N° {base} {suf}",
        ])
    return list(dict.fromkeys(variants))


def _init_state_table(conn) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS pipeline_bulletins (
            bulletin TEXT PRIMARY KEY,
            stage TEXT NOT NULL,
            avis INT DEFAULT 0,
            resultats INT DEFAULT 0,
            error TEXT,
            attempts INT DEFAULT 0,
            updated_at TEXT
        )
        """
    )


def _record_bulletin_state(
    bulletin: str,
    stage: str,
    avis: Optional[int] = None,
    resultats: Optional[int] = None,
    error: Optional[str] = None,
    inc_attempt: bool = False,
) -> None:
    """Enregistre l'avancement d'un bulletin dans pipeline_bulletins (non bloquant)."""
    try:
        import sqlite3 as _sq
        db_path = BASE_DIR / "marches_publics_burkina.db"
        if not db_path.exists():
            return
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        conn = _sq.connect(db_path, timeout=10)
        try:
            _init_state_table(conn)
            cur_row = conn.execute(
                "SELECT avis, resultats, attempts FROM pipeline_bulletins WHERE bulletin = ?",
                (bulletin,),
            ).fetchone()
            prev_avis = cur_row[0] if cur_row else 0
            prev_res = cur_row[1] if cur_row else 0
            prev_att = cur_row[2] if cur_row else 0
            new_avis = avis if avis is not None else prev_avis
            new_res = resultats if resultats is not None else prev_res
            new_att = (prev_att + 1) if inc_attempt else prev_att
            conn.execute(
                """
                INSERT INTO pipeline_bulletins (bulletin, stage, avis, resultats, error, attempts, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(bulletin) DO UPDATE SET
                    stage=excluded.stage,
                    avis=excluded.avis,
                    resultats=excluded.resultats,
                    error=excluded.error,
                    attempts=excluded.attempts,
                    updated_at=excluded.updated_at
                """,
                (bulletin, stage, new_avis, new_res, error, new_att, now_iso),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception as e:
        logger.warning("pipeline_bulletins (%s -> %s) non mis à jour : %s", bulletin, stage, e)


def _get_pending_bulletins(max_attempts: int = 3) -> List[str]:
    """Retourne les bulletins non 'synced' ayant encore des tentatives disponibles."""
    try:
        import sqlite3 as _sq
        db_path = BASE_DIR / "marches_publics_burkina.db"
        if not db_path.exists():
            return []
        conn = _sq.connect(db_path, timeout=10)
        try:
            _init_state_table(conn)
            rows = conn.execute(
                "SELECT bulletin FROM pipeline_bulletins WHERE stage != 'synced' AND COALESCE(attempts, 0) < ? ORDER BY updated_at ASC",
                (max_attempts,),
            ).fetchall()
            return [r[0] for r in rows if r and r[0]]
        finally:
            conn.close()
    except Exception as e:
        logger.warning("Lecture pipeline_bulletins ignorée : %s", e)
        return []


def _redater_communiques_du_bulletin(num_key: str, dt: "datetime.date") -> None:
    """Force la date de parution des communiqués d'un bulletin à la date connue
    du bulletin (filet anti « lundi 04 Mars 2024 »). Non bloquant : toute erreur
    est seulement journalisée."""
    try:
        from backend.db import get_db
        date_fr = _date_fr(dt)
        date_iso = dt.strftime("%Y-%m-%d")
        conn = get_db()
        c = conn.cursor()
        cols = set()
        try:
            cols = {r[1] for r in c.execute("PRAGMA table_info(communiques)").fetchall()}
        except Exception as e:
            logger.warning("4b/5. PRAGMA table_info(communiques) échoué : %s", e)
            cols = set()
        bvars = _bulletin_exact_variants(num_key)
        marks = ",".join("?" for _ in bvars)
        c.execute(f"UPDATE communiques SET date_parution=? WHERE numero_bulletin IN ({marks})",
                  (date_fr, *bvars))
        if "date_parution_iso" in cols:
            c.execute(f"UPDATE communiques SET date_parution_iso=? WHERE numero_bulletin IN ({marks})",
                      (date_iso, *bvars))
        try:
            conn.commit()
        except Exception as e:
            logger.warning("4b/5. Commit re-datation communiqués échoué : %s", e)
        try:
            conn.close()
        except Exception as e:
            logger.debug("4b/5. Fermeture connexion communiqués : %s", e)
        logger.info("4b/5. Dates des communiqués du bulletin %s fixées à « %s ».",
                    num_key, date_fr)
    except Exception as e:  # noqa: BLE001 — filet non bloquant
        logger.warning("4b/5. Re-datation des communiqués ignorée (%s).", e)


def traiter_nouveau_bulletin(num: str, pdf_path: Path, dt: datetime.date) -> bool:
    """Découpe et ingère automatiquement les Avis, Résultats et Communiqués d'un nouveau bulletin.
    Retourne True si toutes les étapes critiques ont réussi, False sinon."""
    logger.info("=== Traitement automatique du Quotidien N°%s (%s) ===", num, dt)
    annee_str = str(dt.year)
    date_iso = dt.strftime("%Y-%m-%d")
    num_key = re.sub(r"[^\dA-Za-z_]", "", str(num).replace(" ", "_")).strip("_") or str(num)
    num_digits = re.sub(r"[^\d]", "", num_key) or num_key
    erreurs_critiques: List[str] = []
    avis_count = 0
    res_count = 0
    _record_bulletin_state(num_key, "downloaded", inc_attempt=True)

    # 1. Découpage des Avis d'appels d'offres
    logger.info("1/5. Découpage des Avis...")
    if not executer_script_pipeline(
        "segment_and_crop_avis.py",
        ["--pdf", str(pdf_path)],
    ):
        erreurs_critiques.append("segment_and_crop_avis.py")

    # 1b. Archivage R2 des .md « page source » des avis (no-op si R2 off).
    _r2_upload_md(num, pdf_path, dt)

    # 2. Découpage unitaire des Résultats
    logger.info("2/5. Découpage unitaire des Résultats...")
    if not executer_script_pipeline(
        "resultats_md_splitter.py",
        ["--pdf", str(pdf_path), "--annee", annee_str],
    ):
        erreurs_critiques.append("resultats_md_splitter.py")

    # 3. Ingestion initiale (squelette + texte_integral des avis ; aucune extraction métier regex).
    logger.info("3/5. Ingestion squelette des avis...")
    if not executer_script_pipeline(
        "ingest_bulletin.py",
        ["--bulletin", num_key, "--date-iso", date_iso, "--year", annee_str],
    ):
        erreurs_critiques.append("ingest_bulletin.py")
    # NOTE : enrich_avis_from_md.py (regex) est définitivement supprimé du pipeline.
    # Toute l'extraction métier (avis, lots, résultats, soumissionnaires, communiqués)
    # est assurée cognitivement par l'API LLM à l'étape 4c (llm_extract_bulletin.py).

    # 3c. Critères d'éligibilité par LLM (no-op tant que CRITERES_LLM_API_KEY
    # et EXTRACT_LLM_API_KEY ne sont pas renseignées).
    try:
        from extract_criteres_llm import extract_for_bulletin as _extract_crit
        logger.info("3c/5. Extraction des critères d'éligibilité (LLM)...")
        _extract_crit(num_key)
    except Exception as e:  # noqa: BLE001 — filet non bloquant
        logger.warning("3c/5. Extraction critères LLM ignorée (%s).", e)

    # 4. Extraction et structuration des Communiqués
    logger.info("4/5. Extraction et structuration des Communiqués...")
    if not executer_script_pipeline("agent_extracteur_communiques.py", ["--bulletin", num_key]):
        logger.warning("4/5. agent_extracteur_communiques.py a retourné un code d'erreur pour N°%s.", num_key)
    if not executer_script_pipeline("agent_structureur_communiques.py", ["--only-brut"]):
        logger.warning("4/5. agent_structureur_communiques.py a retourné un code d'erreur pour N°%s.", num_key)

    # 4b. Filet de sécurité « ceinture + bretelles » sur les dates de communiqués.
    _redater_communiques_du_bulletin(num_key, dt)

    # 4c. Extraction cognitive via API LLM compatible OpenAI (no-op si clé absente).
    try:
        from llm_extract_bulletin import extract_bulletin as _extract_llm
        logger.info("4c/5. Extraction cognitive API (avis, résultats, communiqués)...")
        llm_report = _extract_llm(num_key)
        avis_count = int(llm_report.get("avis_updated") or 0) + int(llm_report.get("avis_skipped") or 0)
        res_count = int(llm_report.get("resultats_updated") or 0) + int(llm_report.get("resultats_skipped") or 0)
        anomalies = llm_report.get("anomalies") or []
        if anomalies:
            logger.warning("4c/5. %d anomalie(s) détectée(s) lors de l'extraction LLM N°%s.", len(anomalies), num_key)
            _notifier_admins_anomalies_llm(num_key, anomalies)
        if not llm_report.get("skipped_no_llm") and avis_count == 0 and res_count == 0 and anomalies:
            msg_fail = f"0 avis/résultat extrait avec {len(anomalies)} anomalie(s) (quota 402/429 ou panne LLM)"
            logger.error("4c/5. FAUX SUCCÈS BLOQUÉ N°%s : %s", num_key, msg_fail)
            erreurs_critiques.append(f"llm_extract_bulletin({msg_fail})")
        else:
            _record_bulletin_state(num_key, "extracted", avis=avis_count, resultats=res_count)
    except Exception as e:  # noqa: BLE001
        logger.error("4c/5. Échec extraction cognitive API : %s", e)
        erreurs_critiques.append(f"llm_extract_bulletin({e})")

    # 5. Rapprochement résultats <-> avis
    logger.info("5/5. Rapprochement automatique résultats <-> avis...")
    if not executer_script_pipeline("link_avis_resultats.py"):
        logger.warning("5/5. link_avis_resultats.py a retourné un code d'erreur.")

    # 6. Synchronisation ciblée vers Supabase (prod). No-op tant que PG_DSN
    # n'est pas renseignée. Ne pousse QUE les tables de contenu de ce bulletin.
    try:
        from sync_bulletin_to_supabase import sync_bulletin as _sync_sb
        logger.info("6/6. Synchronisation du bulletin vers Supabase (prod)...")
        sync_res = _sync_sb(num_key)
        if isinstance(sync_res, int) and sync_res < 0:
            logger.error("6/6. Échec Sync Supabase (code %d) pour N°%s.", sync_res, num_key)
            erreurs_critiques.append(f"sync_bulletin_to_supabase(code={sync_res})")
    except Exception as e:  # noqa: BLE001
        logger.error("6/6. Échec Sync Supabase : %s", e)
        erreurs_critiques.append(f"sync_bulletin_to_supabase({e})")

    if erreurs_critiques:
        err_msg = ", ".join(erreurs_critiques)
        _record_bulletin_state(num_key, "failed", avis=avis_count, resultats=res_count, error=err_msg)
        logger.error("=== Traitement Quotidien N°%s EN ÉCHEC (%s) ===", num, err_msg)
        return False
    _record_bulletin_state(num_key, "synced", avis=avis_count, resultats=res_count, error=None)
    logger.info("=== Fin du traitement pour Quotidien N°%s ===", num)
    return True


def synchroniser_plateforme() -> None:
    """Met à jour le référentiel entreprises, le calendrier et les caches frontend."""
    logger.info("Synchronisation globale de la plateforme...")

    # 1. Unification des entreprises
    logger.info("1. Harmonisation des attributaires et entreprises master...")
    executer_script_pipeline("unifier_entreprises_complet.py")

    # 2. Indexation du calendrier et des PDFs
    logger.info("2. Régénération du calendrier interactif des bulletins...")
    executer_script_pipeline("scripts/build_bulletins_index.py")

    # 3. Export des résultats
    logger.info("3. Export des résultats pour le front-end...")
    executer_script_pipeline("export_resultats_to_front.py")

    # 4. Export du tableau de bord global
    logger.info("4. Export du dataset global des marchés...")
    executer_script_pipeline("export_db_to_front.py")

    # 5. Déclenchement des alertes automatiques abonnés
    try:
        from backend.jobs import envoyer_alertes_du_jour
        logger.info("5. Envoi des alertes email/WhatsApp du jour aux abonnés...")
        envoyer_alertes_du_jour()
    except Exception as e:
        logger.warning("Avis d'alerte abonnés non déclenché : %s", e)

    # 6. Publication des exports front-end vers R2 (no-op si R2 off)
    publier_front()

    logger.info("Plateforme synchronisée à 100%.")


def _notifier_admins_anomalies_llm(num_digits: str, anomalies: list) -> None:
    """Insère une notification admin dans `notifications` si l'extraction LLM signale des anomalies."""
    try:
        import sqlite3 as _sq
        db_path = BASE_DIR / "marches_publics_burkina.db"
        if not db_path.exists():
            return
        conn = _sq.connect(db_path, timeout=10)
        try:
            admins = conn.execute("SELECT id FROM users WHERE role = 'admin'").fetchall()
            if not admins:
                return
            titre = f"⚠️ Extraction LLM N°{num_digits} : {len(anomalies)} anomalie(s)"
            apercu = "\n".join(
                f"- {a.get('id', '?')} ({a.get('type', '?')}): {a.get('reason', '')}"
                for a in anomalies[:5]
            )
            msg = f"Rapport : logs/llm_extract_{num_digits}.json\n\n{apercu}"
            for (aid,) in admins:
                conn.execute(
                    "INSERT INTO notifications (user_id, type, titre, message) VALUES (?, 'securite', ?, ?)",
                    (aid, titre, msg),
                )
            conn.commit()
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Notification admin anomalies LLM ignorée (%s).", exc)


def publier_front() -> None:
    """Téléverse les exports front-end (data.js, data.json, data_resultats.js) vers R2."""
    r2 = _r2()
    if r2 is None:
        logger.debug("publier_front: R2 non configuré, upload ignoré.")
        return
    assets_dir = BASE_DIR / "web" / "app" / "assets"
    files = ["data.js", "data.json", "data_resultats.js"]
    uploaded = 0
    for fname in files:
        fpath = assets_dir / fname
        if fpath.exists():
            try:
                if r2.upload_file(fpath, f"front/{fname}", force=True):
                    uploaded += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("publier_front: échec upload R2 front/%s (%s).", fname, exc)
    logger.info("6. Publication R2 front : %d/%d fichier(s) téléversé(s).", uploaded, len(files))


def retraiter_bulletin(num: str) -> None:
    """Relance le traitement complet + synchronisation sur un ou plusieurs bulletins (séparés par virgule/espace)."""
    from database_schema import init_database
    init_database()
    nums = [x for x in re.split(r"[\s,;]+", str(num).strip()) if x]
    if not nums:
        raise ValueError(f"Numéro de bulletin invalide : {num!r}")
    erreurs: List[str] = []
    for raw_num in nums:
        num_clean = re.sub(r"[^\dA-Za-z_]", "", raw_num.replace(" ", "_")).strip("_") or raw_num
        pdf_path = DOWNLOAD_DIR / f"Quotidien N°{num_clean}.pdf"
        if not pdf_path.exists():
            r2 = _r2()
            if r2 is not None and hasattr(r2, "download_file"):
                DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
                if not r2.download_file(pdf_path.name, pdf_path, expect_pdf=True):
                    logger.error("Échec téléchargement R2 pour retraitement N°%s.", num_clean)
        if not pdf_path.exists():
            raise FileNotFoundError(f"PDF introuvable pour le bulletin N°{num_clean} : {pdf_path}")
        dt = datetime.date.today()
        ok = traiter_nouveau_bulletin(num_clean, pdf_path, dt)
        if not ok:
            erreurs.append(num_clean)
    synchroniser_plateforme()
    if erreurs:
        raise RuntimeError(f"Échec du retraitement pour : {', '.join(erreurs)}")


def executer_cycle_veille(download_only: bool = False, taille_page: int = 15) -> int:
    """
    Exécute une passe complète de veille :
    - Récupère la liste des publications SECOP.
    - Télécharge les nouveaux bulletins.
    - Si de nouveaux bulletins sont arrivés et que download_only est False : lance le pipeline.
    Retourne le nombre de nouveaux bulletins téléchargés.
    """
    logger.info("--- Début de la vérification des nouveaux Quotidiens ---")
    items = interrogater_secop(taille_page=taille_page)
    if not items:
        logger.info("Aucune parution récupérée ou serveur SECOP indisponible.")
        return 0

    nouveaux: List[Tuple[str, Path, Path, datetime.date]] = []
    for item in items:
        nouveaux.extend(telecharger_un_bulletin(item))

    if not nouveaux:
        logger.info("Aucun nouveau bulletin à télécharger (tous les bulletins récents sont déjà à jour).")
        # Vérifier s'il reste des bulletins en attente/échoués à rejouer (max 3 tentatives)
        if not download_only:
            pending = _get_pending_bulletins(max_attempts=3)
            if pending:
                logger.info("Reprise automatique de %d bulletin(s) non synchronisé(s) : %s", len(pending), pending)
                retraites_ok = 0
                for p_num in pending:
                    pdf_path = DOWNLOAD_DIR / f"Quotidien N°{p_num}.pdf"
                    if not pdf_path.exists():
                        r2 = _r2()
                        if r2 is not None and hasattr(r2, "download_file"):
                            if not r2.download_file(pdf_path.name, pdf_path, expect_pdf=True):
                                logger.error("Échec téléchargement R2 pour reprise N°%s.", p_num)
                                continue
                    if not pdf_path.exists():
                        logger.warning("PDF introuvable pour reprise N°%s (%s).", p_num, pdf_path)
                        continue
                    dt_rep = datetime.date.today()
                    isocal_r = dt_rep.isocalendar()
                    cls_rep = CLASSES_DIR / str(dt_rep.year) / f"{dt_rep.month:02d}" / f"Semaine_{isocal_r[1]:02d}" / pdf_path.name
                    if not cls_rep.exists():
                        cls_rep.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(str(pdf_path), str(cls_rep))
                    if traiter_nouveau_bulletin(p_num, pdf_path, dt_rep):
                        _r2_upload_pdf(pdf_path, cls_rep, p_num)
                        retraites_ok += 1
                if retraites_ok:
                    synchroniser_plateforme()
        return 0

    logger.info("%d nouveau(x) bulletin(s) téléchargé(s) avec succès : %s", len(nouveaux), [n[0] for n in nouveaux])

    if not download_only:
        # Base éphémère (CI) : garantit que le schéma existe (sinon « no such table »).
        try:
            from database_schema import init_database
            init_database()
        except Exception as e:  # noqa: BLE001
            logger.warning("Initialisation du schéma impossible : %s", e)
        # Ne traite que les bulletins récents (évite de retraiter tout l'historique
        # quand l'état n'a pas pu être restauré). Fenêtre réglable par env.
        fenetre = int(os.environ.get("VEILLE_FENETRE_JOURS", "3"))
        limite = datetime.date.today() - datetime.timedelta(days=fenetre)
        a_traiter = [n for n in nouveaux if n[3] >= limite]
        ignores = [n[0] for n in nouveaux if n[3] < limite]
        if ignores:
            logger.info("Bulletins plus anciens que %d j ignorés : %s", fenetre, ignores)
        echecs: List[str] = []
        for num, raw_p, cls_p, dt in a_traiter:
            ok = traiter_nouveau_bulletin(num, raw_p, dt)
            if ok:
                _r2_upload_pdf(raw_p, cls_p, num)
            else:
                echecs.append(num)
        synchroniser_plateforme()
        if echecs:
            raise RuntimeError(f"Échec critique du pipeline sur bulletin(s) : {', '.join(echecs)}")

    return len(nouveaux)


def main():
    parser = argparse.ArgumentParser(
        description="Récupérateur et veilleur automatique quotidien des Quotidiens DGCMEF / SECOP."
    )
    parser.add_argument(
        "--loop",
        action="store_true",
        help="Exécute la vérification en boucle continue plutôt qu'une seule fois.",
    )
    parser.add_argument(
        "--intervalle",
        type=int,
        default=3600,
        help="Intervalle en secondes entre deux vérifications en mode boucle (défaut : 3600 = 1 heure).",
    )
    parser.add_argument(
        "--heure",
        type=str,
        default=None,
        help="Heure fixe d'exécution quotidienne au format HH:MM (ex: 07:30).",
    )
    parser.add_argument(
        "--download-only",
        action="store_true",
        help="Télécharge les nouveaux PDF sans lancer les pipelines d'extraction.",
    )
    parser.add_argument(
        "--size",
        type=int,
        default=15,
        help="Nombre de publications récentes à analyser sur l'API SECOP (défaut : 15).",
    )
    parser.add_argument(
        "--reprocess",
        type=str,
        default=None,
        help="Relance le pipeline complet sur un numéro de bulletin déjà présent (ex: 4550).",
    )
    args = parser.parse_args()

    logger.info("Démarrage du service de veille automatique des Quotidiens...")

    if args.reprocess:
        retraiter_bulletin(args.reprocess)
        logger.info("Retraitement du bulletin N°%s terminé.", args.reprocess)
        return

    if not args.loop:
        # Exécution simple et unique (idéale pour Planificateur Windows ou Cron)
        nb = executer_cycle_veille(download_only=args.download_only, taille_page=args.size)
        logger.info("Exécution terminée. %d nouveau(x) fichier(s) traité(s).", nb)
        return

    # Mode boucle
    if args.heure:
        logger.info("Mode planification quotidienne activé : exécution chaque jour à %s.", args.heure)
        target_h, target_m = [int(x) for x in args.heure.split(":")]
        while True:
            now = datetime.datetime.now()
            if now.hour == target_h and now.minute == target_m:
                logger.info("Heure cible atteinte (%s). Lancement de la vérification...", args.heure)
                try:
                    executer_cycle_veille(download_only=args.download_only, taille_page=args.size)
                except Exception as e:
                    logger.error("Erreur durant la vérification quotidienne : %s", e)
                # Attendre 70 secondes pour éviter les doubles déclenchements dans la même minute
                time.sleep(70)
            time.sleep(20)
    else:
        logger.info("Mode veille périodique activé : vérification toutes les %d secondes.", args.intervalle)
        while True:
            try:
                executer_cycle_veille(download_only=args.download_only, taille_page=args.size)
            except Exception as e:
                logger.error("Erreur durant le cycle de veille : %s", e)
            logger.info("Prochaine vérification dans %d secondes...", args.intervalle)
            time.sleep(args.intervalle)


if __name__ == "__main__":
    main()
