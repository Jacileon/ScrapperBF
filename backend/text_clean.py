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


def clean_communique_text(s: str | None) -> str:
    """Rend un texte PDF plus lisible : fusionne les lignes « wrappées » en
    paragraphes, normalise les espaces et réduit les lignes vides multiples."""
    if not s:
        return ""
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in s.split("\n")]
    out: list[str] = []
    for ln in lines:
        if ln == "":
            if out and out[-1] != "":
                out.append("")
            continue
        if not out or out[-1] == "":
            out.append(ln)
            continue
        prev = out[-1]
        # Nouveau paragraphe si la ligne précédente termine une phrase
        # ou si la ligne courante est une puce / un numéro.
        if prev.endswith(_SENT_END) or _BULLET.match(ln):
            out.append(ln)
        else:
            out[-1] = prev + " " + ln
    txt = "\n".join(out)
    txt = re.sub(r"\n{3,}", "\n\n", txt).strip()
    return txt


def teaser(s: str | None, limit: int = 220) -> str:
    """Court extrait nettoyé (pour aperçu/recherche, sans divulguer le texte complet)."""
    t = clean_communique_text(s)
    if len(t) <= limit:
        return t
    return t[:limit].rsplit(" ", 1)[0].rstrip() + "…"
