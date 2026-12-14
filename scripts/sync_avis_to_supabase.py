#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/sync_avis_to_supabase.py
================================
Synchronise de façon idempotente les avis et leurs lots depuis SQLite locale
(``marches_publics_burkina.db``) vers Supabase PostgreSQL :
  - via ``DATABASE_URL`` (psycopg2 direct) si défini,
  - sinon via l'API REST PostgREST (``SUPABASE_URL`` + ``SUPABASE_SECRET_KEY``).

Usage :
    python scripts/sync_avis_to_supabase.py --since 2026-11-01
    python scripts/sync_avis_to_supabase.py --since 2026-11-01 --dry-run
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

try:
    from dotenv import load_dotenv

    _ROOT_ENV = Path(__file__).resolve().parent.parent / ".env"
    if _ROOT_ENV.is_file():
        load_dotenv(_ROOT_ENV)
except Exception:
    pass


_AVIS_COLS = (
    "id",
    "source_file",
    "numero_bulletin",
    "date_parution",
    "pages",
    "categorie_marche",
    "type_procedure",
    "reference_dossier",
    "autorite_contractante",
    "ministere_tutelle",
    "objet_marche",
    "allotissement_type",
    "nombre_lots",
    "budget_previsionnel_fcfa",
    "garantie_soumission_fcfa",
    "cout_acquisition_dossier_fcfa",
    "source_financement",
    "exercice_budgetaire",
    "date_limite_depot",
    "heure_limite_depot",
    "delai_execution_jours",
    "delai_validite_offres_jours",
    "lieu_depot_offres",
    "date_heure_ouverture_plis",
    "lieu_ouverture_plis",
    "marche_reserve",
    "qualifications_ou_agrement",
    "contacts_renseignements",
    "signataire_nom_fonction",
    "remarque",
    "json_brut",
    "secteur_activite",
    "texte_integral",
    "date_parution_iso",
    "date_limite_depot_iso",
    "criteres_eligibilite",
)


