#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
llm_client.py
=============
Client générique compatible API OpenAI (`/v1/chat/completions`) pour l'extraction
cognitive automatique (avis, résultats, communiqués).

Configuration par variables d'environnement :
  - EXTRACT_LLM_API_KEY       (repli : CRITERES_LLM_API_KEY)
  - EXTRACT_LLM_BASE_URL      (défaut : https://api.openai.com/v1 ; repli : CRITERES_LLM_BASE_URL)
  - EXTRACT_LLM_MODEL         (défaut : gpt-4o-mini ; repli : CRITERES_LLM_MODEL)
  - EXTRACT_LLM_TIMEOUT       (défaut : 90 secondes)
  - EXTRACT_LLM_MAX_RETRIES   (défaut : 2 tentatives)
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from typing import Any, Dict, Optional

import requests

logger = logging.getLogger("llm_client")

_STATS_LOCK = threading.Lock()
_STATS: Dict[str, int] = {
    "calls": 0,
    "retries": 0,
    "errors": 0,
    "prompt_tokens": 0,
    "completion_tokens": 0,
    "total_tokens": 0,
}


def _inc_stat(key: str, delta: int = 1) -> None:
    with _STATS_LOCK:
        _STATS[key] = _STATS.get(key, 0) + delta


def _cfg() -> Dict[str, Any]:
    api_key = (
        os.getenv("EXTRACT_LLM_API_KEY")
        or os.getenv("CRITERES_LLM_API_KEY")
        or ""
    ).strip()
    base_url = (
        os.getenv("EXTRACT_LLM_BASE_URL")
        or os.getenv("CRITERES_LLM_BASE_URL")
        or "https://api.openai.com/v1"
    ).strip().rstrip("/")
    model = (
        os.getenv("EXTRACT_LLM_MODEL")
        or os.getenv("CRITERES_LLM_MODEL")
        or "gpt-4o-mini"
    ).strip()
    try:
        timeout = int(os.getenv("EXTRACT_LLM_TIMEOUT", "90"))
    except ValueError:
        timeout = 90
    try:
        max_retries = int(os.getenv("EXTRACT_LLM_MAX_RETRIES", "2"))
    except ValueError:
        max_retries = 2
    return {
        "api_key": api_key,
        "base_url": base_url,
        "model": model,
        "timeout": max(10, timeout),
        "max_retries": max(1, max_retries),
    }


def available() -> bool:
    """Retourne True si une clé API LLM est configurée."""
    return bool(_cfg()["api_key"])


def get_stats() -> Dict[str, int]:
    """Retourne une copie des compteurs d'appels et de tokens de la session."""
    with _STATS_LOCK:
        return dict(_STATS)


def _strip_json_fences(content: str) -> str:
    txt = (content or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json|JSON)?\s*", "", txt)
        txt = re.sub(r"\s*```$", "", txt).strip()
    return txt


def _reject_non_finite(val: str):
    raise ValueError(f"Non-finite JSON constant rejected: {val}")


def _parse_json_robust(content: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(content, str):
        return None
    cleaned = _strip_json_fences(content)
    if not cleaned:
        return None

    def _try_load(raw: str) -> Optional[Dict[str, Any]]:
        try:
            data = json.loads(raw, strict=True, parse_constant=_reject_non_finite)
            return data if isinstance(data, dict) else {"data": data}
        except (json.JSONDecodeError, ValueError):
            return None

    # 1. Essai strict direct (ne modifie jamais le contenu des chaînes valides)
    res = _try_load(cleaned)
    if res is not None:
        return res

    # 2. Extraction linéaire O(n) entre premier '{' et dernier '}' (anti-ReDoS)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    candidates = [cleaned]
    if start != -1 and end > start:
        candidates.append(cleaned[start : end + 1])

    for cand in candidates:
        res = _try_load(cand)
        if res is not None:
            return res
        # Réparation des virgules traînantes hors chaînes JSON (parseur léger)
        repaired = re.sub(r",(\s*[}\]])(?=(?:[^\"\\]|\\.|\"(?:[^\"\\]|\\.)*\")*$)", r"\1", cand)
        res = _try_load(repaired)
        if res is not None:
            return res
    return None


def _call_provider(
    cfg: Dict[str, Any],
    sys_msg: str,
    user: str,
) -> Optional[Dict[str, Any]]:
    url = f"{cfg['base_url']}/chat/completions"
    headers = {
        "Authorization": f"Bearer {cfg['api_key']}",
        "Content-Type": "application/json",
    }
    use_response_format = True
    max_attempts = max(1, int(cfg["max_retries"]))
    attempt = 0

    while attempt < max_attempts:
        attempt += 1
        payload: Dict[str, Any] = {
            "model": cfg["model"],
            "temperature": 0,
            "messages": [
                {"role": "system", "content": sys_msg},
                {"role": "user", "content": user},
            ],
        }
        if use_response_format:
            payload["response_format"] = {"type": "json_object"}

        _inc_stat("calls")
        try:
            resp = requests.post(
                url,
                headers=headers,
                json=payload,
                timeout=cfg["timeout"],
            )
        except requests.RequestException as exc:
            _inc_stat("errors")
            if attempt < max_attempts:
                _inc_stat("retries")
                time.sleep(min(2 ** attempt, 16))
                continue
            logger.warning("llm_client: échec réseau après %d essais (%s).", attempt, exc)
            return None

        # Repli sans `response_format` découplé du compteur de retries réseau
        if resp.status_code == 400 and use_response_format:
            use_response_format = False
            attempt -= 1
            _inc_stat("retries")
            logger.debug("llm_client: response_format refusé (400), repli sans contrainte.")
            continue

        if resp.status_code in (429, 500, 502, 503, 504):
            _inc_stat("errors")
            if attempt < max_attempts:
                _inc_stat("retries")
                delay = min(2 ** attempt, 20)
                logger.warning("llm_client: HTTP %s, nouvelle tentative dans %ds...", resp.status_code, delay)
                time.sleep(delay)
                continue
            logger.warning("llm_client: HTTP %s définitif.", resp.status_code)
            return None

        if resp.status_code >= 400:
            _inc_stat("errors")
            logger.warning("llm_client: HTTP %s (%s).", resp.status_code, resp.text[:300])
            return None

        try:
            body = resp.json()
        except ValueError:
            _inc_stat("errors")
            return None

        usage = body.get("usage") or {}
        with _STATS_LOCK:
            _STATS["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
            _STATS["completion_tokens"] += int(usage.get("completion_tokens") or 0)
            _STATS["total_tokens"] += int(usage.get("total_tokens") or 0)

        try:
            content = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            _inc_stat("errors")
            return None

        parsed = _parse_json_robust(content)
        if parsed is None:
            _inc_stat("errors")
            logger.warning("llm_client: JSON invalide retourné par le modèle.")
        return parsed

    return None


def chat_json(
    system: str,
    user: str,
    schema_hint: str = "",
) -> Optional[Dict[str, Any]]:
    """
    Appelle `{BASE_URL}/chat/completions` avec `temperature=0` et tente d'obtenir
    un objet JSON strict. Bascule sans `response_format` si le fournisseur renvoie 400.
    Effectue un backoff exponentiel sur 429 / 5xx / erreurs réseau, puis bascule
    vers `EXTRACT_LLM_FALLBACK_*` si configuré.
    """
    cfg = _cfg()
    if not cfg["api_key"]:
        logger.debug("llm_client: aucune clé API configurée.")
        return None

    sys_msg = system.strip()
    if schema_hint:
        sys_msg += f"\n\nSchéma JSON attendu :\n{schema_hint.strip()}"

    res = _call_provider(cfg, sys_msg, user)
    if res is not None:
        return res

    fb_key = os.getenv("EXTRACT_LLM_FALLBACK_API_KEY", "").strip()
    if fb_key:
        fb_cfg = {
            "api_key": fb_key,
            "base_url": (os.getenv("EXTRACT_LLM_FALLBACK_BASE_URL") or cfg["base_url"]).rstrip("/"),
            "model": (os.getenv("EXTRACT_LLM_FALLBACK_MODEL") or cfg["model"]).strip(),
            "timeout": cfg["timeout"],
            "max_retries": 1,
        }
        logger.warning("llm_client: bascule vers provider de secours (%s @ %s).", fb_cfg["model"], fb_cfg["base_url"])
        return _call_provider(fb_cfg, sys_msg, user)
    return None
