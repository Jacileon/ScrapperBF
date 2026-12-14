#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backend/routes_data.py
======================
Routes métier (données marchés publics), reprises du serveur d'origine,
enrichies du verrouillage par offre :
  - /api/stats, /api/markets, /api/authorities ... : ouvertes (vitrine),
    avec décompte de quota pour les comptes Gratuit connectés.
  - /api/export/csv        : offre Pro+ (feature "export").
  - /api/resultats         : offre Pro+ (feature "resultats").
  - /api/entreprises       : offre Pro+ (feature "entreprises").
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from backend.db import IS_POSTGRES, get_db
from backend.deps import (consume_quota, get_current_user_optional, plan_of,
                          require_feature, require_user, resolve_opaque_str)
from backend.plans import FEAT_ARCHIVES_PDF, FEAT_TEXTE_SOURCE, has_feature
from backend.security import encode_opaque_id
from backend.text_clean import clean_avis_text, clean_communique_text

router = APIRouter(prefix="/api", tags=["data"])


# --------------------------------------------------------------------------- #
# Résolution du PDF officiel du bulletin
# --------------------------------------------------------------------------- #
# Les avis/communiqués stockent `numero_bulletin` (« Quotidien N°4547 »), mais le
# nom réel du fichier PDF varie (« Quotidien N°4157.pdf » vs « Quotidien 4157.pdf »,
# variantes « (bis) »). On résout donc le vrai fichier servable en cherchant par
# numéro dans le dossier des PDF, au lieu de concaténer naïvement « .pdf » (ce qui
# renvoyait un 404) ou de dériver du `source_file` (chemin .md découpé, non servable).
import re as _re
from pathlib import Path as _Path

_PDF_DIR = _Path(__file__).resolve().parents[1] / "telechargements_pdf"
_PDF_MANIFEST = _Path(__file__).resolve().parent / "bulletins_pdf_manifest.json"
_PDF_INDEX_CACHE: dict | None = None


def _pdf_index() -> dict[str, str]:
    """{digits_du_numero: nom_de_fichier.pdf} (hors « (bis) »).

    En local on indexe le dossier `telechargements_pdf/`. En prod ce dossier
    n'est pas déployé (114 Mo) : on retombe alors sur le manifeste committé
    `backend/bulletins_pdf_manifest.json` pour connaître quand même les noms de
    fichiers (le contenu étant servi depuis Supabase Storage, cf. main.py)."""
    global _PDF_INDEX_CACHE
    if _PDF_INDEX_CACHE is not None:
        return _PDF_INDEX_CACHE
    idx: dict[str, str] = {}
    try:
        for p in _PDF_DIR.glob("*.pdf"):
            name = p.name
            m = _re.search(r"(\d{3,5})", name)
            if not m:
                continue
            key = m.group(1)
            # On privilégie le fichier « principal » (sans « (bis) », nom le plus court).
            is_bis = "(bis)" in name.lower()
            cur = idx.get(key)
            if cur is None:
                idx[key] = name
            elif ("(bis)" in cur.lower()) and not is_bis:
                idx[key] = name
            elif is_bis == ("(bis)" in cur.lower()) and len(name) < len(cur):
                idx[key] = name
    except Exception:
        pass
    if not idx:
        # Repli prod : manifeste committé des noms de PDF.
        try:
            import json as _json
            idx = _json.loads(_PDF_MANIFEST.read_text(encoding="utf-8"))
        except Exception:
            idx = {}
    _PDF_INDEX_CACHE = idx
    return idx


def resolve_bulletin_pdf_url(numero_bulletin: str | None) -> str | None:
    """URL servable `/bulletins_pdf/<fichier réel>` du bulletin, ou None si absent."""
    if not numero_bulletin:
        return None
    from urllib.parse import quote
    num = (numero_bulletin or "").strip()
    # 1) correspondance exacte si le PDF porte déjà ce nom
    exact = _PDF_DIR / (num if num.lower().endswith(".pdf") else num + ".pdf")
    try:
        if exact.is_file():
            return "/bulletins_pdf/" + quote(exact.name)
    except Exception:
        pass
    # 2) résolution par numéro de bulletin
    m = _re.search(r"(\d{3,5})", num)
    if m:
        digits = m.group(1)
        fname = _pdf_index().get(digits)
        # Repli « automatisation » : un bulletin tout juste publié n'est pas
        # encore dans le manifeste committé. Comme le pipeline téléverse son PDF
        # dans R2 sous la clé déterministe « Quotidien N°<num>.pdf », on la
        # construit directement quand R2 est configuré (aucun redéploiement
        # nécessaire pour que le bouton de téléchargement apparaisse en prod).
        if not fname:
            try:
                from backend.config import r2_configured as _r2c
                if _r2c():
                    fname = f"Quotidien N°{digits}.pdf"
            except Exception:
                fname = None
        if fname:
            # Le fichier est servable s'il est présent en local (dev) OU si le
            # stockage distant est configuré (prod : Supabase Storage). Sinon on
            # renvoie None pour ne PAS afficher un bouton qui ferait 404.
            try:
                local_ok = (_PDF_DIR / fname).is_file()
            except Exception:
                local_ok = False
            remote_ok = False
            try:
                from backend.config import r2_configured
                remote_ok = r2_configured()
            except Exception:
                remote_ok = False
            if local_ok or remote_ok:
                return "/bulletins_pdf/" + quote(fname)
    return None


# --------------------------------------------------------------------------- #
# Vitrine (ouvertes, quotas pour le Gratuit connecté)
# --------------------------------------------------------------------------- #
@router.get("/stats")
def get_stats():
    """Statistiques publiques agrégées en temps réel pour la vitrine (sans exposer d'IDs internes)."""
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT COUNT(*), SUM(COALESCE(budget_previsionnel_fcfa, 0)) FROM annonces_avis WHERE COALESCE(categorie_marche, '') <> 'Communiqué'")
    tot_annonces, tot_budget = c.fetchone()
    tot_budget = tot_budget or 0
    c.execute("SELECT COUNT(*) FROM detail_lots")
    tot_lots = c.fetchone()[0]
    c.execute("SELECT COUNT(DISTINCT numero_bulletin) FROM annonces_avis")
    tot_bulletins = c.fetchone()[0]
    try:
        tot_res = c.execute("SELECT COUNT(*) FROM resultats_marches").fetchone()[0]
        tot_ent = c.execute("SELECT COUNT(*) FROM entreprises").fetchone()[0]
    except Exception:
        tot_res, tot_ent = 0, 0
    c.execute(
        """SELECT COALESCE(categorie_marche, 'Autre'), COUNT(*), SUM(COALESCE(budget_previsionnel_fcfa, 0))
            FROM annonces_avis WHERE COALESCE(categorie_marche, '') <> 'Communiqué' GROUP BY 1 ORDER BY 2 DESC"""
    )
    categories = [{"categorie": r[0], "count": r[1], "budget_fcfa": r[2]} for r in c.fetchall()]
    c.execute(
        """SELECT COALESCE(secteur_activite, 'Services Généraux & Divers'), COUNT(*), SUM(COALESCE(budget_previsionnel_fcfa, 0))
           FROM annonces_avis WHERE COALESCE(categorie_marche, '') <> 'Communiqué' GROUP BY 1 ORDER BY 2 DESC"""
    )
    sectors = [{"sector": r[0], "count": r[1], "budget_fcfa": r[2]} for r in c.fetchall()]
    c.execute("SELECT COALESCE(type_procedure, 'Autre'), COUNT(*) FROM annonces_avis WHERE COALESCE(categorie_marche, '') <> 'Communiqué' GROUP BY 1 ORDER BY 2 DESC")
    types_proc = [{"type": r[0], "count": r[1]} for r in c.fetchall()]

    feat = c.execute("""
        SELECT id, autorite_contractante, objet_marche, budget_previsionnel_fcfa,
               date_limite_depot, secteur_activite, date_parution
        FROM annonces_avis
        WHERE budget_previsionnel_fcfa IS NOT NULL AND budget_previsionnel_fcfa > 0
          AND objet_marche IS NOT NULL
        ORDER BY id DESC LIMIT 1
    """).fetchone()
    featured = None
    if feat:
        featured = {
            "tok": encode_opaque_id("mkt", feat["id"]),
            "authority": feat["autorite_contractante"],
            "objet": feat["objet_marche"],
            "budget_fcfa": feat["budget_previsionnel_fcfa"],
            "date_limite": feat["date_limite_depot"],
            "secteur": feat["secteur_activite"],
            "date_parution": feat["date_parution"],
        }
    conn.close()
    return {
        "total_annonces": tot_annonces,
        "total_budget_fcfa": tot_budget,
        "budget_formate": f"{round(tot_budget / 1e9, 2)} Md FCFA".replace(".", ","),
        "total_lots": tot_lots,
        "total_bulletins": tot_bulletins,
        "total_resultats": tot_res,
        "total_entreprises": tot_ent,
        "categories": categories,
        "sectors": sectors,
        "types_procedures": types_proc,
        "featured": featured,
    }


