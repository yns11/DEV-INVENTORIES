"""Génération du journal de comptage VRAC GENERIQUE.

Remplace la chaîne Power Query DATA → (BDL ∪ ECLATEE ∪ MOMOK) − A EXCLURE → JOURNAL.

Différences avec l'ancien processus :
- lot idempotent (clé unique) : impossible de poster deux fois le même contenu ;
- chaque ligne conserve sa décomposition (BDL / MOM_OK / éclatement par parent) ;
- l'écart vs stock livre au cut-off est calculé et valorisé au prix gelé ;
- workflow d'approbation Finance avant export / comptabilisation.
"""
from __future__ import annotations

import hashlib
import io
from collections import defaultdict

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.models.orm import (
    Campaign,
    CountLine,
    CountSheet,
    JournalLine,
    JournalRun,
    Zone,
    utcnow,
)
from app.services import engine as engine_svc


def generate_journal(db: Session, campaign_id: int, actor: str) -> JournalRun:
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        raise HTTPException(404, "Campagne introuvable")
    if campaign.status not in ("COMPTAGE_OUVERT", "RECOMPTAGE", "RECONCILIATION", "APPROBATION_FINANCE"):
        raise HTTPException(409, f"Journal non générable au statut {campaign.status}")

    ctx = engine_svc.load_context(db, campaign_id)

    # périmètre : zones VRAC_GENERIQUE uniquement
    zone_ids = {z.id for z in ctx.zones.values() if z.count_type == "VRAC_GENERIQUE"}
    sheets = {
        s.id: s
        for s in db.scalars(
            select(CountSheet).where(
                CountSheet.campaign_id == campaign_id,
                CountSheet.deleted.is_(False),
                CountSheet.zone_id.in_(zone_ids or {-1}),
            )
        )
    }
    lines = [
        l
        for l in db.scalars(
            select(CountLine).where(
                CountLine.campaign_id == campaign_id, CountLine.deleted.is_(False)
            )
        )
        if l.sheet_id in sheets
    ]

    engine_svc.validate_lines(ctx, lines, sheets)
    blocking = [
        l for l in lines
        if l.anomalies and any(a in engine_svc.BLOCKING for a in l.anomalies)
    ]
    if blocking:
        raise HTTPException(
            409,
            f"{len(blocking)} ligne(s) avec anomalie bloquante : corriger avant de générer le journal "
            f"(ex : feuille {blocking[0].sheet_id}, ligne {blocking[0].line_no}, réf « {blocking[0].ref_raw} »)",
        )

    # arbitrage double comptage (règle partagée avec le moteur) : passe 3 prime,
    # sinon moyenne des passes 1 et 2, sinon poids 1.
    contributions = []
    for line, weight in engine_svc.resolve_double_counts(lines, sheets):
        for c in engine_svc.normalize_contributions(ctx, [line]):
            c.qty *= weight
            contributions.append(c)

    agg: dict[str, dict] = defaultdict(lambda: {"qty": 0.0, "detail": defaultdict(float)})
    for c in contributions:
        art = ctx.articles.get(c.ref)
        if art is not None and art.excluded:
            continue  # liste A EXCLURE
        agg[c.ref]["qty"] += c.qty
        key = c.origin if not c.parent_ref else f"ECLATEMENT:{c.parent_ref}"
        agg[c.ref]["detail"][key] += c.qty

    if not agg:
        raise HTTPException(409, "Aucune ligne de comptage valide sur le périmètre VRAC GENERIQUE")

    # inclut aussi les références au stock livre non comptées (comptage = 0)
    for ref, book in ctx.snapshot_scope.items():
        art = ctx.articles.get(ref)
        if art is not None and art.excluded:
            continue
        if book != 0 and ref not in agg:
            agg[ref]  # crée l'entrée à 0

    content_hash = hashlib.sha256(
        "|".join(f"{r}:{round(v['qty'], 6)}" for r, v in sorted(agg.items())).encode()
    ).hexdigest()[:16]
    idem_key = f"{campaign.code}-VRACGEN-{content_hash}"

    existing = db.scalar(select(JournalRun).where(JournalRun.idempotency_key == idem_key))
    if existing is not None:
        return existing  # contenu identique déjà généré : lot réutilisé

    run_no = (
        db.scalar(
            select(func.coalesce(func.max(JournalRun.run_no), 0)).where(
                JournalRun.campaign_id == campaign_id
            )
        )
        + 1
    )
    run = JournalRun(
        campaign_id=campaign_id,
        run_no=run_no,
        idempotency_key=idem_key,
        generated_by=actor,
        status="BROUILLON",
    )
    db.add(run)
    db.flush()

    total_delta_value = 0.0
    n_lines = 0
    for ref in sorted(agg):
        art = ctx.articles.get(ref)
        counted = agg[ref]["qty"]
        book = ctx.snapshot_scope.get(ref, 0.0)
        delta = counted - book
        price = art.price_std if art else 0.0
        delta_value = delta * price
        total_delta_value += delta_value
        db.add(
            JournalLine(
                run_id=run.id,
                campaign_id=campaign_id,
                ref=ref,
                designation=art.designation if art else None,
                counted_qty=round(counted, 6),
                book_qty=book,
                delta_qty=round(delta, 6),
                unit=art.unit if art else "PCE",
                price_std=price,
                delta_value=round(delta_value, 2),
                line_type="Unitaire",
                detail={k: round(v, 6) for k, v in agg[ref]["detail"].items()} or None,
            )
        )
        n_lines += 1

    run.stats = {
        "lignes": n_lines,
        "ecart_valorise_total": round(total_delta_value, 2),
        "refs_comptees": len([r for r in agg if agg[r]["qty"] > 0]),
        "refs_non_comptees_avec_stock": len([r for r in agg if agg[r]["qty"] == 0]),
    }
    audit(
        db, entity="journal_run", entity_id=run.id, action="GENERATE", actor=actor,
        campaign_id=campaign_id, details={"idempotency_key": idem_key, **run.stats},
    )
    return run


