# Audit ULTRA — référentiel entreprises (entity resolution)

> Objet : vérifier le problème d'extraction sur les noms d'entreprises
> (« ECODEV » vs « ECODEV INTERNATIONAL », IFU/téléphones identiques…).
> Base après la 1ʳᵉ passe de correction : **25 916 noms distincts · 95 802 lignes**.
> Sauvegarde de secours : `marches_publics_burkina.db.bak_audit_20261125_1939`.

---

## 🧠 Conclusion en une phrase

Oui, il y a un **vrai problème d'extraction**, à **deux niveaux** :
1. **~19 % des « noms » ne sont pas des noms** (fragments d'OCR : n° de ligne, dates, RCCM, téléphones, codes IFU collés).
2. **Les identifiants eux-mêmes sont pollués** (un même IFU/RCCM/téléphone se retrouve sur des entreprises sans rapport), **donc ils ne sont pas fiables comme clé de fusion** au-delà de ce qui a déjà été fait.

---

## 1. 🗑 Qualité des noms — 3 catégories

| Catégorie | Noms | % | Lignes | dont marqués gagnants |
|---|---:|---:|---:|---:|
| 🗑 **Poubelle** (code/date/RCCM/n° ligne, aucun vrai nom) | **2 750** | 10,6 % | 3 459 | **838** |
| 🧽 **Récupérable** (vrai nom + numéro/date collé → à nettoyer) | **2 126** | 8,2 % | 2 885 | **896** |
| ✅ Propre | 21 040 | 81,2 % | 89 458 | — |

**→ ~4 876 noms pollués (19 %), dont ~1 734 marqués attributaires** (ils corrompent
le CRM entreprises, le scoring et le radar).

Exemples **poubelle** : `E2F` · `10 00189449C` · `BF-OUA-01-2023-B13-04116` · `00089340N` · `02 00016026K`
Exemples **récupérable** : `26. Entreprise Kanvuuni 69 31 33 64` → *Entreprise Kanvuuni* ·
`SO.CO.TRA.MO 70416034` → *SO.CO.TRA.MO* · `TPS-BTP BF OUA A 3530` → *TPS-BTP*

---

## 2. 👯 Doublons de la même entité (variantes d'orthographe)

Détection par racine de nom + contenance (ex. `ECODEV` ⊂ `ECODEV INTERNATIONAL`) :

- **2 784 clusters** de noms variants, impliquant **11 601 noms**.
- Réduction possible si on fusionne toutes les variantes : **jusqu'à −8 800 noms**
  → estimation **~17 000 entités réelles** (borne haute — certaines variantes sont
  en fait des entités distinctes).
- Exemples « même racine, à valider » (pas d'identifiant commun) :
  `ECODEV / ECODEV INTERNATIONAL`, `FASO INFORMATIQUE / FASO INGENIERIE / FASO ENERGIES`.

⚠️ Ces fusions **ne peuvent pas être automatiques** : « ECODEV » et « ECODEV
INTERNATIONAL » peuvent être la même société **ou** une filiale distincte. Il faut
une validation (ou une règle métier) cluster par cluster.

---

## 3. 🔴 Pollution des IDENTIFIANTS (pourquoi on ne peut pas fusionner dessus)

| Signal | Nombre | Interprétation |
|---|---:|---|
| **Même téléphone → plusieurs noms** | 3 626 | dont **2 994 sans racine commune** → tél. partagé/erroné (ex. `76910396` sur 16 noms) |
| **Même RCCM → plusieurs noms** | 954 | ex. `BF OUA 01 2023 B 13` sur `LUX TRAVELS` + `PODAM CONSEIL` + `NAWAM` → RCCM générique mal extrait |
| **Même nom → plusieurs IFU** | 744 | ex. `ECOTECH` = 7 IFU, `EBS INFORMATIQUE` = 7 IFU → colonne IFU bruitée |

**Conséquence** : la fusion par IFU **strict** (déjà faite : −2 653 entités) était fiable,
mais aller plus loin en se fiant au téléphone ou au RCCM **fusionnerait des entreprises
différentes**. Ces champs doivent d'abord être **ré-extraits proprement**.

---

## 4. 🎯 Cause racine (côté extraction)

L'extracteur fait **déborder le contenu des colonnes** du tableau des soumissionnaires :
numéros de ligne (`11.`), dates/heures (`15/01/2026 à 09 H 22 mns`), références RCCM
(`BF OUA … B13`), numéros de téléphone et codes IFU atterrissent dans les champs
`nom` / `ifu` / `rccm`. C'est la source commune des 3 problèmes ci-dessus.

---

## 5. ✅ Recommandations (priorité décroissante)

1. **Corriger l'extracteur** (la vraie solution) : parsing strict des colonnes du PV,
   rejet des tokens non-nom (dates, n° de ligne, RCCM, téléphones) hors du champ `nom`.
2. **Nettoyage DB sûr (faisable tout de suite, réversible)** :
   - **Vider** les 2 750 noms « poubelle » (→ NULL ; revue manuelle des 838 marqués gagnants) ;
   - **Détacher** le téléphone/code/date collé des 2 126 noms « récupérables » (regex conservatrice).
3. **NE PAS** fusionner sur téléphone/RCCM (prouvé non fiable). IFU strict : déjà fait.
4. **Variantes (ECODEV…)** : produire la liste des 2 784 clusters comme **worklist** de
   validation humaine, ou appliquer une règle métier validée par toi.
5. Re-ré-extraire les **IFU/montants** manquants ou en conflit.

---

*Scripts (lecture seule) : `audit_ultra.py`, `audit_garbage.py`, `audit_garbage2.py`.
Aucune modification n'a été faite durant cet audit ultra (les corrections de la passe
précédente — conformité, orphelins, fusion IFU — restent en place).*
