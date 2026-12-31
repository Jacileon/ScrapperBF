#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tests/test_pipeline_simulation.py
=================================
Suite de 20 tests/simulations unitaires et d'intégration du pipeline ScrapperBF.
Strictement hermétique : aucune API LLM réelle, aucune écriture Supabase, aucune
modification de la base de données de production `marches_publics_burkina.db`.
"""

from __future__ import annotations

import datetime
import io
import json
import logging
import os
import runpy
import sqlite3
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import ci_state
from backend import r2_storage
import recuperer_nouveaux_pdf_quotidien as veille
import llm_extract_bulletin as llm_ext
import sync_bulletin_to_supabase as sync_sb
import unifier_entreprises_complet as unifier
import sector_classifier


class _FakeClientError(Exception):
    def __init__(self, code: str, message: str = "error"):
        super().__init__(f"{code}: {message}")
        self.response = {"Error": {"Code": code, "Message": message}}


class _FakeHTTPResponse:
    def __init__(self, status_code: int, text: str = "", json_data=None):
        self.status_code = status_code
        self.text = text
        self._json = json_data if json_data is not None else []

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 300

    def json(self):
        return self._json


class _FakeURLOpenResponse:
    def __init__(self, payload: bytes):
        self._payload = payload

    def read(self) -> bytes:
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _RecordingConnection:
    """Proxy léger autour d'une vraie connexion SQLite qui journalise les requêtes SQL."""

    def __init__(self, real_conn: sqlite3.Connection, log_list: list[str]):
        self._real = real_conn
        self._log = log_list

    def execute(self, sql: str, *args, **kwargs):
        self._log.append(sql)
        return self._real.execute(sql, *args, **kwargs)

    def close(self):
        return self._real.close()


