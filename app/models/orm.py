"""Modèle de données de la solution inventaires.

Principes (cf. document de cadrage) :
- une campagne = un dossier immuable : tous les référentiels (articles, BOM,
  zones, exclusions, prix) sont versionnés PAR campagne ;
- les identifiants métier ne sont jamais concaténés : chaque dimension a sa
  colonne et sa clé technique ;
- suppressions logiques (champ ``deleted``) plutôt que physiques ;
- chaque changement d'état crée un événement d'audit.
"""
from __future__ import annotations

import datetime as dt

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


# ---------------------------------------------------------------------------
# Cycle de vie d'une campagne
# ---------------------------------------------------------------------------
CAMPAIGN_STATUSES = [
    "BROUILLON",
    "PREPAREE",
    "GELEE",
    "COMPTAGE_OUVERT",
    "RECOMPTAGE",
    "RECONCILIATION",
    "APPROBATION_FINANCE",
    "POSTEE_D365",
    "CLOTUREE",
]

# Transitions autorisées (une campagne clôturée n'est JAMAIS réouverte :
# une correction passe par une campagne d'ajustement liée).
CAMPAIGN_TRANSITIONS: dict[str, list[str]] = {
    "BROUILLON": ["PREPAREE"],
    "PREPAREE": ["GELEE", "BROUILLON"],
    "GELEE": ["COMPTAGE_OUVERT"],
    "COMPTAGE_OUVERT": ["RECOMPTAGE", "RECONCILIATION"],
    "RECOMPTAGE": ["COMPTAGE_OUVERT", "RECONCILIATION"],
    "RECONCILIATION": ["APPROBATION_FINANCE", "RECOMPTAGE"],
    "APPROBATION_FINANCE": ["POSTEE_D365", "RECONCILIATION"],
    "POSTEE_D365": ["CLOTUREE"],
    "CLOTUREE": [],
}

# Statuts pendant lesquels les lignes de comptage restent modifiables.
COUNTING_OPEN_STATUSES = {"GELEE", "COMPTAGE_OUVERT", "RECOMPTAGE", "RECONCILIATION"}


class Campaign(Base):
    __tablename__ = "campaigns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(40), unique=True)  # ex : INV-2026-Q2
    label: Mapped[str] = mapped_column(String(200))
    site: Mapped[str] = mapped_column(String(40), default="TRE")
    cutoff_date: Mapped[dt.date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(30), default="BROUILLON")

    # Seuils pilotant contrôles et recomptages
    seuil_valeur_abs: Mapped[float] = mapped_column(Float, default=5000.0)   # € par article
    seuil_pct: Mapped[float] = mapped_column(Float, default=10.0)            # % écart qté
    seuil_divergence_double: Mapped[float] = mapped_column(Float, default=5.0)  # % entre 2 comptages
    seuil_photo_valeur: Mapped[float] = mapped_column(Float, default=20000.0)

    notes: Mapped[str | None] = mapped_column(Text, default=None)
    source_campaign_id: Mapped[int | None] = mapped_column(
        ForeignKey("campaigns.id"), default=None
    )  # campagne dont les référentiels ont été dupliqués
    adjustment_of_id: Mapped[int | None] = mapped_column(
        ForeignKey("campaigns.id"), default=None
    )  # campagne d'ajustement liée à une campagne clôturée
    erp_journal_number: Mapped[str | None] = mapped_column(String(60), default=None)

    created_by: Mapped[str] = mapped_column(String(120), default="system")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    frozen_at: Mapped[dt.datetime | None] = mapped_column(DateTime, default=None)
    closed_at: Mapped[dt.datetime | None] = mapped_column(DateTime, default=None)

    zones: Mapped[list["Zone"]] = relationship(back_populates="campaign")


