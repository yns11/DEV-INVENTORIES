"""API comptages : feuilles et lignes (CRUD, imports, recalcul, anomalies)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.auth import CurrentUser, get_current_user, require
from app.core.db import get_db
from app.models.orm import (
    COUNTING_OPEN_STATUSES,
    Campaign,
    CountLine,
    CountSheet,
    Zone,
    utcnow,
)
from app.services import analytics
from app.services import engine as engine_svc
from app.services.imports import (
    parse_flat_count_file,
    parse_vrac_zone_sheet,
    read_tabular,
    read_workbook_sheets,
)

router = APIRouter(prefix="/api/campaigns/{campaign_id}", tags=["comptages"])


def _campaign_open(db: Session, campaign_id: int) -> Campaign:
    c = db.get(Campaign, campaign_id)
    if c is None:
        raise HTTPException(404, "Campagne introuvable")
    if c.status not in COUNTING_OPEN_STATUSES:
        raise HTTPException(
            409,
            f"Comptages non modifiables au statut {c.status} "
            f"(autorisé : {', '.join(sorted(COUNTING_OPEN_STATUSES))})",
        )
    return c


def _get_zone(db: Session, campaign_id: int, zone_id: int) -> Zone:
    z = db.get(Zone, zone_id)
    if z is None or z.campaign_id != campaign_id or z.deleted:
        raise HTTPException(404, "Zone introuvable")
    return z


# ---------------------------------------------------------------------------
# Feuilles
# ---------------------------------------------------------------------------
class SheetIn(BaseModel):
    zone_id: int
    pass_no: int = Field(1, ge=1, le=3)
    counter_name: str | None = None


def sheet_out(s: CountSheet, n_lines: int | None = None, n_anomalies: int | None = None) -> dict:
    return {
        "id": s.id, "zone_id": s.zone_id, "pass_no": s.pass_no,
        "counter_name": s.counter_name, "source_kind": s.source_kind,
        "status": s.status, "scan_document_id": s.scan_document_id,
        "started_at": s.started_at.isoformat() if s.started_at else None,
        "ended_at": s.ended_at.isoformat() if s.ended_at else None,
        "created_by": s.created_by,
        "created_at": s.created_at.isoformat() if s.created_at else None,
        "lines": n_lines, "anomalies": n_anomalies,
    }


@router.get("/sheets")
def list_sheets(
    campaign_id: int,
    zone_id: int | None = None,
    db: Session = Depends(get_db, scope="function"),
    _: CurrentUser = Depends(get_current_user),
):
    q = select(CountSheet).where(CountSheet.campaign_id == campaign_id, CountSheet.deleted.is_(False))
    if zone_id:
        q = q.where(CountSheet.zone_id == zone_id)
    sheets = db.scalars(q.order_by(CountSheet.zone_id, CountSheet.pass_no, CountSheet.id)).all()
    counts = dict(
        db.execute(
            select(CountLine.sheet_id, func.count())
            .where(CountLine.campaign_id == campaign_id, CountLine.deleted.is_(False))
            .group_by(CountLine.sheet_id)
        ).all()
    )
    anomalies = dict(
        db.execute(
            select(CountLine.sheet_id, func.count())
            .where(
                CountLine.campaign_id == campaign_id,
                CountLine.deleted.is_(False),
                CountLine.status == "ANOMALIE",
            )
            .group_by(CountLine.sheet_id)
        ).all()
    )
    return [sheet_out(s, counts.get(s.id, 0), anomalies.get(s.id, 0)) for s in sheets]


@router.post("/sheets", status_code=201)
def create_sheet(
    campaign_id: int,
    payload: SheetIn,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("count.write")),
):
    _campaign_open(db, campaign_id)
    zone = _get_zone(db, campaign_id, payload.zone_id)
    s = CountSheet(
        campaign_id=campaign_id,
        zone_id=zone.id,
        pass_no=payload.pass_no,
        counter_name=payload.counter_name or user.display_name,
        counter_email=user.email,
        started_at=utcnow(),
        source_kind="SAISIE",
        created_by=user.email,
    )
    db.add(s)
    db.flush()
    if zone.status == "A_COMPTER":
        zone.status = "EN_COURS"
    audit(db, entity="sheet", entity_id=s.id, action="CREATE", actor=user.email,
          campaign_id=campaign_id, details={"zone": zone.code, "pass_no": s.pass_no})
    return sheet_out(s, 0, 0)


@router.patch("/sheets/{sheet_id}")
def update_sheet(
    campaign_id: int,
    sheet_id: int,
    payload: dict,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("count.write")),
):
    _campaign_open(db, campaign_id)
    s = db.get(CountSheet, sheet_id)
    if s is None or s.campaign_id != campaign_id or s.deleted:
        raise HTTPException(404, "Feuille introuvable")
    if "status" in payload:
        new = payload["status"]
        if new not in ("BROUILLON", "SOUMISE", "VALIDEE", "REJETEE"):
            raise HTTPException(400, "Statut de feuille invalide")
        s.status = new
        if new == "SOUMISE" and s.ended_at is None:
            s.ended_at = utcnow()
    if "counter_name" in payload:
        s.counter_name = payload["counter_name"]
    audit(db, entity="sheet", entity_id=s.id, action="UPDATE", actor=user.email,
          campaign_id=campaign_id, details={k: str(v) for k, v in payload.items()})
    return sheet_out(s)


@router.delete("/sheets/{sheet_id}")
def delete_sheet(
    campaign_id: int,
    sheet_id: int,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("count.write")),
):
    _campaign_open(db, campaign_id)
    s = db.get(CountSheet, sheet_id)
    if s is None or s.campaign_id != campaign_id:
        raise HTTPException(404, "Feuille introuvable")
    s.deleted = True
    for line in db.scalars(select(CountLine).where(CountLine.sheet_id == s.id)):
        line.deleted = True
    audit(db, entity="sheet", entity_id=s.id, action="DELETE", actor=user.email, campaign_id=campaign_id)
    engine_svc.recompute_campaign(db, campaign_id)
    return {"deleted": True}


# ---------------------------------------------------------------------------
# Lignes
# ---------------------------------------------------------------------------
class LineIn(BaseModel):
    ref_raw: str = Field(..., min_length=1, max_length=120)
    qty: float | None = None
    unit: str | None = None
    designation: str | None = None
    count_source: str = "BDL"
    section_label: str | None = None
    is_zero_explicit: bool = False
    justification: str | None = None


def line_out(l: CountLine) -> dict:
    return {
        "id": l.id, "sheet_id": l.sheet_id, "line_no": l.line_no,
        "section_label": l.section_label, "ref_raw": l.ref_raw, "ref": l.ref,
        "designation": l.designation, "qty": l.qty, "unit": l.unit,
        "count_source": l.count_source, "is_zero_explicit": l.is_zero_explicit,
        "status": l.status, "anomalies": l.anomalies, "llm_confidence": l.llm_confidence,
        "justification": l.justification,
        "created_by": l.created_by,
        "updated_at": l.updated_at.isoformat() if l.updated_at else None,
    }


@router.get("/sheets/{sheet_id}/lines")
def list_lines(
    campaign_id: int,
    sheet_id: int,
    db: Session = Depends(get_db, scope="function"),
    _: CurrentUser = Depends(get_current_user),
):
    s = db.get(CountSheet, sheet_id)
    if s is None or s.campaign_id != campaign_id or s.deleted:
        raise HTTPException(404, "Feuille introuvable")
    lines = db.scalars(
        select(CountLine)
        .where(CountLine.sheet_id == sheet_id, CountLine.deleted.is_(False))
        .order_by(CountLine.line_no, CountLine.id)
    ).all()
    return [line_out(l) for l in lines]


@router.post("/sheets/{sheet_id}/lines", status_code=201)
def add_lines(
    campaign_id: int,
    sheet_id: int,
    payload: list[LineIn],
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("count.write")),
):
    """Ajout d'une ou plusieurs lignes (saisie rapide) + recalcul immédiat."""
    _campaign_open(db, campaign_id)
    s = db.get(CountSheet, sheet_id)
    if s is None or s.campaign_id != campaign_id or s.deleted:
        raise HTTPException(404, "Feuille introuvable")
    if not payload:
        raise HTTPException(400, "Aucune ligne fournie")
    max_no = db.scalar(
        select(func.coalesce(func.max(CountLine.line_no), 0)).where(CountLine.sheet_id == sheet_id)
    )
    created_ids = []
    for i, item in enumerate(payload, start=1):
        if item.count_source not in ("BDL", "MOM_WAITING", "MOM_OK", "ETIQUETTE", "EXTERNE"):
            raise HTTPException(400, f"Source invalide : {item.count_source}")
        qty = item.qty
        if item.is_zero_explicit and qty is None:
            qty = 0.0
        l = CountLine(
            campaign_id=campaign_id,
            sheet_id=sheet_id,
            line_no=max_no + i,
            ref_raw=item.ref_raw.strip(),
            qty=qty,
            unit=(item.unit or None),
            designation=item.designation,
            count_source=item.count_source,
            section_label=item.section_label,
            is_zero_explicit=item.is_zero_explicit,
            justification=item.justification,
            created_by=user.email,
        )
        db.add(l)
        db.flush()
        created_ids.append(l.id)
    audit(db, entity="line", action="CREATE", actor=user.email, campaign_id=campaign_id,
          details={"sheet_id": sheet_id, "count": len(created_ids)})
    engine_svc.recompute_campaign(db, campaign_id)
    lines = db.scalars(select(CountLine).where(CountLine.id.in_(created_ids))).all()
    return [line_out(l) for l in lines]