def load_local_avis(db_path: str, since_iso: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[str]]:
    """Charge depuis SQLite les avis >= since_iso (et N4521+) ainsi que leurs detail_lots."""
    conn = sqlite3.connect(f"file:{Path(db_path).resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        cols_sql = ", ".join(_AVIS_COLS)
        rows = conn.execute(
            f"""
            SELECT {cols_sql}
            FROM annonces_avis
            WHERE date_parution_iso >= ? OR id >= 'Quotidien_N4521'
            ORDER BY id
            """,
            (since_iso,),
        ).fetchall()
        avis_dicts = [{c: r[c] for c in _AVIS_COLS} for r in rows]
        ids = [r["id"] for r in rows]

        lots_dicts: List[Dict[str, Any]] = []
        if ids:
            placeholders = ",".join("?" for _ in ids)
            lot_rows = conn.execute(
                f"""
                SELECT annonce_id, numero_lot, titre, description, montant_fcfa, caution_fcfa
                FROM detail_lots
                WHERE annonce_id IN ({placeholders})
                ORDER BY id
                """,
                ids,
            ).fetchall()
            lots_dicts = [
                {
                    "annonce_id": lr["annonce_id"],
                    "numero_lot": lr["numero_lot"],
                    "titre": lr["titre"],
                    "description": lr["description"],
                    "montant_fcfa": lr["montant_fcfa"],
                    "caution_fcfa": lr["caution_fcfa"],
                }
                for lr in lot_rows
            ]
        return avis_dicts, lots_dicts, ids
    finally:
        conn.close()


def _chunks(seq: List[Any], size: int) -> Iterable[List[Any]]:
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


def _rest_request(
    url: str,
    api_key: str,
    *,
    method: str = "GET",
    payload: Optional[Any] = None,
    prefer: Optional[str] = None,
) -> Any:
    headers = {
        "apikey": api_key,
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    if prefer:
        headers["Prefer"] = prefer
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw.strip() else None
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} sur {method} {url}: {body[:500]}") from exc


def _detect_remote_columns(base_url: str, api_key: str, table: str) -> Set[str]:
    rows = _rest_request(f"{base_url}/rest/v1/{table}?limit=1", api_key, method="GET") or []
    if not rows:
        return set()
    return set(rows[0].keys())


def sync_via_rest(
    supabase_url: str,
    secret_key: str,
    avis_dicts: List[Dict[str, Any]],
    lots_dicts: List[Dict[str, Any]],
    ids: List[str],
) -> None:
    """Synchronise annonces_avis et detail_lots via l'API REST PostgREST de Supabase."""
    base_url = supabase_url.rstrip("/")
    remote_avis_cols = _detect_remote_columns(base_url, secret_key, "annonces_avis")
    remote_lot_cols = _detect_remote_columns(base_url, secret_key, "detail_lots")
    if not remote_avis_cols:
        raise RuntimeError("Impossible de détecter les colonnes distantes de annonces_avis sur Supabase.")

    print(
        f"Colonnes Supabase détectées : annonces_avis={len(remote_avis_cols)} "
        f"(date_parution_iso={'date_parution_iso' in remote_avis_cols}, "
        f"criteres_eligibilite={'criteres_eligibilite' in remote_avis_cols})"
    )

    # 1. Supprimer les anciens IDs non canoniques Q4544 / Q4545
    for prefix in ("Q4544_AVIS_", "Q4545_AVIS_"):
        q = urllib.parse.quote(f"{prefix}*", safe="")
        _rest_request(f"{base_url}/rest/v1/annonces_avis?id=like.{q}", secret_key, method="DELETE")

    # 2. Upsert annonces_avis par lots de 30 (avec champs nettoyés sur les colonnes présentes côté Supabase)
    allowed_avis_cols = [c for c in _AVIS_COLS if c in remote_avis_cols]
    upserted_avis = 0
    for batch in _chunks(avis_dicts, 30):
        payload = [{c: row.get(c) for c in allowed_avis_cols} for row in batch]
        _rest_request(
            f"{base_url}/rest/v1/annonces_avis?on_conflict=id",
            secret_key,
            method="POST",
            payload=payload,
            prefer="resolution=merge-duplicates,return=minimal",
        )
        upserted_avis += len(payload)

    # 3. Remplacer detail_lots pour tous les IDs synchronisés
    for id_batch in _chunks(ids, 40):
        in_expr = ",".join(urllib.parse.quote(str(x), safe="") for x in id_batch)
        _rest_request(
            f"{base_url}/rest/v1/detail_lots?annonce_id=in.({in_expr})",
            secret_key,
            method="DELETE",
        )

    allowed_lot_cols = (
        [c for c in ("annonce_id", "numero_lot", "titre", "description", "montant_fcfa", "caution_fcfa") if c in remote_lot_cols]
        if remote_lot_cols
        else ["annonce_id", "numero_lot", "titre", "description", "montant_fcfa", "caution_fcfa"]
    )
    inserted_lots = 0
    for lot_batch in _chunks(lots_dicts, 80):
        payload = [{c: row.get(c) for c in allowed_lot_cols} for row in lot_batch]
        _rest_request(
            f"{base_url}/rest/v1/detail_lots",
            secret_key,
            method="POST",
            payload=payload,
            prefer="return=minimal",
        )
        inserted_lots += len(payload)

    print(f"Synchronisation REST Supabase terminée : {upserted_avis} avis et {inserted_lots} lots synchronisés.")


def sync_to_postgres(database_url: str, avis_dicts: List[Dict[str, Any]], lots_dicts: List[Dict[str, Any]], ids: List[str]) -> None:
    """Exécute l'upsert PostgreSQL direct de façon transactionnelle et idempotente."""
    import psycopg2
    import psycopg2.extras

    avis_tuples = [tuple(r.get(c) for c in _AVIS_COLS) for r in avis_dicts]
    lots_tuples = [
        (r["annonce_id"], r["numero_lot"], r["titre"], r["description"], r["montant_fcfa"], r["caution_fcfa"])
        for r in lots_dicts
    ]

    conn = psycopg2.connect(database_url)
    try:
        with conn.cursor() as cur:
            cur.execute("ALTER TABLE annonces_avis ADD COLUMN IF NOT EXISTS date_parution_iso TEXT;")
            cur.execute("ALTER TABLE annonces_avis ADD COLUMN IF NOT EXISTS date_limite_depot_iso TEXT;")
            cur.execute("ALTER TABLE annonces_avis ADD COLUMN IF NOT EXISTS criteres_eligibilite TEXT;")
            cur.execute("DELETE FROM annonces_avis WHERE id LIKE 'Q4544_AVIS_%' OR id LIKE 'Q4545_AVIS_%';")

            cols_sql = ", ".join(_AVIS_COLS)
            update_cols = ", ".join(f"{c} = EXCLUDED.{c}" for c in _AVIS_COLS if c != "id")
            upsert_sql = f"""
                INSERT INTO annonces_avis ({cols_sql})
                VALUES %s
                ON CONFLICT (id) DO UPDATE SET {update_cols};
            """
            psycopg2.extras.execute_values(cur, upsert_sql, avis_tuples, page_size=100)

            if ids:
                cur.execute("DELETE FROM detail_lots WHERE annonce_id = ANY(%s);", (ids,))
            if lots_tuples:
                psycopg2.extras.execute_values(
                    cur,
                    "INSERT INTO detail_lots (annonce_id, numero_lot, titre, description, montant_fcfa, caution_fcfa) VALUES %s;",
                    lots_tuples,
                    page_size=200,
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Synchronise annonces_avis + detail_lots vers Supabase PostgreSQL")
    parser.add_argument("--since", default="2026-11-01", help="Date ISO minimale (défaut: 2026-11-01)")
    parser.add_argument("--db", default="marches_publics_burkina.db", help="Chemin base SQLite source")
    parser.add_argument("--dry-run", action="store_true", help="Vérifie uniquement les volumes sans écrire sur Supabase")
    args = parser.parse_args()

    avis_dicts, lots_dicts, ids = load_local_avis(args.db, args.since)
    print(f"Préparé depuis {args.db} (>= {args.since}) : {len(avis_dicts)} avis, {len(lots_dicts)} lots.")

    if args.dry_run:
        print("Mode --dry-run : aucune écriture Supabase effectuée.")
        return

    db_url = os.environ.get("DATABASE_URL") or os.environ.get("SUPABASE_DB_URL") or ""
    if db_url:
        sync_to_postgres(db_url, avis_dicts, lots_dicts, ids)
        print(f"Synchronisation PostgreSQL directe terminée : {len(avis_dicts)} avis et {len(lots_dicts)} lots mis à jour.")
        return

    supa_url = os.environ.get("SUPABASE_URL") or ""
    supa_key = os.environ.get("SUPABASE_SECRET_KEY") or os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or ""
    if supa_url and supa_key:
        sync_via_rest(supa_url, supa_key, avis_dicts, lots_dicts, ids)
        return

    raise SystemExit(
        "Ni DATABASE_URL ni (SUPABASE_URL + SUPABASE_SECRET_KEY) ne sont définis dans l'environnement (.env)."
    )


if __name__ == "__main__":
    main()
