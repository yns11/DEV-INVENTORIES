"""Moteur de réconciliation et de contrôle.

Reproduit — en le fiabilisant — ce que faisaient les requêtes Power Query du
classeur « STOCK VRAC » et les onglets d'analyse du « BILAN INVENTAIRE » :

1. résolution des références contre le référentiel gelé de la campagne ;
2. contrôles en ligne (erreurs de saisie, doublons, unités, hors périmètre…) ;
3. normalisation des trois flux :
   - BDL         : composants comptés directement,
   - MOM_WAITING : semi-finis en attente -> éclatement par la BOM gelée,
   - MOM_OK      : semi-finis confirmés -> maintien au niveau semi-fini,
   - ETIQUETTE / EXTERNE : quantités directes ;
4. calcul des écarts « expliqués » :
   écart = quantité physique normalisée - (stock snapshot + mouvements admissibles) ;
5. détection statistique des valeurs aberrantes (erreurs de saisie probables) ;
6. propositions de recomptage selon les seuils de la campagne ;
7. classification automatique des causes assignables (règles, affinées par ML).

Le recalcul est déclenché à CHAQUE action contenant des lignes de comptage
(saisie, import, validation de scan, simulation, suppression) et il est
idempotent : il reconstruit l'état à partir des données versionnées.
"""
from __future__ import annotations

import datetime as dt
import math
from collections import defaultdict
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.orm import (
    Article,
    BomLine,
    Campaign,
    CountLine,
    CountSheet,
    RecountTask,
    StockMovement,
    StockSnapshot,
    Variance,
    Zone,
    utcnow,
)

# ---------------------------------------------------------------------------
# Codes d'anomalies (contrôles en ligne)
# ---------------------------------------------------------------------------
ANOMALY_LABELS = {
    "REF_INCONNUE": "Référence absente du référentiel gelé de la campagne",
    "REF_EXCLUE": "Référence dans la liste d'exclusion",
    "REF_INACTIVE": "Article inactif au référentiel",
    "QTE_MANQUANTE": "Quantité absente (le zéro doit être explicite)",
    "QTE_NEGATIVE": "Quantité négative non autorisée",
    "QTE_DECIMALE_PCE": "Quantité décimale sur une unité pièce",
    "UNITE_INCOHERENTE": "Unité différente de l'unité de stock de l'article",
    "DOUBLON_FEUILLE": "Référence saisie plusieurs fois dans la même feuille/section",
    "MOM_SANS_BOM": "Semi-fini MOM_WAITING sans nomenclature gelée",
    "SOURCE_INVALIDE_TYPE_ZONE": "Source de comptage incompatible avec le type de zone",
    "VALEUR_ABERRANTE": "Quantité statistiquement aberrante vs stock livre",
    "PHOTO_REQUISE": "Preuve photo requise au-delà du seuil de valeur",
    "HORS_PERIMETRE": "Article compté hors périmètre de la campagne",
}

BLOCKING = {"REF_INCONNUE", "QTE_MANQUANTE", "QTE_NEGATIVE", "UNITE_INCOHERENTE", "MOM_SANS_BOM"}


@dataclass
class EngineResult:
    lines_checked: int = 0
    lines_with_anomalies: int = 0
    blocking_anomalies: int = 0
    variances_computed: int = 0
    recounts_proposed: int = 0
    anomaly_breakdown: dict[str, int] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Chargement du contexte campagne
# ---------------------------------------------------------------------------
@dataclass
class CampaignContext:
    campaign: Campaign
    articles: dict[str, Article]
    bom: dict[str, list[BomLine]]
    zones: dict[int, Zone]
    snapshot_scope: dict[str, float]      # stock livre B06VRAC/GENERIQUE (journal VRAC)
    snapshot_perimeter: dict[str, float]  # stock livre du périmètre des zones de la campagne
    snapshot_all: dict[str, float]        # stock livre toutes localisations
    cutoff_moves: dict[str, float]        # mouvements admissibles par ref


