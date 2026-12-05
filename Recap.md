# Recapitulatif des modifications

## 2026-12-05 — Indexation Markdown et texte source des marchés — by ChatGPT
- Ajout de `texte_integral` dans SQLite et Postgres pour conserver le Markdown original des avis.
- `ingest_bulletin.py` enregistre désormais le contenu Markdown complet à chaque ingestion.
- `index_markdown.py` a indexé 9 317 avis, dont 9 274 textes Markdown récupérés.
- Création de l’index full-text SQLite `annonces_avis_fts` avec 9 317 entrées.
- Ajout de l’endpoint authentifié `GET /api/markets/{token}/source` sans lecture de chemin arbitraire.
- Ajout du bouton **Voir le texte source** dans la fiche marché, avec chargement à la demande pour préserver les performances.
- Ajout de `scripts/sync_markdown_to_supabase.py` pour synchroniser les textes vers Postgres avec `DATABASE_URL`.
- Mise à jour de `database_schema.py` et `backend/schema_postgres.sql`.
- Vérifications : compilation Python, index FTS et `git diff --check` réussis.

## 2026-12-05 — Normalisation des dates & montants (Bloc 1)

### Demande
- Auditer puis normaliser les dates et montants de `marches_publics_burkina.db` (formats mixtes, nombreux nuls issus de l'extraction LLM de PDF). Ne rien inventer, ne pas toucher à Supabase/Postgres en prod.

### Audit (lecture seule) — `scripts/tools/audit_dates_prix.py`
- **`annonces_avis`** (9 317) : `date_parution` 9 317/9 317 convertibles en ISO ; `date_limite_depot` 702 vides, 8 576 convertibles ; `date_heure_ouverture_plis` 9 032 vides.
- **`resultats_marches`** (7 007) : `date_parution` 1 403 vides ; `date_iso` existante mais **erronée** (ex. `20/10/2026` stockée `2026-01-01`, année seule).
- **`communiques`** (701) : `date_parution` 701/701 convertibles ; `nouvelle_date_limite`/`ancienne_date` majoritairement vides.
- **Montants** : `budget_previsionnel_fcfa` 3 185 NULL + 12 à 0 ; `garantie_soumission_fcfa` 4 110 NULL ; aucun montant négatif. 0 négatif partout.

### Normalisation (idempotente) — `scripts/tools/normalize_dates_prix.py`
- **Dates** : colonnes brutes **inchangées** (affichage FR préservé) ; alimentation d'une colonne canonique ISO `AAAA-MM-JJ` par date, calculée avec le **même parseur que le front** (`export_db_to_front.parse_date_to_iso`). Vides/non analysables → **NULL** (rien inventé).
  - `annonces_avis` : nouvelles colonnes `date_parution_iso` (9 317), `date_limite_depot_iso` (8 576 ; 702 vides → NULL).
  - `communiques` : nouvelle colonne `date_parution_iso` (701).
  - `resultats_marches.date_iso` : **recalculée depuis `date_parution`** → les ~2 109 valeurs fausses `2026-01-01` sont corrigées (0 restant).
- **Montants** : aucune valeur fabriquée ; les montants stockés à `0` (= « non chiffré ») ramenés à **NULL** (28 au total : 12 budgets avis + 8+8 budgets résultats). Les valeurs renseignées ne sont jamais modifiées.
- **Idempotence vérifiée** : 2ᵉ passage `--apply` ⇒ `0 date / 0 montant`. Testé d'abord sur copie `.db`, sauvegarde `.bak-bloc1` de la base réelle avant application.

### Cohérence export front
- `export_db_to_front.py` : préfère désormais les colonnes canoniques `*_iso` si présentes (sinon recalcul à la volée, via un lecteur tolérant `_row_get` compatible bases non normalisées / Postgres).
- Montants NULL/0 affichés **« N.C. »** (au lieu de `—`/`0`) dans `format_amount` (Python) et `window.fmtAmount` (`export_db_to_front.py` + `web/app/assets/live-data.js`).
- `data.js`/`data.json` (bundles statiques hérités, non chargés par les pages qui utilisent `live-data.js`) laissés tels quels pour éviter un diff inutile de 1,4 Mo.

### Vérifications
- `py_compile` OK sur les 2 scripts + `export_db_to_front.py` ; `git diff --check` OK ; export relancé sur base réelle : `ready=True`, 9 317 marchés, 839,73 Md FCFA.
- **Prod non touchée** (SQLite local + scripts uniquement).

## 2026-12-05 — BLOC 2 & 3 : texte source de la fiche marché + gating par offre

### Demande
- BLOC 2 : afficher le texte source intégral de l'avis dans la fiche, et proposer ce texte quand des champs structurés (critères présélection / garantie) sont absents.
- BLOC 3 : gater `GET /api/markets/{token}/source` par offre (Pro/Entreprise = accès complet ; Gratuit = message « Document en cours de numérisation », pas d'erreur brute). Vérifier la cohérence des PDF `/bulletins_pdf/*` avec `archives_pdf`.

### Contexte / coordination (⚠ à lire avant merge)
- Worktree `claude/bloc23-fiche-source-267f78` coupé par erreur de `main` (~21 commits de retard) ; réinitialisé sur `ui-clone-veille-bf` (base SaaS réelle).
- Le checkout principal porte un gros **travail NON commité** sur `ui-clone-veille-bf` (routes_data.py, market.html, export_db_to_front.py, schema_postgres.sql, plans.py, deps.py…). Il contient déjà un `/source` **simple** renvoyant `{id,title,source_file,markdown}` lu sur une colonne `annonces_avis.texte_integral` (migration menée par la session « données »).
- Mon implémentation est volontairement **compatible/superset** : elle renvoie aussi `id`, `title`, `markdown` (= `annonces_avis.texte_integral` si la colonne existe, sinon vide), plus gating + sections reconstituées + communiqués liés. **Conflits attendus à la réconciliation** sur `backend/routes_data.py` et `web/app/market.html` : garder la version gatée (celle-ci).

### Actions réalisées
- `backend/routes_data.py` : nouvel endpoint `GET /api/markets/{market_ref}/source` (`require_user`).
  - Gratuit (sans feature `archives_pdf`) → HTTP 200 `{available:false, gated:true, message:"Document en cours de numérisation…"}`.
  - Pro/Entreprise → `{available:true, markdown, document{bulletin,pages,date_parution,source_file}, pdf_url (/bulletins_pdf/…), sections[] (reconstitution lisible depuis json_brut), communiques[] (texte_integral rapproché par référence normalisée), fields{qualifications,garantie_fcfa}}`.
  - 404 si marché inconnu. Dégradation propre si la colonne `texte_integral` ou la table `communiques` est absente.
- `web/app/market.html` : bouton « Voir le texte source » (carte Source officielle) + panneau `#source-pane` (texte intégral, PDF officiel, sections, communiqués) ; carte gatée inline pour le Gratuit (icône/CTA offres). Quand `Qualifications` ou `Garantie` sont absents, lien « ↳ texte source » au lieu d'un simple fallback.
- `/bulletins_pdf/*` (dans `backend/main.py`) : déjà gaté de façon cohérente (mois en cours libre pour comptes connectés, archives antérieures = Pro+/`archives_pdf`) — **aucune modification**, conforme.

### Tests
- `py_compile backend/routes_data.py` OK ; `node --check` des scripts inline de `market.html` OK.
- Appels directs sur DB réelle : Pro/Entreprise → `available:true` (markdown 3961 car., pdf, sections, communiqués liés type CONVOCATION) ; Gratuit → gated+message ; référence inconnue → 404 ; import `backend.main.app` OK.

---

## 2026-12-02 03:12 UTC
- **Demande :** Ré-extraction cognitive (ZÉRO regex) de tous les fichiers `.md` du bulletin `N4540` dans `resultats_decoupes_md/2026/termine/` et sauvegarde dans `marches_publics_burkina.db` via `extract_and_load_resultats.save_resultat_to_db` (`sqlite3.connect(..., timeout=30)`).
- **Actions réalisées :**
  - Identification des 59 fichiers `.md` du bulletin `N4540` dans `resultats_decoupes_md\2026\termine\` (couvrant les unités `u001` à `u025`).
  - Lecture directe et extraction cognitive (sans regex) des métadonnées, lots, budgets, attributaires provisoires et soumissionnaires pour chaque dossier.
  - Chargement en base de données SQLite (`marches_publics_burkina.db`) via `extract_and_load_resultats.save_resultat_to_db` en 11 lots (`load_batch1.py` à `load_batch11.py`).
  - Tous les 59 fichiers (28 dossiers distincts) ont été traités et sauvegardés avec succès.


---

## 2026-12-02 — 03:13

### Demande
- Ré-extraction cognitive parallèle (5 agents, zéro regex) des bulletins `N4541`, `N4540`, `N4539`, `N4538` et `N4537`.

### Actions effectuées
- **`N4541`** (`49` fichiers `.md`) : **20 dossiers / 44 lots / 207 soumissionnaires** sauvegardés dans `marches_publics_burkina.db`.
- **`N4540`** (`59` fichiers `.md`) : **28 dossiers** sauvegardés dans `marches_publics_burkina.db`.
- **`N4539`** (`79` fichiers `.md`) : **25 marchés / 46 lots / 133 soumissionnaires** sauvegardés dans `marches_publics_burkina.db`.
- **`N4538`** (`82` fichiers `.md`) : **18 dossiers** sauvegardés (dont AMI CHU-PALA 32 lots).
- **`N4537`** (`54` fichiers `.md`) : **17 dossiers / 43 lots** sauvegardés.
- **Export front** : régénération de `web/app/assets/data_resultats.js` via `export_resultats_to_front.py`.


---

## 2026-12-02 — 03:21

### Demande
- Réorganiser correctement `/radar.html` (`web/app/radar.html`), trop chargé d'informations notamment lorsqu'il y a beaucoup d'entreprises surveillées.

### Actions effectuées
- **`web/app/radar.html`** :
  - **Navigation en 3 onglets dédiés (`.rd-tabs`)** au lieu d'un long empilement de sections :
    1. **Concurrents** : radar visuel + ajout + liste filtrable et paginée des entreprises surveillées.
    2. **Opportunités détectées** : tableau dédié aux avis interceptés avec badge de compteur, archivage, suivi et export CSV.
    3. **Canaux & Filtres d’écoute** : configuration WhatsApp/Email/SMS et critères (mots-clés, secteurs, budget, autorités).
  - **Gestion adaptée à un grand nombre d'entreprises surveillées** :
    - **Radar SVG plafonné au Top 12** des concurrents les plus actifs (avec infobulle au survol) pour éviter tout chevauchement de points et libellés.
    - **Barre d'outils dédiée (`.rc-toolbar`)** : recherche instantanée (`#rc-filter-q`), tri (`#rc-sort` : *Plus de victoires*, *Meilleur taux*, *Gain récent*, *Nom A–Z*) et bascule **Tableau / Cartes** (passage automatique en vue tableau compact dès qu'il y a plus de `6` entreprises surveillées).
    - **Pagination progressive** (`10` entreprises affichées par défaut + bouton *Afficher plus*) et liens directs vers les fiches `entreprises.html?nom=...`.
    - Harmonisation des badges et interrupteurs avec les variables CSS (compatibilité mode clair et sombre).


---

## 2026-12-02 — 03:27

### Demande
- Améliorer le radar visuel (corriger les initiales ambiguës `SS`/`SP`, la limitation `Top 12`, l'interface et l'animation) sur `web/app/radar.html`.

### Actions effectuées
- **`web/app/radar.html`** :
  - **Nouveau cadran radar tactique (`.rd-dial`)** : fond sombre émeraude, graduations circulaires tous les `15°`, anneaux pointillés (*Menace max* / *Veille*), cœur central pulsant (`rd-core-pulse`) et faisceau de balayage avec dégradé lumineux (`#rdbeam`).
  - **Étiquettes intelligentes sans collision (`shortRadarLabel`)** : remplacement des initiales ambiguës (`SS`, `SP`) par le nom court distinctif de chaque entreprise dans une pastille lisible (avec suffixe `·2` automatique en cas d'homonyme) et placement en spirale d'or (`137,5°`) avec alternance radiale pour éviter tout chevauchement même au-delà de `12` cibles.
  - **Contrôles en direct (`.rd-scope-top`)** : bascule **Top 12 / Voir les X** (`#rd-scope-mode`) et **Pause / Play** du balayage (`#rd-sweep-toggle`), plus pastille animée de statut.
  - **HUD cible interactif (`#rd-hud`) + Légende** : affichage en temps réel au survol ou au clic d'un point (nom complet, victoires, soumissions, taux de réussite et bouton direct `Fiche`).


---

## 2026-12-02 — 03:30

### Demande
- Améliorer encore l'animation du radar sur `web/app/radar.html`.

### Actions effectuées
- **`web/app/radar.html`** :
  - **Moteur d'animation synchronisé 60 fps (`startRadarLoop` via `requestAnimationFrame`)** :
    - Balayage continu à `72°/s` mémorisé (`ST.sweepDeg`) pour que Pause/Play reprenne exactement à la même position sans saut.
    - **Écho phosphorescent au passage du faisceau (`.rd-ping` & `.rd-blip.swept`)** : chaque cible s'illumine, pulse et émet un anneau d'onde verte/dorée au moment exact où le rayon laser traverse son azimut (`data-bearing`), avec rémanence progressive sur `56°`.
  - **Effets visuels enrichis** :
    - Faisceau bicouche (`#rdbeamWide` sur `55°` + `#rdbeamCore` lumineux sur `18°`) avec étincelle périphérique (`.rd-spark`).
    - Onde sonar périodique (`.rd-sonar-wave`) se propageant du centre vers la bordure toutes les `4,8 s`.
    - **Réticule de verrouillage rotatif (`#rd-reticle` / `.rd-reticle-ring`)** qui se déplace sur la cible survolée ou cliquée.


---

## 2026-12-02 — 09:34

### Demande
- Réorganiser l'ensemble du projet (arborescence du dépôt + cohérence des pages web).

### Actions effectuées
- **Nettoyage & structuration de la racine (`ScrapperBF/`)** — `112` fichiers déplacés sans casser d'imports ni de références actives (`216` → `104` fichiers à la racine) :
  - **`archive/db_backups/`** : `5` sauvegardes `.db.bak_*` et `5` anciennes bases inutilisées (`dgcmef.db`, `marches.db`, `marches_bf.db`, `marches_publics.db`, `scrapper_marches.db`). Seule `marches_publics_burkina.db` reste à la racine.
  - **`logs/`** : `5` anciens logs `logs_agent_extraction_*.log` et `clean_lines.txt`.
  - **`archive/samples/`** : `Quotidien N°4513.pdf`, `UC-9e2de210-*.pdf`, `th.jpg`.
  - **`docs/audits/`** : `9` documents d'audit, prompts et notes (`AMELIORATIONS.md`, `AUDIT_*.md`, `PROMPTS_STITCH.md`, `suggestion.md`, `DEPLOIEMENT.md`, `guide_split_architecture.md`).
  - **`exports/worklists/`** : `6` fichiers `.csv` et `3` JSON de benchmark (`bench_*.json`).
  - **`tests/manual/`** : `16` scripts manuels `test_*.py`.
  - **`scripts/checks/`**, **`scripts/tools/`**, **`scripts/workers/`**, **`scripts/communiques/`**, **`scripts/monitoring/`**, **`scripts/ingestion/`** : `59` scripts utilitaires / workers autonomes organisés par rôle (avec injection de `_ROOT` sur `sys.path`).
- **Corrections et harmonisation Web (`web/app/` & `backend/main.py`)** :
  - **`web/app/profil.html`** : suppression d'un bloc CSS orphelin avec accolade fermante isolée (`76/77` → `76/76` accolades équilibrées).
  - **`web/app/suivis.html`** & **`web/app/assets/shell.js`** : remplacement des couleurs blanches/claires figées (`#fff`, `#ecfdf5`) par les variables CSS (`var(--surface)`, `var(--primary-light)`, `var(--primary)`) pour un rendu propre en mode sombre ; ajout des raccourcis `Mon espace & Équipe`, `Mon compte & Clés API` et `Support & Tickets` dans le menu utilisateur.
  - **`web/app/companies.html`** & **`backend/main.py`** : alignement des redirections (`companies.html` → `entreprises.html`, `/alerts` → `/radar.html`, `/intelligence` → `authorities.html`, `/bulletins` → `dashboard.html`, `/recherche` → `markets.html`).
- **Documentation** : ajout du tableau d'organisation du dépôt dans `README.md`.


---

## 2026-12-02 — 11:45

### Demande
- Réorganiser et relier toutes les pages web entre elles (notamment de `accueil.html` vers `dashboard.html`).
- Concevoir l'application autour de vrais comptes utilisateurs avec **Google Auth via Supabase** et améliorer le processus de création de compte depuis l'accueil.
- Sécuriser les URLs avec des jetons opaques signés (`?t=...`) sans exposer d'IDs internes ni permettre l'énumération incrémentale.
- Supprimer les données statiques (`data.js`, `data_resultats.js`, `data_bulletins.js`) au profit d'un chargement 100 % dynamique depuis l'API Python et la base de données.

### Modifications effectuées
- **Authentification Google (Supabase) & comptes stricts (`backend/` + `web/app/`)** :
  - `backend/config.py`, `.env.example`, `backend/schema_postgres.sql` : ajout de la configuration Supabase (`SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_JWT_SECRET`) et des colonnes `supabase_uid` / `avatar_url` sur `users`.
  - `backend/routes_auth.py` : ajout de `GET /api/auth/config` et `POST /api/auth/supabase` (vérification du jeton Supabase, liaison/création de compte, attribution du cookie `httpOnly` `veillebf_session`, retour `{user, is_new_user}`).
  - `web/app/auth-callback.html`, `web/app/assets/auth.js`, `web/app/login.html`, `web/app/register.html`, `web/app/forgot-password.html`, `web/app/assets/saas.css` : intégration complète de « Continuer avec Google (Supabase) », liens de retour vers `accueil.html` et redirection onboarding vers `profil.html?onboarding=1`.
  - `web/app/assets/shell.js` & `backend/main.py` : verrouillage strict des pages applicatives si non connecté (écran d'invitation Google / Connexion / Inscription), affichage dynamique du menu, avatar Google, stats latérales en direct (`/api/stats`), liens entre `accueil.html`, `dashboard.html` et toutes les sections, protection authentifiée de `/bulletins_pdf/*` et en-têtes anti-cache sur `live-data.js`, `auth.js`, `session.js`.
- **Jetons opaques signés anti-énumération & isolation IDOR (`backend/security.py`, `backend/deps.py`, routes & front)** :
  - Ajout de `encode_opaque_id` / `decode_opaque_id` et des résolveurs stricts `resolve_opaque_str` / `resolve_opaque_user_int` (rejet HTTP 404 des IDs bruts, séquentiels ou altérés, et isolation par propriétaire sur les ressources privées).
  - Mise à jour de toutes les routes API (`routes_data.py`, `routes_intel.py`, `routes_suivis.py`, `routes_dossiers.py`, `routes_support.py`, `routes_coffre.py`, `routes_alertes.py`, `routes_equipe.py`, `routes_radar.py`, `routes_notifications.py`, `routes_profil.py`, `routes_billing.py`, `routes_groupements.py`) et des exporteurs (`export_db_to_front.py`, `export_resultats_to_front.py`) pour émettre et exiger des jetons opaques (`mkt_...`, `com_...`, `aut_...`, `res_...`, `ent_...`, `dos_...`, `pc_...`, `al_...`, `eq_...`, `tk_...`, `doc_...`, `key_...`).
- **Site 100 % dynamique & parcours `accueil.html` -> `profil.html` -> `dashboard.html`** :
  - Création de `web/app/assets/live-data.js` (`window.VBF_LIVE.ready()` / `window.VBF_LIVE.resultats()`) remplaçant `assets/data.js`, `assets/data_resultats.js` et `assets/data_bulletins.js`.
  - Refonte dynamique de `web/app/accueil.html` (section d'inscription express `#signup-express` avec Google OAuth & email, compteurs et dossier vedette en direct via `/api/stats`, état connecté/visiteur dynamique) et bannière d'onboarding sur `web/app/profil.html` (`?onboarding=1`) menant à `dashboard.html`.
  - Migration complète vers l'API dynamique et les URLs opaques `?t=...` de `dashboard.html`, `markets.html`, `market.html`, `authorities.html`, `entreprises.html`, `resultats.html`, `radar.html`, `suivis.html`, `profil.html`, `account.html`, `support.html`, `settings.html`, `pricing.html`, `checkout.html` et `assets/ui.js`.
  - Optimisation de `export_resultats_to_front.py` (précompilation des expressions régulières et mémoïsation des jetons : `34,82 s` -> `9,1 s` à froid) + pré-chauffage en arrière-plan des caches au démarrage dans `backend/routes_data.py` & `backend/main.py` (`/api/data/resultats-live` servi en `0,46 s`).

### Vérifications exécutées
- `node --check` sur tous les scripts inline HTML et fichiers `web/app/assets/*.js` + absence de référence à `data.js`/`data_resultats.js`/`data_bulletins.js` : `AUDIT ERRORS: 0`.
- Compilation Python (`py_compile`) sans erreur.
- Tests E2E contre le serveur `http://127.0.0.1:8000` (`verify_e2e.py`) :
  - `26` pages HTML et assets répondent HTTP `200`.
  - `/api/stats` et `/api/auth/config` valides (`featured.tok` opaque sans `id` brut).
  - `11` endpoints privés retournent strictement `401` sans session.
  - Flux complet avec jetons opaques, rejet `404` sur IDs bruts/séquentiels (`/api/markets/1`, `/api/markets/2`, `/api/alertes/1`, `/api/dossiers/pieces/1`, `/api/radar/<nom_brut>`) et isolation IDOR entre deux comptes testés (`404`/`403`) : `ALL CHECKS PASSED CLEANLY`.

## 2026-12-02 12:31 — Extraction cognitive Quotidien N°4543 & Export
- **Demande** : Lancer un agent cognitif d'extraction sur le PDF d'aujourd'hui (`Quotidien N°4543.pdf`), en réservant le regex uniquement aux communiqués.
- **Actions** :
  - Extraction du texte des 36 pages de `telechargements_pdf/Quotidien N°4543.pdf` vers `scratch/pdf_4543_pages/` et `scratch/pdf_4543_full.txt`.
  - Extraction des communiqués par regex via `agent_extracteur_communiques.py --bulletin 4543` (**4 communiqués** extraits) puis structuration LLM via `agent_structureur_communiques.py --limit 10` (**10/10** structurés par LLM).
  - Extraction cognitive par sous-agent (`scratch/extracted_4543.json`) : **12 avis** et **33 résultats** pour le bulletin du `2026-12-01` (Mardi 01 décembre 2026).
  - Ingestion dans `marches_publics_burkina.db` (**11 avis** et **32 résultats** insérés).
  - Correction dans `export_db_to_front.py` (ligne 413 : `(aid or "").lower()`) et régénération de `web/app/assets/data.js` et `web/app/assets/data.json` (**9259 marchés**, **8474 lots**, **371 bulletins**, **836,55 Md FCFA**).

---

## 2026-12-02 — 12:23 UTC : Durcissement sécurité, masquage de la stack et routes sans `.html`

### Demande utilisateur
- Masquer toutes les extensions `.html` dans les URLs pour empêcher le mapping de l'application.
- Dissimuler la stack technique utilisée (aucun header serveur, pas de Swagger/OpenAPI, aucune mention de framework/SGBD).
- Maximiser la protection contre les attaques (auth gates, rate limiting, protection CSRF, en-têtes CSP/sécurité, jetons opaques signés, suppression d'identifiants en dur).

### Modifications effectuées
1. **Routes propres sans `.html` & masquage complet (`backend/main.py`, `web/app/*.html`, `web/app/assets/*.js`)** :
   - Routes publiques : `/`, `/accueil`, `/offres`, `/tarifs`, `/connexion`, `/inscription`, `/mot-de-passe-oublie`, `/auth-callback`.
   - Routes protégées (redirection `302 -> /connexion?next=...` côté serveur si non connecté) : `/tableau-de-bord`, `/marches`, `/fiche`, `/resultats`, `/entreprises`, `/radar`, `/autorites`, `/mes-marches`, `/espace`, `/profil`, `/mon-espace`, `/compte`, `/paiement`, `/aide`, `/preferences`, `/bulletins`.
   - Route admin furtive : `/vbf-ops-9f4c` (retourne `404` pour tout visiteur anonyme ou non-admin).
   - Blocage `404` sur toutes les URLs `/*.html`, `/admin`, `/docs`, `/redoc`, `/openapi.json`, `/assets/data*.js`, `/assets/data.json`, `.map`/`.bak`/`.sql`/`.db`/`.py`/`.env`, ainsi que sur `/assets/live-data.js`, `/assets/shell.js` et `/assets/ui.js` si non authentifié.
2. **Middleware & en-têtes de sécurité (`backend/security_mw.py`, `server_front.py`, `backend/config.py`)** :
   - Suppression des en-têtes `Server` et `X-Powered-By` (`server_header=False`).
   - Ajout de `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: same-origin`, `Permissions-Policy`, `Cross-Origin-Opener-Policy: same-origin`, `Content-Security-Policy` et `no-store`/`no-cache` sur les pages, APIs et scripts sensibles.
   - Rate limiting IP par fenêtre glissante (`429` après 15 req/60s sur les endpoints d'authentification, 20 req/60s sur `/api/support`, 300 req/60s global `/api/`).
   - Protection CSRF sur les mutations `/api/` (`Origin`/`Referer` -> `403`, `Content-Type` non-JSON -> `415`).
   - Secret JWT aléatoire 64 octets persisté dans `.vbf_secret.key` (`0o600`), et restriction `CORS_ORIGINS`.
3. **Nettoyage des fuites & identifiants (`web/app/login.html`, `web/app/settings.html`, `web/app/support.html`, `web/app/profil.html`, `backend/routes_data.py`, `backend/routes_admin.py`, `backend/routes_api.py`, `backend/routes_auth.py`)** :
   - Suppression des identifiants admin codés en dur dans `web/app/login.html`.
   - Suppression des mentions `FastAPI`, `SQLite`, `uvicorn`, `Python`, `Supabase` visibles côté utilisateur.
   - Remplacement des `id` entiers exposés par des jetons opaques signés (`mkt_`, `res_`, `ent_`, `aut_`, `usr_`, `sub_`, `pay_`).

### Vérifications exécutées
- `py_compile` sur 37 fichiers Python : OK.
- `node --check` sur 6 fichiers JS dans `web/app/assets/` : OK.
- Scan `web/app/` : 0 lien `.html` ou fuite de stack restant.
- Suite E2E sécurité (`verify_security.py`) sur `http://127.0.0.1:8000` : en-têtes, `404` OpenAPI/`.html`/assets privés, redirections `302`, `/vbf-ops-9f4c` furtif (`404`), CSRF (`403`/`415`), jetons opaques `mkt_`, rate limit (`429`) — **tous validés**.

## 2026-12-02 12:50 UTC — Correction des communiqués tronqués dans `marches_publics_burkina.db`

### Modifications demandées
- Identifier dans la table `communiques` de `marches_publics_burkina.db` les communiqués tronqués (`length(texte_integral) < 200` et communiqués récents `bulletin_num >= 4535` coupés avant la fin logique / signature).
- Extraire la suite réelle depuis les PDF correspondants (`telechargements_pdf/Quotidien N°{bulletin_num}.pdf`) aux pages `page+1` et `page+2` avec `pdfplumber`.
- Mettre à jour `texte_integral` dans `marches_publics_burkina.db`.

### Ce qui a été fait
- Inspection de 45 communiqués au total (17 de moins de 200 caractères + 28 récents avec `bulletin_num >= 4535`).
- 35 communiqués tronqués ont été reconstitués et mis à jour dans `marches_publics_burkina.db` (16 communiqués courts + 19 communiqués récents).
- 1 communiqué court (`Quotidien_N4304_com_004`) n'a pas pu être traité car le PDF `Quotidien N°4304.pdf` est absent de `telechargements_pdf/`.

## 2026-12-02 12:55 — Admin complet (Coupons, Messages, Support) & Facturation
- **Demande** : Prévoir l'intégration complète côté admin (paiements, abonnements, tickets support, coupons de réduction, messagerie) et côté client.
- **Actions** :
  - `marches_publics_burkina.db` : Création de la table `coupons` (`code`, `type_remise`, `valeur`, `plan_id`, `max_utilisations`, `utilisations`, `expire_le`, `actif`).
  - `backend/routes_admin.py` : Ajout des endpoints `/api/admin/coupons` (`GET`, `POST`, `PATCH`, `DELETE`) et `/api/admin/messages` (`GET`, `POST` ciblé ou broadcast).
  - `backend/routes_billing.py` : Ajout de `/api/billing/validate-coupon` et prise en charge de `coupon_code` dans `/api/billing/subscribe`.
  - `web/app/admin.html` : Ajout des onglets **Coupons** et **Messages**, ainsi que des boutons **Répondre** et **Fermer** sur les tickets dans l'onglet **Support**.

## 2026-12-02 12:57 — Connexion Google Auth uniquement
- **Demande** : Restreindre l'authentification à Google Auth uniquement (désactiver la connexion/inscription par email).
- **Actions** :
  - `backend/routes_auth.py` : `/api/auth/login`, `/api/auth/register` et `/api/auth/forgot-password` renvoient désormais `403 Forbidden` (« Connexion par Google uniquement »), tout en conservant `/api/auth/supabase` actif pour Google OAuth.
  - `web/app/login.html` & `web/app/register.html` : Suppression des formulaires email/mot de passe, seul le bouton **Google Auth** reste affiché.

## 2026-12-02 13:02 — Audit global & Correction cache-busting CSS/JS
- **Demande** : Vérifier le projet suite au signalement de code cassé et au rendu non stylé de la page de connexion (`login.html`).
- **Actions** :
  - Audit complet : 86 fichiers Python (`py_compile` : 0 erreur), 7 fichiers JS (`node --check` : 0 erreur), 21 pages HTML (scripts inline : 0 erreur, 0 lien interne cassé, 0 endpoint `/api/` manquant).
  - Ajout de `?v=20261202` sur tous les liens `/assets/*.css` et `/assets/*.js` dans 20 pages HTML de `web/app/` pour forcer le rechargement des feuilles de style (notamment `.auth-google-btn` dans `saas.css`).
  - `backend/main.py` : Ajout de `Cache-Control: no-cache` sur les réponses `.css` et `.js` dans `serve_protected_asset`.
  - Tests via `FastAPI TestClient` : `/connexion`, `/inscription`, `/assets/saas.css`, `/assets/app.css`, `/assets/app-shell.css`, `/api/stats`, `/api/billing/plans` (`200 OK`) et `POST /api/auth/login` (`403 Forbidden`).

## 2026-12-02 13:11 — Responsive global (Mobile & Tablette)
- **Demande** : Rendre l'ensemble du projet responsive.
- **Actions** :
  - `web/app/assets/app-shell.css` : Ajout des règles globales mobile/tablette (`min-width: 0` anti-débordement, `.table-wrap`/`.ad-table-wrap` scrollables, adaptation topbar/filtres/modales sous `768px` et grilles 1 colonne sous `540px`).
  - `web/app/assets/saas.css` : Adaptation responsive de `.auth-main`, `.auth-card`, `.lp-nav`, `.lp-hero`, `.account-grid`, `.checkout-wrap` et `.row2` sous `860px` et `540px`.
  - `web/app/profil.html` : Correction de `.prof-panel-grid` (`minmax(min(100%, 290px), 1fr)`) et passage en 1 colonne de `.stat-mini`, `.al-add` et `.prof-tabs` scrollable sous `640px`.
  - `web/app/admin.html` : Adaptation de `.ad-toolbar` en pleine largeur empilée sous `600px`.
  - Vérification de la balise `<meta name="viewport">` sur toutes les pages HTML de `web/app/`.

## 2026-12-02 13:14 — Remplacement des alertes natives & console par modales/toasts pro
- **Demande** : Retirer les alertes natives (`alert`, `confirm`, `prompt`) et logs console, jugés non professionnels, et les remplacer par une interface adaptée.
- **Actions** :
  - `web/app/assets/session.js` : Ajout de `VBF.toast(msg, isError)`, `VBF.confirm(msg, opts)` (modale de confirmation avec support clavier Échap/Entrée) et `VBF.prompt(msg, opts)` (modale de saisie simple ou multiligne).
  - `web/app/admin.html` : Remplacement de `confirm(...)` (suppression utilisateur) par `VBF.confirm(...)` et de `prompt(...)` (réponse ticket) par `VBF.prompt(..., { multiline: true })`.
  - `web/app/radar.html` : Remplacement des `prompt(...)` (ajout mot-clé et autorité contractante) par `VBF.prompt(...)`.
  - `web/app/assets/auth.js` : Remplacement de `alert(msg)` par `VBF.toast(msg, true)`.
  - `web/app/checkout.html` : Suppression de `console.warn(...)`.
  - Vérification syntaxique (`node --check`) : **0 erreur**, **0 occurrence restante**.

## 2026-12-02 15:10 — Déploiement en production sur Vercel
- **Demande** : Déployer le projet sur Vercel.
- **Actions** :
  - Exécution de `vercel --prod --yes` (compte `jacileon`, `Vercel CLI 65.14.0`).
  - Déploiement `READY` : `https://veille-bf.vercel.app` (`dpl_CVMTT89mvyJss4syH2mYZxmjzVRG`).

## 2026-12-03 01:59 — Correction CSS `.vbf-gate-overlay` dans `app-shell.css`
- **Demande** : Correction du blocage visuel de l'overlay paywall (« Passez à une offre supérieure ») affiché sans style en bas de page.
- **Actions** :
  - `web/app/assets/app-shell.css` : Ajout des règles `.vbf-gate-overlay`, `.vbf-gate-card`, `.vbf-gate-ico` et `.vbf-gate-actions` (auparavant présentes uniquement dans `saas.css`).

## 2026-12-03 02:01 — Comptage des résultats par bulletin dans `export_db_to_front.py`
- **Demande** : Correction de l'affichage `0 résultat` pour `Quotidien N°4543` dans le tableau des bulletins.
- **Actions** :
  - `export_db_to_front.py` : Ajout du champ `resultats` dans `bulletins_dict`, alimenté depuis `resultats_marches` (`GROUP BY bulletin`).
  - Régénération de `web/app/assets/data.js` et `web/app/assets/data.json`.

## 2026-12-03 02:05 — Extraction & intégration Quotidien N°4544 (Mercredi 02 déc. 2026)
- **Demande** : Extraire `Quotidien N°4544.pdf` (mercredi) et vérifier la disponibilité du bulletin du jeudi.
- **Actions** :
  - Vérification SECOP : le bulletin du jeudi 03 décembre (`N°4545`) n'est pas encore publié.
  - Extraction des 39 pages de `telechargements_pdf/Quotidien N°4544.pdf` vers `scratch/pdf_4544_pages/`.
  - Communiqués : `agent_extracteur_communiques.py --bulletin 4544` (**3 communiqués** extraits) + `agent_structureur_communiques.py --limit 10` (**10/10** structurés par LLM).
  - Extraction cognitive (`scratch/extracted_4544.json`) et ingestion dans `marches_publics_burkina.db` : **16 avis** et **34 résultats** insérés.
  - Régénération de `web/app/assets/data.js` et `web/app/assets/data.json` (**9 275 marchés**, **8 474 lots**, **372 bulletins**, **838,73 Md FCFA**).

## 2026-12-03 09:49 — Extraction & intégration Quotidien N°4545 (Jeudi 03 déc. 2026)
- **Demande** : Extraire et intégrer le bulletin du jour (`Quotidien N°4545.pdf`).
- **Actions** :
  - Extraction des 49 pages de `telechargements_pdf/Quotidien N°4545.pdf` vers `scratch/pdf_4545_pages/`.
  - Communiqués : `agent_extracteur_communiques.py --bulletin 4545` (**3 communiqués** extraits) + `agent_structureur_communiques.py --limit 10` (**10/10** structurés par LLM).
  - Extraction cognitive (`scratch/extracted_4545.json` : 16 avis, 36 résultats) et ingestion dans `marches_publics_burkina.db` (**16 avis** et **32 résultats** insérés).
  - Régénération de `web/app/assets/data.js` et `web/app/assets/data.json` (**9 291 marchés**, **8 474 lots**, **373 bulletins**, **839,73 Md FCFA**).

## 2026-12-03 22:24 — Sidebar fixe (`100vh`) sur toutes les routes
- **Demande** : Garder la barre latérale (`.sidebar`) fixe et invariable lors des changements de route, sans que le pied de sidebar descende en bas des pages longues.
- **Actions** :
  - `web/app/assets/app-shell.css` (ligne 24) : Ajout de `position: sticky; top: 0; height: 100vh; max-height: 100vh;` sur `.sidebar`.

## 2026-12-03 22:30 — Correction & test de la section Support Admin & Utilisateurs
- **Demande** : Vérifier si la section ticket support admin et utilisateurs est bien configurée.
- **Actions** :
  - `web/app/admin.html` : Suppression du double `JSON.stringify(...)` sur les appels `VBF.api` (support, coupons, messages — `VBF.api` sérialise déjà `opts.body`) et correction du statut de clôture `'resolu'` → `'ferme'` (aligné sur `routes_support.py`).
  - Test bout-en-bout via `FastAPI TestClient` (`POST /api/support/tickets` → `GET` → `POST /reply` → `PATCH /status` → nettoyage) : tous les statuts `200`/`201 OK`.

## 2026-12-03 22:35 — Export CSV unifié (Résultats, Admin & `VBF.exportCsv`)
- **Demande** : Préparer les sélections et exports CSV.
- **Actions** :
  - `web/app/assets/session.js` : Ajout de `VBF.exportCsv(filename, headers, rows)` (UTF-8 BOM `\uFEFF`, séparateur `;`, notification `VBF.toast`).
  - `web/app/resultats.html` : Ajout du bouton **Exporter CSV** (`#btn-export-res-csv`) exportant les résultats filtrés.
  - `web/app/admin.html` : Ajout du bouton **Exporter CSV** (`#ad-export-csv`) dans la barre d'onglets pour exporter l'onglet actif (Utilisateurs, Abonnements, Paiements, Coupons, Messages, Support).
  - Vérification syntaxique (`node --check`) : **OK** sur `session.js`, `resultats.html` et `admin.html`.

## 2026-12-04 13:04 — Extraction & intégration Quotidien N°4546 (Vendredi 04 déc. 2026)
- **Demande** : Lancer l'extraction sur le PDF d'aujourd'hui (`Quotidien N°4546.pdf`).
- **Actions** :
  - Téléchargement depuis SECOP : `telechargements_pdf/Quotidien N°4546.pdf` (`1.92 Mo`, 52 pages).
  - Communiqués : `agent_extracteur_communiques.py --bulletin 4546` (**3 communiqués**) + `agent_structureur_communiques.py --limit 10` (**10/10** structurés par LLM).
  - Segmentation & ingestion : `segment_and_crop_avis.py` (**26 avis**), `resultats_md_splitter.py` (35 `.md` → **23 dossiers de résultats** insérés via `ingest_bulletin.py`).
  - Export frontend (`export_db_to_front.py`) : `data.js` et `data.json` régénérés (**9 317 marchés**, **8 474 lots**, **374 bulletins**, **839,73 Md FCFA**).

## 2026-12-05 — 09:27
- **Demande** : Retirer l'entrée « Entreprises » de la sidebar.
- **Actions** :
  - Suppression de l'item `Entreprises` (`/entreprises`) dans `NAV` et `MOBILE` de `web/app/assets/shell.js`.
  - Vérification syntaxique avec `node --check web/app/assets/shell.js` (OK).

## 2026-12-05 — 10:22
- **Demande** : Corriger le dashboard en ligne sur Vercel (0 marchés disponibles, 0 secteurs, volume cumulé manquant).
- **Diagnostic** : `/api/data/bootstrap` générait ~20,9 Mo de JSON non compressé, dépassant la limite de 4,5 Mo des Serverless Functions Vercel.
- **Actions** :
  - Ajout de la compression `gzip` (avec mise en cache `gzip_bytes`, ~3,17 Mo) dans `_build_bootstrap_bytes` et `get_bootstrap_data` de `backend/routes_data.py` lorsque `Accept-Encoding: gzip` est envoyé par le navigateur.
  - Vérification `python -m py_compile backend/routes_data.py` (OK).

## 2026-12-05 — 10:30
- **Demande** : Vérifier pourquoi le dashboard en ligne sur Vercel affichait 0 marchés, 0 secteurs et aucun volume cumulé, puis poser un patch avant déploiement.
- **Diagnostic (logs Vercel)** : `psycopg2.errors.UndefinedTable: relation "sqlite_master" does not exist` à la ligne 475 de `export_db_to_front.py` lors de l'exécution de `/api/data/bootstrap` contre Postgres (Supabase).
- **Actions** :
  - `export_db_to_front.py` : utilisation d'`information_schema.tables` au lieu de `sqlite_master` sur connexion Postgres (`hasattr(conn, "_raw")`), déplacement de `window_date_fallback` avant la boucle et sécurisation du tri des dates / pourcentages si `pub_iso` est nul ou `total_annonces == 0`.
  - `export_resultats_to_front.py` : détection Postgres via `hasattr(con, "_raw")` et ajout de `.fetchall()` pour appliquer `_adapt` (`Decimal -> float`).
  - `backend/routes_data.py` : compression `gzip` niveau 9 sur `/api/data/bootstrap` et ajout de la compression `gzip` mise en cache sur `/api/data/resultats-live` pour rester sous la limite 4,5 Mo de Vercel.
  - Tests locaux (`py_compile` + `TestClient` sur `/api/data/bootstrap` et `/api/data/resultats-live` en `gzip`) : 200 OK.

## 2026-12-05 — 11:04
- **Demande** : Mettre à jour la base de production Supabase Postgres avec les bulletins récents (jusqu'au 4 décembre).
- **Actions** :
  - Synchronisation SQLite (`marches_publics_burkina.db`) -> Supabase Postgres (via Session Pooler `aws-0-eu-west-1.pooler.supabase.com`) :
    - `annonces_avis` : +49 (9 225 → 9 274)
    - `resultats_marches` : +103 (6 806 → 6 909)
    - `resultats_lots` : +185
    - `resultats_soumissionnaires` : +789
    - `entreprises` : +9 (24 024 → 24 033)
    - `communiques` : +16 (685 → 701, avec upsert des communiqués corrigés)
  - Vérification sur `https://veille-bf.vercel.app/api/stats` (OK).

## 2026-12-05 — 11:08
- **Demande** : Corriger l'absence des données des 2 et 3 décembre en ligne.
- **Diagnostic** : 43 avis dans `marches_publics_burkina.db` (`N°4543` du 01/12, `N°4544` du 02/12, `N°4545` du 03/12) avaient `id = NULL` en SQLite, rejetés par la contrainte `NOT NULL` de Postgres.
- **Actions** :
  - Attribution d'IDs déterministes (`Q4543_AVIS_001..`, `Q4544_AVIS_001..`, `Q4545_AVIS_001..`) dans SQLite et insertion dans Supabase Postgres (`annonces_avis` = `9 317`).
  - Vérification sur `https://veille-bf.vercel.app/api/stats`.

## 2026-12-05 — 11:22
- **Demande** : Clôture automatique des avis anciens sans date limite, ajustement du sous-titre du tableau de bord, suppression du bouton de recherche dans la topbar, et refonte des filtres sur la page Marchés publics.
- **Actions** :
  - `export_db_to_front.py` & `web/app/assets/live-data.js` : marquage automatique en `closed` (« Clôturé ») des avis publiés avant le `2026-11-01` lorsque la date limite n'est pas renseignée.
  - `web/app/dashboard.html` : mise à jour du sous-titre (`Calendrier officiel des parutions des marchés publics au Burkina Faso et synthèse opérationnelle`).
  - `web/app/assets/shell.js` : suppression du bouton de recherche (`#kbar-open`) dans la topbar.
  - `web/app/markets.html` : agrandissement du champ de recherche, compactage des selects (`Secteur`, `Région`, `Type`, `Tri`), suppression du select `Tous les budgets`, et remplacement du slider `Période` par un slider `Montant` (`0` à `500 M FCFA`, avec presets `Tout`, `≤ 15M`, `≤ 50M`, `≤ 250M`, `≤ 500M`).
  - Vérifications syntaxiques (`py_compile` + `node --check`) OK.

## 2026-12-05 — 11:28
- **Demande** : Ajuster les libellés/boutons de `Mon espace`, réunir `Période` + `Montant` (avec `N.C.`) sur `Marchés publics` et `Résultats`, et passer `jacileonayedji@gmail.com` en administrateur.
- **Actions** :
  - `web/app/profil.html` : titre `Mon espace`, libellé `Compléter son profil`, et inversion des boutons (`Tableau de bord →` en lien simple, `Gérer mon offre →` en bouton vert `.button`).
  - `web/app/markets.html` & `web/app/resultats.html` : affichage simultané des filtres `Période` et `Montant` (`0` à `500 M FCFA` + preset `N.C.` pour les montants non chiffrés).
  - Base Postgres : promotion de `jacileonayedji@gmail.com` (`Jaciel Ayédji`) au rôle `admin`.

## 2026-12-05 — 11:36
- **Demande** : Simplifier les filtres Période/Montant sur `Marchés publics` et `Résultats`, styliser le favicon `logo.svg`, et refondre plusieurs éléments de la page d'accueil `accueil.html`.
- **Actions** :
  - `web/app/markets.html` & `web/app/resultats.html` : suppression du slider `Période` (conservation des boutons `1m`, `3m`, `6m`, `12m`, `Tout`), conservation du slider uniquement pour `Montant` avec affichage au-dessus de la barre (`200 millions F`, `50 millions F`, `Tous les montants`, `Non chiffrés (N.C.)`) et suppression des boutons `≤`.
  - `web/app/assets/logo.svg` : nouveau favicon vectoriel émeraude & or avec cible/radar et monogramme V.
  - `web/app/accueil.html` : menu de navigation déplacé à droite, suppression des mentions `DGCMEF` et `ARCOP`, `URLs chiffrées` → `Information certifiée`, centrage des 4 blocs KPI et remplacement de `FCFA` par `F`, centrage des icônes Radar/WhatsApp/Checklist, tarifs mis à jour (`0 F`, `10 000 F`, `15 000 F`), témoignage `Nadembega Romaric, Directeur de Nago IT SARL`, et alignement à gauche du titre FAQ.

## 2026-12-05 — Ajustements espace, sécurité et classification
- **Espace utilisateur** : suppression du bouton `Tableau de bord` affiché à côté du plan gratuit, retrait des onglets visibles `Activité & Équipe` et `Support & Tickets`, et maintien du bouton `Gérer mon offre` sans flèche.
- **Sidebar** : remplacement des libellés liés à DGCMEF par `Veille BF en direct` et `Veille BF en temps réel`. Le bouton `Contact Support` utilise désormais un lien direct de contact.
- **Administration** : retrait de `jaciel@gmail.com` de la liste des administrateurs automatiques (`backend/config.py` et `.env.example`).
- **Tarification** : offres confirmées à `10 000 F/mois` pour Pro et `15 000 F/mois` pour Entreprise, avec cycles mensuel, trimestriel (-10 %) et annuel (-20 %).
- **Sécurité des données** : le cache frontend ne remplace pas les contrôles backend. `/api/data/bootstrap` reste protégé par session et `/api/data/resultats-live` exige désormais la fonctionnalité `resultats` (`require_feature`), empêchant l’accès aux résultats par un simple utilisateur authentifié sans droit.
- **Performance** : conservation de la compression gzip et des caches serveur/frontend pour éviter de reconstruire les gros payloads à chaque requête.
- **Filtres résultats** : les filtres principaux de `/resultats` restent sur une seule ligne sur écran large et repassent en mode responsive sous 900 px.
- **Classification** : séparation explicite entre `type_procedure` (AO, DP, AMI, etc.), `categorie_marche` historique et `category_family` dérivée. Les valeurs historiques ne sont plus écrasées. La famille dérivée utilise les trois valeurs `Fournitures et Services courants`, `Travaux` et `Prestations intellectuelles`.
- **Secteurs métier** : reclassification des catégories génériques à partir de l’objet du marché afin d’orienter les annonces vers Informatique, Santé, Eau, BTP, etc., tout en conservant la famille administrative séparément.
- **Audit** : constat que `Audit` ne provient pas d’une catégorie administrative source ; il était inféré par le moteur de secteurs à partir du texte des objets. À renommer en `Études & Conseil` ou à retirer lors de la prochaine normalisation métier.
- **Vérifications** : compilation Python réussie pour `backend/routes_data.py` et `export_db_to_front.py`, et `git diff --check` sans erreur.

## 2026-12-05 — Durcissement anti-extraction (rate-limit par compte + journal admin)
- **Demande** : Protéger les ~9 300 marchés contre l'aspiration par un abonné malveillant (bloc 4/5 de la feuille de route sécurité).
- **Actions** :
  - `backend/security_mw.py` : Ajout de seuils de rate-limit **par compte authentifié** (cookie de session, Bearer ou clé d'API — décodage du jeton signé, sans requête base) en plus des seuils par IP existants, sur les endpoints de données en masse. Trois catégories, fenêtres glissantes de 60 s, ajustables par variables d'environnement : `bulk` (`/api/data/bootstrap`, `/api/data/resultats-live`, `/api/export/csv`) = 40/min (`VBF_RL_BULK`), `fiche` (`/api/markets/*`, `/api/data/entreprise`, `/api/data/resultat`) = 200/min (`VBF_RL_FICHE`), `search` (`/api/markets`, `/api/resultats`, `/api/entreprises`, `/api/authorities`) = 150/min (`VBF_RL_SEARCH`). Dépassement → `429`.
  - **Détection d'aspiration** : fenêtre longue (600 req / 300 s, tous endpoints data confondus, via `VBF_RL_ASPIRATION`/`VBF_RL_ASPIRATION_WINDOW`) → `429` + enregistrement d'un incident. Les seuils IP existants (15/60s auth, 20/60s support, 300/60s global) sont inchangés.
  - **Journal persistant** : nouvelle table `scraping_log` (créée paresseusement sur SQLite comme sur Postgres via `ensure_scraping_table`, et déclarée dans `backend/schema_postgres.sql` + index). Enregistrement anti-spam (1 incident / compte / type toutes les 120 s) du compte (user_id/email), de l'IP, de la catégorie, de l'endpoint, du seuil et de la fenêtre. Écriture tolérante aux pannes (ne casse jamais la requête).
  - `backend/routes_admin.py` : Endpoint admin `GET /api/admin/securite` (via `require_admin`, jetons opaques `sec_…`) listant les incidents récents + agrégat 24 h des comptes les plus actifs.
  - `web/app/admin.html` : Nouvel onglet **Sécurité** (table des activités suspectes : date, compte + offre, type, endpoint, seuil, fenêtre, IP).
  - Vérifications : `py_compile` (security_mw, routes_admin, db) **OK** ; `node --check` du JS inline d'admin.html **OK** ; import des modules + smoke-test des classifieurs **OK**.

## 2026-12-05 — SEO classique + SEO pour IA (Bloc 5)
- **Demande** : Mettre en place le SEO (moteurs + IA) du SaaS Veille BF, sans exposer de donnees privees ni fuiter la stack.
- **Actions** :
  - `backend/main.py` : 3 nouvelles routes publiques servies avant le catch-all `/{slug}` :
    - `/robots.txt` (text/plain) : `Allow` sur accueil/offres/tarifs, `Disallow` sur toutes les routes de `PROTECTED_ROUTES`, les pages auth, le slug admin furtif, `/api/`, `/assets/data` et `/bulletins_pdf/` ; ligne `Sitemap:` incluse.
    - `/sitemap.xml` (application/xml) : pages publiques canoniques uniquement (`/` et `/tarifs`), `lastmod` du jour.
    - `/llms.txt` (text/plain) : description du service pour les IA (couverture des sources officielles, offres, mention explicite que les donnees detaillees sont reservees aux comptes connectes).
    - Helper `_public_base()` : origine derivee du header `Host` + `x-forwarded-proto` (fonctionne en local, sur Vercel et sur un domaine custom, sans URL codee en dur).
  - `web/app/accueil.html` : canonical `/`, `robots index,follow`, Open Graph + Twitter Card, JSON-LD `@graph` (Organization + WebSite + Service, areaServed Burkina Faso).
  - `web/app/pricing.html` : ajout meta description (absente), canonical `/tarifs`, Open Graph + Twitter Card, JSON-LD `WebPage` + `Service`.
- **Securite** : aucune page gatee rendue indexable ; les routes privees renvoient toujours 302 -> /connexion et sont en `Disallow`. Le middleware conserve `X-Robots-Tag: noindex` sur `/api/` et les pages auth. canonical/og:url relatifs (pas de domaine en dur) => pas de fuite ni de mauvais domaine.
- **Verifs** : `py_compile backend/main.py` OK ; `FastAPI TestClient` : `/`, `/tarifs`, `/offres`, `/robots.txt`, `/sitemap.xml`, `/llms.txt` = 200 (bons content-types) ; `/tableau-de-bord` = 302 -> /connexion ; JSON-LD des 2 pages valides (`json.loads`).
