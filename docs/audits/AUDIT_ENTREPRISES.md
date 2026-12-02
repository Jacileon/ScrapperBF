# Corrections des résultats + Audit du référentiel entreprises

> ⚠️ **Sauvegarde avant toute écriture** : `marches_publics_burkina.db.bak_audit_20261125_1939`
> (92 Mo, snapshot cohérent). Pour tout annuler : remplacer la base par cette sauvegarde.

---

## Partie A — Corrections appliquées aux tables de résultats ✅

Seules les anomalies **déterministes** ont été corrigées (aucune donnée inventée).

| Correction | Lignes |
|---|---:|
| `conformite` normalisée (`Conforme` / `Non conforme` / `Retenu` / `Non retenu`) | ~58 500 |
| `nom_canonique` parasites (`NON`, `OUI`, `NEANT`…) → NULL | 15 |
| Soumissionnaires **orphelins** supprimés (résultat parent inexistant) | 276 |
| Lots **orphelins** supprimés | 21 |
| Lots `infructueux=1` AVEC gagnant nommé + montant → `infructueux=0` | 19 |
| Attributaires « non conforme » retirés (quand un gagnant conforme existe sur le lot) | 187 |
| `nombre_lots` recalculé = nombre réel de lots | 40 |
| Lots classiques sur-attribués (>5 gagnants) → `audit_statut='A_VERIFIER'` | 97 |

**Contrôle post-correction** : orphelins = 0, noms parasites = 0, `nombre_lots` incohérents = 0. ✅

### Cas volontairement NON corrigés (ambigus — revue humaine requise)
- **1** lot infructueux avec un nom de gagnant mais **sans montant**.
- **2** lots infructueux avec un montant mais **sans nom** de gagnant.
- **3** lots dont le **seul** attributaire est « non conforme » (impossible de choisir un autre gagnant sans l'inventer).
- **431** attributaires avec un **rang ≠ 1** (souvent multi-lots légitimes — à échantillonner).
- **~1 439** lots classiques **sans gagnant** et **1 452** lots **sans montant** → données manquantes à la source, à **ré-extraire** (impossible à fabriquer).

---

## Partie B — Audit du référentiel entreprises

Référentiel = `resultats_soumissionnaires` agrégé. **95 817 lignes** →
**28 569 entreprises distinctes** (avant consolidation).

### 🔴 Identité & doublons
| Constat | Nombre |
|---|---:|
| **Même IFU → plusieurs orthographes de nom** (une entité fragmentée) | **2 206** *(jusqu'à 18 variantes)* |
| **Même nom → plusieurs IFU** (IFU douteux / homonymes) | 1 044 *(ex. ECOTECH : 13 IFU)* |
| Groupes de **noms quasi-identiques sans IFU** (ponctuation/espaces) | 823 *(ex. `A.M.P.S.` ≈ `A M.P.S`)* |
| Noms purement numériques | 454 |
| Noms > 90 caractères (2 entités fusionnées dans un champ) | 442 |
| Valeurs IFU au format invalide | 0 ✅ |

### 🟠 Complétude des contacts
| Champ | Couverture |
|---|---:|
| **Gagnants sans AUCUN contact** (ifu/rccm/tel/email) | **3 009 (19,7 %)** |
| IFU renseigné | 40,0 % |
| Téléphone | 54,0 % |
| **Email** | **0,6 %** |

### 🟠 Cohérence économique
- **14 456** entrées gagnantes avec **montant toujours NULL** → le montant d'attribution n'a pas été capté (ré-extraction).

---

## Partie C — Consolidation entreprises appliquée ✅

**Fusion fiable sur l'IFU** (clé légale) : pour chaque IFU portant plusieurs noms,
toutes les lignes reçoivent l'orthographe la plus fréquente.

- **2 206** groupes d'IFU consolidés · **8 162** lignes ré-étiquetées.
- Entreprises distinctes : **28 569 → 25 916** (−2 653).
- IFU encore multi-noms après fusion : **0** ✅

---

## Partie D — Reste à faire (recommandé, non fait car plus risqué)

1. **Déduplication floue des 823 groupes de noms sans IFU** (normaliser ponctuation,
   espaces, suffixes `SARL/SA/ETS`) — gagne encore ~800 entités mais demande une règle
   validée pour éviter les faux positifs.
2. **1 044 noms → multi-IFU** : vérifier les IFU (erreurs OCR probables) avant de s'y fier.
3. **Compléter les contacts** (email à 0,6 %, 19,7 % de gagnants sans contact).
4. **Ré-extraire** les 14 456 montants d'attribution manquants et les ~1 439 gagnants manquants.
5. **Améliorer le matching résultat → avis** (2,8 % aujourd'hui) via `reference_normalisee`.
6. Revue manuelle des 6 cas ambigus + 431 rang>1 + 97 lots `A_VERIFIER`.

---

*Scripts (lecture puis écriture) : `scratchpad/audit_resultats.py`, `corrige_resultats.py`,
`audit_entreprises.py`, `merge_entreprises.py`. Restauration : sauvegarde `.bak_audit_20261125_1939`.*
