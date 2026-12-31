#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tests/test_pipeline_stress_100.py
=================================
Suite hermétique de stress-test et hook de vérification (>= 120 scénarios)
pour le pipeline ScrapperBF :
  1. Extraction LLM parallèle & thread-safety (30+ scénarios)
  2. Crash / interruption + reprise incrémentale & anti faux-succès (25+ scénarios)
  3. Cas limites d'identifiants de bulletins & année 2027 (25+ scénarios)
  4. Pannes R2, ci_state, traversal & résolution PDF (25+ scénarios)
  5. Synchronisation Supabase REST (retries, FK, PGRST204, étanchéité) (20+ scénarios)

Strictement hermétique : aucun appel LLM réel, aucun appel Supabase prod,
aucune modification de `marches_publics_burkina.db`.

Hook JSON écrit dans `logs/stress_test_hook.json` contenant :
  total_scenarios, passed, failed, errors, duration_seconds, status, timestamp_utc.

Usage :
    python tests/test_pipeline_stress_100.py
    python -m unittest tests/test_pipeline_stress_100.py -v
"""

from __future__ import annotations

import argparse
import datetime
import io
import json
import os
import random
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import requests

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import agent_extracteur_communiques as agent_com
import agent_extraction_md
import export_db_to_front as export_front
import extract_and_load_resultats as extract_res
import llm_client
import llm_extract_bulletin as llm_ext
import recuperer_nouveaux_pdf_quotidien as veille
import sync_bulletin_to_supabase as sync_sb
from backend import main as backend_main
from backend import r2_storage
from backend import routes_data
from scripts import ci_state

HOOK_PATH = ROOT / "logs" / "stress_test_hook.json"


# ---------------------------------------------------------------------------
# Hook de comptage et de reporting JSON réutilisable
# ---------------------------------------------------------------------------
class _StressHookTracker:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self.start_time = time.perf_counter()
            self.total_scenarios = 0
            self.passed = 0
            self.failed = 0
            self.errors = 0
            self.written = False

    def record(self, status: str) -> None:
        with self._lock:
            self.total_scenarios += 1
            if status == "pass":
                self.passed += 1
            elif status == "fail":
                self.failed += 1
            else:
                self.errors += 1

    def snapshot(self) -> dict:
        with self._lock:
            dur = round(time.perf_counter() - self.start_time, 4)
            ok = self.failed == 0 and self.errors == 0 and self.total_scenarios > 0
            return {
                "total_scenarios": self.total_scenarios,
                "passed": self.passed,
                "failed": self.failed,
                "errors": self.errors,
                "duration_seconds": dur,
                "status": "PASS" if ok else "FAIL",
                "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            }

    def write(self, path: Path = HOOK_PATH, payload: dict | None = None) -> dict:
        data = payload if payload is not None else self.snapshot()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        with self._lock:
            self.written = True
        return data


_TRACKER = _StressHookTracker()


def setUpModule() -> None:
    _TRACKER.reset()


def tearDownModule() -> None:
    # Ne réécrit pas si run_hook() a déjà écrit le snapshot final complet.
    if not _TRACKER.written and _TRACKER.total_scenarios > 0:
        _TRACKER.write(HOOK_PATH)


class _HookedTestCase(unittest.TestCase):
    """Enregistre chaque test ou scénario subTest dans _TRACKER."""

    def scenario(self, name: str, **kwargs):
        return _ScenarioCtx(self, name, **kwargs)

    def _run_without_scenarios(self) -> bool:
        return not getattr(self, "_used_scenario", False)

    def run(self, result=None):
        self._used_scenario = False
        if result is None:
            result = self.defaultTestResult()
        f_before = len(result.failures)
        e_before = len(result.errors)
        super().run(result)
        if self._run_without_scenarios():
            if len(result.errors) > e_before:
                _TRACKER.record("error")
            elif len(result.failures) > f_before:
                _TRACKER.record("fail")
            else:
                _TRACKER.record("pass")
        return result


class _ScenarioCtx:
    """Context manager combinant `subTest` et suivi de scénario pour le hook JSON."""

    def __init__(self, tc: _HookedTestCase, name: str, **kwargs):
        self._tc = tc
        self._name = name
        self._kwargs = kwargs
        self._sub = tc.subTest(scenario=name, **kwargs)

    def __enter__(self):
        self._tc._used_scenario = True
        return self._sub.__enter__()

    def __exit__(self, exc_type, exc_val, exc_tb):
        res = self._sub.__exit__(exc_type, exc_val, exc_tb)
        if exc_type is None:
            _TRACKER.record("pass")
        elif issubclass(exc_type, AssertionError):
            _TRACKER.record("fail")
        else:
            _TRACKER.record("error")
        return res


# ---------------------------------------------------------------------------
# Fakes / Helpers hermétiques
# ---------------------------------------------------------------------------
class _FakeHTTPResponse:
    def __init__(self, status_code: int, text: str = "", json_data=None, raise_json: bool = False):
        self.status_code = status_code
        self.text = text
        self._json = json_data if json_data is not None else {}
        self._raise_json = raise_json

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 300

    def json(self):
        if self._raise_json:
            raise ValueError("invalid json body")
        return self._json


class _FakeClientError(Exception):
    def __init__(self, code: str, message: str = "error"):
        super().__init__(f"{code}: {message}")
        self.response = {"Error": {"Code": code, "Message": message}}


def _reset_llm_stats() -> None:
    with llm_client._STATS_LOCK:
        for k in list(llm_client._STATS.keys()):
            llm_client._STATS[k] = 0


def _create_full_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS annonces_avis (
            id TEXT PRIMARY KEY,
            source_file TEXT,
            numero_bulletin TEXT,
            date_parution TEXT,
            date_parution_iso TEXT,
            pages TEXT,
            categorie_marche TEXT,
            type_procedure TEXT,
            reference_dossier TEXT,
            autorite_contractante TEXT,
            ministere_tutelle TEXT,
            objet_marche TEXT,
            allotissement_type TEXT,
            nombre_lots INTEGER,
            budget_previsionnel_fcfa INTEGER,
            garantie_soumission_fcfa INTEGER,
            cout_acquisition_dossier_fcfa INTEGER,
            source_financement TEXT,
            exercice_budgetaire TEXT,
            date_limite_depot TEXT,
            date_limite_depot_iso TEXT,
            heure_limite_depot TEXT,
            delai_execution_jours INTEGER,
            delai_validite_offres_jours INTEGER,
            lieu_depot_offres TEXT,
            date_heure_ouverture_plis TEXT,
            lieu_ouverture_plis TEXT,
            marche_reserve TEXT,
            qualifications_ou_agrement TEXT,
            criteres_eligibilite TEXT,
            contacts_renseignements TEXT,
            signataire_nom_fonction TEXT,
            remarque TEXT,
            secteur_activite TEXT,
            texte_integral TEXT,
            json_brut TEXT
        );

        CREATE TABLE IF NOT EXISTS detail_lots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            annonce_id TEXT,
            numero_lot TEXT,
            titre TEXT,
            description TEXT,
            montant_fcfa INTEGER,
            caution_fcfa INTEGER
        );

        CREATE TABLE IF NOT EXISTS resultats_marches (
            id TEXT PRIMARY KEY,
            bulletin TEXT,
            date_parution TEXT,
            date_iso TEXT,
            autorite_contractante TEXT,
            reference_dossier TEXT,
            annonce_avis_id TEXT,
            objet TEXT,
            secteur_activite TEXT,
            financement TEXT,
            date_depouillement TEXT,
            date_deliberation TEXT,
            nombre_lots INTEGER,
            budget_previsionnel_min_fcfa INTEGER,
            budget_previsionnel_max_fcfa INTEGER,
            source_file TEXT,
            json_brut TEXT,
            methode_selection TEXT,
            score_technique_min_requis REAL,
            decision_arcop_ref TEXT,
            est_rectificatif INTEGER,
            audit_statut TEXT
        );

        CREATE TABLE IF NOT EXISTS resultats_lots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            resultat_id TEXT,
            numero_lot INTEGER,
            intitule_lot TEXT,
            nombre_plis_recus INTEGER,
            budget_lot_min_fcfa INTEGER,
            budget_lot_max_fcfa INTEGER,
            moyenne_offres_fcfa INTEGER,
            borne_inf_basse_fcfa INTEGER,
            seuil_tolerance_5pct_fcfa INTEGER,
            borne_sup_elevee_fcfa INTEGER,
            attributaire_nom TEXT,
            montant_attribue_min_fcfa INTEGER,
            montant_attribue_max_fcfa INTEGER,
            delai_execution TEXT,
            est_infructueux INTEGER,
            motif_infructueux TEXT,
            contacts_entreprises TEXT,
            remarques_autorite TEXT,
            audit_statut TEXT
        );

        CREATE TABLE IF NOT EXISTS resultats_soumissionnaires (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            resultat_id TEXT,
            lot_id INTEGER,
            nom_soumissionnaire TEXT,
            nom_canonique TEXT,
            montant_lu_htva_min INTEGER,
            montant_lu_htva_max INTEGER,
            montant_lu_ttc_min INTEGER,
            montant_lu_ttc_max INTEGER,
            montant_corrige_htva_min INTEGER,
            montant_corrige_htva_max INTEGER,
            montant_corrige_ttc_min INTEGER,
            montant_corrige_ttc_max INTEGER,
            conformite TEXT,
            classement TEXT,
            rang_numerique INTEGER,
            est_attributaire INTEGER,
            observations_motifs TEXT
        );

        CREATE TABLE IF NOT EXISTS entreprises (
            nom_canonique TEXT PRIMARY KEY,
            nb_participations INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS communiques (
            id TEXT PRIMARY KEY,
            numero_bulletin TEXT,
            bulletin_num INTEGER,
            date_parution TEXT,
            date_parution_iso TEXT,
            texte_integral TEXT,
            source_file TEXT,
            type_communique TEXT,
            autorite_emetteur TEXT,
            reference_marche_lie TEXT,
            reference_normalisee TEXT,
            objet_marche TEXT,
            nouvelle_date_limite TEXT,
            nouvelle_heure_limite TEXT,
            ancienne_date TEXT,
            motif_action TEXT,
            signataire TEXT,
            statut_extraction TEXT
        );

        CREATE TABLE IF NOT EXISTS pipeline_bulletins (
            bulletin TEXT PRIMARY KEY,
            stage TEXT NOT NULL,
            avis INT DEFAULT 0,
            resultats INT DEFAULT 0,
            error TEXT,
            attempts INT DEFAULT 0,
            updated_at TEXT
        );
        """
    )


