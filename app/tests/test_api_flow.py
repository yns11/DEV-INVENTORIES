"""Test d'intégration : cycle de vie complet d'une campagne via l'API.

Rejoue le processus réel du dossier « INVENTAIRES 20260613 » :
création → référentiels (CRUD + imports aux formats historiques) → gel →
comptage (saisie, import à plat, scan LLM) → contrôles → recomptages →
journal VRAC GENERIQUE → approbation Finance → export → comptabilisation →
clôture → comparaison entre deux campagnes → synthèse IA.
"""
import io

from openpyxl import Workbook


def _xlsx(rows: list[list]) -> bytes:
    wb = Workbook()
    ws = wb.active
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _d365_export(records: list[tuple]) -> bytes:
    header = [
        "Numéro d'article", "Nom du produit", "Nom de recherche", "Site", "Entrepôt",
        "Emplacement", "Stock physique", "Physique réservé", "Physique disponible",
        "Physique disponible sur commande", "Total commandé", "En commande",
        "Commandé réservé", "Disponible pour réservation", "Total disponible",
        "Unité de stock", "Utilise les processus d'entrepôt", "Identification du produit",
        "Montant du coût financier", "Montant du coût physique",
    ]
    rows = [header]
    for ref, name, wh, loc, qty, unit, cost in records:
        rows.append([ref, name, name, "TRE", wh, loc, qty, 0, qty, qty, 0, 0, 0, qty, qty,
                     unit, "Non", ref, cost, 0])
    return _xlsx(rows)


