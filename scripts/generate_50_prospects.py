import csv, random, re
from pathlib import Path

SOURCE = Path('entreprises_secteurs.csv')
OUT_CSV = Path('messages_50_entreprises.csv')
OUT_MD = Path('messages_50_entreprises.md')

with SOURCE.open(encoding='utf-8-sig', newline='') as f:
    rows = list(csv.DictReader(f))

def clean(value):
    return ' '.join((value or '').replace('\uFFFD', '').split()).strip()

btp = [r for r in rows if 'BTP' in (r.get('secteurs_bd') or '') and r.get('correspondance_bd') == 'oui']
other = [r for r in rows if r not in btp]
random.Random(20261205).shuffle(other)
selected = btp[:15] + other[:35]

def salutation(row):
    raw = clean(row.get('prenom'))
    if raw:
        return f"Bonjour {raw}"
    return 'Bonjour'

def evidence(row):
    sector = clean(row.get('secteurs_bd'))
    submissions = clean(row.get('soumissions_bd'))
    if sector and submissions and submissions != '0':
        return f"Nous avons identifié {clean(row.get('raison_sociale'))} dans le domaine {sector}, avec {submissions} participation(s) recensée(s) dans notre base."
    if sector:
        return f"Nous avons identifié {clean(row.get('raison_sociale'))} parmi les entreprises actives dans le domaine {sector} selon les informations de notre base."
    return f"Nous avons identifié {clean(row.get('raison_sociale'))} dans notre base d'entreprises professionnelles."

def message(row, index):
    name = clean(row.get('raison_sociale')) or clean(row.get('nom_nettoye'))
    sector = clean(row.get('secteurs_bd')) or 'votre domaine d’activité'
    return (f"{salutation(row)}, je m’appelle Ayidi Jaciel, promoteur de Veille BF.\n\n"
            f"{evidence(row)} Nous avons retenu votre entreprise dans une sélection de 50 entreprises à qui nous proposons un accès découverte gratuit de 14 jours à Veille BF.\n\n"
            f"Veille BF permet de repérer les appels d’offres correspondant à {sector}, de recevoir des alertes ciblées, de suivre les dates limites et de retrouver rapidement le texte complet des avis. L’accès professionnel coûte normalement 15 000 FCFA par mois ; cette période d’essai vous permet de tester concrètement l’outil, sans engagement.\n\n"
            f"Puis-je vous envoyer votre lien d’activation pour {name} ?\n\n"
            f"Bien cordialement,\nAyidi Jaciel\nPromoteur de Veille BF")

fields = list(rows[0].keys()) + ['segment_selection', 'message_personnalise', 'verification']
with OUT_CSV.open('w', encoding='utf-8-sig', newline='') as f:
    w = csv.DictWriter(f, fieldnames=fields)
    w.writeheader()
    for i, row in enumerate(selected, 1):
        item = dict(row)
        item['segment_selection'] = 'BTP vérifié' if row in btp else 'Autre secteur'
        item['verification'] = 'Secteur BTP présent dans la BD' if row in btp else 'À utiliser selon les données de la BD'
        item['message_personnalise'] = message(row, i)
        w.writerow(item)

with OUT_MD.open('w', encoding='utf-8') as f:
    f.write('# 50 messages personnalisés — Veille BF\n\n')
    f.write('Sélection déterministe : 15 entreprises BTP vérifiées + 35 entreprises d’autres secteurs.\n\n')
    f.write('> Les formulations reposent sur les informations présentes dans la base. Ne pas remplacer ces formulations par une affirmation de performance ou de sélection officielle sans preuve.\n\n')
    for i, row in enumerate(selected, 1):
        f.write(f"## {i}. {clean(row.get('raison_sociale'))}\n\n")
        f.write(f"- Segment : {'BTP vérifié' if row in btp else 'Autre secteur'}\n")
        f.write(f"- Téléphone : {clean(row.get('telephone'))}\n")
        f.write(f"- WhatsApp : {clean(row.get('lien_whatsapp'))}\n\n")
        f.write(message(row, i) + '\n\n')

print(f'Sélection créée : {len(selected)} entreprises dont {len(btp[:15])} BTP vérifiées.')
print(f'Fichiers : {OUT_CSV} et {OUT_MD}')
