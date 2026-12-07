import csv, sqlite3, re, json, unicodedata
from pathlib import Path
src=Path(r'C:\Users\DANIEL\.codex\attachments\6fa57ef7-5a7a-4c1f-b4fd-11c0b653ff3e\Pasted text.txt')
rows=list(csv.DictReader(src.open(encoding='utf-8-sig')))
c=sqlite3.connect('marches_publics_burkina.db')
def norm(s):
    s=unicodedata.normalize('NFKD', s or '').encode('ascii','ignore').decode().upper()
    return re.sub(r'[^A-Z0-9]+','',s)
db={norm(r[0]):r for r in c.execute('select nom_canonique, secteurs_json, nb_soumissions from entreprises')}
out=[]
for row in rows:
    key=norm(row.get('raison_sociale') or row.get('nom_nettoye'))
    hit=db.get(key); sectors=''
    if hit:
        try:
            value=json.loads(hit[1] or '[]'); sectors=', '.join(value) if isinstance(value,list) else str(value)
        except Exception: sectors=hit[1] or ''
    out.append({**row,'secteurs_bd':sectors,'soumissions_bd':hit[2] if hit else '', 'correspondance_bd':'oui' if hit else 'non'})
with open('entreprises_secteurs.csv','w',newline='',encoding='utf-8-sig') as f:
    w=csv.DictWriter(f,fieldnames=list(out[0].keys())); w.writeheader(); w.writerows(out)
print(f'Entreprises fournies: {len(rows)}; correspondances exactes: {sum(x["correspondance_bd"]=="oui" for x in out)}')
for x in out: print(f"{x['raison_sociale']} => {x['secteurs_bd'] or '[aucun secteur dans la BD]'}")
