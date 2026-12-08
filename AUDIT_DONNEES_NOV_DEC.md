# Audit qualité des données — Avis & Résultats (novembre + décembre 2026)

**Base auditée :** `marches_publics_burkina.db` (base source locale du pipeline).
**Date de l'audit :** 2026-12-08.
**Périmètre :** bulletins parus entre le 2026-11-01 et le 2026-12-04 (avis) et
jusqu'au 2026-12-07 (résultats). Parcours du plus récent au plus ancien.

> ⚠️ La prod (Supabase) reflète ce qui a été synchronisé depuis cette base : les
> défauts ci-dessous s'y retrouvent pour les bulletins déjà poussés.

---

## 1. Verdict

L'extraction s'est **nettement dégradée sur les bulletins récents** (décembre et
fin novembre). Trois défauts **systémiques** (pas de simples trous de champ) :

1. **Bulletin 4546 (04/12) — échec d'extraction quasi total des avis.** Les 26
   avis ont bien été découpés (`.md` présents, objet issu du sommaire) mais
   **aucun champ détaillé** n'a été extrait : 26/26 sans référence, budget, date
   et heure limites, caution, DAO. Seuls objet et autorité sont présents.
2. **Bulletins 4544 (02/12) et 4545 (03/12) — résultats sans aucun lot.** 34 et
   32 marchés de résultats enregistrés, **0 lot extrait** → données inexploitables
   (ni attributaire, ni montant, ni soumissionnaire).
3. **Bulletin 4543 (01/12) — dédoublé.** Les avis existent en double sous deux
   formats d'identifiant (`4543` = 11 et `Quotidien N°4543` = 12, soit 23 lignes
   au lieu de ~12). Même phénomène d'IDs obsolètes (`Q<digits>_AVIS_…`) sur 43
   lignes. Double comptage et incohérence de clé.

À cela s'ajoutent des **taux de champs manquants élevés**, surtout côté résultats.

---

## 2. Avis — champs manquants par bulletin (récent → ancien)

Colonnes = nombre d'avis concernés. `budget` = budget prévisionnel ; `datelim` =
date limite de dépôt ; `heure` = heure limite ; `ref` = référence dossier ;
`crit` = critères d'éligibilité ; `caution` = garantie de soumission ; `DAO` =
coût d'acquisition du dossier.

| bull | date | n | budget | datelim | heure | ref | crit | caution | DAO |
|---|---|--:|--:|--:|--:|--:|--:|--:|--:|
| 4546 | 12-04 | 26 | **26** | **26** | **26** | **26** | 5 | **26** | **26** |
| 4545 | 12-03 | 16 | 9 | 1 | 16 | 0 | 16 | 16 | 16 |
| 4544 | 12-02 | 16 | 0 | 0 | 16 | 0 | 16 | 16 | 16 |
| 4543 | 12-01 | 23⚠ | 10 | 0 | 19 | 1 | 17 | 22 | 18 |
| 4542 | 11-30 | 11 | 9 | 1 | 10 | 2 | 0 | 9 | 10 |
| 4541 | 11-27 | 11 | 5 | 2 | 5 | 1 | 3 | 9 | 9 |
| 4540 | 11-26 | 24 | 6 | 1 | 20 | 1 | 3 | 12 | 8 |
| 4539 | 11-25 | 19 | 11 | 0 | 4 | 1 | 3 | 5 | 4 |
| 4538 | 11-24 | 13 | 11 | 2 | 11 | 2 | 1 | 12 | 10 |
| 4537 | 11-23 | 6 | 1 | 0 | 6 | 1 | 6 | 4 | 2 |
| 4536 | 11-20 | 11 | 1 | 0 | 0 | 0 | 11 | 2 | 2 |
| 4535 | 11-19 | 11 | 5 | 0 | 0 | 0 | 11 | 5 | 5 |
| 4534 | 11-18 | 16 | 9 | 6 | 6 | 2 | 16 | 8 | 8 |
| 4533 | 11-17 | 10 | 1 | 0 | 0 | 0 | 10 | 1 | 1 |
| 4532 | 11-16 | 14 | 5 | 0 | 0 | 0 | 14 | 3 | 3 |
| 4531 | 11-13 | 14 | 2 | 0 | 0 | 0 | 14 | 2 | 2 |
| 4530 | 11-12 | 16 | 5 | 0 | 0 | 0 | 16 | 5 | 6 |
| 4529 | 11-11 | 7 | 1 | 0 | 0 | 0 | 7 | 1 | 2 |
| 4528 | 11-10 | 19 | 5 | 0 | 0 | 0 | 19 | 4 | 4 |
| 4527 | 11-09 | 16 | 2 | 0 | 0 | 0 | 16 | 3 | 4 |
| 4526 | 11-06 | 10 | 1 | 0 | 0 | 0 | 10 | 2 | 1 |
| 4525 | 11-05 | 12 | 5 | 0 | 0 | 0 | 12 | 6 | 5 |
| 4524 | 11-04 | 7 | 0 | 0 | 0 | 0 | 7 | 0 | 0 |
| 4523 | 11-03 | 9 | 4 | 0 | 0 | 0 | 9 | 4 | 4 |
| 4522 | 11-02 | 17 | 4 | 0 | 1 | 0 | 17 | 4 | 4 |
| **TOTAL** | | **354** | **138** | **39** | **140** | **37** | **259** | **181** | **170** |

