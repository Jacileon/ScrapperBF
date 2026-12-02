# Audit des tables de résultats — anomalies détectées

> Base : `marches_publics_burkina.db` · Tables auditées : `resultats_marches` (RM),
> `resultats_lots` (RL), `resultats_soumissionnaires` (RS).
> Volumétrie : **RM 6 717 · RL 8 743 · RS 96 093**.
> Chaque anomalie est classée **🔴 critique** (erreur de donnée), **🟠 complétude**
> (donnée manquante), **🟡 qualité/normalisation**, ou **⚪ faux positif** (pattern légitime).

---

## 1. À retenir d'abord — 2 pièges d'interprétation

- **`statut_coherence` : la valeur « saine » est `VALIDE`, pas `CONFORME`.**
  Répartition réelle : `VALIDE` 6 587 · **`ALERTE_INCERTITUDE` 93** · `CONFORME` 20 · **`A_VERIFIER` 17** (RM).
  → Le vrai signal qualité du pipeline, ce sont les **~110 marchés + ~83 lots flaggés
  `ALERTE_INCERTITUDE`/`A_VERIFIER`** : à revoir en priorité (le pipeline doute lui-même).

- **« Lot sans gagnant » n'est pas toujours une erreur.** Sur 6 213 lots non-infructueux
  sans attributaire, **4 773 sont des marchés de « constitution de base de données /
  répertoire fournisseurs »** (qui retiennent légitimement plusieurs/beaucoup d'entreprises,
  sans gagnant unique). **Seuls ~1 439 sont des marchés classiques réellement incomplets.**

---

## 2. 🔴 Anomalies critiques (contradictions logiques)

| Anomalie | Nombre | Détail |
|---|---:|---|
| **Lot `infructueux=1` AVEC un attributaire renseigné** | **20** | ex. `STWG SARL` attribué 3 391 100 FCFA sur un lot marqué infructueux |
| **Lot `infructueux=1` AVEC un montant attribué** | **21** | contradiction directe |
| **Soumissionnaire `attributaire=1` MAIS `conformite = non conforme`** | **190** | ex. `RAKI SERVICES` (1er, non conforme) — un attributaire ne peut être non conforme |
| **Soumissionnaire `attributaire=1` MAIS `rang ≠ 1`** | **431** | à vérifier (certains cas multi-lots peuvent être légitimes) |
| **> 5 attributaires sur un lot « classique » (hors base de données)** | **97 lots** | jusqu'à **408 attributaires** sur un seul lot → `est_attributaire` sur-attribué |

Ces cas viennent surtout d'une **mauvaise détection de `est_attributaire`/`est_infructueux`**
par l'extracteur. Ce sont les plus rentables à corriger (impactent directement les fiches
entreprises, le scoring et les résultats affichés).

---

## 3. 🟠 Lacunes de complétude

| Lacune | Nombre | % |
|---|---:|---:|
| Lots classiques **sans gagnant identifié** (hors base de données) | **1 439** | — |
| Lots attribués **sans montant** | **1 452** | 16,6 % des lots |
| Lots **sans aucun soumissionnaire** rattaché | 5 022 | 57,4 % *(dont bcp de bases de données)* |
| `reference_dossier` **manquante ou remplacée par un n° de bulletin** (`N4376`…) | **1 654** | 24,6 % des RM |
| `date_parution` manquante | 255 | 3,8 % |
| `objet` manquant | 19 | 0,3 % |
| `secteur_activite` manquant | 21 | 0,3 % |
| `annee` NULL | 26 | 0,4 % |
| Résultats **sans aucun lot** | 37 | 0,6 % |
| `infructueux=1` **sans motif** | 76 | — |

---

## 4. 🔴 Intégrité référentielle (relations cassées)

| Problème | Nombre |
|---|---:|
| **Lots orphelins** (`resultat_id` absent de `resultats_marches`) | **21** |
| **Soumissionnaires orphelins** (`resultat_id` absent) | **276** |
| Soumissionnaires avec `lot_id` inexistant | 0 ✅ |
| **Résultats reliés à un avis d'origine** (`annonce_avis_id`) | **187 / 6 717 (2,8 %)** |
| `nombre_lots` déclaré ≠ lots réellement présents | 21 |
| `nombre_plis_recus` ≠ nb de soumissionnaires enregistrés | 424 |

> Le **taux de liaison résultat→avis de 2,8 %** est très bas : il bride l'alerte
> « boucle fermée » et le scoring. C'est le chantier d'amélioration n°1 côté données
> (améliorer le matching par `reference_normalisee`).

---

## 5. 🟡 Qualité / normalisation

- **`conformite` : vocabulaire incohérent** — valeurs mélangées sans normalisation :
  `conforme` (22 640) vs `Conforme` (19 305), `RETENU`/`Retenu`/`Retenue`,
  `non conforme`/`Non conforme`, et **36 369 NULL**. → à normaliser en un référentiel
  fermé (`conforme` / `non_conforme` / `retenu` / `non_classe`).
- **`nom_canonique` parasite** : 15 lignes = `NON`, `OUI`, `NEANT`, `ATTRIBUTAIRE`… (à purger).
- **Écart `montant_corrigé` vs `montant_lu` > 50 %** : 116 cas (corrections légitimes possibles,
  mais à échantillonner — un écart >50 % peut trahir une erreur d'OCR/montant).
- **`est_groupement=1` sans `membres_groupement`** : 910 (donnée de groupement incomplète).
- `est_rectificatif=1` : 148 (normal, mais vérifier qu'ils remplacent bien l'original).

---

## 6. ⚪ Faux positifs (patterns légitimes, NE PAS « corriger »)

- **Marchés « constitution de base de données / répertoire fournisseurs »** : multiples
  entreprises retenues par lot (jusqu'à 817) et pas de gagnant unique → **normal**.
  717 lots concernés. Les traiter comme une catégorie à part dans les agrégats.
- **271 « doublons » autorité+référence** : en grande partie des cas où `reference_dossier`
  est vide et remplacée par le n° de bulletin (`N4376`…) → ce sont des **références
  manquantes**, pas de vrais doublons d'enregistrements.

---

## 7. Recommandations priorisées

1. **Fiabiliser `est_attributaire` / `est_infructueux`** (sections 2) — corrige les 20+21
   contradictions, les 190 attributaires « non conformes » et les 97 lots sur-attribués.
2. **Rejouer l'extraction des 110 marchés + 83 lots `ALERTE_INCERTITUDE`/`A_VERIFIER`**.
3. **Améliorer le matching résultat→avis** (passer de 2,8 % à un taux élevé via
   `reference_normalisee` + objet/autorité) — débloque alertes et scoring.
4. **Nettoyer les orphelins** (21 lots, 276 soumissionnaires) et les 37 résultats sans lot.
5. **Normaliser `conformite`** et purger les 15 `nom_canonique` parasites.
6. **Récupérer `reference_dossier`** là où le n° de bulletin a été mis à la place (1 654).

---

*Audit généré le 2026-11-25 — script : `scratchpad/audit_resultats.py` (lecture seule).*
