#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sector_classifier.py
====================
Moteur de classification sectorielle métier pour les marchés publics du Burkina Faso.
Utilisé pour déterminer automatiquement le secteur d'activité métier lors de l'extraction
et du chargement des annonces (DGCMEF).
"""

import re
import unicodedata
from typing import Optional

def normalize_text(text: Optional[str]) -> str:
    if not text:
        return ""
    s = str(text).replace("œ", "oe").replace("Œ", "OE").replace("æ", "ae").replace("Æ", "AE")
    s = unicodedata.normalize('NFD', s)
    s = ''.join(c for c in s if unicodedata.category(c) != 'Mn')
    s = re.sub(r"[\u2019']", " ", s)
    return re.sub(r"\s+", " ", s).lower()

SECTOR_CONFIG = [
    {
        "name": "Informatique & Télécoms",
        "patterns": [
            r'informatique', r'ordinateur', r'serveur', r'logiciel', r'licence',
            r'fibre optique', r't[eé]l[eé]com', r'portail web', r'site web',
            r'application(?:s)?\s+(?:web|full\s+web|mobile|informatique|m[eé]tier)',
            r'full\s+web', r'progiciel', r'oracle', r'e-business', r'plateforme\s+(?:web|num[eé]rique|digitale)',
            r'autocommutateur', r'ipbx', r'maintenance\s+[eé]volutive', r'agent\s+conversationnel',
            r'internet\s+haut\s+d[eé]bit', r'[eé]quipements?\s+actifs?\s+r[eé]seaux?',
            r'switches?', r'visioconf[eé]rence', r'chatbot', r'vid[eé]oprojecteurs?', r'[eé]crans?\s+led',
            r'r[eé]seau local', r'interconnexion', r'imprimante', r'scanner',
            r'photocopieur', r'consommables? informatiques?', r'cybers[eé]curit[eé]',
            r'radiocommunication', r'biom[eé]tri', r'mat[eé]riel informatique',
            r'arcep', r'antenne samu', r'syst[eè]me int[eé]gr[eé]', r'digitalisation'
        ]
    },
    {
        "name": "Eau, Forages & Assainissement",
        "patterns": [
            r'forage', r'ch[aâ]teau d[\'’]eau', r'bornes? fontaines?', r'aepps',
            r'adduction d[\'’]eau', r'hydraulique', r'assainissement', r'latrine',
            r'motricit[eé] humaine', r'pompage', r'plomberie sanitaire', r'dalot',
            r'caniveau', r'bassin hydrographique', r'[eé]lectropompes?\s+immerg[eé]es?',
            r'stations?\s+hydrom[eé]triques?', r'canaux\s+tertiaires?'
        ]
    },
    {
        "name": "Énergie & Électricité",
        "patterns": [
            r'[eé]lectricit[eé]', r'[eé]lectrique', r'[eé]lectrification',
            r'transformateur', r'lampadaires? solaire', r'photovolta[iï]que',
            r'kits?\s+(?:d[\'’]installation\s+)?solaires?', r'lampes?\s+solaires?',
            r'[eé]clairage\s+(?:par\s+[eé]nergie\s+)?solaire', r'onduleurs?',
            r'centrales?\s+thermiques?', r'batteries?.*ups',
            r'groupes? [eé]lectrog[eè]ne', r'compteurs? d[\'’][eé]nergie',
            r'lignes? [eé]lectrique', r'c[aâ]bles? [eé]lectrique', r'[eé]clairage public',
            r'sonabel'
        ]
    },
    {
        "name": "Santé, Médical & Pharmacie",
        "patterns": [
            r'm[eé]dica[ulx]', r'm[eé]dico[- ]techniques?', r'm[eé]dicament', r'r[eé]actif', r'seringue',
            r'hospitali[eé]r', r'biom[eé]dical', r'pansement', r'laboratoire',
            r'radiologie', r'soins', r'vaccin', r'ophtalmo', r'pharmacie', r'pharmaceutiques?',
            r'banque\s+de\s+sang', r'chirurgie', r'stomatologie', r'fibroscopie', r'spirom[eé]trie',
            r'ost[eé]osynth[eè]se', r'fil\s+de\s+suture', r'cytog[eé]n[eé]tique', r'histo[- ]embriologie',
            r'matern[eé]t[eé]', r'csps', r'sant[eé]', r'cameg', r'chru', r'chup', r'samu'
        ]
    },
    {
        "name": "Véhicules, Transports & Hydrocarbures",
        "patterns": [
            r'mat[eé]riels? roulant', r'v[eé]hicule', r'motos?\b', r'pneumatique',
            r'pi[eè]ces? de rechange', r'vidange', r'engins? tp', r'camion',
            r'ambulance', r'carburant', r'hydrocarbure', r'p[eé]troli[eè]r',
            r'parc\s+automobile', r'billets?\s+d[\'’]avion', r'titres?\s+de\s+transport', r'combustible\s+hfo',
            r'sonabhy', r'ccva', r'mat[eé]riel de transport'
        ]
    },
    {
        "name": "Gardiennage & Sécurité",
        "patterns": [
            r'gardiennage', r't[eé]l[eé]surveillance', r'vid[eé]osurveillance',
            r'surveillance\s+(?:des\s+locaux|et\s+gardiennage|electronique)',
            r's[eé]curit[eé]\s+(?:incendie|des\s+locaux|et\s+gardiennage|du\s+b[aâ]timent)',
            r'mat[eé]riels?\s+de\s+s[eé]curit[eé]', r'contr[oô]le\s+d[\'’]acc[eè]s',
            r'vigiles?', r'extincteur', r's[eé]curisation'
        ]
    },
    {
        "name": "Mobilier & Fournitures de Bureau",
        "patterns": [
            r'fournitures? de bureau', r'mobiliers? de bureau', r'tables?[- ]bancs?',
            r'mobiliers? scolaire', r'mobiliers? de logement', r'mobiliers? d[\'’]exposition',
            r'registres?', r'papiers? rame', r'cartouches?',
            r'kits?\s+scolaires?', r'mat[eé]riels?\s+didactiques?', r'consommables?\s+scolaires?',
            r'imprim[eé]s?\s+administratifs?',
            r'mat[eé]riels? de bureau', r'consommables? de bureau', r'fournitures? scolaires?'
        ]
    },
    {
        "name": "Restauration & Événementiel",
        "patterns": [
            r'restauration', r'pause[- ]caf[eé]', r'pause[- ]d[eé]jeuner',
            r'repas', r'vivres', r'denr[eé]es? alimentaire', r'produits?\s+alimentaires?',
            r'cantine', r'caf[eé]t[eé]ria', r'd[eé]jeuner', r'chapiteaux', r'[eé]v[eè]nementiels?',
            r'h[eé]bergement', r'traiteur', r'pause'
        ]
    },
    {
        "name": "Agriculture, Élevage & Forêt",
        "patterns": [
            r'semence', r'engrais', r'intrants? agricole', r'agricole',
            r'motoculteurs?', r'kits?\s+fourragers?', r'poissons?\s+et\s+volailles?',
            r'ins[eé]mination\s+artificielle', r'mini[- ]laiteries?', r'dabas',
            r'pastoral', r'b[eé]tail', r'v[eé]t[eé]rinaire', r'reboisement',
            r'environnement', r'for[eê]t', r'p[eê]che', r'am[eé]nagement hydro[- ]agricole',
            r'jardinage', r'apiculture', r'd[eé]chets? solides?'
        ]
    },
    {
        "name": "BTP, Génie Civil & Construction",
        "patterns": [
            r'construction', r'r[eé]habilitation', r'b[aâ]timent', r'mur de cl[oô]ture',
            r'pavage', r'voirie', r'hangar', r'terrassement', r'boutique',
            r'piste', r'am[eé]nagement', r'g[eé]nie civil', r'[eé]tanch[eé]it[eé]',
            r'peinture', r'r[eé]fection', r'auberge', r'salles? de classe',
            r'travaux de', r'travaux'
        ]
    },
    {
        "name": "Études, Audit & Conseil",
        "patterns": [
            r'[eé]tudes?', r'ma[iî]trise d[\'’]oeuvre', r'audit', r'contr[oô]le technique',
            r'formation', r'renforcement de capacit[eé]', r'commissariat aux comptes',
            r'consultant', r'diagnostic', r'[eé]valuation', r'[eé]laboration',
            r'assistance technique', r'suivi[- ]contr[oô]le', r'architecture'
        ]
    },
    {
        "name": "Agréments & Répertoires Fournisseurs",
        "patterns": [
            r'base de donn[eé]es? de fournisseurs', r'r[eé]pertoire des? prestataires',
            r'r[eé]pertoire de fournisseurs', r'constitution d[\'’]une liste de candidats',
            r'candidats potentiels', r'manifestation d[\'’]int[eé]r[eê]t pour la constitution'
        ]
    }
]

LISTE_SECTEURS = [
    "BTP, Génie Civil & Construction",
    "Services Généraux & Divers",
    "Santé, Médical & Pharmacie",
    "Eau, Forages & Assainissement",
    "Informatique & Télécoms",
    "Véhicules, Transports & Hydrocarbures",
    "Énergie & Électricité",
    "Mobilier & Fournitures de Bureau",
    "Agréments & Répertoires Fournisseurs",
    "Gardiennage & Sécurité",
    "Études, Audit & Conseil",
    "Agriculture, Élevage & Forêt",
    "Restauration & Événementiel"
]

def classify_sector(objet: Optional[str], categorie: Optional[str] = None, autorite: Optional[str] = None) -> str:
    """
    Règle de classification d'un marché public par secteur d'activité métier,
    basée sur l'objet réel de la commande (sans biais par le sigle de l'autorité).
    """
    norm_title = normalize_text(objet or "")

    # Les études, missions d'architecture et de conseil restent intellectuelles,
    # même lorsque le projet concerne une construction ou l'informatique.
    if re.search(r'\b(?:etude|etudes|cabinet d architecture|maitrise d oeuvre|consultant|audit|diagnostic|assistance technique|evaluation)\b', norm_title):
        return next(s["name"] for s in SECTOR_CONFIG if "Audit" in s["name"])

    # Priorité 0 : l'action principale prime sur les mots secondaires.
    # Exemple : « construction d'un bâtiment pour une entreprise informatique »
    # reste du BTP ; le bénéficiaire ne doit pas déterminer le secteur.
    if re.search(r'\b(?:construction|reconstruction|rehabilitation|refection|renforcement|amenagement|pavage|voirie|terrassement|mur de cloture|salles? de classe|travaux de)\b', norm_title):
        if not re.search(r'\b(?:construction|developpement|maintenance|acquisition|fourniture)\s+(?:de\s+)?(?:logiciels?|applications?|plateformes?|solutions?\s+informatiques?)\b', norm_title):
            if not re.search(r'\b(?:forage|chateau d eau|adduction d eau|hydraulique|assainissement|latrine|caniveau|electrification|ligne electrique|solaire|photovoltaique)\b', norm_title):
                return next(s["name"] for s in SECTOR_CONFIG if s["name"].startswith("BTP,"))

    # Règle 0a : Répertoires & bases de données de fournisseurs/prestataires
    if re.search(r'\b(?:base de donn[eé]es? (?:compl[eé]mentaire )?des? fournisseurs|r[eé]pertoire des? (?:fournisseurs|prestataires)|liste de (?:candidats|fournisseurs|prestataires))', norm_title):
        return "Agréments & Répertoires Fournisseurs"

    # Règle 0b : Nettoyage / entretien courant des locaux (avant BTP pour éviter le faux positif 'bâtiment')
    if re.search(r'\b(?:nettoyage|salubrit[eé])\b', norm_title) and not re.search(r'\b(?:construction|r[eé]habilitation|r[eé]fection|curage)\b', norm_title):
        return "Services Généraux & Divers"

    # Règle 0c : Travaux de BTP explicites (avant 'hébergement' dans Restauration ou 'contrôle/surveillance/sécurisation' dans Gardiennage)
    if re.search(r'\b(?:travaux de construction|travaux d[\'’]ach[eè]vement|travaux de r[eé]habilitation|travaux de r[eé]fection|travaux d[\'’]installation de gardes? corps|travaux de pose|travaux de s[eé]curisation|pose de balises|mur de cl[oô]ture|salles? de classe)\b', norm_title):
        if not re.search(r'\b(?:forage|ch[aâ]teau d[\'’]eau|adduction d[\'’]eau|hydraulique|assainissement|latrine)\b', norm_title):
            if not re.search(r'\b(?:[eé]lectrification|ligne [eé]lectrique|solaire|photovolta[iï]que)\b', norm_title):
                return "BTP, Génie Civil & Construction"

    # Règle 0d : Clôture de forêts/pépinières ou géotextile (éviter faux positifs Gardiennage/Restauration)
    if re.search(r'\b(?:for[eê]ts? villageoises?|p[eé]pini[eè]res?|g[eé]otextile)\b', norm_title):
        return "Agriculture, Élevage & Forêt"

    # Priorité 1 : Mots-clés discriminants dans l'objet (en excluant les sigles d'autorités comme sonabel/sonabhy/cameg/chru/chup/ccva/arcep)
    _AUTH_ONLY = {r'sonabel', r'sonabhy', r'ccva', r'cameg', r'chru', r'chup', r'arcep', r'samu'}
    for sec in SECTOR_CONFIG:
        for p in sec["patterns"]:
            if p in _AUTH_ONLY:
                continue
            p_norm = p.replace(r"[\'’]", r"[\s'’]")
            if re.search(r'\b' + p_norm, norm_title):
                return sec["name"]

    # Priorité 2 : Catégorie officielle si l'objet seul n'a rien donné
    norm_cat = normalize_text(categorie or "")
    if re.search(r'\btravaux\b', norm_cat):
        return "BTP, Génie Civil & Construction"
    if re.search(r'\bprestations? intellectuelles?\b', norm_cat):
        return "Études, Audit & Conseil"

    return "Services Généraux & Divers"
