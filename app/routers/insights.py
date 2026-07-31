"""API analyses : KPIs, écarts, causes, recomptages, ABC/segments, comparaison, IA."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.auth import CurrentUser, get_current_user, require
from app.core.db import get_db
from app.models.orm import (
    AiReport,
    AssignableCause,
    Campaign,
    RecountTask,
    Variance,
    utcnow,
)
from app.services import ai as ai_svc
from app.services import analytics, compare, ml

router = APIRouter(prefix="/api", tags=["analyses"])


# ---------------------------------------------------------------------------
# KPIs & écarts
# ---------------------------------------------------------------------------
@router.get("/campaigns/{campaign_id}/kpis")
def kpis(campaign_id: int, db: Session = Depends(get_db, scope="function"), _: CurrentUser = Depends(get_current_user)):
    c = db.get(Campaign, campaign_id)
    if c is None:
        raise HTTPException(404, "Campagne introuvable")
    return analytics.campaign_kpis(db, campaign_id)


@router.get("/campaigns/{campaign_id}/zones-progress")
def zones_progress(campaign_id: int, db: Session = Depends(get_db, scope="function"), _: CurrentUser = Depends(get_current_user)):
    return analytics.zone_progress(db, campaign_id)


@router.get("/campaigns/{campaign_id}/variances")
def variances(
    campaign_id: int,
    limit: int = 50,
    order: str = "abs_value",
    program: str | None = None,
    product: str | None = None,
    cause: str | None = None,
    flagged_only: bool = False,
    search: str | None = None,
    db: Session = Depends(get_db, scope="function"),
    _: CurrentUser = Depends(get_current_user),
):
    rows = analytics.top_variances(
        db, campaign_id, limit=min(limit, 500), order=order, program=program,
        product=product, cause=cause, flagged_only=flagged_only, search=search,
    )
    return [
        {
            "id": v.id, "ref": v.ref, "designation": v.designation,
            "program": v.program, "product": v.product, "product_type": v.product_type,
            "unit": v.unit, "price_std": v.price_std,
            "book_qty": v.book_qty, "cutoff_moves_qty": v.cutoff_moves_qty,
            "counted_qty": v.counted_qty,
            "counted_direct_qty": v.counted_direct_qty,
            "counted_exploded_qty": v.counted_exploded_qty,
            "delta_qty": v.delta_qty, "delta_value": v.delta_value,
            "delta_pct": v.delta_pct, "anomaly_score": v.anomaly_score,
            "suggested_cause": v.suggested_cause, "cause_code": v.cause_code,
            "cause_source": v.cause_source, "analysis_flag": v.analysis_flag,
            "comment": v.comment,
            "computed_at": v.computed_at.isoformat() if v.computed_at else None,
        }
        for v in rows
    ]


@router.get("/campaigns/{campaign_id}/variances/by/{axis}")
def variances_by(
    campaign_id: int, axis: str, db: Session = Depends(get_db, scope="function"), _: CurrentUser = Depends(get_current_user)
):
    try:
        return analytics.variances_by(db, campaign_id, axis)
    except ValueError as e:
        raise HTTPException(400, str(e))


class CauseAssign(BaseModel):
    cause_code: str | None = None
    comment: str | None = None


@router.patch("/campaigns/{campaign_id}/variances/{variance_id}/cause")
def assign_cause(
    campaign_id: int,
    variance_id: int,
    payload: CauseAssign,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("cause.write")),
):
    v = db.get(Variance, variance_id)
    if v is None or v.campaign_id != campaign_id:
        raise HTTPException(404, "Écart introuvable")
    if payload.cause_code is not None:
        if db.get(AssignableCause, payload.cause_code) is None:
            raise HTTPException(400, f"Cause inconnue : {payload.cause_code}")
        v.cause_code = payload.cause_code
        v.cause_source = "HUMAIN"
    if payload.comment is not None:
        v.comment = payload.comment
    audit(db, entity="variance", entity_id=v.id, action="ASSIGN_CAUSE", actor=user.email,
          campaign_id=campaign_id, details={"cause": payload.cause_code})
    return {"ok": True}


@router.post("/campaigns/{campaign_id}/variances/apply-suggested-causes")
def apply_suggested(
    campaign_id: int,
    only_minor: bool = False,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("cause.write")),
):
    n = ml.apply_suggested_causes(db, campaign_id, user.email, only_minor=only_minor)
    return {"applied": n}


@router.get("/causes")
def list_causes(db: Session = Depends(get_db, scope="function"), _: CurrentUser = Depends(get_current_user)):
    return [
        {"code": c.code, "label": c.label, "category": c.category, "detail": c.detail, "active": c.active}
        for c in db.scalars(select(AssignableCause).order_by(AssignableCause.code))
    ]


# ---------------------------------------------------------------------------
# Recomptages
# ---------------------------------------------------------------------------
@router.get("/campaigns/{campaign_id}/recounts")
def list_recounts(
    campaign_id: int,
    status: str | None = None,
    db: Session = Depends(get_db, scope="function"),
    _: CurrentUser = Depends(get_current_user),
):
    q = select(RecountTask).where(RecountTask.campaign_id == campaign_id)
    if status:
        q = q.where(RecountTask.status == status)
    rows = db.scalars(q.order_by(RecountTask.priority, RecountTask.id)).all()
    return [
        {
            "id": t.id, "ref": t.ref, "zone_id": t.zone_id,
            "reason_code": t.reason_code, "reason_detail": t.reason_detail,
            "priority": t.priority, "qty_book": t.qty_book, "qty_count": t.qty_count,
            "value_gap": t.value_gap, "status": t.status, "assigned_to": t.assigned_to,
            "result_sheet_id": t.result_sheet_id, "resolution_note": t.resolution_note,
            "auto": t.auto,
        }
        for t in rows
    ]


class RecountUpdate(BaseModel):
    status: str | None = None
    assigned_to: str | None = None
    resolution_note: str | None = None
    result_sheet_id: int | None = None


@router.patch("/campaigns/{campaign_id}/recounts/{task_id}")
def update_recount(
    campaign_id: int,
    task_id: int,
    payload: RecountUpdate,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("recount.write")),
):
    t = db.get(RecountTask, task_id)
    if t is None or t.campaign_id != campaign_id:
        raise HTTPException(404, "Tâche introuvable")
    if payload.status is not None:
        if payload.status not in ("PROPOSE", "EN_COURS", "FAIT", "IGNORE"):
            raise HTTPException(400, "Statut invalide")
        t.status = payload.status
    for k in ("assigned_to", "resolution_note", "result_sheet_id"):
        v = getattr(payload, k)
        if v is not None:
            setattr(t, k, v)
    t.updated_at = utcnow()
    audit(db, entity="recount", entity_id=t.id, action="UPDATE", actor=user.email,
          campaign_id=campaign_id, details=payload.model_dump(exclude_none=True))
    return {"ok": True}


# ---------------------------------------------------------------------------
# ABC / segments
# ---------------------------------------------------------------------------
@router.get("/campaigns/{campaign_id}/abc")
def abc(campaign_id: int, db: Session = Depends(get_db, scope="function"), _: CurrentUser = Depends(get_current_user)):
    return ml.abc_classification(db, campaign_id)


@router.get("/campaigns/{campaign_id}/segments")
def segments(campaign_id: int, db: Session = Depends(get_db, scope="function"), _: CurrentUser = Depends(get_current_user)):
    return ml.variance_segments(db, campaign_id)


# ---------------------------------------------------------------------------
# Comparaison inter-inventaires
# ---------------------------------------------------------------------------
@router.get("/compare")
def compare_endpoint(
    campaign_a: int,
    campaign_b: int,
    min_abs_value: float = 0.0,
    db: Session = Depends(get_db, scope="function"),
    _: CurrentUser = Depends(get_current_user),
):
    return compare.compare_campaigns(db, campaign_a, campaign_b, min_abs_value=min_abs_value)


# ---------------------------------------------------------------------------
# IA : synthèses, recommandations
# ---------------------------------------------------------------------------
class AiRequest(BaseModel):
    kind: str = "SYNTHESE"  # SYNTHESE | RECOMMANDATIONS


def report_out(r: AiReport) -> dict:
    return {
        "id": r.id, "campaign_id": r.campaign_id, "kind": r.kind, "title": r.title,
        "content_md": r.content_md, "model": r.model, "created_by": r.created_by,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


@router.get("/campaigns/{campaign_id}/ai-reports")
def list_reports(campaign_id: int, db: Session = Depends(get_db, scope="function"), _: CurrentUser = Depends(get_current_user)):
    rows = db.scalars(
        select(AiReport).where(AiReport.campaign_id == campaign_id).order_by(AiReport.created_at.desc())
    ).all()
    return [report_out(r) for r in rows]


@router.post("/campaigns/{campaign_id}/ai-reports", status_code=201)
def create_report(
    campaign_id: int,
    payload: AiRequest,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("ai.run")),
):
    c = db.get(Campaign, campaign_id)
    if c is None:
        raise HTTPException(404, "Campagne introuvable")
    if payload.kind not in ("SYNTHESE", "RECOMMANDATIONS"):
        raise HTTPException(400, "Type de rapport invalide")
    r = ai_svc.generate_report(db, campaign_id, payload.kind, user.email)
    audit(db, entity="ai_report", entity_id=r.id, action="GENERATE", actor=user.email,
          campaign_id=campaign_id, details={"kind": payload.kind})
    return report_out(r)


class AiCompareRequest(BaseModel):
    campaign_a: int
    campaign_b: int
    min_abs_value: float = 0.0


@router.post("/ai-reports/compare", status_code=201)
def create_compare_report(
    payload: AiCompareRequest,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("ai.run")),
):
    comparison = compare.compare_campaigns(
        db, payload.campaign_a, payload.campaign_b, min_abs_value=payload.min_abs_value
    )
    r = ai_svc.generate_comparison_report(db, comparison, user.email)
    return report_out(r)
