"""Tests unitaires du moteur : contrôles, éclatement BOM, écarts, recomptages.

Les chiffres attendus sont calculés à la main pour verrouiller la logique
métier (mêmes règles que les requêtes Power Query historiques, fiabilisées).
"""
import datetime as dt

from app.core.db import session_scope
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
)
from app.services import engine


def _build_campaign(db) -> Campaign:
    c = Campaign(
        code="TEST-ENGINE",
        label="Test moteur",
        cutoff_date=dt.date(2026, 6, 13),
        status="COMPTAGE_OUVERT",
        seuil_valeur_abs=1000.0,
        seuil_pct=10.0,
        seuil_divergence_double=5.0,
    )
    db.add(c)
    db.flush()
    # Articles : un semi-fini (BOM), deux composants, un exclu, un critique
    db.add_all(
        [
            Article(campaign_id=c.id, ref="mass-SF1", designation="Semi-fini 1",
                    unit="PCE", price_std=100.0, kind="SEMI_FINI"),
            Article(campaign_id=c.id, ref="P-C1", designation="Composant 1",
                    unit="PCE", price_std=10.0),
            Article(campaign_id=c.id, ref="P-C2", designation="Composant 2",
                    unit="KG", price_std=5.0),
            Article(campaign_id=c.id, ref="P-EXCL", designation="Emballage",
                    unit="PCE", price_std=1.0, excluded=True),
            Article(campaign_id=c.id, ref="P-CRIT", designation="Critique",
                    unit="PCE", price_std=200.0, critical=True),
        ]
    )
    # BOM : 1 SF1 = 2 x C1 + 0.5 x C2
    db.add_all(
        [
            BomLine(campaign_id=c.id, parent_ref="mass-SF1", child_ref="P-C1", qty=2.0),
            BomLine(campaign_id=c.id, parent_ref="mass-SF1", child_ref="P-C2", qty=0.5, unit="KG"),
        ]
    )
    z = Zone(campaign_id=c.id, code="ZONE A", count_type="VRAC_GENERIQUE")
    db.add(z)
    db.flush()
    # Stock livre B06VRAC/GENERIQUE : C1=100, C2=20, SF1=5, CRIT=10 ; autre entrepôt ignoré
    db.add_all(
        [
            StockSnapshot(campaign_id=c.id, ref="P-C1", warehouse="B06VRAC", location="GENERIQUE", qty=100),
            StockSnapshot(campaign_id=c.id, ref="P-C2", warehouse="B06VRAC", location="GENERIQUE", qty=20),
            StockSnapshot(campaign_id=c.id, ref="mass-SF1", warehouse="B06VRAC", location="GENERIQUE", qty=5),
            StockSnapshot(campaign_id=c.id, ref="P-CRIT", warehouse="B06VRAC", location="GENERIQUE", qty=10),
            StockSnapshot(campaign_id=c.id, ref="P-C1", warehouse="B06", location="PAL C1", qty=999),
        ]
    )
    # Mouvement admissible après cut-off : +10 sur C1
    db.add(
        StockMovement(
            campaign_id=c.id, ref="P-C1", movement_date=dt.date(2026, 6, 14),
            movement_type="RECEPTION", qty=10, before_cutoff=False, admissible=True,
        )
    )
    return c