def load_context(db: Session, campaign_id: int) -> CampaignContext:
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        raise ValueError(f"Campagne {campaign_id} introuvable")
    articles = {
        a.ref: a
        for a in db.scalars(
            select(Article).where(Article.campaign_id == campaign_id, Article.deleted.is_(False))
        )
    }
    bom: dict[str, list[BomLine]] = defaultdict(list)
    for line in db.scalars(
        select(BomLine).where(BomLine.campaign_id == campaign_id, BomLine.deleted.is_(False))
    ):
        bom[line.parent_ref].append(line)
    zones = {
        z.id: z
        for z in db.scalars(
            select(Zone).where(Zone.campaign_id == campaign_id, Zone.deleted.is_(False))
        )
    }
    # périmètre du stock livre = union des (entrepôt, emplacement) des zones ;
    # une zone sans emplacement couvre tout son entrepôt.
    def in_perimeter(wh: str, loc: str) -> bool:
        for z in zones.values():
            if z.warehouse == wh and (not z.location or z.location == loc):
                return True
        return False

    snapshot_scope: dict[str, float] = defaultdict(float)
    snapshot_perimeter: dict[str, float] = defaultdict(float)
    snapshot_all: dict[str, float] = defaultdict(float)
    for s in db.scalars(
        select(StockSnapshot).where(
            StockSnapshot.campaign_id == campaign_id, StockSnapshot.phase == "AVANT"
        )
    ):
        snapshot_all[s.ref] += s.qty
        if in_perimeter(s.warehouse, s.location):
            snapshot_perimeter[s.ref] += s.qty
        if s.warehouse == "B06VRAC" and s.location == "GENERIQUE":
            snapshot_scope[s.ref] += s.qty
    cutoff_moves: dict[str, float] = defaultdict(float)
    for m in db.scalars(
        select(StockMovement).where(
            StockMovement.campaign_id == campaign_id,
            StockMovement.admissible.is_(True),
            StockMovement.before_cutoff.is_(False),
        )
    ):
        cutoff_moves[m.ref] += m.qty
    return CampaignContext(
        campaign=campaign,
        articles=articles,
        bom=dict(bom),
        zones=zones,
        snapshot_scope=dict(snapshot_scope),
        snapshot_perimeter=dict(snapshot_perimeter),
        snapshot_all=dict(snapshot_all),
        cutoff_moves=dict(cutoff_moves),
    )


