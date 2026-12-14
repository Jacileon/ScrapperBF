#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backend/routes_suivis.py
========================
Favoris : suivre un marché, lister ses marchés suivis, changer leur statut,
les retirer. Socle de l'alerte résultat « boucle fermée » (backend/alertes_resultats.py).
Toutes les routes exigent un utilisateur connecté.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel

from backend.db import get_db
from backend.deps import plan_of, require_feature, require_user, resolve_opaque_str
from backend.plans import get_quota
from backend.security import encode_opaque_id

router = APIRouter(prefix="/api/suivis", tags=["suivis"])

_STATUTS = {"suivi", "je_soumissionne", "abandonne"}


class SuiviIn(BaseModel):
    tok: Optional[str] = None
    avis_id: Optional[str] = None
    statut: Optional[str] = None
    note: Optional[str] = None


class SuiviPatch(BaseModel):
    statut: Optional[str] = None
    note: Optional[str] = None


@router.get("")
def list_suivis(user: dict = Depends(require_user)):
    """Cockpit des marchés suivis : infos DAO complètes, avancement dossier, lots & résultat."""
    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT s.avis_id, s.statut, s.note, s.cree_le,
                   a.objet_marche                 AS objet,
                   a.autorite_contractante        AS autorite,
                   a.ministere_tutelle            AS ministere,
                   a.secteur_activite             AS secteur,
                   a.categorie_marche             AS categorie,
                   a.type_procedure               AS type,
                   a.numero_bulletin              AS bulletin,
                   a.pages                        AS pages,
                   a.date_parution                AS date_parution,
                   a.date_limite_depot            AS date_limite,
                   a.heure_limite_depot           AS heure_limite,
                   a.budget_previsionnel_fcfa     AS budget,
                   a.garantie_soumission_fcfa     AS caution,
                   a.cout_acquisition_dossier_fcfa AS cout_dao,
                   a.source_financement           AS financement,
                   a.exercice_budgetaire          AS exercice,
                   a.reference_dossier            AS reference,
                   a.nombre_lots                  AS nombre_lots,
                   a.allotissement_type           AS allotissement,
                   a.lieu_depot_offres            AS lieu_depot,
                   a.date_heure_ouverture_plis    AS date_ouverture,
                   a.lieu_ouverture_plis          AS lieu_ouverture,
                   a.delai_execution_jours        AS delai_execution,
                   a.delai_validite_offres_jours  AS delai_validite,
                   a.qualifications_ou_agrement   AS qualifications,
                   a.contacts_renseignements      AS contacts,
                   a.marche_reserve               AS marche_reserve,
                   a.signataire_nom_fonction      AS signataire,
                   d.id                           AS dossier_id,
                   (SELECT COUNT(*) FROM dossier_pieces dp WHERE dp.dossier_id = d.id) AS pieces_total,
                   (SELECT SUM(CASE WHEN dp.coche = 1 THEN 1 ELSE 0 END) FROM dossier_pieces dp WHERE dp.dossier_id = d.id) AS pieces_cochees,
                   (SELECT r.id FROM resultats_marches r
                      WHERE r.annonce_avis_id = s.avis_id LIMIT 1) AS resultat_id,
                   (SELECT rl.attributaire_nom FROM resultats_lots rl
                      JOIN resultats_marches rm ON rm.id = rl.resultat_id
                      WHERE rm.annonce_avis_id = s.avis_id AND rl.attributaire_nom IS NOT NULL
                      LIMIT 1) AS attributaire_nom,
                   (SELECT COALESCE(rl.montant_attribue_max_fcfa, rl.montant_attribue_min_fcfa)
                      FROM resultats_lots rl
                      JOIN resultats_marches rm ON rm.id = rl.resultat_id
                      WHERE rm.annonce_avis_id = s.avis_id
                      LIMIT 1) AS montant_attribue,
                   (SELECT MAX(rl.est_infructueux) FROM resultats_lots rl
                      JOIN resultats_marches rm ON rm.id = rl.resultat_id
                      WHERE rm.annonce_avis_id = s.avis_id) AS est_infructueux
            FROM suivis s
            LEFT JOIN annonces_avis a ON a.id = s.avis_id
            LEFT JOIN dossiers d ON d.user_id = s.user_id AND d.avis_id = s.avis_id
            WHERE s.user_id = ?
            ORDER BY s.cree_le DESC
            """,
            (user["id"],),
        ).fetchall()
        results = []
        for r in rows:
            d = dict(r)
            d["avis_tok"] = encode_opaque_id("mkt", d["avis_id"]) if d.get("avis_id") else None
            d["resultat_tok"] = encode_opaque_id("res", d["resultat_id"]) if d.get("resultat_id") else None
            if d.get("dossier_id"):
                d["dossier_tok"] = encode_opaque_id("dos", d["dossier_id"], owner_id=user["id"])
            ref = (d.get("reference") or "").strip().upper()
            d["communiques_lies"] = []
            if ref and ref != "N/A":
                try:
                    coms = conn.execute(
                        """SELECT id, type_communique, numero_bulletin, date_parution, motif_action, nouvelle_date_limite
                           FROM communiques
                           WHERE UPPER(COALESCE(reference_marche_lie, '')) = ?
                              OR UPPER(COALESCE(reference_normalisee, '')) = ?
                           ORDER BY id DESC LIMIT 5""",
                        (ref, ref),
                    ).fetchall()
                    d["communiques_lies"] = [
                        {
                            "tok": encode_opaque_id("com", c_row["id"]),
                            "type": c_row["type_communique"],
                            "bulletin": c_row["numero_bulletin"],
                            "date_parution": c_row["date_parution"],
                            "motif": c_row["motif_action"],
                            "nouvelle_date": c_row["nouvelle_date_limite"],
                        }
                        for c_row in coms
                    ]
                except Exception:
                    d["communiques_lies"] = []
            results.append(d)
        cockpit_stats = {
            "total": len(results),
            "je_soumissionne": sum(1 for x in results if x.get("statut") == "je_soumissionne"),
            "avec_resultat": sum(1 for x in results if x.get("resultat_id")),
            "avec_communique": sum(1 for x in results if x.get("communiques_lies")),
            "budget_cumule": sum(int(x["budget"]) for x in results if x.get("budget")),
        }
        return {"results": results, "total": len(results), "cockpit_stats": cockpit_stats}
    finally:
        conn.close()


@router.post("/check-alertes")
def check_suivis_et_coffre_alertes(user: dict = Depends(require_user)):
    """Vérifie les communiqués liés aux avis suivis et les pièces coffre-fort expirant à J-15/J-5 (Entreprise)."""
    from datetime import datetime as _dt
    if plan_of(user) != "entreprise" and (user.get("role") or "user") != "admin":
        raise HTTPException(
            status_code=402,
            detail="Les alertes automatiques sur communiqués et rappels J-15/J-5 des pièces ASF/CNSS/DRT sont réservées à l'offre Entreprise.",
        )
    conn = get_db()
    created_com = 0
    created_exp = 0
    try:
        rows = conn.execute(
            """SELECT s.avis_id, a.reference_dossier, a.objet_marche
               FROM suivis s JOIN annonces_avis a ON a.id = s.avis_id
               WHERE s.user_id = ?""",
            (user["id"],),
        ).fetchall()
        for r in rows:
            ref = (r["reference_dossier"] or "").strip().upper()
            if not ref or ref == "N/A":
                continue
            coms = conn.execute(
                """SELECT id, type_communique, numero_bulletin, motif_action, nouvelle_date_limite
                   FROM communiques
                   WHERE UPPER(COALESCE(reference_marche_lie, '')) = ?
                      OR UPPER(COALESCE(reference_normalisee, '')) = ?""",
                (ref, ref),
            ).fetchall()
            for c_row in coms:
                titre = f"Communiqué ({c_row['type_communique'] or 'Avis'}) sur marché suivi {ref}"
                exists = conn.execute(
                    "SELECT 1 FROM notifications WHERE user_id = ? AND type = 'communique' AND titre = ?",
                    (user["id"], titre),
                ).fetchone()
                if not exists:
                    msg = f"Le bulletin {c_row['numero_bulletin'] or ''} contient un communiqué ({c_row['motif_action'] or c_row['type_communique']}) concernant « {(r['objet_marche'] or '')[:90]} »."
                    if c_row["nouvelle_date_limite"]:
                        msg += f" Nouvelle date limite : {c_row['nouvelle_date_limite']}."
                    conn.execute(
                        "INSERT INTO notifications (user_id, type, titre, message) VALUES (?, 'communique', ?, ?)",
                        (user["id"], titre, msg),
                    )
                    created_com += 1

        # Vérifier les pièces du coffre-fort avec date_expiration (J-15 / J-5)
        try:
            docs = conn.execute(
                "SELECT id, nom, type, date_expiration FROM coffre_documents WHERE user_id = ? AND date_expiration IS NOT NULL AND date_expiration != ''",
                (user["id"],),
            ).fetchall()
            today = _dt.utcnow().date()
            for doc in docs:
                try:
                    exp_d = _dt.strptime(str(doc["date_expiration"])[:10], "%Y-%m-%d").date()
                except Exception:
                    continue
                days = (exp_d - today).days
                if days <= 15:
                    seuil_lbl = "EXPIRÉ" if days < 0 else ("J-5 URGENT" if days <= 5 else "J-15")
                    titre = f"[{seuil_lbl}] Renouvellement pièce : {doc['nom']}"
                    exists = conn.execute(
                        "SELECT 1 FROM notifications WHERE user_id = ? AND type = 'expiration_piece' AND titre = ?",
                        (user["id"], titre),
                    ).fetchone()
                    if not exists:
                        msg = f"Votre pièce administrative « {doc['nom']} » expire le {exp_d.isoformat()} (dans {days} jour(s)). Pensez à la renouveler (ASF, CNSS, DRT) avant dépôt."
                        conn.execute(
                            "INSERT INTO notifications (user_id, type, titre, message) VALUES (?, 'expiration_piece', ?, ?)",
                            (user["id"], titre, msg),
                        )
                        created_exp += 1
        except Exception:
            pass

        conn.commit()
        return {"ok": True, "alertes_communiques": created_com, "rappels_pieces": created_exp}
    finally:
        conn.close()


@router.get("/ids")
def list_suivi_ids(user: dict = Depends(require_user)):
    """Liste légère des jetons opaques suivis (pour griser/activer les boutons côté front)."""
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT avis_id FROM suivis WHERE user_id = ?", (user["id"],)
        ).fetchall()
        return [encode_opaque_id("mkt", r[0]) for r in rows]
    finally:
        conn.close()


@router.post("")
def add_suivi(body: SuiviIn, user: dict = Depends(require_user)):
    """Suivre un marché (idempotent : met à jour le statut si déjà suivi)."""
    avis_id = resolve_opaque_str(body.tok, "mkt", "Marché introuvable.") if body.tok else (body.avis_id or "")
    if body.avis_id and not body.tok:
        if body.avis_id.startswith("mkt_"):
            avis_id = resolve_opaque_str(body.avis_id, "mkt", "Marché introuvable.")
        else:
            raise HTTPException(status_code=404, detail="Jeton de marché invalide.")
    statut = body.statut if body.statut in _STATUTS else "suivi"
    conn = get_db()
    try:
        exists = conn.execute(
            "SELECT 1 FROM annonces_avis WHERE id = ?", (avis_id,)
        ).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail="Marché introuvable.")
        already = conn.execute(
            "SELECT 1 FROM suivis WHERE user_id = ? AND avis_id = ?", (user["id"], avis_id)
        ).fetchone()
        if not already:
            max_suivis = get_quota(plan_of(user), "suivis_max")
            if max_suivis is not None and max_suivis >= 0:
                cur_cnt = conn.execute(
                    "SELECT COUNT(*) FROM suivis WHERE user_id = ?", (user["id"],)
                ).fetchone()[0]
                if cur_cnt >= int(max_suivis):
                    raise HTTPException(
                        status_code=402,
                        detail=f"Limite atteinte ({int(max_suivis)} marché suivi en {plan_of(user).capitalize()}). Passez à Pro ou Entreprise pour suivre plus de marchés.",
                    )
        conn.execute(
            """INSERT INTO suivis (user_id, avis_id, statut, note)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(user_id, avis_id)
               DO UPDATE SET statut = excluded.statut,
                             note = COALESCE(excluded.note, suivis.note)""",
            (user["id"], avis_id, statut, body.note),
        )
        conn.commit()
        return {"ok": True, "avis_tok": encode_opaque_id("mkt", avis_id), "statut": statut}
    finally:
        conn.close()


@router.patch("/{avis_ref}")
def update_suivi(avis_ref: str, body: SuiviPatch, user: dict = Depends(require_user)):
    """Changer le statut (ex. « je_soumissionne ») ou la note d'un marché suivi."""
    avis_id = resolve_opaque_str(avis_ref, "mkt", "Suivi introuvable.")
    fields, params = [], []
    if body.statut is not None:
        if body.statut not in _STATUTS:
            raise HTTPException(status_code=400, detail="Statut invalide.")
        fields.append("statut = ?")
        params.append(body.statut)
    if body.note is not None:
        fields.append("note = ?")
        params.append(body.note)
    if not fields:
        return {"ok": True}
    params.extend([user["id"], avis_id])
    conn = get_db()
    try:
        cur = conn.execute(
            f"UPDATE suivis SET {', '.join(fields)} WHERE user_id = ? AND avis_id = ?",
            params,
        )
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Suivi introuvable.")
        return {"ok": True}
    finally:
        conn.close()


