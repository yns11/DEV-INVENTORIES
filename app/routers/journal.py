"""API journal VRAC GENERIQUE : génération, approbation, export, comptabilisation."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import CurrentUser, get_current_user, require
from app.core.db import get_db
from app.models.orm import JournalLine, JournalRun
from app.services import journal as svc

router = APIRouter(prefix="/api/campaigns/{campaign_id}/journal", tags=["journal"])


def run_out(r: JournalRun) -> dict:
    return {
        "id": r.id, "run_no": r.run_no, "status": r.status,
        "idempotency_key": r.idempotency_key,
        "warehouse": r.warehouse, "location": r.location,
        "generated_by": r.generated_by,
        "generated_at": r.generated_at.isoformat() if r.generated_at else None,
        "approved_by": r.approved_by,
        "approved_at": r.approved_at.isoformat() if r.approved_at else None,
        "erp_journal_number": r.erp_journal_number,
        "stats": r.stats,
    }


@router.get("")
def list_runs(campaign_id: int, db: Session = Depends(get_db, scope="function"), _: CurrentUser = Depends(get_current_user)):
    runs = db.scalars(
        select(JournalRun).where(JournalRun.campaign_id == campaign_id).order_by(JournalRun.run_no.desc())
    ).all()
    return [run_out(r) for r in runs]


@router.post("/generate", status_code=201)
def generate(
    campaign_id: int,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("journal.generate")),
):
    run = svc.generate_journal(db, campaign_id, user.email)
    return run_out(run)


@router.get("/{run_id}/lines")
def run_lines(
    campaign_id: int,
    run_id: int,
    only_gaps: bool = False,
    db: Session = Depends(get_db, scope="function"),
    _: CurrentUser = Depends(get_current_user),
):
    run = db.get(JournalRun, run_id)
    if run is None or run.campaign_id != campaign_id:
        raise HTTPException(404, "Lot introuvable")
    q = select(JournalLine).where(JournalLine.run_id == run_id)
    lines = db.scalars(q).all()
    out = []
    for l in sorted(lines, key=lambda x: -abs(x.delta_value)):
        if only_gaps and l.delta_qty == 0:
            continue
        out.append(
            {
                "id": l.id, "ref": l.ref, "designation": l.designation,
                "counted_qty": l.counted_qty, "book_qty": l.book_qty,
                "delta_qty": l.delta_qty, "unit": l.unit,
                "price_std": l.price_std, "delta_value": l.delta_value,
                "line_type": l.line_type, "detail": l.detail,
            }
        )
    return out


@router.post("/{run_id}/approve")
def approve(
    campaign_id: int,
    run_id: int,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("journal.approve")),
):
    run = db.get(JournalRun, run_id)
    if run is None or run.campaign_id != campaign_id:
        raise HTTPException(404, "Lot introuvable")
    return run_out(svc.approve_journal(db, run_id, user.email))


@router.get("/{run_id}/export")
def export(
    campaign_id: int,
    run_id: int,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(get_current_user),
):
    run = db.get(JournalRun, run_id)
    if run is None or run.campaign_id != campaign_id:
        raise HTTPException(404, "Lot introuvable")
    filename, content = svc.export_journal_csv(db, run_id, user.email)
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


class PostedIn(BaseModel):
    erp_journal_number: str


@router.post("/{run_id}/mark-posted")
def mark_posted(
    campaign_id: int,
    run_id: int,
    payload: PostedIn,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("journal.approve")),
):
    run = db.get(JournalRun, run_id)
    if run is None or run.campaign_id != campaign_id:
        raise HTTPException(404, "Lot introuvable")
    return run_out(svc.mark_posted(db, run_id, payload.erp_journal_number.strip(), user.email))