# ---------------------------------------------------------------------------
# 1. Contrôles en ligne
# ---------------------------------------------------------------------------
def validate_lines(ctx: CampaignContext, lines: list[CountLine], sheets: dict[int, CountSheet]) -> None:
    """Positionne ``line.anomalies`` et ``line.status`` (OK / ANOMALIE / EXCLUE)."""
    seen: dict[tuple, int] = {}
    for line in lines:
        if line.deleted:
            continue
        anomalies: list[str] = []
        ref = (line.ref_raw or "").strip()
        article = ctx.articles.get(ref)
        if article is None:
            # tolérance de casse / espaces : tentative de résolution simple
            candidates = [r for r in ctx.articles if r.lower() == ref.lower()]
            if candidates:
                ref = candidates[0]
                article = ctx.articles[ref]
        line.ref = article.ref if article else None

        if article is None:
            anomalies.append("REF_INCONNUE")
        else:
            if not article.is_active:
                anomalies.append("REF_INACTIVE")
            if article.excluded:
                anomalies.append("REF_EXCLUE")
            if line.unit and article.unit and line.unit.upper() != article.unit.upper():
                anomalies.append("UNITE_INCOHERENTE")
            if line.designation is None:
                line.designation = article.designation

        if line.qty is None and not line.is_zero_explicit:
            anomalies.append("QTE_MANQUANTE")
        elif line.qty is not None:
            if line.qty < 0:
                anomalies.append("QTE_NEGATIVE")
            unit = (line.unit or (article.unit if article else "PCE") or "PCE").upper()
            if unit == "PCE" and abs(line.qty - round(line.qty)) > 1e-9:
                anomalies.append("QTE_DECIMALE_PCE")

        # source vs type de zone
        sheet = sheets.get(line.sheet_id)
        zone = ctx.zones.get(sheet.zone_id) if sheet else None
        if zone is not None:
            if zone.count_type == "VRAC_GENERIQUE" and line.count_source not in (
                "BDL",
                "MOM_WAITING",
                "MOM_OK",
            ):
                anomalies.append("SOURCE_INVALIDE_TYPE_ZONE")
            if zone.count_type == "ETIQUETTE" and line.count_source != "ETIQUETTE":
                anomalies.append("SOURCE_INVALIDE_TYPE_ZONE")
            if zone.count_type == "EXTERNE" and line.count_source != "EXTERNE":
                anomalies.append("SOURCE_INVALIDE_TYPE_ZONE")

        # MOM_WAITING sans BOM => éclatement impossible
        if line.count_source == "MOM_WAITING" and article is not None and not ctx.bom.get(article.ref):
            anomalies.append("MOM_SANS_BOM")

        # doublon dans la même feuille + section + source
        if article is not None and line.qty is not None:
            key = (line.sheet_id, article.ref, line.count_source, (line.section_label or "").strip())
            if key in seen:
                anomalies.append("DOUBLON_FEUILLE")
            else:
                seen[key] = line.id or 0

        # preuve photo au-delà du seuil
        if (
            article is not None
            and line.qty
            and article.price_std * line.qty >= ctx.campaign.seuil_photo_valeur
            and not line.photo_path
            and not line.justification
        ):
            anomalies.append("PHOTO_REQUISE")

        line.anomalies = anomalies or None
        if article is not None and article.excluded:
            line.status = "EXCLUE"
        elif anomalies:
            line.status = "ANOMALIE"
        else:
            line.status = "OK"


# ---------------------------------------------------------------------------
# 2. Normalisation (éclatement BOM) — remplace ECLATEE / MOMOK / BDL
# ---------------------------------------------------------------------------
@dataclass
class Contribution:
    ref: str
    qty: float
    origin: str           # BDL | MOM_OK | ECLATEMENT | ETIQUETTE | EXTERNE
    parent_ref: str | None = None
    line_id: int | None = None


def resolve_double_counts(
    lines: list[CountLine], sheets: dict[int, CountSheet]
) -> list[tuple[CountLine, float]]:
    """Arbitrage des passes de comptage par zone.

    Règle : si une passe 3 (arbitrage) existe dans la zone, elle seule compte ;
    sinon, si les passes 1 et 2 existent toutes deux, chacune pèse 0,5
    (moyenne) ; sinon, les lignes existantes comptent à poids 1.
    Retourne les couples (ligne, poids).
    """
    by_zone_pass: dict[int, set[int]] = defaultdict(set)
    for l in lines:
        if l.deleted or l.status != "OK":
            continue
        s = sheets.get(l.sheet_id)
        if s is not None and not s.deleted:
            by_zone_pass[s.zone_id].add(s.pass_no)

    out: list[tuple[CountLine, float]] = []
    for l in lines:
        if l.deleted or l.status != "OK" or l.qty is None:
            continue
        s = sheets.get(l.sheet_id)
        if s is None or s.deleted:
            continue
        passes = by_zone_pass[s.zone_id]
        if 3 in passes:
            if s.pass_no != 3:
                continue
            weight = 1.0
        elif 1 in passes and 2 in passes:
            if s.pass_no not in (1, 2):
                continue
            weight = 0.5
        else:
            weight = 1.0
        out.append((l, weight))
    return out