@router.delete("/{avis_ref}")
def remove_suivi(avis_ref: str, user: dict = Depends(require_user)):
    """Retirer un marché des suivis."""
    avis_id = resolve_opaque_str(avis_ref, "mkt", "Suivi introuvable.")
    conn = get_db()
    try:
        conn.execute(
            "DELETE FROM suivis WHERE user_id = ? AND avis_id = ?",
            (user["id"], avis_id),
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@router.get("/{avis_ref}/export")
def export_dossier_suivi(
    avis_ref: str,
    fmt: str = Query("csv"),
    user: dict = Depends(require_feature("export")),
):
    """Export d'un dossier suivi : CSV pour Pro+, Dossier complet HTML/imprimable pour Entreprise."""
    import csv
    import html as _html
    import io

    avis_id = resolve_opaque_str(avis_ref, "mkt", "Marché introuvable.")
    fmt_clean = (fmt or "csv").strip().lower()
    if fmt_clean not in ("csv", "html"):
        raise HTTPException(status_code=400, detail="Format supporté : csv ou html.")
    if fmt_clean == "html" and plan_of(user) != "entreprise":
        raise HTTPException(
            status_code=402,
            detail="L'export du dossier complet imprimable est réservé à l'offre Entreprise.",
        )

    conn = get_db()
    try:
        avis = conn.execute("SELECT * FROM annonces_avis WHERE id = ?", (avis_id,)).fetchone()
        if not avis:
            raise HTTPException(status_code=404, detail="Marché introuvable.")
        a = dict(avis)
        suivi = conn.execute(
            "SELECT statut, note FROM suivis WHERE user_id = ? AND avis_id = ?",
            (user["id"], avis_id),
        ).fetchone()
        lots = conn.execute(
            "SELECT numero_lot, titre, montant_fcfa, caution_fcfa FROM detail_lots WHERE annonce_id = ? ORDER BY numero_lot",
            (avis_id,),
        ).fetchall()

        if fmt_clean == "csv":
            buf = io.StringIO()
            w = csv.writer(buf, delimiter=";")
            w.writerow(["Champ", "Valeur"])
            for k, lbl in (
                ("reference_dossier", "Référence"),
                ("objet_marche", "Objet"),
                ("autorite_contractante", "Autorité contractante"),
                ("type_procedure", "Procédure"),
                ("secteur_activite", "Secteur"),
                ("budget_previsionnel_fcfa", "Budget prévisionnel (FCFA)"),
                ("garantie_soumission_fcfa", "Caution (FCFA)"),
                ("date_limite_depot", "Date limite"),
                ("lieu_depot_offres", "Lieu de dépôt"),
            ):
                w.writerow([lbl, a.get(k) or ""])
            if suivi:
                w.writerow(["Statut suivi", suivi["statut"] or ""])
                w.writerow(["Note interne", suivi["note"] or ""])
            for lr in lots:
                w.writerow([f"Lot {lr['numero_lot']}", f"{lr['titre']} | Budget: {lr['montant_fcfa'] or 'N.C.'} | Caution: {lr['caution_fcfa'] or 'N.C.'}"])
            return Response(
                content="\ufeff" + buf.getvalue(),
                media_type="text/csv; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="dossier-{avis_ref}.csv"'},
            )

        # Format HTML complet (Entreprise) : fiche + lots + checklist + prévisions V2
        from backend.scoring import score_marche
        sc = score_marche(conn, a, None)
        pv = sc.get("prevision_prix") or {}
        pieces_rows = []
        dos = conn.execute("SELECT id FROM dossiers WHERE user_id = ? AND avis_id = ?", (user["id"], avis_id)).fetchone()
        if dos:
            pieces_rows = conn.execute("SELECT libelle, coche FROM dossier_pieces WHERE dossier_id = ?", (dos[0],)).fetchall()

        lots_html = "".join(
            f"<tr><td>Lot {lr['numero_lot']}</td><td>{_html.escape(str(lr['titre'] or ''))}</td><td>{lr['montant_fcfa'] or 'N.C.'}</td><td>{lr['caution_fcfa'] or 'N.C.'}</td></tr>"
            for lr in lots
        ) or "<tr><td colspan='4'>Lot unique / non détaillé</td></tr>"
        pieces_html = "".join(
            f"<li>[{'✓' if p['coche'] else ' '}] {_html.escape(str(p['libelle'] or ''))}</li>"
            for p in pieces_rows
        ) or "<li>Aucune pièce personnalisée enregistrée.</li>"
        doc_html = (
            "<!doctype html><html lang='fr'><head><meta charset='utf-8'>"
            f"<title>Dossier · {_html.escape(str(a.get('reference_dossier') or 'Veille BF'))}</title>"
            "<style>body{font-family:system-ui,sans-serif;max-width:860px;margin:32px auto;padding:0 20px;color:#0f172a}"
            "h1{font-size:20px;color:#065f46}table{width:100%;border-collapse:collapse;margin:14px 0}"
            "th,td{border:1px solid #cbd5e1;padding:8px 10px;text-align:left;font-size:13px}th{background:#f1f5f9}</style></head><body>"
            f"<h1>{_html.escape(str(a.get('objet_marche') or 'Dossier de soumission'))}</h1>"
            f"<p><strong>Référence :</strong> {_html.escape(str(a.get('reference_dossier') or '—'))} · "
            f"<strong>Autorité :</strong> {_html.escape(str(a.get('autorite_contractante') or '—'))}</p>"
            f"<p><strong>Dépôt :</strong> {_html.escape(str(a.get('date_limite_depot') or '—'))} — {_html.escape(str(a.get('lieu_depot_offres') or '—'))}</p>"
            "<h2>Prévisions stratégiques V2</h2>"
            f"<p>Concurrents attendus : <strong>~{sc.get('concurrents_attendus') or '—'}</strong> · "
            f"Borne inf. DGCMEF : <strong>{pv.get('borne_inf_pred') or '—'} FCFA</strong> · "
            f"Prix recommandé : <strong>{pv.get('prix_recommande') or '—'} FCFA</strong></p>"
            "<h2>Lots</h2><table><thead><tr><th>Lot</th><th>Intitulé</th><th>Budget</th><th>Caution</th></tr></thead>"
            f"<tbody>{lots_html}</tbody></table>"
            f"<h2>Checklist pièces administratives</h2><ul>{pieces_html}</ul>"
            "</body></html>"
        )
        return Response(
            content=doc_html,
            media_type="text/html; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="dossier-complet-{avis_ref}.html"'},
        )
    finally:
        conn.close()
