#!/usr/bin/env python3
"""Migration du dossier Excel historique vers une campagne de l'application.

Prend un dossier au format « INVENTAIRES 20260613 » :
    STOCK AVANT INVENTAIRE.xlsx
    STOCK APRES INVENTAIRE.xlsx                     (optionnel)
    STOCK VRAC (ENTREPOT B06VRAC - EMPLACEMENT GENERIQUE).xlsx
    BILAN INVENTAIRE.xlsx                            (référentiels 0.Articles/0.Zones)

et le charge via l'API de l'app (fonctionne en local http://localhost:8000
comme sur l'app déployée — dans ce cas, s'authentifier via un navigateur et
utiliser l'URL de l'app).

Usage :
    python tools/import_legacy_excel.py "/chemin/INVENTAIRES 20260613" \
        --api http://localhost:8000 --code INV-2026-Q2 --cutoff 2026-06-13
"""
from __future__ import annotations

import argparse
import io
import json
import mimetypes
import sys
import urllib.request
from pathlib import Path

import openpyxl

# permet d'exécuter le script depuis n'importe où (réutilise les parseurs de l'app)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

VRAC_WORKBOOK_HINT = "STOCK VRAC"
REFERENTIAL_TABS = {"BOM FINALE", "LISTE SF", "LISTE PF", "A EXCLURE"}
NON_ZONE_TABS = REFERENTIAL_TABS | {
    "CORRECTIONS ANNEXES", "Inventaire Consolidé", "DATA", "BDL", "MOMOK",
    "ECLATEE", "BASEARTICLE", "STOCKAVANT", "JOURNAL",
}


