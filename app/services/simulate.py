"""Générateur de données simulées (CRUD complet, démo et tests de charge).

Construit une campagne réaliste calquée sur le dossier « INVENTAIRES 20260613 » :
référentiel articles (mass-/P-), BOM à deux niveaux, zones VRAC GENERIQUE /
étiquettes / externes, snapshot stock avant, mouvements de cut-off, feuilles de
comptage avec erreurs injectées (référence inconnue, doublon, quantité aberrante,
divergence de double comptage, zone non comptée...) pour exercer tous les contrôles.
"""
from __future__ import annotations

import datetime as dt
import random
from collections import defaultdict

from sqlalchemy.orm import Session

from app.core.audit import audit
from app.models.orm import (
    Article,
    BomLine,
    Campaign,
    CountLine,
    CountSheet,
    StockMovement,
    StockSnapshot,
    Zone,
)
from app.services import engine as engine_svc
from app.services.campaigns import create_campaign

PROGRAMS = ["M3 Gen1", "M3 Gen2", "M4 BEV", "M2 BEV", "STLA Small"]
PRODUCTS = ["STATOR", "ROTOR", "INVERTER", "ASSEMBLAGE", "USINAGE"]
ZONE_DEFS = [
    # (code, count_type, double)
    ("STK MALDANER", "VRAC_GENERIQUE", False),
    ("FI ASSY M3.3", "VRAC_GENERIQUE", True),
    ("ROTOR 3.1", "VRAC_GENERIQUE", True),
    ("STATOR M3.1", "VRAC_GENERIQUE", True),
    ("ONDULEUR M2", "VRAC_GENERIQUE", True),
    ("ATP", "VRAC_GENERIQUE", False),
    ("PICKING TRANSALLIANCE", "EXTERNE", False),
    ("B06 ETIQUETTES", "ETIQUETTE", False),
]


