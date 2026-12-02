# Schéma Cognitif des Variables Découvertes — Communiqués DGCMEF

**Mode d'exploration** : **Cognitif (LLM `nvidia/nemotron-3.5-lightning:free`)** + validation empirique sur 100% du corpus  
**Corpus exploré** : **679 communiqués** en base (`10` analysés en profondeur par le LLM)  
**Synthèse cognitive** : Corpus varié couvrant les types: additif, annulation, communiqué, rectificatif, report de date, décision ARCOP. Enjeux: suivi des délais (prorogation), annulation de procédures, évaluation des offres, identification des lots. Formats: avis, décision, synthèse de résultats.

## 1. Répartition brute des communiqués

| Type brut | Volume |
| :--- | :---: |
| `COMMUNIQUE` | 217 |
| `DECISION_ARCOP` | 205 |
| `RECTIFICATIF` | 202 |
| `REPORT_DE_DATE` | 26 |
| `ANNULATION` | 22 |
| `ADDITIF` | 7 |

## 2. Variables découvertes par l'Agent 2 Cognitif

| Variable | Priorité Alerte | Présence corpus | Rôle pour les alertes | Exemples détectés |
| :--- | :---: | :---: | :--- | :--- |
| `type_communique` | **MOYENNE** | 463/679 (68.2%) | Catégorisation du document | `avis` ; `Communiqué` |
| `titre_original` | **CRITIQUE** | 679/679 (100.0%) | Intitulé de l'avis ou de la décision | `MINISTÈRE DE L’ENSEIGNEMENT SUPERIEUR DE` ; `DEMANDE DE PRIX N°2026-011/MS/SG/SAMU/DG` |
| `institution_emetteur` | **CRITIQUE** | 138/679 (20.3%) | Ministère ou autorité émettrice | `MINISTÈRE DE L’ENSEIGNEMENT SUPERIEUR DE` ; `SAMU/DG/PRCP DU 27 OCTOBRE 2026 POUR LA ` |
| `numero_reference` | **CRITIQUE** | 678/679 (99.9%) | Numéro officiel de l'avis/décision | `DECISION N°2026-` ; `PRIX N°2026-011/` |
| `date_parution` | **HAUTE** | 373/679 (54.9%) | Date de publication du communiqué | `11/09/2026` ; `10/11/2026` |
| `date_echeance` | **CRITIQUE** | 132/679 (19.4%) | Date limite de dépôt des offres | `25/09/2026` ; `02/11/2026` |
| `montant_estime` | **MOYENNE** | 37/679 (5.4%) | Montant prévisionnel en FCFA | `FCFA 4 469 000` ; `10 416 300 FCFA` |
| `montant_gagne` | **HAUTE** | 33/679 (4.9%) | Montant attribué au vainqueur | `10 416 300 FCFA` ; `18 485 558 FCFA` |
| `numero_lot` | **MOYENNE** | 237/679 (34.9%) | Identifiant du lot concerné | `Lot 1` ; `LOT 5` |
| `statut_procedure` | **CRITIQUE** | 320/679 (47.1%) | État actuel (ouvert, annulé, report) | `Ouvert` ; `ouvert` |
| `nombre_plis` | **MOYENNE** | 13/679 (1.9%) | Nombre de soumissions reçues | `09` ; `02` |
| `observations` | **BASSE** | 679/679 (100.0%) | Notes libres sur la conformité | `MINISTÈRE DE L’ENSEIGNEMENT SUPERIEUR DE` ; `DEMANDE DE PRIX N°2026-011/MS/SG/SAMU/DG` |