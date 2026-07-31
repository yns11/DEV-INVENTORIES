"""API référentiels par campagne : articles, BOM, zones (CRUD + imports)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.auth import CurrentUser, get_current_user, require
from app.core.db import get_db
from app.models.orm import Article, BomLine, Campaign, Zone
from app.services import engine as engine_svc
from app.services.imports import (
    ARTICLE_ALIASES,
    BOM_ALIASES,
    ZONE_ALIASES,
    parse_referential,
    read_tabular,
    _to_float,
)

router = APIRouter(prefix="/api/campaigns/{campaign_id}", tags=["référentiels"])


def _campaign(db: Session, campaign_id: int, *, for_write: bool = False) -> Campaign:
    c = db.get(Campaign, campaign_id)
    if c is None:
        raise HTTPException(404, "Campagne introuvable")
    if for_write and c.status not in ("BROUILLON", "PREPAREE"):
        raise HTTPException(
            409,
            f"Référentiels gelés (statut {c.status}) : créer une campagne d'ajustement pour modifier",
        )
    return c


# ---------------------------------------------------------------------------
# Articles
# ---------------------------------------------------------------------------
class ArticleIn(BaseModel):
    ref: str = Field(..., min_length=2, max_length=60)
    designation: str = ""
    unit: str = "PCE"
    price_std: float = 0.0
    item_group: str | None = None
    lifecycle_status: str | None = None
    product_type: str | None = None
    program: str | None = None
    product: str | None = None
    sub_product: str | None = None
    kind: str = "COMPOSANT"
    is_active: bool = True
    excluded: bool = False
    exclusion_reason: str | None = None
    critical: bool = False


def article_out(a: Article) -> dict:
    return {
        "id": a.id, "ref": a.ref, "designation": a.designation, "unit": a.unit,
        "price_std": a.price_std, "item_group": a.item_group,
        "lifecycle_status": a.lifecycle_status, "product_type": a.product_type,
        "program": a.program, "product": a.product, "sub_product": a.sub_product,
        "kind": a.kind, "is_active": a.is_active, "excluded": a.excluded,
        "exclusion_reason": a.exclusion_reason, "critical": a.critical,
    }


@router.get("/articles")
def list_articles(
    campaign_id: int,
    search: str | None = None,
    kind: str | None = None,
    excluded: bool | None = None,
    offset: int = 0,
    limit: int = 100,
    db: Session = Depends(get_db, scope="function"),
    _: CurrentUser = Depends(get_current_user),
):
    q = select(Article).where(Article.campaign_id == campaign_id, Article.deleted.is_(False))
    if search:
        like = f"%{search}%"
        q = q.where(Article.ref.ilike(like) | Article.designation.ilike(like))
    if kind:
        q = q.where(Article.kind == kind)
    if excluded is not None:
        q = q.where(Article.excluded.is_(excluded))
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(q.order_by(Article.ref).offset(offset).limit(min(limit, 500))).all()
    return {"total": total, "items": [article_out(a) for a in rows]}


@router.post("/articles", status_code=201)
def create_article(
    campaign_id: int,
    payload: ArticleIn,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("referential.write")),
):
    _campaign(db, campaign_id, for_write=True)
    exists = db.scalar(
        select(Article).where(Article.campaign_id == campaign_id, Article.ref == payload.ref.strip())
    )
    if exists is not None:
        raise HTTPException(409, f"L'article {payload.ref} existe déjà dans cette campagne")
    a = Article(campaign_id=campaign_id, **{**payload.model_dump(), "ref": payload.ref.strip()})
    db.add(a)
    db.flush()
    audit(db, entity="article", entity_id=a.id, action="CREATE", actor=user.email, campaign_id=campaign_id)
    return article_out(a)


@router.patch("/articles/{article_id}")
def update_article(
    campaign_id: int,
    article_id: int,
    payload: dict,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("referential.write")),
):
    _campaign(db, campaign_id, for_write=True)
    a = db.get(Article, article_id)
    if a is None or a.campaign_id != campaign_id or a.deleted:
        raise HTTPException(404, "Article introuvable")
    editable = set(ArticleIn.model_fields) - {"ref"}
    for k, v in payload.items():
        if k in editable:
            setattr(a, k, v)
    audit(db, entity="article", entity_id=a.id, action="UPDATE", actor=user.email,
          campaign_id=campaign_id, details={k: str(v) for k, v in payload.items()})
    return article_out(a)


@router.delete("/articles/{article_id}")
def delete_article(
    campaign_id: int,
    article_id: int,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("referential.write")),
):
    _campaign(db, campaign_id, for_write=True)
    a = db.get(Article, article_id)
    if a is None or a.campaign_id != campaign_id:
        raise HTTPException(404, "Article introuvable")
    a.deleted = True  # suppression logique
    audit(db, entity="article", entity_id=a.id, action="DELETE", actor=user.email, campaign_id=campaign_id)
    return {"deleted": True}


@router.post("/articles/import")
async def import_articles(
    campaign_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("referential.write")),
):
    _campaign(db, campaign_id, for_write=True)
    content = await file.read()
    records = parse_referential(read_tabular(file.filename or "articles.xlsx", content), ARTICLE_ALIASES, {"ref"})
    existing = {
        a.ref: a
        for a in db.scalars(select(Article).where(Article.campaign_id == campaign_id))
    }
    created = updated = 0
    for r in records:
        ref = str(r["ref"]).strip()
        price = _to_float(r.get("price_std")) or 0.0
        kind = str(r.get("kind") or "COMPOSANT").upper()
        if kind not in ("COMPOSANT", "SEMI_FINI", "PRODUIT_FINI"):
            kind = "COMPOSANT"
        fields = dict(
            designation=str(r.get("designation") or "").strip(),
            unit=str(r.get("unit") or "PCE").strip() or "PCE",
            price_std=price,
            item_group=str(r.get("item_group") or "").strip() or None,
            lifecycle_status=str(r.get("lifecycle_status") or "").strip() or None,
            product_type=str(r.get("product_type") or "").strip() or None,
            program=str(r.get("program") or "").strip() or None,
            product=str(r.get("product") or "").strip() or None,
            sub_product=str(r.get("sub_product") or "").strip() or None,
            kind=kind,
            critical=str(r.get("critical") or "").strip().lower() in ("1", "true", "oui", "x"),
        )
        if ref in existing:
            a = existing[ref]
            a.deleted = False
            for k, v in fields.items():
                if v not in (None, "", 0.0) or k in ("kind",):
                    setattr(a, k, v)
            updated += 1
        else:
            a = Article(campaign_id=campaign_id, ref=ref, **fields)
            db.add(a)
            existing[ref] = a  # doublon intra-fichier : la 2e occurrence met à jour
            created += 1
    audit(db, entity="article", action="IMPORT", actor=user.email, campaign_id=campaign_id,
          details={"file": file.filename, "created": created, "updated": updated})
    return {"created": created, "updated": updated}


@router.post("/articles/exclusions/import")
async def import_exclusions(
    campaign_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("referential.write")),
):
    """Import de la liste « A EXCLURE » (une colonne de références)."""
    _campaign(db, campaign_id, for_write=True)
    content = await file.read()
    rows = read_tabular(file.filename or "exclusions.xlsx", content)
    refs = []
    for row in rows:
        val = str((row or [None])[0] or "").strip()
        if val and val.lower() not in ("numéro d'article", "numero d'article", "ref", "référence", "reference"):
            refs.append(val)
    if not refs:
        raise HTTPException(400, "Aucune référence trouvée dans le fichier")
    n = 0
    for a in db.scalars(
        select(Article).where(Article.campaign_id == campaign_id, Article.ref.in_(refs))
    ):
        a.excluded = True
        a.exclusion_reason = a.exclusion_reason or "Liste A EXCLURE importée"
        n += 1
    audit(db, entity="article", action="IMPORT_EXCLUSIONS", actor=user.email,
          campaign_id=campaign_id, details={"file": file.filename, "matched": n, "requested": len(refs)})
    return {"matched": n, "requested": len(refs)}


# ---------------------------------------------------------------------------
# BOM
# ---------------------------------------------------------------------------
class BomIn(BaseModel):
    parent_ref: str
    parent_desc: str | None = None
    child_ref: str
    qty: float = Field(..., gt=0)
    unit: str = "PCE"
    scrap_pct: float = 0.0


def bom_out(b: BomLine) -> dict:
    return {
        "id": b.id, "parent_ref": b.parent_ref, "parent_desc": b.parent_desc,
        "child_ref": b.child_ref, "qty": b.qty, "unit": b.unit, "scrap_pct": b.scrap_pct,
    }


@router.get("/bom")
def list_bom(
    campaign_id: int,
    parent_ref: str | None = None,
    search: str | None = None,
    offset: int = 0,
    limit: int = 200,
    db: Session = Depends(get_db, scope="function"),
    _: CurrentUser = Depends(get_current_user),
):
    q = select(BomLine).where(BomLine.campaign_id == campaign_id, BomLine.deleted.is_(False))
    if parent_ref:
        q = q.where(BomLine.parent_ref == parent_ref)
    if search:
        like = f"%{search}%"
        q = q.where(
            BomLine.parent_ref.ilike(like)
            | BomLine.child_ref.ilike(like)
            | BomLine.parent_desc.ilike(like)
        )
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(q.order_by(BomLine.parent_ref, BomLine.child_ref).offset(offset).limit(min(limit, 500))).all()
    return {"total": total, "items": [bom_out(b) for b in rows]}


@router.post("/bom", status_code=201)
def create_bom(
    campaign_id: int,
    payload: BomIn,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("referential.write")),
):
    _campaign(db, campaign_id, for_write=True)
    if payload.parent_ref.strip() == payload.child_ref.strip():
        raise HTTPException(400, "Une référence ne peut pas être son propre composant")
    exists = db.scalar(
        select(BomLine).where(
            BomLine.campaign_id == campaign_id,
            BomLine.parent_ref == payload.parent_ref.strip(),
            BomLine.child_ref == payload.child_ref.strip(),
        )
    )
    if exists is not None and not exists.deleted:
        raise HTTPException(409, "Ce lien de nomenclature existe déjà")
    if exists is not None:
        exists.deleted = False
        exists.qty = payload.qty
        exists.unit = payload.unit
        exists.scrap_pct = payload.scrap_pct
        b = exists
    else:
        b = BomLine(campaign_id=campaign_id, **{**payload.model_dump(),
                    "parent_ref": payload.parent_ref.strip(), "child_ref": payload.child_ref.strip()})
        db.add(b)
    db.flush()
    audit(db, entity="bom", entity_id=b.id, action="CREATE", actor=user.email, campaign_id=campaign_id)
    return bom_out(b)


@router.patch("/bom/{bom_id}")
def update_bom(
    campaign_id: int,
    bom_id: int,
    payload: dict,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("referential.write")),
):
    _campaign(db, campaign_id, for_write=True)
    b = db.get(BomLine, bom_id)
    if b is None or b.campaign_id != campaign_id or b.deleted:
        raise HTTPException(404, "Ligne de nomenclature introuvable")
    for k in ("qty", "unit", "scrap_pct", "parent_desc"):
        if k in payload and payload[k] is not None:
            if k == "qty" and float(payload[k]) <= 0:
                raise HTTPException(400, "La quantité doit être strictement positive")
            setattr(b, k, payload[k])
    audit(db, entity="bom", entity_id=b.id, action="UPDATE", actor=user.email, campaign_id=campaign_id)
    return bom_out(b)


@router.delete("/bom/{bom_id}")
def delete_bom(
    campaign_id: int,
    bom_id: int,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("referential.write")),
):
    _campaign(db, campaign_id, for_write=True)
    b = db.get(BomLine, bom_id)
    if b is None or b.campaign_id != campaign_id:
        raise HTTPException(404, "Ligne de nomenclature introuvable")
    b.deleted = True
    audit(db, entity="bom", entity_id=b.id, action="DELETE", actor=user.email, campaign_id=campaign_id)
    return {"deleted": True}


@router.post("/bom/import")
async def import_bom(
    campaign_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("referential.write")),
):
    """Import de la « BOM FINALE » (ref_mere, desc_mere, ref_fille, quantite, unite)."""
    _campaign(db, campaign_id, for_write=True)
    content = await file.read()
    records = parse_referential(
        read_tabular(file.filename or "bom.xlsx", content), BOM_ALIASES, {"parent_ref", "child_ref", "qty"}
    )
    existing = {
        (b.parent_ref, b.child_ref): b
        for b in db.scalars(select(BomLine).where(BomLine.campaign_id == campaign_id))
    }
    # un même lien peut apparaître plusieurs fois dans le fichier (plusieurs
    # opérations consommant le même composant) : les quantités s'additionnent,
    # comme le faisait le regroupement Power Query historique.
    aggregated: dict[tuple[str, str], dict] = {}
    skipped = duplicates = 0
    for r in records:
        parent = str(r["parent_ref"]).strip()
        child = str(r["child_ref"]).strip()
        qty = _to_float(r.get("qty"))
        if not parent or not child or qty is None or qty <= 0 or parent == child:
            skipped += 1
            continue
        key = (parent, child)
        if key in aggregated:
            aggregated[key]["qty"] += qty
            duplicates += 1
        else:
            aggregated[key] = dict(
                parent_desc=str(r.get("parent_desc") or "").strip() or None,
                qty=qty,
                unit=str(r.get("unit") or "PCE").strip() or "PCE",
                scrap_pct=_to_float(r.get("scrap_pct")) or 0.0,
            )
    created = updated = 0
    for (parent, child), fields in aggregated.items():
        if (parent, child) in existing:
            b = existing[(parent, child)]
            b.deleted = False
            for k, v in fields.items():
                setattr(b, k, v)
            updated += 1
        else:
            db.add(BomLine(campaign_id=campaign_id, parent_ref=parent, child_ref=child, **fields))
            created += 1
    audit(db, entity="bom", action="IMPORT", actor=user.email, campaign_id=campaign_id,
          details={"file": file.filename, "created": created, "updated": updated,
                   "skipped": skipped, "doublons_agreges": duplicates})
    return {"created": created, "updated": updated, "skipped": skipped,
            "doublons_agreges": duplicates}


# ---------------------------------------------------------------------------
# Zones
# ---------------------------------------------------------------------------
class ZoneIn(BaseModel):
    code: str = Field(..., min_length=2, max_length=80)
    label: str = ""
    site: str = "TRE"
    warehouse: str = "B06VRAC"
    location: str = "GENERIQUE"
    zone_group: str | None = None
    count_type: str = "VRAC_GENERIQUE"
    owner_team: str | None = None
    double_count_required: bool = True


def zone_out(z: Zone) -> dict:
    return {
        "id": z.id, "code": z.code, "label": z.label, "site": z.site,
        "warehouse": z.warehouse, "location": z.location, "zone_group": z.zone_group,
        "count_type": z.count_type, "owner_team": z.owner_team,
        "status": z.status, "double_count_required": z.double_count_required,
    }


@router.get("/zones")
def list_zones(
    campaign_id: int,
    count_type: str | None = None,
    db: Session = Depends(get_db, scope="function"),
    _: CurrentUser = Depends(get_current_user),
):
    q = select(Zone).where(Zone.campaign_id == campaign_id, Zone.deleted.is_(False))
    if count_type:
        q = q.where(Zone.count_type == count_type)
    return [zone_out(z) for z in db.scalars(q.order_by(Zone.code)).all()]


@router.post("/zones", status_code=201)
def create_zone(
    campaign_id: int,
    payload: ZoneIn,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("referential.write")),
):
    _campaign(db, campaign_id, for_write=True)
    if payload.count_type not in ("VRAC_GENERIQUE", "VRAC", "ETIQUETTE", "EXTERNE"):
        raise HTTPException(400, "Type de zone invalide")
    exists = db.scalar(
        select(Zone).where(Zone.campaign_id == campaign_id, Zone.code == payload.code.strip())
    )
    if exists is not None and not exists.deleted:
        raise HTTPException(409, f"La zone « {payload.code} » existe déjà")
    z = Zone(campaign_id=campaign_id, **{**payload.model_dump(), "code": payload.code.strip()})
    db.add(z)
    db.flush()
    audit(db, entity="zone", entity_id=z.id, action="CREATE", actor=user.email, campaign_id=campaign_id)
    return zone_out(z)


@router.patch("/zones/{zone_id}")
def update_zone(
    campaign_id: int,
    zone_id: int,
    payload: dict,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("referential.write")),
):
    # le statut d'une zone reste modifiable après gel (suivi terrain)
    z = db.get(Zone, zone_id)
    if z is None or z.campaign_id != campaign_id or z.deleted:
        raise HTTPException(404, "Zone introuvable")
    if set(payload.keys()) - {"status"}:
        _campaign(db, campaign_id, for_write=True)
    editable = set(ZoneIn.model_fields) - {"code"} | {"status"}
    for k, v in payload.items():
        if k in editable and v is not None:
            if k == "status" and v not in ("A_COMPTER", "EN_COURS", "COMPTEE", "EN_RECOMPTAGE", "VALIDEE"):
                raise HTTPException(400, "Statut de zone invalide")
            setattr(z, k, v)
    audit(db, entity="zone", entity_id=z.id, action="UPDATE", actor=user.email,
          campaign_id=campaign_id, details={k: str(v) for k, v in payload.items()})
    return zone_out(z)


@router.delete("/zones/{zone_id}")
def delete_zone(
    campaign_id: int,
    zone_id: int,
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("referential.write")),
):
    _campaign(db, campaign_id, for_write=True)
    z = db.get(Zone, zone_id)
    if z is None or z.campaign_id != campaign_id:
        raise HTTPException(404, "Zone introuvable")
    z.deleted = True
    audit(db, entity="zone", entity_id=z.id, action="DELETE", actor=user.email, campaign_id=campaign_id)
    return {"deleted": True}


@router.post("/zones/import")
async def import_zones(
    campaign_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db, scope="function"),
    user: CurrentUser = Depends(require("referential.write")),
):
    _campaign(db, campaign_id, for_write=True)
    content = await file.read()
    records = parse_referential(read_tabular(file.filename or "zones.xlsx", content), ZONE_ALIASES, {"code"})
    existing = {z.code: z for z in db.scalars(select(Zone).where(Zone.campaign_id == campaign_id))}
    type_map = {
        "vrac": "VRAC", "etiquette": "ETIQUETTE", "externe": "EXTERNE",
        "vrac_generique": "VRAC_GENERIQUE", "vrac generique": "VRAC_GENERIQUE",
    }
    created = updated = 0
    for r in records:
        code = str(r["code"]).strip()
        raw_type = str(r.get("count_type") or "").strip().lower()
        count_type = type_map.get(raw_type, "VRAC_GENERIQUE")
        fields = dict(
            label=str(r.get("label") or "").strip(),
            site=str(r.get("site") or "TRE").strip() or "TRE",
            warehouse=str(r.get("warehouse") or "B06VRAC").strip(),
            location=str(r.get("location") or "").strip(),
            zone_group=str(r.get("zone_group") or "").strip() or None,
            count_type=count_type,
            owner_team=str(r.get("owner_team") or "").strip() or None,
        )
        if code in existing:
            z = existing[code]
            z.deleted = False
            for k, v in fields.items():
                setattr(z, k, v)
            updated += 1
        else:
            z = Zone(campaign_id=campaign_id, code=code, **fields)
            db.add(z)
            existing[code] = z  # doublon intra-fichier : la 2e occurrence met à jour
            created += 1
    audit(db, entity="zone", action="IMPORT", actor=user.email, campaign_id=campaign_id,
          details={"file": file.filename, "created": created, "updated": updated})
    return {"created": created, "updated": updated}
