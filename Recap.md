# Recapitulatif des modifications

## 2026-12-09 10:35 — Audit et rapprochement des résultats (`resultats_marches` >= `2026-10-15`) avec `annonces_avis`

### Demande
- Auditer les `349` liens existants (`annonce_avis_id IS NOT NULL`) sur `resultats_marches` (`date_iso >= '2026-10-15'`) dans `marches_publics_burkina.db` afin de repérer et délier uniquement les faux positifs manifestes.
- Rechercher l'avis d'origine dans toute la table `annonces_avis` pour les `436` résultats non liés (dont `59` sur `date_iso >= '2026-12-01'`) selon une stratégie multi-critères (Niveau 1 : référence normalisée hors décrets `2024-1748`, autorité compatible, objet/lots cohérents ; Niveau 2 : forte similarité sémantique + autorité compatible + fenêtre de dates cohérente, priorité 10 à 90 jours).
- Appliquer les mises à jour (`annonce_avis_id`) de manière transactionnelle (`commit()`) et produire un rapport chiffré exact.

### Actions réalisées
- Audit et rapprochement exécutés en mode transactionnel sur `marches_publics_burkina.db` (script de contrôle `audit_and_link.py` dans le répertoire scratch de session) :
  - Exclusion stricte des références réglementaires/décrets (`2024-1748/PRES/PM/MEF`, etc.), normalisation des zéros non significatifs, tolérance sur les préfixes (`DPX`, `A`, `F`) et sigles régionaux/communaux, extraction de référence depuis `annonces_avis.texte_integral` lorsque `reference_dossier` est vide, et comparaison enrichie sur `resultats_lots.intitule_lot` + `detail_lots.titre`.
  - **Audit des `349` liens existants (`>= 2026-10-15`)** : **`40` faux positifs manifestes** détectés et déliés (ex. collision sur décret `2024-1748`, entités/communes distinctes `DME-CI` vs `DME-CV`, `CKOTI` vs `CKBIA`, `CBRB` vs `C-KRN`, `CLYE` vs `CKRS`, `C.TOM` vs `CBDLS`, `CBGD` vs `FEJ-PEFJ` avec date postérieure au résultat, ou numéros homonymes sur marchés incompatibles `SOPAMIB`, `FASSN`, `FASP`, `AGP`, `OST`, `CHR-Z`, `CHU-P`, `MESRI`, `MAERAH`, `MTDPCE`, `CARFO`). Parmi ces `40` faux positifs, **`21`** ont été immédiatement ré-appariés à leur véritable avis d'origine et **`19`** ont été laissés non liés (`annonce_avis_id = NULL`).
  - **Nouveaux appariements sur les `436` non-liés + `40` FP** : **`111` résultats liés/ré-appariés** (`76` `NIVEAU_1_EXACT_REF`, `15` `NIVEAU_1_NEAR_REF`, `20` `NIVEAU_2_SEMANTIQUE`), dont **`90` anciens non-liés** et **`21` faux positifs ré-appariés**.

### Vérifications (requêtes SQL directes après `commit()`)
- **`date_iso >= '2026-10-15'` (`n = 785`)** : **`349` liés (`44.5%`) → `420` liés (`53.5%`)** (`+71` net).
- **`date_iso >= '2026-12-01'` (`n = 119`)** : **`60` liés (`50.4%`) → `93` liés (`78.2%`)** (`+33` net).
- **Intégrité après `commit()`** : `0` lien orphelin, `0` avis postérieur au résultat (`date_parution_iso > date_iso`), total global `resultats_marches` portés de `2 591 / 6 988` à `2 662 / 6 988` liés.

## 2026-12-08 22:58 — Recherche quantitative & prototype Modèle de Prévision V2 (`calibrer_previsions_v2.py`)

### Demande
- Mener une recherche quantitative itérative (validation croisée Leave-One-Out stricte, zéro fuite de données) sur `marches_publics_burkina.db` (`annonces_avis`, `detail_lots`, `resultats_marches`, `resultats_lots`, `resultats_soumissionnaires` ~97 426 offres) afin de concevoir un schéma de prédiction conjoint (`borne_inf_pred`, `tol5_pred`, `borne_sup_pred`, `prix_recommande`, `[P25, P75]`) respectant strictement la contrainte de crédibilité `prix_recommande >= borne_inf_pred` (100%).
- Créer et vérifier le prototype `calibrer_previsions_v2.py` dans le workspace.