@router.patch("/lines/{line_id}")
def update_line(
    campaign_id: int,
    line_id: int,
    payload: dict,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("count.write")),
):
    _campaign_open(db, campaign_id)
    l = db.get(CountLine, line_id)
    if l is None or l.campaign_id != campaign_id or l.deleted:
        raise HTTPException(404, "Ligne introuvable")
    editable = {"ref_raw", "qty", "unit", "designation", "count_source", "section_label",
                "is_zero_explicit", "justification"}
    for k, v in payload.items():
        if k in editable:
            setattr(l, k, v)
    l.updated_by = user.email
    l.updated_at = utcnow()
    audit(db, entity="line", entity_id=l.id, action="UPDATE", actor=user.email,
          campaign_id=campaign_id, details={k: str(v) for k, v in payload.items() if k in editable})
    engine_svc.recompute_campaign(db, campaign_id)
    db.refresh(l)
    return line_out(l)


@router.delete("/lines/{line_id}")
def delete_line(
    campaign_id: int,
    line_id: int,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("count.write")),
):
    _campaign_open(db, campaign_id)
    l = db.get(CountLine, line_id)
    if l is None or l.campaign_id != campaign_id:
        raise HTTPException(404, "Ligne introuvable")
    l.deleted = True
    l.updated_by = user.email
    l.updated_at = utcnow()
    audit(db, entity="line", entity_id=l.id, action="DELETE", actor=user.email, campaign_id=campaign_id)
    engine_svc.recompute_campaign(db, campaign_id)
    return {"deleted": True}