class Article(Base):
    """Référentiel article snapshoté par campagne (jamais partagé)."""

    __tablename__ = "articles"
    __table_args__ = (
        UniqueConstraint("campaign_id", "ref", name="uq_article_campaign_ref"),
        Index("ix_articles_campaign", "campaign_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id"))
    ref: Mapped[str] = mapped_column(String(60))
    designation: Mapped[str] = mapped_column(String(300), default="")
    unit: Mapped[str] = mapped_column(String(20), default="PCE")
    price_std: Mapped[float] = mapped_column(Float, default=0.0)  # prix gelé campagne
    item_group: Mapped[str | None] = mapped_column(String(60), default=None)
    lifecycle_status: Mapped[str | None] = mapped_column(String(60), default=None)
    product_type: Mapped[str | None] = mapped_column(String(60), default=None)  # BOP/WIP/PF...
    program: Mapped[str | None] = mapped_column(String(60), default=None)  # M3 Gen2, M4 BEV...
    product: Mapped[str | None] = mapped_column(String(60), default=None)   # STATOR, ROTOR...
    sub_product: Mapped[str | None] = mapped_column(String(60), default=None)
    kind: Mapped[str] = mapped_column(String(20), default="COMPOSANT")  # COMPOSANT|SEMI_FINI|PRODUIT_FINI
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    excluded: Mapped[bool] = mapped_column(Boolean, default=False)  # liste « A EXCLURE »
    exclusion_reason: Mapped[str | None] = mapped_column(String(200), default=None)
    critical: Mapped[bool] = mapped_column(Boolean, default=False)  # référence critique -> recomptage
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)


class BomLine(Base):
    """Nomenclature gelée par campagne : ref_mere -> ref_fille x quantite."""

    __tablename__ = "bom_lines"
    __table_args__ = (
        UniqueConstraint("campaign_id", "parent_ref", "child_ref", name="uq_bom_edge"),
        Index("ix_bom_campaign_parent", "campaign_id", "parent_ref"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id"))
    parent_ref: Mapped[str] = mapped_column(String(60))
    parent_desc: Mapped[str | None] = mapped_column(String(300), default=None)
    child_ref: Mapped[str] = mapped_column(String(60))
    qty: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(20), default="PCE")
    scrap_pct: Mapped[float] = mapped_column(Float, default=0.0)  # rendement/rebut documenté
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)


ZONE_COUNT_TYPES = ["VRAC_GENERIQUE", "VRAC", "ETIQUETTE", "EXTERNE"]
ZONE_STATUSES = ["A_COMPTER", "EN_COURS", "COMPTEE", "EN_RECOMPTAGE", "VALIDEE"]


class Zone(Base):
    """Zone de comptage (ex-onglet du classeur VRAC ou zone étiquettes)."""

    __tablename__ = "zones"
    __table_args__ = (
        UniqueConstraint("campaign_id", "code", name="uq_zone_campaign_code"),
        Index("ix_zones_campaign", "campaign_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id"))
    code: Mapped[str] = mapped_column(String(80))          # ex : STK MALDANER
    label: Mapped[str] = mapped_column(String(200), default="")
    site: Mapped[str] = mapped_column(String(40), default="TRE")
    warehouse: Mapped[str] = mapped_column(String(40), default="B06VRAC")
    location: Mapped[str] = mapped_column(String(60), default="GENERIQUE")
    zone_group: Mapped[str | None] = mapped_column(String(120), default=None)  # ex : Logistique Magasins
    count_type: Mapped[str] = mapped_column(String(20), default="VRAC_GENERIQUE")
    owner_team: Mapped[str | None] = mapped_column(String(120), default=None)
    status: Mapped[str] = mapped_column(String(20), default="A_COMPTER")
    double_count_required: Mapped[bool] = mapped_column(Boolean, default=True)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)

    campaign: Mapped[Campaign] = relationship(back_populates="zones")


SNAPSHOT_PHASES = ["AVANT", "APRES"]


