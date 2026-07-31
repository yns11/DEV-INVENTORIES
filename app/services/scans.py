"""Ingestion des scans de feuilles de comptage VRAC GENERIQUE via LLM vision.

Flux : upload (volume UC) → extraction (endpoint vision) → revue humaine des
lignes proposées (avec score de confiance) → intégration en feuille de comptage
→ recalcul du moteur. Le scan reste référencé comme preuve documentaire.
"""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.models.orm import Campaign, CountLine, CountSheet, ScanDocument, Zone, utcnow
from app.services import engine as engine_svc
from app.services.integrations import LlmClient, ScanStorage, pdf_to_images_b64

ALLOWED_TYPES = {
    "application/pdf": ".pdf",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}


def upload_scan(
    db: Session,
    *,
    campaign: Campaign,
    zone_id: int | None,
    filename: str,
    content: bytes,
    content_type: str,
    actor: str,
) -> ScanDocument:
    if content_type not in ALLOWED_TYPES:
        raise HTTPException(400, f"Type de fichier non pris en charge : {content_type}")
    if len(content) > 30 * 1024 * 1024:
        raise HTTPException(400, "Fichier trop volumineux (30 Mo max)")
    if zone_id is not None:
        zone = db.get(Zone, zone_id)
        if zone is None or zone.campaign_id != campaign.id:
            raise HTTPException(404, "Zone introuvable dans cette campagne")
    storage = ScanStorage()
    path = storage.save(campaign.code, filename, content)
    doc = ScanDocument(
        campaign_id=campaign.id,
        zone_id=zone_id,
        filename=filename,
        storage_path=path,
        content_type=content_type,
        status="CHARGE",
        uploaded_by=actor,
    )
    db.add(doc)
    db.flush()
    audit(db, entity="scan", entity_id=doc.id, action="UPLOAD", actor=actor,
          campaign_id=campaign.id, details={"filename": filename, "path": path})
    return doc


def extract_scan(db: Session, doc: ScanDocument, actor: str) -> ScanDocument:
    """Lance l'extraction LLM et stocke la proposition (statut A_VALIDER)."""
    if doc.status not in ("CHARGE", "ERREUR", "A_VALIDER"):
        raise HTTPException(409, f"Extraction impossible au statut {doc.status}")
    zone = db.get(Zone, doc.zone_id) if doc.zone_id else None
    storage = ScanStorage()
    llm = LlmClient()
    doc.status = "EXTRACTION_EN_COURS"
    db.flush()
    try:
        content = storage.load(doc.storage_path)
        images = pdf_to_images_b64(content, doc.content_type)
        doc.pages = len(images)
        result = llm.extract_count_sheet(images_b64=images, zone_hint=zone.code if zone else None)
        lines = result.get("lines") or []
        if not isinstance(lines, list):
            raise ValueError("Réponse LLM invalide : « lines » absent")
        doc.llm_response = result
        doc.llm_model = llm.settings.vision_endpoint
        doc.status = "A_VALIDER"
        doc.error = None
    except Exception as exc:  # l'erreur est conservée et visible dans l'UI
        doc.status = "ERREUR"
        doc.error = str(exc)[:2000]
    audit(db, entity="scan", entity_id=doc.id, action="EXTRACT", actor=actor,
          campaign_id=doc.campaign_id,
          details={"status": doc.status, "lines": len((doc.llm_response or {}).get("lines", []))})
    return doc


def integrate_scan(
    db: Session,
    doc: ScanDocument,
    *,
    actor: str,
    lines_override: list[dict] | None = None,
    pass_no: int = 1,
) -> CountSheet:
    """Crée la feuille de comptage à partir des lignes validées par l'utilisateur.

    ``lines_override`` : lignes éventuellement corrigées dans l'écran de revue ;
    à défaut, les lignes proposées par le LLM sont utilisées telles quelles.
    """
    if doc.status != "A_VALIDER":
        raise HTTPException(409, "Le scan doit être extrait et en attente de validation")
    if doc.zone_id is None:
        raise HTTPException(409, "Associer le scan à une zone avant intégration")
    payload = lines_override if lines_override is not None else (doc.llm_response or {}).get("lines", [])
    if not payload:
        raise HTTPException(409, "Aucune ligne à intégrer")

    header = (doc.llm_response or {}).get("header") or {}
    sheet = CountSheet(
        campaign_id=doc.campaign_id,
        zone_id=doc.zone_id,
        pass_no=pass_no,
        counter_name=header.get("counter_name"),
        source_kind="SCAN_LLM",
        scan_document_id=doc.id,
        status="SOUMISE",
        created_by=actor,
    )
    db.add(sheet)
    db.flush()
    n = 0
    for i, raw in enumerate(payload, start=1):
        ref = str(raw.get("ref") or "").strip()
        if not ref:
            continue
        qty = raw.get("qty")
        source = str(raw.get("source") or "BDL").upper()
        if source not in ("BDL", "MOM_WAITING", "MOM_OK"):
            source = "BDL"
        db.add(
            CountLine(
                campaign_id=doc.campaign_id,
                sheet_id=sheet.id,
                line_no=i,
                section_label=raw.get("section"),
                ref_raw=ref,
                designation=raw.get("designation"),
                qty=float(qty) if qty is not None else None,
                unit=raw.get("unit"),
                count_source=source,
                llm_confidence=raw.get("confidence"),
                created_by=actor,
            )
        )
        n += 1
    if n == 0:
        raise HTTPException(409, "Aucune ligne valide à intégrer")
    doc.status = "INTEGRE"
    audit(db, entity="scan", entity_id=doc.id, action="INTEGRATE", actor=actor,
          campaign_id=doc.campaign_id, details={"sheet_id": sheet.id, "lines": n})
    engine_svc.recompute_campaign(db, doc.campaign_id)
    return sheet