def test_bom_explosion_and_variances():
    with session_scope() as db:
        c = _build_campaign(db)
        z = db.query(Zone).filter_by(campaign_id=c.id).one()
        s = CountSheet(campaign_id=c.id, zone_id=z.id, pass_no=1)
        db.add(s)
        db.flush()
        db.add_all(
            [
                # BDL direct : C1 = 90
                CountLine(campaign_id=c.id, sheet_id=s.id, line_no=1,
                          ref_raw="P-C1", qty=90, count_source="BDL"),
                # MOM_WAITING : 4 SF1 -> éclatement : C1 += 8, C2 += 2
                CountLine(campaign_id=c.id, sheet_id=s.id, line_no=2,
                          ref_raw="mass-SF1", qty=4, count_source="MOM_WAITING"),
                # MOM_OK : 3 SF1 restent au niveau semi-fini
                CountLine(campaign_id=c.id, sheet_id=s.id, line_no=3,
                          ref_raw="mass-SF1", qty=3, count_source="MOM_OK"),
                # C2 : 19,5 KG comptés
                CountLine(campaign_id=c.id, sheet_id=s.id, line_no=4,
                          ref_raw="P-C2", qty=19.5, unit="KG", count_source="BDL"),
                # exclu : ne doit produire ni écart ni anomalie bloquante
                CountLine(campaign_id=c.id, sheet_id=s.id, line_no=5,
                          ref_raw="P-EXCL", qty=50, count_source="BDL"),
            ]
        )
        db.flush()
        result = engine.recompute_campaign(db, c.id)
        assert result.lines_checked == 5
        assert result.blocking_anomalies == 0

        variances = {v.ref: v for v in db.query(Variance).filter_by(campaign_id=c.id)}
        # C1 : compté 90 + 8 (éclatement) = 98 ; attendu 100 + 10 = 110 ; écart -12
        assert variances["P-C1"].counted_qty == 98
        assert variances["P-C1"].counted_exploded_qty == 8
        assert variances["P-C1"].delta_qty == -12
        assert variances["P-C1"].delta_value == -120.0
        # C2 : 19,5 + 2 = 21,5 vs 20 -> +1,5
        assert abs(variances["P-C2"].counted_qty - 21.5) < 1e-9
        assert abs(variances["P-C2"].delta_qty - 1.5) < 1e-9
        # SF1 : MOM_OK 3 vs livre 5 -> -2 (le MOM_WAITING est éclaté, pas compté en SF)
        assert variances["mass-SF1"].counted_qty == 3
        assert variances["mass-SF1"].delta_qty == -2
        # exclu absent des écarts
        assert "P-EXCL" not in variances
        # CRIT non compté : stock livre 10 -> variance présente
        assert variances["P-CRIT"].counted_qty == 0
        assert variances["P-CRIT"].delta_qty == -10


def test_line_validation_rules():
    with session_scope() as db:
        c = _build_campaign(db)
        z = db.query(Zone).filter_by(campaign_id=c.id).one()
        s = CountSheet(campaign_id=c.id, zone_id=z.id, pass_no=1)
        db.add(s)
        db.flush()
        db.add_all(
            [
                CountLine(campaign_id=c.id, sheet_id=s.id, line_no=1,
                          ref_raw="P-INCONNU", qty=5, count_source="BDL"),
                CountLine(campaign_id=c.id, sheet_id=s.id, line_no=2,
                          ref_raw="P-C1", qty=-3, count_source="BDL"),
                CountLine(campaign_id=c.id, sheet_id=s.id, line_no=3,
                          ref_raw="P-C1", qty=2.5, count_source="BDL"),
                CountLine(campaign_id=c.id, sheet_id=s.id, line_no=4,
                          ref_raw="P-C1", qty=None, count_source="BDL"),
                CountLine(campaign_id=c.id, sheet_id=s.id, line_no=5,
                          ref_raw="P-C2", qty=4, unit="PCE", count_source="BDL"),
                # doublon de la ligne 3 (même feuille/section/source)
                CountLine(campaign_id=c.id, sheet_id=s.id, line_no=6,
                          ref_raw="P-C1", qty=7, count_source="BDL"),
                # MOM_WAITING sans BOM (C1 n'a pas de nomenclature)
                CountLine(campaign_id=c.id, sheet_id=s.id, line_no=7,
                          ref_raw="P-C1", qty=2, count_source="MOM_WAITING"),
            ]
        )
        db.flush()
        engine.recompute_campaign(db, c.id)
        lines = {l.line_no: l for l in db.query(CountLine).filter_by(campaign_id=c.id)}
        assert "REF_INCONNUE" in lines[1].anomalies
        assert "QTE_NEGATIVE" in lines[2].anomalies
        assert "QTE_DECIMALE_PCE" in lines[3].anomalies
        assert "QTE_MANQUANTE" in lines[4].anomalies
        assert "UNITE_INCOHERENTE" in lines[5].anomalies
        assert "DOUBLON_FEUILLE" in lines[6].anomalies
        assert "MOM_SANS_BOM" in lines[7].anomalies


