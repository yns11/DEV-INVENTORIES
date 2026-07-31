"""Cycle de vie des campagnes et duplication des référentiels."""
from __future__ import annotations

import datetime as dt

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.models.orm import (
    CAMPAIGN_TRANSITIONS,
    Article,
    BomLine,
    Campaign,
    StockSnapshot,
    Zone,
    utcnow,
)


def create_campaign(
    db: Session,
    *,
    code: str,
    label: str,
    site: str,
    cutoff_date: dt.date,
    actor: str,
    notes: str | None = None,
    seuils: dict | None = None,
) -> Campaign:
    if db.scalar(select(Campaign).where(Campaign.code == code)) is not None:
        raise HTTPException(409, f"Le code campagne « {code} » existe déjà")
    c = Campaign(code=code, label=label, site=site, cutoff_date=cutoff_date, notes=notes, created_by=actor)
    for k, v in (seuils or {}).items():
        if k in {"seuil_valeur_abs", "seuil_pct", "seuil_divergence_double", "seuil_photo_valeur"} and v is not None:
            setattr(c, k, float(v))
    db.add(c)
    db.flush()
    audit(db, entity="campaign", entity_id=c.id, action="CREATE", actor=actor, campaign_id=c.id)
    return c


def transition_campaign(db: Session, campaign: Campaign, new_status: str, actor: str) -> Campaign:
    allowed = CAMPAIGN_TRANSITIONS.get(campaign.status, [])
    if new_status not in allowed:
        raise HTTPException(
            409,
            f"Transition {campaign.status} → {new_status} interdite. Autorisées : {', '.join(allowed) or 'aucune'}",
        )
    old = campaign.status
    campaign.status = new_status
    if new_status == "GELEE":
        campaign.frozen_at = utcnow()
        _assert_freeze_preconditions(db, campaign)
    if new_status == "CLOTUREE":
        campaign.closed_at = utcnow()
    audit(
        db,
        entity="campaign",
        entity_id=campaign.id,
        action="TRANSITION",
        actor=actor,
        campaign_id=campaign.id,
        details={"from": old, "to": new_status},
    )
    return campaign


def _assert_freeze_preconditions(db: Session, campaign: Campaign) -> None:
    """Un gel sans référentiel ni snapshot est un gel vide : on le refuse."""
    n_articles = db.scalar(
        select(func.count()).select_from(Article).where(
            Article.campaign_id == campaign.id, Article.deleted.is_(False)
        )
    )
    n_snapshot = db.scalar(
        select(func.count()).select_from(StockSnapshot).where(
            StockSnapshot.campaign_id == campaign.id, StockSnapshot.phase == "AVANT"
        )
    )
    if not n_articles:
        raise HTTPException(409, "Gel impossible : le référentiel articles de la campagne est vide")
    if not n_snapshot:
        raise HTTPException(409, "Gel impossible : aucun snapshot « stock avant » n'a été capturé")


def duplicate_referentials(
    db: Session,
    *,
    source: Campaign,
    target: Campaign,
    actor: str,
    include: set[str] | None = None,
) -> dict[str, int]:
    """Copie les référentiels (articles, BOM, zones) d'une campagne vers une autre.

    La cible doit être modifiable (BROUILLON / PREPAREE). Les données copiées
    deviennent la propriété de la campagne cible (modifiables sans effet sur la
    source : c'est le principe du snapshot par campagne).
    """
    if target.status not in ("BROUILLON", "PREPAREE"):
        raise HTTPException(409, "Les référentiels ne sont modifiables qu'avant le gel de la campagne")
    include = include or {"articles", "bom", "zones"}
    counts = {"articles": 0, "bom": 0, "zones": 0}

    if "articles" in include:
        existing = {
            r for r in db.scalars(select(Article.ref).where(Article.campaign_id == target.id))
        }
        for a in db.scalars(
            select(Article).where(Article.campaign_id == source.id, Article.deleted.is_(False))
        ):
            if a.ref in existing:
                continue
            db.add(
                Article(
                    campaign_id=target.id,
                    ref=a.ref,
                    designation=a.designation,
                    unit=a.unit,
                    price_std=a.price_std,
                    item_group=a.item_group,
                    lifecycle_status=a.lifecycle_status,
                    product_type=a.product_type,
                    program=a.program,
                    product=a.product,
                    sub_product=a.sub_product,
                    kind=a.kind,
                    is_active=a.is_active,
                    excluded=a.excluded,
                    exclusion_reason=a.exclusion_reason,
                    critical=a.critical,
                )
            )
            counts["articles"] += 1

    if "bom" in include:
        existing_edges = {
            (p, c)
            for p, c in db.execute(
                select(BomLine.parent_ref, BomLine.child_ref).where(BomLine.campaign_id == target.id)
            )
        }
        for b in db.scalars(
            select(BomLine).where(BomLine.campaign_id == source.id, BomLine.deleted.is_(False))
        ):
            if (b.parent_ref, b.child_ref) in existing_edges:
                continue
            db.add(
                BomLine(
                    campaign_id=target.id,
                    parent_ref=b.parent_ref,
                    parent_desc=b.parent_desc,
                    child_ref=b.child_ref,
                    qty=b.qty,
                    unit=b.unit,
                    scrap_pct=b.scrap_pct,
                )
            )
            counts["bom"] += 1

    if "zones" in include:
        existing_zones = {z for z in db.scalars(select(Zone.code).where(Zone.campaign_id == target.id))}
        for z in db.scalars(
            select(Zone).where(Zone.campaign_id == source.id, Zone.deleted.is_(False))
        ):
            if z.code in existing_zones:
                continue
            db.add(
                Zone(
                    campaign_id=target.id,
                    code=z.code,
                    label=z.label,
                    site=z.site,
                    warehouse=z.warehouse,
                    location=z.location,
                    zone_group=z.zone_group,
                    count_type=z.count_type,
                    owner_team=z.owner_team,
                    double_count_required=z.double_count_required,
                )
            )
            counts["zones"] += 1

    audit(
        db,
        entity="campaign",
        entity_id=target.id,
        action="DUPLICATE_REFERENTIALS",
        actor=actor,
        campaign_id=target.id,
        details={"source": source.code, **counts},
    )
    return counts