def normalize_contributions(
    ctx: CampaignContext, lines: list[CountLine]
) -> list[Contribution]:
    """Transforme les lignes valides en contributions au niveau article final."""
    out: list[Contribution] = []
    for line in lines:
        if line.deleted or line.status not in ("OK",):
            continue
        if line.ref is None or line.qty is None:
            continue
        qty = float(line.qty)
        if qty == 0:
            continue
        src = line.count_source
        if src == "MOM_WAITING":
            for edge in ctx.bom.get(line.ref, []):
                factor = 1.0 + (edge.scrap_pct or 0.0) / 100.0
                out.append(
                    Contribution(
                        ref=edge.child_ref,
                        qty=qty * edge.qty * factor,
                        origin="ECLATEMENT",
                        parent_ref=line.ref,
                        line_id=line.id,
                    )
                )
        else:
            origin = {"BDL": "BDL", "MOM_OK": "MOM_OK", "ETIQUETTE": "ETIQUETTE", "EXTERNE": "EXTERNE"}.get(
                src, "BDL"
            )
            out.append(Contribution(ref=line.ref, qty=qty, origin=origin, line_id=line.id))
    return out


# ---------------------------------------------------------------------------
# 3. Écarts + détection statistique + causes suggérées
# ---------------------------------------------------------------------------
def _suggest_cause(
    delta_qty: float,
    delta_value: float,
    book_qty: float,
    article: Article | None,
    exploded_share: float,
    seuil_valeur: float,
) -> str | None:
    if abs(delta_value) < max(50.0, seuil_valeur * 0.01):
        return "13-ECART_MINEUR"
    if exploded_share > 0.6:
        # l'essentiel de la quantité vient d'un éclatement de nomenclature
        return "11-CONSOMMATION_ERP" if delta_qty < 0 else "8-MAUVAIS_NIVEAU_BOM"
    if article is not None and article.kind == "PRODUIT_FINI":
        return "4-RETOURS_CLIENT" if delta_qty > 0 else "3-ECART_EXPEDITION"
    if book_qty > 0 and delta_qty < 0 and abs(delta_qty) / book_qty > 0.9:
        return "7-REBUTS_NON_DECLARES"
    if book_qty == 0 and delta_qty > 0:
        return "1-ECART_RECEPTION"
    return "12-ERREUR_INVENTAIRE"


def compute_variances(
    db: Session, ctx: CampaignContext, contributions: list[Contribution]
) -> list[Variance]:
    """Écart expliqué = physique normalisé - (snapshot périmètre + mouvements admissibles)."""
    counted: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for c in contributions:
        counted[c.ref][c.origin] += c.qty

    refs = set(counted) | set(ctx.snapshot_perimeter)
    # les articles exclus ne génèrent pas d'écart
    refs = {r for r in refs if not (r in ctx.articles and ctx.articles[r].excluded)}

    # suppression puis reconstruction idempotente
    db.query(Variance).filter(Variance.campaign_id == ctx.campaign.id).delete()

    # statistiques robustes des ratios pour scorer les aberrations
    ratios: list[float] = []
    for ref in refs:
        book = ctx.snapshot_perimeter.get(ref, 0.0) + ctx.cutoff_moves.get(ref, 0.0)
        phys = sum(counted.get(ref, {}).values())
        if book > 0 and phys > 0:
            ratios.append(phys / book)
    median = _median(ratios) if ratios else 1.0
    mad = _median([abs(r - median) for r in ratios]) if ratios else 0.0

    variances: list[Variance] = []
    for ref in sorted(refs):
        article = ctx.articles.get(ref)
        origins = counted.get(ref, {})
        phys = sum(origins.values())
        direct = origins.get("BDL", 0.0) + origins.get("MOM_OK", 0.0) + origins.get("ETIQUETTE", 0.0) + origins.get("EXTERNE", 0.0)
        exploded = origins.get("ECLATEMENT", 0.0)
        book = ctx.snapshot_perimeter.get(ref, 0.0)
        moves = ctx.cutoff_moves.get(ref, 0.0)
        expected = book + moves
        delta = phys - expected
        price = article.price_std if article else 0.0
        delta_value = delta * price
        delta_pct = (delta / expected * 100.0) if expected else None

        score = None
        if expected > 0 and phys > 0 and mad > 1e-9:
            score = abs((phys / expected) - median) / (1.4826 * mad)
        exploded_share = exploded / phys if phys else 0.0
        cause = _suggest_cause(delta, delta_value, expected, article, exploded_share, ctx.campaign.seuil_valeur_abs)

        v = Variance(
            campaign_id=ctx.campaign.id,
            ref=ref,
            designation=article.designation if article else None,
            program=article.program if article else None,
            product=article.product if article else None,
            product_type=article.product_type if article else None,
            unit=article.unit if article else "PCE",
            price_std=price,
            book_qty=book,
            cutoff_moves_qty=moves,
            counted_qty=phys,
            counted_direct_qty=direct,
            counted_exploded_qty=exploded,
            delta_qty=delta,
            delta_value=delta_value,
            delta_pct=delta_pct,
            abs_delta_value=abs(delta_value),
            anomaly_score=score,
            suggested_cause=cause,
            analysis_flag=abs(delta_value) >= ctx.campaign.seuil_valeur_abs,
            computed_at=utcnow(),
        )
        db.add(v)
        variances.append(v)
    return variances


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    n = len(s)
    mid = n // 2
    return s[mid] if n % 2 else (s[mid - 1] + s[mid]) / 2.0