def _valid_avis_payload(ref_suffix: str = "001") -> dict:
    return {
        "est_communique": False,
        "reference_dossier": f"2026-{ref_suffix}/DG/PRM",
        "objet_marche": "Acquisition de fournitures de bureau",
        "autorite_contractante": "Direction Générale",
        "type_procedure": "Demande de prix",
        "categorie_marche": "Fournitures",
        "budget_previsionnel_fcfa": 15_000_000,
        "garantie_soumission_fcfa": 300_000,
        "nombre_lots": 1,
        "date_limite_depot": "20/01/2027",
        "date_limite_depot_iso": "2027-01-20",
        "heure_limite_depot": "09:00",
        "lieu_depot_offres": "Secrétariat de la PRM",
        "date_heure_ouverture_plis": "20/01/2027 à 09h30",
        "delai_execution_jours": 30,
        "lots": [{"numero_lot": "Lot 1", "titre": "Fournitures", "montant_fcfa": 15_000_000}],
    }


def _valid_res_payload(label: str = "u001") -> dict:
    return {
        "marche": {
            "reference_dossier": f"2026-{label}/PRM",
            "objet": f"Travaux lot {label}",
            "autorite_contractante": "Mairie Centrale",
            "secteur_activite": "BTP",
        },
        "lots": [
            {
                "numero_lot": 1,
                "intitule_lot": f"Lot 1 {label}",
                "attributaire_nom": f"ENT_{label.upper()}",
                "montant_attribue_min_fcfa": 5_000_000,
                "montant_attribue_max_fcfa": 5_000_000,
                "est_infructueux": False,
                "soumissionnaires": [
                    {
                        "nom_soumissionnaire": f"ENT_{label.upper()}",
                        "montant_lu_ttc_min": 5_000_000,
                        "est_attributaire": True,
                        "rang_numerique": 1,
                    }
                ],
            }
        ],
    }


_AVIS_TEXT = (
    "Avis de demande de prix pour l'acquisition de fournitures de bureau au profit de la Direction Générale. "
    "Lot unique. Montant prévisionnel : 15 000 000 FCFA TTC. "
    "Les offres devront être remises au Secrétariat de la PRM avant le 20/01/2027 à 09h00."
)


class _FaultInjectingConn:
    """Wrapper SQLite qui lève une RuntimeError après N commits (simulation de crash)."""

    def __init__(self, real_conn: sqlite3.Connection, fail_on_commit: int):
        self._real = real_conn
        self._fail_on = fail_on_commit
        self.commits = 0

    def execute(self, *args, **kwargs):
        return self._real.execute(*args, **kwargs)

    def commit(self):
        self.commits += 1
        if self.commits == self._fail_on:
            raise RuntimeError(f"Simulated crash at commit #{self.commits}")
        return self._real.commit()

    def rollback(self):
        return self._real.rollback()

    def close(self):
        return self._real.close()

    @property
    def row_factory(self):
        return self._real.row_factory

    @row_factory.setter
    def row_factory(self, val):
        self._real.row_factory = val

    def __getattr__(self, name):
        return getattr(self._real, name)