def call(api: str, method: str, path: str, *, json_body=None, file: Path | None = None,
         file_bytes: bytes | None = None, file_name: str | None = None, form: dict | None = None):
    url = api.rstrip("/") + path
    if file is not None or file_bytes is not None:
        boundary = "----legacyimport"
        name = file_name or (file.name if file else "fichier.xlsx")
        content = file_bytes if file_bytes is not None else file.read_bytes()
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        body = io.BytesIO()
        for k, v in (form or {}).items():
            body.write(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
        body.write(f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
                   f"Content-Type: {ctype}\r\n\r\n".encode())
        body.write(content)
        body.write(f"\r\n--{boundary}--\r\n".encode())
        req = urllib.request.Request(url, data=body.getvalue(), method=method)
        req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    else:
        data = json.dumps(json_body).encode() if json_body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        if data:
            req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")
        raise SystemExit(f"Erreur API {e.code} sur {method} {path} : {detail}")


def sheet_to_xlsx_bytes(wb, tab: str) -> bytes:
    """Extrait un onglet en classeur autonome (valeurs uniquement)."""
    out = openpyxl.Workbook()
    ws_out = out.active
    for row in wb[tab].iter_rows(values_only=True):
        ws_out.append(list(row))
    buf = io.BytesIO()
    out.save(buf)
    return buf.getvalue()


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", help="Dossier INVENTAIRES AAAAMMJJ")
    p.add_argument("--api", default="http://localhost:8000")
    p.add_argument("--code", required=True, help="Code de la campagne à créer (ex : INV-2026-Q2)")
    p.add_argument("--cutoff", required=True, help="Date de cut-off AAAA-MM-JJ")
    p.add_argument("--site", default="TRE")
    args = p.parse_args()

    folder = Path(args.folder)
    if not folder.is_dir():
        raise SystemExit(f"Dossier introuvable : {folder}")

    stock_avant = next(folder.glob("STOCK AVANT*.xlsx"), None)
    stock_apres = next(folder.glob("STOCK APRES*.xlsx"), None)
    vrac = next((f for f in folder.glob("*.xlsx") if VRAC_WORKBOOK_HINT in f.name.upper()), None)
    if stock_avant is None or vrac is None:
        raise SystemExit("Fichiers requis absents : STOCK AVANT*.xlsx et STOCK VRAC*.xlsx")

    print(f"→ Création de la campagne {args.code}")
    c = call(args.api, "POST", "/api/campaigns", json_body={
        "code": args.code, "label": f"Migration {folder.name}",
        "site": args.site, "cutoff_date": args.cutoff,
    })
    cid = c["id"]

    print("→ Lecture du classeur VRAC (référentiels + zones + comptages)")
    wb = openpyxl.load_workbook(vrac, read_only=True, data_only=True)
    tabs = wb.sheetnames

    if "BOM FINALE" in tabs:
        r = call(args.api, "POST", f"/api/campaigns/{cid}/bom/import",
                 file_bytes=sheet_to_xlsx_bytes(wb, "BOM FINALE"), file_name="bom_finale.xlsx")
        print(f"   BOM FINALE : {r}")

    # les zones = tous les onglets de comptage (hors référentiels/pilotage)
    zone_tabs = [t for t in tabs if t not in NON_ZONE_TABS]
    for t in zone_tabs:
        call(args.api, "POST", f"/api/campaigns/{cid}/zones",
             json_body={"code": t, "count_type": "VRAC_GENERIQUE",
                        "double_count_required": False})
    print(f"   {len(zone_tabs)} zones créées depuis les onglets")

    print("→ Référentiel articles depuis l'export stock avant + listes SF/PF/exclusions")
    # articles minimaux depuis l'export D365 (ref, désignation, unité)
    src = openpyxl.load_workbook(stock_avant, read_only=True, data_only=True).active
    rows = list(src.iter_rows(values_only=True))
    header = [str(h or "") for h in rows[0]]
    seen = {}
    for row in rows[1:]:
        rec = dict(zip(header, row))
        ref = str(rec.get("Numéro d'article") or "").strip()
        if ref and ref not in seen:
            seen[ref] = (rec.get("Nom du produit") or "", rec.get("Unité de stock") or "PCE")
    # + articles présents sur les feuilles de comptage mais absents de l'export
    #   (le dispositif historique n'avait aucun contrôle de référentiel : on les
    #   crée pour rester fidèle, prix 0 — à compléter ensuite dans l'app)
    from app.services.imports import parse_vrac_zone_sheet  # réutilise le parseur officiel

    for t in zone_tabs:
        try:
            parsed = parse_vrac_zone_sheet([list(r) for r in wb[t].iter_rows(values_only=True)])
        except SystemExit:
            continue
        except Exception:
            continue
        for line in parsed["lines"]:
            ref = str(line["ref"]).strip()
            if ref and ref not in seen:
                seen[ref] = (line.get("designation") or "(créé depuis feuille de comptage)", line.get("unit") or "PCE")

    art_wb = openpyxl.Workbook()
    ws = art_wb.active
    ws.append(["Numéro d'article", "Nom du produit", "Unité"])
    for ref, (name, unit) in seen.items():
        ws.append([ref, name, unit])
    buf = io.BytesIO()
    art_wb.save(buf)
    r = call(args.api, "POST", f"/api/campaigns/{cid}/articles/import",
             file_bytes=buf.getvalue(), file_name="articles.xlsx")
    print(f"   Articles : {r}")

    if "A EXCLURE" in tabs:
        r = call(args.api, "POST", f"/api/campaigns/{cid}/articles/exclusions/import",
                 file_bytes=sheet_to_xlsx_bytes(wb, "A EXCLURE"), file_name="a_exclure.xlsx")
        print(f"   Exclusions : {r}")

    print("→ Snapshot stock avant")
    r = call(args.api, "POST", f"/api/campaigns/{cid}/snapshot/AVANT/import", file=stock_avant)
    print(f"   {r}")

    print("→ Gel puis ouverture du comptage")
    call(args.api, "POST", f"/api/campaigns/{cid}/transition", json_body={"status": "PREPAREE"})
    call(args.api, "POST", f"/api/campaigns/{cid}/transition", json_body={"status": "GELEE"})
    call(args.api, "POST", f"/api/campaigns/{cid}/transition", json_body={"status": "COMPTAGE_OUVERT"})

    print("→ Import des comptages du classeur VRAC")
    r = call(args.api, "POST", f"/api/campaigns/{cid}/counts/import-vrac-workbook", file=vrac)
    print(f"   {json.dumps(r, ensure_ascii=False)[:400]}")

    if stock_apres is not None:
        print("→ Snapshot stock après")
        r = call(args.api, "POST", f"/api/campaigns/{cid}/snapshot/APRES/import", file=stock_apres)
        print(f"   {r}")

    print(f"\n✔ Migration terminée — campagne {args.code} (id {cid}).")
    print("  Consulter : Contrôles (anomalies), Écarts, Journal (génération).")


if __name__ == "__main__":
    sys.exit(main())
