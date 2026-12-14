import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import llm_client
import llm_extract_bulletin

ROOT = Path(__file__).resolve().parent.parent
ORIG_DB = ROOT / "marches_publics_burkina.db"


class TestLlmExtractBulletin(unittest.TestCase):
    def test_llm_extract_avis_lots_communique_and_idempotence(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_copy = Path(tmpdir) / "test_marches.db"
            shutil.copy2(ORIG_DB, db_copy)

            conn = sqlite3.connect(db_copy)
            conn.execute("DELETE FROM detail_lots WHERE annonce_id LIKE 'Quotidien_N9999_%'")
            conn.execute("DELETE FROM annonces_avis WHERE id LIKE 'Quotidien_N9999_%'")
            conn.execute("DELETE FROM communiques WHERE id LIKE 'COM_FROM_Quotidien_N9999_%'")

            long_txt_avis = (
                "Avis de demande de prix N°2026-099/TEST/SG/DMP pour l'acquisition de matériel informatique. "
                "Montant prévisionnel : 50 000 000 FCFA TTC. Garantie de soumission : 1 000 000 FCFA. "
                "Dépôt des offres le 30/12/2026 à 09h00 TU à la Direction des Marchés Publics."
            )
            long_txt_com = (
                "COMMUNIQUÉ DE REPORT : Le PRCP porte à la connaissance des soumissionnaires que la date limite "
                "de dépôt des offres relative au dossier N°2026-088/TEST est reportée au 28/12/2026 à 09h00 TU "
                "et une visite de site est programmée."
            )
            conn.execute(
                """
                INSERT INTO annonces_avis (id, numero_bulletin, date_parution, objet_marche, autorite_contractante, texte_integral, remarque)
                VALUES ('Quotidien_N9999_avis_001', 'Quotidien N°9999', 'Jeudi 10 décembre 2026', 'Acquisition matériel', 'MINISTERE TEST', ?, '')
                """,
                (long_txt_avis,),
            )
            conn.execute(
                """
                INSERT INTO detail_lots (annonce_id, numero_lot, titre, montant_fcfa, caution_fcfa)
                VALUES ('Quotidien_N9999_avis_001', 'Lot 1', 'Ancien lot obsolète', 1000, 10)
                """
            )
            conn.execute(
                """
                INSERT INTO annonces_avis (id, numero_bulletin, date_parution, objet_marche, autorite_contractante, texte_integral, remarque)
                VALUES ('Quotidien_N9999_avis_002', 'Quotidien N°9999', 'Jeudi 10 décembre 2026', 'Communiqué de report', 'MINISTERE TEST', ?, '')
                """,
                (long_txt_com,),
            )
            conn.commit()
            conn.close()

            def fake_chat_json(system, user, schema_hint=""):
                if "Quotidien_N9999_avis_001" in user:
                    return {
                        "est_communique": False,
                        "reference_dossier": "2026-099/TEST/SG/DMP",
                        "objet_marche": "Acquisition de matériel informatique",
                        "autorite_contractante": "MINISTERE TEST",
                        "type_procedure": "Demande de prix",
                        "categorie_marche": "Fournitures et Services courants",
                        "budget_previsionnel_fcfa": 50000000,
                        "garantie_soumission_fcfa": 1000000,
                        "cout_acquisition_dossier_fcfa": 50000,
                        "date_limite_depot": "30/12/2026",
                        "date_limite_depot_iso": "2026-12-30",
                        "heure_limite_depot": "09:00",
                        "allotissement_type": "Alloti",
                        "nombre_lots": 2,
                        "lieu_depot_offres": "Direction des Marchés Publics",
                        "date_heure_ouverture_plis": "30/12/2026 à 09:00 TU",
                        "lieu_ouverture_plis": "Salle DMP",
                        "delai_execution_jours": 30,
                        "delai_validite_offres_jours": 60,
                        "qualifications_ou_agrement": "Agrément informatique",
                        "signataire_nom_fonction": "Le PRCP",
                        "contacts_renseignements": "Tél: 25 30 00 00",
                        "lots": [
                            {"numero_lot": "Lot 1", "titre": "Postes de travail", "montant_fcfa": 30000000, "caution_fcfa": 600000},
                            {"numero_lot": "Lot 2", "titre": "Serveurs", "montant_fcfa": 20000000, "caution_fcfa": 400000},
                        ],
                    }
                if "Quotidien_N9999_avis_002" in user:
                    return {
                        "est_communique": True,
                        "type_communique": "Prorogation",
                        "reference_dossier": "2026-088/TEST",
                        "objet_marche": "Report de date limite",
                        "autorite_contractante": "MINISTERE TEST",
                        "signataire_nom_fonction": "Le PRCP",
                    }
                return {}

            with patch.object(llm_client, "available", return_value=True), \
                 patch.object(llm_client, "chat_json", side_effect=fake_chat_json):
                # Run 1
                stats1 = llm_extract_bulletin.extract_bulletin("9999", only="avis", db_path=db_copy)
                self.assertEqual(stats1["avis_updated"], 1)
                self.assertEqual(stats1["avis_routed_communiques"], 1)
                self.assertEqual(stats1["anomalies"], [])

                conn = sqlite3.connect(db_copy)
                conn.row_factory = sqlite3.Row
                row1 = conn.execute("SELECT * FROM annonces_avis WHERE id='Quotidien_N9999_avis_001'").fetchone()
                self.assertIsNotNone(row1)
                self.assertEqual(row1["reference_dossier"], "2026-099/TEST/SG/DMP")
                self.assertEqual(row1["budget_previsionnel_fcfa"], 50000000)
                self.assertEqual(row1["nombre_lots"], 2)
                self.assertIn("[VALIDE_AUTO_LLM]", row1["remarque"] or "")

                lots1 = conn.execute("SELECT * FROM detail_lots WHERE annonce_id='Quotidien_N9999_avis_001' ORDER BY numero_lot").fetchall()
                self.assertEqual(len(lots1), 2)
                self.assertEqual(lots1[0]["titre"], "Postes de travail")
                self.assertEqual(lots1[1]["titre"], "Serveurs")

                row2 = conn.execute("SELECT * FROM annonces_avis WHERE id='Quotidien_N9999_avis_002'").fetchone()
                self.assertIsNone(row2)
                com2 = conn.execute("SELECT * FROM communiques WHERE id='COM_FROM_Quotidien_N9999_avis_002'").fetchone()
                self.assertIsNotNone(com2)
                self.assertEqual(com2["type_communique"], "Prorogation")
                conn.close()

                # Run 2 (idempotence without --force)
                stats2 = llm_extract_bulletin.extract_bulletin("9999", only="avis", db_path=db_copy)
                self.assertEqual(stats2["avis_updated"], 0)
                self.assertEqual(stats2["avis_skipped"], 1)


if __name__ == "__main__":
    unittest.main()
