"""Agrégations pour les tableaux de bord et les analyses multi-axes.

Remplace les TCD et l'onglet TOP ECARTS du BILAN : les mêmes chiffres, mais
recalculés depuis les données versionnées, sans formule cassée ni #REF!.
"""
from __future__ import annotations

from collections import defaultdict

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.orm import (
    Campaign,
    CountLine,
    CountSheet,
    RecountTask,
    ScanDocument,
    Variance,
    Zone,
)


def campaign_kpis(db: Session, campaign_id: int) -> dict:
    campaign = db.get(Campaign, campaign_id)
    zones = list(db.scalars(select(Zone).where(Zone.campaign_id == campaign_id, Zone.deleted.is_(False))))
    zones_done = [z for z in zones if z.status in ("COMPTEE", "VALIDEE")]
    n_lines = db.scalar(
        select(func.count()).select_from(CountLine).where(
            CountLine.campaign_id == campaign_id, CountLine.deleted.is_(False)
        )
    ) or 0
    n_anomalies = db.scalar(
        select(func.count()).select_from(CountLine).where(
            CountLine.campaign_id == campaign_id,
            CountLine.deleted.is_(False),
            CountLine.status == "ANOMALIE",
        )
    ) or 0
    n_sheets = db.scalar(
        select(func.count()).select_from(CountSheet).where(
            CountSheet.campaign_id == campaign_id, CountSheet.deleted.is_(False)
        )
    ) or 0
    variances = list(db.scalars(select(Variance).where(Variance.campaign_id == campaign_id)))
    gap_neg = sum(v.delta_value for v in variances if v.delta_value < 0)
    gap_pos = sum(v.delta_value for v in variances if v.delta_value > 0)
    book_value = sum(v.book_qty * v.price_std for v in variances)
    recounts_open = db.scalar(
        select(func.count()).select_from(RecountTask).where(
            RecountTask.campaign_id == campaign_id, RecountTask.status.in_(["PROPOSE", "EN_COURS"])
        )
    ) or 0
    scans_pending = db.scalar(
        select(func.count()).select_from(ScanDocument).where(
            ScanDocument.campaign_id == campaign_id,
            ScanDocument.deleted.is_(False),
            ScanDocument.status.in_(["CHARGE", "A_VALIDER", "ERREUR"]),
        )
    ) or 0
    computed_at = max((v.computed_at for v in variances), default=None)
    return {
        "campaign": {
            "id": campaign.id,
            "code": campaign.code,
            "label": campaign.label,
            "status": campaign.status,
            "cutoff_date": campaign.cutoff_date.isoformat(),
        },
        "zones_total": len(zones),
        "zones_done": len(zones_done),
        "zones_progress_pct": round(len(zones_done) / len(zones) * 100, 1) if zones else 0.0,
        "sheets": n_sheets,
        "count_lines": n_lines,
        "anomalies": n_anomalies,
        "anomaly_rate_pct": round(n_anomalies / n_lines * 100, 1) if n_lines else 0.0,
        "recounts_open": recounts_open,
        "scans_pending": scans_pending,
        "book_value": round(book_value, 2),
        "gap_value_neg": round(gap_neg, 2),
        "gap_value_pos": round(gap_pos, 2),
        "gap_value_net": round(gap_neg + gap_pos, 2),
        "gap_value_abs": round(abs(gap_neg) + gap_pos, 2),
        "accuracy_pct": round(max(0.0, 1 - (abs(gap_neg) + gap_pos) / book_value) * 100, 2)
        if book_value
        else None,
        "computed_at": computed_at.isoformat() if computed_at else None,
    }


