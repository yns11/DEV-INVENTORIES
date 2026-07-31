"""Données de référence initiales (idempotent)."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.orm import AppUser, AssignableCause

# Taxonomie standard reprise de l'onglet « Standard assignable causes »
# du BILAN INVENTAIRE, complétée pour l'analyse automatique.
STANDARD_CAUSES = [
    ("1-ECART_RECEPTION", "Écarts réception", "Goods incoming", "Receipts gaps"),
    ("2-RETOURS_FOURNISSEUR", "Écarts retours fournisseurs", "Goods incoming", "Bought-out parts returns"),
    ("3-ECART_EXPEDITION", "Écarts expédition", "Shipping", "Shipping preparation"),
    ("4-RETOURS_CLIENT", "Écarts retours clients", "Shipping", "Finished goods returns"),
    ("5-COMPTAGE_SCAN", "Écarts de comptage — scan", "Counting mistakes", "Scan flaws"),
    ("6-COMPTAGE_HUMAIN", "Écarts de comptage — humain", "Counting mistakes", "Human counting mistakes"),
    ("7-REBUTS_NON_DECLARES", "Rebuts non déclarés", "Production / quality", "Scrap not declared"),
    ("8-MAUVAIS_NIVEAU_BOM", "Encodage au mauvais niveau de nomenclature", "Production / quality", "Appropriate level of BOM"),
    ("9-DEMARRAGE_PROCESS", "Écart démarrage process", "Industrialisation", "New process"),
    ("10-ECART_NOMENCLATURE", "Écart nomenclature", "Industrialisation", "New product"),
    ("11-CONSOMMATION_ERP", "Écart mécanisme de consommation ERP (backflush)", "ERP consumption mechanism", None),
    ("12-ERREUR_INVENTAIRE", "Erreur d'inventaire", None, None),
    ("13-ECART_MINEUR", "Écart nul ou mineur", None, None),
    ("14-INCIDENT_SYSTEME", "Incident système (ex : crash serveur)", None, None),
]


def seed_reference_data(db: Session) -> None:
    existing = set(db.scalars(select(AssignableCause.code)).all())
    for code, label, category, detail in STANDARD_CAUSES:
        if code not in existing:
            db.add(AssignableCause(code=code, label=label, category=category, detail=detail))
    # Un administrateur local par défaut pour le mode développement.
    if db.get(AppUser, "admin@local") is None:
        db.add(AppUser(email="admin@local", display_name="Administrateur local", role="ADMIN"))
