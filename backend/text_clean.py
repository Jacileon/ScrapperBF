# -*- coding: utf-8 -*-
"""
backend/text_clean.py
=====================
Nettoyage des textes extraits de PDF (communiqués, avis) : les extractions
produisent des retours à la ligne « durs » (wrap PDF) et des espaces multiples
qui rendent le texte incohérent à l'affichage. Ce module ré-assemble les lignes
d'un même paragraphe, sans jamais réécrire le contenu (opération réversible côté
affichage, la source en base reste intacte).
"""

from __future__ import annotations

import re

_SENT_END = (".", ":", ";", "!", "?", "…", ")")
_BULLET = re.compile(r"^\s*(?:[-•*]|\d{1,2}[.\)]|[a-z]\)|[IVX]+[.\)])\s+", re.I)

# Étiquette « Libellé : … » en début de ligne (ex. « Financement : », « Montant
# Prévisionnel : », « Date de dépouillement : »). Une telle ligne est une
# information autonome : on ne doit JAMAIS l'agglutiner à la ligne précédente.
_LABEL = re.compile(r"^[^:\n]{1,34}:\s")

# Pied de page des bulletins du Quotidien — bruit machine à retirer de l'affichage.
# Chaque bas de page contient DEUX lignes « N°… – <date> » superposées (une ligne
# template figée en 2024 + la vraie, qui varie selon le PDF et finit souvent par un
# n° de page), puis une ligne d'URLs officielles. On les supprime du texte rendu.
#   N°3827 – lundi 04 Mars 2024
#   N° 4538 – Mardi 24 novembre 2026 82
#   www.dgcmef.gov.bf www.finances.gov.bf
# On exige un MOIS EN TOUTES LETTRES pour ne jamais confondre avec une vraie ligne
# de référence à date numérique (ex. « … N° 4489 – mercredi 16/09/2026 »).
_MONTHS_RE = (r"(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|"
              r"septembre|octobre|novembre|d[ée]cembre)")
_WEEKDAYS_RE = r"(?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)"
# Fragment « N° <num> – <jour?> <date en toutes lettres> <page?> » : une réf de
# bas de page. Répété, car le PDF superpose souvent la ligne template (année
# 2024) ET la vraie sur la même ligne, parfois suivies des URLs officielles.
_FOOT_REF = (r"N\s*[°ºo]?\s*\d{3,5}\s*[–—\-]\s*"
             r"(?:" + _WEEKDAYS_RE + r"\s+)?"
             r"\d{1,2}\s+" + _MONTHS_RE + r"\s+\d{4}"
             r"(?:\s+\d{1,4})?\s*")
_FOOT_URLS = r"(?:(?:https?://)?(?:www\.)?(?:dgcmef|finances)\.gov\.bf\s*)*"
# Ligne de pied de page : une ou plusieurs réfs, éventuellement suivies des URLs
# (collées sur la même ligne). Le mois EN TOUTES LETTRES protège les vraies
# références à date numérique (ex. « … N° 4489 – mercredi 16/09/2026 »).
_FOOTER_BULLETIN = re.compile(r"^(?:" + _FOOT_REF + r")+" + _FOOT_URLS + r"$", re.I)
# Ligne faite UNIQUEMENT d'URLs officielles du pied de page (bare « www.… »,
# sans schéma). On n'inclut PAS « http://… » : une URL http isolée est en général
# du contenu rédactionnel de l'avis, pas le pied de page.
_FOOTER_URL = re.compile(
    r"^(?:www\.)?(?:dgcmef|finances)\.gov\.bf"
    r"(?:\s+(?:www\.)?(?:dgcmef|finances)\.gov\.bf)*\s*$",
    re.I,
)


def _is_footer_noise(ln: str) -> bool:
    """Vrai si la ligne est un artefact de pied de page de bulletin (ligne de
    numéro/date du Quotidien, template 2024 inclus, ou ligne d'URLs officielles)."""
    return bool(_FOOTER_BULLETIN.match(ln) or _FOOTER_URL.match(ln))


def _is_wrap_continuation(prev: str, cur: str, cur_is_bullet: bool) -> bool:
    """Vrai si `cur` est la suite « wrappée » (coupée par le PDF) de `prev`, et
    non une nouvelle ligne logique. On ne refusionne que les vraies coupures de
    paragraphe : la ligne précédente ne finit pas une phrase, la ligne courante
    n'est ni une puce, ni une étiquette, et elle commence en minuscule ou par un
    chiffre « nu » (ex. « 2026. » qui complète « …gestion »). Les lignes qui
    commencent par une MAJUSCULE (nouvelles étiquettes, « Lot », « Financement »,
    « N° … », en-têtes de colonnes) restent donc sur leur propre ligne."""
    if cur_is_bullet or not cur or prev.endswith(_SENT_END):
        return False
    if _LABEL.match(cur):
        return False
    c0 = cur[0]
    if c0.isalpha() and c0.islower():
        return True
    # chiffre « nu » (pas un marqueur de liste « 1. »), ex. année de fin « 2026. »
    if c0.isdigit() and not re.match(r"^\d{1,2}[.\)]\s", cur):
        return True
    return False


