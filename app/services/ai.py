"""Synthèses et recommandations IA (remplace le PPT « Executive Summary » manuel).

Le contexte transmis au LLM est un agrégat chiffré (jamais de données
nominatives), et la sortie est stockée avec le modèle et les paramètres pour
la traçabilité. Toute synthèse est marquée « générée par IA — à vérifier ».
"""
from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.orm import AiReport, AssignableCause, Campaign, RecountTask, Variance
from app.services import analytics
from app.services.integrations import LlmClient

SYNTH_SYSTEM = (
    "Tu es un expert en gestion des stocks industriels, inventaires tournants et ERP "
    "Dynamics 365. Tu rédiges en français, de façon factuelle et actionnable, pour un "
    "comité de direction d'usine. Utilise le format Markdown avec des titres."
)


def _campaign_context(db: Session, campaign_id: int) -> dict:
    kpis = analytics.campaign_kpis(db, campaign_id)
    by_cause = analytics.variances_by(db, campaign_id, "cause")
    by_program = analytics.variances_by(db, campaign_id, "program")
    by_product = analytics.variances_by(db, campaign_id, "product")
    top = analytics.top_variances(db, campaign_id, limit=15)
    anomalies = analytics.anomaly_summary(db, campaign_id)
    recounts = db.scalars(
        select(RecountTask).where(RecountTask.campaign_id == campaign_id)
    ).all()
    causes = {c.code: c.label for c in db.scalars(select(AssignableCause))}
    return {
        "kpis": kpis,
        "ecarts_par_cause": [
            {**r, "libelle": causes.get(r["key"], r["key"])} for r in by_cause
        ],
        "ecarts_par_programme": by_program,
        "ecarts_par_produit": by_product,
        "top_ecarts": [
            {
                "ref": v.ref,
                "designation": v.designation,
                "programme": v.program,
                "qte_livre": v.book_qty,
                "qte_comptee": v.counted_qty,
                "ecart_qte": v.delta_qty,
                "ecart_valeur": v.delta_value,
                "cause": v.cause_code or v.suggested_cause,
            }
            for v in top
        ],
        "anomalies_saisie": anomalies,
        "recomptages": {
            "total": len(recounts),
            "ouverts": len([r for r in recounts if r.status in ("PROPOSE", "EN_COURS")]),
        },
    }


def generate_report(db: Session, campaign_id: int, kind: str, actor: str) -> AiReport:
    campaign = db.get(Campaign, campaign_id)
    context = _campaign_context(db, campaign_id)
    llm = LlmClient()

    if kind == "SYNTHESE":
        title = f"Synthèse exécutive — {campaign.code}"
        instruction = (
            "Rédige la synthèse exécutive de cette campagne d'inventaire (equivalent du "
            "« Inventory Executive Summary »). Structure attendue : 1) Chiffres clés et "
            "périmètre ; 2) Fiabilité du comptage (anomalies, recomptages) ; 3) Analyse des "
            "écarts par cause, programme et produit — cite les montants ; 4) Top écarts à "
            "instruire ; 5) Points forts / points d'amélioration ; 6) Décisions proposées."
        )
    elif kind == "RECOMMANDATIONS":
        title = f"Recommandations & plan d'actions — {campaign.code}"
        instruction = (
            "Propose un plan d'actions priorisé (quick wins / structurel) pour réduire les "
            "écarts d'inventaire, sur le modèle des « initiatives » : pour chaque cause "
            "majeure, donne l'initiative, l'impact attendu (en € si estimable à partir des "
            "chiffres), le responsable type (logistique, production, qualité, IT/ERP) et "
            "l'échéance suggérée. Termine par les indicateurs de suivi à mettre en place."
        )
    else:
        raise ValueError(f"Type de rapport inconnu : {kind}")

    content = llm.chat(
        [
            {"role": "system", "content": SYNTH_SYSTEM},
            {
                "role": "user",
                "content": instruction
                + "\n\nDonnées agrégées de la campagne (JSON) :\n```json\n"
                + json.dumps(context, ensure_ascii=False, default=str)
                + "\n```",
            },
        ],
        max_tokens=4000,
        temperature=0.2,
    )
    report = AiReport(
        campaign_id=campaign_id,
        kind=kind,
        title=title,
        content_md=content,
        model=llm.settings.llm_endpoint,
        params={"context_keys": list(context.keys())},
        created_by=actor,
    )
    db.add(report)
    db.flush()
    return report


def generate_comparison_report(db: Session, comparison: dict, actor: str) -> AiReport:
    llm = LlmClient()
    slim = {
        **comparison,
        "lines": comparison["lines"][:40],
    }
    content = llm.chat(
        [
            {"role": "system", "content": SYNTH_SYSTEM},
            {
                "role": "user",
                "content": (
                    "Analyse la variation de stock entre ces deux inventaires et son "
                    "rapprochement avec les mouvements ERP de la période. Identifie : les "
                    "variations expliquées par les mouvements, les variations inexpliquées à "
                    "instruire (avec hypothèses de causes racines), et les contrôles à mettre "
                    "en place.\n\n```json\n"
                    + json.dumps(slim, ensure_ascii=False, default=str)
                    + "\n```"
                ),
            },
        ],
        max_tokens=3000,
        temperature=0.2,
    )
    report = AiReport(
        campaign_id=comparison["campaign_b"]["id"],
        kind="COMPARAISON",
        title=f"Analyse variation {comparison['campaign_a']['code']} → {comparison['campaign_b']['code']}",
        content_md=content,
        model=llm.settings.llm_endpoint,
        params={
            "campaign_a": comparison["campaign_a"]["id"],
            "campaign_b": comparison["campaign_b"]["id"],
        },
        created_by=actor,
    )
    db.add(report)
    db.flush()
    return report