class StockSnapshot(Base):
    """Photo du stock ERP (avant gel / après comptabilisation)."""

    __tablename__ = "stock_snapshots"
    __table_args__ = (
        Index("ix_snap_campaign_phase_ref", "campaign_id", "phase", "ref"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id"))
    phase: Mapped[str] = mapped_column(String(10), default="AVANT")  # AVANT | APRES
    ref: Mapped[str] = mapped_column(String(60))
    designation: Mapped[str | None] = mapped_column(String(300), default=None)
    site: Mapped[str] = mapped_column(String(40), default="TRE")
    warehouse: Mapped[str] = mapped_column(String(40))
    location: Mapped[str] = mapped_column(String(60))
    qty: Mapped[float] = mapped_column(Float, default=0.0)
    unit: Mapped[str] = mapped_column(String(20), default="PCE")
    cost_financial: Mapped[float] = mapped_column(Float, default=0.0)
    cost_physical: Mapped[float] = mapped_column(Float, default=0.0)
    snapped_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)


SHEET_SOURCES = ["SAISIE", "IMPORT_FICHIER", "SCAN_LLM", "SIMULATION"]
SHEET_STATUSES = ["BROUILLON", "SOUMISE", "VALIDEE", "REJETEE"]
COUNT_SOURCES = ["BDL", "MOM_WAITING", "MOM_OK", "ETIQUETTE", "EXTERNE"]


class CountSheet(Base):
    """Feuille de comptage : 1er comptage, 2e comptage ou recomptage arbitré."""

    __tablename__ = "count_sheets"
    __table_args__ = (Index("ix_sheets_campaign_zone", "campaign_id", "zone_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id"))
    zone_id: Mapped[int] = mapped_column(ForeignKey("zones.id"))
    pass_no: Mapped[int] = mapped_column(Integer, default=1)  # 1, 2 = double, 3 = arbitrage
    counter_name: Mapped[str | None] = mapped_column(String(120), default=None)
    counter_email: Mapped[str | None] = mapped_column(String(200), default=None)
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime, default=None)
    ended_at: Mapped[dt.datetime | None] = mapped_column(DateTime, default=None)
    source_kind: Mapped[str] = mapped_column(String(20), default="SAISIE")
    scan_document_id: Mapped[int | None] = mapped_column(ForeignKey("scan_documents.id"), default=None)
    status: Mapped[str] = mapped_column(String(20), default="BROUILLON")
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[str] = mapped_column(String(200), default="system")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)

    lines: Mapped[list["CountLine"]] = relationship(back_populates="sheet")


class CountLine(Base):
    """Ligne de comptage — la donnée élémentaire de toute la solution."""

    __tablename__ = "count_lines"
    __table_args__ = (
        Index("ix_lines_campaign_ref", "campaign_id", "ref"),
        Index("ix_lines_sheet", "sheet_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id"))
    sheet_id: Mapped[int] = mapped_column(ForeignKey("count_sheets.id"))
    line_no: Mapped[int] = mapped_column(Integer, default=0)
    section_label: Mapped[str | None] = mapped_column(String(200), default=None)
    ref_raw: Mapped[str] = mapped_column(String(120))       # tel que saisi / lu par le LLM
    ref: Mapped[str | None] = mapped_column(String(60), default=None)  # résolu vs référentiel
    designation: Mapped[str | None] = mapped_column(String(300), default=None)
    qty: Mapped[float | None] = mapped_column(Float, default=None)  # None = non compté, 0 = zéro explicite
    unit: Mapped[str | None] = mapped_column(String(20), default=None)
    count_source: Mapped[str] = mapped_column(String(20), default="BDL")
    is_zero_explicit: Mapped[bool] = mapped_column(Boolean, default=False)
    photo_path: Mapped[str | None] = mapped_column(String(500), default=None)
    justification: Mapped[str | None] = mapped_column(String(300), default=None)
    status: Mapped[str] = mapped_column(String(20), default="OK")  # OK | ANOMALIE | EXCLUE
    anomalies: Mapped[list | None] = mapped_column(JSON, default=None)
    llm_confidence: Mapped[float | None] = mapped_column(Float, default=None)
    created_by: Mapped[str] = mapped_column(String(200), default="system")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    updated_by: Mapped[str | None] = mapped_column(String(200), default=None)
    updated_at: Mapped[dt.datetime | None] = mapped_column(DateTime, default=None)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)

    sheet: Mapped[CountSheet] = relationship(back_populates="lines")


SCAN_STATUSES = ["CHARGE", "EXTRACTION_EN_COURS", "A_VALIDER", "INTEGRE", "ERREUR", "REJETE"]


class ScanDocument(Base):
    """Scan d'une feuille de comptage papier (zone VRAC GENERIQUE)."""

    __tablename__ = "scan_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id"))
    zone_id: Mapped[int | None] = mapped_column(ForeignKey("zones.id"), default=None)
    filename: Mapped[str] = mapped_column(String(300))
    storage_path: Mapped[str] = mapped_column(String(500))  # volume UC ou disque local
    content_type: Mapped[str] = mapped_column(String(100), default="application/pdf")
    pages: Mapped[int | None] = mapped_column(Integer, default=None)
    status: Mapped[str] = mapped_column(String(30), default="CHARGE")
    llm_model: Mapped[str | None] = mapped_column(String(120), default=None)
    llm_response: Mapped[dict | None] = mapped_column(JSON, default=None)
    error: Mapped[str | None] = mapped_column(Text, default=None)
    uploaded_by: Mapped[str] = mapped_column(String(200), default="system")
    uploaded_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)


RECOUNT_STATUSES = ["PROPOSE", "EN_COURS", "FAIT", "IGNORE"]