**Taux de manquants (sur 354 avis) :** budget 39 % · date limite 11 % ·
heure 40 % · référence 10 % · **critères 73 %** · **caution 51 %** · **DAO 48 %**.

Lecture :
- **4546** domine tous les trous (échec global, cf. §1).
- **heure limite** : paradoxe — absente surtout sur les bulletins **récents**
  (4538→4546) alors qu'elle est presque toujours présente avant le 20/11 →
  **régression du parsing de l'heure** apparue fin novembre.
- **budget / caution / DAO** : taux élevés, mais une partie est **légitime**
  (certaines procédures, ex. demande de prix, ne publient pas d'estimation /
  caution). À confirmer PDF en main — tout n'est pas une erreur.
- **critères** : 73 % manquants parce que l'extraction critères n'a couvert
  qu'un sous-ensemble (≈ 24/11 → 30/11 + un peu de décembre). Attendu tant que
  la clé LLM n'est pas branchée.

---

## 3. Résultats — qualité par bulletin (récent → ancien)

`sansLot` = marchés de résultats sans aucun lot ; `lots` = lots extraits ;
`lotSsAtt` = lots sans attributaire (hors infructueux) ; `lotSsMnt` = lots sans
montant attribué ; `soum` = soumissionnaires ; `sansSoum` = marchés sans aucun
soumissionnaire ; `nonLié` = résultats non rattachés à un avis.

| bull | date | n | sansLot | lots | lotSsAtt | lotSsMnt | soum | sansSoum | nonLié |
|---|---|--:|--:|--:|--:|--:|--:|--:|--:|
| 4547 | 12-07 | 17 | 0 | 19 | 19 | 19 | 5 | 15 | 9 |
| 4546 | 12-04 | 23 | 0 | 29 | 21 | 24 | 68 | 15 | 15 |
| 4545 | 12-03 | 32 | **32** | **0** | 0 | 0 | 0 | 32 | 32 |
| 4544 | 12-02 | 34 | **34** | **0** | 0 | 0 | 0 | 34 | 34 |
| 4543 | 12-01 | 49⚠ | 32 | 38 | 5 | 12 | 181 | 32 | 34 |
| 4542 | 11-30 | 24 | 0 | 45 | 6 | 6 | 178 | 5 | 10 |
| 4541 | 11-27 | 22 | 0 | 47 | 2 | 16 | 207 | 3 | 8 |
| 4540 | 11-26 | 51 | 2 | 68 | 37 | 44 | 255 | 24 | 23 |
| 4539 | 11-25 | 25 | 2 | 46 | 8 | 25 | 133 | 6 | 9 |
| 4538 | 11-24 | 19 | 0 | 68 | 43 | 55 | 153 | 2 | 6 |
| 4537 | 11-23 | 28 | 0 | 55 | 19 | 37 | 114 | 15 | 13 |
| 4536 | 11-20 | 6 | 1 | 5 | 1 | 1 | 17 | 2 | 2 |
| 4535 | 11-19 | 19 | 0 | 22 | 19 | 22 | 10 | 17 | 16 |
| 4534 | 11-18 | 30 | 0 | 35 | 34 | 35 | 101 | 29 | 22 |
| 4531 | 11-13 | 19 | 0 | 22 | 21 | 22 | 1 | 18 | 13 |
| 4530 | 11-12 | 2 | 0 | 7 | 1 | 1 | 101 | 0 | 0 |
| 4529 | 11-11 | 30 | 0 | 34 | 33 | 34 | 15 | 27 | 21 |
| 4528 | 11-10 | 28 | 0 | 31 | 25 | 31 | 26 | 22 | 19 |
| 4527 | 11-09 | 2 | 0 | 2 | 0 | 0 | 41 | 0 | 0 |
| 4526 | 11-06 | 39 | 0 | 41 | 40 | 41 | 5 | 37 | 28 |
| 4525 | 11-05 | 21 | 0 | 25 | 24 | 25 | 6 | 19 | 11 |
| 4524 | 11-04 | 27 | 0 | 29 | 27 | 29 | 6 | 24 | 19 |
| 4523 | 11-03 | 2 | 0 | 3 | 0 | 0 | 9 | 0 | 0 |
| 4522 | 11-02 | 2 | 0 | 3 | 1 | 1 | 8 | 1 | 1 |
| **TOTAL** | | **551** | **103** | **674** | **386** | **480** | **1640** | **379** | **345** |

