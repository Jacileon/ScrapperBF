# Règle d'extraction maximale et fiable des avis (DGCMEF)

Pour chaque fichier `.md` ou bulletin d'avis traité par un agent cognitif, **aucun script regex ne doit extraire les champs métier** : la lecture est 100 % cognitive et doit respecter les 12 invariants suivants avant toute écriture en base (`annonces_avis`, `detail_lots`).

## 1. Découpage et périmètre du document (`texte_integral`)
- **Séparation stricte avis / communiqué (multi-pages) :** Lorsqu'un avis s'étend sur plusieurs pages (ex. `p. 17 à 18`), lire jusqu'à la signature du Maître d'Ouvrage / PRCP (`Le Secrétaire Exécutif...`, `Le Directeur des Marchés...`). Si un bloc suivant sur la dernière page commence par un autre organisme ou titre (`COMMUNIQUÉ`, `AVIS DE VISITE DE SITE`, `ADDITIF`, `ANNULATION`, etc.), **l'exclure** de l'avis principal (et le router vers `communiques` s'il y a lieu) pour ne jamais polluer ni les dates ni les contacts.
- **Identifiant canonique :** Toujours utiliser le préfixe exact `Quotidien_NXXXX_avis_YYY` (jamais `NXXXX_avis_YYY`). Vérifier qu'aucun doublon `(numero_bulletin, reference_dossier)` ou `(numero_bulletin, objet_marche)` n'existe déjà.
- **Intégrité minimale :** `texte_integral` doit contenir au moins 150 caractères hors en-tête YAML.

## 2. Identification et référence (`reference_dossier`)
- **Interdiction absolue des numéros de décret :** Ne **jamais** extraire comme `reference_dossier` une référence juridique ou réglementaire (`2024-1748/PRES/PM/MEF`, `2017-0049/PRES/PM/MINEFID`, `2017-0050/...`, `2008-173/...`, `Crédit IDA N°...`, `N°3827 – lundi 04 Mars 2024`).
- **Tolérance typographique & espaces :** Accepter `N°`, `N*`, `n°`, `No`, et recoller les références contenant des espaces ou coupées sur 2 lignes (ex. `N*2026-015/BYM/DG/PRCP`, `N° 2026-037/MS/SG/ CHR-KAYA /DG/PRCP`).
- **Zéro troncature :** Une référence se terminant par `/` (ex. `2026-037/MS/SG/`) ou sans sigle institutionnel est considérée incomplète et doit être relue jusqu'à la fin de la chaîne.

## 3. Téléphones et contacts (`contacts_renseignements`)
- **Format burkinabè strict (8 chiffres) :** N'accepter que les numéros à 8 chiffres (hors indicatif `+226` / `00 226`) commençant par `20`, `24`, `25`, `50`–`59`, `60`–`69`, `70`–`79`.
- **Blacklist anti-année / décret :** Interdiction absolue d'extraire comme téléphone les suites `2020-xxxx`, `2021-xxxx`, ..., `2029-xxxx` (notamment `2024-1748` venant du décret, `2026-0236` venant d'une référence, `2027-0000` venant de `N°2027-00002`).
- Extraire conjointement téléphone(s), email(s), BP et adresse physique / bureau de retrait.

## 4. Budgets, TVA et marchés à commandes
- **Convention TTC prioritaire :** Enregistrer `budget_previsionnel_fcfa` en **FCFA TTC** dès qu'un montant TTC est indiqué dans le texte (y compris si le libellé est `Montant prévisionnel HTVA ... et TTC : de ...` sur deux lignes). Si seul le HTVA est fourni, l'indiquer explicitement dans `remarque`.
- **Marchés à commandes (minimum / maximum) :** Enregistrer le montant **maximum TTC** comme `budget_previsionnel_fcfa` de référence et conserver le détail `min / max` dans `remarque` et la description du lot.
- **Zéro omission :** Si `texte_integral` contient `montant prévisionnel`, `enveloppe`, `HTVA` ou `TTC` suivi d'un montant en FCFA, `budget_previsionnel_fcfa` (ou la somme des `detail_lots.montant_fcfa`) ne doit **jamais** rester `NULL`.