# ===========================================================================
# 1. EXTRACTION LLM PARALLÈLE & CLIENT (34 scénarios)
# ===========================================================================
class Test01LLMParallelAndClient(_HookedTestCase):
    def test_cfg_defaults_and_env_overrides(self):
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("EXTRACT_LLM_TIMEOUT", "EXTRACT_LLM_MAX_RETRIES", "EXTRACT_LLM_WORKERS")
        }
        with patch.dict(os.environ, clean_env, clear=True):
            cfg = llm_client._cfg()
            with self.scenario("cfg_default_timeout_90"):
                self.assertEqual(cfg["timeout"], 90)
            with self.scenario("cfg_default_max_retries_2"):
                self.assertEqual(cfg["max_retries"], 2)
            with self.scenario("cfg_default_workers_4"):
                self.assertEqual(llm_ext._get_llm_workers(), 4)

        with patch.dict(os.environ, {"EXTRACT_LLM_TIMEOUT": "120", "EXTRACT_LLM_MAX_RETRIES": "4", "EXTRACT_LLM_WORKERS": "8"}):
            cfg2 = llm_client._cfg()
            with self.scenario("cfg_override_timeout_120"):
                self.assertEqual(cfg2["timeout"], 120)
            with self.scenario("cfg_override_max_retries_4"):
                self.assertEqual(cfg2["max_retries"], 4)
            with self.scenario("cfg_override_workers_8"):
                self.assertEqual(llm_ext._get_llm_workers(), 8)

        with patch.dict(os.environ, {"EXTRACT_LLM_TIMEOUT": "abc", "EXTRACT_LLM_MAX_RETRIES": "xyz", "EXTRACT_LLM_WORKERS": "bad"}):
            cfg3 = llm_client._cfg()
            with self.scenario("cfg_invalid_timeout_fallback_90"):
                self.assertEqual(cfg3["timeout"], 90)
            with self.scenario("cfg_invalid_retries_fallback_2"):
                self.assertEqual(cfg3["max_retries"], 2)
            with self.scenario("cfg_invalid_workers_fallback_4"):
                self.assertEqual(llm_ext._get_llm_workers(), 4)

        with patch.dict(os.environ, {"EXTRACT_LLM_TIMEOUT": "1", "EXTRACT_LLM_MAX_RETRIES": "0", "EXTRACT_LLM_WORKERS": "0"}):
            cfg4 = llm_client._cfg()
            with self.scenario("cfg_clamp_min_timeout_10"):
                self.assertEqual(cfg4["timeout"], 10)
            with self.scenario("cfg_clamp_min_retries_1"):
                self.assertEqual(cfg4["max_retries"], 1)
            with self.scenario("cfg_clamp_min_workers_1"):
                self.assertEqual(llm_ext._get_llm_workers(), 1)

    def test_http_error_codes_and_402_no_retry(self):
        env = {"EXTRACT_LLM_API_KEY": "fake-key", "EXTRACT_LLM_MAX_RETRIES": "2"}
        ok_resp = _FakeHTTPResponse(
            200,
            json_data={"choices": [{"message": {"content": '{"ok": true}'}}], "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}},
        )

        # Transient codes that retry & recover
        for code in (429, 500, 502, 503, 504):
            with self.scenario(f"llm_http_{code}_retry_recover", code=code):
                _reset_llm_stats()
                with patch.dict(os.environ, env, clear=False), \
                     patch("time.sleep"), \
                     patch("requests.post", side_effect=[_FakeHTTPResponse(code, f"err {code}"), ok_resp]) as mp:
                    res = llm_client.chat_json("sys", "usr")
                self.assertEqual(res, {"ok": True})
                self.assertEqual(mp.call_count, 2)
                self.assertEqual(llm_client.get_stats()["retries"], 1)

        # 402 quota exhausted -> immediate None without retry
        with self.scenario("llm_http_402_quota_no_retry"):
            _reset_llm_stats()
            with patch.dict(os.environ, env, clear=False), \
                 patch("time.sleep") as m_sleep, \
                 patch("requests.post", return_value=_FakeHTTPResponse(402, "insufficient quota")) as mp:
                res = llm_client.chat_json("sys", "usr")
            self.assertIsNone(res)
            self.assertEqual(mp.call_count, 1)
            m_sleep.assert_not_called()
            self.assertEqual(llm_client.get_stats()["errors"], 1)

        # 400 response_format fallback
        with self.scenario("llm_http_400_response_format_fallback"):
            _reset_llm_stats()
            with patch.dict(os.environ, env, clear=False), \
                 patch("requests.post", side_effect=[_FakeHTTPResponse(400, "response_format unsupported"), ok_resp]) as mp:
                res = llm_client.chat_json("sys", "usr")
            self.assertEqual(res, {"ok": True})
            self.assertEqual(mp.call_count, 2)
            self.assertNotIn("response_format", mp.call_args_list[1].kwargs["json"])

    def test_partial_timeouts_and_network_errors(self):
        env = {"EXTRACT_LLM_API_KEY": "fake-key", "EXTRACT_LLM_MAX_RETRIES": "2"}
        ok_resp = _FakeHTTPResponse(
            200,
            json_data={"choices": [{"message": {"content": '{"status": "recovered"}'}}]},
        )
        with self.scenario("llm_timeout_retry_recover"):
            with patch.dict(os.environ, env, clear=False), \
                 patch("time.sleep"), \
                 patch("requests.post", side_effect=[requests.Timeout("read timeout"), ok_resp]) as mp:
                res = llm_client.chat_json("sys", "usr")
            self.assertEqual(res, {"status": "recovered"})
            self.assertEqual(mp.call_count, 2)

        with self.scenario("llm_timeout_exhausted_returns_none"):
            with patch.dict(os.environ, env, clear=False), \
                 patch("time.sleep"), \
                 patch("requests.post", side_effect=requests.Timeout("hard timeout")) as mp:
                res = llm_client.chat_json("sys", "usr")
            self.assertIsNone(res)
            self.assertEqual(mp.call_count, 2)

        with self.scenario("llm_connection_error_retry_recover"):
            with patch.dict(os.environ, env, clear=False), \
                 patch("time.sleep"), \
                 patch("requests.post", side_effect=[requests.ConnectionError("reset"), ok_resp]) as mp:
                res = llm_client.chat_json("sys", "usr")
            self.assertEqual(res, {"status": "recovered"})
            self.assertEqual(mp.call_count, 2)

    def test_json_parsing_and_malformed_responses(self):
        cases = [
            ("json_empty_string", "", None),
            ("json_whitespace", "   \n\t  ", None),
            ("json_truncated", '{"reference_dossier": "2026-001", "lots": [', None),
            ("json_prose_only", "Je ne peux pas extraire ce texte.", None),
            ("json_fence_lowercase", '```json\n{"a": 1, "b": "ok"}\n```', {"a": 1, "b": "ok"}),
            ("json_fence_uppercase", '```JSON\n{"a": 2}\n```', {"a": 2}),
            ("json_trailing_commas", '{"a": 1, "items": [1, 2, ], }', {"a": 1, "items": [1, 2]}),
            ("json_embedded_in_prose", 'Voici le JSON :\n{"x": 42}\nMerci.', {"x": 42}),
        ]
        for name, raw, expected in cases:
            with self.scenario(name):
                self.assertEqual(llm_client._parse_json_robust(raw), expected)

        env = {"EXTRACT_LLM_API_KEY": "fake-key", "EXTRACT_LLM_MAX_RETRIES": "1"}
        with self.scenario("llm_invalid_http_json_body"):
            with patch.dict(os.environ, env, clear=False), \
                 patch("requests.post", return_value=_FakeHTTPResponse(200, raise_json=True)):
                self.assertIsNone(llm_client.chat_json("sys", "usr"))

        with self.scenario("llm_missing_choices_key"):
            with patch.dict(os.environ, env, clear=False), \
                 patch("requests.post", return_value=_FakeHTTPResponse(200, json_data={})):
                self.assertIsNone(llm_client.chat_json("sys", "usr"))

        with self.scenario("llm_empty_message_content"):
            with patch.dict(os.environ, env, clear=False), \
                 patch("requests.post", return_value=_FakeHTTPResponse(200, json_data={"choices": [{"message": {"content": ""}}]})):
                self.assertIsNone(llm_client.chat_json("sys", "usr"))

    def test_stats_thread_safety_under_high_concurrency(self):
        with self.scenario("llm_stats_thread_safety_320_calls"):
            _reset_llm_stats()
            n_threads = 32
            calls_per_thread = 10
            total_calls = n_threads * calls_per_thread
            env = {"EXTRACT_LLM_API_KEY": "fake-key", "EXTRACT_LLM_MAX_RETRIES": "1"}

            def _fake_post(*args, **kwargs):
                time.sleep(random.uniform(0.0, 0.002))
                return _FakeHTTPResponse(
                    200,
                    json_data={
                        "choices": [{"message": {"content": '{"v": 1}'}}],
                        "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
                    },
                )

            def _worker(_idx: int):
                for _ in range(calls_per_thread):
                    r = llm_client.chat_json("sys", "usr")
                    assert r == {"v": 1}

            with patch.dict(os.environ, env, clear=False), patch("requests.post", side_effect=_fake_post):
                with ThreadPoolExecutor(max_workers=n_threads) as ex:
                    list(ex.map(_worker, range(n_threads)))

            st = llm_client.get_stats()
            self.assertEqual(st["calls"], total_calls)
            self.assertEqual(st["prompt_tokens"], total_calls * 11)
            self.assertEqual(st["completion_tokens"], total_calls * 7)
            self.assertEqual(st["total_tokens"], total_calls * 18)
            self.assertEqual(st["errors"], 0)

    def test_parallel_avis_extraction_random_latency_mixed_outcomes(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        _create_full_schema(conn)
        for idx in range(1, 5):
            conn.execute(
                "INSERT INTO annonces_avis (id, numero_bulletin, date_parution, texte_integral, remarque) VALUES (?, 'Quotidien N°4800', '10/12/2026', ?, '')",
                (f"Quotidien_N4800_avis_{idx:03d}", _AVIS_TEXT),
            )
        conn.commit()

        def _fake_chat(system, user, schema_hint=""):
            time.sleep(random.uniform(0.001, 0.015))
            if "avis_001" in user:
                return _valid_avis_payload("001")
            if "avis_002" in user:
                return None  # timeout / failure
            if "avis_003" in user:
                return None  # 402 quota
            if "avis_004" in user:
                return _valid_avis_payload("004")
            return None

        stats = {"avis_updated": 0, "avis_skipped": 0, "avis_routed_communiques": 0, "anomalies": []}
        with patch.dict(os.environ, {"EXTRACT_LLM_WORKERS": "4"}), \
             patch.object(llm_ext.llm_client, "chat_json", side_effect=_fake_chat):
            llm_ext._extract_avis_for_bulletin(conn, "4800", force=True, stats=stats)

        with self.scenario("parallel_avis_2_updated"):
            self.assertEqual(stats["avis_updated"], 2)
        with self.scenario("parallel_avis_2_anomalies"):
            self.assertEqual(len(stats["anomalies"]), 2)
        with self.scenario("parallel_avis_db_tagged_valide"):
            rows = conn.execute("SELECT id, remarque FROM annonces_avis ORDER BY id").fetchall()
            self.assertIn("[VALIDE_AUTO_LLM]", rows[0]["remarque"])
            self.assertIn("[VALIDE_AUTO_LLM]", rows[3]["remarque"])
        with self.scenario("parallel_avis_failed_rows_unmodified"):
            rows = conn.execute("SELECT id, remarque FROM annonces_avis ORDER BY id").fetchall()
            self.assertEqual(rows[1]["remarque"], "")
            self.assertEqual(rows[2]["remarque"], "")
        conn.close()


# ===========================================================================
# 2. CRASH / INTERRUPTION + REPRISE & ANTI FAUX-SUCCÈS (26 scénarios)
# ===========================================================================
class Test02CrashResumeAndGuards(_HookedTestCase):
    def test_incremental_commit_avis_survives_mid_run_crash(self):
        for fail_at in (2, 3, 4):
            with self.scenario(f"avis_incremental_commit_crash_at_{fail_at}", fail_at=fail_at):
                with tempfile.TemporaryDirectory() as tmp:
                    db_path = Path(tmp) / "crash_avis.db"
                    logs_dir = Path(tmp) / "logs"
                    con = sqlite3.connect(db_path)
                    _create_full_schema(con)
                    for i in range(1, 5):
                        con.execute(
                            "INSERT INTO annonces_avis (id, numero_bulletin, date_parution, date_parution_iso, texte_integral, remarque) VALUES (?, 'Quotidien N°4810', '10/12/2026', '2026-12-10', ?, '')",
                            (f"Quotidien_N4810_avis_{i:03d}", _AVIS_TEXT),
                        )
                    con.commit()
                    con.close()

                    real_connect = sqlite3.connect

                    def _wrapped(*args, **kwargs):
                        return _FaultInjectingConn(real_connect(*args, **kwargs), fail_on_commit=fail_at)

                    with patch.object(llm_ext, "LOGS_DIR", logs_dir), \
                         patch.dict(os.environ, {"EXTRACT_LLM_WORKERS": "1"}), \
                         patch.object(llm_ext.sqlite3, "connect", side_effect=_wrapped), \
                         patch.object(llm_ext.llm_client, "available", return_value=True), \
                         patch.object(llm_ext.llm_client, "chat_json", side_effect=[_valid_avis_payload(f"{i:03d}") for i in range(1, 5)]):
                        with self.assertRaises(RuntimeError):
                            llm_ext.extract_bulletin("4810", db_path=db_path)

                    # Re-open cleanly to prove committed rows survived rollback
                    chk = sqlite3.connect(db_path)
                    done = chk.execute(
                        "SELECT COUNT(*) FROM annonces_avis WHERE remarque LIKE '%[VALIDE_AUTO_LLM]%'"
                    ).fetchone()[0]
                    chk.close()
                    self.assertEqual(done, fail_at - 1)

        # Verify extract_hook.json records status="error" on crash
        with self.scenario("avis_crash_writes_error_hook"):
            with tempfile.TemporaryDirectory() as tmp:
                db_path = Path(tmp) / "crash_hook.db"
                logs_dir = Path(tmp) / "logs"
                con = sqlite3.connect(db_path)
                _create_full_schema(con)
                con.execute(
                    "INSERT INTO annonces_avis (id, numero_bulletin, texte_integral, remarque) VALUES ('Quotidien_N4811_avis_001', 'Quotidien N°4811', ?, '')",
                    (_AVIS_TEXT,),
                )
                con.commit()
                con.close()
                with patch.object(llm_ext, "LOGS_DIR", logs_dir), \
                     patch.object(llm_ext.llm_client, "available", return_value=True), \
                     patch.object(llm_ext, "_extract_avis_for_bulletin", side_effect=RuntimeError("boom")):
                    with self.assertRaises(RuntimeError):
                        llm_ext.extract_bulletin("4811", db_path=db_path)
                hook = json.loads((logs_dir / "extract_hook.json").read_text(encoding="utf-8"))
                self.assertEqual(hook["status"], "error")
                self.assertIn("boom", hook["error"])

        with self.scenario("avis_crash_second_pass_no_loss"):
            with tempfile.TemporaryDirectory() as tmp:
                db_path = Path(tmp) / "resume_avis.db"
                logs_dir = Path(tmp) / "logs"
                con = sqlite3.connect(db_path)
                _create_full_schema(con)
                for i in range(1, 4):
                    con.execute(
                        "INSERT INTO annonces_avis (id, numero_bulletin, date_parution, date_parution_iso, texte_integral, remarque) VALUES (?, 'Quotidien N°4812', '10/12/2026', '2026-12-10', ?, '')",
                        (f"Quotidien_N4812_avis_{i:03d}", _AVIS_TEXT),
                    )
                con.commit()
                con.close()

                real_connect = sqlite3.connect

                def _crash_at_2(*args, **kwargs):
                    return _FaultInjectingConn(real_connect(*args, **kwargs), fail_on_commit=2)

                with patch.object(llm_ext, "LOGS_DIR", logs_dir), \
                     patch.dict(os.environ, {"EXTRACT_LLM_WORKERS": "1"}), \
                     patch.object(llm_ext.sqlite3, "connect", side_effect=_crash_at_2), \
                     patch.object(llm_ext.llm_client, "available", return_value=True), \
                     patch.object(llm_ext.llm_client, "chat_json", side_effect=[_valid_avis_payload("001"), _valid_avis_payload("002"), _valid_avis_payload("003")]):
                    with self.assertRaises(RuntimeError):
                        llm_ext.extract_bulletin("4812", db_path=db_path)

                # Second pass resumes only remaining 2 avis
                with patch.object(llm_ext, "LOGS_DIR", logs_dir), \
                     patch.dict(os.environ, {"EXTRACT_LLM_WORKERS": "1"}), \
                     patch.object(llm_ext.llm_client, "available", return_value=True), \
                     patch.object(llm_ext.llm_client, "chat_json", side_effect=[_valid_avis_payload("002"), _valid_avis_payload("003")]):
                    rep = llm_ext.extract_bulletin("4812", db_path=db_path)

                chk = sqlite3.connect(db_path)
                done = chk.execute(
                    "SELECT COUNT(*) FROM annonces_avis WHERE remarque LIKE '%[VALIDE_AUTO_LLM]%'"
                ).fetchone()[0]
                chk.close()
                self.assertEqual(rep["avis_skipped"], 1)
                self.assertEqual(rep["avis_updated"], 2)
                self.assertEqual(done, 3)

    def test_incremental_commit_resultats_survives_mid_run_crash(self):
        for fail_at in (2, 3):
            with self.scenario(f"res_incremental_commit_crash_at_{fail_at}", fail_at=fail_at):
                with tempfile.TemporaryDirectory() as tmp:
                    db_path = Path(tmp) / "crash_res.db"
                    md_dir = Path(tmp) / "resultats_decoupes_md" / "2026" / "en_attente"
                    md_dir.mkdir(parents=True)
                    for i in range(1, 4):
                        (md_dir / f"N4820_RES_u{i:03d}_d01_lot1_p01.md").write_text(f"Resultat {i} texte", encoding="utf-8")

                    con = sqlite3.connect(db_path)
                    _create_full_schema(con)
                    con.commit()
                    fault_con = _FaultInjectingConn(con, fail_on_commit=fail_at)
                    stats = {"resultats_updated": 0, "resultats_skipped": 0, "anomalies": []}

                    with patch.object(llm_ext, "BASE_DIR", Path(tmp)), \
                         patch.dict(os.environ, {"EXTRACT_LLM_WORKERS": "1"}), \
                         patch.object(llm_ext.llm_client, "chat_json", side_effect=[_valid_res_payload(f"u{i:03d}") for i in range(1, 4)]):
                        with self.assertRaises(RuntimeError):
                            llm_ext._extract_resultats_for_bulletin(fault_con, "4820", force=True, stats=stats)
                    con.close()

                    chk = sqlite3.connect(db_path)
                    n_res = chk.execute("SELECT COUNT(*) FROM resultats_marches").fetchone()[0]
                    n_lots = chk.execute("SELECT COUNT(*) FROM resultats_lots").fetchone()[0]
                    n_soum = chk.execute("SELECT COUNT(*) FROM resultats_soumissionnaires").fetchone()[0]
                    chk.close()
                    self.assertEqual(n_res, fail_at - 1)
                    self.assertEqual(n_lots, fail_at - 1)
                    self.assertEqual(n_soum, fail_at - 1)

        with self.scenario("res_incremental_commit_preserves_lot_soum_fk"):
            with tempfile.TemporaryDirectory() as tmp:
                db_path = Path(tmp) / "fk_res.db"
                md_dir = Path(tmp) / "resultats_decoupes_md" / "2026" / "en_attente"
                md_dir.mkdir(parents=True)
                (md_dir / "N4821_RES_u001_p01.md").write_text("Res 1", encoding="utf-8")
                con = sqlite3.connect(db_path)
                con.row_factory = sqlite3.Row
                _create_full_schema(con)
                stats = {"resultats_updated": 0, "resultats_skipped": 0, "anomalies": []}
                with patch.object(llm_ext, "BASE_DIR", Path(tmp)), \
                     patch.object(llm_ext.llm_client, "chat_json", return_value=_valid_res_payload("u001")):
                    llm_ext._extract_resultats_for_bulletin(con, "4821", force=False, stats=stats)
                row = con.execute(
                    "SELECT r.id, l.id AS lid, s.lot_id FROM resultats_marches r "
                    "JOIN resultats_lots l ON l.resultat_id = r.id "
                    "JOIN resultats_soumissionnaires s ON s.lot_id = l.id"
                ).fetchone()
                con.close()
                self.assertIsNotNone(row)
                self.assertEqual(row["lid"], row["lot_id"])

        with self.scenario("res_old_legacy_id_purged_only_after_update"):
            with tempfile.TemporaryDirectory() as tmp:
                md_dir = Path(tmp) / "resultats_decoupes_md" / "2026" / "en_attente"
                md_dir.mkdir(parents=True)
                (md_dir / "N4822_RES_u001_p01.md").write_text("Res 1", encoding="utf-8")
                con = sqlite3.connect(":memory:")
                con.row_factory = sqlite3.Row
                _create_full_schema(con)
                con.execute("INSERT INTO resultats_marches (id, bulletin, audit_statut) VALUES ('Quotidien_N_4822_res_001', 'Quotidien N°4822', 'BRUT')")
                stats = {"resultats_updated": 0, "resultats_skipped": 0, "anomalies": []}
                with patch.object(llm_ext, "BASE_DIR", Path(tmp)), \
                     patch.object(llm_ext.llm_client, "chat_json", return_value=_valid_res_payload("u001")):
                    llm_ext._extract_resultats_for_bulletin(con, "4822", force=False, stats=stats)
                old_cnt = con.execute("SELECT COUNT(*) FROM resultats_marches WHERE id = 'Quotidien_N_4822_res_001'").fetchone()[0]
                new_cnt = con.execute("SELECT COUNT(*) FROM resultats_marches WHERE id = 'RES_N4822_u001'").fetchone()[0]
                con.close()
                self.assertEqual(old_cnt, 0)
                self.assertEqual(new_cnt, 1)

    def test_resultats_skip_by_unit_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            md_dir = Path(tmp) / "resultats_decoupes_md" / "2026" / "en_attente"
            md_dir.mkdir(parents=True)
            for i in range(1, 6):
                (md_dir / f"N4830_RES_u{i:03d}_p01.md").write_text(f"Unit {i}", encoding="utf-8")

            con = sqlite3.connect(":memory:")
            con.row_factory = sqlite3.Row
            _create_full_schema(con)
            con.execute("INSERT INTO resultats_marches (id, bulletin, objet, audit_statut) VALUES ('RES_N4830_u001', 'Quotidien N°4830', 'Auto OK', 'VALIDE_AUTO_LLM')")
            con.execute("INSERT INTO resultats_marches (id, bulletin, objet, audit_statut) VALUES ('RES_N4830_u002', 'Quotidien N°4830', 'Certif OK', 'VALIDE_CERTIFIE_COGNITIF')")
            con.execute("INSERT INTO resultats_marches (id, bulletin, objet, audit_statut) VALUES ('RES_N4830_u003', 'Quotidien N°4830', 'Brut', 'BRUT')")
            # u004 missing
            con.execute("INSERT INTO resultats_marches (id, bulletin, objet, audit_statut) VALUES ('RES_N4830_u005', 'Quotidien N°4830', 'Err', 'ERREUR')")
            con.commit()

            called_units = []

            def _fake_chat(sys_p, usr_p, schema_hint=""):
                for tag in ("u001", "u002", "u003", "u004", "u005"):
                    if tag in usr_p:
                        called_units.append(tag)
                        return _valid_res_payload(tag)
                return None

            stats = {"resultats_updated": 0, "resultats_skipped": 0, "anomalies": []}
            with patch.object(llm_ext, "BASE_DIR", Path(tmp)), \
                 patch.dict(os.environ, {"EXTRACT_LLM_WORKERS": "1"}), \
                 patch.object(llm_ext.llm_client, "chat_json", side_effect=_fake_chat):
                llm_ext._extract_resultats_for_bulletin(con, "4830", force=False, stats=stats)

            with self.scenario("res_skip_valide_auto_llm"):
                self.assertNotIn("u001", called_units)
            with self.scenario("res_skip_valide_certifie_cognitif"):
                self.assertNotIn("u002", called_units)
            with self.scenario("res_rerun_brut"):
                self.assertIn("u003", called_units)
            with self.scenario("res_extract_missing"):
                self.assertIn("u004", called_units)
            with self.scenario("res_rerun_erreur"):
                self.assertIn("u005", called_units)
            with self.scenario("res_resume_no_duplicates_and_exact_counts"):
                self.assertEqual(stats["resultats_skipped"], 2)
                self.assertEqual(stats["resultats_updated"], 3)
                total = con.execute("SELECT COUNT(*) FROM resultats_marches").fetchone()[0]
                self.assertEqual(total, 5)
            con.close()

    def test_avis_skip_force_and_communique_routing(self):
        con = sqlite3.connect(":memory:")
        con.row_factory = sqlite3.Row
        _create_full_schema(con)
        con.execute("INSERT INTO annonces_avis (id, numero_bulletin, texte_integral, remarque) VALUES ('Quotidien_N4840_avis_001', 'Quotidien N°4840', ?, '[VALIDE_AUTO_LLM]')", (_AVIS_TEXT,))
        con.execute("INSERT INTO annonces_avis (id, numero_bulletin, texte_integral, remarque) VALUES ('Quotidien_N4840_avis_002', 'Quotidien N°4840', ?, '[VALIDE_CERTIFIE_COGNITIF]')", (_AVIS_TEXT,))
        con.execute("INSERT INTO annonces_avis (id, numero_bulletin, texte_integral, remarque) VALUES ('Quotidien_N4840_avis_003', 'Quotidien N°4840', ?, 'Vérifié conforme')", (_AVIS_TEXT,))
        con.execute("INSERT INTO annonces_avis (id, numero_bulletin, texte_integral, remarque) VALUES ('Quotidien_N4840_avis_004', 'Quotidien N°4840', ?, '')", (_AVIS_TEXT,))
        con.commit()

        stats = {"avis_updated": 0, "avis_skipped": 0, "avis_routed_communiques": 0, "anomalies": []}
        with patch.object(llm_ext.llm_client, "chat_json", return_value=_valid_avis_payload("004")) as mc:
            llm_ext._extract_avis_for_bulletin(con, "4840", force=False, stats=stats)

        with self.scenario("avis_skip_valide_auto_llm"):
            self.assertEqual(stats["avis_skipped"], 3)
        with self.scenario("avis_skip_certifie_and_verifie"):
            self.assertEqual(mc.call_count, 1)
        with self.scenario("avis_only_pending_updated"):
            self.assertEqual(stats["avis_updated"], 1)

        stats2 = {"avis_updated": 0, "avis_skipped": 0, "avis_routed_communiques": 0, "anomalies": []}
        with patch.object(llm_ext.llm_client, "chat_json", return_value=_valid_avis_payload("999")) as mc2:
            llm_ext._extract_avis_for_bulletin(con, "4840", force=True, stats=stats2)
        with self.scenario("avis_force_reextracts_all_4"):
            self.assertEqual(mc2.call_count, 4)
            self.assertEqual(stats2["avis_updated"], 4)

        # Communique routing removes from annonces_avis and detail_lots
        con.execute("INSERT INTO annonces_avis (id, numero_bulletin, texte_integral, remarque) VALUES ('Quotidien_N4841_avis_001', 'Quotidien N°4841', ?, '')", (_AVIS_TEXT,))
        con.execute("INSERT INTO detail_lots (annonce_id, numero_lot, titre) VALUES ('Quotidien_N4841_avis_001', 'Lot 1', 'Faux lot')")
        con.commit()
        stats3 = {"avis_updated": 0, "avis_skipped": 0, "avis_routed_communiques": 0, "anomalies": []}
        com_payload = {"est_communique": True, "type_communique": "Prorogation", "objet_marche": "Report"}
        with patch.object(llm_ext.llm_client, "chat_json", return_value=com_payload):
            llm_ext._extract_avis_for_bulletin(con, "4841", force=True, stats=stats3)
        with self.scenario("communique_routed_out_of_avis"):
            self.assertEqual(con.execute("SELECT COUNT(*) FROM annonces_avis WHERE id = 'Quotidien_N4841_avis_001'").fetchone()[0], 0)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM communiques WHERE id = 'COM_FROM_Quotidien_N4841_avis_001'").fetchone()[0], 1)
        with self.scenario("communique_routing_removes_orphan_lots"):
            self.assertEqual(con.execute("SELECT COUNT(*) FROM detail_lots WHERE annonce_id = 'Quotidien_N4841_avis_001'").fetchone()[0], 0)
        con.close()

    def test_anti_false_success_guard_in_veille(self):
        cases = [
            ("guard_blocks_0_0_with_anomalies", {"skipped_no_llm": False, "avis_updated": 0, "avis_skipped": 0, "resultats_updated": 0, "resultats_skipped": 0, "anomalies": [{"id": "x", "reason": "402"}]}, False, "failed"),
            ("guard_allows_skipped_no_llm", {"skipped_no_llm": True, "avis_updated": 0, "avis_skipped": 0, "resultats_updated": 0, "resultats_skipped": 0, "anomalies": [{"id": "x", "reason": "err"}]}, True, "synced"),
            ("guard_allows_partial_avis_ok", {"skipped_no_llm": False, "avis_updated": 1, "avis_skipped": 0, "resultats_updated": 0, "resultats_skipped": 0, "anomalies": [{"id": "x", "reason": "err"}]}, True, "synced"),
            ("guard_allows_partial_res_ok", {"skipped_no_llm": False, "avis_updated": 0, "avis_skipped": 0, "resultats_updated": 1, "resultats_skipped": 0, "anomalies": [{"id": "x", "reason": "err"}]}, True, "synced"),
            ("guard_allows_empty_no_anomalies", {"skipped_no_llm": False, "avis_updated": 0, "avis_skipped": 0, "resultats_updated": 0, "resultats_skipped": 0, "anomalies": []}, True, "synced"),
        ]
        for name, report, expected_ok, expected_stage in cases:
            with self.scenario(name):
                recorded = []
                with patch.object(veille, "executer_script_pipeline", return_value=True), \
                     patch.object(veille, "_r2_upload_md"), \
                     patch.object(veille, "_redater_communiques_du_bulletin"), \
                     patch.object(veille, "_notifier_admins_anomalies_llm"), \
                     patch.object(veille, "_record_bulletin_state", side_effect=lambda b, st, **kw: recorded.append(st)), \
                     patch("extract_criteres_llm.extract_for_bulletin"), \
                     patch("llm_extract_bulletin.extract_bulletin", return_value=report), \
                     patch("sync_bulletin_to_supabase.sync_bulletin", return_value=0):
                    ok = veille.traiter_nouveau_bulletin("4850", Path("fake.pdf"), datetime.date(2026, 12, 30))
                self.assertIs(ok, expected_ok)
                self.assertEqual(recorded[-1], expected_stage)


# ===========================================================================
# 3. IDENTIFIANTS LIMITES & ANNÉE 2027 (28 scénarios)
# ===========================================================================
class Test03BulletinIdsAnd2027(_HookedTestCase):
    def test_normalize_bulletin_key_variants(self):
        cases = [
            ("4565", "4565"),
            ("4565-4566", "4565_4566"),
            ("4552", "4552"),
            ("4552_bis", "4552_bis"),
            ("4552 (bis)", "4552_bis"),
            ("4560_4561", "4560_4561"),
        ]
        for raw, expected in cases:
            with self.scenario(f"norm_key_{raw}"):
                self.assertEqual(agent_com._normalize_bulletin_key(raw), expected)

    def test_bulletin_exact_variants_isolation(self):
        v_4552 = set(llm_ext._bulletin_exact_variants("4552"))
        v_4552_bis = set(llm_ext._bulletin_exact_variants("4552_bis"))
        v_4552_paren = set(llm_ext._bulletin_exact_variants("4552 (bis)"))
        v_45520 = set(llm_ext._bulletin_exact_variants("45520"))
        v_4565 = set(llm_ext._bulletin_exact_variants("4565"))
        v_4565_66 = set(llm_ext._bulletin_exact_variants("4565-4566"))
        v_4560_61 = set(llm_ext._bulletin_exact_variants("4560_4561"))

        with self.scenario("variants_4552_excludes_bis"):
            self.assertTrue(v_4552.isdisjoint(v_4552_bis))
        with self.scenario("variants_4552_excludes_45520"):
            self.assertTrue(v_4552.isdisjoint(v_45520))
        with self.scenario("variants_4552_bis_equals_paren"):
            self.assertEqual(v_4552_bis, v_4552_paren)
            self.assertIn("Quotidien N°4552 (bis)", v_4552_bis)
        with self.scenario("variants_4565_distinct_from_4565_4566"):
            self.assertTrue(v_4565.isdisjoint(v_4565_66))
        with self.scenario("variants_4560_4561_preserved"):
            self.assertIn("Quotidien N°4560_4561", v_4560_61)
        with self.scenario("variants_sync_and_veille_consistent"):
            self.assertEqual(set(sync_sb._bulletin_exact_variants("4552_bis")), v_4552_bis)
            self.assertEqual(set(veille._bulletin_exact_variants("4552_bis")), v_4552_bis)

    def test_extract_bulletin_no_crash_on_special_ids(self):
        for bid in ("4565", "4565-4566", "4552_bis", "4560_4561"):
            with self.scenario(f"extract_bulletin_no_crash_{bid}"):
                with tempfile.TemporaryDirectory() as tmp:
                    db_path = Path(tmp) / "id_test.db"
                    logs_dir = Path(tmp) / "logs"
                    con = sqlite3.connect(db_path)
                    _create_full_schema(con)
                    con.execute(
                        "INSERT INTO communiques (id, numero_bulletin, texte_integral, statut_extraction) VALUES (?, ?, 'Communique officiel de test suffisamment long pour appel LLM.', 'BRUT')",
                        (f"COM_{bid}", f"Quotidien N°{llm_ext._bulletin_digits(bid)}"),
                    )
                    con.commit()
                    con.close()
                    with patch.object(llm_ext, "LOGS_DIR", logs_dir), \
                         patch.object(llm_ext.llm_client, "available", return_value=True), \
                         patch.object(llm_ext.llm_client, "get_stats", return_value={"total_tokens": 0}), \
                         patch.object(llm_ext.llm_client, "chat_json", return_value={"autorite_emetteur": "DGCMEF", "type_communique": "Prorogation"}):
                        report = llm_ext.extract_bulletin(bid, db_path=db_path)
                    self.assertEqual(report["communiques_updated"], 1)

    def test_dates_2027_and_missing_deadline_plus_21d(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "y2027.db"
            logs_dir = Path(tmp) / "logs"
            con = sqlite3.connect(db_path)
            _create_full_schema(con)
            con.execute("INSERT INTO annonces_avis (id, numero_bulletin, date_parution, date_parution_iso, date_limite_depot) VALUES ('Quotidien_N4901_avis_001', 'Quotidien N°4901', '01/01/2027', '2027-01-01', NULL)")
            con.execute("INSERT INTO annonces_avis (id, numero_bulletin, date_parution, date_parution_iso, date_limite_depot) VALUES ('Quotidien_N4902_avis_001', 'Quotidien N°4902', '15/01/2027', '2027-01-15', NULL)")
            con.execute("INSERT INTO annonces_avis (id, numero_bulletin, date_parution, date_parution_iso, date_limite_depot) VALUES ('Quotidien_N4903_avis_001', 'Quotidien N°4903', NULL, NULL, NULL)")
            con.execute("INSERT INTO annonces_avis (id, numero_bulletin, date_parution, date_parution_iso, date_limite_depot, date_limite_depot_iso) VALUES ('Quotidien_N4904_avis_001', 'Quotidien N°4904', '15/01/2027', '2027-01-15', '10/02/2027', '2027-02-10')")
            con.execute("INSERT INTO resultats_marches (id, bulletin, date_parution, date_iso) VALUES ('RES_N4902_u001', 'Quotidien N°4902', '', NULL)")
            con.commit()
            con.close()

            with patch.object(llm_ext, "LOGS_DIR", logs_dir), \
                 patch.object(llm_ext.llm_client, "available", return_value=True), \
                 patch.object(llm_ext.llm_client, "get_stats", return_value={"total_tokens": 0}), \
                 patch.object(llm_ext, "_extract_avis_for_bulletin"), \
                 patch.object(llm_ext, "_extract_resultats_for_bulletin"), \
                 patch.object(llm_ext, "_extract_communiques_for_bulletin"):
                for n in ("4901", "4902", "4903", "4904"):
                    llm_ext.extract_bulletin(n, db_path=db_path)

            con = sqlite3.connect(db_path)
            r1 = con.execute("SELECT date_limite_depot, date_limite_depot_iso FROM annonces_avis WHERE id='Quotidien_N4901_avis_001'").fetchone()
            r2 = con.execute("SELECT date_limite_depot, date_limite_depot_iso FROM annonces_avis WHERE id='Quotidien_N4902_avis_001'").fetchone()
            r3 = con.execute("SELECT date_limite_depot, date_limite_depot_iso FROM annonces_avis WHERE id='Quotidien_N4903_avis_001'").fetchone()
            r4 = con.execute("SELECT date_limite_depot, date_limite_depot_iso FROM annonces_avis WHERE id='Quotidien_N4904_avis_001'").fetchone()
            rr = con.execute("SELECT date_parution, date_iso FROM resultats_marches WHERE id='RES_N4902_u001'").fetchone()
            con.close()

            exp_today = datetime.date.today() + datetime.timedelta(days=21)
            with self.scenario("deadline_plus_21d_from_2027_01_01"):
                self.assertEqual(r1, ("22/01/2027", "2027-01-22"))
            with self.scenario("deadline_plus_21d_from_2027_01_15"):
                self.assertEqual(r2, ("05/02/2027", "2027-02-05"))
            with self.scenario("deadline_plus_21d_fallback_today"):
                self.assertEqual(r3, (exp_today.strftime("%d/%m/%Y"), exp_today.isoformat()))
            with self.scenario("deadline_existing_not_overwritten"):
                self.assertEqual(r4, ("10/02/2027", "2027-02-10"))
            with self.scenario("resultats_backfill_2027_01_15"):
                self.assertEqual(rr, ("15/01/2027", "2027-01-15"))

    def test_2027_readiness_across_modules(self):
        with self.scenario("com_extraire_date_parution_2027"):
            txt = "Bulletin officiel — Publié le 15 janvier 2027 à Ouagadougou"
            self.assertEqual(agent_com.extraire_date_parution("fake.pdf", txt), "15 janvier 2027")

        with self.scenario("com_extraire_date_ignores_template_2024"):
            txt = "N°3827 – lundi 04 Mars 2024\nPublié le 01 janvier 2027"
            self.assertEqual(agent_com.extraire_date_parution("fake.pdf", txt), "01 janvier 2027")

        with self.scenario("agent_extraction_md_accepts_annee_2027"):
            buf = io.StringIO()
            with patch.object(sys, "argv", ["agent_extraction_md.py", "--annee", "2027"]), \
                 patch.object(agent_extraction_md.config, "load_dotenv"), \
                 patch.object(agent_extraction_md, "build_providers", return_value=[{"name": "mock", "model": "m"}]), \
                 patch.object(Path, "exists", return_value=False), \
                 patch("sys.stdout", buf):
                agent_extraction_md.main()
            self.assertIn("[2027]", buf.getvalue())

        with self.scenario("agent_extraction_md_all_includes_2027_in_2027"):
            class _FakeDate(datetime.date):
                @classmethod
                def today(cls):
                    return cls(2027, 1, 15)

            buf = io.StringIO()
            with patch.object(sys, "argv", ["agent_extraction_md.py", "--annee", "all"]), \
                 patch.object(agent_extraction_md, "date", _FakeDate), \
                 patch.object(agent_extraction_md.config, "load_dotenv"), \
                 patch.object(agent_extraction_md, "build_providers", return_value=[{"name": "mock", "model": "m"}]), \
                 patch.object(Path, "exists", return_value=False), \
                 patch("sys.stdout", buf):
                agent_extraction_md.main()
            self.assertIn("[2027]", buf.getvalue())

        with self.scenario("extract_and_load_resultats_scans_2027"):
            with tempfile.TemporaryDirectory() as tmp:
                d27 = Path(tmp) / "resultats_decoupes_md" / "2027" / "en_attente"
                d27.mkdir(parents=True)
                (d27 / "N4905_RES_u001.md").write_text("x", encoding="utf-8")

                class _FakeDT(datetime.datetime):
                    @classmethod
                    def now(cls, tz=None):
                        return cls(2027, 1, 15, 8, 0, 0)

                fake_file = str(Path(tmp) / "extract_and_load_resultats.py")
                with patch.object(extract_res, "__file__", fake_file), \
                     patch.object(extract_res, "datetime", _FakeDT):
                    self.assertEqual(extract_res.file_centralisee_active(), 1)

        with self.scenario("export_db_to_front_parse_iso_2027_01_01"):
            self.assertEqual(export_front.parse_date_to_iso("2027-01-01"), "2027-01-01")

        with self.scenario("export_db_to_front_parse_fr_2027_01_15"):
            self.assertEqual(export_front.parse_date_to_iso("Vendredi 15 janvier 2027"), "2027-01-15")


# ===========================================================================
# 4. PANNES R2, CI_STATE, TRAVERSAL & RESOLVE PDF URL (33 scénarios)
# ===========================================================================
class Test04R2CiStateAndSecurity(_HookedTestCase):
    def test_r2_object_status_matrix(self):
        fake_s3 = MagicMock()
        cases = [
            ("r2_status_exists", None, "exists"),
            ("r2_status_404_missing", _FakeClientError("404", "Not Found"), "missing"),
            ("r2_status_nosuchkey_missing", _FakeClientError("NoSuchKey", "Missing"), "missing"),
            ("r2_status_403_error", _FakeClientError("403", "AccessDenied"), "error"),
            ("r2_status_500_error", _FakeClientError("500", "InternalError"), "error"),
            ("r2_status_timeout_error", TimeoutError("read timed out"), "error"),
        ]
        with patch.object(r2_storage, "_client", return_value=fake_s3), \
             patch.object(r2_storage._cfg, "R2_BUCKET", "bkt"):
            for name, side_eff, expected in cases:
                with self.scenario(name):
                    fake_s3.head_object.side_effect = side_eff
                    if side_eff is None:
                        fake_s3.head_object.return_value = {"ContentLength": 10}
                    self.assertEqual(r2_storage.object_status("k.pdf"), expected)

    def test_ci_state_pull_error_matrix(self):
        cases = [
            ("ci_pull_404_returns_0", _FakeClientError("404", "Not Found"), 0),
            ("ci_pull_403_returns_minus_1", _FakeClientError("403", "Forbidden"), -1),
            ("ci_pull_500_returns_minus_1", _FakeClientError("500", "ServerError"), -1),
            ("ci_pull_timeout_returns_minus_1", TimeoutError("timeout"), -1),
        ]
        for name, exc, expected in cases:
            with self.scenario(name):
                with tempfile.TemporaryDirectory() as tmp:
                    db_path = Path(tmp) / "m.db"
                    fake_s3 = MagicMock()
                    fake_s3.download_file.side_effect = exc
                    fake_r2 = MagicMock()
                    fake_r2._client.return_value = fake_s3
                    fake_r2._cfg = SimpleNamespace(R2_BUCKET="bkt")
                    with patch.object(ci_state, "DB_LOCAL", db_path), \
                         patch.object(ci_state, "_client", return_value=fake_r2):
                        self.assertEqual(ci_state.pull(), expected)

        with self.scenario("ci_pull_corrupted_db_returns_minus_1"):
            with tempfile.TemporaryDirectory() as tmp:
                db_path = Path(tmp) / "m.db"
                db_path.write_bytes(b"good-old-db")
                fake_s3 = MagicMock()
                fake_s3.download_file.side_effect = lambda b, k, fn: Path(fn).write_bytes(b"NOT SQLITE CORRUPT DATA")
                fake_r2 = MagicMock()
                fake_r2._client.return_value = fake_s3
                fake_r2._cfg = SimpleNamespace(R2_BUCKET="bkt")
                with patch.object(ci_state, "DB_LOCAL", db_path), \
                     patch.object(ci_state, "_client", return_value=fake_r2):
                    res = ci_state.pull()
                self.assertEqual(res, -1)
                self.assertEqual(db_path.read_bytes(), b"good-old-db")
                self.assertFalse(db_path.with_suffix(".db.tmp").exists())

    def test_ci_state_pull_purges_sidecars(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_db = Path(tmp) / "src.db"
            c = sqlite3.connect(src_db)
            c.execute("CREATE TABLE annonces_avis (id TEXT PRIMARY KEY)")
            c.execute("INSERT INTO annonces_avis VALUES ('a1')")
            c.commit()
            c.close()
            raw_bytes = src_db.read_bytes()

            db_path = Path(tmp) / "local.db"
            wal = Path(str(db_path) + "-wal")
            shm = Path(str(db_path) + "-shm")
            wal.write_bytes(b"stale-wal")
            shm.write_bytes(b"stale-shm")

            fake_s3 = MagicMock()
            fake_s3.download_file.side_effect = lambda b, k, fn: Path(fn).write_bytes(raw_bytes)
            fake_r2 = MagicMock()
            fake_r2._client.return_value = fake_s3
            fake_r2._cfg = SimpleNamespace(R2_BUCKET="bkt")

            with patch.object(ci_state, "DB_LOCAL", db_path), \
                 patch.object(ci_state, "_client", return_value=fake_r2):
                res = ci_state.pull()

            with self.scenario("ci_pull_valid_purges_wal"):
                self.assertEqual(res, 1)
                self.assertFalse(wal.exists())
            with self.scenario("ci_pull_valid_purges_shm"):
                self.assertFalse(shm.exists())

    def test_ci_state_checkpoint_and_check_db_rejections(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "ck.db"
            c = sqlite3.connect(db_path)
            c.execute("CREATE TABLE annonces_avis (id TEXT PRIMARY KEY)")
            c.execute("INSERT INTO annonces_avis VALUES ('x')")
            c.commit()
            c.close()

            with self.scenario("ci_check_rejects_busy_nonzero"):
                fake_conn = MagicMock()
                fake_conn.execute.return_value.fetchone.return_value = (1, 0, 0)
                with patch.object(ci_state.sqlite3, "connect", return_value=fake_conn):
                    self.assertFalse(ci_state._checkpoint_and_check_db(db_path))

            with self.scenario("ci_check_rejects_quick_check_not_ok"):
                fake_conn = MagicMock()
                fake_conn.execute.return_value.fetchone.side_effect = [(0, 0, 0), ("row 1 missing",)]
                with patch.object(ci_state.sqlite3, "connect", return_value=fake_conn):
                    self.assertFalse(ci_state._checkpoint_and_check_db(db_path))

            empty_db = Path(tmp) / "empty.db"
            ce = sqlite3.connect(empty_db)
            ce.execute("CREATE TABLE annonces_avis (id TEXT PRIMARY KEY)")
            ce.commit()
            ce.close()
            with self.scenario("ci_check_rejects_empty_annonces_avis"):
                self.assertFalse(ci_state._checkpoint_and_check_db(empty_db))

            missing_db = Path(tmp) / "missing.db"
            cm = sqlite3.connect(missing_db)
            cm.execute("CREATE TABLE other (id TEXT PRIMARY KEY)")
            cm.commit()
            cm.close()
            with self.scenario("ci_check_rejects_missing_annonces_avis"):
                self.assertFalse(ci_state._checkpoint_and_check_db(missing_db))

    def test_r2_download_file_expect_pdf_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_s3 = MagicMock()
            with patch.object(r2_storage, "_client", return_value=fake_s3), \
                 patch.object(r2_storage._cfg, "R2_BUCKET", "bkt"):
                with self.scenario("r2_dl_valid_pdf"):
                    dest = Path(tmp) / "ok.pdf"
                    fake_s3.download_file.side_effect = lambda b, k, fn: Path(fn).write_bytes(b"%PDF-1.7 ok")
                    self.assertTrue(r2_storage.download_file("ok.pdf", dest, expect_pdf=True))
                    self.assertTrue(dest.is_file())

                with self.scenario("r2_dl_rejects_html_and_deletes_tmp"):
                    dest = Path(tmp) / "html.pdf"
                    fake_s3.download_file.side_effect = lambda b, k, fn: Path(fn).write_bytes(b"<html>error</html>")
                    self.assertFalse(r2_storage.download_file("html.pdf", dest, expect_pdf=True))
                    self.assertFalse(dest.exists())
                    self.assertFalse(dest.with_suffix(".pdf.tmp").exists())

                with self.scenario("r2_dl_rejects_empty_and_deletes_tmp"):
                    dest = Path(tmp) / "empty.pdf"
                    fake_s3.download_file.side_effect = lambda b, k, fn: Path(fn).write_bytes(b"")
                    self.assertFalse(r2_storage.download_file("empty.pdf", dest, expect_pdf=True))
                    self.assertFalse(dest.with_suffix(".pdf.tmp").exists())

                with self.scenario("r2_dl_exception_deletes_tmp"):
                    dest = Path(tmp) / "exc.pdf"
                    def _boom(b, k, fn):
                        Path(fn).write_bytes(b"partial")
                        raise RuntimeError("broken pipe")
                    fake_s3.download_file.side_effect = _boom
                    self.assertFalse(r2_storage.download_file("exc.pdf", dest, expect_pdf=True))
                    self.assertFalse(dest.with_suffix(".pdf.tmp").exists())

    def test_r2_upload_file_size_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "doc.pdf"
            p.write_bytes(b"%PDF-1.7" + b"0" * 100)
            size = p.stat().st_size
            fake_s3 = MagicMock()
            with patch.object(r2_storage, "_client", return_value=fake_s3), \
                 patch.object(r2_storage._cfg, "R2_BUCKET", "bkt"):
                with self.scenario("r2_upload_skips_when_remote_size_matches"):
                    fake_s3.head_object.return_value = {"ContentLength": size}
                    fake_s3.upload_file.reset_mock()
                    self.assertTrue(r2_storage.upload_file(p, "doc.pdf", force=False))
                    fake_s3.upload_file.assert_not_called()

                with self.scenario("r2_upload_fails_on_post_upload_size_mismatch"):
                    fake_s3.head_object.side_effect = [_FakeClientError("404", "missing"), {"ContentLength": size - 10}]
                    self.assertFalse(r2_storage.upload_file(p, "doc.pdf", force=False))

                with self.scenario("r2_upload_succeeds_on_post_upload_size_match"):
                    fake_s3.head_object.side_effect = [_FakeClientError("404", "missing"), {"ContentLength": size}]
                    self.assertTrue(r2_storage.upload_file(p, "doc.pdf", force=False))

    def test_backend_traversal_blocking(self):
        from fastapi import HTTPException

        fake_user = {"id": 1, "role": "admin", "plan": "entreprise"}
        fake_req = SimpleNamespace(headers={"accept": "application/json"})
        targets = [
            ("traversal_state_db", "state/marches_publics_burkina.db"),
            ("traversal_front_data_js", "front/data.js"),
            ("traversal_backslash_pdf", r"a\b.pdf"),
            ("traversal_dotdot_pdf", "../secret.pdf"),
            ("traversal_nested_state_pdf", "state/secret.pdf"),
        ]
        with patch.object(backend_main, "get_current_user_optional", return_value=fake_user):
            for name, fn in targets:
                with self.scenario(name):
                    with self.assertRaises(HTTPException) as ctx:
                        backend_main.serve_bulletin_pdf(fn, fake_req)
                    self.assertEqual(ctx.exception.status_code, 404)

    def test_resolve_bulletin_pdf_url_bis_and_part2(self):
        fake_index = {
            "4552": "Quotidien N°4552.pdf",
            "4552_bis": "Quotidien N°4552_bis.pdf",
            "4552_part2": "Quotidien N°4552_part2.pdf",
        }
        cases = [
            ("resolve_pdf_4552_bis", "4552_bis", "/bulletins_pdf/Quotidien%20N%C2%B04552_bis.pdf"),
            ("resolve_pdf_4552_paren_bis", "Quotidien N°4552 (bis)", "/bulletins_pdf/Quotidien%20N%C2%B04552_bis.pdf"),
            ("resolve_pdf_4552_part2", "4552_part2", "/bulletins_pdf/Quotidien%20N%C2%B04552_part2.pdf"),
            ("resolve_pdf_4999_part2_r2_fallback", "4999_part2", "/bulletins_pdf/Quotidien%20N%C2%B04999_part2.pdf"),
        ]
        with patch.object(routes_data, "_pdf_index", return_value=fake_index), \
             patch("backend.config.r2_configured", return_value=True):
            for name, label, expected in cases:
                with self.scenario(name):
                    self.assertEqual(routes_data.resolve_bulletin_pdf_url(label), expected)


# ===========================================================================
# 5. SUPABASE REST SYNC (22 scénarios)
# ===========================================================================
class Test05SupabaseRestSync(_HookedTestCase):
    def _make_single_avis_cur(self, bulletin: str = "Quotidien N°9900"):
        con = sqlite3.connect(":memory:")
        _create_full_schema(con)
        con.execute(
            "INSERT INTO annonces_avis (id, numero_bulletin, objet_marche) VALUES ('Quotidien_N9900_avis_001', ?, 'Obj')",
            (bulletin,),
        )
        return con, con.cursor()

    def test_retries_and_backoff_matrix(self):
        env = {"SUPABASE_URL": "https://fake.supabase.co", "SUPABASE_SECRET_KEY": "fake-secret"}
        for code in (429, 500, 502, 503, 504):
            with self.scenario(f"sync_rest_retry_{code}_recovers"):
                con, cur = self._make_single_avis_cur()
                with patch.dict(os.environ, env, clear=False), \
                     patch("dotenv.load_dotenv"), \
                     patch("time.sleep") as m_sleep, \
                     patch("requests.get", return_value=_FakeHTTPResponse(200, json_data=[])), \
                     patch("requests.post", side_effect=[_FakeHTTPResponse(code, f"err {code}"), _FakeHTTPResponse(201, "")]) as mp:
                    total = sync_sb._sync_via_rest(cur, "9900", dry_run=False)
                con.close()
                self.assertEqual(total, 1)
                self.assertEqual(mp.call_count, 2)
                m_sleep.assert_called()

        with self.scenario("sync_rest_retry_request_exception_recovers"):
            con, cur = self._make_single_avis_cur()
            with patch.dict(os.environ, env, clear=False), \
                 patch("dotenv.load_dotenv"), \
                 patch("time.sleep") as m_sleep, \
                 patch("requests.get", return_value=_FakeHTTPResponse(200, json_data=[])), \
                 patch("requests.post", side_effect=[requests.ConnectionError("drop"), _FakeHTTPResponse(201, "")]) as mp:
                total = sync_sb._sync_via_rest(cur, "9900", dry_run=False)
            con.close()
            self.assertEqual(total, 1)
            self.assertEqual(mp.call_count, 2)
            m_sleep.assert_called()

        with self.scenario("sync_rest_503_exhausted_returns_minus_1"):
            con, cur = self._make_single_avis_cur()
            with patch.dict(os.environ, env, clear=False), \
                 patch("dotenv.load_dotenv"), \
                 patch("time.sleep"), \
                 patch("requests.get", return_value=_FakeHTTPResponse(200, json_data=[])), \
                 patch("requests.post", return_value=_FakeHTTPResponse(503, "down")):
                total = sync_sb._sync_via_rest(cur, "9900", dry_run=False)
            con.close()
            self.assertEqual(total, -1)

        with self.scenario("sync_rest_request_exception_exhausted_returns_minus_1"):
            con, cur = self._make_single_avis_cur()
            with patch.dict(os.environ, env, clear=False), \
                 patch("dotenv.load_dotenv"), \
                 patch("time.sleep"), \
                 patch("requests.get", return_value=_FakeHTTPResponse(200, json_data=[])), \
                 patch("requests.post", side_effect=requests.Timeout("timed out")):
                total = sync_sb._sync_via_rest(cur, "9900", dry_run=False)
            con.close()
            self.assertEqual(total, -1)

    def test_fk_409_23503_row_by_row_fallback(self):
        env = {"SUPABASE_URL": "https://fake.supabase.co", "SUPABASE_SECRET_KEY": "fake-secret"}
        con = sqlite3.connect(":memory:")
        _create_full_schema(con)
        con.execute("INSERT INTO resultats_marches (id, bulletin, annonce_avis_id, objet) VALUES ('RES_N9910_u001', 'Quotidien N°9910', 'AVIS_OK', 'A')")
        con.execute("INSERT INTO resultats_marches (id, bulletin, annonce_avis_id, objet) VALUES ('RES_N9910_u002', 'Quotidien N°9910', 'AVIS_BAD', 'B')")
        cur = con.cursor()
        seen = []

        def _post(url, headers=None, json=None, timeout=30):
            if len(json) > 1:
                return _FakeHTTPResponse(409, '{"code":"23503"}')
            r = json[0]
            seen.append((r["id"], r.get("annonce_avis_id")))
            if r["id"] == "RES_N9910_u002" and r.get("annonce_avis_id") == "AVIS_BAD":
                return _FakeHTTPResponse(409, '{"code":"23503"}')
            return _FakeHTTPResponse(201, "")

        with patch.dict(os.environ, env, clear=False), \
             patch("dotenv.load_dotenv"), \
             patch("requests.get", return_value=_FakeHTTPResponse(200, json_data=[])), \
             patch("requests.post", side_effect=_post):
            total = sync_sb._sync_via_rest(cur, "9910", dry_run=False)
        con.close()

        with self.scenario("sync_fk_keeps_valid_fk_row"):
            self.assertEqual(total, 2)
            self.assertIn(("RES_N9910_u001", "AVIS_OK"), seen)
            self.assertNotIn(("RES_N9910_u001", None), seen)
        with self.scenario("sync_fk_nullifies_only_broken_row"):
            self.assertIn(("RES_N9910_u002", "AVIS_BAD"), seen)
            self.assertIn(("RES_N9910_u002", None), seen)

        with self.scenario("sync_fk_single_row_batch_fallback"):
            con2 = sqlite3.connect(":memory:")
            _create_full_schema(con2)
            con2.execute("INSERT INTO resultats_marches (id, bulletin, annonce_avis_id, objet) VALUES ('RES_N9911_u001', 'Quotidien N°9911', 'MISSING_FK', 'C')")
            seen2 = []
            def _post2(url, headers=None, json=None, timeout=30):
                r = json[0]
                seen2.append(r.get("annonce_avis_id"))
                if r.get("annonce_avis_id"):
                    return _FakeHTTPResponse(409, '{"code":"23503"}')
                return _FakeHTTPResponse(201, "")
            with patch.dict(os.environ, env, clear=False), \
                 patch("dotenv.load_dotenv"), \
                 patch("requests.get", return_value=_FakeHTTPResponse(200, json_data=[])), \
                 patch("requests.post", side_effect=_post2):
                t2 = sync_sb._sync_via_rest(con2.cursor(), "9911", dry_run=False)
            con2.close()
            self.assertEqual(t2, 1)
            self.assertIn(None, seen2)

    def test_pgrst204_dynamic_column_stripping(self):
        env = {"SUPABASE_URL": "https://fake.supabase.co", "SUPABASE_SECRET_KEY": "fake-secret"}
        con, cur = self._make_single_avis_cur("Quotidien N°9920")

        with self.scenario("sync_pgrst204_single_unknown_col"):
            calls = []
            def _post(url, headers=None, json=None, timeout=30):
                calls.append(set(json[0].keys()))
                if "remarque" in json[0]:
                    return _FakeHTTPResponse(400, """{"code":"PGRST204","message":"Could not find the 'remarque' column"}""")
                return _FakeHTTPResponse(201, "")
            with patch.dict(os.environ, env, clear=False), \
                 patch("dotenv.load_dotenv"), \
                 patch("requests.get", return_value=_FakeHTTPResponse(200, json_data=[])), \
                 patch("requests.post", side_effect=_post):
                total = sync_sb._sync_via_rest(cur, "9920", dry_run=False)
            self.assertEqual(total, 1)
            self.assertIn("remarque", calls[0])
            self.assertNotIn("remarque", calls[-1])

        with self.scenario("sync_pgrst204_two_unknown_cols_sequential"):
            calls2 = []
            def _post2(url, headers=None, json=None, timeout=30):
                calls2.append(set(json[0].keys()))
                if "remarque" in json[0]:
                    return _FakeHTTPResponse(400, """{"code":"PGRST204","message":"Could not find the 'remarque' column"}""")
                if "json_brut" in json[0]:
                    return _FakeHTTPResponse(400, """{"code":"PGRST204","message":"Could not find the 'json_brut' column"}""")
                return _FakeHTTPResponse(201, "")
            with patch.dict(os.environ, env, clear=False), \
                 patch("dotenv.load_dotenv"), \
                 patch("requests.get", return_value=_FakeHTTPResponse(200, json_data=[])), \
                 patch("requests.post", side_effect=_post2):
                total = sync_sb._sync_via_rest(cur, "9920", dry_run=False)
            self.assertEqual(total, 1)
            self.assertNotIn("remarque", calls2[-1])
            self.assertNotIn("json_brut", calls2[-1])
        con.close()

        with self.scenario("sync_pgrst204_persists_skip_across_batches"):
            con3 = sqlite3.connect(":memory:")
            _create_full_schema(con3)
            for i in range(60):
                con3.execute(
                    "INSERT INTO annonces_avis (id, numero_bulletin, objet_marche) VALUES (?, 'Quotidien N°9921', 'Obj')",
                    (f"A_{i:03d}",),
                )
            seen_cols = []
            def _post3(url, headers=None, json=None, timeout=30):
                seen_cols.append("remarque" in json[0])
                if "remarque" in json[0]:
                    return _FakeHTTPResponse(400, """{"code":"PGRST204","message":"Could not find the 'remarque' column"}""")
                return _FakeHTTPResponse(201, "")
            with patch.dict(os.environ, env, clear=False), \
                 patch("dotenv.load_dotenv"), \
                 patch("requests.get", return_value=_FakeHTTPResponse(200, json_data=[])), \
                 patch("requests.post", side_effect=_post3):
                total = sync_sb._sync_via_rest(con3.cursor(), "9921", dry_run=False)
            con3.close()
            self.assertEqual(total, 60)
            self.assertEqual(seen_cols, [True, False, False])

    def test_compute_filters_isolation(self):
        con = sqlite3.connect(":memory:")
        _create_full_schema(con)
        con.execute("INSERT INTO annonces_avis (id, numero_bulletin) VALUES ('A_4552', 'Quotidien N°4552')")
        con.execute("INSERT INTO annonces_avis (id, numero_bulletin) VALUES ('A_4552_bis', 'Quotidien N°4552 (bis)')")
        con.execute("INSERT INTO annonces_avis (id, numero_bulletin) VALUES ('A_45520', 'Quotidien N°45520')")
        cur = con.cursor()

        f_4552 = sync_sb.compute_filters(cur, "4552")
        f_bis = sync_sb.compute_filters(cur, "4552_bis")
        f_45520 = sync_sb.compute_filters(cur, "45520")
        f_empty = sync_sb.compute_filters(cur, "99999")

        def _fetch(filt):
            sql, params = filt["annonces_avis"]
            return {r[0] for r in cur.execute(f"SELECT id FROM annonces_avis WHERE {sql}", params).fetchall()}

        with self.scenario("filter_4552_only_exact"):
            self.assertEqual(_fetch(f_4552), {"A_4552"})
        with self.scenario("filter_4552_bis_matches_paren"):
            self.assertEqual(_fetch(f_bis), {"A_4552_bis"})
        with self.scenario("filter_45520_only_exact"):
            self.assertEqual(_fetch(f_45520), {"A_45520"})
        with self.scenario("filter_missing_bulletin_empty"):
            self.assertEqual(_fetch(f_empty), set())
        con.close()

    def test_purge_stale_rest_isolation(self):
        con = sqlite3.connect(":memory:")
        _create_full_schema(con)
        con.execute("INSERT INTO annonces_avis (id, numero_bulletin) VALUES ('A_4552_KEEP', 'Quotidien N°4552')")
        con.execute("INSERT INTO annonces_avis (id, numero_bulletin) VALUES ('A_4552_bis_OTHER', 'Quotidien N°4552_bis')")
        cur = con.cursor()
        filters = sync_sb.compute_filters(cur, "4552")
        hdrs = {"apikey": "k", "Authorization": "Bearer k"}

        get_urls = []
        del_urls = []

        def _fake_get(url, headers=None, timeout=20):
            get_urls.append(url)
            if "annonces_avis" in url:
                return _FakeHTTPResponse(200, json_data=[{"id": "A_4552_KEEP"}, {"id": "A_4552_STALE"}])
            return _FakeHTTPResponse(200, json_data=[])

        def _fake_del(url, headers=None, timeout=20):
            del_urls.append(url)
            return _FakeHTTPResponse(204, "")

        with patch("requests.get", side_effect=_fake_get), \
             patch("requests.delete", side_effect=_fake_del):
            sync_sb._purge_stale_rest("https://fake.supabase.co", hdrs, cur, filters, "4552", dry_run=False)

        with self.scenario("purge_deletes_only_stale_id"):
            self.assertTrue(any("A_4552_STALE" in u for u in del_urls))
        with self.scenario("purge_keeps_local_and_other_bulletin"):
            self.assertFalse(any("A_4552_KEEP" in u for u in del_urls))
            self.assertFalse(any("A_4552_bis_OTHER" in u for u in del_urls))
        with self.scenario("purge_get_uses_exact_in_variants"):
            avis_get = [u for u in get_urls if "annonces_avis" in u][0]
            self.assertIn("numero_bulletin=in.(", avis_get)
            self.assertNotIn("4552_bis", avis_get)
            self.assertNotIn("45520", avis_get)

        del_dry = []
        with patch("requests.get", side_effect=_fake_get), \
             patch("requests.delete", side_effect=lambda u, **kw: (del_dry.append(u), _FakeHTTPResponse(204))[1]):
            sync_sb._purge_stale_rest("https://fake.supabase.co", hdrs, cur, filters, "4552", dry_run=True)
        with self.scenario("purge_dry_run_no_delete"):
            self.assertEqual(del_dry, [])
        con.close()


# ---------------------------------------------------------------------------
# Entry point / reusable hook
# ---------------------------------------------------------------------------
def run_hook(hook_path: Path = HOOK_PATH, verbosity: int = 2) -> dict:
    """Exécute la suite hermétique complète et écrit le hook JSON."""
    _TRACKER.reset()
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    runner = unittest.TextTestRunner(verbosity=verbosity)
    runner.run(suite)
    report = _TRACKER.write(hook_path)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Hook & stress-test hermétique du pipeline ScrapperBF.")
    parser.add_argument("--hook-path", type=Path, default=HOOK_PATH)
    parser.add_argument("-q", "--quiet", action="store_true")
    args = parser.parse_args()
    report = run_hook(hook_path=args.hook_path, verbosity=1 if args.quiet else 2)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
