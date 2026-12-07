# -*- coding: utf-8 -*-
"""Sélectionne 50 entreprises (20 BTP + 30 autres) parmi celles ayant un WhatsApp
et génère un message de prospection personnalisé (essai 14 jours Veille BF).
Entrée : entreprises_secteurs.csv. Sorties : exports/campagne_50_prospects.{csv,md}."""
import csv, re, os

os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = "entreprises_secteurs.csv"
OUT_CSV = "exports/campagne_50_prospects.csv"
OUT_MD = "exports/campagne_50_prospects.md"

PROMOTEUR = "Ayedji Jaciel Léonce"

BTP_KW = re.compile(r"\b(BTP|CONSTRUCTION|G[EÉ]NIE\s*CIVIL|B[AÂ]TIMENT|TRAVAUX|ENTREPRISE\s+G[EÉ]N[EÉ]RALE|TP\b|VRD|ROUTE|OUVRAGE)\b", re.I)

def clean_name(r):
    n = (r.get("raison_sociale") or "").strip()
    if len(n) < 3:
        n = (r.get("nom_nettoye") or "").strip()
    # couper les queues de numéros / "Tél"
    n = re.split(r"\b(?:T[EÉ]L|Tel|CONTACT|WHATSAPP|N[°o])\b", n, 1, re.I)[0]
    n = re.sub(r"[\s;:,\-]*\d[\d\s/.]{5,}.*$", "", n)  # tail de chiffres (tel)
    n = re.sub(r"\s{2,}", " ", n).strip(" .;,-")
    return n or (r.get("nom_nettoye") or "Entreprise").strip()

def contact_name(r):
    p = (r.get("prenom") or "").strip()
    f = (r.get("nom_famille") or "").strip()
    full = (p + " " + f).strip()
    if not full:
        return ""
    # Title-case propre (garde les sigles courts en majuscules)
    return " ".join(w.capitalize() if len(w) > 3 else w.title() for w in full.split())

def first_sector(r):
    s = (r.get("secteurs_bd") or "").strip()
    if not s or s.upper() == "INCONNU":
        return ""
    return s.split(",")[0].strip()

def is_btp(r, name):
    return "BTP" in (r.get("secteurs_bd") or "").upper() or bool(BTP_KW.search(name))

def soum(r):
    try:
        return int(float((r.get("soumissions_bd") or "0").strip() or 0))
    except Exception:
        return 0

def build_message(name, contact, sector, ville, n):
    hi = f"Bonjour {contact} 👋" if contact else "Bonjour 👋"
    sect_txt = f" active dans le secteur « {sector} »" if sector else ""
    ville_txt = f" à {ville}" if ville and ville.strip() else ""
    if n >= 2:
        perf = f"Nous avons relevé que *{name}* a déjà participé à *{n} appels d'offres* publics — ce dynamisme nous a marqués."
    elif n == 1:
        perf = f"Nous avons relevé que *{name}* a déjà soumissionné à un appel d'offres public — une démarche que nous saluons."
    else:
        perf = f"Nous suivons les entreprises burkinabè{sect_txt} les plus sérieuses, et *{name}* en fait partie."
    return (
        f"{hi}\n\n"
        f"Je m'appelle {PROMOTEUR}, promoteur de *Veille BF (VBF)*.\n\n"
        f"Nous avons identifié votre entreprise *{name}*{sect_txt}{ville_txt}. {perf}\n\n"
        f"C'est pourquoi *{name}* fait partie des entreprises retenues pour tester en avant-première *Veille BF* : "
        f"la plateforme qui détecte, score et vous alerte en temps réel sur *tous les marchés publics du Burkina* "
        f"adaptés à votre activité — avant vos concurrents, avec le texte intégral des avis et les résultats d'attribution.\n\n"
        f"Je vous offre un *essai gratuit de 14 jours*, sans engagement, pour booster vos soumissions.\n\n"
        f"Intéressé(e) ? Répondez simplement « *OUI* » et je vous ouvre votre accès aujourd'hui. 🚀"
    )

with open(SRC, encoding="utf-8-sig", newline="") as fh:
    rows = [r for r in csv.DictReader(fh) if (r.get("whatsapp") or "").strip()]

seen = set()
for r in rows:
    r["_name"] = clean_name(r)
    r["_soum"] = soum(r)

# dédup par nom nettoyé
uniq = []
for r in sorted(rows, key=lambda x: -x["_soum"]):
    key = r["_name"].upper()[:28]
    if key in seen:
        continue
    seen.add(key)
    uniq.append(r)

btp = [r for r in uniq if is_btp(r, r["_name"])]
autres = [r for r in uniq if r not in btp]

sel_btp = btp[:20]
# compléter à 50 avec des "autres" variés (déjà triés par soumissions desc)
sel_autres = autres[: (50 - len(sel_btp))]
selection = sel_btp + sel_autres

rows_out = []
for r in selection:
    name = r["_name"]
    contact = contact_name(r)
    sector = first_sector(r)
    ville = (r.get("ville") or "").strip()
    n = r["_soum"]
    msg = build_message(name, contact, sector, ville, n)
    rows_out.append({
        "entreprise": name,
        "contact": contact,
        "whatsapp": (r.get("whatsapp") or "").strip(),
        "lien_whatsapp": (r.get("lien_whatsapp") or "").strip(),
        "secteur": sector or "—",
        "categorie": "BTP" if r in sel_btp else "Autre",
        "ville": ville,
        "soumissions": n,
        "message": msg,
    })

os.makedirs("exports", exist_ok=True)
with open(OUT_CSV, "w", encoding="utf-8-sig", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows_out[0].keys()))
    w.writeheader()
    for ro in rows_out:
        w.writerow(ro)

with open(OUT_MD, "w", encoding="utf-8") as fh:
    fh.write("# Campagne prospection WhatsApp — 50 entreprises · Veille BF\n\n")
    fh.write(f"Promoteur : **{PROMOTEUR}** · Essai gratuit 14 jours · {len(rows_out)} entreprises "
             f"({len(sel_btp)} BTP + {len(sel_autres)} autres)\n\n")
    for i, ro in enumerate(rows_out, 1):
        fh.write(f"## {i}. {ro['entreprise']}  _({ro['categorie']} · {ro['secteur']} · {ro['soumissions']} soumission(s))_\n")
        fh.write(f"**Contact :** {ro['contact'] or '—'}  ·  **WhatsApp :** {ro['whatsapp']}  ·  {ro['lien_whatsapp']}\n\n")
        fh.write("```\n" + ro["message"] + "\n```\n\n")

btp_found = len(btp)
print(f"Sélection: {len(rows_out)} (BTP taggés/détectés dispo={btp_found}, retenus BTP={len(sel_btp)}, autres={len(sel_autres)})")
print("Fichiers:", OUT_CSV, "|", OUT_MD)
# aperçu secteurs de la sélection (sans numéros)
import collections
print("Secteurs sélection:", dict(collections.Counter(ro["secteur"] for ro in rows_out)))