# ---------------------------------------------------------------------------
# 4. Propositions de recomptage
# ---------------------------------------------------------------------------
RECOUNT_REASONS = {
    "ECART_VALEUR": "Écart valorisé au-delà du seuil campagne",
    "ECART_PCT": "Écart quantité au-delà du seuil relatif",
    "DIVERGENCE_DOUBLE_COMPTAGE": "Divergence entre les deux équipes de comptage",
    "REF_CRITIQUE": "Référence critique comptée — recomptage systématique",
    "NON_COMPTE_AVEC_STOCK": "Stock livre positif mais aucun comptage",
    "COMPTE_SANS_STOCK": "Compté physiquement mais aucun stock livre",
}


def propose_recounts(
    db: Session,
    ctx: CampaignContext,
    variances: list[Variance],
    lines: list[CountLine],
    sheets: dict[int, CountSheet],
) -> int:
    # ne pas écraser les décisions humaines : on ne régénère que les tâches auto
    # encore à l'état PROPOSE.
    db.query(RecountTask).filter(
        RecountTask.campaign_id == ctx.campaign.id,
        RecountTask.auto.is_(True),
        RecountTask.status == "PROPOSE",
    ).delete()

    kept: set[tuple] = {
        (t.ref, t.reason_code)
        for t in db.scalars(
            select(RecountTask).where(RecountTask.campaign_id == ctx.campaign.id)
        )
    }

    proposals: list[RecountTask] = []

    def add(ref, reason, detail, priority, book=None, count=None, value_gap=None, zone_id=None):
        if (ref, reason) in kept:
            return
        kept.add((ref, reason))
        proposals.append(
            RecountTask(
                campaign_id=ctx.campaign.id,
                ref=ref,
                zone_id=zone_id,
                reason_code=reason,
                reason_detail=detail,
                priority=priority,
                qty_book=book,
                qty_count=count,
                value_gap=value_gap,
                auto=True,
            )
        )

    for v in variances:
        art = ctx.articles.get(v.ref)
        if abs(v.delta_value) >= ctx.campaign.seuil_valeur_abs:
            add(
                v.ref,
                "ECART_VALEUR",
                f"Écart {v.delta_value:+,.0f} € (seuil {ctx.campaign.seuil_valeur_abs:,.0f} €)",
                1,
                v.book_qty,
                v.counted_qty,
                v.delta_value,
            )
        elif v.delta_pct is not None and abs(v.delta_pct) >= ctx.campaign.seuil_pct and abs(v.delta_value) >= 500:
            add(
                v.ref,
                "ECART_PCT",
                f"Écart {v.delta_pct:+.1f} % (seuil {ctx.campaign.seuil_pct:.0f} %)",
                2,
                v.book_qty,
                v.counted_qty,
                v.delta_value,
            )
        if v.book_qty > 0 and v.counted_qty == 0:
            add(
                v.ref,
                "NON_COMPTE_AVEC_STOCK",
                f"Stock livre {v.book_qty:,.0f} mais aucune ligne de comptage",
                1,
                v.book_qty,
                0.0,
                -v.book_qty * v.price_std,
            )
        if v.book_qty == 0 and v.counted_qty > 0 and abs(v.delta_value) >= 500:
            add(v.ref, "COMPTE_SANS_STOCK", "Compté sans stock livre au périmètre", 2, 0.0, v.counted_qty, v.delta_value)
        if art is not None and art.critical and v.counted_qty > 0:
            add(v.ref, "REF_CRITIQUE", "Référence critique — 3e comptage systématique", 1, v.book_qty, v.counted_qty, v.delta_value)

    # divergence entre passes 1 et 2 par zone/ref
    per_pass: dict[tuple[int, str], dict[int, float]] = defaultdict(lambda: defaultdict(float))
    for line in lines:
        if line.deleted or line.status != "OK" or line.ref is None or line.qty is None:
            continue
        sheet = sheets.get(line.sheet_id)
        if sheet is None or sheet.deleted:
            continue
        per_pass[(sheet.zone_id, line.ref)][sheet.pass_no] += line.qty
    for (zone_id, ref), passes in per_pass.items():
        if 1 in passes and 2 in passes:
            q1, q2 = passes[1], passes[2]
            base = max(abs(q1), abs(q2))
            if base > 0 and abs(q1 - q2) / base * 100.0 > ctx.campaign.seuil_divergence_double:
                add(
                    ref,
                    "DIVERGENCE_DOUBLE_COMPTAGE",
                    f"Comptage 1 = {q1:,.0f} / comptage 2 = {q2:,.0f} (zone {ctx.zones[zone_id].code})",
                    1,
                    None,
                    None,
                    None,
                    zone_id,
                )

    for p in proposals:
        db.add(p)
    return len(proposals)