def test_zero_explicit_is_valid():
    with session_scope() as db:
        c = _build_campaign(db)
        z = db.query(Zone).filter_by(campaign_id=c.id).one()
        s = CountSheet(campaign_id=c.id, zone_id=z.id, pass_no=1)
        db.add(s)
        db.flush()
        db.add(
            CountLine(campaign_id=c.id, sheet_id=s.id, line_no=1, ref_raw="P-C1",
                      qty=0, is_zero_explicit=True, count_source="BDL")
        )
        db.flush()
        engine.recompute_campaign(db, c.id)
        line = db.query(CountLine).filter_by(campaign_id=c.id).one()
        assert line.status == "OK"
        assert not line.anomalies


def test_recount_proposals():
    with session_scope() as db:
        c = _build_campaign(db)
        z = db.query(Zone).filter_by(campaign_id=c.id).one()
        s1 = CountSheet(campaign_id=c.id, zone_id=z.id, pass_no=1)
        s2 = CountSheet(campaign_id=c.id, zone_id=z.id, pass_no=2)
        db.add_all([s1, s2])
        db.flush()
        db.add_all(
            [
                # écart massif sur C1 : compté 500 vs livre 110 -> +390 x 10 € = +3900 > seuil 1000
                CountLine(campaign_id=c.id, sheet_id=s1.id, line_no=1,
                          ref_raw="P-C1", qty=500, count_source="BDL"),
                # divergence double comptage : passe 2 = 300 (>5 % de divergence)
                CountLine(campaign_id=c.id, sheet_id=s2.id, line_no=1,
                          ref_raw="P-C1", qty=300, count_source="BDL"),
                # référence critique comptée -> recomptage systématique
                CountLine(campaign_id=c.id, sheet_id=s1.id, line_no=2,
                          ref_raw="P-CRIT", qty=10, count_source="BDL"),
                CountLine(campaign_id=c.id, sheet_id=s2.id, line_no=2,
                          ref_raw="P-CRIT", qty=10, count_source="BDL"),
            ]
        )
        db.flush()
        engine.recompute_campaign(db, c.id)
        tasks = db.query(RecountTask).filter_by(campaign_id=c.id).all()
        reasons = {(t.ref, t.reason_code) for t in tasks}
        assert ("P-C1", "ECART_VALEUR") in reasons
        assert ("P-C1", "DIVERGENCE_DOUBLE_COMPTAGE") in reasons
        assert ("P-CRIT", "REF_CRITIQUE") in reasons
        # C2 et SF1 non comptés avec stock livre -> proposés
        assert ("P-C2", "NON_COMPTE_AVEC_STOCK") in reasons
        assert ("mass-SF1", "NON_COMPTE_AVEC_STOCK") in reasons


def test_recompute_is_idempotent():
    with session_scope() as db:
        c = _build_campaign(db)
        z = db.query(Zone).filter_by(campaign_id=c.id).one()
        s = CountSheet(campaign_id=c.id, zone_id=z.id, pass_no=1)
        db.add(s)
        db.flush()
        db.add(CountLine(campaign_id=c.id, sheet_id=s.id, line_no=1,
                         ref_raw="P-C1", qty=90, count_source="BDL"))
        db.flush()
        r1 = engine.recompute_campaign(db, c.id)
        n_var_1 = db.query(Variance).filter_by(campaign_id=c.id).count()
        n_rec_1 = db.query(RecountTask).filter_by(campaign_id=c.id).count()
        r2 = engine.recompute_campaign(db, c.id)
        n_var_2 = db.query(Variance).filter_by(campaign_id=c.id).count()
        n_rec_2 = db.query(RecountTask).filter_by(campaign_id=c.id).count()
        assert n_var_1 == n_var_2
        assert n_rec_1 == n_rec_2
        assert r1.variances_computed == r2.variances_computed