def approve_journal(db: Session, run_id: int, actor: str) -> JournalRun:
    run = db.get(JournalRun, run_id)
    if run is None:
        raise HTTPException(404, "Lot introuvable")
    if run.status != "BROUILLON":
        raise HTTPException(409, f"Lot au statut {run.status} : approbation impossible")
    run.status = "APPROUVE"
    run.approved_by = actor
    run.approved_at = utcnow()
    audit(db, entity="journal_run", entity_id=run.id, action="APPROVE", actor=actor, campaign_id=run.campaign_id)
    return run


def mark_posted(db: Session, run_id: int, erp_journal_number: str, actor: str) -> JournalRun:
    run = db.get(JournalRun, run_id)
    if run is None:
        raise HTTPException(404, "Lot introuvable")
    if run.status not in ("APPROUVE", "EXPORTE"):
        raise HTTPException(409, "Le lot doit être approuvé avant d'être marqué comptabilisé")
    run.status = "POSTE"
    run.erp_journal_number = erp_journal_number
    campaign = db.get(Campaign, run.campaign_id)
    if campaign is not None:
        campaign.erp_journal_number = erp_journal_number
    audit(
        db, entity="journal_run", entity_id=run.id, action="POSTED", actor=actor,
        campaign_id=run.campaign_id, details={"erp_journal_number": erp_journal_number},
    )
    return run


def export_journal_csv(db: Session, run_id: int, actor: str) -> tuple[str, bytes]:
    """Export au format attendu pour l'import du journal de comptage D365."""
    run = db.get(JournalRun, run_id)
    if run is None:
        raise HTTPException(404, "Lot introuvable")
    if run.status not in ("APPROUVE", "EXPORTE", "POSTE"):
        raise HTTPException(409, "Le lot doit être approuvé par la Finance avant export")
    campaign = db.get(Campaign, run.campaign_id)
    buf = io.StringIO()
    buf.write("Numéro d'article;Site;Entrepôt;Emplacement;Quantité comptée;Unité;Type\n")
    for line in sorted(run.lines, key=lambda l: l.ref):
        buf.write(
            f"{line.ref};{campaign.site};{run.warehouse};{run.location};"
            f"{line.counted_qty:g};{line.unit};{line.line_type}\n"
        )
    if run.status == "APPROUVE":
        run.status = "EXPORTE"
    audit(db, entity="journal_run", entity_id=run.id, action="EXPORT", actor=actor, campaign_id=run.campaign_id)
    filename = f"journal_comptage_{campaign.code}_lot{run.run_no}.csv"
    return filename, buf.getvalue().encode("utf-8-sig")
