"""Configuration centrale de l'application.

Toutes les ressources Databricks sont injectées via app.yaml (valueFrom) :
jamais d'identifiant ni de secret en dur dans le code.
En local (développement / tests), l'application bascule automatiquement sur
SQLite + services simulés, sans aucune dépendance à un workspace.
"""
from __future__ import annotations

import os
from functools import lru_cache

from pydantic import BaseModel, Field


def _env(name: str, default: str | None = None):
    return lambda: os.getenv(name, default)


class Settings(BaseModel):
    # --- Base transactionnelle (Lakebase Postgres en production) ---
    pg_host: str | None = Field(default_factory=_env("PGHOST"))
    pg_database: str = Field(default_factory=_env("PGDATABASE", "databricks_postgres"))
    pg_user: str | None = Field(default_factory=_env("PGUSER"))
    pg_password: str | None = Field(default_factory=_env("PGPASSWORD"))
    pg_port: int = Field(default_factory=lambda: int(os.getenv("PGPORT", "5432")))
    pg_schema: str = Field(default_factory=_env("APP_PG_SCHEMA", "inventaire"))

    # --- Entrepôt SQL (analytique / tables ERP dans Unity Catalog) ---
    warehouse_id: str | None = Field(default_factory=_env("DATABRICKS_WAREHOUSE_ID"))
    erp_catalog: str = Field(default_factory=_env("ERP_CATALOG", "erp"))
    erp_schema: str = Field(default_factory=_env("ERP_SCHEMA", "dynamics365"))
    uc_catalog: str = Field(default_factory=_env("UC_CATALOG", "inventaire"))
    uc_schema: str = Field(default_factory=_env("UC_SCHEMA", "campagnes"))

    # --- Endpoints de service de modèles ---
    llm_endpoint: str = Field(default_factory=_env("LLM_ENDPOINT_NAME", "databricks-claude-sonnet-4-5"))
    vision_endpoint: str = Field(
        default_factory=lambda: os.getenv(
            "VISION_ENDPOINT_NAME", os.getenv("LLM_ENDPOINT_NAME", "databricks-claude-sonnet-4-5")
        )
    )

    # --- Volume UC pour les preuves documentaires (scans) ---
    scans_volume: str = Field(
        default_factory=_env("SCANS_VOLUME_PATH", "/Volumes/inventaire/campagnes/scans")
    )

    # --- Divers ---
    app_env: str = Field(default_factory=_env("APP_ENV", "local"))  # local | databricks
    local_data_dir: str = Field(
        default_factory=lambda: os.getenv(
            "APP_LOCAL_DATA_DIR",
            os.path.join(os.path.dirname(__file__), "..", "..", ".localdata"),
        )
    )
    default_locale: str = "fr"

    @property
    def is_databricks(self) -> bool:
        return bool(self.pg_host) or self.app_env == "databricks"

    @property
    def database_url(self) -> str:
        if self.pg_host:
            return (
                f"postgresql+psycopg2://{self.pg_user}:{self.pg_password}"
                f"@{self.pg_host}:{self.pg_port}/{self.pg_database}?sslmode=require"
            )
        os.makedirs(self.local_data_dir, exist_ok=True)
        return f"sqlite:///{os.path.join(self.local_data_dir, 'inventaire.db')}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
