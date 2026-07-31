"""Analyses avancées embarquées : classification ABC, segments, causes racines.

Les analyses lourdes (modèles scikit-learn entraînés sur l'historique des
campagnes) tournent dans un job Lakeflow (voir ``jobs/ml_root_causes.py``) et
écrivent leurs scores dans Delta. L'app embarque des méthodes statistiques
robustes, sans dépendance, pour un retour immédiat pendant l'inventaire.
"""
from __future__ import annotations

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.models.orm import Variance


def abc_classification(db: Session, campaign_id: int) -> dict:
    """Pareto A/B/C par valeur de stock et par contribution aux écarts absolus."""
    variances = list(db.scalars(select(Variance).where(Variance.campaign_id == campaign_id)))
    if not variances:
        return {"classes": [], "items": []}

    def classify(sorted_items: list[Variance], key) -> dict[str, str]:
        total = sum(key(v) for v in sorted_items) or 1.0
        out: dict[str, str] = {}
        cum = 0.0
        for v in sorted_items:
            cum += key(v)
            share = cum / total
            out[v.ref] = "A" if share <= 0.8 else ("B" if share <= 0.95 else "C")
        return out

    by_value = classify(
        sorted(variances, key=lambda v: -(v.book_qty * v.price_std)),
        lambda v: max(v.book_qty * v.price_std, 0.0),
    )
    by_gap = classify(
        sorted(variances, key=lambda v: -v.abs_delta_value), lambda v: v.abs_delta_value
    )
    matrix: dict[str, int] = defaultdict(int)
    items = []
    for v in variances:
        c_val, c_gap = by_value.get(v.ref, "C"), by_gap.get(v.ref, "C")
        matrix[f"{c_val}{c_gap}"] += 1
        items.append(
            {
                "ref": v.ref,
                "designation": v.designation,
                "classe_valeur": c_val,
                "classe_ecart": c_gap,
                "book_value": round(v.book_qty * v.price_std, 2),
                "abs_delta_value": round(v.abs_delta_value, 2),
            }
        )
    items.sort(key=lambda x: -x["abs_delta_value"])
    return {
        "matrix": dict(matrix),
        "items": items[:300],
        "hint": "Les références A/A (forte valeur ET fort écart) sont prioritaires "
        "pour les recomptages et l'analyse de causes racines.",
    }


SEGMENT_RULES = [
    ("NON_COMPTE", "Stock livre sans comptage", lambda v: v.book_qty > 0 and v.counted_qty == 0),
    ("SANS_STOCK_LIVRE", "Compté sans stock livre", lambda v: v.book_qty == 0 and v.counted_qty > 0),
    ("ABERRATION_PROBABLE", "Ratio compté/livre statistiquement aberrant",
     lambda v: v.anomaly_score is not None and v.anomaly_score > 3.5),
    ("ECLATEMENT_DOMINANT", "Quantité majoritairement issue d'un éclatement BOM",
     lambda v: v.counted_qty > 0 and v.counted_exploded_qty / v.counted_qty > 0.6),
    ("ECART_MAJEUR", "Écart valorisé majeur", lambda v: abs(v.delta_value) >= 50000),
    ("CONFORME", "Écart nul ou mineur", lambda v: abs(v.delta_value) < 500),
]


def variance_segments(db: Session, campaign_id: int) -> list[dict]:
    """Segmente les écarts par profil — première étape de l'analyse de causes racines."""
    variances = list(db.scalars(select(Variance).where(Variance.campaign_id == campaign_id)))
    segments: dict[str, dict] = {
        code: {"code": code, "label": label, "refs": 0, "delta_value": 0.0, "examples": []}
        for code, label, _ in SEGMENT_RULES
    }
    other = {"code": "AUTRE", "label": "Écart à instruire (aucun profil dominant)", "refs": 0,
             "delta_value": 0.0, "examples": []}
    for v in variances:
        placed = False
        for code, _, rule in SEGMENT_RULES:
            if rule(v):
                seg = segments[code]
                seg["refs"] += 1
                seg["delta_value"] += v.delta_value
                if len(seg["examples"]) < 5:
                    seg["examples"].append({"ref": v.ref, "delta_value": round(v.delta_value, 2)})
                placed = True
                break
        if not placed:
            other["refs"] += 1
            other["delta_value"] += v.delta_value
            if len(other["examples"]) < 5:
                other["examples"].append({"ref": v.ref, "delta_value": round(v.delta_value, 2)})
    out = [s for s in list(segments.values()) + [other] if s["refs"]]
    for s in out:
        s["delta_value"] = round(s["delta_value"], 2)
    return out


def apply_suggested_causes(db: Session, campaign_id: int, actor: str, *, only_minor: bool = False) -> int:
    """Valide en masse les causes suggérées par le moteur (sans écraser l'humain)."""
    n = 0
    for v in db.scalars(
        select(Variance).where(
            Variance.campaign_id == campaign_id,
            Variance.cause_code.is_(None),
            Variance.suggested_cause.is_not(None),
        )
    ):
        if only_minor and v.suggested_cause != "13-ECART_MINEUR":
            continue
        v.cause_code = v.suggested_cause
        v.cause_source = "REGLE"
        n += 1
    if n:
        audit(db, entity="variance", action="APPLY_SUGGESTED_CAUSES", actor=actor,
              campaign_id=campaign_id, details={"applied": n, "only_minor": only_minor})
    return n
