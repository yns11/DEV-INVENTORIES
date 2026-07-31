"""Imports de fichiers (remplace la ressaisie et les copier-coller Excel).

Formats pris en charge :
- export D365 « stock disponible » (colonnes françaises de l'export standard,
  identiques aux fichiers STOCK AVANT / APRES INVENTAIRE) → snapshots ;
- journaux de comptage à plat CSV/XLSX : feuille, référence, désignation,
  comptage, source (format de l'onglet DATA historique) → lignes de comptage ;
- feuilles de zone du classeur VRAC historique (sections + lignes) ;
- référentiels articles / BOM / zones / exclusions.

Chaque import est traçé (audit) et déclenche le recalcul du moteur.
"""
from __future__ import annotations

import csv
import io
import unicodedata

from fastapi import HTTPException
from openpyxl import load_workbook


def _norm(s: object) -> str:
    txt = str(s or "").strip().lower()
    txt = unicodedata.normalize("NFD", txt)
    return "".join(c for c in txt if unicodedata.category(c) != "Mn")


def _to_float(v: object) -> float | None:
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    txt = str(v).strip().replace(" ", "").replace(" ", "").replace(",", ".")
    if not txt:
        return None
    try:
        return float(txt)
    except ValueError:
        return None


def read_tabular(filename: str, content: bytes) -> list[list[object]]:
    """Lit un CSV ou un XLSX en matrice de valeurs."""
    name = filename.lower()
    if name.endswith((".xlsx", ".xlsm")):
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        ws = wb.active
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        wb.close()
        return rows
    if name.endswith((".csv", ".txt")):
        text = content.decode("utf-8-sig", errors="replace")
        sample = text[:4096]
        delimiter = ";" if sample.count(";") >= sample.count(",") else ","
        return [row for row in csv.reader(io.StringIO(text), delimiter=delimiter)]
    raise HTTPException(400, f"Format non pris en charge : {filename} (attendu .xlsx ou .csv)")


