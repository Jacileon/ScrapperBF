# Recapitulatif des modifications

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
