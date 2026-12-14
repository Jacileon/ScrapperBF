# Pipeline 100 % Automatique — Veille BF (GitHub Actions + API LLM + R2 + Supabase + Front)

## 1. Architecture du flux

```
Cron GitHub Actions (lun-ven toutes les 30 min, 6h–20h UTC ; week-end toutes les 3h)
  │
  ├─► 1. `scripts/ci_state.py pull` : restaure `marches_publics_burkina.db` depuis Cloudflare R2
  │
  ├─► 2. `recuperer_nouveaux_pdf_quotidien.py` :
  │       ├─ Interroge l'API SECOP et télécharge les nouveaux PDFs
  │       ├─ Archive PDF + MD dans Cloudflare R2 (`_r2_upload_pdf` / `_r2_upload_md`)
  │       ├─ Découpe Avis (`segment_and_crop_avis.py`) & Résultats (`resultats_md_splitter.py`)
  │       ├─ Ingestion initiale (`ingest_bulletin.py` + `enrich_avis_from_md.py`)
  │       ├─ Extraction & structuration des Communiqués (`agent_extracteur_communiques.py` + `agent_structureur_communiques.py`)
  │       ├─ 4c. Extraction cognitive via API LLM (`llm_extract_bulletin.py`) :
  │       │       • Avis + `detail_lots` + routage faux avis → `communiques` + `validate_avis()`
  │       │       • Résultats + lots (`numero_lot` entier strict) + soumissionnaires
  │       │       • Communiqués structurés
  │       │       • Rapport écrit dans `logs/llm_extract_<num>.json` + alerte admin si anomalies > 0
  │       ├─ Rapprochement résultats ↔ avis (`link_avis_resultats.py`)
  │       ├─ Synchronisation ciblée vers Supabase prod (`sync_bulletin_to_supabase.py` — PG_DSN ou repli REST HTTPS)
  │       └─ `synchroniser_plateforme()` :
  │               • Unification entreprises + calendrier bulletins
  │               • `export_resultats_to_front.py` + `export_db_to_front.py`
  │               • Alertes abonnés (`backend/jobs.py`)
  │               • `publier_front()` : upload `front/data.js`, `front/data.json`, `front/data_resultats.js` vers R2
  │
  ├─► 3. Commit + Push git automatique des assets front (`data.js`, `data.json`, `data_resultats.js`) → déploiement Vercel
  │
  └─► 4. `scripts/ci_state.py push` (`if: always()`) : sauvegarde `marches_publics_burkina.db` dans R2
```

---

## 2. Secrets GitHub Actions à configurer
Dans le dépôt GitHub → **Settings > Secrets and variables > Actions** :

| Secret | Rôle | Obligatoire |
|---|---|---|
| `R2_ACCOUNT_ID` | Identifiant compte Cloudflare R2 | Oui |
| `R2_ACCESS_KEY_ID` | Clé d'accès R2 | Oui |
| `R2_SECRET_ACCESS_KEY` | Clé secrète R2 | Oui |
| `R2_BUCKET` | Nom du bucket R2 (défaut : `bulletins-pdf`) | Optionnel |
| `SUPABASE_URL` | URL projet Supabase (`https://<ref>.supabase.co`) | Oui (sync REST) |
| `SUPABASE_SECRET_KEY` | Clé secrète / service role Supabase | Oui (sync REST) |
| `PG_DSN` | DSN Postgres direct (si IPv6/direct accessible) | Optionnel |
| `EXTRACT_LLM_API_KEY` | Clé API LLM compatible OpenAI (extraction cognitive) | Oui pour l'extraction auto |
| `EXTRACT_LLM_BASE_URL` | URL de base OpenAI-compat (ex. `https://api.openai.com/v1`, `https://openrouter.ai/api/v1`, Gemini OpenAI endpoint…) | Optionnel |
| `EXTRACT_LLM_MODEL` | Identifiant du modèle (défaut : `gpt-4o-mini`) | Optionnel |

---

## 3. Relancer manuellement un bulletin (rattrapage)
1. Ouvrir **Actions > Veille horaire (bulletins BF) > Run workflow**.
2. Saisir le numéro du bulletin dans `reprocess` (ex. `4550`).
3. Cliquer sur **Run workflow** : le pipeline exécute `python recuperer_nouveaux_pdf_quotidien.py --reprocess 4550`.

En ligne de commande locale, pour re-extraire uniquement via l'API LLM :
```powershell
python llm_extract_bulletin.py --bulletin 4550 --force
```

---

## 4. Rapports et logs
- Rapport structuré par bulletin : `logs/llm_extract_<num>.json` (compteurs `avis_updated`, `resultats_updated`, `communiques_updated`, `anomalies`, `llm_usage`).
- En cas d'anomalie de validation (`anomalies > 0`), une notification est créée automatiquement dans la table `notifications` pour tous les utilisateurs `role = 'admin'`.