class RecountTask(Base):
    """Proposition / suivi de recomptage (3e comptage ou zone entière)."""

    __tablename__ = "recount_tasks"
    __table_args__ = (Index("ix_recount_campaign", "campaign_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id"))
    ref: Mapped[str | None] = mapped_column(String(60), default=None)
    zone_id: Mapped[int | None] = mapped_column(ForeignKey("zones.id"), default=None)
    reason_code: Mapped[str] = mapped_column(String(40))
    reason_detail: Mapped[str | None] = mapped_column(String(400), default=None)
    priority: Mapped[int] = mapped_column(Integer, default=2)  # 1 = haute
    qty_book: Mapped[float | None] = mapped_column(Float, default=None)
    qty_count: Mapped[float | None] = mapped_column(Float, default=None)
    value_gap: Mapped[float | None] = mapped_column(Float, default=None)
    status: Mapped[str] = mapped_column(String(20), default="PROPOSE")
    assigned_to: Mapped[str | None] = mapped_column(String(200), default=None)
    result_sheet_id: Mapped[int | None] = mapped_column(ForeignKey("count_sheets.id"), default=None)
    resolution_note: Mapped[str | None] = mapped_column(String(400), default=None)
    auto: Mapped[bool] = mapped_column(Boolean, default=True)  # généré par le moteur
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[dt.datetime | None] = mapped_column(DateTime, default=None)


JOURNAL_RUN_STATUSES = ["BROUILLON", "APPROUVE", "EXPORTE", "POSTE", "ANNULE"]


class JournalRun(Base):
    """Génération du journal de comptage VRAC GENERIQUE (lot idempotent)."""

    __tablename__ = "journal_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id"))
    run_no: Mapped[int] = mapped_column(Integer, default=1)
    idempotency_key: Mapped[str] = mapped_column(String(80), unique=True)
    status: Mapped[str] = mapped_column(String(20), default="BROUILLON")
    warehouse: Mapped[str] = mapped_column(String(40), default="B06VRAC")
    location: Mapped[str] = mapped_column(String(60), default="GENERIQUE")
    generated_by: Mapped[str] = mapped_column(String(200), default="system")
    generated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    approved_by: Mapped[str | None] = mapped_column(String(200), default=None)
    approved_at: Mapped[dt.datetime | None] = mapped_column(DateTime, default=None)
    erp_journal_number: Mapped[str | None] = mapped_column(String(60), default=None)
    stats: Mapped[dict | None] = mapped_column(JSON, default=None)

    lines: Mapped[list["JournalLine"]] = relationship(back_populates="run")


