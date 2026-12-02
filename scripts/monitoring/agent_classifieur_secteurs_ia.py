#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys as _sys; from pathlib import Path as _Path; _ROOT = str(_Path(__file__).resolve().parents[2]); (_ROOT not in _sys.path and _sys.path.insert(0, _ROOT))
"""
agent_classifieur_secteurs_ia.py — AGENT COGNITIF LLM : Classification Titre ↔ Secteur
=======================================================================================
Utilise les modèles LLM configurés dans `model_keys.json` (rotation multi-modèles OpenRouter)
pour analyser sémantiquement chaque titre de marché (`objet_marche` / `objet`) et lui
assigner le secteur exact parmi `LISTE_SECTEURS` (sans biais par le nom de l'autorité).
"""

import argparse
import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Dict, List, Optional

import requests

from sector_classifier import LISTE_SECTEURS

DB_PATH = Path("marches_publics_burkina.db")
MODEL_KEYS_PATH = Path("model_keys.json")
VALID_SECTORS = set(LISTE_SECTEURS)


def load_openrouter_models() -> List[tuple]:
    if not MODEL_KEYS_PATH.exists():
        return []
    data = json.loads(MODEL_KEYS_PATH.read_text(encoding="utf-8"))
    models = []
    for k, v in data.items():
        if k.startswith("_") or not isinstance(v, str) or len(v) < 20:
            continue
        if "/" in k and not any(dead in k for dead in ("liquid/", "inkling", "super-120b", "ultra-550b", "respan/")):
            models.append((k, v.strip()))
    models.sort(key=lambda x: (0 if "gemma-4" in x[0] else (1 if "nemotron-3.5" in x[0] else 2)))
    return models


def build_prompt(batch: List[dict]) -> str:
    sec_list = "\n".join(f"- {s}" for s in LISTE_SECTEURS)
    items = "\n".join(
        f'{it["idx"]} | {it["objet"][:220]}' + (f' [Cat: {it["cat"]}]' if it.get("cat") else "")
        for it in batch
    )
    return (
        "Tu es un expert des marchés publics au Burkina Faso.\n"
        "Classe chaque marché ci-dessous dans LE secteur métier le plus exact parmi cette liste stricte :\n"
        f"{sec_list}\n\n"
        "Règles strictes :\n"
        "1. Base-toi UNIQUEMENT sur l'objet réel de la prestation (pas sur le nom de l'acheteur).\n"
        "2. Nettoyage / entretien courant des locaux -> Services Généraux & Divers (PAS BTP).\n"
        "3. Travaux de construction/réhabilitation d'un centre d'hébergement ou barrage -> BTP, Génie Civil & Construction (PAS Restauration ni Gardiennage).\n"
        "4. Base de données / répertoire de fournisseurs/prestataires -> Agréments & Répertoires Fournisseurs.\n"
        "5. Applications web, logiciels, réseaux, ordinateurs, télécoms -> Informatique & Télécoms.\n\n"
        "Réponds UNIQUEMENT en JSON valide de la forme :\n"
        '{"items": [{"idx": 0, "secteur": "Nom exact du secteur"}, ...]}\n\n'
        f"Marchés à classer :\n{items}"
    )


