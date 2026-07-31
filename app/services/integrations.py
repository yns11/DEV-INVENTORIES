"""Intégrations plateforme Databricks.

Trois clients, chacun avec une implémentation « workspace » (production) et
une implémentation locale/simulée pour le développement et les tests :

- ``LlmClient``     : endpoints de service de modèles (extraction vision des
                      scans, synthèses et recommandations IA) ;
- ``ErpClient``     : entrepôt SQL / Unity Catalog (tables ERP D365 :
                      stock disponible, mouvements de stock) ;
- ``ScanStorage``   : volume Unity Catalog pour les preuves documentaires.

Aucun secret dans le code : l'authentification passe par l'identité du
service principal de l'app (variables injectées par la plateforme).
"""
from __future__ import annotations

import base64
import json
import os
import re
from typing import Any

from app.core.config import get_settings


# ---------------------------------------------------------------------------
# LLM / model serving
# ---------------------------------------------------------------------------
class LlmClient:
    """Client des endpoints de service de modèles (API compatible OpenAI)."""

    def __init__(self) -> None:
        self.settings = get_settings()

    # -- API publique -------------------------------------------------------
    def chat(self, messages: list[dict], *, max_tokens: int = 4000, temperature: float = 0.1) -> str:
        if self.settings.is_databricks:
            return self._chat_databricks(messages, max_tokens=max_tokens, temperature=temperature)
        return self._chat_mock(messages)

    def extract_count_sheet(self, *, images_b64: list[str], zone_hint: str | None) -> dict:
        """Extrait les lignes de comptage d'un scan de feuille papier.

        Retourne un dict :
        ``{"header": {...}, "lines": [{ref, designation, qty, unit, section, source, confidence}]}``
        """
        prompt = EXTRACTION_PROMPT.format(zone=zone_hint or "inconnue")
        if self.settings.is_databricks:
            content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
            for img in images_b64[:20]:
                content.append(
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{img}"}}
                )
            raw = self._chat_databricks(
                [{"role": "user", "content": content}], max_tokens=8000, temperature=0.0,
                endpoint=self.settings.vision_endpoint,
            )
            return _parse_json_block(raw)
        return self._extract_mock(zone_hint)

    # -- implémentation workspace ------------------------------------------
    def _chat_databricks(
        self, messages: list[dict], *, max_tokens: int, temperature: float, endpoint: str | None = None
    ) -> str:
        from databricks.sdk import WorkspaceClient  # import paresseux

        w = WorkspaceClient()
        client = w.serving_endpoints.get_open_ai_client()
        response = client.chat.completions.create(
            model=endpoint or self.settings.llm_endpoint,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
        )
        return response.choices[0].message.content or ""

    # -- implémentations locales (démo / tests) -----------------------------
    def _chat_mock(self, messages: list[dict]) -> str:
        last = messages[-1]["content"] if messages else ""
        if isinstance(last, list):
            last = " ".join(str(p.get("text", "")) for p in last if isinstance(p, dict))
        return (
            "⚠️ Mode local sans workspace : réponse simulée.\n\n"
            "## Synthèse\n"
            "Ceci est une synthèse générée par le client LLM simulé. En production, "
            "cette section est produite par l'endpoint de service de modèles Databricks "
            f"« {self.settings.llm_endpoint} » à partir des données réelles de la campagne.\n\n"
            f"_Contexte transmis ({min(len(str(last)), 400)} premiers caractères)_ :\n\n"
            f"```\n{str(last)[:400]}\n```"
        )

    def _extract_mock(self, zone_hint: str | None) -> dict:
        # Jeu de lignes plausible calqué sur les feuilles réelles (référence
        # mass-/P-, sections BDL / MOM) pour démontrer le flux de bout en bout.
        return {
            "header": {
                "zone": zone_hint or "ROTOR M3.1",
                "counter_name": "Compteur simulé",
                "date": None,
                "start_time": None,
                "end_time": None,
            },
            "lines": [
                {"ref": "P-00005773", "designation": "ARBRE ROTOR M3", "qty": 128, "unit": "PCE",
                 "section": "Composants en bord de ligne", "source": "BDL", "confidence": 0.98},
                {"ref": "P-00005790", "designation": "ANNEAU D'ARRÊT", "qty": 460, "unit": "PCE",
                 "section": "Composants en bord de ligne", "source": "BDL", "confidence": 0.93},
                {"ref": "mass-00046123", "designation": "ROTOR M3GEN2 C0", "qty": 12, "unit": "PCE",
                 "section": "Statut MOM: Waiting", "source": "MOM_WAITING", "confidence": 0.88},
                {"ref": "mass-00046610", "designation": "ROTOR M4 SANS TIRANTS", "qty": 7, "unit": "PCE",
                 "section": "Statut MOM: OK", "source": "MOM_OK", "confidence": 0.91},
            ],
        }


EXTRACTION_PROMPT = """Tu es un système d'extraction de données pour des inventaires industriels.
Les images sont les pages scannées d'une feuille de comptage papier de la zone « {zone} »
(entrepôt VRAC, emplacement GENERIQUE). La feuille contient :
- un en-tête (nom du compteur, signature, date, heure de début et de fin) ;
- des sections titrées (ex. « Stock physique … », « Composants en bord de ligne »,
  « Statut MOM: Waiting for … », « Statut MOM: OK ») ;
- des lignes : Référence (format mass-XXXXXXXX ou P-XXXXXXXX), Désignation,
  Comptage (manuscrit), Unité de comptage.

Règles :
1. Retourne UNIQUEMENT un objet JSON valide, sans texte autour.
2. Structure : {{"header": {{"zone": str|null, "counter_name": str|null, "date": str|null,
   "start_time": str|null, "end_time": str|null}},
   "lines": [{{"ref": str, "designation": str|null, "qty": number|null, "unit": str|null,
   "section": str|null, "source": "BDL"|"MOM_WAITING"|"MOM_OK", "confidence": number}}]}}.
3. ``source`` : "MOM_WAITING" si la section mentionne « Waiting », "MOM_OK" si elle mentionne
   « MOM: OK », sinon "BDL".
4. ``qty`` : nombre manuscrit dans la colonne Comptage ; null si la case est vide ou illisible.
5. ``confidence`` entre 0 et 1 — abaisse-la si l'écriture manuscrite est ambiguë.
6. N'invente JAMAIS une référence : si elle est illisible, mets ce que tu lis et confidence < 0.5.
"""