def generate_demo_campaign(
    db: Session,
    *,
    actor: str,
    code: str | None = None,
    n_articles: int = 120,
    n_semi_finished: int = 14,
    error_rate: float = 0.08,
    seed: int | None = 42,
    cutoff_date: dt.date | None = None,
) -> Campaign:
    rng = random.Random(seed)
    cutoff = cutoff_date or dt.date.today()
    code = code or f"DEMO-{cutoff.strftime('%Y%m%d')}-{rng.randint(100, 999)}"
    campaign = create_campaign(
        db,
        code=code,
        label=f"Campagne simulée {code}",
        site="TRE",
        cutoff_date=cutoff,
        actor=actor,
        notes="Données simulées — générées par le module de simulation",
        # le contrôle « photo obligatoire » est neutralisé pour la démo (les
        # lignes simulées n'ont pas de preuve photo) ; il reste actif par
        # défaut sur les campagnes réelles.
        seuils={"seuil_photo_valeur": 10**9},
    )

    # --- Référentiel articles -------------------------------------------------
    components: list[Article] = []
    semis: list[Article] = []
    for i in range(n_articles):
        ref = f"P-{90000 + i:08d}"
        art = Article(
            campaign_id=campaign.id,
            ref=ref,
            designation=f"Composant simulé {i:03d}",
            unit=rng.choice(["PCE"] * 8 + ["KG", "m"]),
            price_std=round(rng.uniform(0.2, 450.0), 2),
            program=rng.choice(PROGRAMS),
            product=rng.choice(PRODUCTS),
            product_type="BOP",
            kind="COMPOSANT",
            critical=rng.random() < 0.04,
        )
        db.add(art)
        components.append(art)
    for i in range(n_semi_finished):
        ref = f"mass-{60000 + i:08d}"
        art = Article(
            campaign_id=campaign.id,
            ref=ref,
            designation=f"Semi-fini simulé {i:02d}",
            unit="PCE",
            price_std=round(rng.uniform(150.0, 2500.0), 2),
            program=rng.choice(PROGRAMS),
            product=rng.choice(PRODUCTS),
            product_type="WIP",
            kind="SEMI_FINI",
        )
        db.add(art)
        semis.append(art)
    # deux produits finis + deux articles exclus (emballages)
    for i in range(2):
        db.add(
            Article(
                campaign_id=campaign.id,
                ref=f"mass-{70000 + i:08d}",
                designation=f"MEL produit fini simulé {i}",
                unit="PCE",
                price_std=round(rng.uniform(900.0, 3200.0), 2),
                program=rng.choice(PROGRAMS),
                product="MEL",
                product_type="PF",
                kind="PRODUIT_FINI",
            )
        )
    for i in range(2):
        db.add(
            Article(
                campaign_id=campaign.id,
                ref=f"P-{99900 + i:08d}",
                designation=f"Emballage exclu {i}",
                unit="PCE",
                price_std=1.0,
                product_type="EMBLG",
                excluded=True,
                exclusion_reason="Packaging — hors périmètre valorisation",
            )
        )
    db.flush()

    # --- BOM : chaque semi-fini consomme 4 à 9 composants --------------------
    bom_children: dict[str, list[tuple[str, float]]] = {}
    for sf in semis:
        children = rng.sample(components, k=rng.randint(4, 9))
        bom_children[sf.ref] = []
        for child in children:
            qty = rng.choice([1, 1, 1, 2, 2, 4, 6, 0.23, 4.86])
            db.add(
                BomLine(
                    campaign_id=campaign.id,
                    parent_ref=sf.ref,
                    parent_desc=sf.designation,
                    child_ref=child.ref,
                    qty=float(qty),
                    unit=child.unit,
                )
            )
            bom_children[sf.ref].append((child.ref, float(qty)))

    # --- Zones ---------------------------------------------------------------
    zones: list[Zone] = []
    for zcode, ztype, double in ZONE_DEFS:
        z = Zone(
            campaign_id=campaign.id,
            code=zcode,
            label=zcode.title(),
            warehouse="B06VRAC" if ztype == "VRAC_GENERIQUE" else ("B06" if ztype == "ETIQUETTE" else "EXT"),
            location="GENERIQUE" if ztype == "VRAC_GENERIQUE" else "",
            count_type=ztype,
            double_count_required=double,
            zone_group="Production" if "M3" in zcode or "ROTOR" in zcode or "STATOR" in zcode else "Logistique",
        )
        db.add(z)
        zones.append(z)
    db.flush()

    # --- Plan de comptage : partition DISJOINTE des articles entre zones ------
    # (dans la réalité, un article vit à un endroit ; c'est la somme des zones
    # qui doit retomber sur le stock livre, pas chaque zone individuellement)
    vrac_zone_codes = [z for z, t, _ in ZONE_DEFS if t == "VRAC_GENERIQUE"]
    shuffled_components = components[:]
    rng.shuffle(shuffled_components)
    shuffled_semis = semis[:]
    rng.shuffle(shuffled_semis)
    zone_assignment: dict[str, tuple[list[Article], list[Article]]] = {c: ([], []) for c in vrac_zone_codes}
    # 5 références gardent du stock livre sans jamais être comptées (cas réel)
    never_counted = shuffled_components[:5]
    for i, art in enumerate(shuffled_components[5:]):
        zone_assignment[vrac_zone_codes[i % len(vrac_zone_codes)]][0].append(art)
    for i, sf in enumerate(shuffled_semis):
        zone_assignment[vrac_zone_codes[i % len(vrac_zone_codes)]][1].append(sf)
    # la zone ATP (volontairement non comptée dans la démo) est réduite pour
    # que son impact reste lisible sans écraser les autres analyses
    atp_comps, atp_sfs = zone_assignment["ATP"]
    zone_assignment[vrac_zone_codes[0]][0].extend(atp_comps[6:])
    zone_assignment["ATP"] = (atp_comps[:6], [])
    zone_assignment[vrac_zone_codes[0]][1].extend(atp_sfs)

    # quantités physiques planifiées (la « vérité terrain » de la simulation)
    planned_direct: dict[str, float] = {}
    planned_waiting: dict[str, float] = {}
    planned_ok: dict[str, float] = {}
    for comps, sfs in zone_assignment.values():
        for art in comps:
            planned_direct[art.ref] = float(rng.randint(50, 5000))
        for sf in sfs:
            planned_waiting[sf.ref] = float(rng.randint(5, 60))
            planned_ok[sf.ref] = float(rng.randint(10, 120))

    # quantité physique normalisée attendue par référence
    expected: dict[str, float] = defaultdict(float)
    for ref, q in planned_direct.items():
        expected[ref] += q
    for sf_ref, q in planned_waiting.items():
        for child_ref, bom_qty in bom_children.get(sf_ref, []):
            expected[child_ref] += q * bom_qty
    for sf_ref, q in planned_ok.items():
        expected[sf_ref] += q

    # --- Mouvements de cut-off (choisis avant le snapshot pour rester cohérents)
    cutoff_moves: dict[str, float] = {}
    for art in rng.sample([a for a in components if a.ref in expected], k=max(3, n_articles // 15)):
        m = float(rng.randint(-200, 400))
        cutoff_moves[art.ref] = m
        db.add(
            StockMovement(
                campaign_id=campaign.id,
                ref=art.ref,
                movement_date=cutoff + dt.timedelta(days=rng.choice([0, 1])),
                movement_type="RECEPTION" if m >= 0 else "CONSOMMATION",
                qty=m,
                value=round(m * art.price_std, 2),
                warehouse="B06VRAC",
                location="GENERIQUE",
                before_cutoff=False,
                admissible=True,
                source="SIMULATION",
            )
        )

    # --- Snapshot stock avant : calibré sur le comptage attendu ± écarts injectés
    # écart = compté − (livre + mouvements)  =>  livre = attendu − mouvement − écart_injecté
    true_qty: dict[str, float] = {}   # conservé : base des quantités comptées
    b06_qty: dict[str, float] = {}
    injected_gap_refs: list[str] = []
    for art in components + semis:
        exp = expected.get(art.ref, 0.0)
        if exp > 0:
            gap = exp * rng.uniform(-0.01, 0.01)  # écart résiduel faible
            if rng.random() < 0.08:               # ~8 % d'écarts significatifs
                gap = exp * rng.choice([-1, -1, 1]) * rng.uniform(0.1, 0.5)
                injected_gap_refs.append(art.ref)
            book = max(0.0, round(exp - cutoff_moves.get(art.ref, 0.0) - gap))
        elif art in never_counted:
            book = float(rng.randint(100, 1500))
        else:
            book = 0.0
        true_qty[art.ref] = planned_direct.get(art.ref, 0.0)
        if book > 0:
            db.add(
                StockSnapshot(
                    campaign_id=campaign.id,
                    phase="AVANT",
                    ref=art.ref,
                    designation=art.designation,
                    warehouse="B06VRAC",
                    location="GENERIQUE",
                    qty=book,
                    unit=art.unit,
                    cost_financial=round(book * art.price_std, 2),
                )
            )
        if rng.random() < 0.3:
            # stock en entrepôt B06 (emplacements étiquetés) : couvert par la
            # zone étiquettes, compté par scan.
            b06 = float(rng.randint(1, 800))
            b06_qty[art.ref] = b06
            db.add(
                StockSnapshot(
                    campaign_id=campaign.id,
                    phase="AVANT",
                    ref=art.ref,
                    designation=art.designation,
                    warehouse="B06",
                    location=f"PAL C{rng.randint(1, 30)}",
                    qty=b06,
                    unit=art.unit,
                )
            )

    # --- Passage au statut GELEE puis COMPTAGE_OUVERT -------------------------
    campaign.status = "PREPAREE"
    campaign.status = "GELEE"
    campaign.frozen_at = engine_svc.utcnow()
    campaign.status = "COMPTAGE_OUVERT"

    # --- Feuilles + lignes de comptage avec erreurs injectées -----------------
    vrac_zones = [z for z in zones if z.count_type == "VRAC_GENERIQUE"]
    uncounted_zone = vrac_zones[-1]  # une zone volontairement non comptée
    articles_by_ref = {a.ref: a for a in components + semis}

    for z in vrac_zones[:-1]:
        n_pass = 2 if z.double_count_required else 1
        zone_components, zone_semis = zone_assignment[z.code]
        for pass_no in range(1, n_pass + 1):
            sheet = CountSheet(
                campaign_id=campaign.id,
                zone_id=z.id,
                pass_no=pass_no,
                counter_name=f"Équipe {pass_no} — {z.code}",
                source_kind="SIMULATION",
                status="SOUMISE",
                created_by=actor,
            )
            db.add(sheet)
            db.flush()
            line_no = 0
            for art in zone_components:
                line_no += 1
                qty = planned_direct.get(art.ref, 0.0)
                # bruit de comptage
                noise = rng.uniform(-0.02, 0.02)
                counted = max(0.0, round(qty * (1 + noise)))
                roll = rng.random()
                anomaly_kind = None
                if roll < error_rate:
                    anomaly_kind = rng.choice(
                        ["REF_INCONNUE", "ABERRANTE", "DOUBLON", "DIVERGENCE", "NEGATIVE"]
                    )
                ref_raw = art.ref
                if anomaly_kind == "REF_INCONNUE":
                    ref_raw = f"P-{rng.randint(10000000, 99999999)}"
                elif anomaly_kind == "ABERRANTE":
                    # faute de frappe classique : un chiffre en trop
                    counted = counted * 10 + rng.randint(1, 9)
                elif anomaly_kind == "NEGATIVE":
                    counted = -abs(counted) - 1
                elif anomaly_kind == "DIVERGENCE" and pass_no == 2:
                    counted = round(counted * rng.uniform(1.25, 1.8)) + 5
                db.add(
                    CountLine(
                        campaign_id=campaign.id,
                        sheet_id=sheet.id,
                        line_no=line_no,
                        section_label="Composants en bord de ligne",
                        ref_raw=ref_raw,
                        qty=float(counted),
                        unit=art.unit,
                        count_source="BDL",
                        created_by=actor,
                    )
                )
                if anomaly_kind == "DOUBLON":
                    db.add(
                        CountLine(
                            campaign_id=campaign.id,
                            sheet_id=sheet.id,
                            line_no=line_no + 100,
                            section_label="Composants en bord de ligne",
                            ref_raw=art.ref,
                            qty=float(counted),
                            unit=art.unit,
                            count_source="BDL",
                            created_by=actor,
                        )
                    )
            # semi-finis : MOM_WAITING (à éclater) et MOM_OK
            for sf in zone_semis:
                line_no += 1
                sf_qty = planned_waiting.get(sf.ref, 0.0)
                db.add(
                    CountLine(
                        campaign_id=campaign.id,
                        sheet_id=sheet.id,
                        line_no=line_no,
                        section_label="Statut MOM: Waiting for production",
                        ref_raw=sf.ref,
                        qty=float(sf_qty),
                        unit="PCE",
                        count_source="MOM_WAITING",
                        created_by=actor,
                    )
                )
                line_no += 1
                db.add(
                    CountLine(
                        campaign_id=campaign.id,
                        sheet_id=sheet.id,
                        line_no=line_no,
                        section_label="Statut MOM: OK",
                        ref_raw=sf.ref,
                        qty=planned_ok.get(sf.ref, 0.0),
                        unit="PCE",
                        count_source="MOM_OK",
                        created_by=actor,
                    )
                )
        z.status = "COMPTEE"

    # zone étiquettes (entrepôt B06) : le scan couvre les emplacements
    # étiquetés — comptage ≈ stock livre B06 avec un léger bruit.
    etiq = next(z for z in zones if z.count_type == "ETIQUETTE")
    sheet = CountSheet(
        campaign_id=campaign.id,
        zone_id=etiq.id,
        pass_no=1,
        counter_name="Scan étiquettes",
        source_kind="IMPORT_FICHIER",
        status="SOUMISE",
        created_by=actor,
    )
    db.add(sheet)
    db.flush()
    for i, (ref, qty) in enumerate(sorted(b06_qty.items()), start=1):
        art = articles_by_ref[ref]
        counted = max(0.0, round(qty * (1 + rng.uniform(-0.03, 0.01))))
        db.add(
            CountLine(
                campaign_id=campaign.id,
                sheet_id=sheet.id,
                line_no=i,
                ref_raw=ref,
                qty=counted,
                unit=art.unit,
                count_source="ETIQUETTE",
                created_by=actor,
            )
        )
    etiq.status = "COMPTEE"
    db.flush()

    audit(
        db, entity="campaign", entity_id=campaign.id, action="SIMULATE", actor=actor,
        campaign_id=campaign.id,
        details={"articles": n_articles, "semi_finis": n_semi_finished, "zones": len(zones),
                 "zone_non_comptee": uncounted_zone.code, "taux_erreur": error_rate},
    )

    # recalcul complet du moteur
    engine_svc.recompute_campaign(db, campaign.id)
    return campaign
