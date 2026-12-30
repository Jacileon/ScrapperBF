#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
extract_criteres_llm.py
=======================
Extraction des CRITÈRES D'ÉLIGIBILITÉ / de présélection des avis à l'aide d'un
LLM (API compatible OpenAI : OpenAI, z.ai/GLM, Groq, OpenRouter, Ollama…).

Conception « clé en dernier » : tant qu'aucune clé API n'est présente dans
l'environnement, le module est un NO-OP complet — le pipeline tourne sans lui et
les critères restent ceux extraits par regex (enrich_avis_from_md.py). Dès que la
clé est renseignée, l'extraction LLM s'active automatiquement, sans autre
changement de code.

Variables d'environnement :
    CRITERES_LLM_API_KEY    clé API (repli automatique : EXTRACT_LLM_API_KEY).
    CRITERES_LLM_BASE_URL   repli : EXTRACT_LLM_BASE_URL, puis https://api.openai.com/v1
    CRITERES_LLM_MODEL      repli : EXTRACT_LLM_MODEL, puis gpt-4o-mini
    CRITERES_LLM_MAX        nb max d'avis traités par passe (défaut: 60)

Sécurité : la clé n'est JAMAIS codée en dur ni journalisée ; lue uniquement
depuis l'environnement. Ne jamais committer de clé.

Usage :
    python extract_criteres_llm.py --bulletin 4547
    python extract_criteres_llm.py --bulletin 4547 --force   # ré-extrait même si déjà présent
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import List, Optional

BASE = Path(__file__).resolve().parent
DB_PATH = BASE / "marches_publics_burkina.db"

API_KEY = (
    os.getenv("CRITERES_LLM_API_KEY")
    or os.getenv("EXTRACT_LLM_API_KEY")
    or ""
).strip()
BASE_URL = (
    os.getenv("CRITERES_LLM_BASE_URL")
    or os.getenv("EXTRACT_LLM_BASE_URL")
    or "https://api.openai.com/v1"
).rstrip("/")
MODEL = (
    os.getenv("CRITERES_LLM_MODEL")
    or os.getenv("EXTRACT_LLM_MODEL")
    or "gpt-4o-mini"
).strip()
MAX_PER_PASS = int(os.getenv("CRITERES_LLM_MAX", "60"))

_PROMPT = (
    "Tu es un extracteur. À partir du texte d'un avis d'appel d'offres public du "
    "Burkina Faso ci-dessous, liste UNIQUEMENT les critères d'éligibilité, de "
    "présélection ou de qualification exigés des soumissionnaires (ex. agrément, "
    "chiffre d'affaires minimum, expérience/références similaires, personnel clé, "
    "matériel, situation fiscale/sociale à jour, caution, etc.).\n"
    "Réponds STRICTEMENT par un tableau JSON de chaînes en français, sans texte "
    "autour, sans markdown. Chaque élément = un critère court et clair. Si aucun "
    "critère n'est identifiable, réponds [].\n\n"
    "TEXTE DE L'AVIS :\n"
)


def available() -> bool:
    """Vrai si une clé API est présente (sinon tout est no-op)."""
    return bool(API_KEY)


def _call_llm(text: str, timeout: int = 60) -> Optional[List[str]]:
    """Appelle l'endpoint chat/completions compatible OpenAI. None si échec."""
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content": _PROMPT + text[:12000]}],
        "temperature": 0,
    }
    req = urllib.request.Request(
        f"{BASE_URL}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {API_KEY}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        content = data["choices"][0]["message"]["content"].strip()
    except Exception as e:  # noqa: BLE001
        print(f"  [LLM] échec appel : {type(e).__name__} {e}", file=sys.stderr)
        return None
    return _parse_list(content)


def _parse_list(content: str) -> Optional[List[str]]:
    """Extrait un tableau JSON de chaînes d'une réponse (tolère le markdown)."""
    s = content.strip()
    if s.startswith("```"):
        s = s.strip("`")
        if "\n" in s:
            s = s.split("\n", 1)[1]
    i, j = s.find("["), s.rfind("]")
    if i == -1 or j == -1 or j < i:
        return None
    try:
        arr = json.loads(s[i:j + 1])
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(arr, list):
        return None
    return [str(x).strip() for x in arr if str(x).strip()]


def _read_source(source_file: str) -> Optional[str]:
    if not source_file:
        return None
    p = Path(source_file)
    if not p.is_absolute():
        p = BASE / source_file
    if not p.is_file():
        return None
    try:
        return p.read_text(encoding="utf-8", errors="ignore")
    except Exception:  # noqa: BLE001
        return None


def extract_for_bulletin(bulletin: str, force: bool = False) -> int:
    """Extrait et stocke les critères des avis du bulletin. Renvoie le nb mis à
    jour. No-op (0) si aucune clé API n'est configurée."""
    if not available():
        print("[critères LLM] aucune clé API (CRITERES_LLM_API_KEY ni EXTRACT_LLM_API_KEY) — étape ignorée.")
        return 0
    if not DB_PATH.exists():
        print("[critères LLM] base SQLite introuvable — étape ignorée.")
        return 0

    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    cur = con.cursor()
    cols = {r[1] for r in cur.execute("PRAGMA table_info(annonces_avis)").fetchall()}
    if "criteres_eligibilite" not in cols:
        cur.execute("ALTER TABLE annonces_avis ADD COLUMN criteres_eligibilite TEXT")
        con.commit()

    cond = "" if force else (
        " AND (criteres_eligibilite IS NULL OR criteres_eligibilite = ''"
        " OR criteres_eligibilite = '[]')"
    )
    b_clean = str(bulletin).strip()
    candidates = [
        f"Quotidien N°{b_clean}",
        f"Quotidien N° {b_clean}",
        f"Quotidien n°{b_clean}",
        f"Quotidien n° {b_clean}",
        b_clean,
    ]
    if b_clean.lower().endswith("_bis"):
        b_base = b_clean[:-4]
        candidates.extend([
            f"Quotidien N°{b_base} (bis)",
            f"Quotidien N°{b_base}(bis)",
            f"Quotidien N°{b_base} bis",
            f"Quotidien N° {b_base} (bis)",
        ])
    marks = ",".join("?" for _ in candidates)
    sql = (
        f"SELECT rowid, source_file FROM annonces_avis "
        f"WHERE numero_bulletin IN ({marks}) AND source_file IS NOT NULL "
        f"AND source_file != ''" + cond + " LIMIT ?"
    )
    rows = cur.execute(sql, (*candidates, MAX_PER_PASS)).fetchall()
    print(f"[critères LLM] {len(rows)} avis à traiter (bulletin {bulletin}, modèle {MODEL}).")

    updated = 0
    for r in rows:
        text = _read_source(r["source_file"])
        if not text:
            continue
        crit = _call_llm(text)
        if crit is None:
            continue
        cur.execute(
            "UPDATE annonces_avis SET criteres_eligibilite = ? WHERE rowid = ?",
            (json.dumps(crit, ensure_ascii=False), r["rowid"]),
        )
        updated += 1
    con.commit()
    con.close()
    print(f"[critères LLM] {updated} avis mis à jour.")
    return updated


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bulletin", required=True, help="Numéro de bulletin (ex. 4547).")
    ap.add_argument("--force", action="store_true", help="Ré-extrait même si déjà présent.")
    args = ap.parse_args()
    extract_for_bulletin(args.bulletin, force=args.force)
    return 0


if __name__ == "__main__":
    sys.exit(main())