def read_workbook_sheets(filename: str, content: bytes) -> dict[str, list[list[object]]]:
    if not filename.lower().endswith((".xlsx", ".xlsm")):
        raise HTTPException(400, "Un classeur .xlsx est attendu")
    wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    out = {ws.title: [list(r) for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets}
    wb.close()
    return out


# ---------------------------------------------------------------------------
# 1. Export D365 stock disponible → snapshot
# ---------------------------------------------------------------------------
D365_COLUMNS = {
    "numero d'article": "ref",
    "nom du produit": "designation",
    "site": "site",
    "entrepot": "warehouse",
    "emplacement": "location",
    "stock physique": "qty",
    "unite de stock": "unit",
    "montant du cout financier": "cost_financial",
    "montant du cout physique": "cost_physical",
}


def parse_d365_onhand(rows: list[list[object]]) -> list[dict]:
    if not rows:
        raise HTTPException(400, "Fichier vide")
    header = [_norm(c) for c in rows[0]]
    col_idx: dict[str, int] = {}
    for i, h in enumerate(header):
        for prefix, field in D365_COLUMNS.items():
            # les exports D365 tronquent parfois les libellés → préfixe
            if field not in col_idx and (h == prefix or (h and prefix.startswith(h) and len(h) >= 10) or h.startswith(prefix)):
                col_idx[field] = i
    missing = {"ref", "warehouse", "location", "qty"} - set(col_idx)
    if missing:
        raise HTTPException(
            400,
            "Colonnes introuvables dans l'export D365 : " + ", ".join(sorted(missing)),
        )
    out: list[dict] = []
    for row in rows[1:]:
        if row is None or all(v in (None, "") for v in row):
            continue
        ref = str(row[col_idx["ref"]] or "").strip()
        if not ref:
            continue
        qty = _to_float(row[col_idx["qty"]]) or 0.0
        rec = {
            "ref": ref,
            "designation": str(row[col_idx["designation"]] or "").strip() if "designation" in col_idx else None,
            "site": str(row[col_idx["site"]] or "").strip() if "site" in col_idx else "TRE",
            "warehouse": str(row[col_idx["warehouse"]] or "").strip(),
            "location": str(row[col_idx["location"]] or "").strip(),
            "qty": qty,
            "unit": str(row[col_idx["unit"]] or "PCE").strip() if "unit" in col_idx else "PCE",
            "cost_financial": _to_float(row[col_idx["cost_financial"]]) or 0.0 if "cost_financial" in col_idx else 0.0,
            "cost_physical": _to_float(row[col_idx["cost_physical"]]) or 0.0 if "cost_physical" in col_idx else 0.0,
        }
        out.append(rec)
    if not out:
        raise HTTPException(400, "Aucune ligne exploitable dans le fichier")
    return out


# ---------------------------------------------------------------------------
# 2. Journal de comptage à plat (feuille, référence, désignation, comptage, source)
# ---------------------------------------------------------------------------
FLAT_ALIASES = {
    "feuille": "zone",
    "zone": "zone",
    "reference": "ref",
    "ref": "ref",
    "designation": "designation",
    "comptage": "qty",
    "quantite": "qty",
    "qty": "qty",
    "source": "source",
    "unite": "unit",
    "unite de comptage": "unit",
    "section": "section",
}
VALID_SOURCES = {"BDL", "MOM_WAITING", "MOM_OK", "ETIQUETTE", "EXTERNE"}


def parse_flat_count_file(rows: list[list[object]], default_source: str = "BDL") -> list[dict]:
    if not rows:
        raise HTTPException(400, "Fichier vide")
    header = [_norm(c) for c in rows[0]]
    col_idx: dict[str, int] = {}
    for i, h in enumerate(header):
        field = FLAT_ALIASES.get(h)
        if field and field not in col_idx:
            col_idx[field] = i
    if "ref" not in col_idx or "qty" not in col_idx:
        raise HTTPException(
            400,
            "Colonnes minimales requises : « référence » et « comptage » "
            f"(en-têtes trouvés : {', '.join(str(c) for c in rows[0] if c)})",
        )
    out: list[dict] = []
    for n, row in enumerate(rows[1:], start=2):
        if row is None or all(v in (None, "") for v in row):
            continue
        ref = str(row[col_idx["ref"]] or "").strip()
        if not ref:
            continue
        source = default_source
        if "source" in col_idx and row[col_idx["source"]]:
            source = str(row[col_idx["source"]]).strip().upper().replace(" ", "_")
        if source not in VALID_SOURCES:
            source = default_source
        out.append(
            {
                "line_no": n,
                "zone": str(row[col_idx["zone"]] or "").strip() if "zone" in col_idx else None,
                "ref": ref,
                "designation": str(row[col_idx["designation"]] or "").strip() or None
                if "designation" in col_idx
                else None,
                "qty": _to_float(row[col_idx["qty"]]),
                "unit": str(row[col_idx["unit"]] or "").strip() or None if "unit" in col_idx else None,
                "section": str(row[col_idx["section"]] or "").strip() or None if "section" in col_idx else None,
                "source": source,
            }
        )
    if not out:
        raise HTTPException(400, "Aucune ligne de comptage exploitable")
    return out


# ---------------------------------------------------------------------------
# 3. Feuille de zone du classeur VRAC historique (sections + lignes)
# ---------------------------------------------------------------------------
def parse_vrac_zone_sheet(rows: list[list[object]]) -> dict:
    """Interprète une feuille type « ROTOR 3.1 » du classeur historique.

    Structure : en-tête libre (nom, date, heures), puis une ligne de titres
    « Référence / Désignation / Comptage / Unité de comptage », puis des
    sections (« Stock physique … », « Composants en bord de ligne »,
    « Statut MOM: Waiting… », « Statut MOM: OK… ») contenant les lignes.
    """
    header_row = None
    for i, row in enumerate(rows[:30]):
        cells = [_norm(c) for c in (row or [])]
        if "reference" in cells and any(c.startswith("comptage") for c in cells):
            header_row = i
            break
    if header_row is None:
        raise HTTPException(400, "Feuille non reconnue : ligne d'en-tête « Référence / Comptage » absente")
    cells = [_norm(c) for c in rows[header_row]]
    idx_ref = cells.index("reference")
    idx_qty = next(i for i, c in enumerate(cells) if c.startswith("comptage"))
    idx_desig = cells.index("designation") if "designation" in cells else None
    idx_unit = next((i for i, c in enumerate(cells) if c.startswith("unite")), None)

    lines: list[dict] = []
    section = None
    for n, row in enumerate(rows[header_row + 1 :], start=header_row + 2):
        if row is None or all(v in (None, "") for v in row):
            continue
        first = str(row[idx_ref] or "").strip()
        others_empty = all(
            (row[i] in (None, "")) for i in (idx_qty,) if i < len(row)
        )
        looks_like_ref = first.lower().startswith(("mass-", "p-")) or (
            first and first[0].isdigit() and len(first) <= 12
        )
        if first and not looks_like_ref and others_empty:
            section = first
            continue
        if not looks_like_ref:
            continue
        s = _norm(section)
        if "waiting" in s or "attente" in s:
            source = "MOM_WAITING"
        elif "mom" in s and ("ok" in s or "confirme" in s):
            source = "MOM_OK"
        else:
            source = "BDL"
        lines.append(
            {
                "line_no": n,
                "ref": first,
                "designation": str(row[idx_desig] or "").strip() or None if idx_desig is not None else None,
                "qty": _to_float(row[idx_qty]) if idx_qty < len(row) else None,
                "unit": str(row[idx_unit] or "").strip() or None if idx_unit is not None and idx_unit < len(row) else None,
                "section": section,
                "source": source,
            }
        )
    return {"lines": lines}


# ---------------------------------------------------------------------------
# 4. Référentiels
# ---------------------------------------------------------------------------
ARTICLE_ALIASES = {
    "numero d'article": "ref", "ref": "ref", "reference": "ref",
    "nom du produit": "designation", "designation": "designation",
    "unite": "unit", "unite de stock": "unit",
    "prix": "price_std", "prix std": "price_std", "price": "price_std",
    "groupe d'articles": "item_group",
    "etat du cycle de vie": "lifecycle_status",
    "type produit": "product_type", "type": "product_type",
    "programme": "program", "program": "program",
    "produit": "product", "sous-produit": "sub_product",
    "type article": "kind", "kind": "kind", "critique": "critical",
}

BOM_ALIASES = {
    "ref_mere": "parent_ref", "reference mere": "parent_ref",
    "desc_mere": "parent_desc",
    "ref_fille": "child_ref", "reference fille": "child_ref",
    "quantite": "qty", "qty": "qty",
    "unite": "unit", "unit": "unit",
    "rebut %": "scrap_pct", "scrap_pct": "scrap_pct",
}

ZONE_ALIASES = {
    "code": "code", "feuille": "code", "zone": "code",
    "libelle": "label", "label": "label",
    "site": "site", "entrepot": "warehouse", "emplacement": "location",
    "groupe": "zone_group", "zone erp": "zone_group",
    "type inventaire": "count_type", "type": "count_type",
    "equipe": "owner_team",
    "double comptage": "double_count_required",
}


def parse_referential(rows: list[list[object]], aliases: dict[str, str], required: set[str]) -> list[dict]:
    if not rows:
        raise HTTPException(400, "Fichier vide")
    header = [_norm(c) for c in rows[0]]
    col_idx: dict[str, int] = {}
    for i, h in enumerate(header):
        field = aliases.get(h)
        if field and field not in col_idx:
            col_idx[field] = i
    missing = required - set(col_idx)
    if missing:
        raise HTTPException(400, "Colonnes requises manquantes : " + ", ".join(sorted(missing)))
    out = []
    for row in rows[1:]:
        if row is None or all(v in (None, "") for v in row):
            continue
        rec: dict = {}
        for field, i in col_idx.items():
            if i < len(row):
                rec[field] = row[i]
        if any(str(rec.get(f) or "").strip() == "" for f in required):
            continue
        out.append(rec)
    if not out:
        raise HTTPException(400, "Aucune ligne exploitable")
    return out
