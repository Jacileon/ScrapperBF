#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys as _sys; from pathlib import Path as _Path; _ROOT = str(_Path(__file__).resolve().parents[2]); (_ROOT not in _sys.path and _sys.path.insert(0, _ROOT))
"""
agent_explorateur_communiques.py — AGENT 2 COGNITIF : Explorateur de Corpus & Découvreur de Schéma
====================================================================================================
Rôle :
  Explore de manière COGNITIVE (par LLM + validation empirique sur tout le corpus)
  les communiqués extraits dans la table `communiques` de SQLite :
    1. Sélectionne un échantillon diversifié et représentatif de toutes les typologies
       (reports, annulations, additifs, rectificatifs, décisions ARCOP, communiqués).
    2. Soumet ce corpus réel au LLM (OpenRouter via `model_keys.json` avec rotation
       automatique, ou repli local) pour qu'il DÉCOUVRE lui-même la liste complète des
       variables métier à extraire, leur priorité d'alerte, leurs règles de déclenchement
       d'alertes et des motifs Regex Python adaptés.
    3. Valide et mesure chaque variable découverte sur 100% des communiqués en base SQLite.
    4. Génère `schema_communiques.json` (consommé par Agent 3) et `SCHEMA_VARIABLES_COMMUNIQUES.md`.

Usage :
  python agent_explorateur_communiques.py
  python agent_explorateur_communiques.py --sample 24
"""

import re
import json
import sqlite3
import argparse
from pathlib import Path
from collections import Counter
from typing import List, Dict, Any, Optional

import requests

DB_PATH = Path("marches_publics_burkina.db")
MODEL_KEYS_PATH = Path("model_keys.json")

SYSTEM_PROMPT = """Tu es un Architecte Data & Expert en Marchés Publics (DGCMEF / ARCOP - Burkina Faso).
Explore les communiqués officiels fournis et DÉCOUVRE la liste des variables structurées à extraire pour la base de données et le moteur d'alertes.

Réponds UNIQUEMENT en JSON valide (sans texte autour) :
{
  "analyse_corpus": "Synthèse brève des formats et enjeux détectés",
  "variables": [
    {
      "nom": "type_communique",
      "description": "Rôle de la variable",
      "type_donnee": "string|date|heure|montant_fcfa|enum|reference",
      "priorite_alerte": "CRITIQUE|HAUTE|MOYENNE|BASSE",
      "declencheur_alerte": "Règle d'alerte courte",
      "regex": "Regex Python simple (avec 1 groupe capturant)"
    }
  ]
}
Garde les descriptions courtes (max 15 mots par champ) et des regex Python propres et valides."""


def load_openrouter_models() -> List[tuple]:
    """Charge les paires (model_slug, api_key) depuis model_keys.json."""
    if not MODEL_KEYS_PATH.exists():
        return []
    data = json.loads(MODEL_KEYS_PATH.read_text(encoding="utf-8"))
    models = []
    for k, v in data.items():
        if k.startswith("_") or not isinstance(v, str) or len(v) < 20:
            continue
        if "/" in k:  # Slugs OpenRouter (ex: google/gemma-4-26b-a4b-it:free)
            models.append((k, v.strip()))
    return models