def clean_communique_text(s: str | None) -> str:
    """Rend un texte PDF plus lisible : fusionne les vraies lignes « wrappées »
    en paragraphes (sans agglutiner les étiquettes / en-têtes), normalise les
    espaces et réduit les lignes vides multiples."""
    if not s:
        return ""
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in s.split("\n")]
    out: list[str] = []
    for ln in lines:
        if ln == "" or _is_footer_noise(ln):
            if out and out[-1] != "":
                out.append("")
            continue
        if not out or out[-1] == "":
            out.append(ln)
            continue
        if _is_wrap_continuation(out[-1], ln, bool(_BULLET.match(ln))):
            out[-1] = out[-1] + " " + ln
        else:
            out.append(ln)
    txt = "\n".join(out)
    txt = re.sub(r"\n{3,}", "\n\n", txt).strip()
    return txt


# --------------------------------------------------------------------------- #
# Variante « avis de marché »
# --------------------------------------------------------------------------- #
# Les textes intégraux des avis (annonces_avis.texte_integral) sont des
# extractions PDF -> Markdown structuré : un bloc de front-matter YAML
# (--- ... ---) de métadonnées machine redondantes avec la fiche, un titre `#`,
# une liste `-` de métadonnées, un sous-titre `## Contenu intégral...`, puis le
# corps de l'annonce. Le corps souffre des MÊMES wraps « durs » que les
# communiqués (lignes coupées en plein milieu d'une phrase).
#
# `clean_avis_text` répare ces wraps tout en PRÉSERVANT la structure (titres,
# puces, listes numérotées, puces Ø) : chaque élément structurant reste sur sa
# propre ligne, seules les lignes de continuation d'un même paragraphe sont
# refusionnées. Le front-matter YAML (bruit machine) est retiré et les marqueurs
# d'emphase `**...**` sont nettoyés, car le texte est affiché en clair (<pre>),
# pas interprété comme du Markdown. Aucun contenu rédactionnel n'est perdu.

_AVIS_HR = re.compile(r"^(-{3,}|={3,}|\*{3,}|_{3,})$")
_AVIS_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_AVIS_BULLET = re.compile(
    r"^\s*(?:[-•*▪◦]|Ø|o\s|\d{1,2}[.\)]|[a-z]\)|[IVX]+[.\)])\s*", re.I
)
_AVIS_FRONTMATTER = re.compile(r"^﻿?---\n.*?\n---\n", re.S)
_MD_BOLD = re.compile(r"\*\*(.+?)\*\*")
_MD_BOLD_ALT = re.compile(r"__(.+?)__")


def _strip_inline_md(t: str) -> str:
    """Retire les marqueurs d'emphase Markdown (gras) qui, en affichage <pre>,
    apparaissent comme du bruit littéral (`**`, `__`)."""
    t = _MD_BOLD.sub(r"\1", t)
    t = _MD_BOLD_ALT.sub(r"\1", t)
    return t


def clean_avis_text(s: str | None) -> str:
    """Rend lisible le texte intégral d'un avis (Markdown issu d'un PDF) :
    retire le front-matter YAML machine, répare les vraies lignes wrappées du
    corps (sans agglutiner les étiquettes / en-têtes de colonnes), et CONSERVE
    la structure Markdown (titres `#`, listes `-`, gras `**…**`) afin que le
    front la restitue en HTML lisible (`VBF.renderDoc`)."""
    if not s:
        return ""
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    # Retrait du bloc de métadonnées YAML en tête (redondant avec la fiche).
    s = _AVIS_FRONTMATTER.sub("", s, count=1)

    out: list[str] = []
    for raw in s.split("\n"):
        ln = re.sub(r"[ \t]+", " ", raw).strip()

        # Pied de page du bulletin (n°/date template + réel, URLs) -> supprimé.
        if _is_footer_noise(ln):
            if out and out[-1] != "":
                out.append("")
            continue

        # Filets horizontaux Markdown / délimiteurs résiduels -> séparateur.
        if _AVIS_HR.match(ln):
            if out and out[-1] != "":
                out.append("")
            continue

        # Titres Markdown : conservés tels quels (le front les rend en en-têtes),
        # isolés par des lignes vides pour couper tout paragraphe en cours.
        mh = _AVIS_HEADING.match(ln)
        if mh:
            if out and out[-1] != "":
                out.append("")
            out.append(ln)
            out.append("")
            continue

        if ln == "":
            if out and out[-1] != "":
                out.append("")
            continue

        is_bullet = bool(_AVIS_BULLET.match(ln))
        if not out or out[-1] == "":
            out.append(ln)
            continue
        # On ne refusionne que les vraies coupures de wrap (cf. _is_wrap_continuation) ;
        # les puces et les lignes-étiquettes restent sur leur propre ligne.
        if _is_wrap_continuation(out[-1], ln, is_bullet):
            out[-1] = out[-1] + " " + ln
        else:
            out.append(ln)

    txt = "\n".join(out)
    txt = re.sub(r"\n{3,}", "\n\n", txt).strip()
    return txt


def teaser(s: str | None, limit: int = 220) -> str:
    """Court extrait nettoyé (pour aperçu/recherche, sans divulguer le texte complet)."""
    t = clean_communique_text(s)
    if len(t) <= limit:
        return t
    return t[:limit].rsplit(" ", 1)[0].rstrip() + "…"