# ---------------------------------------------------------------------------
# Imports de journaux de comptage
# ---------------------------------------------------------------------------
@router.post("/counts/import-flat")
async def import_flat(
    campaign_id: int,
    file: UploadFile = File(...),
    zone_id: int | None = Form(None),
    pass_no: int = Form(1),
    default_source: str = Form("BDL"),
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("count.write")),
):
    """Journal de comptage à plat (zones étiquetées, VRAC hors GENERIQUE, externes).

    Format : colonnes « feuille/zone », « référence », « désignation »,
    « comptage », « source » (optionnelle), « unité » (optionnelle).
    Si ``zone_id`` est fourni, tout est rattaché à cette zone ; sinon la
    colonne « feuille » est résolue contre les codes de zone de la campagne.
    """
    _campaign_open(db, campaign_id)
    if default_source not in ("BDL", "MOM_WAITING", "MOM_OK", "ETIQUETTE", "EXTERNE"):
        raise HTTPException(400, "Source par défaut invalide")
    content = await file.read()
    records = parse_flat_count_file(read_tabular(file.filename or "comptage.xlsx", content), default_source)

    zones = {
        z.code.strip().upper(): z
        for z in db.scalars(select(Zone).where(Zone.campaign_id == campaign_id, Zone.deleted.is_(False)))
    }
    fixed_zone = _get_zone(db, campaign_id, zone_id) if zone_id else None

    sheets_by_zone: dict[int, CountSheet] = {}
    unresolved: list[str] = []
    imported = 0
    for r in records:
        zone = fixed_zone
        if zone is None:
            zcode = (r.get("zone") or "").strip().upper()
            zone = zones.get(zcode)
            if zone is None:
                unresolved.append(r.get("zone") or "(vide)")
                continue
        sheet = sheets_by_zone.get(zone.id)
        if sheet is None:
            sheet = CountSheet(
                campaign_id=campaign_id,
                zone_id=zone.id,
                pass_no=pass_no,
                counter_name=f"Import {file.filename}",
                source_kind="IMPORT_FICHIER",
                status="SOUMISE",
                created_by=user.email,
            )
            db.add(sheet)
            db.flush()
            sheets_by_zone[zone.id] = sheet
            if zone.status == "A_COMPTER":
                zone.status = "EN_COURS"
        db.add(
            CountLine(
                campaign_id=campaign_id,
                sheet_id=sheet.id,
                line_no=r["line_no"],
                ref_raw=r["ref"],
                designation=r.get("designation"),
                qty=r.get("qty"),
                unit=r.get("unit"),
                count_source=r.get("source") or default_source,
                section_label=r.get("section"),
                created_by=user.email,
            )
        )
        imported += 1
    audit(db, entity="line", action="IMPORT_FLAT", actor=user.email, campaign_id=campaign_id,
          details={"file": file.filename, "imported": imported,
                   "sheets": len(sheets_by_zone), "unresolved_zones": sorted(set(unresolved))[:20]})
    engine_svc.recompute_campaign(db, campaign_id)
    return {
        "imported": imported,
        "sheets_created": len(sheets_by_zone),
        "unresolved_zones": sorted(set(unresolved)),
    }