### Actions réalisées
- **`calibrer_previsions_v2.py`** (nouveau fichier, 100% Python stdlib, prêt pour intégration `backend/scoring.py`) :
  - **Hygiène & expansion ex-ante** : intégration des lots multi-lots via `detail_lots` (+155 lots liés propres, base étendue portée de 228 à **383** lots liés propres, 443 pool total priors, 61 lots avec vraie borne DGCMEF publiée), normalisation HTVA→TTC 100% ex-ante par signature arithmétique `×1,18` (sans consulter `win`), garde-fou sémantique Jaccard (`>= 0,15`).
  - **Module 1 — Concurrence ex-ante (`CompetitionModelV2`)** : régression Ridge (`log N`) + Logistique L2 IRLS (`P(N <= 2)`) sur 19 signaux ex-ante (type d'autorité, tranche de budget, procédure, agrément, financement bailleur, délai, coût DAO, lot unique vs multi-lots, secteurs, Empirical Bayes autorité sur 2 698 lots) avec downdate LOO exact.
  - **Module 2 — Seuils DGCMEF exacts (Stage 1)** : vérification empirique de la formule officielle `M = 0,60*E + 0,40*P`, `B_inf = 0,85*M`, `Tol5 = 0,95*B_inf`, `B_sup = 1,15*M` (MdAPE `0,66%`, `w médian = 0,600` sur offres techniquement conformes) ; estimation parcimonieuse de `r_P = P/E` (Secteur + Tranche budget) réduisant l'erreur `MdAPE` sur `borne_inf_basse_fcfa` de `4,49%` (UI) / `4,64%` (V1) à **`3,29%`** (`n=61`).
  - **Module 3 — Recommandation Bimodale Ancrée DGCMEF (Stage 2, `BimodalDGCMEFCalibratorV2`)** : statistique d'ordre tronquée au seuil `Tol5` calibrée sur la dispersion sectorielle `CV_secteur` (886 lots `>= 3` offres issus des 97 426 offres) + ajustements régularisés (Autorité, Secteur, Tranche, Lot unique) + activation bayésienne non-linéaire du régime Oligopole Mode 2 (`P(N<=2)`, historique Mode 2 autorité, `COMMUNE`, caution `G/E > 3,2%`) + garantie dure `prix_recommande >= 1,01 * borne_inf_pred` + 3 profils tactiques (`prix_agressif`, `prix_recommande`, `prix_prudent`) et fourchette `[P25, P75]` calibrée (~55-57%).

### Vérifications
- `python -m py_compile calibrer_previsions_v2.py` : OK.
- Exécution complète LOO strict de `calibrer_previsions_v2.py` sur les 5 benchmarks :
  - **Base Étendue (`n=383`)** : `MdAPE = 9,45%` (vs UI `9,46%`, V1 `10,58%`), `MAPE = 11,37%` (vs UI `13,16%`, V1 `12,23%`), biais `-0,52%`, `<= ±15% = 69,7%` (+9,4 pts vs UI), `<= ±20% = 83,3%` (+14,1 pts vs UI), `[P25–P75] = 56,7%`, cohérence `prix >= B_inf_pred = 100,0%`, `B_inf MdAPE = 3,42%`, **survie `>= Tol5` réelle = `98,0%`** (49/50 vs `76,0%` UI).
  - **Benchmark DGCMEF Réel (`n=61`)** : **`B_inf MdAPE = 3,29%`** (-27% vs UI, -29% vs V1), **`MAPE = 10,04%`**, **survie `>= Tol5` réelle = `98,4%`** (60/61 vs `73,8%` UI), survie `>= B_inf` réelle = `75,4%` (vs `49,2%` UI).
  - **Lot 2 (`n=100`)** : `MAPE = 11,03%`, `<= ±15% = 75,0%` (+12 pts vs UI), `<= ±20% = 89,0%` (+16 pts vs UI), survie `Tol5 = 100,0%` (8/8).
  - **Base V1 (`n=228`)** : `MAPE = 11,46%`, `<= ±20% = 85,5%`, survie `Tol5 = 100,0%` (43/43).

## 2026-12-08 22:27 — SEO classique complet & AI SEO / GEO pour `https://veillebf.site`

### Demande
- Implémenter le SEO classique complet (balises `<title>`, `<meta name="description">`, `<link rel="canonical">`, `<meta name="robots">`, Open Graph, Twitter Cards, `robots.txt`, `sitemap.xml`, `noindex, nofollow` sur les pages auth/privées) et l'AI SEO / GEO (`/llms.txt`, `/llms-full.txt`, autorisation des crawlers IA, données structurées JSON-LD Schema.org et FAQ citable) pour `https://veillebf.site`.

### Actions réalisées
- **`web/app/accueil.html`** :
  - Balises SEO complètes avec URLs canoniques absolues (`https://veillebf.site/`), Open Graph, Twitter Cards, liens alternatifs vers `/llms.txt` et `/llms-full.txt`, et `<meta name="robots" content="index, follow, max-image-preview:large, max-snippet:-1, max-video-preview:-1">`.
  - JSON-LD `@graph` enrichi : `Organization`, `WebSite` (avec `SearchAction` vers `/marches?q={search_term_string}`), `SoftwareApplication` (avec les 3 offres en `XOF`), `Dataset` (base DGCMEF/ARCOP) et `FAQPage` (6 questions/réponses alignées 1:1 avec la section `#faq` visible).
  - Ajout de 2 questions/réponses SEO/GEO dans la section `#faq` visible (présentation de Veille BF / cibles BTP-Fournitures-Services-Consultants, et consultation des résultats d'attribution / radar concurrentiel).
- **`web/app/pricing.html`** :
  - Canonical `https://veillebf.site/tarifs`, balises `<title>`, `<meta name="description">`, Open Graph, Twitter Cards, liens `/llms.txt` et `/llms-full.txt`.
  - JSON-LD `WebPage` + `Product` avec `Offer` détaillées (Gratuit 0 XOF, Pro 10 000 XOF/mois et 96 000 XOF/an, Entreprise 15 000 XOF/mois et 144 000 XOF/an).
- **Pages d'authentification et pages privées (`web/app/*.html`)** :
  - Ajout de `<meta name="robots" content="noindex, nofollow">` sur les 20 pages auth/privées (`login.html`, `register.html`, `forgot-password.html`, `auth-callback.html`, `dashboard.html`, `markets.html`, `market.html`, `resultats.html`, `authorities.html`, `communiques.html`, `entreprises.html`, `companies.html`, `radar.html`, `suivis.html`, `profil.html`, `account.html`, `checkout.html`, `support.html`, `settings.html`, `admin.html`).
- **Fichiers statiques & routes FastAPI (`web/app/robots.txt`, `web/app/sitemap.xml`, `web/app/llms.txt`, `web/app/llms-full.txt`, `backend/main.py`)** :
  - `robots.txt` : autorisation explicite de `GPTBot`, `OAI-SearchBot`, `ChatGPT-User`, `ClaudeBot`, `PerplexityBot`, `Google-Extended`, `Applebot-Extended`, ainsi que `Allow: /llms.txt` et `Allow: /llms-full.txt`, tout en maintenant les `Disallow` sur les routes privées, auth, `/api/` et `/bulletins_pdf/`.
  - `sitemap.xml` : URLs canoniques publiques (`https://veillebf.site/` et `https://veillebf.site/tarifs`).
  - `llms.txt` et `llms-full.txt` : description structurée selon le standard `llms.txt` (sources DGCMEF/ARCOP/bailleurs, fonctionnalités, tarifs FCFA/XOF, moyens de paiement Mobile Money, FAQ et liens canoniques) + route FastAPI `GET /llms-full.txt` et mise à jour de `GET /llms.txt`, `GET /robots.txt` dans `backend/main.py`.

### Vérifications
- `python -m py_compile backend/main.py` : OK.
- Validation XML de `web/app/sitemap.xml` et `GET /sitemap.xml` : OK.
- Validation JSON de tous les blocs `<script type="application/ld+json">` (`accueil.html`, `pricing.html`) : OK.
- Tests `TestClient` sur `GET /`, `GET /tarifs`, `GET /robots.txt`, `GET /sitemap.xml`, `GET /llms.txt`, `GET /llms-full.txt`, `GET /connexion` : tous 200 OK avec les balises/directives attendues.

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

## 2026-12-08 12:05 — Audit des avis incomplets (depuis le 15 novembre) & Règles extracteurs IA
- **Demande** : Auditer les avis de marchés publics depuis le 15 novembre (`2026-11-15`) pour identifier ceux dont le budget prévisionnel, le délai d'exécution ou la date limite de dépôt sont manquants (« non connu »), notamment sur les marchés allotis, lancer la ré-extraction et définir des règles précises pour les extracteurs IA.
- **Audit effectué (`marches_publics_burkina.db`)** :
  - `211` avis publiés depuis le `2026-11-15` (bulletins `Quotidien N°4532` à `N°4546`).
  - `83` avis sans `budget_previsionnel_fcfa`, `117` sans `delai_execution_jours`, `34` sans `date_limite_depot_iso` (dont `26/26` sur `N°4546` et `16/16` sans délai sur `N°4544` et `N°4545`).
- **Actions réalisées** :
  - Ré-extraction des dates limites de dépôt manquantes : **26** `date_limite_depot_iso` corrigées dans `marches_publics_burkina.db` (sur `154` avis incomplets analysés).
  - Mise à jour de `avis_rules.md` avec des règles strictes pour les extracteurs IA :
    - Extraction obligatoire de `montant_previsionnel` et `delai_execution` **par lot** dans `lots[]`.
    - Somme automatique des montants des lots pour remplir `montant_previsionnel_global` si le montant global n'est pas explicite.
    - Recherche systématique des formulations de délai (« délai d'exécution », « délai de livraison », « durée du marché », « dans un délai de... ») et auto-vérification avant sortie JSON.

## 2026-12-08 12:07 — Ajout `criteres_eligibilite` dans `avis_rules.md` & Synchro Supabase
- **Demande** : Inclure les conditions d'éligibilité dans les règles d'extraction et synchroniser les corrections vers Supabase Postgres (production).
- **Actions réalisées** :
  - Ajout de la règle **7. CONDITIONS D'ÉLIGIBILITÉ & QUALIFICATIONS** et du champ `criteres_eligibilite` dans `avis_rules.md`.
  - Synchronisation des `date_limite_depot_iso` corrigées depuis le `2026-11-15` vers la base Supabase Postgres (`aws-0-eu-west-1.pooler.supabase.com`).

## 2026-12-08 — 12:10 UTC
- **Demande :** Vérifier l'extraction des avis et résultats du Quotidien N°4548, faire le rapprochement avec la base et synchroniser vers Supabase en production.
- **Actions effectuées :**
  - Vérification de `marches_publics_burkina.db` pour `Quotidien N°4548` : 25 avis (`annonces_avis`) et 8 résultats (`resultats_marches`) présents.
  - Rapprochement manuel de 2 résultats non liés avec leurs avis d'origine :
    - `Quotidien_N_4548_res_AUTORITE_DE_REGULATI_004_01` → `Quotidien_N4534_avis_001` (`N°2026-005/ARSE/CAB/PRCP`)
    - `Quotidien_N_4548_res_CENTRE_DE_PROMOTION__005_01` → `Quotidien_N4533_avis_004` (`N°2026-007/MAERAH/SG/CPAMAP/DG/PRM`)
  - Tentative de synchronisation via `sync_bulletin_to_supabase.py --bulletin 4548` bloquée par l'absence de `PG_DSN` dans `.env`.

## 2026-12-08 — 12:14 UTC
- **Demande :** Ajouter `PG_DSN` dans `.env` et synchroniser le bulletin `4548` vers Supabase.
- **Actions effectuées :**
  - Ajout de `PG_DSN` dans `.env`.
  - Échec de la connexion directe `db.xuuxlgfarskzrttugrkh.supabase.co` (`could not translate host name` — hôte IPv6 uniquement).

## 2026-12-08 12:18 — Audit approfondi des 211 avis depuis le 15 novembre
- **Demande** : Vérifier tous les avis depuis le `2026-11-15` pour s'assurer qu'aucun champ présent dans le texte/MD n'a été ignoré.
- **Actions réalisées** :
  - Exécution de l'audit approfondi sur les `211` avis depuis le `2026-11-15` : **+14 délais d'exécution** (formats en toutes lettres / parenthèses) et **+52 critères d'éligibilité** extraits et enregistrés dans `marches_publics_burkina.db`.
  - Synchronisation des délais mis à jour vers **Supabase Postgres**.

## 2026-12-08 — 12:20 UTC
- **Demande :** Synchroniser le Quotidien N°4548 vers Supabase en production via `SUPABASE_SECRET_KEY`.
- **Actions effectuées :**
  - Ajout de `SUPABASE_SERVICE_ROLE_KEY` dans `.env`.
  - Synchronisation via l'API REST Supabase (HTTPS/IPv4) des données du `Quotidien N°4548` :
    - `annonces_avis` : 25 lignes (HTTP 201)
    - `resultats_marches` : 8 lignes (HTTP 201)
    - `resultats_lots` : 16 lignes (HTTP 201)
    - `resultats_soumissionnaires` : 60 lignes (HTTP 201)

## 2026-12-08 12:23 — Audit étendu (1er octobre au 15 novembre) & Agent de liaison avis-résultats
- **Demande** : Étendre l'audit/extraction du `2026-10-01` au `2026-11-15` et lancer un agent de vérification pour la liaison résultats <-> avis.
- **Actions réalisées** :
  - Analyse de `609` avis (`2026-10-01` à `2026-11-15`) : **+10 budgets**, **+50 délais d'exécution**, **+311 critères d'éligibilité** extraits dans `marches_publics_burkina.db`.
  - Synchronisation vers **Supabase Postgres** lancée.
  - Sous-agent `Avis-Resultats Linker` lancé pour vérifier et compléter les liaisons `resultats_marches.annonce_avis_id`.

## 2026-12-08 12:30 — Règle Marchés à commandes (Min/Max) & Correction Quotidien N°4548
- **Demande** : Expliquer pourquoi l'avis `2027-00002/MESRI/SG/UTS/P/PRCP` (`Quotidien N°4548`) affichait `N.C.`, ajouter une règle de lecture obligatoire des rules avant chaque extraction et gérer les montants Min/Max par lot.
- **Actions réalisées** :
  - Ajout de la **RÈGLE PRÉALABLE OBLIGATOIRE** et de la **RÈGLE MARCHÉS À COMMANDES (MONTANT MIN / MAX)** dans `avis_rules.md`.
  - Mise à jour du budget prévisionnel de `2027-00002/MESRI/SG/UTS/P/PRCP` à `75 000 000 FCFA` (`47M + 18M + 10M` TTC max) dans SQLite et Supabase Postgres.

## 2026-12-08 — 12:46 UTC
- **Demande :** Corriger le bouton Contacter le support, ajouter l'icône Communiqués dans la sidebar, améliorer Mon compte / Abonnement / Coupons, masquer `BIENVENUE2026`, et remplacer le doublon Dashboard par FAQ sur l'accueil.
- **Actions effectuées :**
  - `web/app/assets/shell.js` :
    - Lien `Contacter le support` redirigé de `mailto:...` vers `/aide` (centre support & tickets).
    - Menu utilisateur enrichi avec `Mon compte & Abonnement` (`/compte`) et `Contacter le support` (`/aide`).
  - `web/app/assets/icons.js` : ajout de l'icône SVG `megaphone` pour l'onglet **Communiqués** de la sidebar.
  - `web/app/checkout.html` : suppression de `BIENVENUE2026` du placeholder (`Entrez votre code promo`).
  - `web/app/account.html` : ajout du bouton `Support` (`/aide`) et d'un bloc inline **Code promo / Coupon** avec sélecteur de plan (`Pro` / `Entreprise`) redirigeant vers `/paiement`.
  - `web/app/accueil.html` : remplacement du bouton d'en-tête `Dashboard` (doublon de `Tableau de bord`) par `FAQ` (`#faq`).
  - Vérification syntaxique `node --check` sur `shell.js` et `icons.js` : OK.

## 2026-12-08 12:51 — Correction avis IDA n°7309-BF (4 lots, 252 270 000 FCFA TTC)
- **Demande** : Corriger l'avis `IDA n°7309-BF` qui affichait `N.C.` et `Lot unique` alors qu'il comporte 4 lots totalisant `252 270 000 FCFA TTC`.
- **Actions réalisées** :
  - Mise à jour de `budget_previsionnel_fcfa = 252270000`, `nombre_lots = 4` et `allotissement_type = 'Alloti'` dans `marches_publics_burkina.db` et **Supabase Postgres**.

## 2026-12-08 12:52 — Vérification globale lots TTC & Règle HTVA/TTC dans `avis_rules.md`
- **Demande** : Vérifier s'il existe d'autres erreurs similaires (lots HTVA/TTC non sommés, `nombre_lots` erroné) et ajouter les règles correspondantes.
- **Actions réalisées** :
  - Ajout de la **RÈGLE HTVA / TTC PAR LOT & NOMBRE DE LOTS** dans `avis_rules.md`.
  - Exécution de la vérification sur tous les avis sans budget depuis le `2026-10-01` et synchronisation vers **Supabase Postgres**.

## 2026-12-08 12:56 — Estimation prédictive seuil DGCMEF spécifique par lot
- **Demande** : Rendre l'estimation prédictive du seuil DGCMEF spécifique à chaque lot lorsque le marché comporte plusieurs lots avec montants.
- **Actions réalisées** :
  - Mise à jour de `web/app/market.html` pour générer une carte d'estimation prédictive par lot (`Lot 1`, `Lot 2`, etc.) lorsque `m.lots` contient des montants par lot, avec repli sur le montant global sinon.
  - Déploiement en production sur Vercel (`vercel --prod --yes`).

## 2026-12-08 13:07 — Insertion des 4 lots détaillés pour `N°2026-004/MSP(SPMABG)/SG/DMP`
- **Demande** : Activer la prévision par lot sur la fiche `N°2026-004/MSP(SPMABG)/SG/DMP` qui affichait `Lot unique · 252,3 M FCFA`.
- **Actions réalisées** :
  - Remplacement de la ligne `Lot unique` par les 4 lots détaillés (`140 M`, `30 M`, `31,27 M`, `51 M` FCFA TTC) dans la table `lots` de `marches_publics_burkina.db` et **Supabase Postgres**.

## 2026-12-08 13:11 — Vérification `detail_lots` depuis le 1er novembre & Règle anti-regroupement
- **Demande** : Vérifier les avis depuis le `2026-11-01` pour éviter le regroupement en `Lot unique` dans `detail_lots` et renforcer les règles IA.
- **Actions réalisées** :
  - Vérification de tous les avis multi-lots depuis le `2026-11-01` et complétion de `detail_lots` dans SQLite et Supabase Postgres.
  - Mise à jour de la règle **8. LOTS (`detail_lots` OBLIGATOIRE)** dans `avis_rules.md` pour interdire le regroupement de plusieurs lots en `Lot unique`.

## 2026-12-08 13:16 — Calibration multi-signaux des prévisions & Vérification sur un Lot 2 de 100 marchés disjoints
- **Demande** : Ajouter de nouvelles idées d'amélioration au plan de prévision et vérifier le modèle sur un nouveau lot de 100 marchés sans lots disjoints du premier lot.
- **Actions réalisées** :
  - Création de `calibrer_previsions.py` implémentant : garde-fou sémantique Jaccard (`>= 0,15`) sur la liaison avis/résultat, exclusion des AMI & Agréments/Répertoires, normalisation automatique des budgets HTVA en TTC (`× 1,18`), prédiction ex-ante de la concurrence attendue (médiane winsorisée), lissage bayésien hiérarchique (`Secteur × Tranche budget`, `Nature de l'objet`, `Concurrence`, `Autorité contractante`) et ancrage progressif sur le plancher DGCMEF (`0,85 · M`).
  - Exécution d'une validation stricte *Leave-One-Out* sur la base liée (`n=219` lots propres) :
    - **Lot 1 propre (`n=90`)** : erreur médiane (`MdAPE`) réduite de `16,99 %` (formule UI `0,795·E`) à `12,73 %`, précision à `±20 %` portée de `51/90` à `70/90`.
    - **Lot 2 disjoint (`n=100` : 84 sans lots + 16 lots à budget explicite)** : erreur médiane réduite de `17,44 %` (budget avis brut) à `8,60 %` (biais médian `-1,02 %` vs `+4,02 %` UI), précision à `±20 %` portée de `69/100` (UI) à `74/100`, et couverture exacte de la fourchette `[P25–P75]` à `53,0 %` (`50,2 %` sur l'ensemble des `219` lots).
  - Génération du rapport détaillé `verification_lot2_calibration.md` dans les artefacts.

## 2026-12-08 13:38
- **Demande** : Corriger l'affichage `Lot unique` sur l'avis `N°2026-004/MSP(SPMABG)/SG/DMP` (`Quotidien_N4548_avis_002`), auditer les anomalies similaires depuis le 1er novembre 2026 dans SQLite et Supabase Postgres, et ajouter un patch dans `avis_rules.md`.
- **Actions effectuées** :
  - Insertion des 4 lots (`Lot 1` : 140 M, `Lot 2` : 30 M, `Lot 3` : 31,27 M, `Lot 4` : 51 M FCFA) dans `detail_lots` et mise à jour de `allotissement_type = 'Lots multiples'` et `nombre_lots = 4` pour `Quotidien_N4548_avis_002` dans SQLite et Supabase Postgres.
  - Audit depuis le 1er novembre 2026 : correction de 19 avis mono-lot faussement marqués `Lots multiples` vers `Lot unique` dans SQLite et Supabase Postgres.
  - Ajout de la règle stricte d'allotissement et de `detail_lots` dans [avis_rules.md](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/avis_rules.md).

## 2026-12-08 — 13:47 — Nettoyage et correction des résultats depuis le 15 novembre 2026
- **Demande :** Corriger les titres (`objet`) tronqués ou commençant par `"Pour ..."` (ex. `"pour un délai..."`, `"pour absence d'offres"`, `"pour l'acquisition..."`), corriger les intitulés de lots erronés, et vérifier/compléter les résultats sans attributaire ni montant depuis le 15 novembre 2026.
- **Ce qui a été fait :**
  - Création de `fix_resultats_nov15.py` qui relit les 15 bulletins PDF (`Quotidien N°4534` à `N°4548`) via `pdfplumber` pour nettoyer les titres, intitulés de lots, détecter les lots infructueux et extraire les attributaires/montants manquants.
  - Exécution sur les **343** résultats publiés depuis le `2026-11-15` (`python fix_resultats_nov15.py --apply`) :
    - **35** titres (`objet`) corrigés (`Pour %` réduit de `34` à `3`, titres vides de `2` à `1`).
    - **23** intitulés de lots (`intitule_lot`) nettoyés.
    - **47** attributaires et montants attribués récupérés depuis les PDFs.
    - **14** lots marqués `est_infructueux = 1` (le nombre de marchés sans attributaire/montant ni statut infructueux est passé de `97` à `43`).

## 2026-12-08 21:00
- **Demande** : Effectuer l'audit et l'extraction uniquement par compréhension sémantique IA (sans script regex) et corriger les derniers écarts.
- **Actions effectuées** :
  - Correction sémantique de `Quotidien_N4539_avis_018` (`LOT 2` unique -> `Lot unique`, `nombre_lots = 1`) et `Quotidien_N4539_avis_016` (`nombre_lots = 24`) dans SQLite et Supabase Postgres.
  - Ajout de la règle **Extraction & Audit 100% IA (sans heuristiques Regex)** dans [avis_rules.md](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/avis_rules.md).

## 2026-12-08 — 21:05 — Extraction 100 % cognitive des résultats depuis le 15 novembre 2026
- **Demande :** Remplacer toute correction par regex/script par une extraction **100 % cognitive** (lecture directe du texte brut des PDFs et structuration sémantique sans regex) pour corriger les titres (`objet`), les lots, les attributaires/montants et vérifier les résultats vides depuis le 15 novembre 2026.
- **Ce qui a été fait :**
  - Suppression du script regex `fix_resultats_nov15.py`.
  - Extraction du texte brut des pages PDF cibles (sans aucun parsing regex) pour les **52 marchés** incomplets ou suspects depuis le `2026-11-15`, répartis en **4 lots** (`4 × 13` marchés).
  - Traitement en parallèle par **4 sous-agents `cognitive-extractor`** qui ont lu et analysé sémantiquement chaque marché et produit les JSON structurés (`batch_1_extracted.json` à `batch_4_extracted.json`).
  - Chargement en base (`marches_publics_burkina.db`) : **52 marchés** et **88 lots** mis à jour.
  - **Résultat final sur les 343 marchés depuis le 15 novembre 2026 :**
    - Titres commençant par `"Pour ..."` : **`0`** (contre `34` initialement).
    - Titres vides : **`0`** (contre `2` initialement).
    - Marchés sans attributaire/montant ni statut infructueux : **`20`** (contre `97` initialement), vérifiés comme étant légitimement des répertoires/bases de données, des évaluations techniques de cabinets (AMI), des rectificatifs ou des lots sans attribution dans le PV.

## 2026-12-08 21:08
- **Demande** : Personnaliser les 50 messages WhatsApp avec le domaine clé de chaque entreprise, 1 à 2 appels d'offres réels vérifiés en base auxquels elle a participé, l'offre d'accès découverte gratuit de 14 jours sur BF-Vérif (Veille BF) et la question finale « Est-ce que vous êtes intéressé(e) ? ».
- **Actions effectuées** :
  - Mise à jour de [messages_50_entreprises.csv](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/messages_50_entreprises.csv) et [messages_50_entreprises.md](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/messages_50_entreprises.md) : **50/50** entreprises associées à leurs participations réelles vérifiées dans `resultats_soumissionnaires` / `resultats_marches`, avec liens `wa.me` régénérés.

## 2026-12-08 21:12
- **Demande** : Raccourcir les mentions d'appels d'offres dans les 50 messages WhatsApp et prioriser les entreprises ayant participé à des appels d'offres en 2026.
- **Actions effectuées** :
  - Mise à jour de [messages_50_entreprises.csv](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/messages_50_entreprises.csv) et [messages_50_entreprises.md](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/messages_50_entreprises.md) : messages raccourcis (objet concis + autorité contractante) et tri prioritaire plaçant les **45 entreprises actives en 2026** en tête de liste.

## 2026-12-08 21:15
- **Demande** : Appliquer le modèle exact de message WhatsApp (*« Bonjour [Prénom]. Nous avons identifié votre entreprise [Nom] dans le domaine ..., suite à votre participation aux récents avis d'appel d'offres, comme celui de ... Au vu de vos performances, nous avons retenu votre entreprise dans une sélection parmi 50 entreprises pour un accès découverte gratuit de 14 jours sur notre logiciel VeilleBF. Est-ce que vous êtes intéressé ? »*) aux 50 entreprises.
- **Actions effectuées** :
  - Régénération complète de [messages_50_entreprises.csv](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/messages_50_entreprises.csv) et [messages_50_entreprises.md](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/messages_50_entreprises.md) avec ce modèle exact, les 45 entreprises actives en 2026 en tête de liste, et les liens `wa.me` mis à jour.

## 2026-12-08 21:16
- **Demande** : Utiliser le nom complet de la personne (`prenom nom_famille`) dans la salutation quand disponible (ou `Bonjour Madame, Monsieur.` sinon).
- **Actions effectuées** :
  - Mise à jour des salutations dans [messages_50_entreprises.csv](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/messages_50_entreprises.csv) et [messages_50_entreprises.md](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/messages_50_entreprises.md) avec régénération des liens `wa.me`.

## 2026-12-08 21:20
- **Demande** : Ajouter la présentation *« Je m'appelle Heidi Yassir, promotrice de VeilleBF. »* et la formule *« Êtes-vous intéressé ? »* dans les 50 messages WhatsApp.
- **Actions effectuées** :
  - Mise à jour de [messages_50_entreprises.csv](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/messages_50_entreprises.csv) et [messages_50_entreprises.md](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/messages_50_entreprises.md) avec la présentation et les liens `wa.me` régénérés.

## 2026-12-08 21:22
- **Demande** : Corriger le nom et titre en *« Ayedji Jaciel, promoteur de VeilleBF »*.
- **Actions effectuées** :
  - Mise à jour des 50 messages dans [messages_50_entreprises.csv](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/messages_50_entreprises.csv) et [messages_50_entreprises.md](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/messages_50_entreprises.md) avec régénération des liens `wa.me`.

## 2026-12-08 21:32
- **Demande** : Rétablir les vrais numéros de téléphone (`telephone`) à la place de `Oui` (colonne `whatsapp`) dans [messages_50_entreprises.md](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/messages_50_entreprises.md) et les liens `wa.me`.
- **Actions effectuées** :
  - Correction du script pour utiliser `telephone` (formaté `226...`) dans `lien_whatsapp` et dans [messages_50_entreprises.md](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/messages_50_entreprises.md).

## 2026-12-08 — 21:50 — Optimisation des temps de chargement des marchés (veillebf.site)
- **Demande :** Réduire drastiquement le temps de chargement lors de l'accès aux marchés sur `veillebf.site`.
- **Cause identifiée :**
  - `web/app/assets/live-data.js` utilisait `cache: 'no-store'` sans aucun cache client (`sessionStorage`) et bloquait séquentiellement sur `/api/auth/me` avant de télécharger l'intégralité de `/api/data/bootstrap` (plusieurs Mo) à chaque navigation.
  - `web/app/market.html` attendait le chargement complet de `/api/data/bootstrap` (tous les marchés) juste pour afficher un seul marché.
- **Ce qui a été fait :**
  - **`backend/routes_data.py` :** Ajout de l'endpoint léger `GET /api/data/item?t=<tok>` (renvoie uniquement le marché ou communiqué demandé en `< 20 ms`, ou instantanément depuis l'index mémoire `_BOOTSTRAP_CACHE["items_by_tok"]`), ajout d'`ETag` + gestion `304 Not Modified` sur `/api/data/bootstrap`, rafraîchissement en arrière-plan (`_refresh_bootstrap_bg`) et TTL étendu à `300s`.
  - **`web/app/assets/session.js` & `web/app/assets/live-data.js` :** Ajout d'un cache `sessionStorage` (`vbf_me_v1`, `vbf_bootstrap_v1`, `vbf_resultats_v1`) avec stratégie *stale-while-revalidate* (résolution instantanée en `< 5 ms` lors de la navigation), suppression de `cache: 'no-store'`, et ajout de `VBF_LIVE.getItem(tok)`.
  - **`web/app/market.html` :** Passage à `VBF_LIVE.getItem(rawTok)` pour un affichage immédiat de la fiche marché sans attendre `/api/data/bootstrap`, et mise à jour des versions de scripts (`?v=20261208b`).
  - **Vérification :** Syntaxe Python/JS validée (`py_compile` & `node --check`) et tests FastAPI `TestClient` passés (`200` sur `/api/data/item` marché & communiqué, `200` + `ETag` puis `304` sur `/api/data/bootstrap`).

## 2026-12-08 21:54
- **Demande** : Vérifier sur WhatsApp Web (navigateur Opera/Chrome) quels numéros parmi les 50 sont réellement inscrits sur WhatsApp.
- **Actions effectuées** :
  - Vérification des 50 numéros sur `web.whatsapp.com` : **38 valides** (37 uniques, `71582526` en double aux lignes 12 et 13) et **12 invalides** (`70148694`, `76453492`, `71841612`, `78707988`, `70167166`, `70891014`, `71287572`, `76796375`, `76264766`, `70245521`, `76892216`, `58795858`).
  - Mise à jour des statuts dans [messages_50_entreprises.csv](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/messages_50_entreprises.csv) et [messages_50_entreprises.md](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/messages_50_entreprises.md).

## 2026-12-08 22:02
- **Demande** : Mettre en tête de liste les contacts WhatsApp vérifiés, supprimer tous les points de suspension (`...`), nettoyer les noms d'entreprises/appels d'offres et corriger les liens `wa.me` avec le numéro unique à 8 chiffres (`226XXXXXXXX`) pour envoi direct en un clic.
- **Actions effectuées** :
  - Refonte complète de [messages_50_entreprises.md](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/messages_50_entreprises.md) et [messages_50_entreprises.csv](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/messages_50_entreprises.csv) : **37 contacts WhatsApp vérifiés** en tête (sans aucun `...`, doublon `71582526` fusionné, liens `https://wa.me/226XXXXXXXX?text=...` cliquables directement), suivis des 12 numéros non inscrits sur WhatsApp en bas de document.

## 2026-12-08 22:05
- **Demande** : Aérer les messages WhatsApp avec des sauts de ligne (`%0A%0A` dans les liens `wa.me`).
- **Actions effectuées** :
  - Ajout de sauts de ligne entre les paragraphes dans [messages_50_entreprises.md](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/messages_50_entreprises.md) et [messages_50_entreprises.csv](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/messages_50_entreprises.csv) avec encodage `%0A%0A` dans les liens `wa.me`.

## 2026-12-08 — 22:25 — Durcissement sécurité du cache sessionStorage (plans gratuits)
- **Demande :** Vérifier que le cache `sessionStorage` dans `session.js` et `live-data.js` n'expose pas de données restreintes aux comptes gratuits.
- **Ce qui a été fait :**
  - Dans `web/app/assets/live-data.js` : désactivation complète du cache `sessionStorage` (`vbf_bootstrap_v1` et `vbf_resultats_v1`) pour les utilisateurs `gratuit` ou non authentifiés (`_isPaidUser(u)`), avec purge active (`_clearDataCaches()`) dès qu'un compte est `gratuit` ou déconnecté.
  - Les comptes `gratuit` conservent néanmoins l'accès rapide unitaire via `/api/data/item?t=<tok>` (sans stocker tout le catalogue en `sessionStorage`), et le filtrage serveur (`_strip_resultats_payload`, quotas, permissions) reste strictement appliqué côté API.
  - Syntaxe validée avec `node --check web/app/assets/live-data.js`.

## 2026-12-08 — 22:36 — Limitation des prévisions de prix à 3 déblocages/mois pour le plan Gratuit
- **Demande :** Pour les comptes `Gratuit`, afficher uniquement le nombre de concurrents attendus et masquer les montants prévisionnels, tout en offrant 3 déblocages de prévisions par mois (réinitialisation chaque mois), avec accès direct illimité pour `Pro` et `Entreprise`.
- **Ce qui a été fait :**
  - **`backend/plans.py` :** Ajout de `FEAT_PREVISIONS = "previsions"` (`False` en `gratuit`, `True` en `pro` et `entreprise`) et du quota `"previsions_par_mois": 3` (`-1` illimité en `pro` / `entreprise`).
  - **`backend/routes_profil.py` :**
    - Table `previsions_mensuelles (user_id, mois, avis_id, created_at)` indexée par mois calendaire (`YYYY-MM`), réinitialisée automatiquement chaque mois.
    - `GET /api/scoring/{avis_ref}` : conserve `concurrents_attendus` pour tous, mais masque `zone_prix` et `montant_probable` (`None`) en `gratuit` tant que le marché n'est pas débloqué pour le mois en cours.
    - `POST /api/scoring/{avis_ref}/unlock` : consomme 1 crédit mensuel (max 3/mois en `gratuit`, HTTP `402` au-delà, idempotent si déjà débloqué sur le même marché ce mois-ci).
  - **`web/app/market.html` & `web/app/assets/ui.js` :** Masquage/floutage des montants (`Borne inf.`, `Plancher tol. 5%`, `Borne sup.`) pour les plans gratuits tout en gardant `Concurrents` visible, ajout du bouton « Débloquer cette prévision (N/3) » et du lien « Passer à Pro → » une fois le quota atteint.
  - **Vérifications :** `py_compile`, `node --check`, et tests `TestClient` passés (masquage Gratuit, 3 déblocages successifs, blocage `402` au 4e, re-consultation autorisée, accès direct Pro/Entreprise).

## 2026-12-08 — 22:57 — Navigation page d'accueil & refonte design de la page de paiement (/paiement)
- **Demande :**
  - Adapter la barre de navigation de `accueil.html` aux sections de la page (`Accueil`, `Découverte` pointant sur « Pourquoi Veille BF ? », `Témoignages`, `FAQ`, et `Tarifs` redirigeant vers `/tarifs`).
  - Refaire le design terne de la page `/paiement` (`checkout.html`) avec les vrais logos officiels d'Orange Money, Moov Money, Wave et Carte bancaire (Visa / Mastercard) et un bloc code promo propre.
- **Ce qui a été fait :**
  - **`web/app/accueil.html` :** Remplacement des liens de la navbar par `Accueil` (`#top`), `Découverte` (`#decouverte` sur la section « Pourquoi Veille BF ? »), `Témoignages` (`#temoignages`), `FAQ` (`#faq`) et `Tarifs` (`/tarifs`), avec `scroll-margin-top` sur chaque section cible.
  - **`web/app/assets/payments/` :** Téléchargement local des logos officiels : `orange-money.svg`, `moov-money.png`, `wave.png`, `visa.svg`, `mastercard.svg`.
  - **`web/app/checkout.html` :** Refonte complète du design (en-tête avec barre de progression 3 étapes, cartes opérateurs interactives avec les vrais logos et pastille de sélection, bloc code promo soigné sans fuite de code privé, récapitulatif latéral avec liste d'avantages inclus, ligne de remise dynamique et bandeau de confiance SSL/LeekPay).
  - **Vérifications :** Tests `TestClient` passés (`GET /` avec toutes les ancres et liens + HTTP `200` vérifié pour chacun des 5 logos sous `/assets/payments/`).

## 2026-12-08 — 23:02 — Slider témoignages administrable, correction FAQ (&nbsp;?), PWA mobile & responsive global
- **Demande :**
  - Passer les témoignages de la page d'accueil en slider / scroll horizontal et permettre à l'admin d'ajouter ses propres avis.
  - Empêcher le point d'interrogation `?` de passer seul à la ligne dans la FAQ.
  - Créer une version PWA mobile optimisée et renforcer le responsive design sur tout le site.
- **Ce qui a été fait :**
  - **Témoignages dynamiques & admin :**
    - Table `temoignages` (SQLite/Postgres) + route publique `GET /api/public/temoignages` dans `backend/routes_public.py`.
    - Routes admin `GET/POST/PATCH/DELETE /api/admin/temoignages` dans `backend/routes_admin.py` + onglet **Témoignages** dans `web/app/admin.html` (ajout, masquage/affichage, suppression).
    - Refonte de `#temoignages` dans `web/app/accueil.html` en carrousel horizontal (`overflow-x-auto snap-x snap-mandatory`) avec boutons Précédent/Suivant, swipe tactile et chargement dynamique depuis `/api/public/temoignages`.
  - **Typographie FAQ (`web/app/accueil.html`) :** Remplacement des espaces avant `?` par des espaces insécables (`&nbsp;?`) sur les 6 questions pour empêcher tout retour à la ligne orphelin.
  - **PWA mobile & Responsive global :**
    - Génération des icônes PNG `192x192` et `512x512` (`web/app/assets/icons/icon-192.png`, `icon-512.png`).
    - Création de `web/app/manifest.webmanifest`, `web/app/sw.js` (cache statique, réseau prioritaire HTML, exclusion stricte de `/api/*` et `/bulletins_pdf/*`) et `web/app/assets/pwa.js` (enregistrement SW + bannière d'installation mobile).
    - Exposition de `GET /manifest.webmanifest` et `GET /sw.js` dans `backend/main.py` et injection des balises PWA sur les 22 pages `web/app/*.html`.
    - Renforcement responsive mobile & `safe-area-inset` dans `web/app/assets/app.css`.
  - **Vérifications :** `py_compile`, `node --check`, et tests `TestClient` passés sur `/manifest.webmanifest`, `/sw.js`, icônes PNG, `/api/public/temoignages` et `/`.

## 2026-12-08 — 23:06 — Intégration du portrait de dirigeante en pagne sur la bannière d'accueil
- **Demande :** Ajouter dans la bannière « Veille des marchés publics · Burkina Faso — Trouvez les marchés publics faits pour votre entreprise » de la page d'accueil la photo d'une femme africaine souriante, bras croisés, regardant l'utilisateur et portant une tenue confectionnée dans le tissu pagne fourni en pièce jointe.
- **Ce qui a été fait :**
  - Génération du portrait réaliste fidèle au motif pagne rouge/noir/blanc à hirondelles blanches et copie vers `web/app/assets/hero-entrepreneure-bf.jpg`.
  - Intégration responsive en grille 2 colonnes dans la bannière verte de `web/app/accueil.html` (texte et boutons à gauche, portrait cadré à droite).
  - Mise à jour de `.gitignore` (`!web/app/assets/**/*.jpg`, `!web/app/assets/**/*.png`) pour garantir le déploiement de tous les assets visuels (portrait, logos de paiement, icônes PWA) sur Vercel.
  - Vérification `TestClient` : HTTP `200` sur `/assets/hero-entrepreneure-bf.jpg` et présence vérifiée dans `GET /`.

## 2026-12-08 23:20 — Intégration du modèle de prédiction V2 (DGCMEF + Régime Bimodal)
- **backend/scoring.py** : Intégration du cache mémoire TTL 6h (`_get_v2_models`, `_predict_v2`) s'appuyant sur `CompetitionModelV2` et `BimodalDGCMEFCalibratorV2` (`calibrer_previsions_v2.py`, compatible SQLite et PostgreSQL). Retour de `prevision_prix` (`borne_inf_pred`, `tol5_pred`, `borne_sup_pred`, `prix_agressif`, `prix_recommande`, `prix_prudent`, `fourchette_p25`, `fourchette_p75`, `regime`, `confiance`, `htva_normalise`) avec garantie `prix_recommande >= borne_inf_pred` et mise à jour de `concurrents_attendus`.
- **backend/routes_profil.py** : Masquage de `res["prevision_prix"] = None` dans `GET /api/scoring/{avis_ref}` lorsque `not authorized` (plan gratuit non débloqué), tout en conservant `concurrents_attendus`.
- **web/app/market.html** : Affichage de la carte prédictive V2 (`prix_recommande`, postures Agressif/Prudent, `borne_inf_pred`, `tol5_pred`, `borne_sup_pred`, `regime`, `confiance`) quand `previsions_autorisees === true`, avec conservation du masquage et du déblocage 3/mois en Gratuit.
- **Vérifications** : `python -m py_compile`, `node --check web/app/assets/ui.js`, et `TestClient` sur `GET /api/scoring/{tok}` (Gratuit masqué) et `POST /api/scoring/{tok}/unlock` (débloqué avec `prevision_prix` et `prix_recommande >= borne_inf_pred`) passés avec succès.

## 2026-12-08 23:20 — Durcissement sécurité (Anti-exfiltration, login_logs, RLS Postgres)

- **Anti-exfiltration (`/api/data/bootstrap` dans `backend/routes_data.py`)** :
  - Ajout d'un sous-cache mémoire `_BOOTSTRAP_FREE_CACHE` plafonné à 200 marchés/communiqués (`truncated: True`, `total_markets`) pour les comptes `gratuit`, tout en conservant `ETag`, `gzip` et `/api/data/item?t=...` intact pour la vitesse.
- **Rate-limit & blocage (`backend/security_mw.py`)** :
  - Durcissement de `VBF_RL_BULK` par défaut de `40` à `15` req/min.
  - Ajout d'un blocage temporaire (`_BLOCKED_ACCOUNTS`, 600s par défaut, réponse `403`) en cas de dépassement du seuil d'aspiration, avec notification admin en base et alerte email optionnelle via `backend.notifications.send_email`.
  - Activation automatique de `ALTER TABLE scraping_log ENABLE ROW LEVEL SECURITY;` sous PostgreSQL.
- **Suivi des connexions & partage de compte (`backend/routes_auth.py`, `backend/routes_admin.py`, `web/app/admin.html`)** :
  - Création de la table `login_logs` (avec `ENABLE ROW LEVEL SECURITY` sous PostgreSQL) et enregistrement des connexions sur `/api/auth/supabase`.
  - Détection multi-IP (> 3 IP distinctes en 24h) générant un événement `multi_ip` dans `scraping_log` et une alerte admin.
  - Exposition de `logins` dans `GET /api/admin/securite` et affichage dans l'onglet **Sécurité** de `web/app/admin.html`.
- **RLS Postgres sur les tables dynamiques (`backend/routes_profil.py`, `backend/routes_public.py`)** :
  - Ajout de `ALTER TABLE ... ENABLE ROW LEVEL SECURITY;` dans `_ensure_previsions_table` et `ensure_temoignages_table` quand `IS_POSTGRES` est actif.
- **Vérifications** :
  - `python -m py_compile` sur tous les fichiers Python modifiés : OK.
  - Tests `TestClient` : `/api/data/bootstrap` plafonné à 200 pour `gratuit` (`truncated: True`), `GET /api/admin/securite` renvoie `results`, `top`, `logins`, et dépassement `bulk` déclenche `429`.

## 2026-12-08 — 23:22 — Abaissement du plafond bootstrap gratuit, quota recherches 10/j et rate-limits stricts
- **Demande :** Réduire le plafond de `/api/data/bootstrap` pour les comptes gratuits (200 permettait d'aspirer toutes les annonces du jour), limiter les recherches gratuites à `10 / jour` et abaisser les seuils de rate-limiting contre l'aspiration automatisée.
- **Ce qui a été fait :**
  - **`backend/routes_data.py` :** `_BOOTSTRAP_FREE_LIMIT` abaissé de `200` à **`15`** marchés/communiqués maximum en `gratuit` (`truncated: True`).
  - **`backend/plans.py` :** Quota `"recherches_par_jour"` de l'offre `gratuit` ramené de `15` à **`10`** (`"10 / jour"`).
  - **`backend/security_mw.py` :** Seuils par compte resserrés : `bulk = 6/min` (au lieu de `15`), `fiche = 60/min` (au lieu de `200`), `search = 45/min` (au lieu de `150`) et seuil global d'aspiration = **`180 / 5 min`** (au lieu de `600`).
  - **Vérifications :** `python -m py_compile` et `TestClient` passés (`markets=15`, `truncated=True`, `recherches_par_jour=10`, nouveaux seuils vérifiés).

## 2026-12-09 — 00:08 — Simulateur « Tester mon offre » dans Mes Marchés (/mes-marches)
- **Demande :** Implémenter le simulateur « Tester mon offre » basé sur le modèle de prédiction V2 directement dans la page « Mes marchés » (`suivis.html`), et proposer de nouvelles idées de différenciation Gratuit / Pro / Entreprise.
- **Ce qui a été fait :**
  - **`backend/routes_profil.py` :** Ajout de `POST /api/scoring/{avis_ref}/simuler` (vérification `_check_prevision_access`, HTTP `402` en `Gratuit` non débloqué, évaluation complète du montant saisi vs `tol5_pred`, `borne_inf_pred`, `prix_recommande`, `prix_prudent`, `borne_sup_pred` avec statut `danger_oab` / `zone_risque` / `zone_gagnante` / `cher` / `anormalement_elevee`, conseil tactique et jauge de positionnement).
  - **`web/app/suivis.html` :** Mise à jour de `loadScoringForDetail` pour afficher les métriques V2 (`Prix recommandé V2`, `Borne inf. DGCMEF`) et intégrer le bloc interactif **Simulateur « Tester mon offre »** (jauge graduée rouge/orange/vert/bleu, seuils DGCMEF et déblocage 3/mois ou CTA Pro pour `Gratuit`).
  - **Vérifications :** `py_compile` OK et tests `TestClient` passés (`Gratuit` bloqué `402`, `Pro` renvoie `danger_oab`, `zone_gagnante`, `anormalement_elevee`).

## 2026-12-09 — 00:18 — Quotas Gratuit (1 suivi, 1 prévision/mois), export dossiers Pro/Entreprise & audit /tarifs
- **Demande :** Limiter le plan `Gratuit` à 1 marché suivi et 1 prévision/mois, simplifier la prévision sur la fiche avis (`market.html`) en concentrant le détail et le simulateur dans `Mes marchés`, ajouter l'export de dossier selon le plan (`Pro` vs `Entreprise`), couper la tâche de recherche R2 restante, et vérifier la cohérence entre `/tarifs` et les fonctionnalités réelles.
- **Ce qui a été fait :**
  - **Tâche de fond :** Arrêt propre de `task-16036` (`Find R2 upload scripts in repo`).
  - **`backend/plans.py` & `web/app/pricing.html` :**
    - `Gratuit` : `previsions_par_mois = 1`, `suivis_max = 1`, `recherches_par_jour = 10`.
    - `Pro` : `suivis_max = 20`, libellé `bulletins_pdf` corrigé pour refléter le code réel (`Lecture texte intégral (PDF : Entreprise)` au lieu de « Archives PDF complètes »).
    - `Entreprise` : `suivis_max = -1` (illimité) + `Archives PDF complètes` + `Export dossier complet`.
    - Ajout des lignes *Marchés suivis* et *Prévisions & Simulateur d'offre* dans le tableau comparatif de `pricing.html`.
  - **`backend/routes_suivis.py` :** Application du quota `suivis_max` sur `POST /api/suivis` (HTTP `402` si dépassé) et ajout de `GET /api/suivis/{avis_ref}/export?fmt=csv|html` (`csv` pour `Pro+`, `html` complet avec checklist & prévisions V2 réservé à `Entreprise`).
  - **`web/app/market.html` & `web/app/suivis.html` :** Prévision simplifiée sur la fiche avis (`Concurrents`, `Régime`, `Cible V2`) avec redirection vers `/mes-marches`, et ajout des boutons d'export (`CSV (Pro+)` / `Dossier complet (Entreprise)`) dans `suivis.html`.
  - **Vérifications :** `py_compile` et `TestClient` passés (`2e suivi Gratuit -> 402`, `previsions_quota_mensuel == 1`, `export CSV Pro+ -> 200`, `export HTML Pro -> 402`, `export HTML Entreprise -> 200`).

## 2026-12-09 — 00:24 — Alignement 100 % des quotas /tarifs : historique 30 j en Gratuit & quotas Radar/Mots-clés
- **Demande :** Implémenter les 2 derniers contrôles annoncés sur `/tarifs` : limitation de l'historique aux 30 derniers jours pour le plan `Gratuit` sur `/api/markets` et application stricte des quotas `radar_opportunites_max` et `radar_mots_cles_max`.
- **Ce qui a été fait :**
  - **`backend/routes_data.py` (`list_markets`) :** Filtre automatique sur les 30 derniers jours (`COALESCE(date_parution_iso, substr(date_extraction, 1, 10)) >= cutoff_30j`) lorsque `plan_of(user) == "gratuit"`, avec retour de `historique_limite_jours: 30`.
  - **`backend/routes_alertes.py` (`creer_alerte`) :** Vérification du quota `radar_mots_cles_max` (`2` actives en `Pro`, illimité en `Entreprise`, HTTP `402` au-delà).
  - **`backend/routes_radar.py` :** Exposition de `quotas` (`concurrents_max`, `opportunites_max`, `mots_cles_max`) sur `GET /api/radar` et ajout de `GET /api/radar/opportunites` bloqué (`402`) en `Gratuit`, plafonné à `10` en `Pro` et illimité en `Entreprise`.
  - **Vérifications :** `py_compile` et `TestClient` passés (`/api/markets` `325` en Gratuit vs `9301` en Pro ; `/api/radar/opportunites` `402` en Gratuit, `10/10` en Pro ; `/api/alertes` bloqué `402` à la 3e alerte en Pro).

## 2026-12-09 — 00:31 — Différenciation Pro vs Entreprise, quotas mensuels et alertes communiqués/coffre-fort
- **Demande :** Creuser l'écart entre `Pro` et `Entreprise` selon la nouvelle grille validée :
  - `Pro` : texte extrait uniquement (PDF réservé Entreprise), export CSV simple, 5 concurrents / 2 mots-clés / 10 opportunités + Email uniquement (WhatsApp prioritaire réservé Entreprise), jusqu'à 10 marchés suivis, 15 prévisions/mois, 10 simulations/mois, 1 utilisateur.
  - `Entreprise` : téléchargement PDF illimité, dossier complet imprimable, radar illimité + WhatsApp prioritaire, suivis illimités + partage collaborateurs (jusqu'à 5), prévisions & simulateur illimités (3 postures + régime), rappels J-15/J-5 pièces ASF/CNSS/DRT, et alertes lorsqu'un communiqué concerne un avis suivi.
- **Ce qui a été fait :**
  - **`backend/plans.py` :** Mise à jour des features et quotas `pro` (`FEAT_ALERTE_WHATSAPP: False`, `FEAT_ARCHIVES_PDF: False`, `suivis_max: 10`, `previsions_par_mois: 15`, `simulations_par_mois: 10`) et `entreprise` (illimité `-1` + toutes fonctionnalités).
  - **`backend/routes_profil.py` :** Application des quotas mensuels `previsions_par_mois` et `simulations_par_mois` (table `simulations_mensuelles` avec RLS Postgres), et masquage en `Pro` des postures tactiques (`prix_agressif`, `prix_prudent`, `regime`) réservées à `Entreprise`.
  - **`backend/routes_suivis.py`, `backend/routes_coffre.py`, `web/app/suivis.html` :** Ajout de `communiques_lies` sur `GET /api/suivis` + bandeau d'alerte communiqué dans `suivis.html`, ajout de `POST /api/suivis/check-alertes` (alertes communiqués sur avis suivis + rappels J-15/J-5 pièces `coffre_documents` via `date_expiration`).
  - **Vérifications :** `py_compile` et `TestClient` passés (`Pro` limité à 10 simulations & sans postures tactiques, `Entreprise` illimité + postures + `communiques_lies` + `check-alertes`).

## 2026-12-09 — 00:34 — Rate-limiting anti-exfiltration (« fair-use ») pour l'offre Entreprise
- **Demande :** Prévoir un rate-limiting spécifique anti-exfiltration pour protéger les accès illimités de l'offre `Entreprise` (téléchargement PDFs, export des dossiers complets, API).
- **Ce qui a été fait :**
  - **`backend/security_mw.py` :**
    - Ajout des catégories `"pdf"` (`10` téléchargements / `5 min` par compte sur `/bulletins_pdf/*`) et `"export"` (`10` exports / `5 min` sur `/api/export/csv` et `/api/suivis/*/export`).
    - Inclusion de `/api/v1/*` dans la catégorie `"search"` (`45` req/min) et de `/api/data/item` dans `"fiche"` (`60` req/min), en plus du plafond global d'aspiration (`180` req / `5 min`) avec journalisation `scraping_log`, alerte admin et blocage `429`/`403`.
  - **Vérifications :** `py_compile` et assertions Python sur `_data_category` et `_ACCOUNT_LIMITS` passés (`(10, 300)`, `(10, 300)`, `(45, 60)`).

## 2026-12-09 — 00:38 — Transformation du bouton « Contacter le support » (/aide) en espace Chat & Tickets
- **Demande :** Le bouton « Contacter le support » doit ouvrir un espace dédié au chat et aux tickets support.
- **Ce qui a été fait :**
  - **`web/app/support.html` (`/aide`) :**
    - Refonte complète en interface à deux onglets avec **Chat & Tickets** actif par défaut (et **Aide & FAQ** en second onglet).
    - Formulaire **« Nouveau ticket »** (sujet, catégorie, priorité, message) branché sur `POST /api/support/tickets` avec sélection automatique du ticket créé.
    - Vue 2 colonnes responsive (empilée sur mobile) : liste filtrable et consultable des tickets (`Tous`, `Ouverts`, `Répondus`, `Fermés`, recherche) via `GET /api/support/tickets`, et fil de discussion en bulles de chat (utilisateur à droite, équipe support/admin à gauche) avec envoi de réponse (`POST /api/support/tickets/{ref}/reply`) et clôture/réouverture (`PATCH /api/support/tickets/{ref}/status`).
    - Gestion des visiteurs non connectés (invitation `/connexion`) et affichage du bandeau administrateur si `is_admin`.
  - **`web/app/assets/shell.js` :** Mise à jour de l'icône des deux liens « Contacter le support » (`href="/aide"` dans la barre latérale et le menu utilisateur) de `life-buoy` (absente de `icons.js`) vers `message-circle`.
  - **Vérifications :** `node --check` sur `shell.js` et les 3 scripts intégrés de `support.html` passés ; tests FastAPI `TestClient` passés (`GET /aide` -> `302` anonyme, `200` authentifié ; `GET /api/support/tickets` -> `401` anonyme, `200` authentifié).

## 2026-12-09 — 01:01 — Audit complet des anomalies d'extraction des avis, règle `.agent/rules/extraction_avis_max.md` et garde-fou `backend/avis_validator.py`
- **Demande :** Auditer les anomalies d'extraction des avis (`BYM N°4548`, `MAERAH Samendéni`, `ONEA Bobo-Dioulasso` avec débordement de communiqué/décret, `ARCEP N°4547` avec communiqués CHU Tengandogo, `CHR Kaya N°4547`), recenser tous les autres cas systémiques en base, appliquer les règles workspace et prévoir un patch garde-fou anti-régression.
- **Ce qui a été fait :**
  - **Audit complet ([audit_extraction_avis.md](file:///C:/Users/DANIEL/.gemini/antigravity/brain/92f2df28-0e50-4d7e-bb72-769e47d9d551/audit_extraction_avis.md)) :**
    - Diagnostic détaillé des 5 cas signalés (`Quotidien_N4548_avis_001`, `008`, `011` et `Quotidien_N4547_avis_002`, `009`, `010`) et inventaire chiffré de 15 catégories d'anomalies sur les `9 301` avis (`775` budgets manquants présents dans le texte, `245` faux téléphones `2024-1748`/`2026-xxxx`/`2027-0000`, `76` références de décrets, `183` références tronquées, `889` incohérences `nombre_lots` vs `detail_lots`, `105` débordements de communiqués dans `texte_integral`, `10` garanties > budget, etc.).
  - **Règle permanente (`.agent/rules/extraction_avis_max.md`) :** Définition de 12 invariants d'extraction cognitive pure (séparation avis/communiqué sur multi-pages, blacklist décrets, format téléphone burkinabè 8 chiffres, tolérance `N*` / espaces dans les références, priorité TTC max sur marchés à commandes, synchronisation exacte `nombre_lots == len(detail_lots)`).
  - **Validateur anti-régression (`backend/avis_validator.py`) :** Création du module `validate_avis(avis, lots)` (contrôle des invariants et assainissement automatique des faux téléphones type `2024-1748`, sans extraction regex) et d'un mode audit CLI (`python -m backend.avis_validator --audit-recent 30`).
  - **Vérifications :** `py_compile` sur `backend/avis_validator.py`, exécution `--audit-recent 20` (`20/20` avis récents problématiques correctement signalés sur `Quotidien N°4548`) et test unitaire direct sur les 6 IDs signalés (`ok=False` avec détection exacte de chaque anomalie et nettoyage `sanitized_tel`).

## 2026-12-09 — 08:18 — Ré-extraction cognitive corrective de l'ensemble Quotidien N°4534 à N°4548 (123 avis en erreur -> 0 erreur bloquante)
- **Demande :** Lancer une ré-extraction cognitive corrective (sans regex) sur l'ensemble `Quotidien N°4534`–`N°4548` pour corriger la base de données et les fichiers `.md` pollués par des communiqués.
- **Ce qui a été fait :**
  - **Ré-extraction 100 % cognitive en 4 lots parallèles (`cognitive-avis-extractor`) :** Lecture intégrale et correction manuelle des **123 avis** identifiés en erreur bloquante sur les `197` avis de `Quotidien N°4534` à `N°4548` (dont tous les avis fautifs de `N°4547`–`N°4548`).
  - **Assainissement de `backend/avis_validator.py` :** Prise en compte des avis qui sont eux-mêmes des rectificatifs en ouverture (`pos <= max(650, 35%)`) et tolérance en simple avertissement lorsque un AMI / constitution de base de données n'a pas de numéro de référence publié.
  - **Mise à jour atomique SQLite (`marches_publics_burkina.db`) & `.md` :**
    - `123` avis mis à jour dans `annonces_avis` (dont `7` avec `texte_integral` nettoyé + index `annonces_avis_fts` synchronisé).
    - `436` lots recréés à l'identique dans `detail_lots` (`nombre_lots == COUNT(detail_lots)`).
    - `7` fichiers `.md` nettoyés sur disque (`Quotidien_N4547_avis_002`, `N4546_avis_013`, `N4541_avis_003`, `N4541_avis_006`, `N4538_avis_003`, `N4539_avis_019`, `N4535_avis_002`).
  - **Vérifications :** `py_compile backend/avis_validator.py` OK ; `python -m backend.avis_validator --audit-recent 20` -> **20 conformes, 0 erreur bloquante** ; contrôle global sur les `197` avis `N°4534`–`N°4548` -> **`0` erreur bloquante (contre `123` avant correction)** ; contrôle nominal des 6 cas signalés (`N4548_avis_001`, `008`, `011`, `N4547_avis_002`, `009`, `010`) tous conformes.

## 2026-12-09 — 08:23 — Complément d'extraction sur l'avis Commune de Thiou (`Quotidien_N4542_avis_007`)
- **Demande :** Corriger les informations mal affichées sur l'avis *« Travaux de réalisation et de réhabilitation par la commune de Thiou des forages équipés de pompe à usage eau potable »*.
- **Ce qui a été fait :**
  - **Base SQLite (`marches_publics_burkina.db`, `annonces_avis`) :** Complément des 8 champs structurés qui étaient restés vides/`NULL` ou génériques sur `Quotidien_N4542_avis_007` :
    - `type_procedure` : `Demande de cotation` (au lieu de `Demande de prix`)
    - `cout_acquisition_dossier_fcfa` : `0` (dossier gratuit)
    - `delai_validite_offres_jours` : `60` jours
    - `lieu_depot_offres` : `Secrétariat de la Mairie de Thiou sise à Ouahigouya, côté Nord du Lycée YAMWAYA et face du centre de formation en informatique ADAMS`
    - `date_heure_ouverture_plis` : `09/12/2026 à 09:30 TU`
    - `lieu_ouverture_plis` : `Salle de réunion de la Mairie de Ouahigouya`
    - `qualifications_ou_agrement` : `Agrément technique catégorie Fn1 minimum en cours de validité ; matériel minimum et personnel minimum exigés au dossier`
    - `signataire_nom_fonction` : `Amady BADINI, Contrôleur des Impôts — Personne Responsable de la Commande Publique`
  - **Vérifications :** `backend.avis_validator.validate_avis` -> `ok=True`, `0` erreur, `0` avertissement ; `GET /api/data/item` via FastAPI `TestClient` -> HTTP `200`, `compliance_status: "conforme"`, `missing_fields: []`, `quality_score: 85`.

## 2026-12-09 — 08:30 — Remplacement de la photo Hero par une animation Veille DGCMEF et déplacement du portrait dans la carte d'inscription (`accueil.html`)
- **Demande :** Éviter d'afficher deux portraits féminins sur la page d'accueil (mode déconnecté) : remplacer l'image du hero (*« Trouvez les marchés publics faits pour votre entreprise »*) par une animation stylée, et déplacer `/assets/hero-entrepreneure-bf.jpg` dans le visuel *« Accompagnement professionnel, de l'inscription au pilotage »* au-dessus de *« Ouvrir mon espace entreprise »*.
- **Ce qui a été fait :**
  - **`web/app/accueil.html` :**
    - Remplacement du portrait dans la section hero par une carte glassmorphique animée CSS/SVG (*Veille DGCMEF · En direct* : faisceau de scan vertical `.vbf-scan-beam`, anneau radar pulsant `.vbf-radar-ring`, 3 cartes d'opportunités flottantes BTP/Informatique/Fournitures `.vbf-opp-1..3`, et jauge animée de prévision de prix gagnant `.vbf-gauge-fill`), avec désactivation propre sous `prefers-reduced-motion: reduce`.
    - Déplacement de `/assets/hero-entrepreneure-bf.jpg` dans `#express-auth-guest` (remplacement de l'URL externe `ceros.com` sous *« Accompagnement professionnel, de l'inscription au pilotage »*).
  - **Vérification :** Test FastAPI `TestClient` sur `GET /` -> HTTP `200`, 0 occurrence `ceros.com`, animation bien placée dans le hero et une unique occurrence de `/assets/hero-entrepreneure-bf.jpg` dans `#express-auth-guest`.

## 2026-12-09 — 08:39 — Audit depuis le 1er novembre (396 avis), patchs Texte source / validateur / règles et complétion opérationnelle N°4547–N°4548
- **Demande :** Auditer pourquoi `Quotidien_N4547_avis_007` (PACTDIGITAL-BF / ESI Nazi Boni) n'affichait que *« Détail de l'extraction structurée »* au clic sur *« Texte source de l'avis »* et manquait lieu de dépôt, ouverture des plis et délai d'exécution ; recenser ces manques sur tous les avis depuis le 1er novembre 2026, renforcer les règles/patchs préventifs et corriger par extraction cognitive.
- **Ce qui a été fait :**
  - **Audit complet ([audit_avis_nov_dec_2026.md](file:///C:/Users/DANIEL/.gemini/antigravity/brain/92f2df28-0e50-4d7e-bb72-769e47d9d551/audit_avis_nov_dec_2026.md)) :**
    - Analyse des `396` avis parus depuis le `2026-11-01` (`N°4521` à `N°4548`) : `196` sans `lieu_depot_offres`, `262` sans `date_heure_ouverture_plis`, `258` sans `lieu_ouverture_plis`, `145` sans `delai_execution_jours`, `259` sans `qualifications_ou_agrement`, `198` sans `signataire_nom_fonction` (taux proche de 100 % sur `N°4537`–`N°4548`), et `32` avis (`Q4544_AVIS_*` & `Q4545_AVIS_*`) avec `texte_integral` vide et ID non canonique.
  - **Patchs préventifs :**
    - **`.agent/rules/extraction_avis_max.md` :** Ajout de la section 7 rendant obligatoires les 7 champs opérationnels, `texte_integral >= 150` car. et l'ID canonique `Quotidien_NXXXX_avis_YYY`.
    - **`backend/avis_validator.py` :** Rejet en erreur bloquante des IDs non canoniques et vérification automatique de `lieu_depot_offres`, `date_heure_ouverture_plis` et `delai_execution_jours` face aux mentions du texte.
    - **`web/app/market.html` :** Repli par défaut de *« Détail de l'extraction structurée »* dans un `<details>` dès que le texte intégral (`d.markdown`) est présent, et affichage d'un bandeau d'information explicite lorsque `d.markdown` est vide en attente de synchronisation.
  - **Ré-extraction cognitive opérationnelle (`Quotidien N°4547`–`N°4548`, 42 avis via 2 subagents parallèles) :** Complément des 7 champs opérationnels + critères dans `marches_publics_burkina.db` (ex. `Quotidien_N4547_avis_007` PACTDIGITAL-BF : `120` j, dépôt Cité AZIMO, ouverture `15/12/2026 à 09:00`, signataire `Haoua OUATTARA/DAMA`).
  - **Vérifications :** `py_compile backend/avis_validator.py` OK ; `node --check` sur `web/app/market.html` OK ; `python -m backend.avis_validator --audit-recent 42` -> `41/42` conformes (le seul flag restant est `N4548_avis_007`, rectificatif sans heure/lieu d'ouverture publié dans son texte) ; `GET /api/data/item` et `GET /api/markets/{tok}/source` sur `Quotidien_N4547_avis_007` via `TestClient` -> HTTP `200`, `compliance_status: "conforme"`, `markdown_len: 7460`.

## 2026-12-09 — 08:48 — Ré-extraction cognitive complète `Quotidien N°4544`–`N°4545` (PDF) & champs opérationnels `N°4537`–`N°4546` + script synchro Supabase (`scripts/sync_avis_to_supabase.py`)
- **Demande :** Étendre la passe cognitive corrective aux bulletins `N°4521`–`N°4546` (en particulier les `122` avis `N°4537`–`N°4546` sans champs opérationnels et les `32` avis `Q4544`/`Q4545` sans `texte_integral`), puis préparer la synchronisation vers Supabase PostgreSQL pour la production (`veillebf.site`).
- **Ce qui a été fait :**
  - **Ré-extraction cognitive PDF complète (`N°4544` & `N°4545`, `32` avis via 2 subagents parallèles) :** Lecture cognitive des pages PDF (`scratch/pdf_4544_pages` et `pdf_4545_pages`), reconstitution du `texte_integral` complet, passage aux IDs canoniques (`Quotidien_N4544_avis_001..016`, `Quotidien_N4545_avis_001..016`), extraction complète des lots (`58` lignes insérées dans `detail_lots`) et mise à jour de `annonces_avis_fts`.
  - **Ré-extraction cognitive des champs opérationnels (`N°4537`–`N°4546`, `122` avis via 4 subagents parallèles) :** Complément des 7 champs (`lieu_depot_offres`, `date_heure_ouverture_plis`, `lieu_ouverture_plis`, `delai_execution_jours`, `delai_validite_offres_jours`, `qualifications_ou_agrement`, `signataire_nom_fonction`) + `criteres_eligibilite` et correction des durées de validité par défaut erronées (`90` -> `60`/`70`/`120`).
  - **Script de synchronisation (`scripts/sync_avis_to_supabase.py`) :** Création du script idempotent (`ON CONFLICT (id) DO UPDATE`, ajout `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` pour `date_parution_iso`, `date_limite_depot_iso`, `criteres_eligibilite`, nettoyage `Q4544_AVIS_*`/`Q4545_AVIS_*` et remplacement `detail_lots`) prêt pour l'exécution avec `DATABASE_URL` (absent du `.env` local).
  - **Vérifications :**
    - `py_compile scripts/sync_avis_to_supabase.py` & `--dry-run` : OK (`396 avis, 1036 lots` préparés depuis `2026-11-01`).
    - Sur les `396` avis depuis le `2026-11-01` : `texte_integral` vide `32 -> 0 (0,0 %)`, IDs non canoniques `32 -> 0 (0,0 %)`, `lieu_depot_offres` manquant `196 -> 4 (1,0 %)`, `signataire_nom_fonction` manquant `198 -> 3 (0,8 %)`, `date_heure_ouverture_plis` manquant `262 -> 105 (26,5 %)`, `lieu_ouverture_plis` `258 -> 101 (25,5 %)`, `qualifications_ou_agrement` `259 -> 98 (24,7 %)`, `delai_execution_jours` `145 -> 92 (23,2 %)`, `delai_validite_offres_jours` `133 -> 99 (25,0 %)`.
    - `backend.avis_validator.validate_avis` sur `N°4537`–`N°4548` (`196` avis) : **`194 / 196` conformes** (les `2` seuls signalements restants sont un rectificatif SONABEL sans heure d'ouverture publiée et un communiqué AGETIB en pied d'AMI `N4546_avis_017`).

## 2026-12-09 — 08:58 — Synchronisation en direct vers Supabase (396 avis depuis le 01/11/2026 et 1 036 lots)
- **Demande :** Configurer les variables Supabase fournies (`.env`) et pousser les avis corrigés vers la base de production Supabase (`veillebf.site`).
- **Ce qui a été fait :**
  - **`.env` :** Ajout / mise à jour de `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `SUPABASE_SECRET_KEY` et `SUPABASE_JWKS_URL` sans écraser les variables existantes.
  - **`scripts/sync_avis_to_supabase.py` :** Ajout du mode REST PostgREST (`sync_via_rest`) utilisant `SUPABASE_URL` + `SUPABASE_SECRET_KEY`, avec détection automatique des 35 colonnes distantes de `annonces_avis` (`date_parution_iso` ignorée car absente en PG, `criteres_eligibilite` incluse), suppression des anciens IDs `Q4544_AVIS_*`/`Q4545_AVIS_*`, upsert des avis par lots de 30 et remplacement des `detail_lots`.
  - **Exécution & Vérification en direct sur Supabase (`--since 2026-11-01`) :**
    - `396` avis et `1 036` lots synchronisés avec succès (`0` ID non canonique `Q4544`/`Q4545` restant).
    - Vérification directe en base distante confirmée pour `Quotidien_N4547_avis_007` (`texte_integral` 8 287 car., référence complète, délai 120 j, dépôt, ouverture, signataire), `Quotidien_N4548_avis_001` (`100 000 000` FCFA), `Quotidien_N4548_avis_011` (`N°038/2026/ONEA/DG/DM/SMFE`, 4 lots, `749 453 450` FCFA) et `Quotidien_N4544_avis_001` (`tlen=3616`, `18 000 000` FCFA).

## 2026-12-09 — 09:46 — Fix Postgres `sqlite_master` sur `/api/markets/{ref}/source` et diagnostic d'erreur front (`market.html`)
- **Demande :** Résoudre l'erreur *« Impossible de charger le texte source pour le moment. »* signalée sur `Quotidien_N4546_avis_007` (*ACQUISITION, INSTALLATION, CONFIGURATION ET MISE EN SERVICE D'EQUIPEMENTS DE TRANSMISSION OPTIQUE POUR LE BACKBONE NATIONAL*, Réf. `2026-003/MTDPCE/SG/DMP`).
- **Ce qui a été fait :**
  - **`backend/routes_data.py` (`get_market_source`) :** Import de `IS_POSTGRES` et contournement explicite de `SELECT name FROM sqlite_master ...` lorsque `IS_POSTGRES` est vrai afin d'éviter toute erreur `InFailedSqlTransaction` en base PostgreSQL Supabase lors de la lecture des communiqués liés.
  - **`web/app/market.html` :** Remplacement du message générique unique dans le `.catch()` du bouton *« Texte source de l'avis »* par un retour ciblé selon le code HTTP (`401` connexion requise, `429`/`403` limite de requêtes temporaire, `404` avis introuvable/à recharger, ou détail serveur avec code HTTP).
  - **Vérifications :** `py_compile backend/routes_data.py` OK ; `node --check` sur `web/app/market.html` OK ; vérification directe sur Supabase (`Quotidien_N4546_avis_007` présent avec `texte_integral` de `8 131` car. et `1` lot dans `detail_lots`) ; FastAPI `TestClient` sur `GET /api/markets/{tok}/source` -> HTTP `200`, `available=True`, `markdown_len=7452`.

## 2026-12-09 — 10:07 — Gating conversion Gratuit -> Pro/Entreprise sur la fiche marché (critères à 1 max + champs stratégiques masqués)
- **Demande :** Limiter l'aperçu des critères d'éligibilité à **1 critère max** en plan `Gratuit` (avec lien « Voir plus » indiquant explicitement *Réservé aux offres Pro et Entreprise*) et masquer aux comptes gratuits les champs stratégiques : ouverture des plis, délai d'exécution, validité des offres et marché réservé.
- **Ce qui a été fait :**
  - **`backend/routes_data.py` :**
    - Ajout du helper `_mask_market_for_free(item)` qui efface côté serveur (`None`) `opening_datetime`, `opening_place`, `delai_execution`, `delai_validite`, `reserved`, limite `criteres_apercu` à `[:1]` (tout en conservant `criteres_total`) et positionne `fields_locked: True`.
    - Application dans `_BOOTSTRAP_FREE_CACHE` (à la fois pour `/api/data/bootstrap` et `items_by_tok` pour `/api/data/item`) ainsi que dans le repli SQLite/Postgres de `get_single_data_item` pour les comptes `gratuit` (avec ajout du repli JSON sur `criteres_eligibilite`).
  - **`web/app/market.html` :**
    - Ajout du style `.mk-lock-pill` et détection de `!m.fields_locked` (`isPaid`).
    - En `Gratuit` : affichage d'un seul critère maximum et remplacement du bouton « Voir plus » par un badge cliquable `🔒 Voir les X autres critères · Réservé Pro & Entreprise →` vers `/tarifs?gate=criteres` ; remplacement de *Ouverture des plis*, *Délai d'exécution*, *Validité des offres* et *Marché réservé* (frise, cartes thématiques et tableau complet) par des badges cadenas renvoyant vers `/tarifs`.
  - **Vérifications :** `py_compile backend/routes_data.py` OK ; `node --check` sur `market.html` OK ; tests FastAPI `TestClient` passés (`Gratuit` sur `N4547_avis_007` -> `1` critère sur `5`, `fields_locked: True`, champs stratégiques à `None`, `/api/data/bootstrap` `15` marchés verrouillés ; `Pro` -> `3` critères en aperçu, `delai_execution: 120`, `opening_datetime` affiché).

## 2026-12-09 — 10:32 — Clôture auto +14 j, score d'adéquation Range/Précis (3/15/illimité), 4e carte Documents à fournir, masquage `pages` en Gratuit & reclassement `N4545_avis_004`
- **Demandes :**
  1. Clôturer automatiquement un avis dès que son résultat lié apparaît, sinon au bout de **2 semaines (14 jours)** lorsque la date limite n'est pas précisée ; vérifier le rendu texte `.md`.
  2. Enrichir le **score d'adéquation** (mots-clés/alertes Radar, budget, secteur, historique réel en base) avec un affichage par **fourchette vague (`adequation_range`)** et un bouton de précision plafonné à **`3/mois` en Gratuit**, **`15/mois` en Pro** et **illimité en Entreprise**.
  3. Ajouter une 4e carte **« Documents à fournir »** (séparée des critères d'éligibilité et réservée **Pro & Entreprise**) dans *L'essentiel pour soumissionner*, et masquer le numéro de **page (`pages`)** aux comptes **Gratuit**.
  4. Auditer `Quotidien_N4545_avis_004` (*Avis de visite de site : Entretien/nettoyage CHU-T*, p. 32 du 03/12/2026) et empêcher les communiqués d'entrer dans `annonces_avis`.
- **Ce qui a été fait :**
  - **`export_db_to_front.py`, `backend/routes_data.py`, `web/app/market.html` :**
    - Clôture immédiate (`status="result"`) si un résultat est lié dans `resultats_marches.annonce_avis_id`, sinon calcul d'une date limite implicite à `pub_iso + 14 jours` entraînant `status="closed"` et le tampon `CLÔTURÉ` dès dépassement. Audit `clean_avis_text` OK sur 5 avis récents (`ratio >= 0.89`).
    - Séparation `_split_documents_a_fournir()` (JSON + chaînes `;`), exposition `documents_a_fournir` et 4e carte dans `.mk-thematic-grid` (`2x2` desktop, réservée Pro/Entreprise).
    - Masquage serveur (`_mask_market_for_free` + `/api/markets`) et UI de `pages` (`None`) et `documents_a_fournir` (`None`) pour les comptes `gratuit`.
  - **`backend/plans.py`, `backend/scoring.py`, `backend/routes_profil.py`, `web/app/market.html` :**
    - Ajout de `adequation_par_mois` (`3` Gratuit, `15` Pro, `-1` Entreprise), table `adequation_mensuelles` (avec RLS Postgres), contexte `_load_adequation_context` (alertes Radar, concurrents surveillés, historique réel `entreprises`/`resultats_soumissionnaires`), calcul `adequation_range`, et endpoint `POST /api/scoring/{avis_ref}/unlock-adequation`.
  - **Reclassement `Quotidien_N4545_avis_004` & Garde-fou (`backend/avis_validator.py`, `.agent/rules/extraction_avis_max.md`) :**
    - Suppression de `Quotidien_N4545_avis_004` de `annonces_avis` (local + Supabase) — il s'agissait d'un communiqué pur de visite de site rattaché au marché `N°2026-01/MS/SG/CHU-T` (`Quotidien N°4541`) — et insertion dans `communiques` (`Quotidien_N4545_com_visite_004`).
    - Ajout du rejet bloquant `_PURE_COMMUNIQUE_RE` dans `backend/avis_validator.py` et règle d'exclusion dans `.agent/rules/extraction_avis_max.md`.
- **Vérifications :** `py_compile` sur tous les modules modifiés et `node --check` sur `market.html` OK ; tests `TestClient` passés (clôture auto, adéquation `3/15/-1`, `pages=None` & `documents_a_fournir=None` en Gratuit vs Pro, rejet `validate_avis` sur visite de site, et état vérifié en direct sur Supabase).

---

## 2026-12-09 11:20 — Audit et séparation des Communiqués (`Communiqué`) dans `annonces_avis`

### Modifications demandées
- Identifier et reclasser tous les communiqués présents par erreur dans `annonces_avis` sous la catégorie explicite `Communiqué`.
- Exclure les lignes `Communiqué` des listes de marchés, statistiques et exports.
- Normaliser les catégories bruitées dans `annonces_avis`.

### Ce qui a été fait
1. **Création de [`backend/doc_kind.py`](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/backend/doc_kind.py)** :
   - Définition de `COMMUNIQUE_CATEGORY = "Communiqué"`, `SQL_NOT_COMMUNIQUE = "COALESCE(categorie_marche, '') <> 'Communiqué'"`, `is_communique(...)` et `canonical_category(...)`.
2. **Nettoyage SQLite ([`marches_publics_burkina.db`](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/marches_publics_burkina.db)) et Supabase (`annonces_avis`)** :
   - `38` lignes mises à jour localement et sur Supabase :
     - `8` communiqués reclassés en `categorie_marche = 'Communiqué'`.
     - `16` avis `Quotidien_N4544_avis_001..016` corrigés (`DP`/`AO` → `Demande de prix` / `Appel d'offres ouvert` et catégories normalisées).
     - Catégories bruitées normalisées (`Fournitures et Services courants`, `Travaux`, `Prestations intellectuelles`).
3. **Filtrage backend et export** :
   - [`backend/routes_data.py`](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/backend/routes_data.py) : ajout de `COALESCE(categorie_marche, '') <> 'Communiqué'` sur `/api/stats`, `/api/markets` et `/api/markets/{market_ref}/similar-open`.
   - [`export_db_to_front.py`](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/export_db_to_front.py) : ajout du filtre `WHERE COALESCE(categorie_marche, '') <> 'Communiqué'` dans `build_bootstrap_payload`.
4. **Vérification** :
   - `python -m py_compile backend/doc_kind.py backend/routes_data.py export_db_to_front.py` : OK.
   - `TestClient` sur `/api/stats` : `200`, `9292` annonces (`Communiqué` exclu des catégories et du total).

## 2026-12-09 11:45 — Correction de la synchronisation Supabase (`sync_bulletin_to_supabase.py`)
- **Demande :** Corriger l'erreur DNS `could not translate host name "db.xuuxlgfarskzrttugrkh.supabase.co"` lors de la synchronisation du bulletin vers Supabase prod (étape `6/6`).
- **Modifications effectuées :**
  - [sync_bulletin_to_supabase.py](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/sync_bulletin_to_supabase.py) : ajout d'un repli automatique vers l'API PostgREST HTTPS (`_sync_via_rest` utilisant `SUPABASE_URL` et `SUPABASE_SECRET_KEY` en IPv4) lorsque `PG_DSN` est absent ou échoue (DNS IPv6).

## 2026-12-09 11:58 — Branchement de `doc_kind.py` dans l'ingestion et l'enrichissement
- **Demande :** Brancher `is_communique` et `canonical_category` dans `ingest_bulletin.py` et `enrich_avis_from_md.py` pour taguer automatiquement les futurs communiqués.
- **Modifications effectuées :**
  - [ingest_bulletin.py](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/ingest_bulletin.py) : détection automatique via `backend.doc_kind.is_communique` -> `COMMUNIQUE_CATEGORY` (`"Communiqué"`), sinon normalisation via `canonical_category`.
  - [enrich_avis_from_md.py](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/enrich_avis_from_md.py) : vérification et mise à jour de `categorie_marche` via `is_communique` / `canonical_category`.
- **Vérification :** `python -m py_compile ingest_bulletin.py enrich_avis_from_md.py` (exit 0).

## 2026-12-09 12:30 — Mise en page 4 colonnes sur « L’essentiel pour soumissionner »
- **Demande :** Afficher les 4 colonnes de la section « L’essentiel pour soumissionner » sur la même ligne.
- **Modification effectuée :**
  - [market.html](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/web/app/market.html) : `.mk-thematic-grid` passé à `repeat(4, minmax(0, 1fr))` sur desktop (avec repli `2` colonnes sous `1100px` et `1` colonne sous `780px`).

## 2026-12-09 12:55 — Audit et correction cognitive des marchés récents (Quotidien N°4549)
- **Demande :** Auditer les marchés les plus récents (`Quotidien N°4547–4549`) pour détecter les montants prévisionnels, dates de clôture et nombres de lots manquants (notamment ISTIC et CHR de Ziniaré), vérifier les fichiers `.md` sources et corriger.
- **Constats :**
  - Sur `Quotidien N°4549` (15 avis), tous avaient `date_limite_depot_iso = None`, `nombre_lots = None` et `date_parution_iso = None`.
  - 3 avis avaient un budget prévisionnel bien présent dans leur `.md` mais manquant en base :
    - `Quotidien_N4549_avis_002` (ISTIC) : `16 637 960` FCFA TTC, `1` lot, `2026-12-18`.
    - `Quotidien_N4549_avis_011` (CHR Ziniaré entretien/nettoyage) : `61 000 000` FCFA TTC (`30M + 31M`), `2` lots, `2026-12-18`.
    - `Quotidien_N4549_avis_012` (CHR Ziniaré brancardage/nursing) : `37 300 000` FCFA TTC (`14,3M + 23M`), `2` lots, `2026-12-18`.
  - `Quotidien_N4548_avis_006` (SKBo DGCOOP/DGEP) : aucun budget mentionné dans le `.md` (demande de cotations Banque Mondiale), `date_limite_depot_iso = 2026-12-18`, `2` lots (conforme).
- **Actions effectuées :**
  - Mise à jour cognitive en base SQLite des 15 avis de `Quotidien N°4549` (`date_parution_iso = 2026-12-09`, `date_limite_depot_iso`, `nombre_lots`, et budgets pour `002`, `011`, `012`).
  - Lancement de `python sync_bulletin_to_supabase.py --bulletin 4549` pour pousser les corrections vers Supabase prod.

## 2026-12-09 13:45 — Masquage du numéro de Quotidien sur les communiqués (compte gratuit)
- **Demande :** Empêcher les comptes gratuits de voir dans quel Quotidien un communiqué est affiché.
- **Modifications :**
  - `backend/routes_data.py` : ajout de `_mask_communique_for_free()` (masque `bulletin`, `bulletin_num`, `page`, `pages`, `bulletin_origine` et positionne `bulletin_locked: True`) dans `_BOOTSTRAP_FREE_CACHE` et dans `GET /api/communiques/{com_ref}` pour les utilisateurs sans `FEAT_TEXTE_SOURCE`.
  - `web/app/communiques.html` : affichage de `Bulletin officiel (Offre Pro)` lorsque `m.bulletin_locked` est vrai ou `m.bulletin` est absent.
- **Vérification :** `python -m py_compile backend/routes_data.py` -> `exit 0`.

## 2026-12-09 16:25 — Audit qualité complet Nov–Déc 2026 (Résultats, Avis, Communiqués)
- **Demande :** Auditer depuis le 1er novembre jusqu'au 9 décembre 2026 (`Quotidien N°4522` à `N°4549`) les Résultats, Avis et Communiqués : disponibilité des `.md`, cohérence titres/lots/attributaires/montants (extraction cognitive depuis les `.md`), liens avis↔résultats et anomalies.
- **Corrections cognitives appliquées :**
  - **Résultats (`resultats_marches` / `resultats_lots`) :**
    - `Quotidien_N_4539_res_REGION_DU_SOUROU_018_01` : titre corrigé (`Acquisition de matériels et outillages médicaux techniques au profit du Centre médical urbain de Toma`), lot 1 complété (`BADRO SERVICES SARL`, `16 972 530` FCFA TTC, `3` plis, `30 jours`).
    - `Quotidien_N_4549_res_BUREAU_NATIONAL_DES__002_01` : titre corrigé (`Recrutement d'un bureau d'étude ou consultant... SIS-BF`), lot 1 complété (AMI liste restreinte de 6 cabinets retenus sur 8).
    - `Quotidien_N_4549_res_MINISTERE_DE_L_AGRIC_003_01` : titre corrigé (`Recrutement d'un bureau de suivi-contrôle des travaux de réhabilitation des barrages de Poédogo et Nambéguian au profit du PSE-BF`), méthode `SQC`, `GERTEC / Faso Ingénierie / AC3E / SERAT` (1er sur 11 plis).
    - `Quotidien_N_4549_res_LOTERIE_NATIONALE_BU_004_01` : titre corrigé (`Acquisition de licence Kaspersky au profit de la LONAB`), lot unique complété (`GROUPEMENT NEURONES TECHNOLOGIES SARL BF & NEURONES TECHNOLOGIES SA CÔTE D’IVOIRE`, `18 004 611` FCFA TTC, budget `23 000 000`, `2` plis, `30 jours calendaires`).
    - `Quotidien_N_4549_res_SOCIETE_NATIONALE_D__005_01` : titre corrigé (`Fourniture et mise en service d'équipements d'ateliers d'énergie au profit de la SONABEL`), montants/bornes ajoutés sur lots 1 (`TC SOLUTIONS`, `21 108 154`) & 2 (`MCE SARL`, `109 685 897`), et lots 3 & 4 basculés en `est_infructueux = 1` (étaient attribués à tort à `TC SOLUTIONS`).
    - `Quotidien_N_4549_res_REGION_DU_CENTRE_EST_009_01` : titre corrigé (`Réalisation d'un périmètre maraîcher dans la commune de Zoaga`), lot 1 complété (`Hydraulic works and Public Works Company`, `11 316 500` HTVA, budget `14 300 000`, `1` pli, `30 jours`).
    - Suppression de 3 faux résultats : `Quotidien_N_4522_res_MINISTERE_DE_L_ENSEI_002` (enregistrement vide), `Quotidien_N_4542_res_CENTRE_HOSPITALIER_U_016_03` (communiqué rectificatif CS2B mal classé), `Quotidien_N_4549_res_CENTRE_HOSPITALIER_R_010_01` (communiqué additif DAO 2026-0049 MS mal classé).
  - **Avis (`annonces_avis`) :**
    - `Quotidien_N4540_avis_007` : `date_limite_depot_iso = '2026-12-28'`, `date_limite_depot = '28/12/2026'`, `heure_limite_depot = '09h00'`.
    - `Quotidien_N4541_avis_001` : `nombre_lots = 2`, `allotissement_type = 'Alloti'`.
- **Synchronisation :** `sync_bulletin_to_supabase.py` lancé sur les bulletins `4539`, `4540`, `4541`, `4549`.

## 2026-12-09 17:15 — Normalisation `numero_lot` dans `sync_bulletin_to_supabase.py`
- **Demande :** Corriger l’erreur PostgreSQL `22P02` (`"Unique"` / `"Lot 1"` dans `numero_lot`) bloquant l’upsert REST de `resultats_lots` et relancer la sync pour `4539`, `4540`, `4541`.
- **Modification :** Dans `_sync_via_rest` (`sync_bulletin_to_supabase.py`), normalisation automatique de `numero_lot` en entier pour `resultats_lots` et `detail_lots` (ex. `"Lot 2"` -> `2`, `"Unique"` -> `1`).
- **Vérification :** `python -m py_compile sync_bulletin_to_supabase.py` -> `exit 0` ; re-synchronisation de `4539`, `4540`, `4541` lancée.

## 2026-12-09 17:18 — Garde-fous préventifs dans `extract_and_load_resultats.py` & confirmation sync `4539`–`4541`
- **Causes identifiées :**
  1. SQLite accepte du texte (`"Unique"`, `"Lot 1"`) dans `resultats_lots.numero_lot` (typage dynamique), mais PostgreSQL/Supabase rejette ces valeurs avec `22P02` (`invalid input syntax for type integer`), bloquant en cascade `resultats_soumissionnaires` (`23503`).
  2. Absence de garde-fou vidant `attributaire_nom` / `montant_attribue_*` lorsqu’un lot est marqué `infructueux: true`, et de nettoyage amont avant insertion.
- **Patchs déployés :**
  - `extract_and_load_resultats.py` : normalisation systématique de `numero_lot` en entier (extraction du chiffre ou `idx` par défaut) et mise à `None` de `attr_nom`, `attr_min`, `attr_max` dès que `lot.get("infructueux")` est vrai.
  - `sync_bulletin_to_supabase.py` : normalisation équivalente en défense en profondeur avant l’upsert REST.
- **Vérifications :**
  - `python -m py_compile extract_and_load_resultats.py` -> `exit 0`.
  - Sync Supabase REST terminée sans erreur (`exit 0`) : bulletin `4539` (`350` lignes dont `53/53` `resultats_lots`, `133/133` `resultats_soumissionnaires`), `4540` (`687` lignes dont `78/78` lots, `333/333` soumissionnaires), `4541` (`466` lignes dont `48/48` lots, `212/212` soumissionnaires).

## 2026-12-09 17:42 — Correction cognitive complémentaire des titres suspects (Nov–Déc)
- **Demande :** Corriger les cas manqués par le premier filtre strict (`"La prise de vue"` et titres commençant par une minuscule ou préfixe coupé), et vérifier `PRPRSS` (`Quotidien N°4548`).
- **Corrections cognitives appliquées :**
  - `Quotidien_N_4547_res_REGION_DU_NAZINON_007_01` (*"La prise de vue"*) : titre corrigé en `Acquisition d'autres matériels et outillages au profit de la mairie de Saponé`, lot unique complété (`SLAK INTERNATIONAL SARL`, `18 497 562` FCFA TTC, budget `19 138 380`, moyenne pondérée `18 882 053`, borne inf `16 049 745`, seuil `15 247 258`, `6` plis, `60 jours`).
  - `Quotidien_N_4548_res_MINISTERE_DE_LA_SANT_002_01` (*PRPRSS*) : `objet` déjà propre (`Acquisition d’équipements pédagogiques au profit du PRPRSS`), nettoyage de `json_brut` (qui contenait encore `"pour l’acquisition..."`) et ajout des bornes manquantes sur le lot (`76 954 230` / `73 106 518` / `104 114 546`, `2` plis).
  - `Quotidien_N_4546_res_AUTORITE_DE_REGULATI_008_02` : titre clarifié en `Rectificatif (note critère II soumissionnaire n°2) — Accord-cadre assistance juridique et judiciaire de l'ARCEP` (`est_rectificatif=1`).
  - Normalisation de la casse / suppression d'article coupé sur 7 titres (`4541`, `4536`, `4527`, `4523`).
- **Synchronisation :** `sync_bulletin_to_supabase.py` lancé sur `4546`, `4547`, `4548`, `4541`, `4536`, `4527`, `4523`.

## 2026-12-09 17:48 — Ré-extraction cognitive complète Vague 1 (`Quotidien N°4546`–`N°4549`)
- **Action :** Deux agents cognitifs parallèles ont lu l'intégralité des `.md` dans `resultats_decoupes_md/2026/termine/` pour `4549`, `4548`, `4547`, `4546` (sans script ni regex d'extraction) et corrigé/complété `marches_publics_burkina.db`.
- **Résultats :**
  - `Quotidien N°4549` : passé de `5` à `12` dossiers complets (`+7` dossiers / `13` lots ajoutés : AGP, LONAB 012f 3 lots, ACOMOD-B Ziniaré/CCVA, FEJ-PEFJ 4 lots, CHRU-FG), `SONABEL 037/2026` lié à `Quotidien_N4465_avis_004`.
  - `Quotidien N°4548` : passé de `8` à `17` dossiers complets (`+9` dossiers / `19` lots ajoutés : Burkina Suudu Bawde, CPAMAP, MAERAH 034T & 035T, Sabcé, Bissiga, Nakambé AEPS, Toma, Mankarga), suppression des lots parasites mélangés sur `032T` et `Korsimoro`.
  - `Quotidien N°4547` : `17` marchés / `18` lots nettoyés (`audit_statut = VALIDE_CERTIFIE_COGNITIF`), scission du dossier MGDP incinérateurs (`MEDIC BIO`), suppression du fragment `008_05`, correction d'attributaires erronés (`LIFA` -> `LEADER DE COMMERCE DU BURKINA`, `GENERAL MULTI-SERVICES` -> `GENERAL MICRO SYSTEM`, `DME-CI` nettoyé), correction `Loumbila` -> `Dapelogo`, et remplacement des 14 titres génériques.
  - `Quotidien N°4546` : `22` marchés / `26` lots nettoyés, suppression du faux résultat `008_02`, nettoyage d'attributaires parasites (`PACTDIGITAL`, `ARCEP 008_03`), correction des numéros de lots de Boromo (`1,2,3` -> `5,6,7`), et remplacement des 12 titres génériques.
- **Synchronisation Supabase REST :** `100 %` réussie (`4549` : `64` lignes, `4548` : `314` lignes, `4547` : `172` lignes, `4546` : `232` lignes).

## 2026-12-09 17:50 — Refonte SEO classique & AI SEO (GEO) pour `https://veillebf.site`
- **Demande :** Booster drastiquement le SEO classique (Google/Bing) et AI SEO (ChatGPT Search, Perplexity, Claude, Gemini) afin que « Veille BF » et « marchés publics au Burkina » ressortent parmi les meilleurs résultats.
- **Modifications effectuées :**
  - `backend/main.py` : verrouillage de `_public_base()` sur `https://veillebf.site` (suppression fuite `veille-bf.vercel.app` dans `sitemap.xml`/`robots.txt`), ajout des 3 nouvelles pages vitrines publiques dans `PUBLIC_ROUTES` (`quotidien-dgcmef`, `estimation-prix-marches`, `glossaire-marches-publics`), enrichissement `robots.txt` (`Googlebot`, `Bingbot`, `GPTBot`, `OAI-SearchBot`, `ChatGPT-User`, `PerplexityBot`, `ClaudeBot`, `anthropic-ai`, `Google-Extended`, `Applebot-Extended`), ajout route IndexNow `GET /8f4e2b9c7a1d6035e8b4c2a9f1d7306e.txt`.
  - `backend/security_mw.py` : `X-Robots-Tag: noindex, nofollow` automatique sur tout host `*.vercel.app` et sur les pages privées/auth/admin.
  - `web/app/assets/og-veillebf.png` & `web/app/8f4e2b9c7a1d6035e8b4c2a9f1d7306e.txt` : création image OG/Twitter PNG `1200x630` (remplaçant SVG) et fichier IndexNow.
  - `web/app/robots.txt`, `web/app/sitemap.xml`, `web/app/llms.txt`, `web/app/llms-full.txt`, `web/app/manifest.webmanifest` : alignés sur `https://veillebf.site` et `backend/plans.py`.
  - `web/app/accueil.html`, `web/app/pricing.html`, `web/app/assets/shell.js`, `login.html`, `register.html`, `forgot-password.html` : optimisation `<title>`, `<meta>`, `hreflang="fr-BF"`, `og:image` PNG, JSON-LD `@graph` (`Organization`, `WebSite` avec `SearchAction`, `SoftwareApplication`, `Dataset`, `FAQPage`, `BreadcrumbList`), rendu statique SEO sur `/tarifs`.
  - Création de 3 pages vitrines publiques SEO/GEO : `web/app/quotidien-dgcmef.html`, `web/app/estimation-prix-marches.html`, `web/app/glossaire-marches-publics.html`.
  - `scripts/submit_indexnow.py` : script CLI IndexNow (`--dry-run` validé).
- **Vérifications :** `py_compile`, `node --check`, `submit_indexnow.py --dry-run`, validation JSON-LD/XML, et suite `FastAPI TestClient(app)` passés (`200 OK` sur les pages publiques & fichiers IA, `noindex` sur `vercel.app`/auth/privé, `302` sur routes protégées).

## 2026-12-09 18:05 — Ré-extraction cognitive complète Vague 2 (`Quotidien N°4538`–`N°4543`) & purge orphelins
- **Action :** Deux agents cognitifs parallèles ont audité et corrigé intégralement `4538`, `4539`, `4540`, `4541`, `4542` et `4543` à partir des `.md` dans `resultats_decoupes_md/2026/termine/` (zéro regex / zéro script d'extraction automatique).
- **Résultats clés :**
  - `Quotidien N°4543` : `17` dossiers / `33` lots certifiés (`17` doublons `rep_*` et `5` lots obsolètes supprimés, SONABEL `018/2026` lot 3 corrigé `GATS` -> `GARAGE TIEMTORE SALIFOU`, montants/budgets/BI/ST complétés).
  - `Quotidien N°4542` : `18` dossiers / `39` lots certifiés (`5` doublons supprimés, CBF corrigé `SOREA` -> `YISOREGA MULTI-SERVICES`, MAERAH 4 lots et seuils 5 % qui écrasaient `budget_lot_min_fcfa` corrigés).
  - `Quotidien N°4541` : `20` dossiers / `44` lots certifiés (`2` doublons supprimés, `LKMS` corrigé sur Faso Boolé lots 6 & 9, CBF corrigé vers `YISOREGA MULTI-SERVICES`, ARCEP évaluations techniques complétées).
  - `Quotidien N°4540` : `29` dossiers / `43` lots certifiés (`22` doublons/fiches parasites supprimés, `B.C.S SARL`, `ENTREPRISE NIINAANGO SARL`, Bankui `018/019` corrigés, seuils écrasant `budget_lot_min_fcfa` corrigés).
  - `Quotidien N°4539` : `23` dossiers / `55` lots certifiés (`MEMC N°2025-004` ajouté, montants aberrants 74–131 Md -> 1,2–2,6 Md et attributaires lots 6 & 8 corrigés sur `MEMC N°2025-005`, contaminations `LKMS`/`B.C.S SARL`/`AMGT` nettoyées).
  - `Quotidien N°4538` : `18` dossiers / `56` lots certifiés (`10` lots parasites supprimés, Justice lots 1 & 3 / AGAC / PIGO Plus complétés).
  - Purge de `36` lignes orphelines dans `resultats_soumissionnaires`.
- **Synchronisation Supabase :** `4539` déjà synchronisé (`352` lignes) ; sync lancée sur `4538`, `4540`, `4541`, `4542`, `4543`.

## 2026-12-09 18:15 — Ré-extraction cognitive complète `Quotidien N°4534`–`N°4537`
- **Action :** Audit et correction cognitive intégrale depuis les `.md` (`resultats_decoupes_md/2026/termine/`) pour `4537`, `4536`, `4535`, `4534` (`audit_statut = VALIDE_CERTIFIE_COGNITIF`).
- **Résultats :**
  - `Quotidien N°4537` (`20` marchés, `46` lots, `137` soumissionnaires) : `8` doublons fusionnés/supprimés, `2` dossiers manquants Koudougou ajoutés (`016_01`, `018_01`), Koudougou `DP 2026-17` complété (`15` -> `20` lots, `G P I SARL`, `GLOBAL EXPERTISE`), contamination `BELAID GROUP` retirée de CAMVET.
  - `Quotidien N°4536` (`4` marchés, `4` lots, `17` soumissionnaires) : `2` doublons fusionnés/supprimés, autorité REPAIR et titres corrigés.
  - `Quotidien N°4535` (`17` marchés, `24` lots, `132` soumissionnaires) : FONAENF (`WIFAMA CAFE RESTAU` + `005_02` ajouté), SOFA (`Groupe Pawandé Services`), SONABHY (`PLATINUM SERVICES SA`) et `ROGREF` corrigés.
  - `Quotidien N°4534` (`23` marchés, `31` lots, `212` soumissionnaires) : `3` faux infructueux corrigés sur CHR Dori (`MEDICA FASO` `94,87M`, `ECWM` `72M` & `40M`), contaminations croisées corrigées (`ESPF` à Pouni, `E-D-F` à Bani, `ECWM` & `E.C.A.P.E` au Sahel, `MARION MADINA DISTRIBUTION SARL` au CHUR-OHG).
- **Synchronisation Supabase REST :** lancée sur `4534`, `4535`, `4536`, `4537`.

## 2026-12-09 18:18 — Ré-extraction cognitive complète `Quotidien N°4531`–`N°4533`
- **Action :** Lecture cognitive intégrale des `.md` pour `4533` (`39` `.md`), `4532` (`77` `.md`) et `4531` (`29` `.md`) dans `marches_publics_burkina.db` (`audit_statut = VALIDE_CERTIFIE_COGNITIF` à `100 %`).
- **Résultats :**
  - `Quotidien N°4533` : `20` marchés (`14` liés à `annonces_avis`), `34` lots (`20` attribués avec montants, `1` infructueux, `13` éval. tech/AMI), déploiement multi-lots FOCUS SAHEL (`12` lots), ONEA (`8` lots) et scission CARFO.
  - `Quotidien N°4532` : `31` marchés (`24` liés à `annonces_avis`), `59` lots (`38` attribués avec montants, `7` infructueux MEF `2026-057`, `14` AMI/BDD), renommage autorité `MESFPT`, scissions Oubri/Yaadga, suppression communiqué ENEF & doublon Mogodin.
  - `Quotidien N°4531` : `19` marchés (`15` liés à `annonces_avis`), `28` lots (`17` attribués, `5` infructueux, `6` AMI/tech), renommage `MEBAPLN`, suppression « AU LIEU DE » Rouko / fragment vide / rectificatif, ajout dossiers manquants MJ & Ouagadougou.
- **Synchronisation Supabase REST :** lancée sur `4531`, `4532`, `4533`.

## 2026-12-09 18:22 — Ré-extraction cognitive complète `Quotidien N°4524`–`N°4529` (clôture audit Nov–Déc)
- **Action :** Lecture cognitive intégrale des `315` fichiers `.md` (`79`, `61`, `67`, `58`, `50`) dans `resultats_decoupes_md/2026/termine/` pour `4529`, `4528`, `4526`, `4525` et `4524` (`audit_statut = VALIDE_CERTIFIE_COGNITIF` à `100 %`).
- **Résultats vérifiés :** `153` marchés (`134/153` liés à `annonces_avis`), `257` lots (`226` attribués avec montant complet, `11` infructueux, `20` AMI / évaluations techniques / concours / BDD sans montant financier), `0` titre générique, `0` `numero_lot` non-entier, `0` orphelin :
  - `Quotidien N°4529` : `30` marchés, `60` lots (`55` attribués, `4` infructueux, `1` AMI).
  - `Quotidien N°4528` : `31` marchés, `45` lots (`31` attribués, `2` infructueux, `12` AMI / éval. tech.).
  - `Quotidien N°4526` : `41` marchés, `65` lots (`62` attribués, `1` infructueux, `2` AMI).
  - `Quotidien N°4525` : `25` marchés, `44` lots (`39` attribués, `1` infructueux, `4` AMI / concours).
  - `Quotidien N°4524` : `26` marchés, `43` lots (`39` attribués, `3` infructueux, `1` AMI BDD).
- **Synchronisation Supabase REST :** lancée sur `4524`, `4525`, `4526`, `4528`, `4529`.

## 2026-12-09 19:28 — Formatage en 3 messages espacés de `messages_50_entreprises.md`
- **Demande :** Inspecter la conversation WhatsApp Web avec `+226 76 79 28 13` et reformater tous les messages de prospection au même format espacé pour validation avant envoi automatique.
- **Constats sur `+226 76 79 28 13` :** l'accroche réelle envoyée est découpée en 3 messages distincts (`Bonjour Mr ...`, `Je m'appelle Ayedji Jaciel, promoteur de VeilleBF.`, puis le bloc de 3 phrases séparées par des sauts de ligne simples). Le contact a répondu positivement et reçu le lien `https://veillebf.site/`.
- **Modification :** `messages_50_entreprises.md` réécrit pour les 37 contacts vérifiés avec le découpage exact en 3 messages (`Message 1`, `Message 2`, `Message 3`), liens individuels `[M1]`, `[M2]`, `[M3]`, et marquage du n°6 (`+226 76 79 28 13`) comme déjà contacté/en cours. Aucun message envoyé.

## 2026-12-09 19:40 — Retouche `messages_50_entreprises.md` (exclusion des 8 déjà contactés & suppression répétitions)
- **Demande :** Ignorer les contacts déjà démarchés sur WhatsApp Web et supprimer le nom d'entreprise dans le corps du message lorsqu'il répète le nom de la personne.
- **Constats sur WhatsApp Web (lecture seule) :** `8/37` contacts ont déjà reçu l'accroche (`70 84 44 26`, `78 80 17 24`, `78 82 33 83`, `78 22 76 43`, `61 30 00 17`, `76 79 28 13`, `70 30 84 83`, `71 58 25 26`).
- **Modifications :** `messages_50_entreprises.md` mis à jour avec **29 contacts prêts à envoyer** (exclusion des 8 déjà contactés déplacés en section « Ignorés ») et omission automatique du nom d'entreprise dans `Message 3` lorsqu'il répète le nom du dirigeant (`#12` Tapsoba, `#13` Ouattara, `#14` Kaboré, `#15` Wendé Ouédraogo, `#21` Ouédraogo Korotimi, `#22` Traoré Mohamed, `#24` Garage Ouédraogo Sibiri, `#25` Yaméogo Ferdinand, `#29` Tiendrébéogo Odile, `#33` Simporé Aboubacar, `#35` E.L.D.G.F).

## 2026-12-09 19:56 — Envoi WhatsApp Web interrompu par déconnexion (Contacts #9 & #10 envoyés)
- **Statut :** Envoi arrêté immédiatement après déconnexion de la session WhatsApp Web (écran QR code affiché pendant la pause après le 2e contact).
- **Envoyés confirmés :** `#9 721 Neder` (`+226 67 25 61 18`, 19:49–19:50) et `#10 E.A.K.F` (`+226 64 13 11 11`, 19:52–19:53).
- **Mise à jour :** `#9` et `#10` déplacés dans la section des contacts déjà envoyés de `messages_50_entreprises.md` (`27` contacts restants `#11` à `#37`).

## 2026-12-09 20:06 — Bloc 1 WhatsApp Web terminé (`#11`, `#12`, `#13` envoyés — 5/5 du Bloc 1)
- **Envoyés confirmés (via Nouvelle discussion, 1 min d'écart) :**
  - `#11 Motus Building and Trade Services` (`+226 70 73 96 81`, 19:58–19:59)
  - `#12 Tapsoba Jean-Baptiste` (`+226 71 27 00 66`, 20:01–20:02)
  - `#13 Ouattara Juliette` (`+226 68 63 28 28`, 20:04–20:05)
- **Mise à jour :** `#11` à `#13` archivés dans `messages_50_entreprises.md` (`24` contacts restants `#14` à `#37`). Pause de 5 minutes programmée avant le Bloc 2 (`#14` à `#18`).

## 2026-12-09 20:28 — Bloc 2 WhatsApp Web terminé (`#14` à `#18` envoyés — 5/5)
- **Envoyés confirmés (via Nouvelle discussion, 1 min d'écart) :**
  - `#14 Kaboré Adama` (`+226 70 23 71 84`, 20:12–20:13)
  - `#15 Wendé Ouédraogo` (`+226 70 24 84 52`, 20:15–20:16)
  - `#16 AGIA` (`+226 75 15 18 91`, 20:18–20:19)
  - `#17 Ouédraogo WKNT` (`+226 75 02 19 80`, 20:21–20:23)
  - `#18 MEEBO` (`+226 57 98 48 76`, 20:25–20:26)
- **Mise à jour :** `#14` à `#18` archivés dans `messages_50_entreprises.md` (`19` contacts restants `#19` à `#37`). Pause de 5 minutes programmée avant le Bloc 3 (`#19` à `#23`).

## 2026-12-09 21:00 — Audit complet #20–#37 face aux MD sources & relance Bloc 3 (#20–#24)
- **Vérification :** Contrôle croisé des 18 contacts restants (`#20`–`#37`) directement dans `resultats_decoupes_md/` et `marches_publics_burkina.db`.
- **Corrections dans `messages_50_entreprises.md` :**
  - `#19` (`+226 76 11 06 79`, EKIS / Ismaela Kaboré) archivé dans les contacts déjà contactés (`18` contacts restants `#20` à `#37`).
  - `#21` (`+226 70 27 20 95`) corrigé : `Korotimi Ouédraogo` -> `Korotoumou Ouédraogo` (E.K.O).
  - `#28` (`+226 71 64 47 78`) corrigé : `Africaine de Travaux` -> `Mécanique et Équipement Ouédraogo`.
- **Reprise WhatsApp Web :** lancement du Bloc 3 (`#20` à `#24`, espacement 1 minute par contact via Nouvelle discussion).

## 2026-12-09 21:10 — Bloc 3 WhatsApp Web terminé (`#20`–`#24`)
- **Bilan exact :**
  - `#20 Intelect Burkina` (`+226 70 45 91 23`) : déjà envoyé à 20:37–20:39 (détecté et ignoré sans doublon).
  - `#21 Entreprise Ouédraogo Korotoumou (E.K.O)` (`+226 70 27 20 95`) : envoyé à 21:00–21:01.
  - `#22 Traoré Mohamed` (`+226 71 03 61 52`) : envoyé à 21:03.
  - `#23 Entreprise Tatrima` (`+226 60 37 37 13`) : envoyé à 21:05–21:06.
  - `#24 Garage Ouédraogo Sibiri et Frères` (`+226 78 63 57 23`) : envoyé à 21:07–21:08.
- **Mise à jour :** `#20` à `#24` archivés dans `messages_50_entreprises.md` (`13` contacts restants `#25` à `#37`). Pause anti-ban de 5 minutes lancée avant Bloc 4 (`#25` à `#29`).

## 2026-12-09 21:28 — Bloc 4 WhatsApp Web terminé (`#25`–`#29`)
- **Bilan exact :**
  - `#25 Yaméogo Ferdinand` (`+226 63 75 14 80`) : déjà envoyé à 21:14–21:15 (détecté et ignoré sans doublon).
  - `#26 Marketing Center SARL` (`+226 70 25 02 70`) : envoyé à 21:19–21:20.
  - `#27 Bureautique 226 Tech` (`+226 67 67 67 36`) : envoyé à 21:21–21:22.
  - `#28 Mécanique et Équipement Ouédraogo` (`+226 71 64 47 78`) : envoyé à 21:23–21:24.
  - `#29 Tiendrébéogo Odile` (`+226 66 48 46 13`) : envoyé à 21:26.
- **Mise à jour :** `#25` à `#29` archivés dans `messages_50_entreprises.md` (`8` contacts restants `#30` à `#37`). Pause anti-ban de 5 minutes lancée avant Bloc 5 (`#30` à `#34`).

## 2026-12-09 21:37 UTC — Création des règles séparées pour la prospection WhatsApp
- **Demande :** Créer des règles séparées pour qu'un autre agent puisse continuer l'envoi des messages WhatsApp, ainsi qu'un prompt prêt à l'emploi.
- **Actions effectuées :**
  - Création du fichier `.agent/rules/whatsapp_prospection.md` regroupant les règles anti-ban (recherche interne WhatsApp Web, 3 messages espacés, 1 min entre contacts, 5 min tous les 5 contacts), la vérification stricte des contacts/doublons et le suivi des fichiers (`messages_50_entreprises.md` puis `messages_100_entreprises_lot2.md`).

## 2026-12-10 09:59 — Vérification pré-envoi & test technique WhatsApp Web (aucune prospection envoyée)

- **Test technique** : message de test envoyé à **+226 02 15 00 34** (votre propre numéro, via conversation « Envoyez-vous un message » ouverte par la recherche interne) à `09:59`, statut **Lu**. La chaîne fonctionne : session reconnectée, recherche interne opérationnelle, envoi et accusé OK.
- **Test du message réel du `.md`** (à la demande de l'utilisateur, le numéro étant présenté comme sa propre entreprise) : les 3 messages de `messages_50_entreprises.md` (`#31`) ont été envoyés à `+226 66 96 99 93` entre 10:07 et 10:09. **Anomalies constatées** :
  - Le `Message 2` (« Je m'appelle Ayedji Jaciel, promoteur de VeilleBF. ») n'a **pas** été envoyé au premier passage (perte silencieuse pendant la séquence automatisée) et a dû être renvoyé à 10:09 : l'ordre de lecture final est donc `M1 → M3 → M2`.
  - Le message de test de 10:05 n'apparaît plus sous sa forme initiale : l'historique affiche une bulle « Bonjour » marquée « Modifié à 10:05 ». Origine non déterminée (action externe depuis le téléphone possible) ; **aucune suppression** détectée côté application.
  - Conclusion technique : la séquence automatisée `fill` + `Entrée` n'est **pas fiable** (un message sur trois perdu). À proscrire pour un envoi en série.

## 2026-12-10 10:18 — Envoi de `#32` (SMO Emerald) avec vérification par message

### Contexte
- L'utilisateur précise que les entreprises du fichier sont **des interlocuteurs qu'il a déjà appelés et qui lui ont demandé un message WhatsApp** (opt-in par téléphone) — ce n'est pas du démarchage à froid.
- Vérification d'identité préalable dans `entreprises_secteurs.csv` (L101) : `SMO EMERALD COMMERCE ET TRADING SORE MOHAMADI`, `MOHAMADI, SORE`, `70042335`, WhatsApp `oui` → cohérent avec `messages_50_entreprises.md`.
- Anomalie mineure signalée : le numéro `70042335` est associé à `MFD SARL` en parallèle dans `exports/contacts_whatsapp.csv` (même ligne de données, source dupliquée) — à reconsidérer si le numéro est réellement réattribué.

### Envoi (`+226 70 04 23 35`, via « Nouvelle discussion »)
- Numéro introuvable en discussion préalable (section « Ne sont pas dans vos contacts ») → pas de doublon.
- En-tête vérifié (`+226 70 04 23 35`) avant saisie.
- **3/3 messages envoyés à 10:18, dans l'ordre, chacun validé individuellement** (comptage des bulles + correspondance du texte avant de passer au suivant), tous **« Distribué »** :
  1. `Bonjour Mr Mohamadi Soré.`
  2. `Je m'appelle Ayedji Jaciel, promoteur de VeilleBF.`
  3. `Nous avons identifié votre entreprise SMO Emerald Commerce et Trading…`
- **Méthode retenue** : après chaque saisie, contrôle que l'éditeur contient exactement le texte, puis vérification que le nombre de bulles a augmenté de 1 et que le dernier message correspond au marqueur. Cela a corrigé la perte silencieuse observée sur `#31`.

### Mise à jour de `messages_50_entreprises.md`
- `#31` et `#32` marqués ✅ ENVOYÉ, archivés dans la section des contacts déjà démarchés (avec horaires et réserves), titre et statut passés à **`5` contacts restants (`#33` à `#37`)**, total **`32` contacts démarchés**.

## 2026-12-10 10:38 — Bloc final `messages_50_entreprises.md` terminé (`#33` à `#37`)

### Contexte
- Poursuite sur les 5 contacts restants du fichier, après précision de l'utilisateur que les entreprises listées **l'ont déjà appelé et lui ont demandé de recevoir un message WhatsApp** (opt-in par téléphone).

### Vérifications d'identité avant envoi (source `entreprises_secteurs.csv`)
| # | Entreprise (source) | Personne (source) | Numéro | `.md` cohérent |
|---|---|---|---|---|
| 33 | SIMPORE Aboubacar | Aboubacar SIMPORE | `55053343` | ✅ |
| 34 | SOLEN MULTI SERVICES (repr. OUEDRAOGO SOLEN) | SOLEN OUEDRAOGO | `70027195 / 54128685` | ✅ (salutation générique « Madame, Monsieur ») |
| 35 | Entreprise LANKOANDE Diakiro Gérard et Frères (E.L.D.G.F) | Diakiro LANKOANDE | `76591487` | ✅ |
| 36 | ECLA IR MEDIAS SAWADOGO Daouda | Daouda SAWADOGO | `70041248` | ✅ |
| 37 | ENTR EPRISE SAÏD MONDE SERVICE ZONGO Seidou | Seidou ZONGO | `69581183` | ✅ |

### Envois (via « Nouvelle discussion », espacement ≥ 1 min entre contacts)
| # | Heure | Messages | Statut |
|---|---|---|---|
| 33 | 10:30 | 3/3 | Distribué |
| 34 | 10:32 | 3/3 | Distribué |
| 35 | 10:34 | 3/3 | Distribué (discussion à messages éphémères) |
| 36 | 10:36 | 3/3 | Distribué |
| 37 | 10:38 | 3/3 | **Envoyé** (appareil du destinataire non connecté au moment du contrôle) |

- **Méthode** : pour chaque contact → ouverture par recherche du numéro brut, vérification de l'absence de discussion préalable (aucun doublon), vérification de l'en-tête **et** du libellé de l'éditeur, puis envoi des 3 messages **l'un après l'autre avec contrôle individuel** (texte exact dans l'éditeur → Entrée → nombre de bulles +1 → texte correspondant). **15/15 messages envoyés sans perte ni inversion, 0 réessai.**
- **Pause anti-ban** : ~1 min entre chaque contact ; une pause de **5 min** est à prendre avant de démarrer `messages_100_entreprises_lot2.md` (fin de bloc de 5).

### Mise à jour de `messages_50_entreprises.md`
- **Fichier terminé** : titre → « Terminé (37/37, 0 contact restant) », `#33`–`#37` marqués ✅ ENVOYÉ avec horaires, section des contacts déjà démarchés portée à **`37`**, total **`37` contacts démarchés**.

## 2026-12-10 11:02 — Début de `messages_100_entreprises_lot2.md` (bloc 1 : `#1` à `#5`)

### Pause et vérification d'identité
- Pause anti-ban de **5 min** respectée après le bloc `#33`–`#37` (reprise à `10:51`).
- **Les numéros du lot 2 sont absents de `entreprises_secteurs.csv`** : la source vérifiable est `web/app/assets/data_resultats.js` (niveau entreprise). Vérification du bloc 1 :
  | # | Entreprise | Numéro | Source | Verdict |
  |---|---|---|---|---|
  | 1 | KGM MULTI SERVICES | `70227573` | tel `70227573 / 78977744` | ✅ |
  | 2 | TIB | `61141414` | TIB → `72287163` ; `61141414` → **FZSERVICES SARL** | ⚠️ mismatch |
  | 3 | ESPOIR SERVICES | `72596464` | tel `64858586 / 72596464` | ✅ (mais absent de WhatsApp) |
  | 4 | LEADER COMMERCE RAPIDE | `79676024` | tel `79676024` | ✅ (mais absent de WhatsApp) |
  | 5 | FAMILY | `70239674` | tel `70239674` | ✅ |
- Les **noms de contacts** du lot 2 (Blandine Sawadogo, Hyacinthe Konsimbo, etc.) n'ont **aucune source indépendante** dans le dépôt : ils n'existent que dans `messages_100_entreprises_lot2.md`. Non vérifiables — à considérer comme non confirmés.

### Recherche WhatsApp préalable (méthode : 8 chiffres bruts dans « Nouvelle discussion », contrôles positifs `70227573` et `70042335`)
| # | Numéro | Résultat |
|---|---|---|
| 1 | `70227573` | trouvé, aucune discussion préalable |
| 3 | `72596464` | **« Aucun résultat trouvé »** → pas sur WhatsApp |
| 4 | `79676024` | **« Aucun résultat trouvé »** → pas sur WhatsApp |
| 5 | `70239674` | trouvé, aucune discussion préalable |
| 2 | `61141414` | trouvé, mais non envoyé (mismatch d'identité) |

### Incident : triple envoi du `Message 3` sur `#1`
- `M3` (KGM) a été envoyé **3 fois** à `10:52`. **Cause** : le compteur de bulles `document.querySelectorAll('#main [data-testid="msg-container"]').length` inclut les **messages système** (bandeau éphémère, suppressions) ; le compteur est passé de `2` à `5` après le 1er envoi, ce qui a fait échouer le test `+1` et déclencher 2 réessais.
- **Correctif appliqué** : compter uniquement les conteneurs possédant un descendant `.selectable-text` (les messages système n'en ont pas). Re-testé avec succès sur `#5` (1 essai par message).
- **Nettoyage** : les 2 doublons ont été sélectionnés via le menu de sélection de la conversation et supprimés avec **« Supprimer pour tout le monde »** — le destinataire ne verra qu'une seule copie. La conversation affiche désormais `M1 → M2 → M3`.
- **Note technique** : l'affichage `innerText` de WhatsApp Web **supprime aléatoirement des caractères** (« Nous » → « Nou », « discussion » → « di cu ion »). Ce n'est pas une corruption du message : le texte réel lu via `.textContent` est intact. Ne jamais juger le contenu d'un message sur `innerText`.

### Envois du bloc
| # | Heure | Messages | Statut |
|---|---|---|---|
| 1 | 10:52 | 3/3 (+2 doublons supprimés) | Envoyé (messages éphémères 90 j) |
| 5 | 11:01–11:02 | 3/3, 1 essai chacun | Envoyé / délivré |

- **`#34 Solen Multi Services` a répondu à `10:53` : « D'accord je suis intéressée »** — premier retour positif de la campagne. À traiter en priorité (relance commerciale manuelle).
- **Reste du lot 2 : `95` contacts** (`#6` à `#100`), à traiter avec la méthode corrigée (compteur `.selectable-text`, vérification d'identité dans `data_resultats.js`, recherche préalable avec contrôles positifs).

## 2026-12-10 11:15 — Bloc 2 du lot 2 (`#6` à `#10`)

### Vérification d'identité (`data_resultats.js`)
| # | Entreprise | Numéro | Source | Verdict |
|---|---|---|---|---|
| 6 | ECOBAS | `78809109` | tel `70369765 / 78809109` | ✅ |
| 7 | ETS SANA TIDIANE ET FILS | `78357193` | tel `78357193` | ✅ (mais absent de WhatsApp) |
| 8 | S-SMART TECH | `70012149` | tel `70012149` | ✅ |
| 9 | COREAL SARL | `76762425` | **inconnu** ; COREAL → `71161511` | ⚠️ mismatch |
| 10 | SERVICE GENERAL ET TRAVAUX PUBLICS (SGBTP) | `79008278` | tel `79008278` | ✅ |

### Recherche WhatsApp préalable (contrôle positif `70239674`)
| # | Numéro | Résultat |
|---|---|---|
| 6 | `78809109` | trouvé, aucune discussion préalable |
| 7 | `78357193` | **« Aucun résultat »** — testé en `78357193`, `+22678357193`, `78357193` (3×) |
| 8 | `70012149` | trouvé, aucune discussion préalable |
| 9 | `76762425` | non testé (bloqué en amont sur l'identité) |
| 10 | `79008278` | trouvé, aucune discussion préalable |

### Envois (pause de 5 min respectée, reprise à 11:09 ; ≥ 1 min entre contacts)
| # | Heure | Messages | Statut |
|---|---|---|---|
| 6 | 11:11 | 3/3 — 1 essai par message | Envoyé |
| 8 | 11:13 | 3/3 — 1 essai par message | **Distribué** |
| 10 | 11:15 | 3/3 — 1 essai par message | **Distribué** (lu par le destinataire) |

- **Aucun doublon, aucune perte** : le compteur corrigé (`.selectable-text`) a fonctionné à chaque fois — 9 messages envoyés en 9 essais.
- **Bilan cumulé du lot 2 après `#10`** : `5` envoyés / `3` introuvables / `2` bloqués identité / `90` restants.
- **Taux de délivrabilité réel** : sur les 10 contacts examinés, **5 seulement** sont joignables — à extrapoler avant de lancer les 90 suivants (≈ 45 envois attendus).

## 2026-12-10 11:38–11:39 — INCIDENT : `#14` reçoit le Message 3 trois fois + destinataire non conforme

### Ce qui s'est passé
- Envoi de `#14 Leader et Service` (`+226 67 35 44 44`) : `M1` et `M2` envoyés à `11:38` (corrects), puis **`M3` envoyé 3 fois** (`11:38`, `11:39`, `11:39`), tous **lus** par le destinataire.
- **Cause** : le correctif précédent ne comptait que les bulles avec `.selectable-text`, mais **toutes** les bulles en ont — y compris les messages **entrants**. Ce contact a un **répondeur automatique** qui a répondu pendant ma vérification : le compteur est passé de `3` à `7` au lieu de `4`, le test `+1` a échoué, et les 2 réessais ont renvoyé `M3`.
- **Correctif à appliquer** : ne compter que les messages **sortants**, identifiables par la présence de `Vous :` dans les `aria-label` du conteneur (les entrants portent le numéro du correspondant : `+226 … :`).

### Deuxième problème : le numéro n'appartient pas à « Leader et Service »
- Les deux réponses **entrantes** sont des **auto-réponses** :
  1. `Bonjour VeilleBF, merci pour votre message ! Vous êtes bien chez Le Bazar de Kami, nous sommes là pour vous. Comment pouvons-nous vous aider aujourd'hui ?`
  2. `Enchanté M. Ayedji Jaciel, et merci de vous présenter. C'est un plaisir de vous accueillir chez Le Bazar de Kami. Dites-nous, comment pouvons-nous vous aider aujourd'hui ?`
- Le message « Nous avons identifié votre entreprise **Leader et Service** » a donc été lu par un robot appartenant à **Le Bazar de Kami**.
- La source data confirmait pourtant `67 35 44 44` dans l'adresse de `LEADER ET SERVICE` et sur la fiche personne `SANFO Samiratou`. Soit le numéro a changé de main, soit il est partagé. **Les champs `adresse` de `data_resultats.js` sont donc moins fiables que le champ `tel`.**

### Nettoyage impossible
- WhatsApp ne propose ici que **« Supprimer pour moi »** (les messages sont déjà **lus**) — l'option « Supprimer pour tout le monde », disponible sur `#1` (messages non lus), n'apparaît pas. Les 3 copies restent chez le destinataire ; seul le fil local peut être nettoyé. **Aucune suppression effectuée** (l'utilisateur doit trancher).

### État du bloc `#11` → `#15`
| # | Entreprise | Numéro | Résultat |
|---|---|---|---|
| 11 | Gafourey Trading International | `66341366` | ✅ 11:37 — 3/3, « Distribué », 1 essai |
| 12 | Madouba Service | `71327487` | ❌ absent de WhatsApp (2 formats) |
| 13 | Polen Service SARL | `70466045` | ✅ 11:39 — 3/3, « Distribué », 1 essai |
| 14 | Leader et Service | `67354444` | ⚠️ **incident** (M3 ×3 + Le Bazar de Kami) |
| 15 | Capelec SARL | `57732020` | ❌ absent de WhatsApp (2 formats) |

## 2026-12-10 12:05–12:40 — Audit anti-doublon + bloc `#16` à `#27`

### Audit des 8 conversations ouvertes dans la journée
- **Méthode** : détection du sens par la classe d'ancêtre `x1cy8zhl` (présente sur les messages **entrants** uniquement), validée sur ~30 messages en comparaison avec les `aria-label` (`+226 … :` = entrant, `Vous :` = sortant). La détection précédente par `Vous :` était non fiable (le `M2` n'affiche pas toujours ce label) et les comptages bizarres observés (« M2 manquant », « 6 sortants ») étaient des **artefacts**, pas des doublons.
- **Résultat : aucun doublon nulle part**, sauf l'incident connu `#14` (M3 ×3, déjà documenté).
  | # | État constaté |
  |---|---|
  | 1, 5, 6, 8, 13 | 3/3 sortants, 0 doublon |
  | 10 SGBTP | 3/3 + **conversation humaine en cours** (le destinataire pose des questions, des réponses manuelles ont été envoyées hors script) |
  | 11 Gafourey | 3/3 + question du destinataire (« Ce logiciels consiste a quoi ? ») et 2 réponses manuelles |
  | 14 | M1, M2, 2 auto-réponses entrantes, **M3 ×3** (les 3 « Lu », irrécupérables) |

### Correctif définitif du compteur (v3)
- Compter uniquement les bulles **sortantes** : `.selectable-text` présent **et** aucun ancêtre portant la classe `x1cy8zhl`. Les messages système (bandeau éphémère, suppressions) n'ont pas de `.selectable-text` ; les messages entrants portent `x1cy8zhl`. Le test est ainsi insensible aux réponses du destinataire et aux messages système.
- **Bilan : 21 messages envoyés en 21 essais sur ce bloc** (7 contacts × 3), 0 doublon, 0 perte, 0 inversion.

### Vérification d'identité (champ `tel` uniquement — règle post-`#14`)
| # | Entreprise (fichier) | Numéro | Source `tel` | Verdict |
|---|---|---|---|---|
| 16 | MEDICAP EQUIPEMENTS | `74480017` | `74480017 / 25383736` | ✅ |
| 17 | BURKINA MATERIELS INFORMATIQUES ET SERVICES SARL | `70737381` | `70737381` → « MAINTENANCE SARL BMIS », **même IFU `00216070N` + même RCCM** → même personne morale | ✅ |
| 18 | ESOFT BURKINA | `70203066` | `70203066` | ✅ |
| 19 | SUPREME KLEEN MULTI SERVICES | `78645810` | `78645810 / 71058836` | ✅ source, ❌ absent de WhatsApp |
| 20 | ELDECOR | `70157972` | ELDECOR → `76052963 / 60790474` | ⛔ mismatch |
| 21 | ENTREPRISE ZIWENDPANGA SARL | `76594994` | ZIWENDPANGA → `70243712 / 78038592` ; `76594994` → **ZI.P/SARL YAMEOGO Ousseni** | ⛔ mismatch |
| 22 | PRODIST SERVICES | `79850830` | `79850830` | ✅ |
| 23 | CONTACT Z INFO | `62646464` | `62646464` | ✅ |
| 24 | ULYSSE SERVICES | `60070668` | `60070668 / 56371514` | ✅ |
| 25 | CO.G.B | `70256714` | **double attribution** : CO.G.B (`27772565 / 70256714`) **et** COROUBAT (`67822222 / 70256714`) | ⛔ conflit |
| 26 | YINESOE BULDING SARL NIGNAN Beli Emile | `63170709` | `63170709` (entreprise + personne) | ✅ |
| 27 | WENDZIRI SERVICES SARL | `76167532` | WENDZIRI → `70102395 / 65877531` | ⛔ mismatch |

### Envois (règles respectées : ≥1 min entre contacts, pause 5 min après 5 contacts)
| # | Heure | Messages | Statut |
|---|---|---|---|
| 16 | 12:21 | 3/3 — 1 essai | Distribué |
| 17 | 12:23 | 3/3 — 1 essai | Lu |
| 18 | 12:25 | 3/3 — 1 essai | Lu |
| 22 | 12:27 | 3/3 — 1 essai | Lu |
| 23 | 12:30 | 3/3 — 1 essai | Lu |
| — | 12:30–12:35 | **pause 5 min** | — |
| 24 | 12:36 | 3/3 — 1 essai | Lu |
| 26 | 12:40 | 3/3 — 1 essai | Distribué |

- **Recherche WhatsApp préalable** sur tous les candidats (8 chiffres bruts, contrôle positif `79008278` ✅) : `74480017` ✅, `70737381` ✅, `70203066` ✅, `78645810` ❌ (3 formats), `79850830` ✅, `62646464` ✅, `60070668` ✅, `63170709` ✅.
- **Bilan cumulé après `#27`** : `14` envoyés proprement / `1` en erreur (`#14`) / `6` introuvables / `6` bloqués identité / **`73` restants** (`#28` à `#100`).
- **Taux réel** : sur les 27 fiches examinées → **14 envois = 52 %**, cohérent avec l'extrapolation précédente.
- **Consigne utilisateur (12:45)** : continuer par **lots de 7 contacts**, **1 min entre contacts**, **pause de 5 min entre les lots**.

## 2026-12-10 12:52–12:57 — Lot `#28` à `#34` (premier lot au format « 7 fiches / 1 min / 5 min »)

### Vérification d'identité (champ `tel`)
| # | Entreprise (fichier) | Numéro | Source `tel` | Verdict |
|---|---|---|---|---|
| 28 | SELANGOR EVENEMENTIEL | `75061056` | `75061056` | ✅ |
| 29 | PISWADE BYLAINCE | `67048024` | PISWADE → `78619772 / 70161650` ; `67048024` → **COSMED PLUS SARL** | ⛔ mismatch |
| 30 | SOUGR NOOMA MULTI SERVICES | `73535050` | `73535050` | ✅ source, ❌ absent de WhatsApp |
| 31 | GROUPE AXE AFRIQUE | `70233384` | `70233384` | ✅ |
| 32 | HILHAM AUTOMOBILE | `70923223` | `70923223` | ✅ |
| 33 | AFRICA VISION INTERNATIONAL | `78316838` | numéro inconnu **et** entreprise absente de la source | ⛔ invérifiable |
| 34 | CIBLEX TECHNOLOGIE | `70233832` | `70233832 / 78207240` | ✅ source, ❌ absent de WhatsApp |

### Recherche WhatsApp préalable (contrôle positif `79008278` ✅)
- TROUVÉ : `75061056`, `70233384`, `70923223`
- ABSENT (2–3 formats testés) : `73535050` (+`+226`), `70233832` (+`+226`, +`78207240`)

### Envois (1 min entre contacts, pause 5 min prévue après le lot)
| # | Heure | Messages | Statut |
|---|---|---|---|
| 28 | ~12:52 | 3/3 — 1 essai | Lu — **a répondu** : « Bonjour », « Le logiciel sert à quoi » ; réponses manuelles + lien `veillebf.site` envoyées par l'utilisateur |
| 31 | 12:54 | 3/3 — 1 essai | Distribué |
| 32 | 12:56 | 3/3 — 1 essai | Lu |

- **9 messages envoyés en 9 essais**, 0 doublon (compteur v3 sortants).
- **Bilan cumulé après `#34`** : `17` envoyés / `1` en erreur / `8` introuvables / `8` bloqués identité / **`66` restants** (`#35` à `#100`).
- **Taux de joignabilité** : sur 34 fiches → 17 envois = **50 %** stable.
- **Vérification des doublons (`messages_50_entreprises.md`)** :
  - **`#30 Entreprise Générale Sawadogo et Frères` (`+226 70 84 19 11`) : DÉJÀ CONTACTÉ** — la conversation avec le message d'accroche « Nous avons identifié votre entreprise Entreprise Générale Sawadogo et Frères… » est présente, datée « Hier ». Retiré de la liste d'envoi et déplacé dans les exclus.
  - **`#31` à `#37` : jamais contactés** — recherche par numéro dans WhatsApp Web (`66969993`, `70042335`, `55053343`, `70027195`, `76591487`, `70041248`, `69581183`) : aucun résultat dans les 7 cas.
  - Méthode validée par 2 témoins positifs avant conclusion (`70739681` → discussion #11 trouvée, `70841911` → discussion #30 trouvée), le format de recherche retenu étant les **8 chiffres sans indicatif ni espace**.
- **Mise à jour de `messages_50_entreprises.md`** : titre et statut passés de `8` à **`7` contacts restants** (`#31`–`#37`), `30` contacts déjà démarchés au total, `#30` marqué « déjà contacté » et archivé avec date/heure de vérification.
- **Aucun message de prospection envoyé** lors de cette session : seul le message de test vers votre propre numéro a été émis.

## 2026-12-10 14:13 — Audit et correction cognitive des Avis du Quotidien N°4550 (`marches_publics_burkina.db`)
- **Demande :** Audit complet et correction cognitive des 30 avis (`Quotidien_N4550_avis_001` à `030`) selon `.agent/rules/extraction_avis_max.md`, validation via `backend.avis_validator.validate_avis`, dédoublonnage et synchronisation Supabase prod.
- **Modifications effectuées :**
  - Suppression du doublon `Quotidien_N4550_avis_030` (`2026-016/UYAT/P/CAB/PRCP`, identique à `Quotidien_N4550_avis_028`).
  - Extraction cognitive et mise à jour des 29 avis uniques (`date_limite_depot`, `date_limite_depot_iso`, `heure_limite_depot`, `lieu_depot_offres`, `date_heure_ouverture_plis`, `lieu_ouverture_plis`, `delai_execution_jours`, `delai_validite_offres_jours`, `qualifications_ou_agrement`, `signataire_nom_fonction`, `contacts_renseignements`).
  - Correction de `reference_dossier` pour `Quotidien_N4550_avis_015` (`040/2026/ONEA/DG/DM/SMFPc`) et `Quotidien_N4550_avis_011` (`2027-01/INFPE/DG/PRCP`).
  - Harmonisation des budgets en FCFA TTC prioritaire et création/synchronisation de toutes les lignes `detail_lots` correspondantes.
  - Validation réussie des 29 avis via `backend.avis_validator.validate_avis(avis, lots)` et synchronisation du bulletin `4550` vers Supabase prod.

## 2026-12-10 14:15 — Audit et correction cognitive Résultats Quotidien N°4550
- **Demande** : Audit cognitif complet des résultats (`resultats_marches`, `resultats_lots`, `resultats_soumissionnaires`) du Quotidien N°4550 à partir des fichiers `.md` dans `resultats_decoupes_md/2026/termine/N4550_RES_*`, marquage `VALIDE_CERTIFIE_COGNITIF` et synchronisation Supabase.
- **Actions** :
  - Lecture cognitive des 44 fichiers `N4550_RES_u001` à `u012`.
  - Remplacement des 5 marchés / 6 lots incomplets initiaux dans `marches_publics_burkina.db` par 18 marchés, 30 lots et 153 soumissionnaires complets et certifiés (`audit_statut = 'VALIDE_CERTIFIE_COGNITIF'`).
  - Synchronisation vers Supabase prod via `python sync_bulletin_to_supabase.py --bulletin 4550` : 306 lignes synchronisées avec succès (19 `resultats_marches`, 31 `resultats_lots`, 159 `resultats_soumissionnaires`).

## 2026-12-10 14:41 UTC — Mise à jour export front-end après audit cognitif N°4550
- **Demande :** Corriger l'affichage « Au dossier » / « Ctn: 500 000 FCFA » sur la carte liste de `Quotidien_N4550_avis_004` (ANPTIC) alors que la fiche affichait `100 M FCFA TTC`.
- **Cause :** `export_db_to_front.py` avait été exécuté avant l'audit cognitif du bulletin 4550.
- **Action :** Relance de `python export_db_to_front.py` (`data.js` et `data.json` régénérés avec 9 336 marchés et 9 044 lots).

## 2026-12-10 15:45 UTC — Pipeline 100 % automatique (API LLM + GitHub Actions + R2 + Supabase + Front)
- **Demande :** Préparer le pipeline complet pour intégrer une API LLM compatible OpenAI pour l'extraction cognitive automatique, exécution cron GitHub Actions, stockage R2, sync Supabase et publication front automatique (`export_db_to_front` → git push + upload R2).
- **Modifications effectuées :**
  - Création de `llm_client.py` (client OpenAI-compatible avec `EXTRACT_LLM_API_KEY`, `EXTRACT_LLM_BASE_URL`, `EXTRACT_LLM_MODEL`, fallback sur `CRITERES_LLM_*`, `response_format` JSON avec repli 400, retries exponentiels, compteur de tokens).
  - Création de `llm_extract_bulletin.py` (extraction cognitive avis + `detail_lots` + routage faux avis → `communiques` + `validate_avis()`, résultats + soumissionnaires avec `numero_lot` entier strict, communiqués, rapport JSON dans `logs/llm_extract_<num>.json`).
  - Mise à jour de `recuperer_nouveaux_pdf_quotidien.py` : étape `4c/5` d'extraction LLM non bloquante, alerte admin dans `notifications` en cas d'anomalies, `publier_front()` vers R2 (`front/data.js`, `front/data.json`, `front/data_resultats.js`), et flag `--reprocess <num>`.
  - Mise à jour de `.github/workflows/veille-horaire.yml` (`permissions: contents: write`, cron 30 min en semaine / 3h week-end, secrets LLM + Supabase REST, `workflow_dispatch` avec input `reprocess`, commit + push git auto du front, `ci_state.py push`).
  - Mise à jour de `.env.example` et création de `docs/PIPELINE_AUTOMATIQUE.md` et `tests/test_llm_extract.py`.

## 2026-12-10 17:21 UTC — Prospection WhatsApp Lot 2 (#35–#37)
- **Demande :** Vérifier les envois WhatsApp et continuer la prospection.
- **Résultat :**
  - `#35 EZANET` (`+226 68 27 27 98`) : Introuvable sur WhatsApp.
  - `#36 Cogepres International SARL` (`+226 70 41 30 88`) : Envoyé (3/3).
  - `#37 Eparts Distribution` (`+226 64 75 18 18`) : Envoyé (3/3).
  - `#38 ENAF` et `#39 Baraka Negoce` en attente suite à déconnexion QR de WhatsApp Web.

## 2026-12-11 01:05 UTC — Topbar fixe, sécurisation tiroir Résultats, et suppression définitive du regex dans le pipeline
- **Demande :** Corriger la barre supérieure (topbar) qui défilait avec la page, sécuriser l'ouverture du tiroir Résultats, vérifier les données AMGT / `2026-12-10` et supprimer l'extraction regex du pipeline automatique.
- **Modifications effectuées :**
  - `web/app/assets/app-shell.css` : `.topbar` passée en `position:sticky;top:0;z-index:60`.
  - `web/app/resultats.html` : appel à `window.renderThresholdBox(...)` protégé par `try/catch` pour éviter tout blocage avant `overlay.classList.add('open')`.
  - `recuperer_nouveaux_pdf_quotidien.py` : suppression de l'appel à `enrich_avis_from_md.py` (extraction regex) ; l'extraction métier passe exclusivement par `llm_extract_bulletin.py` (étape 4c).

## 2026-12-11 01:10 UTC — Purge des 5 fantômes regex N°4550 en production (Supabase)
- **Demande :** Comprendre et supprimer les titres regex vus sur `2026-12-10` (« pour la mise en œuvre... », « Pour n’avoir pas fourni la carte grise... »).
- **Cause :** Ces 5 lignes `NON_AUDITE` créées par le premier passage regex de `ingest_bulletin.py` avaient été poussées vers Supabase prod à 14h05 avant d'être remplacées localement par les 18 lignes cognitives à 14h14 (`sync_bulletin_to_supabase.py` faisant uniquement un `UPSERT` REST sans `DELETE`).
- **Action :** Suppression sur Supabase prod (REST) des 5 IDs fantômes dans `resultats_soumissionnaires`, `resultats_lots` et `resultats_marches`. Vérifié : il reste exactement 18 résultats `VALIDE_CERTIFIE_COGNITIF` pour `Quotidien N°4550`.

## 2026-12-11 01:16 UTC — Patch anti-fantômes dans sync_bulletin_to_supabase.py (mode REST)
- **Demande :** Empêcher que d'anciennes lignes supprimées/remplacées localement (fantômes regex/doublons) restent en production lors de la sync REST.
- **Action :** Ajout de `_purge_stale_rest(...)` dans `sync_bulletin_to_supabase.py` avant l'upsert : compare les IDs du bulletin en prod vs SQLite local et supprime en cascade les IDs absents localement (`resultats_soumissionnaires`, `resultats_lots`, `resultats_marches` ; `detail_lots`, `annonces_avis`).

## 2026-12-11 01:26 UTC — Resynchronisation & purge complète N°4522–N°4550 vers Supabase prod
- **Demande :** Purger les fantômes détectés en production sur les bulletins `4522`–`4550` et resynchroniser avec la base locale propre.
- **Résultat :** `7 305` lignes upsertées sur Supabase prod ; `prod_res=542` = `local_res=542` ; **`ghosts=0`** (tous les fantômes `resultats_marches` et `annonces_avis` purgés en cascade).

## 2026-12-11 22:40 UTC — Séparation des bulletins doubles (10 & 11 déc.) dans le calendrier Dashboard
- **Demande :** Corriger l'affichage sur le dashboard où le PDF du 10 et du 11 décembre étaient fusionnés sur une seule case.
- **Action :** Mise à jour de `scratch/build_bulletins_index.py` pour détecter les parutions doubles (`10 & 11 décembre 2026`) et générer une entrée calendrier distincte pour chaque jour (`2026-12-10` et `2026-12-11`), libellée `Quotidien N°4550 (10 & 11 déc.)`.

---
### 2026-12-14 13:41 UTC — Vérification nouveau PDF (N°4552) & Simplification création de compte sur l'accueil
- **Demande :** Vérifier s'il y a un nouveau PDF aujourd'hui, et simplifier au maximum le parcours de création de compte sur la page d'accueil pour que n'importe qui comprenne immédiatement comment créer un compte.
- **Actions réalisées :**
  1. Exécution de `python recuperer_nouveaux_pdf_quotidien.py --download-only` : détection et téléchargement du **Quotidien N°4552 – Lundi 14 décembre 2026** (ID `37`, `3.0 Mo`) vers `Quotidien N°4552.pdf`.
  2. Modification de `web/app/accueil.html` :
     - **Hero :** Bouton principal direct **« Créer mon compte gratuitement avec Google »** (`data-google-auth`) + mention explicite *« 1 clic avec votre compte Gmail / Google • Gratuit • Sans mot de passe à créer ni carte bancaire »*, et bouton secondaire *« Comment ça marche ? »*.
     - **Section `#signup-express` :** Guide ultra-clair en 3 étapes concrètes (1. Cliquer sur le bouton Google, 2. Choisir son adresse Gmail, 3. Compte prêt), suppression du formulaire email caché qui prêtait à confusion, réduction de la hauteur de l'image (`h-44 sm:h-52`) pour rendre le gros bouton vert **« Créer mon compte avec Google (1 clic) »** immédiatement visible, et ajout d'un encadré **Astuce** explicite.

---
### 2026-12-14 17:25 UTC — Comparaison extraction Quotidien N°4552 : GitHub Actions vs local
- **Demande :** lancer l'extraction sur GitHub Actions ET en local pour comparer et statuer sur la qualité (via API).
- **Actions :** `gh workflow run veille-horaire.yml` (run `49329321378`) + `python recuperer_nouveaux_pdf_quotidien.py --reprocess 4552` en local.
- **Constats :**
  - GitHub : étape 4c/5 ignorée (`no such table: annonces_avis`, base vide en CI) ; 14 anciens bulletins (4537–4550) retraités inutilement.
  - Local : étape 4c/5 ignorée (`LLM non configuré`) ; squelette seul : 42 avis, 2 résultats, 2 communiqués ; 0 budget, 0 date limite, 0 critère, 0 lot renseigné. Squelette synchronisé vers Supabase prod (52 lignes).
- **Aucune extraction cognitive effective : qualité non validée.**

---
### 2026-12-15 12:20 UTC — Extraction cognitive locale du Quotidien N°4552 & Correctifs CI
- **Actions :**
  1. **CI GitHub Actions (commit `cdcb15d`) :** `R2_BUCKET` par défaut (`bulletins-pdf`), initialisation du schéma SQLite avant traitement (`init_database()`), fenêtre de traitement limitée aux 3 derniers jours (`VEILLE_FENETRE_JOURS=3`).
  2. **Extraction cognitive locale N°4552 :** Extraction cognitive des 42 avis (`scratch/extract_4552/avis_001.json` à `avis_042.json`) validés via `validate_avis`, injectés dans `marches_publics_burkina.db` (`updated=42`, `lots_inserted=146`) avec le tag `[VALIDE_CERTIFIE_COGNITIF]`.
  3. **Synchronisation :** `sync_bulletin_to_supabase.py 4552` vers Supabase prod + `export_db_to_front.py`.

---
### 2026-12-15 12:27 UTC — Mise à jour des secrets LLM GitHub Actions (`glm-5.3-flash`)
- **Constat :** Le run `49491616421` a échoué sur l'étape `4c/5` avec `HTTP 402 (subscription_quota_exhausted)` sur `kamente.com`.
- **Action :** Mise à jour des secrets `EXTRACT_LLM_API_KEY`, `EXTRACT_LLM_BASE_URL` (`https://www.kamente.com/v1`) et `EXTRACT_LLM_MODEL` (`glm-5.3-flash`) sur `Jacileon/ScrapperBF`.

## 2026-12-15 18:03 — Configuration `deepseek-v4.1-flash`, parsing JSON & hook de suivi
- **Demande** : Configurer `https://www.kamente.com/v1` avec `deepseek-v4.1-flash` et la nouvelle clé API, améliorer la robustesse JSON, ajouter un hook de suivi, et tester sur un PDF.
- **Actions réalisées** :
  - `llm_client.py` : amélioration de `_parse_json_robust` (suppression des virgules finales avant `}`/`]` et `strict=False`).
  - `llm_extract_bulletin.py` : ajout du hook temps réel `_write_extract_hook` (`logs/extract_hook.json`) suivant l'état (`running`, `running_avis_done`, `done`, `error`), les compteurs et les anomalies.
  - Test complet sur `Quotidien N°4552` (`--only avis --force --db scratch/test_api_4552.db`) : **42/42 avis extraits, 0 anomalies** (`375 979` tokens, 12m50s).
  - Mise à jour des secrets GitHub Actions (`EXTRACT_LLM_API_KEY`, `EXTRACT_LLM_BASE_URL`, `EXTRACT_LLM_MODEL`) sur `Jacileon/ScrapperBF`.

## 2026-12-15 21:35 — Extraction cognitive complète du Quotidien N°4553
- **Demande :** Extraction cognitive locale complète du bulletin **Quotidien N°4553** (16 avis dans `annonces_avis` et 5 résultats dans `resultats_marches`) dans `marches_publics_burkina.db` avec validation `validate_avis` et marquage `[VALIDE_CERTIFIE_COGNITIF]`.
- **Actions effectuées :**
  - Lecture des 16 fichiers `.md` d'avis (`telechargements_pdf/03_avis_decoupes/Quotidien N°4553/`) et validation via `backend.avis_validator.validate_avis` : 16/16 avis validés et insérés dans `annonces_avis` + 55 lots dans `detail_lots`.
  - Exclusion du communiqué CHUR Ouahigouya (p. 24) de `Quotidien_N4553_avis_010` et routage vers `communiques` (`Quotidien_N4553_comm_001`).
  - Lecture des 5 résultats (`N4553_RES_u004`, `u005`, `u007`, `u008`, `u011`) et mise à jour complète dans `resultats_marches` (5 lignes) et `resultats_lots` (6 lots) avec `[VALIDE_CERTIFIE_COGNITIF]`.

## 2026-12-15 22:03 — Correctifs `llm_extract_bulletin.py` & Comparatif API vs Local (N°4552 & N°4553)
- **Demande** : Supprimer le dédoublement par référence sur les avis, passer les montants absents à `NULL`, ajouter validation + retry sur `detail_lots`, et comparer API (`deepseek-v4.1-flash`) vs extraction locale sur N°4552 et N°4553.
- **Actions réalisées** :
  - `llm_extract_bulletin.py` : suppression du dédoublement SQL par `reference_dossier`, `null` dans `_AVIS_SCHEMA_HINT` + conversion `0` → `None` pour les montants, validation stricte + 1 retry sur `detail_lots`.
  - **N°4552** : `42/42` avis (`avis_026` conservé), `146/146` lots (`avis_034` et `avis_038` corrigés à 100 %), `6` résultats API vs `2` local, `2/2` communiqués.
  - **N°4553** : `16/16` avis, `50` lots API vs `55` local, `10` résultats API vs `5` local, `0` communiqué API vs `1` routé en local.

## 2026-12-15 23:08 — Correctifs API lots multi-lots & routage communiqués
- **Demande** : Corriger les écarts restants côté API (lots agrégés sur les marchés allotis et routage des communiqués/rectificatifs).
- **Actions réalisées** :
  - `llm_extract_bulletin.py` :
    - Déclenchement du retry ciblé lorsque `nombre_lots > len(lots)` en demandant explicitement de lister chaque lot séparément.
    - Routage vers `communiques` étendu à `bool(data.get("type_communique"))` en plus de `est_communique` et `is_communique(...)`.
  - Vérification syntaxique (`python -m py_compile llm_extract_bulletin.py` -> OK).

## 2026-12-15 23:26 — Push prod N°4552 & N°4553, purge des incomplets & correctif anti-doublons
- **Demande** : Pousser en prod tout ce qui est propre, supprimer les anciens résultats incomplets, et ajouter un correctif pour éviter que cela ne se reproduise.
- **Actions réalisées** :
  - `marches_publics_burkina.db` : suppression des `2` anciens résultats incomplets de N°4552 et `5` de N°4553 ; insertion des `6` résultats complets de N°4552 et `10` de N°4553 ; remplissage de `date_parution_iso` sur N°4550 (`2026-12-10`) et N°4552 (`2026-12-14`).
  - `llm_extract_bulletin.py` : ajout d'une purge automatique des anciens `Quotidien_N_{num}_res_%` dès que `resultats_updated > 0`.
  - `link_avis_resultats.py` (`2798 / 6982` liés), `sync_bulletin_to_supabase.py` (`4552` : 2 fantômes purgés, `203` lignes ; `4553` : 5 fantômes purgés, `98` lignes) et `export_db_to_front.py` (`9 394` marchés, `9 245` lots, `837,0 Md FCFA`).

## 2026-12-15 23:38 — Liaison des 5 résultats restants (4552/4553) & Push GitHub
- **Demande** : Lier les 5 résultats restants de 4552/4553 à leurs avis, resynchroniser en prod, et pousser les correctifs sur `fork/main`.
- **Actions réalisées** :
  - Liaison en base (`RES_N4552_u002/u006/u007` et `RES_N4553_u005/u007`), resynchronisation Supabase (`4552` : 203 lignes, `4553` : 98 lignes) et `export_db_to_front.py`.
  - Commit & push des correctifs (`llm_extract_bulletin.py`, `llm_client.py`, `Recap.md`) vers `fork/main`.

## 2026-12-16 13:47 — Purge faux-positif communiqué N°4554 & garde-fou
- **Demande** : Supprimer le faux-positif `Quotidien_N4554_com_002` et ajouter un correctif pour éviter qu'un fragment d'avis ne soit enregistré comme communiqué.
- **Actions réalisées** :
  - Suppression de `Quotidien_N4554_com_002` dans `marches_publics_burkina.db` et resynchronisation Supabase (`sync_bulletin_to_supabase.py --bulletin 4554`).
  - `llm_extract_bulletin.py` : dans `_extract_communiques_for_bulletin`, suppression automatique si `autorite_emetteur`, `reference_marche_lie` et `signataire` sont tous vides.

## 2026-12-18 13:34 — Correctif `ingest_bulletin.py` (GitHub Actions) & rattrapage N°4555/4556
- **Demande** : Corriger `ModuleNotFoundError: No module named 'scratch'` dans `ingest_bulletin.py` pour GitHub Actions, lier `RES_N4556_u006`/`u015`, et rattraper N°4555.
- **Actions réalisées** :
  - `ingest_bulletin.py` : import optionnel de `scratch.ingest_all_week48_results` (`try/except ImportError`).
  - Liaison de `RES_N4556_u006` → `Quotidien_N4546_avis_003` et `RES_N4556_u015` → `Quotidien_N4510_avis_004`.
  - Push de `ingest_bulletin.py` et `Recap.md` vers `fork/main`.

## 2026-12-18 14:24 — Patch anti faux-liens `link_avis_resultats.py` & nettoyage N°4556
- **Demande** : Corriger les faux liens résultats ↔ avis (`RES_N4556_u001`, `RES_N4556_u019`), vérifier les communiqués N°4555, et patcher `link_avis_resultats.py`.
- **Actions réalisées** :
  - `Quotidien_N4555_com_001` : déjà purgé automatiquement par le garde-fou de `llm_extract_bulletin.py`.
  - Suppression des 2 faux liens (`RES_N4556_u001`, `RES_N4556_u019`) et resynchronisation Supabase de N°4556.
  - `link_avis_resultats.py` : ajout d'un contrôle de similarité sur l'objet (`SequenceMatcher >= 0.40`) lors du rapprochement par référence pour éviter de lier deux marchés d'objets incompatibles partageant une référence.

## 2026-12-23 — 14:04 UTC
- **Demande** : Corriger `ingest_bulletin.py` sur CI (`ModuleNotFoundError: No module named 'scratch'`), vérifier la gestion des bulletins `bis`, et relancer `4557`, `4558`, `4559`.
- **Actions** :
  - `ingest_bulletin.py` : import `scratch.ingest_all_week48_results.parse_dossier_from_chunks` protégé par `try/except ImportError` (`None` en fallback) + garde dans le traitement.
  - Vérifié `recuperer_nouveaux_pdf_quotidien.py` : le pattern `[Nn][°o\s]+(\d{3,4}(?:\s*\(bis\))?)` gère déjà les numéros `(bis)`.
  - Commit `5938a73` poussé sur `fork/main`.

## 2026-12-23 — 14:08 UTC
- **Demande** : Gérer plusieurs PDF pour une même date, y compris les numéros `bis` / `ter` / `quater` (avec ou sans parenthèses).
- **Actions** :
  - [recuperer_nouveaux_pdf_quotidien.py](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/recuperer_nouveaux_pdf_quotidien.py) : `extraire_numero_bulletin` capture désormais `bis`, `ter`, `quater` avec ou sans parenthèses (normalisé en `4539_bis`), et `retraiter_bulletin` conserve ces suffixes au lieu de ne garder que les chiffres.
  - Syntaxe vérifiée via `python -m py_compile recuperer_nouveaux_pdf_quotidien.py`.

## 2026-12-23 — 21:56 UTC
- **Demande** : Récupérer tous les fichiers PDF rattachés à une même parution SECOP (ex: `Quotidien N°4559` et `Quotidien N°4559(bis)`, `4555(bis)`, `4552(bis)`).
- **Actions** :
  - [recuperer_nouveaux_pdf_quotidien.py](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/recuperer_nouveaux_pdf_quotidien.py) : `telecharger_un_bulletin` boucle désormais sur tout le tableau `item["pdfs"]` (`rang: 1, 2, ...`) et extrait le numéro depuis `pdf_info["nom"]` (avec fallback sur `titre` + `_part{rang}`).
  - Syntaxe vérifiée via `python -m py_compile recuperer_nouveaux_pdf_quotidien.py`.

## 2026-12-24 — 11:01 UTC
- **Demande** : Corriger le passage de `_bis` dans `recuperer_nouveaux_pdf_quotidien.py`, ré-ingérer `4552_bis` (89 avis), corriger `date_parution` sur `resultats_marches` (`4557`-`4559`), et lier les 2 résultats `4559` manquants.
- **Actions** :
  - [recuperer_nouveaux_pdf_quotidien.py](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/recuperer_nouveaux_pdf_quotidien.py#L358) : `traiter_nouveau_bulletin` conserve désormais `_bis`/`_ter`/`_quater` dans `num_digits` au lieu de ne garder que les chiffres.
  - Backfill `date_parution` sur `resultats_marches` (`4557`, `4558`, `4559`) et liaison de `RES_N4559_u005` / `RES_N4559_u006`.

## 2026-12-24 — 11:06 UTC
- **Demande** : Patch préventif pour éviter que `date_parution` soit `NULL` sur `resultats_marches` lors des prochaines extractions.
- **Actions** :
  - [llm_extract_bulletin.py](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/llm_extract_bulletin.py#L826-L836) : ajout d'un backfill automatique de `date_parution` sur `resultats_marches` depuis `annonces_avis.date_parution` (ou date du jour) après `_extract_resultats_for_bulletin`.
  - Syntaxe vérifiée via `python -m py_compile llm_extract_bulletin.py`.

## 2026-12-29 — 00:40 UTC
- **Demande** : Corriger définitivement l'erreur REST `409` (`23503`) lors de la synchro Supabase sur GitHub Actions.
- **Actions** :
  - [sync_bulletin_to_supabase.py](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/sync_bulletin_to_supabase.py#L342-L353) : ajout d'un fallback ligne par ligne sur `resultats_marches` en cas d'erreur `409` (`23503`), réessayant la ligne avec `annonce_avis_id=None` si l'avis lié n'existe pas encore en prod, évitant de bloquer tout le lot et les tables dépendantes (`resultats_lots`, `resultats_soumissionnaires`).
  - Syntaxe vérifiée via `python -m py_compile sync_bulletin_to_supabase.py`.

## 2026-12-29 — 00:55 UTC
- **Demande** : Par défaut, si `date_limite_depot` est absente d'un avis, la fixer à **+3 semaines (+21 jours)** depuis `date_parution_iso`.
- **Actions** :
  - Backfill de `636` avis existants dans `marches_publics_burkina.db` (`date_limite_depot` + `date_limite_depot_iso` = `date_parution_iso + 21 jours`).
  - [llm_extract_bulletin.py](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/llm_extract_bulletin.py#L823-L840) : ajout du fallback automatique `+21 jours` après `_extract_avis_for_bulletin`.
  - Syntaxe vérifiée via `python -m py_compile llm_extract_bulletin.py`.

## 2026-12-30 — 14:32 UTC
- **Demande** : Vérifier l'extraction de `N°4563` et `N°4564` et corriger les erreurs qui ont bloqué l'extraction LLM sur CI.
- **Actions** :
  - [llm_extract_bulletin.py](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/llm_extract_bulletin.py) :
    - Import de `date` et `timedelta` depuis `datetime` (corrige `'method_descriptor' object has no attribute 'today'`).
    - Correction de `WHERE bulletin_num = ?` en `WHERE id LIKE ?` sur `annonces_avis` (corrige `no such column: bulletin_num`).
  - Syntaxe vérifiée via `python -m py_compile llm_extract_bulletin.py`.

## 2026-12-30 — 14:43
- **Demande** : Écrire et exécuter une suite complète de 20 tests/simulations unitaires et d'intégration dans `tests/test_pipeline_simulation.py` (hermétiques, sans API LLM réelle, sans prod Supabase, sans modification de `marches_publics_burkina.db`).
- **Actions** :
  - Création de [tests/test_pipeline_simulation.py](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/tests/test_pipeline_simulation.py) couvrant les 20 scénarios obligatoires (`ci_state`, `backend/r2_storage`, `recuperer_nouveaux_pdf_quotidien`, `resultats_md_splitter`, `llm_extract_bulletin`, `sync_bulletin_to_supabase`, `unifier_entreprises_complet`, `sector_classifier`, `backend/main.py` `/robots.txt`).
  - Exécution de `python -m unittest tests/test_pipeline_simulation.py -v` : **19/20 OK**, **1 FAIL** sur `test_20` révélant **2 bugs réels** dans [sector_classifier.py](file:///c:/Users/DANIEL/Documents/Mes%20projets/ScrapperBF/sector_classifier.py) (aucun code applicatif modifié) :
    1. `"Construction d'un château d'eau"` classé `'BTP, Génie Civil & Construction'` au lieu de `'Eau, Forages & Assainissement'` (`normalize_text()` remplace `'` par espace `' '`, mais les regex de `SECTOR_CONFIG` exigent une apostrophe `[\'’]`).
    2. `"Maîtrise d'œuvre bâtiment"` classé `'BTP, Génie Civil & Construction'` au lieu de `'Études, Audit & Conseil'` (`normalize_text()` ne convertit pas la ligature `œ` en `oe`).

## 2026-12-30 — 14:44 UTC
- **Demande** : Blindage complet des failles critiques du pipeline + simulation de 20 scénarios + audit architectural.
- **Actions** :
  - `backend/r2_storage.py` : ajout de `download_file()`, timeouts `10s/30s`, logs d'erreurs non-404.
  - `scripts/ci_state.py` + `.github/workflows/veille-horaire.yml` : retour `-1` sur échec `pull`/`push`, `PRAGMA wal_checkpoint(TRUNCATE)`, refus de `push` si `annonces_avis` vide/absente, `push` conditionné à `steps.ci_pull.outcome == 'success'`, `git pull --rebase --autostash` avant `git push`.
  - `recuperer_nouveaux_pdf_quotidien.py` : validation `%PDF-`, upload R2 différé après succès du traitement, `publier_front(..., force=True)`, propagation des erreurs critiques, support multi-bulletins `--reprocess` + `init_database()`.
  - `resultats_md_splitter.py` : import `datetime`, suppression de `"2025"` codé en dur (`--annee` / année courante).
  - `llm_extract_bulletin.py` : correction bug d'indentation sur la relance de validation (`_apply_and_revalidate`), helper `_to_str()` JSON pour `list`/`dict`, suppression des anciens résultats uniquement après succès LLM, purge `resultats_soumissionnaires` orphelins, backfill `date_parution` + `date_iso`.
  - `sync_bulletin_to_supabase.py` : helper REST résilient (retries/backoff sur `RequestException` et HTTP `429`/`5xx`, limite `PGRST204` dynamique, logs sur `DELETE` de purge).
  - `unifier_entreprises_complet.py` : `_STOP_RE` pré-compilé + `@lru_cache` sur `compact_key`, regex téléphone anti-ReDoS, SQLite `WAL` + `timeout=60` / `busy_timeout=60000`.
  - `sector_classifier.py` : normalisation ligatures (`œ`/`Œ`/`æ`/`Æ`) et apostrophes (`[\s'’]`), correction accent `electronique`.
  - `backend/main.py` : retrait de `STEALTH_ADMIN_SLUG` de `/robots.txt`.
  - `web/app/assets/shell.js` : appel à `window.VBF.logout()` à la déconnexion.
  - `tests/test_pipeline_simulation.py` : suite de 20 simulations exécutée avec succès (**20/20 OK**).

## 2026-12-30 — 14:55 UTC
- **Demande** : Corriger tous les bugs potentiels identifiés dans l'audit du pipeline d'extraction (10 points).
- **Actions** :
  1. **Années codées en dur (prêt pour 2027)** :
     - `agent_extraction_md.py` : `--annee` accepte `all` ou toute année à 4 chiffres ; `all` = `range(2025, date.today().year + 1)`.
     - `extract_and_load_resultats.py` : `file_centralisee_active()` scanne dynamiquement `2025..année courante`.
     - `export_db_to_front.py` : remplacement de `pub_iso[:4] in ("2024", "2025")` par `pub_iso[:4] < str(date.today().year - 1)`.
     - `ingest_bulletin.py` : `--year` utilise `date.today().year` par défaut.
  2. **Identifiants de bulletins (`_bis`, doubles)** :
     - `agent_extracteur_communiques.py` : `--bulletin` passé en `type=str`, ajout de `_normalize_bulletin_key()`, `discover_pdfs()` indexé en `Dict[str, str]` gérant `_bis`/`_ter`/`_quater`/`4560_4561`.
     - `llm_extract_bulletin.py`, `sync_bulletin_to_supabase.py`, `recuperer_nouveaux_pdf_quotidien.py`, `extract_criteres_llm.py` : remplacement des requêtes `LIKE '%num%'` / `ilike.*num*` par des correspondances exactes (`_bulletin_exact_variants()` + bornes sur préfixes d'ID), empêchant toute collision entre `4552` et `4552_bis` ou `45520`.
  3. **Timeouts & journalisation** :
     - `recuperer_nouveaux_pdf_quotidien.py` : timeout sous-processus porté de `600s` à `PIPELINE_STEP_TIMEOUT` (défaut `2400s`), gestion explicite de `subprocess.TimeoutExpired`.
     - Ajout de logs explicites (`logger`/`log`/`print`) sur les blocs `except Exception:` silencieux dans `recuperer_nouveaux_pdf_quotidien.py`, `llm_extract_bulletin.py`, `sync_bulletin_to_supabase.py`, `agent_extracteur_communiques.py`, `agent_structureur_communiques.py`, `extract_and_load_resultats.py`, `export_db_to_front.py`.
  4. **Suivi d'état léger (`pipeline_bulletins`)** :
     - `recuperer_nouveaux_pdf_quotidien.py` : création et mise à jour de la table `pipeline_bulletins(bulletin, stage, avis, resultats, error, attempts, updated_at)` aux étapes `downloaded` / `extracted` / `synced` / `failed`, avec reprise automatique des bulletins non synchronisés (< 3 tentatives).
  5. **Alertes & résumé GitHub Actions** :
     - `.github/workflows/veille-horaire.yml` : ajout de `permissions: issues: write`, étape `Résumé du run` (`if: always()` vers `$GITHUB_STEP_SUMMARY`) et étape `Alerte en cas d'échec` (`if: failure()` créant une issue via `gh issue create`).
  6. **Critères LLM** :
     - `extract_criteres_llm.py` : repli automatique vers `EXTRACT_LLM_API_KEY`, `EXTRACT_LLM_BASE_URL`, `EXTRACT_LLM_MODEL` si `CRITERES_LLM_*` est absent.
  7. **Script d'index hors `scratch/`** :
     - Copie de `scratch/build_bulletins_index.py` vers `scripts/build_bulletins_index.py` (avec années dynamiques et correspondance exacte sur les bulletins), mise à jour des références dans `recuperer_nouveaux_pdf_quotidien.py` et `scripts/patch_and_verify_bulletins.py`.
- **Vérifications** :
  - `python -m py_compile` sur les 12 fichiers Python modifiés : **OK**.
  - `python -m unittest tests/test_pipeline_simulation.py -v` : **20/20 OK (2.368s)**.
  - `python agent_extracteur_communiques.py --help` : **OK** (`--bulletin` chaîne).
  - Test SQLite synthétique (`4552` vs `4552_bis` vs `45520`) : ensembles strictement disjoints (**OK**).
  - Comptages réels vérifiés : `4552` (42 avis, 6 rés., 2 com.), `4560` (12 avis, 9 rés., 0 com.), `4564` (17 avis, 8 rés., 1 com.).
  - Test repli `extract_criteres_llm` sur `EXTRACT_LLM_*` : **OK**.
- **Note** : Push Git / déploiement différé tant que la tâche locale `task-19366` (extraction `N°4564`/`N°4563`) est en cours.

## 2026-12-30 — 15:33 UTC
- **Demande** : Basculer l'extraction LLM vers GLM (`glm-5.3-flash`), vérifier la fiabilité JSON, lancer un auditeur R2 indépendant et appliquer tous les correctifs R2 + blocage des faux succès LLM.
- **Actions** :
  1. **Configuration GLM (`glm-5.3-flash`)** :
     - Clé validée sur `https://www.kamente.com/v1` (HTTP `200`).
     - `.env` local (gitignoré) et les 3 secrets GitHub Actions `EXTRACT_LLM_API_KEY`, `EXTRACT_LLM_BASE_URL`, `EXTRACT_LLM_MODEL` sur `Jacileon/ScrapperBF` mis à jour.
     - Relance en arrière-plan (`task-19624`) de `4563,4564` : `N°4563` a déjà validé 16/16 critères LLM et 16/16 avis (0 anomalie, 0 erreur JSON) ; extraction des 71 chunks résultats en cours.
  2. **Audit R2 indépendant (`c7eabb22-...`)** : a détecté une faille critique de lecture arbitraire via `/bulletins_pdf/{filename:path}` (double `unquote()`, absence de filtre `/` et `.pdf`), le risque d'écrasement sur `pull()` non-404, les sidecars `-wal`/`-shm` non purgés, le manque de `PRAGMA quick_check` et de vérification `wal_checkpoint(TRUNCATE)`, `download_file()` non atomique, `routes_data.py` tronquant les suffixes `_bis`/`_part2`, l'absence d'upload R2 en boucle de reprise `pending`, et l'échec silencieux de `_r2_upload_pdf()`.
  3. **Correctifs R2 & faux succès LLM appliqués** :
     - `backend/r2_storage.py` : `R2_READ_TIMEOUT` (défaut `120s`), ajout de `object_status()` (`exists` / `missing` / `error`), comparaison de taille avant/après `upload_file()`, téléchargement atomique `.tmp` + `expect_pdf=True` dans `download_file()`, docstring corrigée.
     - `scripts/ci_state.py` : `pull()` sans `object_exists()`, téléchargement atomique `.tmp`, tolérance `404`/`NoSuchKey`/`NotFound` uniquement (sinon `-1`), `PRAGMA quick_check`, purge des `-wal`/`-shm` résiduels ; `_checkpoint_and_check_db()` vérifie `busy == 0` et `quick_check == 'ok'` ; backup distant `state/backups/...` avant écrasement dans `push()`.
     - `backend/main.py` : SigV4 `quote(key_name.lstrip("/"), safe="/")`, suppression du double `unquote()`, blocage strict en 404 des chemins contenant `/`, `\`, `..` ou ne finissant pas par `.pdf`, vérification `object_status()` avant redirection R2, `Cache-Control: private, no-store`.
     - `backend/routes_data.py` : regex étendue pour préserver `_bis`/`_ter`/`_quater`/`_partN` dans `resolve_bulletin_pdf_url()` et suppression du double import `r2_configured`.
     - `recuperer_nouveaux_pdf_quotidien.py` : `_r2_upload_pdf()` retourne `bool` et logue en `ERROR` si `flat_ok=False` ; dédup R2 via `object_status()` (ne saute pas sur erreur réseau) ; vérification du retour de `download_file(..., expect_pdf=True)` ; upload R2 en boucle `pending` ; garde-fou anti faux-succès LLM si `0` avis/résultat extrait avec anomalies.
     - `tests/test_pipeline_simulation.py` : `test_05` adapté au téléchargement atomique `.tmp`.
- **Vérifications** :
  - `python -m py_compile` sur les 5 fichiers Python modifiés : **OK**.
  - 6 contrôles ciblés R2 (`object_status`, `download_file expect_pdf`, SigV4 `/`, blocage `state/marches_publics_burkina.db`, `resolve_bulletin_pdf_url` `_bis`/`_part2`, `ci_state.pull` 404 vs 403) : **6/6 OK**.
  - `python -m unittest tests/test_pipeline_simulation.py -v` : **20/20 OK (2.037s)**.
- **Note** : Push Git différé tant que `task-19624` (extraction GLM `4563,4564`) est en cours.

## 2026-12-30 — 21:39 UTC
- **Demande** : Fin de la tâche d'extraction locale GLM `glm-5.3-flash` pour `N°4563` et `N°4564` (`task-19624`) et vérification des comptages.
- **Résultats en base locale & Supabase (REST)** :
  - **`N°4563`** (`pipeline_bulletins: synced`, **265 lignes** synchronisées sur Supabase prod) :
    - `annonces_avis` : `16/16` (`VALIDE_AUTO_LLM`), `detail_lots` : `93`, `resultats_marches` : `9`, `resultats_lots` : `24`, `resultats_soumissionnaires` : `122`, `communiques` : `1/1` (`VALIDE_AUTO_LLM`).
    - `logs/llm_extract_4563.json` : 5 unités résultats en timeout réseau (`N4563_u001`, `u006`, `u010`, `u013`, `u014`), **0 erreur JSON sur les avis** (232 014 tokens).
  - **`N°4564`** (**259 lignes** synchronisées sur Supabase prod) :
    - `annonces_avis` : `17/17` (`VALIDE_AUTO_LLM`), `detail_lots` : `116`, `resultats_marches` : `8`, `resultats_lots` : `35`, `entreprises` : `35`, `resultats_soumissionnaires` : `47`, `communiques` : `1/1` (`VALIDE_AUTO_LLM`).
    - `logs/llm_extract_4564.json` : **0 anomalie** (343 585 tokens).
    - Statut `pipeline_bulletins: failed (ingest_bulletin.py)` uniquement à cause d'un timeout de `2400s` déclenché pendant la mise en veille du PC (`16:11` → `21:27`).
  - Exports front (`scripts/build_bulletins_index.py`, `export_resultats_to_front.py`, `export_db_to_front.py`) : **OK**.
- **Suite** : Prêt pour commit/push des correctifs audit + R2 vers `fork/main` et déploiement Vercel si souhaité (et reprise ciblée éventuelle des 5 unités résultats `N°4563`).

## 2026-12-30 — 22:57 UTC
- **Demande** : Marquer `N°4564` `synced`, relancer les 5 unités résultats en timeout de `N°4563`, synchroniser sur Supabase, pusher les correctifs sur `fork/main` et déployer sur Vercel.
- **Actions** :
  - `pipeline_bulletins` : `N°4564` passé à `synced` (`error=NULL`).
  - Reprise ciblée `N°4563` via GLM (`glm-5.3-flash`, `timeout=180s`) sur `u001`, `u006`, `u010`, `u013`, `u014` : **3/5 récupérées** (`u001`, `u013`, `u014`) ; `u006` et `u010` toujours en échec LLM (102 458 tokens).
  - `link_avis_resultats.py` : `+1` lien par référence (`2856 / 7075` liés).
  - `sync_bulletin_to_supabase.py --bulletin 4563` : **424 lignes** synchronisées (REST) : `16/16` avis, `93/93` lots avis, `12/12` résultats, `33/33` lots rés., `92/92` entreprises, `177/177` soumissionnaires, `1/1` communiqué.
  - Exports front régénérés : `9514` marchés, `10046` lots, `387` bulletins, `7075` résultats, `24609` entreprises.
  - Commit & push des correctifs (audit pipeline + années 2027 + R2 + `scripts/build_bulletins_index.py` + `tests/test_pipeline_simulation.py` + `data*` + `Recap.md`) sur `fork/main` et déploiement Vercel prod.

## 2026-12-31 — 16:23 UTC
- **Demande** : Corriger définitivement les timeouts GitHub Actions (run `52974920156` annulé à 60 min sur `N°4565-4566`) via un agent dédié, puis lancer un second agent créant un hook de vérification de **> 100 scénarios** pour détecter tout bug résiduel.
- **Actions — Agent 1 (`Correcteur Parallélisme & Résilience`)** :
  - `llm_client.py` : défauts passés à `EXTRACT_LLM_TIMEOUT=90` et `EXTRACT_LLM_MAX_RETRIES=2` ; toutes les lectures/écritures de `_STATS` protégées par `threading.Lock()`.
  - `llm_extract_bulletin.py` : parallélisation des appels `llm_client.chat_json(...)` via `ThreadPoolExecutor(max_workers=EXTRACT_LLM_WORKERS)` (défaut `4`) dans `_extract_avis_for_bulletin` et `_extract_resultats_for_bulletin` ; écritures SQLite et `conn.commit()` incrémentaux strictement sur le thread principal après chaque avis et chaque résultat ; skip **par unité** (`RES_N{num}_{ukey}`) pour reprendre sans rien refaire.
  - `.github/workflows/veille-horaire.yml` : `timeout-minutes` porté à `120` et variables `EXTRACT_LLM_WORKERS=4`, `EXTRACT_LLM_TIMEOUT=90`, `EXTRACT_LLM_MAX_RETRIES=2`.
- **Actions — Agent 2 (`Hook Stress-Test 100+ Tentatives`)** :
  - Création de `tests/test_pipeline_stress_100.py` (**147 scénarios hermétiques**) + génération automatique de `logs/stress_test_hook.json` (`status: PASS`, `147/147`, `0` failure, `0` error, `3.13s`).
  - **2 bugs réels trouvés et corrigés** :
    1. `agent_extracteur_communiques.py:174` : regex `202[456]` dans `extraire_date_parution()` qui cassait au `2027-01-01` → corrigé en `20\d{2}`.
    2. `backend/routes_data.py:100-103` : `resolve_bulletin_pdf_url()` ne gérait pas les parenthèses autour des suffixes (`Quotidien N°4552 (bis)`) → corrigé.
- **Vérifications** :
  - `python -m unittest tests/test_pipeline_stress_100.py tests/test_pipeline_simulation.py -v` : **49 tests / 147 scénarios stress — 100 % OK (3.548s)**.
  - Push sur `fork/main` et déclenchement de `veille-horaire.yml` pour traiter `N°4565-4566`.

## 2026-12-31 — 16:45 UTC
- **Demande** : Vérification multi-agents complète (A Retesteur, B Chasseur de bugs, C Auditeur cognitif MD vs BDD & corrélation, D Juge Indépendant, E Forceur Fuzzer 568 cas), application des P0, achèvement extraction `N°4565-4566`, corrélation, push `fork/main` et déploiement Vercel.
- **Résultats agents** :
  - **Agent A (Retesteur)** : `py_compile` 20/20, `unittest` 49/49 (`147/147 PASS`), 0 cycle d'imports, YAML OK.
  - **Agent B (Nouveaux bugs)** : 4 P0 (purge `_purge_stale_rest` sans garde `if not local_ids`, faux `synced` si sync échoue, troncature `bis`/doubles, `bulletin_num` texte vs INTEGER Postgres) + bugs `link_avis_resultats.py`.
  - **Agent C (MD vs BDD & corrélation)** : `N°4563` (Avis 74, Rés. 56, Com. 25, Corr. 38 — `u006`/`u010` absents), `N°4564` (Avis 72 — hallucination date `avis_005`, Rés. 32 — `u007/u010/u011/u012` absents, Com. 60, Corr. 68).
  - **Agent D (Juge)** : verdict initial `NO-GO`, 5 P0 obligatoires validés.
  - **Agent E (Forceur Fuzzer — `tests/test_pdf_extraction_fuzzer.py`, 568 cas)** : initialement `424/568` (`144` fails, `51` crashes, `105` HIGH) ; **après correctifs P0+fuzz : `515/568` (`53` fails, `15` crashes, `36` HIGH)**.
- **Correctifs appliqués** :
  - `sync_bulletin_to_supabase.py` : garde `if not local_ids: continue` dans `_purge_stale_rest`, `_ids()` propage les erreurs, valeurs PostgREST quotées, retour `-1` et exit `1` sur échec PG/REST.
  - `recuperer_nouveaux_pdf_quotidien.py` : passe `num_key` à `ingest_bulletin.py`, bloque le faux `synced` si `_sync_sb(num_key) < 0`, `extraire_numero_bulletin()` durci (ignore 2020..2035, gère doubles/bis), `telecharger_un_bulletin()` valide types/`pub_id`/`rang`/`%%EOF`.
  - `agent_extracteur_communiques.py` : `bulletin_num` strictement entier (ou `None`), `_normalize_bulletin_key()` durci (évite troncature `'No'` de `'Novembre'`, supprime `\x00`/`../`), `extraire_date_parution()` exige un vrai mois FR.
  - `resultats_md_splitter.py` : regex `m_num` étendue aux underscores/`ter`/`quater`/`partN`.
  - `ingest_bulletin.py` : préserve `bis`/doubles, renseigne `date_parution_iso`, BOM UTF-8, fix faux positif `"chambre d'ami"`.
  - `link_avis_resultats.py` : boucle de préfixes `norm_ref`, translittération `NFKD` dans `norm_txt`, `if not chosen:`, garde `tot > 0`.
  - `llm_client.py` : `_parse_json_robust()` anti-ReDoS O(n), rejette `NaN`/`Infinity`, préserve les chaînes contenant `, }`/`, ]`.
  - `llm_extract_bulletin.py` : `_to_int()` / `_lot_int()` / `_to_str()` / `_bulletin_digits()` durcis (`NaN`/`Inf`/`4300 digits`/négatifs/`-`→`_`/vide).
  - `segment_and_crop_avis.py` : regex année `20\d{2}` (prêt pour 2027).
  - **Nettoyage BDD & corrélation** : `N4564_avis_005` date hallucinée effacée, `date_parution_iso` complété sur `4563`/`4564`, `date_parution`/`date_iso` corrigés sur `4563` résultats, `link_avis_resultats.py` (**+22 nouveaux liens**, `2878 / 7075 = 40.7%`, `4564` : `5/8 → 6/8`), resync Supabase `4563` (`424` lignes) & `4564` (`259` lignes), exports front régénérés.
- **Run CI `52999016992` (`N°4565-4566`)** : **SUCCESS en `15m21s`** (4× plus rapide) — `12/12` avis (`11` `VALIDE_AUTO_LLM`), `31` lots avis, `13` résultats, `27` lots rés., `145` soumissionnaires, `2` communiqués (`230` lignes REST), PDF R2 `plate=OK, classée=OK`, base SQLite sauvegardée (`231.0 Mo`).
- **Tests finaux** : `tests/test_pipeline_simulation.py` + `tests/test_pipeline_stress_100.py` = **49/49 OK, `147/147 PASS` (`3.65s`)**.

## 2026-12-31 — 17:27 UTC
- **Demande** : Passe qualité finale sur les montants `*_max` / HTVA-TTC, les communiqués de `N°4563` et les unités résultats manquantes (`N4563_u006/u010`, `N4564_u012`).
- **Actions** :
  - `llm_extract_bulletin.py` : ajout de `montant_lu_htva_max`, `montant_lu_ttc_max`, `montant_corrige_htva_max`, `montant_corrige_ttc_max` dans `_RES_SCHEMA_HINT` et `INSERT INTO resultats_soumissionnaires` + règle prompt interdisant la confusion HTVA/TTC dans `min`/`max`. Schémas de test mis à jour (`tests/test_pipeline_simulation.py`, `tests/test_pipeline_stress_100.py` → **`147/147 PASS`**).
  - `N°4563` communiqués : `Quotidien_N4563_com_001` corrigé (`Mardi 29 décembre 2026` / `2026-12-29`, `nouvelle_date_limite=NULL`) et annulation **SONASP** (`N°2027-01/SONASP/DG/DCP`, signataire `Eric SANOU`) ajoutée en `Quotidien_N4563_com_002`.
  - Diagnostic `N4563_u006`/`u010` : découpage par sous-dossier `dXX` (`u006_d01` seul = `finish_reason: stop`, `parsed: True`, `31s`) → **7/8 sous-dossiers extraits** (`RES_N4563_u006_d01..d04`, `RES_N4563_u010_d01..d02`, `RES_N4564_u012_d01`) ; seul `RES_N4564_u012_d02` a expiré (`timeout=150s`).
  - `link_avis_resultats.py` : **+4 nouveaux liens** par référence (`2882 / 7082 = 40.7%`).
  - Resynchro Supabase prod REST :
    - **`N°4563`** (**487 lignes**) : `16` avis, `93` lots avis, `18` résultats (**`lies=4 → 8`**), `43` lots rés., `223` soumissionnaires (**`avec_max = 0 → 28`**), `2` communiqués.
    - **`N°4564`** (**273 lignes**) : `17` avis, `116` lots avis, `9` résultats (`lies=5 → 6`), `37` lots rés., `58` soumissionnaires (**`avec_max = 0 → 11`**), `1` communiqué.
  - Note honnête : les 3 très grosses unités mono-`d01` de `N°4564` (`u007` 350 Ko, `u010` 160 Ko, `u011` 209 Ko) et `u012_d02` restent à traiter en chunking dédié (hors fenêtre d'un seul appel LLM).
- **Publication** : Push de `llm_extract_bulletin.py`, tests, `logs/stress_test_hook.json` et `Recap.md` sur `fork/main` (sans écraser les `data*.js` CI) + déploiement Vercel prod.

## 2026-12-31 — 18:12 UTC
- **Demande** : Implémenter le découpage/fusion automatique par chunks pour les très grosses unités résultats et extraire les unités restantes de `N°4564` (`u007`, `u010`, `u011`, `u012_d02`).
- **Actions** :
  - `llm_extract_bulletin.py` : ajout de `_split_md_batches()` (batches `<= EXTRACT_LLM_MAX_RES_CHARS`, défaut `24000` car.), `_merge_resultat_chunks()` (fusion `marche`/`lots` par `numero_lot` + dédup `soumissionnaires` en gardant la fiche la plus riche), et découpage automatique par sous-dossier `uXXX_dXX` lorsque plusieurs `dXX` coexistent dans une même unité. Validé **`147/147 PASS`** (`5.11s`).
  - Extraction chunkée GLM (`task-19960`, `4` workers) :
    - **`RES_N4564_u007`** (`350 Ko` / `57` fichiers `SOFA`) : **extrait et fusionné avec succès (`54` lots)** ✅.
    - **`RES_N4564_u001_d01` (`1` lot) & `RES_N4564_u001_d02` (`2` lots)** : découpés proprement ✅ ; ancien doublon `RES_N4564_u001` supprimé en local et purgé en prod par `_purge_stale_rest`.
    - `N4564_u010`, `N4564_u011`, `N4564_u012_d02` : restés en échec suite à une série de timeouts `150s` côté `www.kamente.com` (`17:45 → 18:11 UTC`).
  - `link_avis_resultats.py` : `2882 / 7084` liés (`40.7%`).
  - Resynchro Supabase prod `N°4564` (**417 lignes**, `1` fantôme purgé) : `17` avis, `116` lots avis, **`11` résultats** (`lies=6`), **`91` lots rés. (`37 → 91`)**, `30` entreprises, **`151` soumissionnaires (`58 → 151`, `avec_max=11`)**, `1` communiqué.
- **Publication** : Push de `llm_extract_bulletin.py` et `Recap.md` sur `fork/main` + déploiement Vercel prod.

## 2026-12-31 — 18:17 UTC
- **Demande** : Corriger en une passe tous les problèmes P1/P2 + failles résiduelles du fuzzer et tout pousser en production.
- **Actions (9 fichiers durcis)** :
  1. `llm_client.py` : repli `response_format` HTTP `400` découplé du compteur de retries réseau + support d'un provider de secours optionnel (`EXTRACT_LLM_FALLBACK_API_KEY` / `BASE_URL` / `MODEL`).
  2. `scripts/ci_state.py` : boucle de **5 retries** avec backoff (`1s..4s`) sur `PRAGMA wal_checkpoint(TRUNCATE)` quand `busy != 0`.
  3. `scripts/build_bulletins_index.py` : encapsulé dans `def main(): ... finally: conn.close()` avec garde `if __name__ == "__main__":`.
  4. `backend/r2_storage.py` : initialisation lazy de `_CLIENT` protégée par `_CLIENT_LOCK = threading.Lock()`.
  5. `export_db_to_front.py` : remplacement des fallbacks `"2026"` / `"Novembre 2026"` par `str(date.today().year)`.
  6. `llm_extract_bulletin.py` : suppression du bloc dupliqué `nombre_lots > len(lots)`, garde `try/except` sur `fut.result()` avis, préservation de `criteres_eligibilite` JSON existant, purge auto de l'ancien `uXXX` fusionné lors de la sauvegarde d'un `uXXX_dXX`, filtre `NOT LIKE '%-%'` et `commit()` sur suppression communiqué.
  7. `agent_extracteur_communiques.py` : ajout de `"telechargements_pdf/*.pdf"` dans `discover_pdfs()`, préservation des clés `_bis`/`_ter`/`_quater` dans `_CALENDRIER_CACHE`, durcissement `FALSE_POSITIVE_LINE_RE`.
  8. `resultats_md_splitter.py` : `parse_md_to_unit()` avec `errors="replace"`, strip BOM `\ufeff`/nulls, booléens YAML `True`/`False`, regex `_chunk_group_index` resserrée, correction `r'\s+'` dans `split_folders_to_md`.
  9. `recuperer_nouveaux_pdf_quotidien.py` : calcul propre de `classified_path` sous `CLASSES_DIR` dans la boucle `pending` + logs d'avertissement sur codes retour communiqués/link.
- **Vérifications** :
  - `python -m py_compile` sur les 9 fichiers : **OK**.
  - `tests/test_pipeline_simulation.py` + `tests/test_pipeline_stress_100.py` : **`147/147 PASS` (`0` failure, `0` error)**.
  - `tests/test_pdf_extraction_fuzzer.py` (`568` cas) : **`527/568` (`41` fails, `13` crashes, `25` HIGH)** — progression depuis `424/568` (`144` fails, `51` crashes, `105` HIGH).
- **Publication** : Push des 12 fichiers sur `fork/main` + déploiement Vercel prod.