class JournalLine(Base):
    __tablename__ = "journal_lines"
    __table_args__ = (Index("ix_journal_run", "run_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("journal_runs.id"))
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id"))
    ref: Mapped[str] = mapped_column(String(60))
    designation: Mapped[str | None] = mapped_column(String(300), default=None)
    counted_qty: Mapped[float] = mapped_column(Float, default=0.0)   # quantité physique normalisée
    book_qty: Mapped[float] = mapped_column(Float, default=0.0)      # stock livre au cut-off
    delta_qty: Mapped[float] = mapped_column(Float, default=0.0)
    unit: Mapped[str] = mapped_column(String(20), default="PCE")
    price_std: Mapped[float] = mapped_column(Float, default=0.0)
    delta_value: Mapped[float] = mapped_column(Float, default=0.0)
    line_type: Mapped[str] = mapped_column(String(30), default="Unitaire")
    detail: Mapped[dict | None] = mapped_column(JSON, default=None)  # décomposition BDL/MOM/éclatement

    run: Mapped[JournalRun] = relationship(back_populates="lines")


class Variance(Base):
    """Écart par article — résultat du moteur de réconciliation (recalculé)."""

    __tablename__ = "variances"
    __table_args__ = (
        UniqueConstraint("campaign_id", "ref", name="uq_variance_campaign_ref"),
        Index("ix_variances_campaign", "campaign_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id"))
    ref: Mapped[str] = mapped_column(String(60))
    designation: Mapped[str | None] = mapped_column(String(300), default=None)
    program: Mapped[str | None] = mapped_column(String(60), default=None)
    product: Mapped[str | None] = mapped_column(String(60), default=None)
    product_type: Mapped[str | None] = mapped_column(String(60), default=None)
    unit: Mapped[str] = mapped_column(String(20), default="PCE")
    price_std: Mapped[float] = mapped_column(Float, default=0.0)

    book_qty: Mapped[float] = mapped_column(Float, default=0.0)       # snapshot cut-off (périmètre)
    cutoff_moves_qty: Mapped[float] = mapped_column(Float, default=0.0)  # mouvements admissibles
    counted_qty: Mapped[float] = mapped_column(Float, default=0.0)    # physique normalisé
    counted_direct_qty: Mapped[float] = mapped_column(Float, default=0.0)
    counted_exploded_qty: Mapped[float] = mapped_column(Float, default=0.0)
    delta_qty: Mapped[float] = mapped_column(Float, default=0.0)      # écart expliqué
    delta_value: Mapped[float] = mapped_column(Float, default=0.0)
    delta_pct: Mapped[float | None] = mapped_column(Float, default=None)
    abs_delta_value: Mapped[float] = mapped_column(Float, default=0.0)

    anomaly_score: Mapped[float | None] = mapped_column(Float, default=None)  # score statistique
    suggested_cause: Mapped[str | None] = mapped_column(String(60), default=None)
    cause_code: Mapped[str | None] = mapped_column(String(60), default=None)  # cause validée
    cause_source: Mapped[str | None] = mapped_column(String(20), default=None)  # REGLE|ML|HUMAIN
    analysis_flag: Mapped[bool] = mapped_column(Boolean, default=False)
    comment: Mapped[str | None] = mapped_column(String(500), default=None)
    computed_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)


class StockMovement(Base):
    """Mouvements ERP rapatriés pour le cut-off et la comparaison inter-inventaires."""

    __tablename__ = "stock_movements"
    __table_args__ = (Index("ix_moves_campaign_ref", "campaign_id", "ref"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id"))
    ref: Mapped[str] = mapped_column(String(60))
    movement_date: Mapped[dt.date] = mapped_column(Date)
    movement_type: Mapped[str] = mapped_column(String(30))  # RECEPTION|TRANSFERT|PRODUCTION|VENTE|CONSOMMATION|AJUSTEMENT|REBUT
    qty: Mapped[float] = mapped_column(Float, default=0.0)
    value: Mapped[float] = mapped_column(Float, default=0.0)
    warehouse: Mapped[str | None] = mapped_column(String(40), default=None)
    location: Mapped[str | None] = mapped_column(String(60), default=None)
    before_cutoff: Mapped[bool] = mapped_column(Boolean, default=True)
    admissible: Mapped[bool] = mapped_column(Boolean, default=True)  # admissible au cut-off
    source: Mapped[str] = mapped_column(String(30), default="ERP")
    reference_doc: Mapped[str | None] = mapped_column(String(80), default=None)


class AssignableCause(Base):
    """Taxonomie standard des causes d'écart (reprise du fichier BILAN)."""

    __tablename__ = "assignable_causes"

    code: Mapped[str] = mapped_column(String(60), primary_key=True)
    label: Mapped[str] = mapped_column(String(200))
    category: Mapped[str | None] = mapped_column(String(120), default=None)
    detail: Mapped[str | None] = mapped_column(String(300), default=None)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_campaign", "campaign_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_id: Mapped[int | None] = mapped_column(ForeignKey("campaigns.id"), default=None)
    entity: Mapped[str] = mapped_column(String(60))
    entity_id: Mapped[str | None] = mapped_column(String(60), default=None)
    action: Mapped[str] = mapped_column(String(60))
    actor: Mapped[str] = mapped_column(String(200), default="system")
    at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    details: Mapped[dict | None] = mapped_column(JSON, default=None)


class AppUser(Base):
    __tablename__ = "app_users"

    email: Mapped[str] = mapped_column(String(200), primary_key=True)
    display_name: Mapped[str | None] = mapped_column(String(200), default=None)
    role: Mapped[str] = mapped_column(String(30), default="LECTURE")
    # ADMIN | GESTIONNAIRE | COMPTEUR | FINANCE | LECTURE
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)


class AiReport(Base):
    """Synthèses et recommandations générées par IA (traçées)."""

    __tablename__ = "ai_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_id: Mapped[int | None] = mapped_column(ForeignKey("campaigns.id"), default=None)
    kind: Mapped[str] = mapped_column(String(30))  # SYNTHESE | RECOMMANDATIONS | COMPARAISON
    title: Mapped[str] = mapped_column(String(300), default="")
    content_md: Mapped[str] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(120), default=None)
    params: Mapped[dict | None] = mapped_column(JSON, default=None)
    created_by: Mapped[str] = mapped_column(String(200), default="system")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