## 5. Lots et cohérence (`nombre_lots`, `allotissement_type`, `detail_lots`)
- **Allotissement explicite :** Renseigner systématiquement `nombre_lots` (`>= 1`) et `allotissement_type` (`Lot unique` ou `Alloti`).
- **Synchronisation exacte :** Dès que `nombre_lots >= 1`, créer **autant de lignes** dans `detail_lots` que de lots dans l'avis (`len(detail_lots) == nombre_lots`), avec pour chaque lot : `numero_lot`, `titre` complet, `montant_fcfa` (TTC prioritaire) et `caution_fcfa`.
- **Garanties & Coût DAO :** Renseigner `garantie_soumission_fcfa` (somme ou valeur du lot si lot unique) et `cout_acquisition_dossier_fcfa`.

## 6. Dates, heures et contrôle de cohérence avant écriture
- **Dates & heures :** Extraire `date_limite_depot` (`JJ/MM/AAAA`) + `date_limite_depot_iso` (`AAAA-MM-JJ`) et **toujours** `heure_limite_depot` (`HH:MM`) lorsqu'elle est mentionnée (`9 heures 00 minute`, `09 h 00 mn TU`).
- **Invariants mathématiques obligatoires :**
  - Si `budget_previsionnel_fcfa > 0` et `garantie_soumission_fcfa > 0`, vérifier `garantie_soumission_fcfa < budget_previsionnel_fcfa` (la garantie est typiquement `1 %` à `5 %` du budget).
  - Vérifier `cout_acquisition_dossier_fcfa <= 2 000 000` FCFA (au-delà, suspicion de confusion avec caution ou budget).
  - Si `allotissement_type != 'Lot unique'` et que tous les lots ont un montant, `budget_previsionnel_fcfa` doit être cohérent avec la somme des `detail_lots.montant_fcfa`.
- **Validation systématique :** Toujours passer l'objet extrait dans `backend.avis_validator.validate_avis(avis, lots)` avant insertion ou mise à jour en base.


## 7. Champs opérationnels obligatoires (7 colonnes critiques) & Texte intégral
Aucune ingestion n'est considérée complète tant que les 7 champs opérationnels suivants restent `NULL` alors que l'information figure dans le texte :
1. **`lieu_depot_offres` :** Adresse exacte de remise/dépôt des plis (ou mention « par voie électronique uniquement » / « en personne ou par courrier express à l'adresse du secrétariat... »).
2. **`date_heure_ouverture_plis` :** Date et heure d'ouverture des plis (ex. `15/12/2026 à 09:00 TU (immédiatement après dépôt)` ou heure différée).
3. **`lieu_ouverture_plis` :** Salle/adresse d'ouverture des plis (ex. `Salle de conférence du Ministère...` ou adresse du secrétariat).
4. **`delai_execution_jours` :** Nombre entier de jours calendaires (`30` pour `1 mois`, `90` pour `3 mois`, `120` pour `4 mois`, `365` pour `1 an`, etc.). Si marché à commandes sans durée globale, préciser le délai de livraison par commande ou validité dans `remarque`.
5. **`delai_validite_offres_jours` :** Durée d'engagement des soumissionnaires en jours (`60`, `70`, `90`, `120`...).
6. **`qualifications_ou_agrement` :** Agrément technique exigé (`B1`, `Fn1`, `T1`, etc.), expérience minimale, chiffres d'affaires ou exigences de groupement.
7. **`signataire_nom_fonction` :** Nom complet et titre/fonction du signataire en pied d'avis (ex. `Haoua OUATTARA/DAMA, Coordonnatrice du PACTDIGITAL-BF`).

De plus :
- **Texte source obligatoire :** Tout avis inséré doit impérativement contenir son `texte_integral` complet (`>= 150` caractères hors en-tête YAML) — jamais de ligne sans texte source comme `Q4544_AVIS_*`.
- **Identifiant canonique obligatoire :** Tout ID doit respecter le format `Quotidien_NXXXX_avis_YYY` (ex. `Quotidien_N4547_avis_007`).

- **Exclusion stricte des communiqués purs (`communiques`, jamais `annonces_avis`) :** Un texte annonçant uniquement une **visite de site** (ex. *« a l'honneur de porter à la connaissance des soumissionnaires ... que la visite de site est prévue ... »*), un **report de date**, une **annulation** ou un **communiqué sans nouveau dossier de mise en concurrence** ne doit **jamais** être inséré dans `annonces_avis` (où il n'a ni budget ni date limite de dépôt), mais obligatoirement routé vers la table `communiques` et rattaché à l'avis d'origine via `reference_marche_lie` / `reference_normalisee`.
