#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
agent_structureur_communiques.py — AGENT 3 COGNITIF : Extracteur de Variables Structurées par LLM
=================================================================================================
Rôle :
  Lit la liste des variables découverte par l'Agent 2 Cognitif (`schema_communiques.json`),
  puis utilise un LLM (avec traitement par lots, rotation multi-modèles OpenRouter et repli
  Regex déterministe) pour extraire fidèlement toutes les variables depuis `communiques.texte_integral`.

  IMPORTANT : `texte_integral` est conservé strictement intact en base pour le moteur d'alertes.

Usage :
  python agent_structureur_communiques.py                # Traite tous les communiqués
  python agent_structureur_communiques.py --limit 12     # Traite les 12 plus récents
  python agent_structureur_communiques.py --only-brut    # Traite uniquement ceux non encore structurés
"""

import re
import json
import logging
import time
import sqlite3
import argparse
from pathlib import Path
from typing import Dict, Any, List, Optional

import requests

log = logging.getLogger("agent_structureur_communiques")

DB_PATH = Path("marches_publics_burkina.db")
SCHEMA_PATH = Path("schema_communiques.json")
MODEL_KEYS_PATH = Path("model_keys.json")

FIXED_COLUMNS_SPEC = [
    ("type_communique", "Catégorie normalisée : REPORT_DELAI | ANNULATION | ADDITIF | RECTIFICATIF | CONVOCATION | DECISION_ARCOP | INFORMATION"),
    ("autorite_emetteur", "Ministère, institution, commune ou autorité émettrice"),
    ("reference_marche_lie", "Référence officielle du marché concerné (ex: N°2026-009/AMI/ARCEP/SE/PRM)"),
    ("bulletin_origine", "Bulletin d'origine cité (ex: N°4504 du 07/10/2026)"),
    ("objet_marche", "Objet précis du marché concerné"),
    ("nouvelle_date_limite", "Nouvelle date limite en cas de report/prorogation"),
    ("nouvelle_heure_limite", "Nouvelle heure limite éventuelle"),
    ("ancienne_date", "Ancienne date remplacée (Au lieu de...)"),
    ("motif_action", "Motif ou raison officielle (erreur matérielle, réorientation, etc.)"),
    ("signataire", "Nom et/ou fonction du signataire"),
]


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
    # Prioriser nemotron-3.5-lightning puis gemma-4
    models.sort(key=lambda x: (0 if "nemotron-3.5" in x[0] else 1))
    return models


def normalize_ref(ref: Optional[str]) -> Optional[str]:
    if not ref:
        return None
    clean = re.sub(r"\s+", "", str(ref).upper())
    m = re.match(r"(\d{4}[-/]\d+)", clean)
    return m.group(1) if m else clean[:40]


def normalize_communique_type(text: str, type_brut: str) -> str:
    t = (text or "").upper()
    if re.search(r"\b(REPORT\s+DE\s+DATE|AVIS\s+DE\s+REPORT|PROROGATION|REPORT[ÉE][ES]?\s+AU)\b", t):
        return "REPORT_DELAI"
    if re.search(r"\b(ANNULATION|EST\s+ANNUL[ÉE]E?|D[EÉ]CLAR[ÉE]E?\s+SANS\s+SUITE)\b", t):
        return "ANNULATION"
    if re.search(r"\b(AVIS\s+ADDITIF|ADDITIF\s+N°)\b", t):
        return "ADDITIF"
    if re.search(r"\b(RECTIFICATIF|ERRATUM)\b", t):
        return "RECTIFICATIF"
    if re.search(r"\bCONVOCATION\b", t):
        return "CONVOCATION"
    if re.search(r"\bARCOP\b.*\bD[EÉ]CISION\b|\bD[EÉ]CISION\b.*\bARCOP\b", t):
        return "DECISION_ARCOP"
    return type_brut or "INFORMATION"


def extract_regex_fallback(text: str, type_brut: str, patterns: Dict[str, re.Pattern]) -> Dict[str, Any]:
    extracted: Dict[str, Any] = {"type_communique": normalize_communique_type(text, type_brut)}
    for var_name, pat in patterns.items():
        if var_name == "type_communique":
            continue
        m = pat.search(text or "")
        if m:
            val = m.group(1) if (m.lastindex and m.lastindex >= 1) else m.group(0)
            val_clean = re.sub(r"\s+", " ", val).strip(" .,:;-")
            if val_clean:
                extracted[var_name] = val_clean[:300]
    extracted["reference_normalisee"] = normalize_ref(extracted.get("reference_marche_lie") or extracted.get("reference"))
    return extracted


def build_cognitive_prompt(batch: List[sqlite3.Row], schema_vars: List[Dict[str, Any]]) -> str:
    fields_desc = []
    seen = set()
    for nom, desc in FIXED_COLUMNS_SPEC:
        seen.add(nom)
        fields_desc.append(f'- "{nom}": {desc}')
    for v in schema_vars:
        nom = v.get("nom")
        if nom and nom not in seen:
            seen.add(nom)
            fields_desc.append(f'- "{nom}": {v.get("description", "")}')

    items_txt = []
    for r in batch:
        txt_short = (r["texte_integral"] or "").strip()[:1400]
        items_txt.append(f"### ID: {r['id']} (type_brut={r['type_brut']})\n{txt_short}")

    return (
        "Extrais les variables structurées pour CHAQUE communiqué ci-dessous.\n"
        "Champs attendus par communiqué :\n"
        + "\n".join(fields_desc)
        + "\n\nRéponds UNIQUEMENT en JSON valide sous la forme :\n"
        '{"items": [{"id": "...", "type_communique": "...", ...}]}\n'
        "Omets ou mets null pour les champs absents du texte. Sois exact et fidèle au texte.\n\n"
        + "\n\n".join(items_txt)
    )


def call_llm_batch(prompt: str, models: List[tuple]) -> Optional[Dict[str, Dict[str, Any]]]:
    decoder = json.JSONDecoder(strict=False)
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
                    "max_tokens": 5000,
                    "reasoning": {"enabled": False},
                    "messages": [
                        {"role": "system", "content": "Tu es un extracteur JSON strict de communiqués de marchés publics. Réponds uniquement en JSON valide."},
                        {"role": "user", "content": prompt},
                    ],
                },
                timeout=50,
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
                    if len(candidates) >= 5:
                        break

            for cand in candidates:
                for attempt in (
                    cand,
                    re.sub(r',\s*([\]}])', r'\1', re.sub(r'(?<!\\)\\(?![\\"/bfnrtu])', r'\\\\', cand)),
                ):
                    try:
                        obj, _ = decoder.raw_decode(attempt)
                        if isinstance(obj, dict) and isinstance(obj.get("items"), list):
                            by_id = {}
                            for it in obj["items"]:
                                if isinstance(it, dict) and it.get("id"):
                                    by_id[it["id"]] = it
                            if by_id:
                                return {"model": model_slug, "items": by_id}
                    except Exception as e_cand:
                        log.debug("Candidat JSON communiqué invalide (%s).", e_cand)
                        continue
        except Exception as e_llm:
            log.warning("Appel LLM communiqué échoué (%s) : %s", model_slug, e_llm)
            continue
    return None


def main():
    parser = argparse.ArgumentParser(description="Agent 3 Cognitif : Extraction structurée des communiqués par LLM")
    parser.add_argument("--only-brut", action="store_true", help="Ne traiter que les lignes au statut BRUT")
    parser.add_argument("--limit", type=int, default=0, help="Limiter au N communiqués les plus récents")
    parser.add_argument("--batch-size", type=int, default=4, help="Nombre de communiqués par appel LLM")
    args = parser.parse_args()

    if not DB_PATH.exists():
        print("[ERREUR] Base de données introuvable.")
        return
    if not SCHEMA_PATH.exists():
        print("[ERREUR] schema_communiques.json introuvable. Lancez d'abord Agent 2.")
        return

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    schema_vars = schema.get("variables", [])
    patterns: Dict[str, re.Pattern] = {}
    for var in schema_vars:
        if var.get("regex"):
            try:
                patterns[var["nom"]] = re.compile(var["regex"], re.IGNORECASE | re.MULTILINE)
            except re.error:
                pass

    models = load_openrouter_models()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    where_clause = "WHERE statut_extraction = 'BRUT'" if args.only_brut else ""
    limit_clause = f"LIMIT {args.limit}" if args.limit > 0 else ""
    rows = conn.execute(
        f"SELECT id, type_brut, texte_integral FROM communiques {where_clause} ORDER BY bulletin_num DESC, numero_ordre ASC {limit_clause}"
    ).fetchall()

    total = len(rows)
    if total == 0:
        print("[Agent 3 - Cognitif] Aucun communiqué à traiter.")
        conn.close()
        return

    print(f"[Agent 3 - Cognitif] Traitement de {total} communiqué(s) par lots de {args.batch_size}...", flush=True)
    t0 = time.time()
    updated_llm = 0
    updated_fallback = 0

    for i in range(0, total, args.batch_size):
        batch = rows[i:i + args.batch_size]
        prompt = build_cognitive_prompt(batch, schema_vars)
        llm_res = call_llm_batch(prompt, models) if models else None
        by_id = llm_res["items"] if llm_res else {}
        model_used = llm_res["model"] if llm_res else "REGEX_FALLBACK"

        for r in batch:
            cid = r["id"]
            if cid in by_id:
                vals = by_id[cid]
                updated_llm += 1
                statut = "STRUCTURE_COGNITIF"
            else:
                vals = extract_regex_fallback(r["texte_integral"], r["type_brut"], patterns)
                updated_fallback += 1
                statut = "STRUCTURE_FALLBACK"

            ref_raw = vals.get("reference_marche_lie") or vals.get("reference")
            ref_norm = normalize_ref(ref_raw)
            vals["reference_normalisee"] = ref_norm
            vals["_modele"] = model_used

            conn.execute(
                """
                UPDATE communiques SET
                    type_communique = ?,
                    autorite_emetteur = ?,
                    reference_marche_lie = ?,
                    reference_normalisee = ?,
                    bulletin_origine = ?,
                    objet_marche = ?,
                    nouvelle_date_limite = ?,
                    nouvelle_heure_limite = ?,
                    ancienne_date = ?,
                    motif_action = ?,
                    signataire = ?,
                    variables_json = ?,
                    statut_extraction = ?
                WHERE id = ?
                """,
                (
                    vals.get("type_communique") or normalize_communique_type(r["texte_integral"], r["type_brut"]),
                    vals.get("autorite_emetteur") or vals.get("structure_porteuse"),
                    ref_raw,
                    ref_norm,
                    vals.get("bulletin_origine"),
                    vals.get("objet_marche") or vals.get("titre"),
                    vals.get("nouvelle_date_limite") or vals.get("date_limite_depot"),
                    vals.get("nouvelle_heure_limite"),
                    vals.get("ancienne_date"),
                    vals.get("motif_action") or vals.get("motif_specifique"),
                    vals.get("signataire"),
                    json.dumps(vals, ensure_ascii=False),
                    statut,
                    cid,
                ),
            )
        conn.commit()
        done = min(i + args.batch_size, total)
        print(f"  [{done}/{total}] Lot traité via {model_used} (LLM: {updated_llm}, Repli: {updated_fallback})", flush=True)

    conn.close()
    duree = round(time.time() - t0, 2)
    print(f"\n[Agent 3 Cognitif - TERMINÉ] en {duree}s :", flush=True)
    print(f"  - Structurés par LLM cognitif : {updated_llm}/{total}", flush=True)
    print(f"  - Repli Regex : {updated_fallback}/{total}", flush=True)
    print(f"  - texte_integral conservé intact pour les alertes.", flush=True)


if __name__ == "__main__":
    main()
