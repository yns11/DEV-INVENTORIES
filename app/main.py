"""Point d'entrée de la Databricks App « Inventaires industriels »."""
from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.core.db import init_db
from app.routers import admin, campaigns, counts, insights, journal, referentials, scans


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="Inventaires industriels — Trémery",
    description=(
        "Application de pilotage des campagnes d'inventaire : comptages, contrôles, "
        "journal VRAC GENERIQUE, écarts, recomptages, analyses et synthèses IA. "
        "Remplace le dispositif Excel/papier historique."
    ),
    version="1.0.0",
    lifespan=lifespan,
)


for r in (campaigns, referentials, counts, scans, journal, insights, admin):
    app.include_router(r.router)


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@app.exception_handler(ValueError)
def value_error_handler(_: Request, exc: ValueError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


# ---------------------------------------------------------------------------
# Frontend (SPA React compilée dans app/static)
# ---------------------------------------------------------------------------
STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
if os.path.isdir(os.path.join(STATIC_DIR, "assets")):
    app.mount("/assets", StaticFiles(directory=os.path.join(STATIC_DIR, "assets")), name="assets")


@app.get("/{full_path:path}", include_in_schema=False)
def spa(full_path: str):
    """Toutes les routes non-API servent la SPA (routage côté client)."""
    candidate = os.path.join(STATIC_DIR, full_path)
    if full_path and not full_path.startswith("api/") and os.path.isfile(candidate):
        return FileResponse(candidate)
    index = os.path.join(STATIC_DIR, "index.html")
    if os.path.isfile(index):
        return FileResponse(index)
    return JSONResponse(
        {"detail": "Frontend non compilé — exécuter `npm run build` dans frontend/ (voir README)"},
        status_code=503,
    )