def call_llm_batch(batch: List[dict], models: List[tuple]) -> Optional[Dict[int, str]]:
    prompt = build_prompt(batch)
    decoder = json.JSONDecoder()
    for model_slug, api_key in models:
        try:
            resp = requests.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model_slug,
                    "temperature": 0.05,
                    "max_tokens": 3500,
                    "reasoning": {"enabled": False},
                    "messages": [
                        {"role": "system", "content": "Tu réponds uniquement en JSON valide."},
                        {"role": "user", "content": prompt},
                    ],
                },
                timeout=45,
            )
            if resp.status_code != 200:
                continue
            msg = resp.json()["choices"][0]["message"]
            content = msg.get("content") or msg.get("reasoning") or ""
            fences = re.findall(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", content, re.I)
            candidates = list(reversed(fences))
            for m_b in reversed(list(re.finditer(r"\{", content))):
                sub = content[m_b.start():]
                if '"items"' in sub[:120]:
                    candidates.append(sub)
                    if len(candidates) >= 4:
                        break
            for cand in candidates:
                for attempt in (cand, re.sub(r",\s*([\]}])", r"\1", cand)):
                    try:
                        obj, _ = decoder.raw_decode(attempt)
                        if isinstance(obj, dict) and isinstance(obj.get("items"), list):
                            out = {}
                            for it in obj["items"]:
                                if isinstance(it, dict) and "idx" in it and it.get("secteur") in VALID_SECTORS:
                                    out[int(it["idx"])] = it["secteur"]
                            if out:
                                return out
                    except Exception:
                        continue
        except Exception:
            continue
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="Reclasser tous les avis (sinon cible les ambigus)")
    ap.add_argument("--limit", type=int, default=0, help="Limite de titres uniques à traiter")
    ap.add_argument("--batch-size", type=int, default=45)
    args = ap.parse_args()

    models = load_openrouter_models()
    if not models:
        print("Aucun modèle OpenRouter disponible dans model_keys.json.")
        return
    print(f"Modèles IA prêts : {[m[0] for m in models]}")

    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    where = "" if args.all else "WHERE secteur_activite IN ('Services Généraux & Divers', 'Gardiennage & Sécurité', 'Restauration & Événementiel')"
    rows = cur.execute(
        f"SELECT id, objet_marche, categorie_marche, secteur_activite FROM annonces_avis {where}"
    ).fetchall()

    # Dédupliquer par (objet_marche, categorie_marche) pour optimiser les appels IA
    by_key: Dict[tuple, dict] = {}
    for aid, obj, cat, cur_sec in rows:
        if not obj or len(obj.strip()) < 8:
            continue
        k = (obj.strip(), (cat or "").strip())
        if k not in by_key:
            by_key[k] = {"idx": len(by_key), "objet": obj.strip(), "cat": (cat or "").strip(), "cur": cur_sec, "ids": []}
        by_key[k]["ids"].append(aid)

    tasks = list(by_key.values())
    if args.limit > 0:
        tasks = tasks[: args.limit]

    print(f"{len(rows)} avis ciblés -> {len(tasks)} titres uniques à analyser par IA (lots de {args.batch_size})...")
    updated = 0
    processed = 0

    for i in range(0, len(tasks), args.batch_size):
        batch = tasks[i : i + args.batch_size]
        res = call_llm_batch(batch, models)
        if not res:
            print(f"  [Lot {i//args.batch_size + 1}] Échec LLM, passage au suivant.")
            continue
        batch_updates = []
        for it in batch:
            new_sec = res.get(it["idx"])
            if new_sec and new_sec != it["cur"]:
                for aid in it["ids"]:
                    batch_updates.append((new_sec, aid))
        if batch_updates:
            cur.executemany("UPDATE annonces_avis SET secteur_activite = ? WHERE id = ?", batch_updates)
            con.commit()
            updated += len(batch_updates)
        processed += len(batch)
        print(f"  Lot {i//args.batch_size + 1}: {processed}/{len(tasks)} analysés | {updated} avis réassignés par IA")
        time.sleep(0.3)

    # Propager aux résultats liés via annonce_avis_id
    cur.execute("""
        UPDATE resultats_marches
        SET secteur_activite = (
            SELECT a.secteur_activite FROM annonces_avis a WHERE a.id = resultats_marches.annonce_avis_id
        )
        WHERE annonce_avis_id IS NOT NULL
          AND EXISTS (SELECT 1 FROM annonces_avis a WHERE a.id = resultats_marches.annonce_avis_id)
    """)
    prop_cnt = cur.rowcount
    con.commit()
    con.close()
    print(f"Terminé : {updated} avis réassignés par IA, {prop_cnt} résultats synchronisés.")


if __name__ == "__main__":
    main()
