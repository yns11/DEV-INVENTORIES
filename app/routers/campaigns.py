"""API campagnes : CRUD, cycle de vie, snapshots, mouvements."""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.auth import CurrentUser, get_current_user, require
from app.core.db import get_db
from app.models.orm import (
    CAMPAIGN_TRANSITIONS,
    Article,
    BomLine,
    Campaign,
    CountLine,
    StockMovement,
    StockSnapshot,
    Zone,
)
from app.services import campaigns as svc
from app.services import engine as engine_svc
from app.services.imports import parse_d365_onhand, read_tabular
from app.services.integrations import ErpClient

router = APIRouter(prefix="/api/campaigns", tags=["campagnes"])


class CampaignIn(BaseModel):
    code: str = Field(..., min_length=3, max_length=40)
    label: str = Field(..., min_length=3, max_length=200)
    site: str = "TRE"
    cutoff_date: dt.date
    notes: str | None = None
    seuil_valeur_abs: float | None = None
    seuil_pct: float | None = None
    seuil_divergence_double: float | None = None
    seuil_photo_valeur: float | None = None


class CampaignUpdate(BaseModel):
    label: str | None = None
    notes: str | None = None
    cutoff_date: dt.date | None = None
    seuil_valeur_abs: float | None = None
    seuil_pct: float | None = None
    seuil_divergence_double: float | None = None
    seuil_photo_valeur: float | None = None


def campaign_out(c: Campaign, counts: dict | None = None) -> dict:
    return {
        "id": c.id,
        "code": c.code,
        "label": c.label,
        "site": c.site,
        "cutoff_date": c.cutoff_date.isoformat(),
        "status": c.status,
        "allowed_transitions": CAMPAIGN_TRANSITIONS.get(c.status, []),
        "seuil_valeur_abs": c.seuil_valeur_abs,
        "seuil_pct": c.seuil_pct,
        "seuil_divergence_double": c.seuil_divergence_double,
        "seuil_photo_valeur": c.seuil_photo_valeur,
        "notes": c.notes,
        "source_campaign_id": c.source_campaign_id,
        "adjustment_of_id": c.adjustment_of_id,
        "erp_journal_number": c.erp_journal_number,
        "created_by": c.created_by,
        "created_at": c.created_at.isoformat() if c.created_at else None,
        "frozen_at": c.frozen_at.isoformat() if c.frozen_at else None,
        "closed_at": c.closed_at.isoformat() if c.closed_at else None,
        **(counts or {}),
    }


def _get_campaign(db: Session, campaign_id: int) -> Campaign:
    c = db.get(Campaign, campaign_id)
    if c is None:
        raise HTTPException(404, "Campagne introuvable")
    return c


@router.get("")
def list_campaigns(db: Session = Depends(get_db, scope="function"), _: CurrentUser = Depends(get_current_user)):
    campaigns = db.scalars(select(Campaign).order_by(Campaign.cutoff_date.desc())).all()
    out = []
    for c in campaigns:
        n_lines = db.scalar(
            select(func.count()).select_from(CountLine).where(
                CountLine.campaign_id == c.id, CountLine.deleted.is_(False)
            )
        )
        out.append(campaign_out(c, {"count_lines": n_lines}))
    return out


@router.post("", status_code=201)
def create_campaign(
    payload: CampaignIn,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("campaign.write")),
):
    c = svc.create_campaign(
        db,
        code=payload.code.strip(),
        label=payload.label.strip(),
        site=payload.site,
        cutoff_date=payload.cutoff_date,
        actor=user.email,
        notes=payload.notes,
        seuils=payload.model_dump(include={"seuil_valeur_abs", "seuil_pct", "seuil_divergence_double", "seuil_photo_valeur"}),
    )
    return campaign_out(c)


@router.get("/{campaign_id}")
def get_campaign(campaign_id: int, db: Session = Depends(get_db, scope="function"), _: CurrentUser = Depends(get_current_user)):
    c = _get_campaign(db, campaign_id)
    counts = {
        "articles": db.scalar(select(func.count()).select_from(Article).where(Article.campaign_id == c.id, Article.deleted.is_(False))),
        "bom_lines": db.scalar(select(func.count()).select_from(BomLine).where(BomLine.campaign_id == c.id, BomLine.deleted.is_(False))),
        "zones": db.scalar(select(func.count()).select_from(Zone).where(Zone.campaign_id == c.id, Zone.deleted.is_(False))),
        "snapshot_avant": db.scalar(select(func.count()).select_from(StockSnapshot).where(StockSnapshot.campaign_id == c.id, StockSnapshot.phase == "AVANT")),
        "snapshot_apres": db.scalar(select(func.count()).select_from(StockSnapshot).where(StockSnapshot.campaign_id == c.id, StockSnapshot.phase == "APRES")),
        "movements": db.scalar(select(func.count()).select_from(StockMovement).where(StockMovement.campaign_id == c.id)),
    }
    return campaign_out(c, counts)