_BOOTSTRAP_CACHE = {"ts": 0.0, "mtime": 0.0, "json_bytes": None, "gzip_bytes": None, "etag": None, "items_by_tok": {}, "lock": None, "refreshing": False}
_BOOTSTRAP_FREE_CACHE = {"json_bytes": None, "gzip_bytes": None, "etag": None, "items_by_tok": {}}
_BOOTSTRAP_FREE_LIMIT = 15
_BOOTSTRAP_TTL = 300.0


_DOC_TERMS = (
    "attestation", "certificat", "registre de commerce", "rccm",
    "non-faillite", "non faillite", "situation fiscale", "situation cotisante",
    "cnss", "drtls", "lois sociales", "non-engagement", "non engagement",
    "trésor public", "tresor public", "agence judiciaire", "aje",
    "patente", "quittance", "déclaration", "declaration", "garantie de soumission",
    "garantie d'offre", "copie légalisée", "piece", "pièce",
)


def _split_documents_a_fournir(criteres: list[str], qualifications: Optional[str] = None) -> tuple[list[str], list[str]]:
    """Sépare les pièces administratives à joindre des autres critères techniques/éligibilité."""
    docs: list[str] = []
    other: list[str] = []
    for raw in criteres or []:
        txt = str(raw).strip()
        if not txt:
            continue
        low = txt.lower()
        if any(term in low for term in _DOC_TERMS):
            if txt not in docs:
                docs.append(txt)
        else:
            other.append(txt)
    if qualifications:
        for seg in str(qualifications).replace("\n", ";").split(";"):
            s = seg.strip()
            low = s.lower()
            if len(s) >= 6 and any(term in low for term in _DOC_TERMS):
                if s not in docs:
                    docs.append(s)
    return docs, other


def _mask_communique_for_free(com: dict) -> dict:
    """Masque le numéro de Quotidien et la page d'un communiqué pour les comptes gratuits."""
    c = dict(com)
    c["bulletin"] = None
    c["bulletin_num"] = None
    c["page"] = None
    c["pages"] = None
    c["bulletin_origine"] = None
    c["bulletin_locked"] = True
    return c


def _mask_market_for_free(item: dict) -> dict:
    """Masque les champs stratégiques réservés aux offres Pro/Entreprise pour le plan Gratuit."""
    m = dict(item)
    m["pages"] = None
    m["opening_datetime"] = None
    m["opening_place"] = None
    m["delai_execution"] = None
    m["delai_validite"] = None
    m["reserved"] = None
    docs = list(m.get("documents_a_fournir") or [])
    m["documents_count"] = m.get("documents_count") if m.get("documents_count") is not None else len(docs)
    m["documents_a_fournir"] = None
    apercu = list(m.get("criteres_apercu") or [])
    if m.get("criteres_total") is None:
        m["criteres_total"] = len(apercu)
    m["criteres_apercu"] = apercu[:1]
    m["fields_locked"] = True
    return m


def _ensure_bootstrap_lock():
    import threading
    if _BOOTSTRAP_CACHE["lock"] is None:
        _BOOTSTRAP_CACHE["lock"] = threading.Lock()
    return _BOOTSTRAP_CACHE["lock"]