def variances_by(db: Session, campaign_id: int, axis: str) -> list[dict]:
    """Agrégation des écarts par axe : program | product | product_type | cause."""
    col = {
        "program": Variance.program,
        "product": Variance.product,
        "product_type": Variance.product_type,
        "cause": func.coalesce(Variance.cause_code, Variance.suggested_cause),
    }.get(axis)
    if col is None:
        raise ValueError(f"Axe inconnu : {axis}")
    rows = db.execute(
        select(
            col.label("key"),
            func.count().label("refs"),
            func.sum(Variance.delta_value).label("delta_value"),
            func.sum(Variance.abs_delta_value).label("abs_delta_value"),
            func.sum(Variance.book_qty * Variance.price_std).label("book_value"),
        )
        .where(Variance.campaign_id == campaign_id)
        .group_by(col)
    ).all()
    out = [
        {
            "key": r.key or "(non renseigné)",
            "refs": r.refs,
            "delta_value": round(r.delta_value or 0.0, 2),
            "abs_delta_value": round(r.abs_delta_value or 0.0, 2),
            "book_value": round(r.book_value or 0.0, 2),
        }
        for r in rows
    ]
    out.sort(key=lambda x: -x["abs_delta_value"])
    return out


def top_variances(
    db: Session,
    campaign_id: int,
    *,
    limit: int = 50,
    order: str = "abs_value",
    program: str | None = None,
    product: str | None = None,
    cause: str | None = None,
    flagged_only: bool = False,
    search: str | None = None,
) -> list[Variance]:
    q = select(Variance).where(Variance.campaign_id == campaign_id)
    if program:
        q = q.where(Variance.program == program)
    if product:
        q = q.where(Variance.product == product)
    if cause:
        q = q.where(func.coalesce(Variance.cause_code, Variance.suggested_cause) == cause)
    if flagged_only:
        q = q.where(Variance.analysis_flag.is_(True))
    if search:
        like = f"%{search}%"
        q = q.where(Variance.ref.ilike(like) | Variance.designation.ilike(like))
    if order == "delta_value":
        q = q.order_by(Variance.delta_value)
    elif order == "anomaly_score":
        q = q.order_by(Variance.anomaly_score.desc().nullslast())
    else:
        q = q.order_by(Variance.abs_delta_value.desc())
    return list(db.scalars(q.limit(limit)))


def zone_progress(db: Session, campaign_id: int) -> list[dict]:
    zones = list(db.scalars(select(Zone).where(Zone.campaign_id == campaign_id, Zone.deleted.is_(False))))
    sheets = list(
        db.scalars(
            select(CountSheet).where(CountSheet.campaign_id == campaign_id, CountSheet.deleted.is_(False))
        )
    )
    lines_by_sheet: dict[int, int] = defaultdict(int)
    anomalies_by_sheet: dict[int, int] = defaultdict(int)
    for line in db.scalars(
        select(CountLine).where(CountLine.campaign_id == campaign_id, CountLine.deleted.is_(False))
    ):
        lines_by_sheet[line.sheet_id] += 1
        if line.status == "ANOMALIE":
            anomalies_by_sheet[line.sheet_id] += 1
    out = []
    for z in sorted(zones, key=lambda z: z.code):
        z_sheets = [s for s in sheets if s.zone_id == z.id]
        out.append(
            {
                "id": z.id,
                "code": z.code,
                "count_type": z.count_type,
                "status": z.status,
                "zone_group": z.zone_group,
                "double_count_required": z.double_count_required,
                "sheets": len(z_sheets),
                "passes": sorted({s.pass_no for s in z_sheets}),
                "lines": sum(lines_by_sheet[s.id] for s in z_sheets),
                "anomalies": sum(anomalies_by_sheet[s.id] for s in z_sheets),
            }
        )
    return out


def anomaly_summary(db: Session, campaign_id: int) -> dict:
    from app.services.engine import ANOMALY_LABELS, BLOCKING

    counts: dict[str, int] = defaultdict(int)
    for line in db.scalars(
        select(CountLine).where(
            CountLine.campaign_id == campaign_id,
            CountLine.deleted.is_(False),
            CountLine.anomalies.is_not(None),
        )
    ):
        for a in line.anomalies or []:
            counts[a] += 1
    return {
        "total": sum(counts.values()),
        "items": [
            {
                "code": code,
                "label": ANOMALY_LABELS.get(code, code),
                "count": n,
                "blocking": code in BLOCKING,
            }
            for code, n in sorted(counts.items(), key=lambda kv: -kv[1])
        ],
    }