@router.patch("/{campaign_id}")
def update_campaign(
    campaign_id: int,
    payload: CampaignUpdate,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("campaign.write")),
):
    c = _get_campaign(db, campaign_id)
    if c.status in ("POSTEE_D365", "CLOTUREE"):
        raise HTTPException(409, "Campagne postée ou clôturée : modification interdite")
    changes = {}
    for field, value in payload.model_dump(exclude_none=True).items():
        if field == "cutoff_date" and c.status not in ("BROUILLON", "PREPAREE"):
            raise HTTPException(409, "La date de cut-off n'est plus modifiable après le gel")
        setattr(c, field, value)
        changes[field] = str(value)
    if changes:
        audit(db, entity="campaign", entity_id=c.id, action="UPDATE", actor=user.email,
              campaign_id=c.id, details=changes)
    return campaign_out(c)


@router.post("/{campaign_id}/transition")
def transition(
    campaign_id: int,
    payload: dict,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("campaign.write")),
):
    c = _get_campaign(db, campaign_id)
    new_status = str(payload.get("status", ""))
    svc.transition_campaign(db, c, new_status, user.email)
    return campaign_out(c)


@router.post("/{campaign_id}/duplicate", status_code=201)
def duplicate(
    campaign_id: int,
    payload: dict,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("campaign.write")),
):
    """Crée une campagne et y duplique les référentiels de la campagne source."""
    source = _get_campaign(db, campaign_id)
    body = CampaignIn(**{k: v for k, v in payload.items() if k in CampaignIn.model_fields})
    target = svc.create_campaign(
        db,
        code=body.code.strip(),
        label=body.label.strip(),
        site=body.site,
        cutoff_date=body.cutoff_date,
        actor=user.email,
        notes=body.notes,
    )
    target.source_campaign_id = source.id
    if payload.get("as_adjustment"):
        if source.status != "CLOTUREE":
            raise HTTPException(409, "Une campagne d'ajustement ne peut être liée qu'à une campagne clôturée")
        target.adjustment_of_id = source.id
    include = set(payload.get("include") or ["articles", "bom", "zones"])
    counts = svc.duplicate_referentials(db, source=source, target=target, actor=user.email, include=include)
    return campaign_out(target, {"duplicated": counts})


# ---------------------------------------------------------------------------
# Snapshots (stock avant / après)
# ---------------------------------------------------------------------------
@router.post("/{campaign_id}/snapshot/{phase}/import")
async def import_snapshot(
    campaign_id: int,
    phase: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("campaign.write")),
):
    """Import de l'export D365 « stock disponible » (xlsx/csv)."""
    c = _get_campaign(db, campaign_id)
    phase = phase.upper()
    if phase not in ("AVANT", "APRES"):
        raise HTTPException(400, "Phase invalide (AVANT ou APRES)")
    if phase == "AVANT" and c.status not in ("BROUILLON", "PREPAREE", "GELEE"):
        raise HTTPException(409, "Le snapshot AVANT n'est plus modifiable après ouverture du comptage")
    content = await file.read()
    records = parse_d365_onhand(read_tabular(file.filename or "fichier.xlsx", content))
    db.query(StockSnapshot).filter(
        StockSnapshot.campaign_id == c.id, StockSnapshot.phase == phase
    ).delete()
    for r in records:
        db.add(StockSnapshot(campaign_id=c.id, phase=phase, **r))
    audit(db, entity="snapshot", action=f"IMPORT_{phase}", actor=user.email,
          campaign_id=c.id, details={"rows": len(records), "file": file.filename})
    if phase == "AVANT":
        engine_svc.recompute_campaign(db, c.id)
    return {"imported": len(records), "phase": phase}


@router.post("/{campaign_id}/snapshot/{phase}/from-erp")
def snapshot_from_erp(
    campaign_id: int,
    phase: str,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("campaign.write")),
):
    """Capture le snapshot directement depuis les tables ERP (Unity Catalog)."""
    c = _get_campaign(db, campaign_id)
    phase = phase.upper()
    if phase not in ("AVANT", "APRES"):
        raise HTTPException(400, "Phase invalide (AVANT ou APRES)")
    erp = ErpClient()
    if not erp.settings.is_databricks:
        raise HTTPException(
            503,
            "Capture ERP indisponible hors workspace Databricks — utiliser l'import de fichier",
        )
    rows = erp.fetch_onhand(c.site)
    if not rows:
        raise HTTPException(502, "Aucune ligne retournée par les tables ERP")
    db.query(StockSnapshot).filter(
        StockSnapshot.campaign_id == c.id, StockSnapshot.phase == phase
    ).delete()
    for r in rows:
        db.add(
            StockSnapshot(
                campaign_id=c.id,
                phase=phase,
                ref=str(r["ref"]),
                designation=r.get("designation"),
                site=str(r.get("site") or c.site),
                warehouse=str(r.get("warehouse") or ""),
                location=str(r.get("location") or ""),
                qty=float(r.get("qty") or 0),
                unit=str(r.get("unit") or "PCE"),
                cost_financial=float(r.get("cost_financial") or 0),
                cost_physical=float(r.get("cost_physical") or 0),
            )
        )
    audit(db, entity="snapshot", action=f"ERP_{phase}", actor=user.email,
          campaign_id=c.id, details={"rows": len(rows)})
    if phase == "AVANT":
        engine_svc.recompute_campaign(db, c.id)
    return {"imported": len(rows), "phase": phase, "source": "ERP"}