def _store_bootstrap_cache(payload: dict, cur_mtime: float) -> None:
    import gzip
    import hashlib
    import json
    import time

    jb = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    gz = gzip.compress(jb, compresslevel=6)
    etag = '"' + hashlib.md5(jb).hexdigest()[:16] + '"'
    items_idx = {}
    for m in (payload.get("markets") or []):
        tok = m.get("tok")
        if tok:
            items_idx[tok] = json.dumps(m, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    for com in (payload.get("communiques") or []):
        tok = com.get("tok")
        if tok:
            items_idx[tok] = json.dumps(com, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    _BOOTSTRAP_CACHE["json_bytes"] = jb
    _BOOTSTRAP_CACHE["gzip_bytes"] = gz
    _BOOTSTRAP_CACHE["etag"] = etag
    _BOOTSTRAP_CACHE["items_by_tok"] = items_idx
    _BOOTSTRAP_CACHE["mtime"] = cur_mtime
    _BOOTSTRAP_CACHE["ts"] = time.time()

    # Sous-cache plafonné et masqué pour les comptes gratuits (anti-exfiltration + gating champs)
    free_payload = dict(payload)
    mkts = payload.get("markets") or []
    coms = payload.get("communiques") or []
    free_items_idx = {}
    for m in mkts:
        tok = m.get("tok")
        if tok:
            free_items_idx[tok] = json.dumps(
                _mask_market_for_free(m), ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
    for com in coms:
        tok = com.get("tok")
        if tok:
            masked_com = _mask_communique_for_free(com)
            free_items_idx[tok] = json.dumps(
                masked_com, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")

    free_payload["markets"] = [_mask_market_for_free(m) for m in mkts[:_BOOTSTRAP_FREE_LIMIT]]
    if len(mkts) > _BOOTSTRAP_FREE_LIMIT:
        free_payload["truncated"] = True
        free_payload["total_markets"] = len(mkts)
    free_payload["communiques"] = [_mask_communique_for_free(c) for c in coms[:_BOOTSTRAP_FREE_LIMIT]]
    fjb = json.dumps(free_payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    fgz = gzip.compress(fjb, compresslevel=6)
    fetag = '"' + hashlib.md5(fjb).hexdigest()[:16] + '"'
    _BOOTSTRAP_FREE_CACHE["json_bytes"] = fjb
    _BOOTSTRAP_FREE_CACHE["gzip_bytes"] = fgz
    _BOOTSTRAP_FREE_CACHE["etag"] = fetag
    _BOOTSTRAP_FREE_CACHE["items_by_tok"] = free_items_idx


def _refresh_bootstrap_bg() -> None:
    import threading
    if _BOOTSTRAP_CACHE.get("refreshing"):
        return
    _BOOTSTRAP_CACHE["refreshing"] = True

    def _run():
        from backend.config import DB_PATH
        from export_db_to_front import build_bootstrap_payload
        try:
            cur_mtime = DB_PATH.stat().st_mtime if DB_PATH.exists() else 0.0
            conn = get_db()
            try:
                payload = build_bootstrap_payload(db_path=DB_PATH, conn=conn)
            finally:
                conn.close()
            with _ensure_bootstrap_lock():
                _store_bootstrap_cache(payload, cur_mtime)
        except Exception:
            pass
        finally:
            _BOOTSTRAP_CACHE["refreshing"] = False

    threading.Thread(target=_run, daemon=True).start()


def _build_bootstrap_bytes(gzipped: bool = False, free_tier: bool = False):
    import time
    from backend.config import DB_PATH
    from export_db_to_front import build_bootstrap_payload

    now = time.time()
    cur_mtime = DB_PATH.stat().st_mtime if DB_PATH.exists() else 0.0
    jb = _BOOTSTRAP_CACHE["json_bytes"]
    if jb is None:
        with _ensure_bootstrap_lock():
            if _BOOTSTRAP_CACHE["json_bytes"] is None:
                conn = get_db()
                try:
                    payload = build_bootstrap_payload(db_path=DB_PATH, conn=conn)
                finally:
                    conn.close()
                _store_bootstrap_cache(payload, cur_mtime)
    elif cur_mtime != _BOOTSTRAP_CACHE["mtime"] or (now - _BOOTSTRAP_CACHE["ts"]) >= _BOOTSTRAP_TTL:
        _refresh_bootstrap_bg()

    cache = _BOOTSTRAP_FREE_CACHE if (free_tier and _BOOTSTRAP_FREE_CACHE["json_bytes"] is not None) else _BOOTSTRAP_CACHE
    if gzipped:
        return cache["gzip_bytes"], cache["etag"]
    return cache["json_bytes"], cache["etag"]


@router.get("/data/bootstrap")
def get_bootstrap_data(request: Request, user: dict = Depends(require_user)):
    """Payload complet dynamique (marchés, communiqués, autorités, stats) généré depuis la base."""
    ae = (request.headers.get("accept-encoding") or "").lower()
    use_gz = "gzip" in ae
    is_free = (user.get("plan_id") or "gratuit").lower() == "gratuit" and user.get("role") != "admin"
    body, etag = _build_bootstrap_bytes(gzipped=use_gz, free_tier=is_free)
    cache_hdrs = {
        "Cache-Control": "private, max-age=120, stale-while-revalidate=300",
        "Vary": "Accept-Encoding",
    }
    if etag:
        cache_hdrs["ETag"] = etag
        inm = (request.headers.get("if-none-match") or "").strip()
        if inm and inm == etag:
            return Response(status_code=304, headers=cache_hdrs)
    if use_gz:
        cache_hdrs["Content-Encoding"] = "gzip"
    return Response(content=body, media_type="application/json", headers=cache_hdrs)


@router.get("/data/item")
def get_single_data_item(t: str = Query(...), user: dict = Depends(require_user)):
    """Retourne un seul marché ou communiqué formaté pour /fiche?t=... en < 20 ms."""
    is_free = plan_of(user) == "gratuit" and user.get("role") != "admin"
    cache_bucket = _BOOTSTRAP_FREE_CACHE if is_free else _BOOTSTRAP_CACHE
    cached = (cache_bucket.get("items_by_tok") or {}).get(t)
    if cached is not None:
        return Response(
            content=cached,
            media_type="application/json",
            headers={"Cache-Control": "private, max-age=300"},
        )

    from export_db_to_front import (
        parse_date_to_iso,
        normalize_time,
        normalize_procurement_category,
    )
    from datetime import datetime as _dt

    # Essayer d'abord en tant que marché ('mkt'), puis communiqué ('com')
    conn = get_db()
    try:
        try:
            mkt_id = resolve_opaque_str(t, "mkt", "Marché non trouvé")
        except HTTPException:
            mkt_id = None

        if mkt_id is not None:
            r = conn.execute("SELECT * FROM annonces_avis WHERE id = ?", (mkt_id,)).fetchone()
            if not r:
                raise HTTPException(status_code=404, detail="Marché non trouvé")
            r = dict(r)
            lots_rows = conn.execute(
                "SELECT numero_lot, titre, description, montant_fcfa, caution_fcfa FROM detail_lots WHERE annonce_id = ? ORDER BY numero_lot",
                (mkt_id,),
            ).fetchall()
            lots = [
                {
                    "num": lr["numero_lot"] or 1,
                    "title": lr["titre"] or f"Lot {lr['numero_lot'] or 1}",
                    "desc": lr["description"] or "",
                    "amount": lr["montant_fcfa"],
                    "caution": lr["caution_fcfa"],
                }
                for lr in lots_rows
            ]
            try:
                crit_rows = conn.execute(
                    "SELECT critere FROM criteres_evaluation WHERE annonce_id = ? LIMIT 5",
                    (mkt_id,),
                ).fetchall()
                crit_list = [cr["critere"] for cr in crit_rows if cr["critere"]]
            except Exception:
                crit_list = []
            if not crit_list and r.get("criteres_eligibilite"):
                import json as _json
                _raw_c = r["criteres_eligibilite"]
                try:
                    _parsed = _json.loads(_raw_c) if isinstance(_raw_c, str) else _raw_c
                    if isinstance(_parsed, list):
                        crit_list = [str(x).strip() for x in _parsed if str(x).strip()]
                except Exception:
                    if isinstance(_raw_c, str):
                        crit_list = [s.strip() for s in _raw_c.replace("\n", ";").split(";") if len(s.strip()) >= 4]

            pub_iso = parse_date_to_iso(r["date_parution"])
            deadline_iso = parse_date_to_iso(r["date_limite_depot"])
            time_display, time_iso = normalize_time(r["heure_limite_depot"])
            from datetime import date as _d, timedelta as _td
            implicit_deadline = None
            if not deadline_iso and pub_iso:
                try:
                    implicit_deadline = (_d.fromisoformat(pub_iso) + _td(days=14)).isoformat()
                except Exception:
                    implicit_deadline = None
            effective_deadline = deadline_iso or implicit_deadline
            deadline_full = f"{effective_deadline}T{time_iso}" if effective_deadline else None
            today_iso = _dt.utcnow().strftime("%Y-%m-%d")
            has_linked_result = bool(
                conn.execute("SELECT 1 FROM resultats_marches WHERE annonce_avis_id = ? LIMIT 1", (mkt_id,)).fetchone()
            )
            if has_linked_result:
                status = "result"
            elif (pub_iso and pub_iso[:4] in ("2024", "2025")) or (effective_deadline and effective_deadline < today_iso):
                status = "closed"
            else:
                status = "open"
            if r.get("est_modificatif") and r.get("type_procedure") and "rectificatif" in str(r.get("type_procedure")).lower() and not has_linked_result:
                status = "open"
            amount = r["budget_previsionnel_fcfa"]
            if not amount and lots:
                s_lots = sum((l["amount"] or 0) for l in lots)
                if s_lots > 0:
                    amount = s_lots
            raw_caution = r["garantie_soumission_fcfa"]
            if not raw_caution and lots:
                s_caut = sum((l["caution"] or 0) for l in lots)
                if s_caut > 0:
                    raw_caution = s_caut

            is_verified = bool(r["objet_marche"] and r["autorite_contractante"] and pub_iso)
            needs_review = not is_verified
            compliance_status = "conforme" if is_verified else "a_verifier"
            missing_keys = []
            if not r["autorite_contractante"]:
                missing_keys.append("authority")
            if not deadline_iso:
                missing_keys.append("deadline")
            if not amount:
                missing_keys.append("amount")
            docs_list, other_crit = _split_documents_a_fournir(crit_list, r.get("qualifications_ou_agrement"))
            visible_crit = other_crit if other_crit else crit_list

            payload = {
                "tok": t,
                "auth_tok": encode_opaque_id("aut", r["autorite_contractante"] or "Autorité publique"),
                "ref": r["reference_dossier"] or "N/A",
                "title": r["objet_marche"] or "Marché public",
                "authority": r["autorite_contractante"] or "Autorité publique",
                "ministry": r["ministere_tutelle"],
                "type": r["type_procedure"] or "AO",
                "typeLabel": r["type_procedure"] or "Appel d'offres",
                "deadline": effective_deadline,
                "deadline_implicite": bool(not deadline_iso and implicit_deadline),
                "deadline_raw": r["date_limite_depot"] or ("Implicite (+14 j)" if implicit_deadline else None),
                "deadline_time": time_display,
                "deadline_full": deadline_full,
                "amount": amount,
                "caution": raw_caution,
                "cost_dao": r["cout_acquisition_dossier_fcfa"],
                "status": status,
                "sector": r["secteur_activite"] or "Services Généraux & Divers",
                "category": r["categorie_marche"] or "Général",
                "category_family": normalize_procurement_category(r["categorie_marche"], r["objet_marche"] or ""),
                "pub": pub_iso,
                "pub_raw": r["date_parution"],
                "bulletin": r["numero_bulletin"] or "Quotidien DGCMEF",
                "pages": r["pages"] or "p. 1",
                "lots": r["nombre_lots"] or len(lots) or 1,
                "detail_lots": lots,
                "financing": r["source_financement"] or "Budget de l'État",
                "fiscal_year": r["exercice_budgetaire"] or "2026",
                "delai_execution": r["delai_execution_jours"],
                "delai_validite": r["delai_validite_offres_jours"],
                "deposit_place": r["lieu_depot_offres"],
                "opening_datetime": r["date_heure_ouverture_plis"],
                "opening_place": r["lieu_ouverture_plis"],
                "reserved": r["marche_reserve"],
                "qualifications": r["qualifications_ou_agrement"],
                "criteres_apercu": visible_crit[:3],
                "criteres_total": len(visible_crit),
                "documents_a_fournir": docs_list,
                "documents_count": len(docs_list),
                "contacts": r["contacts_renseignements"],
                "signataire": r["signataire_nom_fonction"],
                "remarque": r["remarque"],
                "source_file": r["source_file"],
                "is_verified": is_verified,
                "needs_review": needs_review,
                "compliance_status": compliance_status,
                "missing_keys": missing_keys,
                "missing_fields": [],
                "review_reasons": [],
                "quality_score": 100 if not missing_keys else max(40, 100 - 15 * len(missing_keys)),
            }
            if is_free:
                payload = _mask_market_for_free(payload)
            return Response(
                content=__import__("json").dumps(payload, ensure_ascii=False, separators=(",", ":")),
                media_type="application/json",
                headers={"Cache-Control": "private, max-age=300"},
            )

        com_id = resolve_opaque_str(t, "com", "Élément non trouvé")
        rc = conn.execute("SELECT * FROM communiques WHERE id = ?", (com_id,)).fetchone()
        if not rc:
            raise HTTPException(status_code=404, detail="Communiqué non trouvé")
        rc = dict(rc)
        raw_ct = (rc["type_communique"] or "COMMUNIQUE").strip().upper()
        payload_c = {
            "kind": "communique",
            "tok": t,
            "auth_tok": encode_opaque_id("aut", rc["autorite_emetteur"] or "DGCMEF / Autorité publique"),
            "type": raw_ct,
            "communique_type": raw_ct,
            "typeLabel": raw_ct.replace("_", " ").title(),
            "title": (rc["objet_marche"] or rc["motif_action"] or "Communiqué officiel").strip(),
            "authority": rc["autorite_emetteur"] or "DGCMEF / Autorité publique",
            "ref": rc["reference_marche_lie"] or rc["reference_normalisee"],
            "bulletin": rc["numero_bulletin"] or "Quotidien officiel",
            "pages": rc["page"] or "p. 1",
            "pub": parse_date_to_iso(rc["date_parution"]),
            "pub_raw": rc["date_parution"],
            "bulletin_origine": rc["bulletin_origine"],
            "motif": rc["motif_action"],
            "ancienne_date": rc["ancienne_date"],
            "deadline": parse_date_to_iso(rc["nouvelle_date_limite"]),
            "deadline_raw": rc["nouvelle_date_limite"],
            "deadline_time": rc["nouvelle_heure_limite"],
            "signataire": rc["signataire"],
            "texte": rc["texte_integral"],
        }
        return Response(
            content=__import__("json").dumps(payload_c, ensure_ascii=False, separators=(",", ":")),
            media_type="application/json",
            headers={"Cache-Control": "private, max-age=300"},
        )
    finally:
        conn.close()


@router.get("/markets")
def list_markets(
    user: dict = Depends(require_user),
    q: Optional[str] = Query(None),
    categorie: Optional[str] = Query(None),
    sector: Optional[str] = Query(None),
    type_proc: Optional[str] = Query(None),
    min_budget: Optional[int] = Query(None),
    max_budget: Optional[int] = Query(None),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    if q:
        consume_quota(user, "recherches_par_jour", "compteur_recherches")

    conn = get_db()
    c = conn.cursor()
    conditions, params = ["COALESCE(categorie_marche, '') <> 'Communiqué'"], []
    if is_free:
        from datetime import datetime as _dt, timedelta as _td
        cutoff_iso = (_dt.utcnow() - _td(days=30)).strftime("%Y-%m-%d")
        conditions.append("COALESCE(date_parution_iso, substr(date_extraction, 1, 10)) >= ?")
        params.append(cutoff_iso)
    if q:
        like_q = f"%{q}%"
        conditions.append("(objet_marche LIKE ? OR autorite_contractante LIKE ? OR reference_dossier LIKE ? OR ministere_tutelle LIKE ? OR numero_bulletin LIKE ?)")
        params.extend([like_q, like_q, like_q, like_q, like_q])
    if categorie:
        conditions.append("categorie_marche LIKE ?"); params.append(f"%{categorie}%")
    if sector:
        conditions.append("secteur_activite LIKE ?"); params.append(f"%{sector}%")
    if type_proc:
        conditions.append("type_procedure LIKE ?"); params.append(f"%{type_proc}%")
    if min_budget is not None:
        conditions.append("budget_previsionnel_fcfa >= ?"); params.append(min_budget)
    if max_budget is not None:
        conditions.append("budget_previsionnel_fcfa <= ?"); params.append(max_budget)
    where_clause = ("WHERE " + " AND ".join(conditions)) if conditions else ""

    c.execute(f"SELECT COUNT(*) FROM annonces_avis {where_clause}", params)
    total = c.fetchone()[0]
    query = f"""
        SELECT id, numero_bulletin, date_parution, pages, categorie_marche, type_procedure,
               reference_dossier, autorite_contractante, ministere_tutelle, objet_marche,
               allotissement_type, nombre_lots, budget_previsionnel_fcfa, date_limite_depot,
               heure_limite_depot, source_financement, remarque, secteur_activite
        FROM annonces_avis {where_clause} ORDER BY id ASC LIMIT ? OFFSET ?
    """
    params.extend([limit, offset])
    c.execute(query, params)
    rows = []
    for r in c.fetchall():
        d = dict(r)
        if is_free:
            d["pages"] = None
        d["tok"] = encode_opaque_id("mkt", d.pop("id"))
        d["auth_tok"] = encode_opaque_id("aut", d.get("autorite_contractante") or "Autorité publique")
        rows.append(d)
    conn.close()
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "historique_limite_jours": 30 if is_free else None,
        "results": rows,
    }


@router.get("/markets/{market_ref}")
def get_market(market_ref: str, user: dict = Depends(require_user)):
    market_id = resolve_opaque_str(market_ref, "mkt", "Marché non trouvé")
    consume_quota(user, "fiches_par_jour", "compteur_fiches")
    conn = get_db()
    c = conn.cursor()
    row = c.execute("SELECT * FROM annonces_avis WHERE id = ?", (market_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Marché non trouvé")
    market_data = dict(row)
    market_data.pop("id", None)
    market_data["tok"] = encode_opaque_id("mkt", market_id)
    market_data["auth_tok"] = encode_opaque_id("aut", market_data.get("autorite_contractante") or "Autorité publique")
    c.execute("SELECT numero_lot, titre, description, montant_fcfa, caution_fcfa FROM detail_lots WHERE annonce_id = ?", (market_id,))
    market_data["lots"] = [dict(r) for r in c.fetchall()]
    conn.close()
    return market_data


# Libellés lisibles pour la reconstitution du texte source à partir de json_brut.
_SOURCE_FIELD_LABELS = [
    ("objet_marche", "Objet du marché"),
    ("autorite_contractante", "Autorité contractante"),
    ("ministere_tutelle", "Ministère de tutelle"),
    ("reference_dossier", "Référence du dossier"),
    ("type_procedure", "Type de procédure"),
    ("categorie_marche", "Catégorie"),
    ("allotissement_type", "Allotissement"),
    ("nombre_lots", "Nombre de lots"),
    ("budget_previsionnel_fcfa", "Budget prévisionnel (FCFA)"),
    ("garantie_soumission_fcfa", "Garantie de soumission (FCFA)"),
    ("cout_acquisition_dossier_fcfa", "Coût d'acquisition du dossier (FCFA)"),
    ("source_financement", "Source de financement"),
    ("exercice_budgetaire", "Exercice budgétaire"),
    ("date_limite_depot", "Date limite de dépôt"),
    ("heure_limite_depot", "Heure limite de dépôt"),
    ("delai_execution_jours", "Délai d'exécution (jours)"),
    ("delai_validite_offres_jours", "Validité des offres (jours)"),
    ("lieu_depot_offres", "Lieu de dépôt des offres"),
    ("date_heure_ouverture_plis", "Ouverture des plis"),
    ("lieu_ouverture_plis", "Lieu d'ouverture des plis"),
    ("marche_reserve", "Marché réservé"),
    ("qualifications_ou_agrement", "Qualifications / agréments exigés"),
    ("contacts_renseignements", "Contacts & renseignements"),
    ("signataire_nom_fonction", "Signataire"),
    ("remarque", "Remarque"),
]


def _is_empty_source_val(v) -> bool:
    return v is None or str(v).strip().lower() in ("", "null", "none", "0", "n/a")


def _normalize_ref(ref: str) -> str:
    """Normalise une référence de marché pour le rapprochement avec les communiqués."""
    import re
    return re.sub(r"[^A-Z0-9]", "", (ref or "").upper())


@router.get("/markets/{market_ref}/source")
def get_market_source(market_ref: str, user: dict = Depends(require_user)):
    """
    Texte source documentaire de l'avis (BLOC 2 + 3).

    - Connexion obligatoire.
    - Offres Pro et Entreprise : accès complet (détail de l'extraction, PDF officiel,
      communiqués liés au texte intégral).
    - Offre Gratuit : réponse HTTP 200 avec un message « Document en cours de
      numérisation » plutôt qu'une erreur brute, pour un gating propre côté front.
    """
    import json

    market_id = resolve_opaque_str(market_ref, "mkt", "Marché non trouvé")
    conn = get_db()
    c = conn.cursor()
    row = c.execute("SELECT * FROM annonces_avis WHERE id = ?", (market_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Marché non trouvé")
    data = dict(row)

    # BLOC 3 — gating : lire le texte intégral (MD) de l'avis est réservé aux
    # offres Pro et Entreprise. Le TÉLÉCHARGEMENT du PDF officiel est, lui,
    # réservé à l'offre Entreprise (voir pdf_url plus bas).
    if not has_feature(plan_of(user), FEAT_TEXTE_SOURCE):
        conn.close()
        return {
            "tok": market_ref,
            "available": False,
            "gated": True,
            "feature": FEAT_TEXTE_SOURCE,
            "plan_actuel": plan_of(user),
            "plan_requis": "pro",
            "message": (
                "La consultation du texte intégral de l'avis est incluse dans "
                "les offres Pro et Entreprise. Le téléchargement du PDF officiel "
                "du bulletin est réservé à l'offre Entreprise."
            ),
        }

    # BLOC 2 — reconstitution lisible du texte source à partir des champs extraits.
    sections = []
    raw = None
    if data.get("json_brut"):
        try:
            raw = json.loads(data["json_brut"])
        except Exception:
            raw = None
    source_map = raw if isinstance(raw, dict) else data

    extraction_lines = []
    for key, label in _SOURCE_FIELD_LABELS:
        val = source_map.get(key)
        if not _is_empty_source_val(val):
            extraction_lines.append(f"{label} : {val}")
    if extraction_lines:
        sections.append({
            "titre": "Détail de l'extraction structurée",
            "origine": "Champs extraits automatiquement de l'avis publié au Quotidien DGCMEF.",
            "texte": "\n".join(extraction_lines),
        })

    # Communiqués liés (texte intégral verbatim) rapprochés par référence.
    communiques = []
    if IS_POSTGRES:
        has_comm = True
    else:
        try:
            has_comm = c.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='communiques'"
            ).fetchone()
        except Exception:
            has_comm = False
    if has_comm:
        ref_norm = _normalize_ref(data.get("reference_dossier") or "")
        if len(ref_norm) >= 6:
            try:
                rows = c.execute(
                    """SELECT id, type_communique, autorite_emetteur, date_parution,
                              page, texte_integral, reference_marche_lie, reference_normalisee
                       FROM communiques
                       WHERE texte_integral IS NOT NULL"""
                ).fetchall()
            except Exception:
                rows = []
            for rc in rows:
                rc = dict(rc)
                cand = _normalize_ref(
                    (rc.get("reference_normalisee") or "") + (rc.get("reference_marche_lie") or "")
                )
                if ref_norm and (ref_norm in cand or cand[:14] and cand[:14] in ref_norm):
                    communiques.append({
                        "tok": encode_opaque_id("com", str(rc["id"])),
                        "type": rc.get("type_communique") or "Communiqué",
                        "autorite": rc.get("autorite_emetteur"),
                        "date_parution": rc.get("date_parution"),
                        "page": rc.get("page"),
                        "texte": clean_communique_text(rc.get("texte_integral")),
                    })

    conn.close()

    source_file = data.get("source_file")
    # Le PDF téléchargeable est TOUJOURS le bulletin officiel complet, résolu par
    # numéro de bulletin (le `source_file` est un .md découpé, non servable -> 404).
    # Téléchargement réservé à l'offre Entreprise (FEAT_ARCHIVES_PDF) : on ne révèle
    # l'URL qu'aux comptes Entreprise ; les autres voient un appel à monter en offre.
    pdf_can = has_feature(plan_of(user), FEAT_ARCHIVES_PDF)
    pdf_url = resolve_bulletin_pdf_url(data.get("numero_bulletin")) if pdf_can else None

    # Texte intégral de l'avis si la colonne annonces_avis.texte_integral est présente
    # (migration menée par la session « données »). Exposé sous `markdown` pour rester
    # compatible avec l'endpoint /source simple de cette branche.
    # Le texte intégral est une extraction PDF -> Markdown (front-matter YAML +
    # corps « wrappé »). On le nettoie côté serveur (répare les retours à la ligne
    # durs, retire le front-matter machine, préserve titres/puces/listes) pour un
    # affichage lisible sans réécrire la source en base.
    markdown = ""
    if "texte_integral" in data and not _is_empty_source_val(data.get("texte_integral")):
        markdown = clean_avis_text(str(data["texte_integral"]))

    # Liste complète des critères d'éligibilité (réservée Pro/Entreprise via ce
    # endpoint). L'aperçu des 3 premiers est, lui, servi à tous dans le bootstrap.
    criteres = []
    _crit_raw = data.get("criteres_eligibilite")
    if _crit_raw:
        try:
            _parsed = json.loads(_crit_raw) if isinstance(_crit_raw, str) else _crit_raw
            if isinstance(_parsed, list):
                criteres = [str(x).strip() for x in _parsed if str(x).strip()]
        except Exception:
            criteres = []

    return {
        "tok": market_ref,
        "id": market_id,
        "title": data.get("objet_marche") or "Avis de marché public",
        "markdown": markdown,
        "available": True,
        "gated": False,
        "document": {
            "bulletin": data.get("numero_bulletin"),
            "pages": data.get("pages"),
            "date_parution": data.get("date_parution"),
            "source_file": source_file,
        },
        "pdf_url": pdf_url,
        # pdf_locked=True : l'utilisateur lit le texte (Pro) mais ne peut pas
        # télécharger le PDF (réservé Entreprise) -> le front affiche un upsell.
        "pdf_locked": (not pdf_can),
        "fields": {
            "qualifications": None if _is_empty_source_val(data.get("qualifications_ou_agrement"))
                              else data.get("qualifications_ou_agrement"),
            "garantie_fcfa": None if _is_empty_source_val(data.get("garantie_soumission_fcfa"))
                             else data.get("garantie_soumission_fcfa"),
        },
        "criteres_eligibilite": criteres,
        "sections": sections,
        "communiques": communiques,
    }


@router.get("/communiques/{com_ref}")
def get_communique(com_ref: str, user: dict = Depends(require_user)):
    """Texte intégral verbatim d'un communiqué officiel.

    Accessible à tout compte connecté (les communiqués — rectificatifs, reports,
    décisions ARCOP — sont des informations officielles non gatées). Le texte
    complet est servi à la demande pour ne pas alourdir le bootstrap.
    """
    com_id = resolve_opaque_str(com_ref, "com", "Communiqué introuvable")
    conn = get_db()
    c = conn.cursor()
    row = c.execute(
        """SELECT id, numero_bulletin, page, type_communique, autorite_emetteur,
                  reference_marche_lie, reference_normalisee, bulletin_origine,
                  date_parution, ancienne_date, nouvelle_date_limite, motif_action,
                  signataire, texte_integral
           FROM communiques WHERE id = ?""",
        (com_id,),
    ).fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Communiqué introuvable")
    d = dict(row)

    # Lien vers le PDF officiel du bulletin d'où le communiqué a été extrait.
    # Le nom de fichier canonique est dérivé du numéro de bulletin
    # (« Quotidien N°4547 » -> « Quotidien N°4547.pdf »), pas de source_file
    # (chemin machine absolu, non servable). La page permet l'ancre #page=N.
    # Téléchargement du PDF officiel réservé à l'offre Entreprise.
    pdf_can = has_feature(plan_of(user), FEAT_ARCHIVES_PDF)
    pdf_url = resolve_bulletin_pdf_url(d.get("numero_bulletin")) if pdf_can else None

    base = {
        "tok": com_ref,
        "id": d.get("id"),
        "type": d.get("type_communique"),
        "autorite": d.get("autorite_emetteur"),
        "reference": d.get("reference_marche_lie") or d.get("reference_normalisee"),
        "bulletin": d.get("numero_bulletin"),
        "bulletin_origine": d.get("bulletin_origine"),
        "page": d.get("page"),
        "pdf_url": pdf_url,
        "pdf_locked": (not pdf_can),
        "date_parution": d.get("date_parution"),
        "ancienne_date": d.get("ancienne_date"),
        "nouvelle_date_limite": d.get("nouvelle_date_limite"),
        "motif": d.get("motif_action"),
        "signataire": d.get("signataire"),
    }

    # Gating : le texte intégral du communiqué et le numéro de Quotidien sont réservés aux offres Pro / Entreprise.
    if not has_feature(plan_of(user), FEAT_TEXTE_SOURCE):
        base["bulletin"] = None
        base["bulletin_origine"] = None
        base["page"] = None
        base["bulletin_locked"] = True
        base.update({
            "available": False,
            "gated": True,
            "plan_actuel": plan_of(user),
            "plan_requis": "pro",
            "texte": "",
            "message": (
                "Cette partie est réservée aux abonnés Pro et Entreprise. "
                "Passez à une offre supérieure pour lire l'intégralité des "
                "communiqués officiels (rectificatifs, reports, décisions ARCOP)."
            ),
        })
        return base

    base.update({
        "available": True,
        "gated": False,
        "texte": clean_communique_text(d.get("texte_integral")),
    })
    return base


@router.get("/markets/{market_ref}/similar-open")
def get_similar_open_markets(
    market_ref: str,
    limit: int = Query(6, ge=1, le=20),
    user: dict = Depends(require_user),
):
    """
    Retourne les marchés similaires encore ouverts (date de clôture non échue).
    Scoring basé sur la correspondance de secteur, de catégorie, d'autorité et de mots-clés du titre.
    """
    import re
    from datetime import date
    market_id = resolve_opaque_str(market_ref, "mkt", "Marché non trouvé")
    
    conn = get_db()
    c = conn.cursor()
    target_row = c.execute("SELECT * FROM annonces_avis WHERE id = ?", (market_id,)).fetchone()
    if not target_row:
        conn.close()
        raise HTTPException(status_code=404, detail="Marché non trouvé")
    
    target = dict(target_row)
    t_obj = (target.get("objet_marche") or "").lower()
    t_sec = target.get("secteur_activite")
    t_cat = target.get("categorie_marche")
    t_auth = target.get("autorite_contractante")

    stopwords = {'de', 'des', 'du', 'la', 'le', 'les', 'au', 'aux', 'et', 'en', 'un', 'une', 'pour', 'par', 'dans', 'sur', 'avec', 'sans', 'sous', 'vers', 'chez', 'd', 'l', 'a', 'profit', 'fourniture', 'acquisition', 'travaux', 'projet', 'marche', 'realisation', 'construction', 'services', 'recrutement', 'avis', 'appel', 'offres', 'dossier', 'burkina', 'faso'}
    tokens = re.findall(r'[a-zA-Zàâäéèêëîïôöùûüç]{4,}', t_obj)
    target_kws = [w for w in tokens if w not in stopwords]

    today_iso = date.today().isoformat()

    c.execute("SELECT * FROM annonces_avis WHERE id != ? AND COALESCE(categorie_marche, '') <> 'Communiqué'", (market_id,))
    all_notices = [dict(r) for r in c.fetchall()]
    conn.close()

    candidates = []
    for m in all_notices:
        dl_raw = m.get("date_limite_depot")
        if not dl_raw:
            continue
        m_iso = None
        if "/" in str(dl_raw):
            pts = str(dl_raw).strip().split("/")
            if len(pts) == 3:
                m_iso = f"{pts[2]}-{pts[1].zfill(2)}-{pts[0].zfill(2)}"
        elif "-" in str(dl_raw):
            m_iso = str(dl_raw).strip()[:10]
        
        # Filtrer : la clôture ne doit pas être passée
        if m_iso and m_iso < today_iso:
            continue

        score = 0
        reasons = []
        if t_sec and m.get("secteur_activite") == t_sec:
            score += 40
            reasons.append(f"Même secteur ({t_sec})")
        if t_cat and m.get("categorie_marche") == t_cat:
            score += 15
        if t_auth and m.get("autorite_contractante") == t_auth:
            score += 15
            reasons.append("Même acheteur")
        
        m_obj = (m.get("objet_marche") or "").lower()
        m_tokens = re.findall(r'[a-zA-Zàâäéèêëîïôöùûüç]{4,}', m_obj)
        m_kws = set(w for w in m_tokens if w not in stopwords)
        shared = [w for w in target_kws if w in m_kws]
        if shared:
            score += len(shared) * 25
            reasons.append(f"Mots-clés : {', '.join(shared[:3])}")
        
        if score >= 35:
            m["tok"] = encode_opaque_id("mkt", m["id"])
            candidates.append({
                "market": m,
                "similarity_score": min(score, 100),
                "reasons": reasons,
                "deadline_iso": m_iso
            })
    
    candidates.sort(key=lambda x: (-x["similarity_score"], x["deadline_iso"] or "9999"))
    return {"total": len(candidates), "target_tok": market_ref, "results": candidates[:limit]}


@router.get("/authorities")
def list_authorities(
    user: dict = Depends(require_user),
    q: Optional[str] = Query(None),
    limit: int = Query(250, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    conn = get_db()
    c = conn.cursor()
    conditions = ["autorite_contractante IS NOT NULL", "autorite_contractante != ''"]
    params = []
    if q:
        conditions.append("(autorite_contractante LIKE ? OR ministere_tutelle LIKE ?)")
        params.extend([f"%{q}%", f"%{q}%"])
    where_sql = "WHERE " + " AND ".join(conditions)
    c.execute(f"""
        SELECT autorite_contractante as name, MAX(ministere_tutelle) as ministry,
               MAX(lieu_depot_offres) as lieu_depot, COUNT(*) as count,
               SUM(COALESCE(budget_previsionnel_fcfa, 0)) as total_amount,
               SUM(COALESCE(nombre_lots, 1)) as total_lots
        FROM annonces_avis {where_sql}
        GROUP BY autorite_contractante ORDER BY count DESC, total_amount DESC
        LIMIT ? OFFSET ?
    """, params + [limit, offset])
    rows = []
    for r in c.fetchall():
        d = dict(r)
        d["tok"] = encode_opaque_id("aut", d["name"])
        rows.append(d)
    conn.close()
    return {"total": len(rows), "results": rows}


_LIVE_RESULTATS_CACHE = {"ts": 0.0, "mtime": 0.0, "json_bytes": None, "building": False, "lock": None}
_CACHE_TTL_SECONDS = 180.0

# Champs visibles par un utilisateur SANS l'offre « resultats » (plan Gratuit).
# Il voit la liste des résultats disponibles (objet, référence, autorité, secteur,
# bulletin, date…) mais PAS l'attributaire, le montant, les bornes/moyennes, ni les
# jetons permettant d'ouvrir l'aperçu rapide ou l'avis d'origine.
_RES_PUBLIC_KEYS = {
    "id", "marche_id", "objet", "autorite", "secteur", "bulletin", "b_num",
    "pages", "date", "date_iso", "reference", "lot", "intitule", "infructueux",
}


def _strip_resultats_payload(payload: dict) -> dict:
    """Variante bridée du payload résultats pour les plans sans l'offre « resultats »."""
    try:
        from export_db_to_front import detect_region
    except Exception:
        detect_region = None
    out_res = []
    for r in payload.get("resultats", []) or []:
        pr = {k: r.get(k) for k in _RES_PUBLIC_KEYS if k in r}
        if detect_region:
            try:
                pr["region"] = detect_region(r.get("autorite"), r.get("objet"))
            except Exception:
                pass
        pr["locked"] = True
        out_res.append(pr)
    stats = dict(payload.get("stats") or {})
    stats["montant_total"] = None
    stats["locked"] = True
    return {"resultats": out_res, "entreprises": [], "stats": stats, "ready": True, "locked": True}


def _store_live_variants(payload: dict, cur_mtime: float) -> None:
    """Sérialise et met en cache les deux variantes (complète + bridée) + gzip."""
    import gzip
    import json
    import time
    full = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    pub = json.dumps(_strip_resultats_payload(payload), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    _LIVE_RESULTATS_CACHE["json_bytes"] = full
    _LIVE_RESULTATS_CACHE["gzip_bytes"] = gzip.compress(full, compresslevel=9)
    _LIVE_RESULTATS_CACHE["public_json_bytes"] = pub
    _LIVE_RESULTATS_CACHE["public_gzip_bytes"] = gzip.compress(pub, compresslevel=9)
    _LIVE_RESULTATS_CACHE["mtime"] = cur_mtime
    _LIVE_RESULTATS_CACHE["ts"] = time.time()


def _ensure_live_lock():
    import threading
    if _LIVE_RESULTATS_CACHE["lock"] is None:
        _LIVE_RESULTATS_CACHE["lock"] = threading.Lock()
    return _LIVE_RESULTATS_CACHE["lock"]


def _refresh_live_cache_bg():
    from backend.config import DB_PATH
    from export_resultats_to_front import build_front_payload
    try:
        with _ensure_live_lock():
            cur_mtime = DB_PATH.stat().st_mtime if DB_PATH.exists() else 0.0
            conn = get_db()
            try:
                payload = build_front_payload(db_path=DB_PATH, con=conn)
            finally:
                conn.close()
            _store_live_variants(payload, cur_mtime)
    except Exception:
        pass
    finally:
        _LIVE_RESULTATS_CACHE["building"] = False


def _ensure_live_cache_bg():
    import threading
    if not _LIVE_RESULTATS_CACHE["building"]:
        _LIVE_RESULTATS_CACHE["building"] = True
        threading.Thread(target=_refresh_live_cache_bg, daemon=True).start()


def warm_caches_bg():
    """Pré-chauffe en arrière-plan les caches bootstrap & résultats au démarrage."""
    import threading
    def _warm():
        try:
            _build_bootstrap_bytes()
        except Exception:
            pass
        _refresh_live_cache_bg()
    if not _LIVE_RESULTATS_CACHE["building"]:
        _LIVE_RESULTATS_CACHE["building"] = True
        threading.Thread(target=_warm, daemon=True).start()


@router.get("/data/resultats-live")
def get_resultats_live(request: Request, user: dict = Depends(require_user)):
    """
    Résultats et entreprises calculés dynamiquement depuis la base.
    - Offre Pro/Entreprise (feature « resultats ») : payload complet (attributaire,
      montant, bornes, aperçu, lien vers l'avis d'origine).
    - Offre Gratuit : payload BRIDÉ — liste des résultats disponibles sans l'attributaire,
      le montant ni les jetons d'ouverture (aperçu / avis). On vérifie l'offre AVANT
      d'exposer la donnée, plutôt que de tout envoyer puis masquer côté front.
    """
    import time
    from backend.config import DB_PATH
    from backend.plans import has_feature

    full_access = has_feature((user or {}).get("plan_id"), "resultats")

    now = time.time()
    cur_mtime = DB_PATH.stat().st_mtime if DB_PATH.exists() else 0.0
    if _LIVE_RESULTATS_CACHE["json_bytes"] is None:
        with _ensure_live_lock():
            if _LIVE_RESULTATS_CACHE["json_bytes"] is None:
                from export_resultats_to_front import build_front_payload
                conn = get_db()
                try:
                    payload = build_front_payload(db_path=DB_PATH, con=conn)
                finally:
                    conn.close()
                _store_live_variants(payload, cur_mtime)
    elif cur_mtime != _LIVE_RESULTATS_CACHE["mtime"] or (now - _LIVE_RESULTATS_CACHE["ts"]) >= _CACHE_TTL_SECONDS:
        _ensure_live_cache_bg()

    jb_key, gz_key = ("json_bytes", "gzip_bytes") if full_access else ("public_json_bytes", "public_gzip_bytes")
    jb = _LIVE_RESULTATS_CACHE.get(jb_key) or _LIVE_RESULTATS_CACHE.get("json_bytes")

    ae = (request.headers.get("accept-encoding") or "").lower()
    cache_hdrs = {
        "Cache-Control": "private, max-age=120, stale-while-revalidate=300",
        "Vary": "Accept-Encoding",
    }
    if "gzip" in ae:
        import gzip
        gz = _LIVE_RESULTATS_CACHE.get(gz_key)
        if gz is None:
            gz = gzip.compress(jb, compresslevel=6)
        cache_hdrs["Content-Encoding"] = "gzip"
        return Response(content=gz, media_type="application/json", headers=cache_hdrs)
    return Response(content=jb, media_type="application/json", headers=cache_hdrs)


# --------------------------------------------------------------------------- #
# Fonctionnalités premium (verrouillées par offre)
# --------------------------------------------------------------------------- #
@router.get("/export/csv")
def export_csv_file(user: dict = Depends(require_feature("export"))):
    """Export complet CSV — réservé aux offres Pro et Entreprise."""
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT * FROM annonces_avis ORDER BY id ASC")
    rows = c.fetchall()
    headers = [col[0] for col in c.description]
    csv_lines = [";".join(headers)]
    for r in rows:
        line = []
        for val in r:
            line.append("" if val is None else str(val).replace(";", ",").replace("\n", " ").replace("\r", ""))
        csv_lines.append(";".join(line))
    conn.close()
    content = "﻿" + "\n".join(csv_lines)
    return Response(
        content=content, media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=marches_publics_burkina_complet.csv"},
    )


@router.get("/resultats")
def list_resultats(
    user: dict = Depends(require_feature("resultats")),
    q: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=300),
    offset: int = Query(0, ge=0),
):
    """Résultats / attributions détaillés — offre Pro+."""
    conn = get_db()
    c = conn.cursor()
    conditions, params = [], []
    if q:
        conditions.append("(objet LIKE ? OR autorite_contractante LIKE ? OR reference_dossier LIKE ?)")
        like = f"%{q}%"; params.extend([like, like, like])
    where_sql = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    total = c.execute(f"SELECT COUNT(*) FROM resultats_marches {where_sql}", params).fetchone()[0]
    c.execute(f"""
        SELECT id, bulletin, date_parution, autorite_contractante, reference_dossier,
               objet, secteur_activite, methode_selection, date_deliberation, nombre_lots
        FROM resultats_marches {where_sql} ORDER BY id DESC LIMIT ? OFFSET ?
    """, params + [limit, offset])
    rows = [dict(r) for r in c.fetchall()]
    conn.close()
    return {"total": total, "limit": limit, "offset": offset, "results": rows}


@router.get("/entreprises")
def list_entreprises(
    user: dict = Depends(require_feature("entreprises")),
    q: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=500),
):
    """Répertoire des entreprises soumissionnaires (CRM) — offre Pro+."""
    conn = get_db()
    c = conn.cursor()
    conditions = [
        "nom_canonique IS NOT NULL",
        "LENGTH(TRIM(nom_canonique)) > 2",
        "UPPER(TRIM(nom_canonique)) NOT IN ('NON','OUI','OFFRE','AUCUN','NEANT','NÉANT','INCONNU','SOUMISSIONNAIRE INCONNU','RETENU','NON RETENU','CONFORME','NON CONFORME','ATTRIBUTAIRE','RAS','N/A','NA','BF','RE (S)','SOUMISSIONNAIRE','ENTREPRISE')",
    ]
    params = []
    if q:
        conditions.append("(nom_canonique LIKE ? OR ifu LIKE ? OR rccm LIKE ? OR telephone LIKE ? OR email LIKE ?)")
        like = f"%{q}%"; params.extend([like, like, like, like, like])
    where_sql = "WHERE " + " AND ".join(conditions)
    c.execute(f"""
        SELECT nom_canonique AS nom,
               MAX(ifu) AS ifu, MAX(rccm) AS rccm, MAX(telephone) AS telephone,
               MAX(email) AS email, MAX(adresse_bp) AS adresse,
               COUNT(*) AS soumissions,
               SUM(CASE WHEN est_attributaire = 1 THEN 1 ELSE 0 END) AS marches_gagnes,
               ROUND(100.0 * SUM(CASE WHEN est_attributaire = 1 THEN 1 ELSE 0 END) / COUNT(*)) AS taux_reussite,
               COALESCE(SUM(CASE WHEN est_attributaire = 1 THEN COALESCE(montant_corrige_ttc_max, montant_corrige_ttc_min, montant_lu_ttc_max, montant_lu_ttc_min, 0) ELSE 0 END), 0) AS montant_gagne
        FROM resultats_soumissionnaires {where_sql}
        GROUP BY nom_canonique ORDER BY marches_gagnes DESC, soumissions DESC LIMIT ?
    """, params + [limit])
    rows = [dict(r) for r in c.fetchall()]
    conn.close()
    return {"total": len(rows), "results": rows}


@router.get("/data/entreprise")
def get_entreprise_detail(
    t: str = Query(..., min_length=4),
    user: dict = Depends(require_user),
):
    """Fiche détaillée dynamique d'une entreprise depuis son jeton opaque."""
    import unicodedata
    from export_resultats_to_front import clean_contact_field, detect_ville

    nom = resolve_opaque_str(t, "ent", "Entreprise introuvable.")
    conn = get_db()
    c = conn.cursor()
    target = nom.strip()

    # Recherche rapide et indexée des alias (sans scan de table complet)
    unacc = "".join(c for c in unicodedata.normalize("NFD", target) if unicodedata.category(c) != "Mn").upper()
    cands = list(dict.fromkeys([target, target.upper(), target.lower(), target.title(), unacc]))
    ph = ",".join("?" * len(cands))

    c.execute(f"""
        SELECT DISTINCT nom_canonique 
        FROM resultats_soumissionnaires 
        WHERE nom_canonique IN ({ph}) 
           OR nom_soumissionnaire IN ({ph})
        ORDER BY CASE WHEN nom_canonique = ? THEN 0 ELSE 1 END
        LIMIT 1
    """, cands + cands + [target])
    canon_res = c.fetchone()

    # Si non trouvé exactement (ex: casse mixte 'La Générale de la Gastronomie (GEGA)'), recherche par sigle ou début de chaîne
    if not canon_res:
        import re
        sigle_m = re.search(r"\(([^)]+)\)", target)
        if sigle_m:
            sigle = sigle_m.group(1).strip()
            c.execute("SELECT DISTINCT nom_canonique FROM resultats_soumissionnaires WHERE nom_canonique LIKE ? OR nom_soumissionnaire LIKE ? LIMIT 1", (f"%({sigle})%", f"%({sigle})%"))
            canon_res = c.fetchone()
        if not canon_res and len(unacc) >= 6:
            c.execute("SELECT DISTINCT nom_canonique FROM resultats_soumissionnaires WHERE nom_canonique LIKE ? LIMIT 1", (f"{target[:12]}%",))
            canon_res = c.fetchone()
    canonical_target = canon_res[0] if (canon_res and canon_res[0]) else target

    c_list = list(dict.fromkeys([canonical_target, canonical_target.upper(), target, target.upper()]))
    ph2 = ",".join("?" * len(c_list))

    c.execute(f"""
        SELECT s.*, m.objet, m.autorite_contractante AS autorite, m.date_parution AS date,
               m.reference_dossier AS reference, m.secteur_activite AS secteur,
               m.annonce_avis_id AS avis_id, m.bulletin,
               l.numero_lot AS lot, l.intitule_lot AS intitule, l.est_infructueux AS infructueux,
               l.montant_attribue_min_fcfa, l.montant_attribue_max_fcfa,
               l.remarques_autorite, l.contacts_entreprises
        FROM resultats_soumissionnaires s
        LEFT JOIN resultats_marches m ON m.id = s.resultat_id
        LEFT JOIN resultats_lots l ON l.id = s.lot_id
        WHERE s.nom_canonique IN ({ph2})
        ORDER BY m.date_parution DESC, s.id DESC
    """, c_list)
    sub_rows = [dict(r) for r in c.fetchall()]
    conn.close()

    if not sub_rows:
        raise HTTPException(status_code=404, detail="Entreprise introuvable")

    profile = {
        "nom": sub_rows[0].get("nom_canonique") or target,
        "soumissions": len(sub_rows),
        "gagnes": 0,
        "conformes": 0,
        "montant_gagne": 0,
        "secteurs": set(),
        "ifu": None,
        "rccm": None,
        "tel": None,
        "email": None,
        "adresse": None,
        "ville": None,
        "groupement": False,
    }
    wins = []
    soumissions_list = []
    seen_wins = set()

    for r in sub_rows:
        conf = (r.get("conformite") or "").lower()
        if "conform" in conf and "non conform" not in conf:
            profile["conformes"] += 1
        if r.get("secteur"):
            profile["secteurs"].add(r["secteur"])
        if r.get("est_groupement"):
            profile["groupement"] = True

        c_tel, c_bp = clean_contact_field(r.get("telephone"), r.get("adresse_bp"))
        if not profile["ifu"] and r.get("ifu"):
            profile["ifu"] = str(r["ifu"]).strip()
        if not profile["rccm"] and r.get("rccm"):
            profile["rccm"] = str(r["rccm"]).strip()
        if not profile["tel"] and c_tel:
            profile["tel"] = c_tel
        if not profile["email"] and r.get("email"):
            profile["email"] = str(r["email"]).strip()
        if not profile["adresse"] and c_bp:
            profile["adresse"] = c_bp
        if not profile["ville"]:
            profile["ville"] = detect_ville(c_bp) or detect_ville(r.get("observations_motifs"))

        mt_offre = (
            r.get("montant_corrige_ttc_max") or r.get("montant_corrige_ttc_min")
            or r.get("montant_lu_ttc_max") or r.get("montant_lu_ttc_min")
            or r.get("montant_corrige_htva_max") or r.get("montant_corrige_htva_min")
            or r.get("montant_lu_htva_max") or r.get("montant_lu_htva_min")
        )
        mt_lot = r.get("montant_attribue_max_fcfa") or r.get("montant_attribue_min_fcfa") or mt_offre
        if r.get("est_attributaire"):
            profile["gagnes"] += 1
            if mt_offre:
                profile["montant_gagne"] += mt_offre
            wkey = (r.get("resultat_id"), r.get("lot"))
            if wkey not in seen_wins:
                seen_wins.add(wkey)
                wins.append({
                    "tok": encode_opaque_id("res", r.get("resultat_id")) if r.get("resultat_id") else None,
                    "avis_tok": encode_opaque_id("mkt", r.get("avis_id")) if r.get("avis_id") else None,
                    "resultat_id": r.get("resultat_id"),
                    "avis_id": r.get("avis_id"),
                    "objet": r.get("objet"),
                    "autorite": r.get("autorite"),
                    "date": r.get("date"),
                    "reference": r.get("reference"),
                    "lot": r.get("lot"),
                    "intitule": r.get("intitule"),
                    "montant": mt_lot,
                    "remarques_autorite": r.get("remarques_autorite"),
                })

        soumissions_list.append({
            "tok": encode_opaque_id("res", r.get("resultat_id")) if r.get("resultat_id") else None,
            "avis_tok": encode_opaque_id("mkt", r.get("avis_id")) if r.get("avis_id") else None,
            "resultat_id": r.get("resultat_id"),
            "avis_id": r.get("avis_id"),
            "objet": r.get("objet"),
            "autorite": r.get("autorite"),
            "date": r.get("date"),
            "lot": r.get("lot"),
            "est_attributaire": bool(r.get("est_attributaire")),
            "conformite": r.get("conformite"),
            "montant_offre": mt_offre,
            "observations": r.get("observations_motifs") or r.get("remarques_autorite"),
        })

    profile["tok"] = encode_opaque_id("ent", profile["nom"])
    profile["secteurs"] = sorted(profile["secteurs"])
    profile["taux_reussite"] = round(100 * profile["gagnes"] / profile["soumissions"]) if profile["soumissions"] else 0
    return {"entreprise": profile, "wins": wins, "soumissions": soumissions_list}


@router.get("/data/resultat")
def get_resultat_detail(
    t: str = Query(..., min_length=4),
    lot: Optional[str] = Query(None),
    user: dict = Depends(require_user),
):
    """Détail complet d'un résultat d'attribution depuis son jeton opaque."""
    conn = get_db()
    c = conn.cursor()
    raw_id = resolve_opaque_str(t, "res", "Résultat introuvable.").strip()
    marche_id = raw_id.split("#")[0].strip()
    lot_filter = lot or (raw_id.split("#")[1].strip() if "#" in raw_id else None)

    c.execute("SELECT * FROM resultats_marches WHERE id = ?", (marche_id,))
    row_m = c.fetchone()
    if not row_m:
        c.execute("SELECT * FROM resultats_marches WHERE annonce_avis_id = ? OR CAST(id AS TEXT) LIKE ? LIMIT 1", (marche_id, f"%{marche_id}%"))
        row_m = c.fetchone()

    if not row_m:
        conn.close()
        raise HTTPException(status_code=404, detail="Résultat introuvable")

    marche = dict(row_m)

    # Récupérer l'avis d'origine s'il est lié (permet l'affichage split-view instantané)
    avis_origine = None
    if marche.get("annonce_avis_id"):
        c.execute("""
            SELECT id, numero_bulletin, date_parution, pages, categorie_marche, type_procedure,
                   reference_dossier, autorite_contractante, ministere_tutelle, objet_marche,
                   allotissement_type, nombre_lots, budget_previsionnel_fcfa,
                   garantie_soumission_fcfa, cout_acquisition_dossier_fcfa,
                   source_financement, exercice_budgetaire, date_limite_depot,
                   heure_limite_depot, delai_execution_jours, lieu_depot_offres,
                   date_heure_ouverture_plis, qualifications_ou_agrement, contacts_renseignements
            FROM annonces_avis WHERE id = ?
        """, (marche["annonce_avis_id"],))
        row_a = c.fetchone()
        if row_a:
            avis_origine = dict(row_a)
            c.execute("SELECT numero_lot, titre, montant_fcfa, caution_fcfa FROM detail_lots WHERE annonce_id = ? ORDER BY id ASC", (marche["annonce_avis_id"],))
            avis_origine["lots"] = [dict(al) for al in c.fetchall()]

    # Récupérer les lots
    c.execute("SELECT * FROM resultats_lots WHERE resultat_id = ? ORDER BY numero_lot ASC", (marche["id"],))
    lots = [dict(l) for l in c.fetchall()]

    # Normaliser les seuils (calcul auto tolérance 5% si borne_inf présente mais tolérance absente)
    for l in lots:
        binf = l.get("borne_inf_basse_fcfa")
        tol = l.get("seuil_tolerance_5pct_fcfa")
        if binf and not tol:
            l["seuil_tolerance_5pct_fcfa"] = round(binf * 0.95)
            l["seuil_tolerance_calcule"] = True

    # Récupérer tous les soumissionnaires triés strictement par lot puis rang croissant (1er, 2e, 3e...)
    c.execute("""
        SELECT s.*, l.numero_lot 
        FROM resultats_soumissionnaires s
        LEFT JOIN resultats_lots l ON l.id = s.lot_id
        WHERE s.resultat_id = ?
        ORDER BY l.numero_lot ASC,
                 CASE WHEN s.rang_numerique IS NOT NULL AND s.rang_numerique > 0 THEN 0 ELSE 1 END,
                 s.rang_numerique ASC,
                 s.est_attributaire DESC,
                 s.id ASC
    """, (marche["id"],))
    soums = [dict(s) for s in c.fetchall()]
    conn.close()

    # Organiser les soumissionnaires par lot
    soums_by_lot = {}
    for s in soums:
        canon = s.get("nom_canonique") or s.get("nom_soumissionnaire")
        if canon:
            s["ent_tok"] = encode_opaque_id("ent", canon)
        num_lot = str(s.get("numero_lot") or s.get("lot_id") or "1")
        soums_by_lot.setdefault(num_lot, []).append(s)

    for l in lots:
        num_lot = str(l.get("numero_lot") or "1")
        l["soumissionnaires"] = soums_by_lot.get(num_lot, [])

    marche["tok"] = encode_opaque_id("res", marche["id"])
    if avis_origine:
        avis_origine["tok"] = encode_opaque_id("mkt", avis_origine["id"])
        avis_origine["auth_tok"] = encode_opaque_id("aut", avis_origine.get("autorite_contractante") or "")

    return {
        "marche": marche,
        "lots": lots,
        "avis": avis_origine,
        "selected_lot": lot_filter,
    }
