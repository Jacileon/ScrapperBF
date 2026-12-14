# -*- coding: utf-8 -*-
"""
backend/doc_kind.py
===================
Distinction « marché » vs « communiqué » pour les documents de `annonces_avis`.

Un communiqué (visite de site, rectificatif, additif, avis modificatif, report,
annulation, avis général de passation) n'est PAS une mise en concurrence : il
porte la catégorie explicite « Communiqué » et est exclu des listes de marchés.
Classification sur le *libellé* (type/objet), pas une extraction de champs.
"""

from __future__ import annotations

import re
from typing import Optional

COMMUNIQUE_CATEGORY = "Communiqué"
# Fragment SQL réutilisable pour exclure les communiqués des listes de marchés.
SQL_NOT_COMMUNIQUE = "COALESCE(categorie_marche, '') <> 'Communiqué'"

_COMMUNIQUE_HEAD_RE = re.compile(
    r"^\s*(?:avis\s+de\s+visite\s+de\s+site|visite\s+de\s+site|avis\s+d[’']annulation|annulation|"
    r"report\s+de|avis\s+de\s+report|rectificatif|avis\s+rectificatif|additif(?!\s+(?:pour|de)\s+(?:la\s+|son\s+)?(?:constitution|base|r[ée]pertoire))|avis\s+modificatif|"
    r"communiqu[ée]|erratum|avis\s+g[ée]n[ée]ral\s+de\s+passation|prorogation)",
    re.IGNORECASE,
)
_COMMUNIQUE_TYPE_RE = re.compile(
    r"(?:visite\s+de\s+site|rectificatif|modificatif|additif|annulation|report|"
    r"avis\s+g[ée]n[ée]ral\s+de\s+passation|prorogation)",
    re.IGNORECASE,
)


def is_communique(type_procedure: Optional[str], objet: Optional[str], categorie: Optional[str] = None) -> bool:
    """Vrai si le document est un communiqué (et non un avis de mise en concurrence)."""
    cat_l = (categorie or "").strip().lower()
    if cat_l == COMMUNIQUE_CATEGORY.lower() or ("passation" in cat_l and "avis" in cat_l):
        return True
    if _COMMUNIQUE_HEAD_RE.match(objet or ""):
        return True
    return bool(_COMMUNIQUE_TYPE_RE.search(type_procedure or "") and not re.search(r"manifestation", type_procedure or "", re.I))


def canonical_category(raw: Optional[str]) -> Optional[str]:
    """Ramène une catégorie bruitée/tronquée à l'une des 3 familles (ou « Communiqué »)."""
    v = (raw or "").lower()
    if "communiqu" in v:
        return COMMUNIQUE_CATEGORY
    if "intellect" in v or "restations intell" in v:
        return "Prestations intellectuelles"
    if "travaux" in v or v.endswith("ravaux"):
        return "Travaux"
    if "ournitures" in v or "furnitures" in v or "services courants" in v:
        return "Fournitures et Services courants"
    return None
