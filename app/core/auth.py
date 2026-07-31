"""Identité et rôles.

Sur Databricks Apps, l'identité de l'utilisateur final est transmise par la
plateforme dans les en-têtes ``x-forwarded-email`` / ``x-forwarded-user``
(OAuth géré par la plateforme — aucun jeton personnel dans le code).
En local, un utilisateur administrateur factice est utilisé.
"""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.models.orm import AppUser

ROLES = ["ADMIN", "GESTIONNAIRE", "COMPTEUR", "FINANCE", "LECTURE"]

# Capacités par rôle (contrôle applicatif, en plus des ACL plateforme)
ROLE_CAPABILITIES: dict[str, set[str]] = {
    "ADMIN": {"*"},
    "GESTIONNAIRE": {
        "campaign.write", "referential.write", "count.write", "scan.write",
        "journal.generate", "recount.write", "simulate", "ai.run", "cause.write",
    },
    "COMPTEUR": {"count.write", "scan.write"},
    "FINANCE": {"journal.approve", "cause.write", "ai.run"},
    "LECTURE": set(),
}


@dataclass
class CurrentUser:
    email: str
    display_name: str
    role: str

    def can(self, capability: str) -> bool:
        caps = ROLE_CAPABILITIES.get(self.role, set())
        return "*" in caps or capability in caps


def get_current_user(request: Request, db: Session = Depends(get_db, scope="function")) -> CurrentUser:
    email = request.headers.get("x-forwarded-email") or request.headers.get("x-forwarded-user")
    if not email:
        email = "admin@local"  # mode développement local
    user = db.get(AppUser, email)
    if user is None:
        # Premier accès : rôle lecture par défaut, promu ensuite par un admin.
        user = AppUser(email=email, display_name=email.split("@")[0], role="LECTURE")
        db.add(user)
        db.flush()
    if not user.active:
        raise HTTPException(status_code=403, detail="Compte désactivé")
    return CurrentUser(email=user.email, display_name=user.display_name or user.email, role=user.role)


def require(capability: str):
    """Dépendance FastAPI : exige une capacité applicative."""

    def _dep(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if not user.can(capability):
            raise HTTPException(
                status_code=403,
                detail=f"Rôle {user.role} : action « {capability} » non autorisée",
            )
        return user

    return _dep