**Taux :** marchés sans lot 19 % · **lots sans attributaire 57 %** · **lots sans
montant 71 %** · **marchés sans soumissionnaire 69 %** · **résultats non liés à
un avis 63 %**.

Lecture :
- **4544 et 4545 : 0 lot** → échec complet (cf. §1), à reprendre en priorité.
- **4543 : 32/49 sans lot** + dédoublement → à nettoyer puis reprendre.
- Volumétrie suspecte sur plusieurs bulletins (4530/4527/4523/4522 = 2 marchés
  seulement) : extraction probablement partielle.
- **71 % de lots sans montant** et **69 % sans soumissionnaire** : le cœur de la
  valeur « résultats » (qui a gagné, à combien) est largement vide.
- **63 % non reliés à un avis** : le rapprochement avis↔résultats est faible.

---

## 4. Causes probables (à confirmer)

- **Régression récente du pipeline** (décembre) : 4546 (avis vides), 4544/4545
  (0 lot) et le format `numero_bulletin` en nombre nu pour 4544/4545 pointent
  vers un run de traitement cassé sur ces bulletins (segmentation OK mais étapes
  d'extraction/ingestion en échec silencieux).
- **Dédoublement d'IDs** (4543, style `Q<digits>_AVIS_`) : ancien bug d'ID déjà
  rencontré, non purgé.
- **Parsing de l'heure limite** : régression fin novembre.
- **Extraction des montants / soumissionnaires** : qualité structurellement
  faible sur toute la période (pas seulement un bulletin).

---

## 5. Plan de reprise recommandé (du plus récent au plus ancien)

**P0 — défauts systémiques (à refaire entièrement) :**
1. `4546` — ré-extraire les avis (champs détaillés manquants en totalité).
2. `4544`, `4545` — ré-extraire les **résultats** (0 lot).
3. `4543` — **dédoublonner** (supprimer le jeu d'IDs obsolète) puis ré-extraire.

**P1 — champs à fiabiliser sur nov+déc :**
4. Montants attribués + soumissionnaires des résultats (71 %/69 % vides).
5. Rapprochement avis↔résultats (63 % non liés).
6. Heure limite des avis (régression fin novembre).

**P2 — complétion :**
7. Critères d'éligibilité sur les bulletins non couverts (dépend de la clé LLM).
8. Budget / caution / DAO : revue **PDF en main** pour distinguer vrai manquant
   et non-applicable.

**Méthode suggérée :** repartir des PDF (déjà archivés) bulletin par bulletin,
du plus récent au plus ancien, relancer segmentation + ingestion + extraction,
et **comparer avant/après** avec les compteurs de cet audit.

---

## 6. Causes racines confirmées (investigation 2026-12-08)

1. **Étape d'enrichissement des avis sautée sur les bulletins récents.** Les
   `.md` découpés de 4546 étaient **complets** (budget, date/heure, caution, DAO
   tous présents dans le texte) mais la base était vide : `enrich_avis_from_md`
   n'avait pas tourné. → relancé, récupération immédiate (réf, date limite).
2. **Regex d'extraction faibles dans `enrich_avis_from_md`** (bug de code) :
   - heure limite : ne gérait que « 09h 00 mn », pas « 09 **heures** 00 **minutes** »
     (format dominant) ; et l'heure n'était cherchée **que si la date manquait**.
   - montants (budget/caution/DAO) : exigeaient « FCFA » collé alors que la
     source écrit souvent « **F CFA** » (avec espace) → échec d'extraction.
3. **Chargeur des résultats défaillant (2 régressions distinctes)** :
   - *Schéma plat* (4544, 4545, moitié de 4543) : `json_brut` correct mais lignes
     insérées avec **`id` NULL** et **aucun `resultats_lots`** → marchés vides.
   - *Schéma « tableau lots »* (4546, 4547) : insère id + lots mais
     `attributaire`/`montant` systématiquement NULL, et **pollue `objet`**.
   - marqueur du lot défectueux : `source_file` sans préfixe « Quotidien N° ».
4. **Doublon 4543** : avis extraits deux fois sous deux formats d'ID.

## 7. Réparations effectuées (2026-12-08) — base locale

> Base sauvegardée avant intervention :
> `…/scratchpad/marches_publics_burkina.AVANT_REPAIR.db`.

| Action | Résultat |
|---|---|
| Correctifs regex `enrich_avis_from_md` (heure, « F CFA », heure indépendante de la date) | **code corrigé** |
| Ré-enrichissement avis nov+déc (4522→4546) | heure 40 %→**14 %**, réf 10 %→**4 %**, date limite 11 %→**4 %**, caution 51 %→**34 %**, DAO 46 %→**35 %** |
| Rechargement des 98 `resultats_marches` à `id` NULL depuis `json_brut` | 54 marchés + **98 lots** matérialisés ; **id-NULL : 98 → 0** |
| 4544 / 4545 résultats | **0 → 34 / 32 lots** (attributaire 0 manquant, montant ~2) |
| 4543 résultats | 70 lots (17 sains + 17 marchés fantômes matérialisés) |
| Dédoublonnage avis 4543 | 11 doublons supprimés, 12 canoniques conservés |
| Normalisation libellé 4544/4545 (`4544` → `Quotidien N°4544`) | 32 avis homogénéisés |
| Re-rapprochement avis↔résultats (`link_avis_resultats`) | relancé |

## 8. Reste à faire

- **P0 — résultats 4546/4547 (schéma « tableau lots »)** : corriger l'extracteur
  (mapping attributaire/montant/soumissionnaires + nettoyage du champ `objet`)
  puis **ré-extraire depuis les PDF**. C'est le plus gros trou résiduel
  (lots sans attributaire 50 %, sans montant 62 % — désormais concentrés ici et
  sur d'anciens bulletins).
- **Corriger le chargeur de résultats** pour qu'une insertion sans `id` lève une
  erreur au lieu de créer des lignes orphelines (évite la récidive).
- **Budget / caution avis** : le résiduel est en partie **légitime**
  (manifestations d'intérêt, demandes de prix sans estimation/caution publiées) ;
  revue PDF en main pour le reste.
- **Liaisons avis↔résultats** : ~63 % non liées, dont une partie non réparable
  (avis publiés avant la fenêtre et absents de la base).
- **Synchronisation prod (Supabase)** : ces réparations sont dans la base LOCALE ;
  elles ne seront visibles en prod qu'après synchronisation (via `PG_DSN`).
- **Critères d'éligibilité** : complétion dépendante de la clé LLM.

---

## 9. Extraction manuelle 4546 / 4547 (fait par Claude, LLM indisponible)

Le moteur LLM étant mort, j'ai réalisé l'extraction moi-même à partir du **découpage géométrique déterministe** (`pdf_resultats_extract.segment_resultats`), qui fournit un `flat_text` propre par émetteur. Seuls les champs NULL ont été remplis ; les attributaires manifestement faux produits par l'ancien extracteur ont été corrigés ; aucune donnée correcte n'a été écrasée.

### 4547 — 19 lots
- 16 attributaires + montants renseignés, 1 infructueux (SONABEL AOO 031/2026).
- 2 lots laissés NULL à bon escient : base de fournisseurs DME-CI (manifestation d'intérêt) et une ligne parasite « N°2 ».

### 4546 — 29 lots
- 21 attributaires, 19 montants, 2 infructueux (SONABHY abri cubitenaire ; SONABHY pèses essieux).
- Corrections d'attributaires erronés : SONABEL lot1 (TC SOLUTIONS → **MCE SARL**), lot2 (BIS GROUPE → **Grpt EYAMAU/FOSTRA**) ; BYM (« E B F C » → **COGEA INTERNATIONAL S.A**).
- Nettoyage : répertoire REGION DE BANKUI (manifestation d'intérêt, 64 candidats tous retenus) — faux attributaire « ZOU AMINATA » supprimé (une manif. d'intérêt n'a pas d'attributaire).
- 6 lots sans attributaire, tous légitimes : manifestations d'intérêt / présélections de consultants invités à négocier (PSE-BF, PATA, MTDPCE, ARCEP rectificatif + suivi-contrôle).

### Reste à faire
- Rejouer la même extraction manuelle sur les autres bulletins nov/déc dégradés si besoin.
- Synchroniser ces corrections locales vers Supabase (nécessite `PG_DSN`).
- Durcir le loader résultats pour refuser les lignes id-NULL et les attributaires concaténés avec l'IFU/agrément.
