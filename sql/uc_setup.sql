-- ---------------------------------------------------------------------------
-- Mise en place Unity Catalog pour la solution Inventaires industriels
-- À exécuter une fois par un administrateur (SQL warehouse).
-- ---------------------------------------------------------------------------

-- 1. Catalogue et schémas
CREATE CATALOG IF NOT EXISTS inventaire
  COMMENT 'Inventaires physiques industriels — campagnes, preuves, analyses';

CREATE SCHEMA IF NOT EXISTS inventaire.campagnes
  COMMENT 'Publication Delta des campagnes (source : Lakebase via job publish_to_delta)';

-- 2. Volume des preuves documentaires (scans des feuilles de comptage)
CREATE VOLUME IF NOT EXISTS inventaire.campagnes.scans
  COMMENT 'Scans PDF/images des feuilles de comptage papier — preuve documentaire';

-- 3. Droits applicatifs
--    <APP_SP> = service principal de la Databricks App (visible dans l’onglet
--    Authorization de l’app) ; adapter les groupes métier.
-- GRANT USE CATALOG ON CATALOG inventaire TO `<APP_SP>`;
-- GRANT USE SCHEMA, SELECT ON SCHEMA inventaire.campagnes TO `<APP_SP>`;
-- GRANT READ VOLUME, WRITE VOLUME ON VOLUME inventaire.campagnes.scans TO `<APP_SP>`;
-- GRANT SELECT ON SCHEMA erp.dynamics365 TO `<APP_SP>`;      -- tables ERP répliquées
-- GRANT USE SCHEMA, SELECT ON SCHEMA inventaire.campagnes TO `grp-supply-chain`;

-- 4. Tables ERP attendues (répliquées depuis Dynamics 365 F&O, par exemple via
--    Lakeflow Connect / Azure Synapse Link). Adapter les noms dans app.yaml
--    (ERP_CATALOG / ERP_SCHEMA) si votre réplication diffère.
--
--    erp.dynamics365.inventory_onhand :
--      item_number STRING, product_name STRING, site STRING, warehouse STRING,
--      location STRING, physical_qty DOUBLE, stock_unit STRING,
--      financial_cost_amount DOUBLE, physical_cost_amount DOUBLE
--
--    erp.dynamics365.inventory_transactions :
--      item_number STRING, physical_date DATE, reference_category STRING,
--      quantity DOUBLE, cost_amount DOUBLE, site STRING, warehouse STRING,
--      location STRING, voucher STRING

-- 5. Exemple de vue de rapprochement inter-inventaires côté SQL (facultatif :
--    l'app fait ce calcul elle-même ; utile pour AI/BI et Genie)
CREATE OR REPLACE VIEW inventaire.campagnes.v_mouvements_periode AS
SELECT item_number AS ref,
       physical_date,
       reference_category AS type_mouvement,
       SUM(quantity)     AS qte,
       SUM(cost_amount)  AS valeur
FROM erp.dynamics365.inventory_transactions
GROUP BY item_number, physical_date, reference_category;