# ---------------------------------------------------------------------------
# Orchestration : recalcul complet d'une campagne
# ---------------------------------------------------------------------------
def recompute_campaign(db: Session, campaign_id: int) -> EngineResult:
    ctx = load_context(db, campaign_id)
    sheets = {
        s.id: s
        for s in db.scalars(
            select(CountSheet).where(
                CountSheet.campaign_id == campaign_id, CountSheet.deleted.is_(False)
            )
        )
    }
    lines = list(
        db.scalars(
            select(CountLine).where(
                CountLine.campaign_id == campaign_id, CountLine.deleted.is_(False)
            )
        )
    )
    validate_lines(ctx, lines, sheets)
    # arbitrage des doubles comptages AVANT normalisation : sans lui, les
    # passes 1 et 2 s'additionneraient et doubleraient le stock physique.
    contributions: list[Contribution] = []
    for line, weight in resolve_double_counts(lines, sheets):
        for c in normalize_contributions(ctx, [line]):
            c.qty *= weight
            contributions.append(c)
    variances = compute_variances(db, ctx, contributions)
    n_recounts = propose_recounts(db, ctx, variances, lines, sheets)

    result = EngineResult()
    result.lines_checked = len([l for l in lines if not l.deleted])
    breakdown: dict[str, int] = defaultdict(int)
    for line in lines:
        if line.anomalies:
            result.lines_with_anomalies += 1
            for a in line.anomalies:
                breakdown[a] += 1
                if a in BLOCKING:
                    result.blocking_anomalies += 1
    result.anomaly_breakdown = dict(breakdown)
    result.variances_computed = len(variances)
    result.recounts_proposed = n_recounts
    return result