def _parse_json_block(raw: str) -> dict:
    """Le modèle peut entourer le JSON de ``` — extraction robuste."""
    raw = raw.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw, re.DOTALL)
    if m:
        raw = m.group(1)
    start, end = raw.find("{"), raw.rfind("}")
    if start >= 0 and end > start:
        raw = raw[start : end + 1]
    return json.loads(raw)


# ---------------------------------------------------------------------------
# ERP / entrepôt SQL
# ---------------------------------------------------------------------------
class ErpClient:
    """Lecture des tables ERP (D365) exposées dans Unity Catalog."""

    def __init__(self) -> None:
        self.settings = get_settings()

    def _query(self, sql_text: str, params: dict | None = None) -> list[dict]:
        from databricks import sql as dbsql  # import paresseux
        from databricks.sdk.core import Config

        cfg = Config()
        with dbsql.connect(
            server_hostname=cfg.host,
            http_path=f"/sql/1.0/warehouses/{self.settings.warehouse_id}",
            credentials_provider=lambda: cfg.authenticate,
        ) as conn:
            with conn.cursor() as cur:
                cur.execute(sql_text, params or {})
                cols = [c[0] for c in cur.description]
                return [dict(zip(cols, row)) for row in cur.fetchall()]

    def fetch_onhand(self, site: str) -> list[dict]:
        """Photo du stock disponible (équivalent de l'export « STOCK AVANT »)."""
        if not self.settings.is_databricks:
            return []
        s = self.settings
        return self._query(
            f"""
            SELECT item_number AS ref, product_name AS designation, site, warehouse,
                   location, physical_qty AS qty, stock_unit AS unit,
                   financial_cost_amount AS cost_financial,
                   physical_cost_amount AS cost_physical
            FROM {s.erp_catalog}.{s.erp_schema}.inventory_onhand
            WHERE site = %(site)s
            """,
            {"site": site},
        )

    def fetch_movements(self, site: str, date_from: str, date_to: str) -> list[dict]:
        """Mouvements de stock entre deux dates (réceptions, consos, ventes…)."""
        if not self.settings.is_databricks:
            return []
        s = self.settings
        return self._query(
            f"""
            SELECT item_number AS ref, physical_date AS movement_date,
                   reference_category AS movement_type, quantity AS qty,
                   cost_amount AS value, warehouse, location, voucher AS reference_doc
            FROM {s.erp_catalog}.{s.erp_schema}.inventory_transactions
            WHERE site = %(site)s
              AND physical_date >= %(date_from)s AND physical_date < %(date_to)s
            """,
            {"site": site, "date_from": date_from, "date_to": date_to},
        )


# ---------------------------------------------------------------------------
# Stockage des scans (volume UC en production, disque local sinon)
# ---------------------------------------------------------------------------
class ScanStorage:
    def __init__(self) -> None:
        self.settings = get_settings()

    def save(self, campaign_code: str, filename: str, content: bytes) -> str:
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", filename)
        rel = f"{campaign_code}/{safe}"
        if self.settings.is_databricks:
            from databricks.sdk import WorkspaceClient

            w = WorkspaceClient()
            path = f"{self.settings.scans_volume}/{rel}"
            w.files.upload(path, content, overwrite=True)
            return path
        local_dir = os.path.join(self.settings.local_data_dir, "scans", campaign_code)
        os.makedirs(local_dir, exist_ok=True)
        path = os.path.join(local_dir, safe)
        with open(path, "wb") as f:
            f.write(content)
        return path

    def load(self, path: str) -> bytes:
        if self.settings.is_databricks and path.startswith("/Volumes/"):
            from databricks.sdk import WorkspaceClient

            w = WorkspaceClient()
            resp = w.files.download(path)
            return resp.contents.read()
        with open(path, "rb") as f:
            return f.read()


def pdf_to_images_b64(content: bytes, content_type: str) -> list[str]:
    """Convertit le document en images base64 pour le modèle vision.

    Les images (jpg/png) passent telles quelles. Les PDF sont convertis si
    ``pypdfium2`` est disponible (présent dans requirements.txt) ; à défaut,
    le PDF est transmis page à page en tant qu'image unique non convertie.
    """
    if content_type in ("image/jpeg", "image/png", "image/webp"):
        return [base64.b64encode(content).decode()]
    try:
        import io

        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(content)
        images: list[str] = []
        for i in range(min(len(pdf), 20)):
            page = pdf[i]
            bitmap = page.render(scale=2.0)
            pil = bitmap.to_pil()
            buf = io.BytesIO()
            pil.convert("RGB").save(buf, format="JPEG", quality=85)
            images.append(base64.b64encode(buf.getvalue()).decode())
        return images
    except Exception:
        # Dernier recours : livrer le PDF brut encodé (les endpoints Claude
        # de Databricks acceptent les documents PDF en entrée).
        return [base64.b64encode(content).decode()]