@router.get("/{campaign_id}/snapshot/{phase}")
def list_snapshot(
    campaign_id: int,
    phase: str,
    warehouse: str | None = None,
    search: str | None = None,
    limit: int = 200,
    db: Session = Depends(get_db, scope="function"),
    _: CurrentUser = Depends(get_current_user),
):
    q = select(StockSnapshot).where(
        StockSnapshot.campaign_id == campaign_id, StockSnapshot.phase == phase.upper()
    )
    if warehouse:
        q = q.where(StockSnapshot.warehouse == warehouse)
    if search:
        like = f"%{search}%"
        q = q.where(StockSnapshot.ref.ilike(like) | StockSnapshot.designation.ilike(like))
    rows = db.scalars(q.order_by(StockSnapshot.ref).limit(min(limit, 1000))).all()
    return [
        {
            "id": s.id, "ref": s.ref, "designation": s.designation, "site": s.site,
            "warehouse": s.warehouse, "location": s.location, "qty": s.qty, "unit": s.unit,
            "cost_financial": s.cost_financial,
        }
        for s in rows
    ]


# ---------------------------------------------------------------------------
# Mouvements de cut-off
# ---------------------------------------------------------------------------
class MovementIn(BaseModel):
    ref: str
    movement_date: dt.date
    movement_type: str = "AJUSTEMENT"
    qty: float
    value: float = 0.0
    warehouse: str | None = None
    location: str | None = None
    before_cutoff: bool = False
    admissible: bool = True
    reference_doc: str | None = None


@router.get("/{campaign_id}/movements")
def list_movements(
    campaign_id: int,
    db: Session = Depends(get_db, scope="function"),
    _: CurrentUser = Depends(get_current_user),
):
    rows = db.scalars(
        select(StockMovement)
        .where(StockMovement.campaign_id == campaign_id)
        .order_by(StockMovement.movement_date, StockMovement.id)
        .limit(2000)
    ).all()
    return [
        {
            "id": m.id, "ref": m.ref, "movement_date": m.movement_date.isoformat(),
            "movement_type": m.movement_type, "qty": m.qty, "value": m.value,
            "warehouse": m.warehouse, "location": m.location,
            "before_cutoff": m.before_cutoff, "admissible": m.admissible,
            "source": m.source, "reference_doc": m.reference_doc,
        }
        for m in rows
    ]


@router.post("/{campaign_id}/movements", status_code=201)
def add_movement(
    campaign_id: int,
    payload: MovementIn,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("campaign.write")),
):
    _get_campaign(db, campaign_id)
    m = StockMovement(campaign_id=campaign_id, source="MANUEL", **payload.model_dump())
    db.add(m)
    db.flush()
    audit(db, entity="movement", entity_id=m.id, action="CREATE", actor=user.email, campaign_id=campaign_id)
    engine_svc.recompute_campaign(db, campaign_id)
    return {"id": m.id}


@router.post("/{campaign_id}/movements/from-erp")
def movements_from_erp(
    campaign_id: int,
    payload: dict | None = None,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("campaign.write")),
):
    """Rapatrie les mouvements ERP autour du cut-off (fenêtre paramétrable)."""
    c = _get_campaign(db, campaign_id)
    erp = ErpClient()
    if not erp.settings.is_databricks:
        raise HTTPException(503, "Rapatriement ERP indisponible hors workspace Databricks")
    days_after = int((payload or {}).get("days_after", 2))
    date_from = c.cutoff_date.isoformat()
    date_to = (c.cutoff_date + dt.timedelta(days=days_after)).isoformat()
    rows = erp.fetch_movements(c.site, date_from, date_to)
    db.query(StockMovement).filter(
        StockMovement.campaign_id == c.id, StockMovement.source == "ERP"
    ).delete()
    for r in rows:
        md = r.get("movement_date")
        if isinstance(md, str):
            md = dt.date.fromisoformat(md[:10])
        elif isinstance(md, dt.datetime):
            md = md.date()
        db.add(
            StockMovement(
                campaign_id=c.id,
                ref=str(r["ref"]),
                movement_date=md or c.cutoff_date,
                movement_type=str(r.get("movement_type") or "AUTRE"),
                qty=float(r.get("qty") or 0),
                value=float(r.get("value") or 0),
                warehouse=r.get("warehouse"),
                location=r.get("location"),
                before_cutoff=False,
                admissible=True,
                source="ERP",
                reference_doc=r.get("reference_doc"),
            )
        )
    audit(db, entity="movement", action="IMPORT_ERP", actor=user.email,
          campaign_id=c.id, details={"rows": len(rows), "window": [date_from, date_to]})
    engine_svc.recompute_campaign(db, c.id)
    return {"imported": len(rows)}