@router.post("/counts/import-vrac-workbook")
async def import_vrac_workbook(
    campaign_id: int,
    file: UploadFile = File(...),
    pass_no: int = Form(1),
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("count.write")),
):
    """Import du classeur VRAC historique : chaque onglet dont le nom correspond
    à une zone de la campagne est interprété (sections BDL / MOM)."""
    _campaign_open(db, campaign_id)
    content = await file.read()
    sheets_data = read_workbook_sheets(file.filename or "vrac.xlsx", content)
    zones = {
        z.code.strip().upper(): z
        for z in db.scalars(select(Zone).where(Zone.campaign_id == campaign_id, Zone.deleted.is_(False)))
    }
    results = {}
    total = 0
    for tab_name, rows in sheets_data.items():
        zone = zones.get(tab_name.strip().upper())
        if zone is None:
            continue
        try:
            parsed = parse_vrac_zone_sheet(rows)
        except HTTPException:
            results[tab_name] = "non reconnu"
            continue
        # les lignes pré-imprimées sans comptage manuscrit ne sont pas des
        # comptages (même filtre que l'historique « comptage <> null ») ;
        # en saisie directe dans l'app, le zéro explicite reste obligatoire.
        parsed["lines"] = [l for l in parsed["lines"] if l.get("qty") is not None]
        if not parsed["lines"]:
            results[tab_name] = "0 ligne"
            continue
        sheet = CountSheet(
            campaign_id=campaign_id,
            zone_id=zone.id,
            pass_no=pass_no,
            counter_name=f"Import classeur {tab_name}",
            source_kind="IMPORT_FICHIER",
            status="SOUMISE",
            created_by=user.email,
        )
        db.add(sheet)
        db.flush()
        for r in parsed["lines"]:
            db.add(
                CountLine(
                    campaign_id=campaign_id,
                    sheet_id=sheet.id,
                    line_no=r["line_no"],
                    ref_raw=r["ref"],
                    designation=r.get("designation"),
                    qty=r.get("qty"),
                    unit=r.get("unit"),
                    count_source=r["source"],
                    section_label=r.get("section"),
                    created_by=user.email,
                )
            )
            total += 1
        if zone.status == "A_COMPTER":
            zone.status = "EN_COURS"
        results[tab_name] = f"{len(parsed['lines'])} lignes"
    if total == 0:
        raise HTTPException(
            400,
            "Aucun onglet du classeur ne correspond à une zone de la campagne "
            f"(zones connues : {', '.join(sorted(zones)) or 'aucune'})",
        )
    audit(db, entity="line", action="IMPORT_VRAC_WORKBOOK", actor=user.email,
          campaign_id=campaign_id, details={"file": file.filename, "tabs": results})
    engine_svc.recompute_campaign(db, campaign_id)
    return {"imported": total, "tabs": results}


# ---------------------------------------------------------------------------
# Moteur : recalcul et état des contrôles
# ---------------------------------------------------------------------------
@router.post("/recompute")
def recompute(
    campaign_id: int,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(get_current_user),
):
    c = db.get(Campaign, campaign_id)
    if c is None:
        raise HTTPException(404, "Campagne introuvable")
    result = engine_svc.recompute_campaign(db, campaign_id)
    return {
        "lines_checked": result.lines_checked,
        "lines_with_anomalies": result.lines_with_anomalies,
        "blocking_anomalies": result.blocking_anomalies,
        "variances_computed": result.variances_computed,
        "recounts_proposed": result.recounts_proposed,
        "anomaly_breakdown": result.anomaly_breakdown,
    }


@router.get("/anomalies")
def anomalies(
    campaign_id: int,
    db: Session = Depends(get_db, scope="function"),
    _: CurrentUser = Depends(get_current_user),
):
    return analytics.anomaly_summary(db, campaign_id)


@router.get("/anomalies/lines")
def anomaly_lines(
    campaign_id: int,
    code: str | None = None,
    limit: int = 300,
    db: Session = Depends(get_db, scope="function"),
    _: CurrentUser = Depends(get_current_user),
):
    q = (
        select(CountLine, CountSheet.zone_id, CountSheet.pass_no)
        .join(CountSheet, CountLine.sheet_id == CountSheet.id)
        .where(
            CountLine.campaign_id == campaign_id,
            CountLine.deleted.is_(False),
            CountLine.status == "ANOMALIE",
        )
        .order_by(CountLine.sheet_id, CountLine.line_no)
    )
    rows = db.execute(q.limit(min(limit, 1000))).all()
    zones = {z.id: z.code for z in db.scalars(select(Zone).where(Zone.campaign_id == campaign_id))}
    out = []
    for line, zone_id, pass_no in rows:
        if code and code not in (line.anomalies or []):
            continue
        out.append({**line_out(line), "zone": zones.get(zone_id), "pass_no": pass_no})
    return out
