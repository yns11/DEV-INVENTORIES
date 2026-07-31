"""API scans de feuilles de comptage (VRAC GENERIQUE) : upload → LLM → revue → intégration."""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.auth import CurrentUser, get_current_user, require
from app.core.db import get_db
from app.models.orm import COUNTING_OPEN_STATUSES, Campaign, ScanDocument, Zone
from app.services import scans as svc

router = APIRouter(prefix="/api/campaigns/{campaign_id}/scans", tags=["scans"])


def _campaign(db: Session, campaign_id: int) -> Campaign:
    c = db.get(Campaign, campaign_id)
    if c is None:
        raise HTTPException(404, "Campagne introuvable")
    return c


def scan_out(d: ScanDocument, zone_code: str | None = None) -> dict:
    lines = (d.llm_response or {}).get("lines") if d.llm_response else None
    return {
        "id": d.id, "zone_id": d.zone_id, "zone": zone_code, "filename": d.filename,
        "content_type": d.content_type, "pages": d.pages, "status": d.status,
        "llm_model": d.llm_model, "error": d.error,
        "extracted_lines": len(lines) if lines else None,
        "header": (d.llm_response or {}).get("header") if d.llm_response else None,
        "uploaded_by": d.uploaded_by,
        "uploaded_at": d.uploaded_at.isoformat() if d.uploaded_at else None,
    }


@router.get("")
def list_scans(campaign_id: int, db: Session = Depends(get_db, scope="function"), _: CurrentUser = Depends(get_current_user)):
    zones = {z.id: z.code for z in db.scalars(select(Zone).where(Zone.campaign_id == campaign_id))}
    docs = db.scalars(
        select(ScanDocument)
        .where(ScanDocument.campaign_id == campaign_id, ScanDocument.deleted.is_(False))
        .order_by(ScanDocument.uploaded_at.desc())
    ).all()
    return [scan_out(d, zones.get(d.zone_id)) for d in docs]


@router.post("", status_code=201)
async def upload(
    campaign_id: int,
    file: UploadFile = File(...),
    zone_id: int | None = Form(None),
    auto_extract: bool = Form(True),
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("scan.write")),
):
    c = _campaign(db, campaign_id)
    if c.status not in COUNTING_OPEN_STATUSES:
        raise HTTPException(409, f"Chargement de scans impossible au statut {c.status}")
    content = await file.read()
    doc = svc.upload_scan(
        db,
        campaign=c,
        zone_id=zone_id,
        filename=file.filename or "scan.pdf",
        content=content,
        content_type=file.content_type or "application/pdf",
        actor=user.email,
    )
    if auto_extract:
        doc = svc.extract_scan(db, doc, user.email)
    return scan_out(doc)


@router.get("/{scan_id}")
def get_scan(campaign_id: int, scan_id: int, db: Session = Depends(get_db, scope="function"), _: CurrentUser = Depends(get_current_user)):
    d = db.get(ScanDocument, scan_id)
    if d is None or d.campaign_id != campaign_id or d.deleted:
        raise HTTPException(404, "Scan introuvable")
    zone = db.get(Zone, d.zone_id) if d.zone_id else None
    out = scan_out(d, zone.code if zone else None)
    out["lines"] = (d.llm_response or {}).get("lines", []) if d.llm_response else []
    return out


@router.post("/{scan_id}/extract")
def extract(
    campaign_id: int,
    scan_id: int,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("scan.write")),
):
    d = db.get(ScanDocument, scan_id)
    if d is None or d.campaign_id != campaign_id or d.deleted:
        raise HTTPException(404, "Scan introuvable")
    d = svc.extract_scan(db, d, user.email)
    return scan_out(d)


@router.patch("/{scan_id}")
def update_scan(
    campaign_id: int,
    scan_id: int,
    payload: dict,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("scan.write")),
):
    """Met à jour la zone associée ou les lignes extraites (revue humaine)."""
    d = db.get(ScanDocument, scan_id)
    if d is None or d.campaign_id != campaign_id or d.deleted:
        raise HTTPException(404, "Scan introuvable")
    if "zone_id" in payload:
        zid = payload["zone_id"]
        if zid is not None:
            z = db.get(Zone, zid)
            if z is None or z.campaign_id != campaign_id or z.deleted:
                raise HTTPException(404, "Zone introuvable")
        d.zone_id = zid
    if "lines" in payload:
        if d.status not in ("A_VALIDER", "ERREUR"):
            raise HTTPException(409, "Lignes modifiables uniquement avant intégration")
        if not isinstance(payload["lines"], list):
            raise HTTPException(400, "« lines » doit être une liste")
        resp = dict(d.llm_response or {})
        resp["lines"] = payload["lines"]
        d.llm_response = resp
        d.status = "A_VALIDER"
    audit(db, entity="scan", entity_id=d.id, action="UPDATE", actor=user.email,
          campaign_id=campaign_id, details={"fields": list(payload.keys())})
    return scan_out(d)


class IntegrateIn(BaseModel):
    pass_no: int = 1
    lines: list[dict] | None = None  # lignes corrigées lors de la revue


@router.post("/{scan_id}/integrate", status_code=201)
def integrate(
    campaign_id: int,
    scan_id: int,
    payload: IntegrateIn,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("scan.write")),
):
    c = _campaign(db, campaign_id)
    if c.status not in COUNTING_OPEN_STATUSES:
        raise HTTPException(409, f"Intégration impossible au statut {c.status}")
    d = db.get(ScanDocument, scan_id)
    if d is None or d.campaign_id != campaign_id or d.deleted:
        raise HTTPException(404, "Scan introuvable")
    sheet = svc.integrate_scan(
        db, d, actor=user.email, lines_override=payload.lines, pass_no=payload.pass_no
    )
    return {"sheet_id": sheet.id, "scan_status": d.status}


@router.delete("/{scan_id}")
def delete_scan(
    campaign_id: int,
    scan_id: int,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("scan.write")),
):
    d = db.get(ScanDocument, scan_id)
    if d is None or d.campaign_id != campaign_id:
        raise HTTPException(404, "Scan introuvable")
    if d.status == "INTEGRE":
        raise HTTPException(409, "Scan déjà intégré : supprimer d'abord la feuille de comptage liée")
    d.deleted = True
    audit(db, entity="scan", entity_id=d.id, action="DELETE", actor=user.email, campaign_id=campaign_id)
    return {"deleted": True}
