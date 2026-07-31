"""Comparaison entre deux inventaires et rapprochement avec les mouvements ERP.

Pour chaque article :
    variation_stock  = stock_avant(campagne B) - stock_avant(campagne A)
    mouvements_nets  = Σ mouvements ERP entre les deux dates de cut-off
    inexpliqué       = variation_stock - mouvements_nets

Les mouvements proviennent des tables ERP du catalogue Databricks (entrepôt
SQL) lorsque l'app tourne dans le workspace ; en local, des mouvements déjà
rapatriés en base (table ``stock_movements``) sont utilisés.
"""
from __future__ import annotations

from collections import defaultdict

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.orm import Article, Campaign, StockMovement, StockSnapshot
from app.services.integrations import ErpClient


def compare_campaigns(
    db: Session,
    campaign_a_id: int,
    campaign_b_id: int,
    *,
    min_abs_value: float = 0.0,
    use_erp: bool = True,
) -> dict:
    a = db.get(Campaign, campaign_a_id)
    b = db.get(Campaign, campaign_b_id)
    if a is None or b is None:
        raise HTTPException(404, "Campagne introuvable")
    if a.cutoff_date == b.cutoff_date:
        raise HTTPException(400, "Les deux campagnes doivent avoir des dates de cut-off différentes")
    if a.cutoff_date > b.cutoff_date:
        a, b = b, a  # A = la plus ancienne

    def _stock(campaign_id: int) -> dict[str, float]:
        agg: dict[str, float] = defaultdict(float)
        for s in db.scalars(
            select(StockSnapshot).where(
                StockSnapshot.campaign_id == campaign_id, StockSnapshot.phase == "AVANT"
            )
        ):
            agg[s.ref] += s.qty
        return agg

    stock_a = _stock(a.id)
    stock_b = _stock(b.id)

    # mouvements entre les deux cut-offs
    moves: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    erp_used = False
    if use_erp:
        try:
            erp = ErpClient()
            if erp.settings.is_databricks:
                rows = erp.fetch_movements(
                    a.site, a.cutoff_date.isoformat(), b.cutoff_date.isoformat()
                )
                for r in rows:
                    moves[str(r["ref"])][str(r.get("movement_type") or "AUTRE")] += float(r.get("qty") or 0.0)
                erp_used = True
        except Exception:
            erp_used = False  # bascule silencieuse sur les mouvements locaux
    if not erp_used:
        for m in db.scalars(
            select(StockMovement).where(StockMovement.campaign_id.in_([a.id, b.id]))
        ):
            if a.cutoff_date <= m.movement_date < b.cutoff_date or (
                m.campaign_id == b.id and not m.before_cutoff
            ):
                moves[m.ref][m.movement_type] += m.qty

    prices = {
        art.ref: art.price_std
        for art in db.scalars(select(Article).where(Article.campaign_id == b.id, Article.deleted.is_(False)))
    }
    designations = {
        art.ref: art.designation
        for art in db.scalars(select(Article).where(Article.campaign_id == b.id, Article.deleted.is_(False)))
    }

    refs = sorted(set(stock_a) | set(stock_b) | set(moves))
    lines = []
    totals = {"variation_value": 0.0, "moves_value": 0.0, "unexplained_value": 0.0}
    for ref in refs:
        qa = stock_a.get(ref, 0.0)
        qb = stock_b.get(ref, 0.0)
        variation = qb - qa
        net_moves = sum(moves.get(ref, {}).values())
        unexplained = variation - net_moves
        price = prices.get(ref, 0.0)
        line = {
            "ref": ref,
            "designation": designations.get(ref),
            "stock_a": qa,
            "stock_b": qb,
            "variation_qty": variation,
            "moves_qty": net_moves,
            "moves_detail": dict(moves.get(ref, {})),
            "unexplained_qty": unexplained,
            "price_std": price,
            "variation_value": round(variation * price, 2),
            "unexplained_value": round(unexplained * price, 2),
        }
        if abs(line["unexplained_value"]) < min_abs_value and abs(line["variation_value"]) < min_abs_value:
            continue
        totals["variation_value"] += line["variation_value"]
        totals["moves_value"] += round(net_moves * price, 2)
        totals["unexplained_value"] += line["unexplained_value"]
        lines.append(line)

    lines.sort(key=lambda l: -abs(l["unexplained_value"]))
    return {
        "campaign_a": {"id": a.id, "code": a.code, "cutoff_date": a.cutoff_date.isoformat()},
        "campaign_b": {"id": b.id, "code": b.code, "cutoff_date": b.cutoff_date.isoformat()},
        "movements_source": "ERP (entrepôt SQL)" if erp_used else "Base locale (stock_movements)",
        "totals": {k: round(v, 2) for k, v in totals.items()},
        "lines": lines[:500],
        "line_count": len(lines),
    }
