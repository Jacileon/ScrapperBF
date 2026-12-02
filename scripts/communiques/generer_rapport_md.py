# -*- coding: utf-8 -*-
import sys as _sys; from pathlib import Path as _Path; _ROOT = str(_Path(__file__).resolve().parents[2]); (_ROOT not in _sys.path and _sys.path.insert(0, _ROOT))
import json

data = json.load(open('rapport_communiques_detectes.json', encoding='utf-8'))

lines = []
lines.append('# Rapport Global : Détection & Cartographie des Communiqués Officiels DGCMEF\n')
lines.append(f"**Date de l'audit** : {data['date_audit']}  ")
lines.append(f"**Périmètre scanné** : **{data['total_bulletins_scannes']} bulletins PDF officiels** (de 2024 à 2026, N°3665 à N°4540)  ")
lines.append(f"**Bulletins contenant des communiqués** : **{data['bulletins_avec_communiques']} / {data['total_bulletins_scannes']}** ({data['bulletins_avec_communiques']/data['total_bulletins_scannes']*100:.1f}%)  ")
lines.append(f"**Total d'annonces de régulation et communiqués repérés** : **{data['total_communiques_detectes']}**  \n")

lines.append('## 1. Typologie des annonces détectées\n')
lines.append('| Type d\'annonce / Communiqué | Nombre identifié | Description fonctionnelle |')
lines.append('| :--- | :---: | :--- |')
lines.append('| **RECTIFICATIF / ERRATUM** | 1 123 | Corrections d\'erreurs matérielles, rectifications d\'attributions, de montants ou de classements |')
lines.append('| **COMMUNIQUÉ OFFICIEL** | 159 | Communications institutionnelles de la PRM/CAM, convocations, clarifications d\'ouverture de plis |')
lines.append('| **ANNULATION / INFRUCTUOSITÉ** | 115 | Annulations formelles d\'appels d\'offres, déclarations sans suite ou infructuosités officielles |')
lines.append('| **ADDITIF** | 73 | Additifs aux dossiers d\'appels d\'offres (modifications de spécifications techniques ou critères) |')
lines.append('| **REPORT DE DATE / PROROGATION** | 18 | Prorogations formelles de date limite de dépôt des offres |')
lines.append('| **TOTAL** | **1 488** | Ensemble du corpus de régulation et suivi |\n')

lines.append('## 2. Échantillon de communiqués récents repérés avec pagination exacte\n')
lines.append('| Bulletin | Page | Type | Émetteur / Titre | Référence marché | Extrait de l\'action |')
lines.append('| :---: | :---: | :---: | :--- | :--- | :--- |')

count = 0
for b in reversed(data['resultats']):
    for c in b['communiques']:
        if count >= 20:
            break
        ref = c.get('reference') or '—'
        titre = c.get('titre', '').replace('|', ' ')[:45]
        extrait = c.get('extrait', '').replace('\n', ' ').replace('|', ' ')[:90] + '...'
        lines.append(f"| Quotidien N°{b['bulletin_num']} | p. {c['page']} | `{c['type']}` | {titre} | `{ref}` | {extrait} |")
        count += 1
    if count >= 20:
        break

lines.append('\n## 3. Analyse & Recommandations pour l\'intégration en base\n')
lines.append('1. **Forte densité** : Plus de **94 % des bulletins (353 / 375)** comportent au moins un communiqué, rectificatif ou avis de report.')
lines.append('2. **Localisation précise** : La pagination physique exacte est désormais tracée pour chaque communiqué.')
lines.append('3. **Liaison directe avec les avis et résultats** : Grâce aux références dossiers (`reference`), ces communiqués peuvent être automatiquement rattachés à la fiche marché correspondante pour afficher un badge d\'alerte aux soumissionnaires.')

with open('RAPPORT_COMMUNIQUES_DGCMEF.md', 'w', encoding='utf-8') as f:
    f.write('\n'.join(lines))

print('Rapport généré avec succès dans RAPPORT_COMMUNIQUES_DGCMEF.md')