def call_cognitive_llm(prompt: str) -> Dict[str, Any]:
    """Appelle les modèles LLM disponibles avec rotation et parsing JSON strict."""
    models = load_openrouter_models()
    # Prioriser nvidia/nemotron-3.5-lightning:free si gemma-4 est en 429, et augmenter max_tokens pour les modèles reasoning
    last_err = None

    for model_slug, api_key in models:
        if any(dead in model_slug for dead in ("liquid/", "inkling", "super-120b", "ultra-550b", "respan/")):
            continue
        print(f"  -> Interrogation cognitive : {model_slug}...", flush=True)
        try:
            resp = requests.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model_slug,
                    "temperature": 0.1,
                    "max_tokens": 12000,
                    "reasoning": {"enabled": False},
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": prompt},
                    ],
                },
                timeout=60,
            )
            if resp.status_code != 200:
                last_err = f"{model_slug}: HTTP {resp.status_code} {resp.text[:120]}"
                print(f"    [WARN] {last_err}", flush=True)
                continue

            msg = resp.json()["choices"][0]["message"]
            content = msg.get("content") or ""
            if not content and msg.get("reasoning"):
                content = msg["reasoning"]

            parsed = None
            # 1. Essayer tous les blocs ```json ... ``` du dernier au premier
            fences = re.findall(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", content, re.I)
            candidates = list(reversed(fences))

            # 2. Ajouter un scan par JSONDecoder depuis les '{' contenant "analyse_corpus" ou "variables"
            decoder = json.JSONDecoder(strict=False)
            for m_brace in reversed(list(re.finditer(r"\{", content))):
                sub = content[m_brace.start():]
                if '"variables"' not in sub[:600] and '"analyse_corpus"' not in sub[:600]:
                    continue
                candidates.append(sub)
                if len(candidates) >= 6:
                    break

            for cand in candidates:
                for attempt in (
                    cand,
                    re.sub(r',\s*([\]}])', r'\1', re.sub(r'(?<!\\)\\(?![\\"/bfnrtu])', r'\\\\', cand)),
                ):
                    try:
                        obj, _ = decoder.raw_decode(attempt)
                        if isinstance(obj, dict) and isinstance(obj.get("variables"), list) and len(obj["variables"]) >= 3:
                            parsed = obj
                            break
                    except Exception:
                        continue
                if parsed:
                    break

            if parsed:
                return {"model": model_slug, "data": parsed}
            last_err = f"{model_slug}: Aucun bloc JSON exploitable (len={len(content)}, head={content[:220]!r})"
            print(f"    [WARN] {last_err}", flush=True)
            continue
        except Exception as e:
            last_err = f"{model_slug}: {e}"
            print(f"    [WARN] {last_err}", flush=True)
            continue

    raise RuntimeError(f"Échec de tous les modèles LLM : {last_err}")


def select_diverse_sample(rows: List[sqlite3.Row], max_sample: int = 18) -> List[sqlite3.Row]:
    """Sélectionne un échantillon diversifié couvrant toutes les typologies brutes."""
    by_type: Dict[str, List[sqlite3.Row]] = {}
    for r in rows:
        by_type.setdefault(r["type_brut"] or "COMMUNIQUE", []).append(r)

    selected = []
    # Prendre jusqu'à 3-4 représentants par catégorie en round-robin
    idx = 0
    while len(selected) < max_sample:
        added_any = False
        for t in sorted(by_type.keys()):
            if idx < len(by_type[t]) and len(selected) < max_sample:
                selected.append(by_type[t][idx])
                added_any = True
        if not added_any:
            break
        idx += 1
    return selected


def main():
    parser = argparse.ArgumentParser(description="Agent 2 Cognitif : Explorateur de corpus de communiqués")
    parser.add_argument("--sample", type=int, default=18, help="Nombre d'exemples diversifiés soumis au LLM")
    args = parser.parse_args()

    if not DB_PATH.exists():
        print("[ERREUR] Base de données introuvable.")
        return

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT id, numero_bulletin, page, type_brut, texte_integral FROM communiques"
    ).fetchall()
    conn.close()

    total = len(rows)
    if total == 0:
        print("[Agent 2 - Cognitif] Aucun communiqué en base. Lancez d'abord Agent 1.")
        return

    print(f"[Agent 2 - Cognitif] Exploration de {total} communiqués (échantillon cognitif : {min(args.sample, total)})...", flush=True)

    type_counts = Counter(r["type_brut"] for r in rows)
    sample_rows = select_diverse_sample(rows, max_sample=args.sample)

    corpus_blocks = []
    for r in sample_rows:
        txt_short = (r["texte_integral"] or "").strip()[:900]
        corpus_blocks.append(f"--- [{r['id']} | {r['type_brut']} | p.{r['page']}] ---\n{txt_short}")

    user_prompt = (
        f"Voici {len(sample_rows)} communiqués représentatifs extraits d'un corpus total de {total} communiqués DGCMEF.\n"
        f"Explore ces textes et propose le schéma optimal des variables à extraire pour la base de données et le moteur d'alertes.\n\n"
        + "\n\n".join(corpus_blocks)
    )

    llm_res = call_cognitive_llm(user_prompt)
    model_used = llm_res["model"]
    cognitive_data = llm_res["data"]
    raw_vars = cognitive_data.get("variables", [])
    analyse_corpus = cognitive_data.get("analyse_corpus", "")

    print(f"  [OK] Modèle cognitif utilisé : {model_used} ({len(raw_vars)} variables découvertes)", flush=True)

    # Validation empirique & mesure de couverture sur 100% du corpus SQLite
    validated_vars = []
    for var in raw_vars:
        regex_str = var.get("regex") or ""
        hits = 0
        examples = []
        regex_valid = False

        if regex_str:
            try:
                pat = re.compile(regex_str, re.IGNORECASE | re.MULTILINE)
                regex_valid = True
                for r in rows:
                    m = pat.search(r["texte_integral"] or "")
                    if m:
                        hits += 1
                        if len(examples) < 3:
                            val = m.group(1) if (m.lastindex and m.lastindex >= 1) else m.group(0)
                            val_clean = re.sub(r"\s+", " ", val).strip()[:120]
                            if val_clean and val_clean not in examples:
                                examples.append(val_clean)
            except re.error:
                regex_valid = False
                regex_str = ""

        pct = round((hits / total) * 100, 1) if total else 0.0
        validated_vars.append({
            "nom": var.get("nom"),
            "description": var.get("description", ""),
            "type_donnee": var.get("type_donnee", "string"),
            "priorite_alerte": var.get("priorite_alerte", "MOYENNE"),
            "declencheur_alerte": var.get("declencheur_alerte", ""),
            "regex": regex_str if regex_valid else "",
            "regex_valide": regex_valid,
            "valeurs_possibles": var.get("valeurs_possibles"),
            "occurrences": hits,
            "taux_presence_pct": pct,
            "exemples_corpus": examples,
        })

    schema_out = {
        "mode": "COGNITIF",
        "modele_llm": model_used,
        "analyse_corpus": analyse_corpus,
        "total_communiques_explores": total,
        "echantillon_soumis_llm": len(sample_rows),
        "repartition_types_bruts": dict(type_counts),
        "variables": validated_vars,
    }

    with open("schema_communiques.json", "w", encoding="utf-8") as fp:
        json.dump(schema_out, fp, ensure_ascii=False, indent=2)

    md_lines = [
        "# Schéma Cognitif des Variables Découvertes — Communiqués DGCMEF\n",
        f"**Mode d'exploration** : **Cognitif (LLM `{model_used}`)** + validation empirique sur 100% du corpus  ",
        f"**Corpus exploré** : **{total} communiqués** en base (`{len(sample_rows)}` analysés en profondeur par le LLM)  ",
        f"**Synthèse cognitive** : {analyse_corpus}\n",
        "## 1. Répartition brute des communiqués\n",
        "| Type brut | Volume |",
        "| :--- | :---: |",
    ]
    for k, v in type_counts.most_common():
        md_lines.append(f"| `{k}` | {v} |")

    md_lines.append("\n## 2. Variables découvertes par l'Agent 2 Cognitif\n")
    md_lines.append("| Variable | Priorité Alerte | Présence corpus | Rôle pour les alertes | Exemples détectés |")
    md_lines.append("| :--- | :---: | :---: | :--- | :--- |")
    for v in validated_vars:
        ex_str = " ; ".join(f"`{e[:40]}`" for e in v["exemples_corpus"][:2]) or "—"
        alerte_txt = (v.get("declencheur_alerte") or v.get("description") or "").replace("|", " ")[:90]
        md_lines.append(
            f"| `{v['nom']}` | **{v['priorite_alerte']}** | {v['occurrences']}/{total} ({v['taux_presence_pct']}%) | {alerte_txt} | {ex_str} |"
        )

    with open("SCHEMA_VARIABLES_COMMUNIQUES.md", "w", encoding="utf-8") as fp:
        fp.write("\n".join(md_lines))

    print(f"[Agent 2 Cognitif - TERMINÉ] :", flush=True)
    print(f"  - Variables découvertes cognitivement : {len(validated_vars)}", flush=True)
    print(f"  - Livrables : schema_communiques.json & SCHEMA_VARIABLES_COMMUNIQUES.md", flush=True)


if __name__ == "__main__":
    main()
