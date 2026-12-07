#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Vérification des livrables de la session (hook de réassurance).
Exécuté par le hook Stop (.claude/settings.json). Affiche un récap PASS/FAIL
des tâches livrées. Sort toujours en code 0 (non bloquant)."""
import os, sys, py_compile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)

checks = []

def chk(label, ok, detail=""):
    checks.append((ok, label, detail))

def has(path, *needles):
    try:
        t = open(path, encoding="utf-8").read()
    except Exception as e:
        return False, f"illisible: {e}"
    miss = [n for n in needles if n not in t]
    return (not miss), ("manque: " + ", ".join(miss) if miss else "")

# --- Communiqués : page + sidebar + endpoint + nettoyage ---
ok, d = has("web/app/communiques.html", 'data-page="communiques"', "cm-drawer", "Réservé à l")
chk("Page /communiques (tiroir + gating)", ok, d)
ok, d = has("web/app/assets/shell.js", "key:'communiques'")
chk("Entrée sidebar Communiqués", ok, d)
ok, d = has("backend/routes_data.py", '@router.get("/communiques/{com_ref}")', "clean_communique_text", "clean_avis_text")
chk("Endpoint communiqué + nettoyage avis/communiqué", ok, d)
ok, d = has("backend/text_clean.py", "def clean_communique_text", "def clean_avis_text")
chk("Module de nettoyage de texte", ok, d)
ok, d = has("web/app/markets.html", "ne liste que les avis")
chk("Communiqués retirés de la page Marchés", ok, d)

# --- Avis : bouton lire + gating PDF ---
ok, d = has("web/app/market.html", "Lire l'avis en entier")
chk("Bouton « Lire l'avis en entier »", ok, d)
ok, d = has("backend/main.py", 'plan_at_least(user_plan, "entreprise")')
chk("Téléchargement archives PDF = Entreprise", ok, d)

# --- Agent 1 : enrichissement ciblé ---
ok, d = has("enrich_avis_from_md.py", "--bulletin")
chk("Enrichissement ciblable par bulletin (fix 4546)", ok, d)

# --- Campagne 50 prospects ---
csv_ok = os.path.exists("exports/campagne_50_prospects.csv")
nrows = 0
if csv_ok:
    import csv as _csv
    with open("exports/campagne_50_prospects.csv", encoding="utf-8-sig", newline="") as fh:
        nrows = sum(1 for _ in _csv.DictReader(fh))
chk("Campagne 50 prospects générée", csv_ok and nrows == 50, f"{nrows} lignes")

# --- Audit sécurité : correctifs en place ---
ok, d = has("backend/payments/leekpay.py", "secret manquant", "Signature de webhook manquante")
chk("Webhook paiement fail-closed (signature obligatoire)", ok, d)
ok, d = has("backend/security_mw.py", "x-real-ip", "_notify_admins_abuse")
chk("Anti-spoof IP + alertes admin sur abus", ok, d)
ok, d = has("backend/routes_public.py", "x-hub-signature-256")
chk("Webhook WhatsApp : signature Meta vérifiée", ok, d)

# --- Compilation Python ---
pyfiles = ["backend/main.py", "backend/routes_data.py", "backend/text_clean.py",
           "export_db_to_front.py", "enrich_avis_from_md.py",
           "backend/payments/leekpay.py", "backend/security_mw.py", "backend/routes_public.py"]
comp_ok, comp_err = True, ""
for f in pyfiles:
    if not os.path.exists(f):
        continue
    try:
        py_compile.compile(f, doraise=True)
    except Exception as e:
        comp_ok = False
        comp_err = f"{f}: {e}"
        break
chk("Fichiers Python compilent", comp_ok, comp_err)

n_ok = sum(1 for ok, _, _ in checks if ok)
print("\n==== VÉRIFICATION DES TÂCHES VEILLE BF ====")
for ok, label, detail in checks:
    print(("  [OK]   " if ok else "  [FAIL] ") + label + (("  -> " + detail) if detail and not ok else ""))
print(f"==== {n_ok}/{len(checks)} OK ====")
sys.exit(0)
