"""API administration : utilisateurs, causes, audit, simulation, identité."""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.auth import ROLES, CurrentUser, get_current_user, require
from app.core.config import get_settings
from app.core.db import get_db
from app.models.orm import AppUser, AssignableCause, AuditEvent
from app.services.simulate import generate_demo_campaign

router = APIRouter(prefix="/api", tags=["administration"])


@router.get("/whoami")
def whoami(user: CurrentUser = Depends(get_current_user)):
    settings = get_settings()
    return {
        "email": user.email,
        "display_name": user.display_name,
        "role": user.role,
        "environment": "databricks" if settings.is_databricks else "local",
        "llm_endpoint": settings.llm_endpoint,
    }


# ---------------------------------------------------------------------------
# Utilisateurs
# ---------------------------------------------------------------------------
class UserIn(BaseModel):
    email: str = Field(..., min_length=3, max_length=200)
    display_name: str | None = None
    role: str = "LECTURE"


@router.get("/users")
def list_users(db: Session = Depends(get_db, scope="function"), _: CurrentUser = Depends(require("*"))):
    return [
        {"email": u.email, "display_name": u.display_name, "role": u.role, "active": u.active}
        for u in db.scalars(select(AppUser).order_by(AppUser.email))
    ]


@router.post("/users", status_code=201)
def upsert_user(
    payload: UserIn,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("*")),
):
    if payload.role not in ROLES:
        raise HTTPException(400, f"Rôle invalide (attendus : {', '.join(ROLES)})")
    u = db.get(AppUser, payload.email.strip().lower())
    if u is None:
        u = AppUser(email=payload.email.strip().lower())
        db.add(u)
    u.display_name = payload.display_name or u.display_name
    u.role = payload.role
    u.active = True
    audit(db, entity="user", entity_id=u.email, action="UPSERT", actor=user.email,
          details={"role": payload.role})
    return {"email": u.email, "role": u.role}


@router.delete("/users/{email}")
def deactivate_user(
    email: str,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("*")),
):
    u = db.get(AppUser, email)
    if u is None:
        raise HTTPException(404, "Utilisateur introuvable")
    if u.email == user.email:
        raise HTTPException(400, "Impossible de désactiver son propre compte")
    u.active = False
    audit(db, entity="user", entity_id=u.email, action="DEACTIVATE", actor=user.email)
    return {"deactivated": True}


# ---------------------------------------------------------------------------
# Causes assignables (CRUD)
# ---------------------------------------------------------------------------
class CauseIn(BaseModel):
    code: str = Field(..., min_length=2, max_length=60)
    label: str
    category: str | None = None
    detail: str | None = None
    active: bool = True


@router.post("/causes", status_code=201)
def upsert_cause(
    payload: CauseIn,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("*")),
):
    c = db.get(AssignableCause, payload.code)
    if c is None:
        c = AssignableCause(code=payload.code)
        db.add(c)
    c.label = payload.label
    c.category = payload.category
    c.detail = payload.detail
    c.active = payload.active
    audit(db, entity="cause", entity_id=c.code, action="UPSERT", actor=user.email)
    return {"code": c.code}


# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------
@router.get("/campaigns/{campaign_id}/audit")
def campaign_audit(
    campaign_id: int,
    limit: int = 200,
    db: Session = Depends(get_db, scope="function"),
    _: CurrentUser = Depends(get_current_user),
):
    rows = db.scalars(
        select(AuditEvent)
        .where(AuditEvent.campaign_id == campaign_id)
        .order_by(AuditEvent.at.desc(), AuditEvent.id.desc())
        .limit(min(limit, 1000))
    ).all()
    return [
        {
            "id": e.id, "entity": e.entity, "entity_id": e.entity_id,
            "action": e.action, "actor": e.actor,
            "at": e.at.isoformat() if e.at else None, "details": e.details,
        }
        for e in rows
    ]


# ---------------------------------------------------------------------------
# Simulation
# ---------------------------------------------------------------------------
class SimulateIn(BaseModel):
    code: str | None = None
    n_articles: int = Field(120, ge=20, le=2000)
    n_semi_finished: int = Field(14, ge=2, le=100)
    error_rate: float = Field(0.08, ge=0.0, le=0.5)
    seed: int | None = 42
    cutoff_date: dt.date | None = None


@router.post("/simulate", status_code=201)
def simulate(
    payload: SimulateIn,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("simulate")),
):
    campaign = generate_demo_campaign(
        db,
        actor=user.email,
        code=payload.code,
        n_articles=payload.n_articles,
        n_semi_finished=payload.n_semi_finished,
        error_rate=payload.error_rate,
        seed=payload.seed,
        cutoff_date=payload.cutoff_date,
    )
    return {"campaign_id": campaign.id, "code": campaign.code, "status": campaign.status}