def _create_llm_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE annonces_avis (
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

        CREATE TABLE detail_lots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            annonce_id TEXT,
            numero_lot TEXT,
            titre TEXT,
            description TEXT,
            montant_fcfa INTEGER,
            caution_fcfa INTEGER
        );

        CREATE TABLE resultats_marches (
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

        CREATE TABLE resultats_lots (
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

        CREATE TABLE resultats_soumissionnaires (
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

        CREATE TABLE communiques (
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
        """
    )


class TestPipelineSimulation(unittest.TestCase):
    # ------------------------------------------------------------------ 1
    def test_01_ci_state_pull_returns_minus_one_on_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "marches.db"
            fake_s3 = MagicMock()
            fake_s3.download_file.side_effect = RuntimeError("network reset by peer")
            fake_r2 = MagicMock()
            fake_r2.object_exists.return_value = True
            fake_r2._client.return_value = fake_s3
            fake_r2._cfg = SimpleNamespace(R2_BUCKET="bucket-test")

            with patch.object(ci_state, "DB_LOCAL", db_path), \
                 patch.object(ci_state, "_client", return_value=fake_r2):
                res = ci_state.pull()
            self.assertEqual(res, -1)

    # ------------------------------------------------------------------ 2
    def test_02_ci_state_push_refuses_empty_annonces_avis(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "empty_avis.db"
            con = sqlite3.connect(db_path)
            con.execute("CREATE TABLE annonces_avis (id TEXT PRIMARY KEY)")
            con.commit()
            con.close()

            fake_r2 = MagicMock()
            with patch.object(ci_state, "DB_LOCAL", db_path), \
                 patch.object(ci_state, "_client", return_value=fake_r2):
                res = ci_state.push()
            self.assertEqual(res, -1)
            fake_r2.upload_file.assert_not_called()

    # ------------------------------------------------------------------ 3
    def test_03_ci_state_push_refuses_missing_annonces_avis_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "no_table.db"
            con = sqlite3.connect(db_path)
            con.execute("CREATE TABLE autre_table (id INTEGER PRIMARY KEY)")
            con.commit()
            con.close()

            fake_r2 = MagicMock()
            with patch.object(ci_state, "DB_LOCAL", db_path), \
                 patch.object(ci_state, "_client", return_value=fake_r2):
                res = ci_state.push()
            self.assertEqual(res, -1)
            fake_r2.upload_file.assert_not_called()

    # ------------------------------------------------------------------ 4
    def test_04_ci_state_checkpoint_and_check_db_runs_wal_truncate(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "valid.db"
            con = sqlite3.connect(db_path)
            con.execute("PRAGMA journal_mode=WAL;")
            con.execute("CREATE TABLE annonces_avis (id TEXT PRIMARY KEY)")
            con.execute("INSERT INTO annonces_avis (id) VALUES ('Quotidien_N4564_avis_001')")
            con.commit()
            con.close()

            executed_sql: list[str] = []
            real_connect = sqlite3.connect

            def _wrapped_connect(*args, **kwargs):
                return _RecordingConnection(real_connect(*args, **kwargs), executed_sql)

            with patch.object(ci_state.sqlite3, "connect", side_effect=_wrapped_connect):
                ok = ci_state._checkpoint_and_check_db(db_path)

            self.assertTrue(ok)
            self.assertTrue(
                any("wal_checkpoint(truncate)" in q.lower() for q in executed_sql),
                f"PRAGMA wal_checkpoint(TRUNCATE) non exécuté : {executed_sql}",
            )

    # ------------------------------------------------------------------ 5
    def test_05_r2_storage_download_file(self):
        self.assertTrue(hasattr(r2_storage, "download_file"))
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "nested" / "Quotidien N°9999.pdf"
            payload = b"%PDF-1.7 mocked pdf content"

            fake_s3 = MagicMock()

            def _fake_download(bucket, key, filename):
                Path(filename).write_bytes(payload)

            fake_s3.download_file.side_effect = _fake_download

            with patch.object(r2_storage, "_client", return_value=fake_s3), \
                 patch.object(r2_storage._cfg, "R2_BUCKET", "test-bucket"):
                ok = r2_storage.download_file("Quotidien N°9999.pdf", dest)

            self.assertTrue(ok)
            self.assertTrue(dest.is_file())
            self.assertEqual(dest.read_bytes(), payload)
            fake_s3.download_file.assert_called_once_with(
                "test-bucket", "Quotidien N°9999.pdf", str(dest) + ".tmp"
            )

    # ------------------------------------------------------------------ 6
    def test_06_r2_storage_object_exists_warning_on_403_silent_on_404(self):
        fake_s3 = MagicMock()
        with patch.object(r2_storage, "_client", return_value=fake_s3), \
             patch.object(r2_storage._cfg, "R2_BUCKET", "test-bucket"):
            fake_s3.head_object.side_effect = _FakeClientError("403", "AccessDenied")
            with self.assertLogs("backend.r2_storage", level=logging.WARNING) as cm:
                exists_403 = r2_storage.object_exists("secret.pdf")
            self.assertFalse(exists_403)
            self.assertTrue(any("403" in m or "AccessDenied" in m for m in cm.output))

            fake_s3.head_object.side_effect = _FakeClientError("404", "Not Found")
            with self.assertNoLogs("backend.r2_storage", level=logging.WARNING):
                exists_404 = r2_storage.object_exists("missing.pdf")
            self.assertFalse(exists_404)

    # ------------------------------------------------------------------ 7
    def test_07_telecharger_un_bulletin_rejects_fake_html_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            dl_dir = Path(tmp) / "raw"
            cls_dir = Path(tmp) / "classes"
            dl_dir.mkdir()
            cls_dir.mkdir()
            fake_html = b"<!DOCTYPE html><html><body>" + (b"erreur " * 2500) + b"</body></html>"
            item = {
                "id": 999,
                "titre": "Quotidien n° 4999",
                "datePublication": "2026-12-30T00:00:00",
                "pdfs": [{"rang": 1, "nom": "Quotidien N°4999.pdf"}],
            }

            with patch.object(veille, "DOWNLOAD_DIR", dl_dir), \
                 patch.object(veille, "CLASSES_DIR", cls_dir), \
                 patch.object(veille, "_r2", return_value=None), \
                 patch.object(veille, "_r2_upload_pdf") as mock_upload, \
                 patch.object(veille.time, "sleep"), \
                 patch.object(veille.urllib.request, "urlopen", return_value=_FakeURLOpenResponse(fake_html)):
                res = veille.telecharger_un_bulletin(item)

            self.assertEqual(res, [])
            self.assertFalse((dl_dir / "Quotidien N°4999.pdf").exists())
            mock_upload.assert_not_called()

    # ------------------------------------------------------------------ 8
    def test_08_telecharger_un_bulletin_valid_pdf_defers_r2_upload(self):
        with tempfile.TemporaryDirectory() as tmp:
            dl_dir = Path(tmp) / "raw"
            cls_dir = Path(tmp) / "classes"
            dl_dir.mkdir()
            cls_dir.mkdir()
            valid_pdf = b"%PDF-1.7\n" + (b"0" * 15000) + b"\n%%EOF"
            item = {
                "id": 1000,
                "titre": "Quotidien n° 4998",
                "datePublication": "2026-12-30T00:00:00",
                "pdfs": [{"rang": 1, "nom": "Quotidien N°4998.pdf"}],
            }

            with patch.object(veille, "DOWNLOAD_DIR", dl_dir), \
                 patch.object(veille, "CLASSES_DIR", cls_dir), \
                 patch.object(veille, "_r2", return_value=None), \
                 patch.object(veille, "_r2_upload_pdf") as mock_upload, \
                 patch.object(veille.time, "sleep"), \
                 patch.object(veille.urllib.request, "urlopen", return_value=_FakeURLOpenResponse(valid_pdf)):
                res = veille.telecharger_un_bulletin(item)

            self.assertEqual(len(res), 1)
            num, raw_p, cls_p, dt = res[0]
            self.assertEqual(num, "4998")
            self.assertTrue(raw_p.read_bytes().startswith(b"%PDF-"))
            self.assertTrue(cls_p.read_bytes().startswith(b"%PDF-"))
            self.assertEqual(dt, datetime.date(2026, 12, 30))
            mock_upload.assert_not_called()

    # ------------------------------------------------------------------ 9
    def test_09_executer_cycle_veille_uploads_only_on_success(self):
        today = datetime.date.today()
        fake_dl = [("4997", Path("raw.pdf"), Path("cls.pdf"), today)]

        # Cas succès
        with patch.object(veille, "interrogater_secop", return_value=[{"id": 1}]), \
             patch.object(veille, "telecharger_un_bulletin", return_value=fake_dl), \
             patch("database_schema.init_database"), \
             patch.object(veille, "traiter_nouveau_bulletin", return_value=True), \
             patch.object(veille, "synchroniser_plateforme"), \
             patch.object(veille, "_r2_upload_pdf") as mock_upload:
            nb = veille.executer_cycle_veille(download_only=False)
        self.assertEqual(nb, 1)
        mock_upload.assert_called_once_with(Path("raw.pdf"), Path("cls.pdf"), "4997")

        # Cas échec -> pas d'upload + RuntimeError
        with patch.object(veille, "interrogater_secop", return_value=[{"id": 1}]), \
             patch.object(veille, "telecharger_un_bulletin", return_value=fake_dl), \
             patch("database_schema.init_database"), \
             patch.object(veille, "traiter_nouveau_bulletin", return_value=False), \
             patch.object(veille, "synchroniser_plateforme"), \
             patch.object(veille, "_r2_upload_pdf") as mock_upload:
            with self.assertRaises(RuntimeError):
                veille.executer_cycle_veille(download_only=False)
        mock_upload.assert_not_called()

    # ------------------------------------------------------------------ 10
    def test_10_publier_front_uploads_with_force_true(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp) / "web" / "app" / "assets"
            assets.mkdir(parents=True)
            for fname in ("data.js", "data.json", "data_resultats.js"):
                (assets / fname).write_text("{}", encoding="utf-8")

            fake_r2 = MagicMock()
            fake_r2.upload_file.return_value = True

            with patch.object(veille, "BASE_DIR", Path(tmp)), \
                 patch.object(veille, "_r2", return_value=fake_r2):
                veille.publier_front()

            self.assertEqual(fake_r2.upload_file.call_count, 3)
            called_keys = [c.args[1] for c in fake_r2.upload_file.call_args_list]
            self.assertEqual(called_keys, ["front/data.js", "front/data.json", "front/data_resultats.js"])
            for c in fake_r2.upload_file.call_args_list:
                self.assertIs(c.kwargs.get("force"), True)

    # ------------------------------------------------------------------ 11
    def test_11_retraiter_bulletin_supports_multi_list_and_inits_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            dl_dir = Path(tmp)
            (dl_dir / "Quotidien N°4557.pdf").write_bytes(b"%PDF-1.7")
            (dl_dir / "Quotidien N°4558.pdf").write_bytes(b"%PDF-1.7")

            with patch.object(veille, "DOWNLOAD_DIR", dl_dir), \
                 patch("database_schema.init_database") as mock_init_db, \
                 patch.object(veille, "traiter_nouveau_bulletin", return_value=True) as mock_traiter, \
                 patch.object(veille, "synchroniser_plateforme") as mock_sync:
                veille.retraiter_bulletin("4557,4558")

            mock_init_db.assert_called_once()
            self.assertEqual(mock_traiter.call_count, 2)
            nums = [c.args[0] for c in mock_traiter.call_args_list]
            self.assertEqual(nums, ["4557", "4558"])
            mock_sync.assert_called_once()

    # ------------------------------------------------------------------ 12
    def test_12_resultats_md_splitter_respects_annee_arg_without_year_in_path(self):
        buf = io.StringIO()
        argv = [
            str(ROOT / "resultats_md_splitter.py"),
            "--pdf",
            "telechargements_pdf/Quotidien N°4564.pdf",
            "--annee",
            "2026",
        ]
        orig_exists = Path.exists

        def _fake_exists(p: Path) -> bool:
            if p.name == "Quotidien N°4564.pdf":
                return False
            return orig_exists(p)

        # Empêche toute lecture/écriture disque sur le PDF tout en exécutant le vrai bloc __main__
        with patch.object(sys, "argv", argv), \
             patch.object(Path, "exists", autospec=True, side_effect=_fake_exists), \
             redirect_stdout(buf):
            runpy.run_path(str(ROOT / "resultats_md_splitter.py"), run_name="__main__")

        output = buf.getvalue()
        self.assertIn("resultats_decoupes_md/2026/en_attente/", output)
        self.assertNotIn("/2025/", output)

    # ------------------------------------------------------------------ 13
    def test_13_llm_extract_to_str_serializes_list_and_dict(self):
        s_list = llm_ext._to_str(["lot 1", "lot 2"])
        s_dict = llm_ext._to_str({"critère": "expérience", "min": 5})

        self.assertIsInstance(s_list, str)
        self.assertIsInstance(s_dict, str)
        self.assertEqual(json.loads(s_list), ["lot 1", "lot 2"])
        self.assertEqual(json.loads(s_dict), {"critère": "expérience", "min": 5})
        self.assertIn("critère", s_dict)

        con = sqlite3.connect(":memory:")
        con.execute("CREATE TABLE t (a TEXT, b TEXT)")
        con.execute("INSERT INTO t (a, b) VALUES (?, ?)", (s_list, s_dict))
        row = con.execute("SELECT a, b FROM t").fetchone()
        con.close()
        self.assertEqual(row, (s_list, s_dict))

    # ------------------------------------------------------------------ 14
    def test_14_extract_avis_retry_updates_candidate_and_tags_valide(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        _create_llm_schema(conn)
        texte = (
            "Avis de demande de prix pour l'acquisition de fournitures de bureau au profit de la Direction Générale. "
            "Lot unique. Montant prévisionnel : 15 000 000 FCFA TTC. "
            "Les offres devront être remises au Secrétariat de la PRM avant le 20/01/2027 à 09h00. "
            "L'ouverture des plis aura lieu le 20/01/2027 à 09h30 dans la salle de réunion. "
            "Délai d'exécution : 30 jours."
        )
        conn.execute(
            """
            INSERT INTO annonces_avis (id, numero_bulletin, date_parution, texte_integral, remarque)
            VALUES ('Quotidien_N9999_avis_001', 'Quotidien N°9999', '30/12/2026', ?, '')
            """,
            (texte,),
        )
        base_payload = {
            "est_communique": False,
            "reference_dossier": "2026-001/",  # tronquée -> erreur de validation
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
            "lots": [{"numero_lot": "Lot 1", "titre": "Fournitures de bureau", "montant_fcfa": 15_000_000}],
        }
        fixed_payload = {**base_payload, "reference_dossier": "2026-001/DG/PRM"}
        stats = {
            "avis_updated": 0,
            "avis_skipped": 0,
            "avis_routed_communiques": 0,
            "anomalies": [],
        }

        with patch.object(llm_ext.llm_client, "chat_json", side_effect=[base_payload, fixed_payload]) as mock_chat:
            llm_ext._extract_avis_for_bulletin(conn, "9999", force=True, stats=stats)

        self.assertEqual(mock_chat.call_count, 2)
        row = conn.execute(
            "SELECT reference_dossier, remarque FROM annonces_avis WHERE id = 'Quotidien_N9999_avis_001'"
        ).fetchone()
        conn.close()
        self.assertEqual(row["reference_dossier"], "2026-001/DG/PRM")
        self.assertIn("[VALIDE_AUTO_LLM]", row["remarque"])
        self.assertNotIn("[AUTO-VALIDATION ÉCHOUÉE", row["remarque"])
        self.assertEqual(stats["anomalies"], [])

    # ------------------------------------------------------------------ 15
    def test_15_extract_resultats_preserves_existing_rows_on_llm_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            md_dir = Path(tmp) / "resultats_decoupes_md" / "2026" / "en_attente"
            md_dir.mkdir(parents=True)
            (md_dir / "N9999_RES_u001_d01_lot1_p01_TEST.md").write_text(
                "Contenu résultat de test suffisamment long.", encoding="utf-8"
            )

            conn = sqlite3.connect(":memory:")
            conn.row_factory = sqlite3.Row
            _create_llm_schema(conn)
            conn.execute(
                "INSERT INTO resultats_marches (id, bulletin, objet, audit_statut) VALUES ('RES_N9999_u001', 'Quotidien N°9999', 'Ancien objet', 'BRUT')"
            )
            conn.execute(
                "INSERT INTO resultats_lots (id, resultat_id, numero_lot, intitule_lot) VALUES (1, 'RES_N9999_u001', 1, 'Lot existant')"
            )
            conn.execute(
                "INSERT INTO resultats_soumissionnaires (resultat_id, lot_id, nom_soumissionnaire) VALUES ('RES_N9999_u001', 1, 'ENTREPRISE ALPHA')"
            )
            conn.commit()

            stats = {"resultats_updated": 0, "resultats_skipped": 0, "anomalies": []}
            with patch.object(llm_ext, "BASE_DIR", Path(tmp)), \
                 patch.object(llm_ext.llm_client, "chat_json", return_value=None):
                llm_ext._extract_resultats_for_bulletin(conn, "9999", force=True, stats=stats)

            n_res = conn.execute("SELECT COUNT(*) FROM resultats_marches WHERE id = 'RES_N9999_u001'").fetchone()[0]
            n_lot = conn.execute("SELECT COUNT(*) FROM resultats_lots WHERE resultat_id = 'RES_N9999_u001'").fetchone()[0]
            n_soum = conn.execute("SELECT COUNT(*) FROM resultats_soumissionnaires WHERE resultat_id = 'RES_N9999_u001'").fetchone()[0]
            conn.close()

            self.assertEqual(n_res, 1)
            self.assertEqual(n_lot, 1)
            self.assertEqual(n_soum, 1)
            self.assertEqual(len(stats["anomalies"]), 1)

    # ------------------------------------------------------------------ 16
    def test_16_extract_bulletin_backfills_date_parution_and_date_iso(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test.db"
            logs_dir = Path(tmp) / "logs"
            con = sqlite3.connect(db_path)
            _create_llm_schema(con)
            # Bulletin 9999 : avec avis -> backfill depuis annonces_avis + deadline +21j
            con.execute(
                """
                INSERT INTO annonces_avis (id, numero_bulletin, date_parution, date_parution_iso, date_limite_depot)
                VALUES ('Quotidien_N9999_avis_001', 'Quotidien N°9999', '29/12/2026', '2026-12-29', NULL)
                """
            )
            con.execute(
                "INSERT INTO resultats_marches (id, bulletin, date_parution, date_iso) VALUES ('RES_N9999_u001', 'Quotidien N°9999', NULL, '')"
            )
            # Bulletin 9998 : sans avis -> fallback date.today()
            con.execute(
                "INSERT INTO resultats_marches (id, bulletin, date_parution, date_iso) VALUES ('RES_N9998_u001', 'Quotidien N°9998', '', NULL)"
            )
            con.commit()
            con.close()

            with patch.object(llm_ext, "LOGS_DIR", logs_dir), \
                 patch.object(llm_ext.llm_client, "available", return_value=True), \
                 patch.object(llm_ext.llm_client, "get_stats", return_value={"total_tokens": 0}), \
                 patch.object(llm_ext, "_extract_avis_for_bulletin"), \
                 patch.object(llm_ext, "_extract_resultats_for_bulletin"), \
                 patch.object(llm_ext, "_extract_communiques_for_bulletin"):
                llm_ext.extract_bulletin("9999", db_path=db_path)
                llm_ext.extract_bulletin("9998", db_path=db_path)

            today = datetime.date.today()
            con = sqlite3.connect(db_path)
            r99 = con.execute(
                "SELECT date_parution, date_iso FROM resultats_marches WHERE id = 'RES_N9999_u001'"
            ).fetchone()
            a99 = con.execute(
                "SELECT date_limite_depot, date_limite_depot_iso FROM annonces_avis WHERE id = 'Quotidien_N9999_avis_001'"
            ).fetchone()
            r98 = con.execute(
                "SELECT date_parution, date_iso FROM resultats_marches WHERE id = 'RES_N9998_u001'"
            ).fetchone()
            con.close()

            self.assertEqual(r99, ("29/12/2026", "2026-12-29"))
            self.assertEqual(a99, ("19/01/2027", "2027-01-19"))
            self.assertEqual(r98, (today.strftime("%d/%m/%Y"), today.isoformat()))

    # ------------------------------------------------------------------ 17
    def test_17_sync_via_rest_retries_on_429_and_503(self):
        con = sqlite3.connect(":memory:")
        _create_llm_schema(con)
        con.execute(
            "INSERT INTO annonces_avis (id, numero_bulletin, objet_marche) VALUES ('Quotidien_N9999_avis_001', 'Quotidien N°9999', 'Test')"
        )
        cur = con.cursor()
        env = {"SUPABASE_URL": "https://fake.supabase.co", "SUPABASE_SECRET_KEY": "fake-secret"}

        for status_code in (429, 503):
            with self.subTest(status_code=status_code):
                with patch.dict(os.environ, env, clear=False), \
                     patch("dotenv.load_dotenv"), \
                     patch("time.sleep"), \
                     patch("requests.get", return_value=_FakeHTTPResponse(200, json_data=[])), \
                     patch(
                         "requests.post",
                         side_effect=[
                             _FakeHTTPResponse(status_code, f"transient {status_code}"),
                             _FakeHTTPResponse(201, ""),
                         ],
                     ) as mock_post:
                    total = sync_sb._sync_via_rest(cur, "9999", dry_run=False)
                self.assertEqual(total, 1)
                self.assertEqual(mock_post.call_count, 2)
        con.close()

    # ------------------------------------------------------------------ 18
    def test_18_sync_via_rest_fallback_fk_409_row_by_row(self):
        con = sqlite3.connect(":memory:")
        _create_llm_schema(con)
        con.execute(
            "INSERT INTO resultats_marches (id, bulletin, annonce_avis_id, objet) VALUES ('RES_N9999_u001', 'Quotidien N°9999', 'AVIS_OK', 'Marche A')"
        )
        con.execute(
            "INSERT INTO resultats_marches (id, bulletin, annonce_avis_id, objet) VALUES ('RES_N9999_u002', 'Quotidien N°9999', 'AVIS_MISSING', 'Marche B')"
        )
        cur = con.cursor()
        env = {"SUPABASE_URL": "https://fake.supabase.co", "SUPABASE_SECRET_KEY": "fake-secret"}

        seen_payloads: list[tuple[str, str | None]] = []

        def _fake_post(url, headers=None, json=None, timeout=30):
            if len(json) > 1:
                return _FakeHTTPResponse(409, '{"code":"23503","message":"fk violation"}')
            row = json[0]
            seen_payloads.append((row["id"], row.get("annonce_avis_id")))
            if row["id"] == "RES_N9999_u002" and row.get("annonce_avis_id") == "AVIS_MISSING":
                return _FakeHTTPResponse(409, '{"code":"23503","message":"fk violation"}')
            return _FakeHTTPResponse(201, "")

        with patch.dict(os.environ, env, clear=False), \
             patch("dotenv.load_dotenv"), \
             patch("requests.get", return_value=_FakeHTTPResponse(200, json_data=[])), \
             patch("requests.post", side_effect=_fake_post):
            total = sync_sb._sync_via_rest(cur, "9999", dry_run=False)
        con.close()

        self.assertEqual(total, 2)
        self.assertIn(("RES_N9999_u001", "AVIS_OK"), seen_payloads)
        self.assertNotIn(("RES_N9999_u001", None), seen_payloads)
        self.assertIn(("RES_N9999_u002", "AVIS_MISSING"), seen_payloads)
        self.assertIn(("RES_N9999_u002", None), seen_payloads)

    # ------------------------------------------------------------------ 19
    def test_19_unifier_clean_company_name_redos_resistant_and_lru_cache(self):
        evil = "ENTREPRISE ALPHA " + ("01 23 45 67 " * 25) + "70-12-34-56-78"
        evil2 = "BETA SERVICES " + (" - 70 11 22 33" * 20) + "  "

        t0 = time.perf_counter()
        c1 = unifier.clean_company_name(evil)
        c2 = unifier.clean_company_name(evil2)
        k1 = unifier.compact_key(evil)
        elapsed = time.perf_counter() - t0

        self.assertLess(elapsed, 0.1, f"Trop lent ({elapsed:.4f}s), risque ReDoS")
        self.assertTrue(c1.startswith("ENTREPRISE ALPHA"))
        self.assertTrue(c2.startswith("BETA SERVICES"))
        self.assertTrue(k1)

        self.assertTrue(hasattr(unifier.compact_key, "cache_info"))
        before = unifier.compact_key.cache_info().hits
        k2 = unifier.compact_key(evil)
        after = unifier.compact_key.cache_info().hits
        self.assertEqual(k1, k2)
        self.assertEqual(after, before + 1)

    # ------------------------------------------------------------------ 20
    def test_20_sector_classifier_and_robots_txt_stealth_slug(self):
        cases = [
            ("Construction d'un château d'eau", "Eau, Forages & Assainissement"),
            ("Maîtrise d'œuvre bâtiment", "Études, Audit & Conseil"),
            ("Surveillance électronique", "Gardiennage & Sécurité"),
        ]
        for label, expected in cases:
            with self.subTest(objet=label):
                self.assertEqual(sector_classifier.classify_sector(label), expected)

        from backend import main as backend_main

        fake_request = SimpleNamespace(
            headers={"host": "veillebf.site"},
            url=SimpleNamespace(scheme="https"),
        )
        resp = backend_main.robots_txt(fake_request)
        body = resp.body.decode("utf-8")
        with self.subTest(check="robots_txt_no_stealth_slug"):
            self.assertNotIn(backend_main.STEALTH_ADMIN_SLUG, body)
            self.assertIn("Sitemap: https://veillebf.site/sitemap.xml", body)


if __name__ == "__main__":
    unittest.main(verbosity=2)
