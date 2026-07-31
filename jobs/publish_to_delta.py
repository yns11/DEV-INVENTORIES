# Databricks notebook source
# MAGIC %md
# MAGIC # Publication des campagnes vers Delta / Unity Catalog
# MAGIC
# MAGIC Copie les données transactionnelles Lakebase (Postgres) vers des tables
# MAGIC Delta gouvernées par Unity Catalog :
# MAGIC - conservation long terme et audit (une campagne clôturée est immuable) ;
# MAGIC - alimentation des tableaux de bord AI/BI, de Genie et des jobs ML ;
# MAGIC - historique multi-campagnes pour l'analyse des tendances de fiabilité.
# MAGIC
# MAGIC Planification recommandée : quotidienne pendant une campagne, hebdomadaire sinon.
# MAGIC
# MAGIC Paramètres du job (widgets) : `uc_catalog`, `uc_schema`, `lakebase_instance`.

# COMMAND ----------
dbutils.widgets.text("uc_catalog", "inventaire")
dbutils.widgets.text("uc_schema", "campagnes")
dbutils.widgets.text("pg_schema", "inventaire")

UC_CATALOG = dbutils.widgets.get("uc_catalog")
UC_SCHEMA = dbutils.widgets.get("uc_schema")
PG_SCHEMA = dbutils.widgets.get("pg_schema")

# Connexion Lakebase : renseigner les secrets du scope « inventaire »
# (host / user / password de l'instance Lakebase, rôle en lecture seule).
PG_HOST = dbutils.secrets.get("inventaire", "lakebase-host")
PG_USER = dbutils.secrets.get("inventaire", "lakebase-user")
PG_PASSWORD = dbutils.secrets.get("inventaire", "lakebase-password")
PG_DATABASE = "databricks_postgres"

JDBC_URL = f"jdbc:postgresql://{PG_HOST}:5432/{PG_DATABASE}?sslmode=require"
JDBC_PROPS = {"user": PG_USER, "password": PG_PASSWORD, "driver": "org.postgresql.Driver"}

TABLES = [
    "campaigns", "articles", "bom_lines", "zones", "stock_snapshots",
    "count_sheets", "count_lines", "scan_documents", "recount_tasks",
    "journal_runs", "journal_lines", "variances", "stock_movements",
    "assignable_causes", "audit_events", "ai_reports",
]

# COMMAND ----------
spark.sql(f"CREATE SCHEMA IF NOT EXISTS `{UC_CATALOG}`.`{UC_SCHEMA}`")

for table in TABLES:
    df = (
        spark.read.format("jdbc")
        .option("url", JDBC_URL)
        .option("dbtable", f'"{PG_SCHEMA}"."{table}"')
        .options(**JDBC_PROPS)
        .load()
    )
    target = f"`{UC_CATALOG}`.`{UC_SCHEMA}`.{table}"
    df.write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(target)
    print(f"{target}: {df.count()} lignes publiées")

# COMMAND ----------
# Vues d'analyse (recréées idempotemment) — voir aussi sql/uc_setup.sql
spark.sql(f"""
CREATE OR REPLACE VIEW `{UC_CATALOG}`.`{UC_SCHEMA}`.v_ecarts_par_campagne AS
SELECT c.code AS campagne, c.cutoff_date, v.ref, v.designation, v.program,
       v.product, v.book_qty, v.counted_qty, v.delta_qty, v.delta_value,
       COALESCE(v.cause_code, v.suggested_cause) AS cause, v.analysis_flag
FROM `{UC_CATALOG}`.`{UC_SCHEMA}`.variances v
JOIN `{UC_CATALOG}`.`{UC_SCHEMA}`.campaigns c ON c.id = v.campaign_id
""")
spark.sql(f"""
CREATE OR REPLACE VIEW `{UC_CATALOG}`.`{UC_SCHEMA}`.v_fiabilite_campagnes AS
SELECT c.code AS campagne, c.cutoff_date,
       SUM(v.book_qty * v.price_std) AS valeur_stock,
       SUM(v.delta_value) AS ecart_net,
       SUM(ABS(v.delta_value)) AS ecart_absolu,
       1 - SUM(ABS(v.delta_value)) / NULLIF(SUM(v.book_qty * v.price_std), 0) AS fiabilite
FROM `{UC_CATALOG}`.`{UC_SCHEMA}`.variances v
JOIN `{UC_CATALOG}`.`{UC_SCHEMA}`.campaigns c ON c.id = v.campaign_id
GROUP BY c.code, c.cutoff_date
""")
print("Vues publiées")