def test_full_campaign_lifecycle(client):
    # ------------------------------------------------------------------ création
    r = client.post("/api/campaigns", json={
        "code": "INV-2026-Q3", "label": "Inventaire T3 2026",
        "cutoff_date": "2026-09-13", "seuil_valeur_abs": 1000, "seuil_pct": 10,
    })
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    assert r.json()["status"] == "BROUILLON"

    # ------------------------------------------------------- référentiel articles
    r = client.post(f"/api/campaigns/{cid}/articles/import", files={
        "file": ("articles.xlsx", _xlsx([
            ["Numéro d'article", "Nom du produit", "Unité", "Prix", "Programme", "Type article"],
            ["P-C1", "Composant 1", "PCE", 10, "M4 BEV", "COMPOSANT"],
            ["P-C2", "Composant 2", "KG", 5, "M4 BEV", "COMPOSANT"],
            ["mass-SF1", "Semi-fini 1", "PCE", 100, "M4 BEV", "SEMI_FINI"],
            ["P-EXCL", "Emballage", "PCE", 1, "", "COMPOSANT"],
        ]), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    })
    assert r.status_code == 200, r.text
    assert r.json() == {"created": 4, "updated": 0}

    # CRUD article : création manuelle + modification + suppression logique
    r = client.post(f"/api/campaigns/{cid}/articles", json={
        "ref": "P-NEW", "designation": "Ajout manuel", "unit": "PCE", "price_std": 2.5,
    })
    assert r.status_code == 201
    art_id = r.json()["id"]
    r = client.patch(f"/api/campaigns/{cid}/articles/{art_id}", json={"price_std": 3.0, "critical": True})
    assert r.status_code == 200 and r.json()["price_std"] == 3.0
    r = client.delete(f"/api/campaigns/{cid}/articles/{art_id}")
    assert r.status_code == 200
    r = client.get(f"/api/campaigns/{cid}/articles", params={"search": "P-NEW"})
    assert r.json()["total"] == 0

    # exclusions (liste A EXCLURE, format une colonne)
    r = client.post(f"/api/campaigns/{cid}/articles/exclusions/import", files={
        "file": ("exclure.xlsx", _xlsx([["Numéro d'article"], ["P-EXCL"]]),
                 "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    })
    assert r.status_code == 200 and r.json()["matched"] == 1

    # ------------------------------------------------------------------ BOM
    r = client.post(f"/api/campaigns/{cid}/bom/import", files={
        "file": ("bom.xlsx", _xlsx([
            ["ref_mere", "desc_mere", "ref_fille", "quantite", "unite"],
            ["mass-SF1", "Semi-fini 1", "P-C1", 2, "PCE"],
            ["mass-SF1", "Semi-fini 1", "P-C2", 0.5, "KG"],
        ]), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    })
    assert r.status_code == 200 and r.json()["created"] == 2

    # ------------------------------------------------------------------ zones
    for code, ztype in [("ROTOR 3.1", "VRAC_GENERIQUE"), ("STATOR M3.1", "VRAC_GENERIQUE"),
                        ("B06 ETIQ", "ETIQUETTE")]:
        r = client.post(f"/api/campaigns/{cid}/zones", json={
            "code": code, "count_type": ztype,
            "double_count_required": code == "ROTOR 3.1",
        })
        assert r.status_code == 201, r.text
    zones = {z["code"]: z for z in client.get(f"/api/campaigns/{cid}/zones").json()}

    # ------------------------------------------------- snapshot stock avant (D365)
    r = client.post(f"/api/campaigns/{cid}/snapshot/AVANT/import", files={
        "file": ("stock_avant.xlsx", _d365_export([
            ("P-C1", "Composant 1", "B06VRAC", "GENERIQUE", 100, "PCE", 1000),
            ("P-C2", "Composant 2", "B06VRAC", "GENERIQUE", 20, "KG", 100),
            ("mass-SF1", "Semi-fini 1", "B06VRAC", "GENERIQUE", 5, "PCE", 500),
            ("P-C1", "Composant 1", "B06", "PAL C12", 999, "PCE", 9990),
        ]), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    })
    assert r.status_code == 200 and r.json()["imported"] == 4

    # ------------------------------------------------------------- cycle de vie
    for status in ("PREPAREE", "GELEE", "COMPTAGE_OUVERT"):
        r = client.post(f"/api/campaigns/{cid}/transition", json={"status": status})
        assert r.status_code == 200, r.text
    # transition interdite
    r = client.post(f"/api/campaigns/{cid}/transition", json={"status": "CLOTUREE"})
    assert r.status_code == 409
    # référentiel gelé
    r = client.post(f"/api/campaigns/{cid}/articles", json={"ref": "P-LATE", "designation": "x"})
    assert r.status_code == 409

    # ----------------------------------------------------- saisie (feuille ROTOR)
    r = client.post(f"/api/campaigns/{cid}/sheets", json={"zone_id": zones["ROTOR 3.1"]["id"], "pass_no": 1})
    assert r.status_code == 201
    sheet1 = r.json()["id"]
    r = client.post(f"/api/campaigns/{cid}/sheets/{sheet1}/lines", json=[
        {"ref_raw": "P-C1", "qty": 90, "count_source": "BDL"},
        {"ref_raw": "mass-SF1", "qty": 4, "count_source": "MOM_WAITING"},
        {"ref_raw": "mass-SF1", "qty": 3, "count_source": "MOM_OK"},
        {"ref_raw": "P-INCONNU", "qty": 7, "count_source": "BDL"},
    ])
    assert r.status_code == 201
    lines = r.json()
    bad = [l for l in lines if l["ref_raw"] == "P-INCONNU"][0]
    assert bad["status"] == "ANOMALIE" and "REF_INCONNUE" in bad["anomalies"]

    # correction de l'anomalie (CRUD ligne) -> recalcul automatique
    r = client.patch(f"/api/campaigns/{cid}/lines/{bad['id']}", json={"ref_raw": "P-C2", "qty": 19.5, "unit": "KG"})
    assert r.status_code == 200 and r.json()["status"] == "OK"

    # double comptage divergent sur ROTOR 3.1
    r = client.post(f"/api/campaigns/{cid}/sheets", json={"zone_id": zones["ROTOR 3.1"]["id"], "pass_no": 2})
    sheet2 = r.json()["id"]
    client.post(f"/api/campaigns/{cid}/sheets/{sheet2}/lines", json=[
        {"ref_raw": "P-C1", "qty": 90, "count_source": "BDL"},
        {"ref_raw": "mass-SF1", "qty": 4, "count_source": "MOM_WAITING"},
        {"ref_raw": "mass-SF1", "qty": 3, "count_source": "MOM_OK"},
        {"ref_raw": "P-C2", "qty": 19.5, "unit": "KG", "count_source": "BDL"},
    ])

    # --------------------------------------------- import à plat (zone étiquettes)
    r = client.post(
        f"/api/campaigns/{cid}/counts/import-flat",
        files={"file": ("etiq.csv", "référence;comptage;source\nP-C1;10;ETIQUETTE\n".encode("utf-8-sig"), "text/csv")},
        data={"zone_id": str(zones["B06 ETIQ"]["id"]), "default_source": "ETIQUETTE"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == 1

    # ------------------------------------------------------ scan LLM (STATOR M3.1)
    r = client.post(
        f"/api/campaigns/{cid}/scans",
        files={"file": ("feuille_stator.pdf", b"%PDF-1.4 simulacre", "application/pdf")},
        data={"zone_id": str(zones["STATOR M3.1"]["id"])},
    )
    assert r.status_code == 201, r.text
    scan = r.json()
    assert scan["status"] == "A_VALIDER"  # extraction simulée en local
    assert scan["extracted_lines"] and scan["extracted_lines"] > 0

    # revue humaine : on remplace les lignes proposées par des lignes corrigées
    r = client.post(f"/api/campaigns/{cid}/scans/{scan['id']}/integrate", json={
        "pass_no": 1,
        "lines": [
            {"ref": "P-C1", "qty": 8, "unit": "PCE", "source": "BDL", "confidence": 0.97,
             "section": "Composants en bord de ligne"},
            {"ref": "mass-SF1", "qty": 1, "unit": "PCE", "source": "MOM_OK", "confidence": 0.9},
        ],
    })
    assert r.status_code == 201, r.text
    r = client.get(f"/api/campaigns/{cid}/scans/{scan['id']}")
    assert r.json()["status"] == "INTEGRE"

    # ------------------------------------------------------------------ contrôles
    r = client.get(f"/api/campaigns/{cid}/anomalies")
    assert r.status_code == 200
    r = client.get(f"/api/campaigns/{cid}/kpis")
    kpis = r.json()
    assert kpis["zones_total"] == 3
    assert kpis["count_lines"] >= 10

    # écarts calculés : P-C1 compté = moyenne passes(90+8+3*2... ) — vérif via API
    variances = {v["ref"]: v for v in client.get(f"/api/campaigns/{cid}/variances").json()}
    # ROTOR : passes 1 et 2 convergentes -> moyenne = mêmes quantités ;
    # + étiquettes 10 + scan 8 ; éclatement SF1 4 x 2 = 8 -> total C1 = 90+8+10+8 = 116
    assert variances["P-C1"]["counted_qty"] == 116
    # écart = 116 - 100 = +16 ; valeur = +160 €
    assert variances["P-C1"]["delta_qty"] == 16
    assert abs(variances["P-C1"]["delta_value"] - 160.0) < 1e-6
    # SF1 : MOM_OK 3 (moyenne des passes) + 1 (scan) = 4 vs livre 5 -> -1
    assert variances["mass-SF1"]["counted_qty"] == 4
    assert variances["mass-SF1"]["delta_qty"] == -1

    # ------------------------------------------------------------------ recomptages
    recounts = client.get(f"/api/campaigns/{cid}/recounts").json()
    assert isinstance(recounts, list)
    if recounts:
        t = recounts[0]
        r = client.patch(f"/api/campaigns/{cid}/recounts/{t['id']}", json={"status": "IGNORE", "resolution_note": "Écart accepté"})
        assert r.status_code == 200

    # ------------------------------------------------------------- journal VRAC
    r = client.post(f"/api/campaigns/{cid}/journal/generate")
    assert r.status_code == 201, r.text
    run = r.json()
    assert run["status"] == "BROUILLON"
    assert run["stats"]["lignes"] >= 3

    # idempotence : même contenu -> même lot
    r2 = client.post(f"/api/campaigns/{cid}/journal/generate")
    assert r2.json()["id"] == run["id"]

    lines = client.get(f"/api/campaigns/{cid}/journal/{run['id']}/lines").json()
    by_ref = {l["ref"]: l for l in lines}
    # le journal VRAC GENERIQUE ne contient pas la zone étiquettes ni l'article exclu
    assert by_ref["P-C1"]["counted_qty"] == 106  # 116 - 10 étiquettes
    assert "P-EXCL" not in by_ref
    # export avant approbation refusé
    r = client.get(f"/api/campaigns/{cid}/journal/{run['id']}/export")
    assert r.status_code == 409

    # approbation Finance -> export CSV -> comptabilisation
    r = client.post(f"/api/campaigns/{cid}/journal/{run['id']}/approve")
    assert r.status_code == 200 and r.json()["status"] == "APPROUVE"
    r = client.get(f"/api/campaigns/{cid}/journal/{run['id']}/export")
    assert r.status_code == 200
    assert "P-C1;TRE;B06VRAC;GENERIQUE;106" in r.text
    r = client.post(f"/api/campaigns/{cid}/journal/{run['id']}/mark-posted", json={"erp_journal_number": "NPEM-999999"})
    assert r.status_code == 200 and r.json()["status"] == "POSTE"

    # ------------------------------------------------- snapshot APRES + clôture
    client.post(f"/api/campaigns/{cid}/snapshot/APRES/import", files={
        "file": ("stock_apres.xlsx", _d365_export([
            ("P-C1", "Composant 1", "B06VRAC", "GENERIQUE", 106, "PCE", 1060),
        ]), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    })
    for status in ("RECONCILIATION", "APPROBATION_FINANCE", "POSTEE_D365", "CLOTUREE"):
        r = client.post(f"/api/campaigns/{cid}/transition", json={"status": status})
        assert r.status_code == 200, r.text
    # campagne clôturée : plus aucune modification de comptage
    r = client.post(f"/api/campaigns/{cid}/sheets", json={"zone_id": zones["ROTOR 3.1"]["id"]})
    assert r.status_code == 409

    # ------------------------------------------------------------------ analyses
    for axis in ("program", "product", "cause"):
        r = client.get(f"/api/campaigns/{cid}/variances/by/{axis}")
        assert r.status_code == 200
    assert client.get(f"/api/campaigns/{cid}/abc").status_code == 200
    assert client.get(f"/api/campaigns/{cid}/segments").status_code == 200
    audit_events = client.get(f"/api/campaigns/{cid}/audit").json()
    assert any(e["action"] == "TRANSITION" for e in audit_events)
    assert any(e["action"] == "POSTED" for e in audit_events)

    # ------------------------------------------------ duplication vers T4 + compare
    r = client.post(f"/api/campaigns/{cid}/duplicate", json={
        "code": "INV-2026-Q4", "label": "Inventaire T4 2026", "cutoff_date": "2026-12-13",
    })
    assert r.status_code == 201, r.text
    cid2 = r.json()["id"]
    assert r.json()["duplicated"]["articles"] == 4  # P-NEW supprimé non copié
    assert r.json()["duplicated"]["bom"] == 2
    assert r.json()["duplicated"]["zones"] == 3
    # modification du référentiel dupliqué (indépendant de la source)
    arts = client.get(f"/api/campaigns/{cid2}/articles", params={"search": "P-C1"}).json()["items"]
    r = client.patch(f"/api/campaigns/{cid2}/articles/{arts[0]['id']}", json={"price_std": 12.0})
    assert r.status_code == 200
    src = client.get(f"/api/campaigns/{cid}/articles", params={"search": "P-C1"}).json()["items"]
    assert src[0]["price_std"] == 10.0  # la source n'a pas bougé

    # snapshot T4 puis comparaison inter-inventaires
    client.post(f"/api/campaigns/{cid2}/snapshot/AVANT/import", files={
        "file": ("stock_avant_q4.xlsx", _d365_export([
            ("P-C1", "Composant 1", "B06VRAC", "GENERIQUE", 150, "PCE", 1500),
            ("P-C2", "Composant 2", "B06VRAC", "GENERIQUE", 15, "KG", 75),
        ]), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    })
    r = client.get("/api/compare", params={"campaign_a": cid, "campaign_b": cid2})
    assert r.status_code == 200, r.text
    comp = r.json()
    line_c1 = [l for l in comp["lines"] if l["ref"] == "P-C1"][0]
    # stock A = 100 + 999 (toutes zones) = 1099 ; stock B = 150
    assert line_c1["stock_a"] == 1099 and line_c1["stock_b"] == 150

    # ------------------------------------------------------------------ IA (mock)
    r = client.post(f"/api/campaigns/{cid}/ai-reports", json={"kind": "SYNTHESE"})
    assert r.status_code == 201 and "Synthèse" in r.json()["title"]
    r = client.post("/api/ai-reports/compare", json={"campaign_a": cid, "campaign_b": cid2})
    assert r.status_code == 201


def test_simulation_and_engine_on_generated_data(client):
    r = client.post("/api/simulate", json={"n_articles": 60, "n_semi_finished": 6, "error_rate": 0.1, "seed": 7})
    assert r.status_code == 201, r.text
    cid = r.json()["campaign_id"]

    kpis = client.get(f"/api/campaigns/{cid}/kpis").json()
    assert kpis["count_lines"] > 50
    assert kpis["zones_total"] == 8
    # les erreurs injectées sont détectées
    anomalies = client.get(f"/api/campaigns/{cid}/anomalies").json()
    assert anomalies["total"] > 0
    codes = {i["code"] for i in anomalies["items"]}
    # au moins un des types d'erreurs injectées est détecté (le tirage des
    # types est aléatoire, contrôlé par le seed)
    assert codes & {"REF_INCONNUE", "DOUBLON_FEUILLE", "QTE_NEGATIVE"}
    # des recomptages sont proposés, avec des motifs connus du moteur
    recounts = client.get(f"/api/campaigns/{cid}/recounts").json()
    assert len(recounts) > 0
    reasons = {t["reason_code"] for t in recounts}
    assert reasons <= {
        "ECART_VALEUR", "ECART_PCT", "DIVERGENCE_DOUBLE_COMPTAGE",
        "REF_CRITIQUE", "NON_COMPTE_AVEC_STOCK", "COMPTE_SANS_STOCK",
    }
    # le journal se génère après correction des bloquantes -> ici on vérifie le refus
    r = client.post(f"/api/campaigns/{cid}/journal/generate")
    assert r.status_code in (201, 409)  # 409 si des bloquantes subsistent (attendu avec erreurs simulées)
    if r.status_code == 409:
        assert "bloquante" in r.json()["detail"]


def test_roles_and_permissions(client):
    # l'utilisateur local par défaut est admin ; création d'un profil lecture
    r = client.post("/api/users", json={"email": "lecteur@usine.fr", "role": "LECTURE"})
    assert r.status_code == 201
    # simulation de l'en-tête plateforme x-forwarded-email
    headers = {"x-forwarded-email": "lecteur@usine.fr"}
    r = client.get("/api/whoami", headers=headers)
    assert r.json()["role"] == "LECTURE"
    r = client.post("/api/campaigns", headers=headers, json={
        "code": "X-1", "label": "interdit", "cutoff_date": "2026-01-01",
    })
    assert r.status_code == 403
    # promotion en gestionnaire
    client.post("/api/users", json={"email": "lecteur@usine.fr", "role": "GESTIONNAIRE"})
    r = client.post("/api/campaigns", headers=headers, json={
        "code": "X-1", "label": "autorisé maintenant", "cutoff_date": "2026-01-01",
    })
    assert r.status_code == 201
