# Inventaires industriels — Databricks App

Application de pilotage de bout en bout des campagnes d'inventaire physique du
site de Trémery. Elle remplace le dispositif historique (feuilles papier,
classeur Excel de 54 onglets, Power Query, ressaisies manuelles, PowerPoint)
par un processus **robuste, fiable et analytique**, conforme au document de
cadrage « Solution Databricks Apps inventaires industriels ».

## Ce que fait l'application

**Le jour de l'inventaire**
- saisie rapide des comptages par zone (passes 1, 2 et arbitrage), imports de
  journaux de comptage (étiquettes, VRAC, stocks externes) ;
- lecture des **scans de feuilles papier** des zones VRAC GENERIQUE par un
  endpoint LLM vision, avec revue humaine ligne à ligne avant intégration ;
- **contrôles en ligne recalculés à chaque action** : référence inconnue,
  doublon, quantité manquante/négative/décimale, unité incohérente, semi-fini
  sans nomenclature, valeur aberrante (score statistique robuste) ;
- comparaison continue stock livre ↔ comptage en cours (écart expliqué =
  physique normalisé − (snapshot + mouvements de cut-off admissibles)) ;
- **propositions de recomptage** automatiques : seuil valorisé, seuil relatif,
  divergence entre équipes, référence critique, stock livre non compté ;
- génération du **journal VRAC GENERIQUE** (BDL + MOM OK + éclatement BOM des
  MOM Waiting − exclusions), lot **idempotent**, approbation Finance, export
  CSV D365, traçage du numéro de journal comptabilisé.

**Après l'inventaire**
- écarts multi-axes (programme, produit, cause, ABC, segments de causes
  racines), assignation des 14 causes standard, commentaires ;
- **comparaison entre deux inventaires** avec rapprochement des mouvements ERP
  de la période (tables Dynamics 365 du catalogue Databricks) ;
- **synthèses et recommandations IA** (remplacent le PPT « Executive
  Summary »), analyse IA des variations inter-inventaires ;
- ajustements via **campagne d'ajustement liée** (une campagne clôturée n'est
  jamais réouverte) ;
- publication Delta / Unity Catalog pour AI/BI, Genie et ML (jobs fournis).

**En continu**
- tout est **regroupé par campagne** ; les référentiels (articles, BOM, zones,
  exclusions, prix) sont **versionnés par campagne** et **duplicables** d'une
  campagne à l'autre (CRUD complet avant gel) ;
- générateur de **données simulées** réalistes (démo, formation, tests) ;
- cycle de vie contrôlé : BROUILLON → PRÉPARÉE → GELÉE → COMPTAGE OUVERT →
  RECOMPTAGE → RÉCONCILIATION → APPROBATION FINANCE → POSTÉE D365 → CLÔTURÉE,
  chaque transition auditée ;
- rôles applicatifs : ADMIN, GESTIONNAIRE, COMPTEUR, FINANCE, LECTURE
  (identité fournie par la plateforme via `x-forwarded-email`).

## Architecture

| Couche | Techno | Rôle |
|---|---|---|
| Frontend | React + Vite (SPA, `frontend/`, build dans `app/static/`) | 13 écrans : campagnes, comptages, scans, contrôles, recomptages, journal, écarts, analyses, référentiels, IA, audit, comparaison, admin |
| Backend | FastAPI (`app/`) | API REST, moteur de réconciliation, contrôles, journal, simulation |
| Écritures | **Lakebase** (Postgres managé) — SQLite en local | Données transactionnelles multi-utilisateurs |
| Analytique | **Entrepôt SQL / Delta / Unity Catalog** | Tables ERP D365, publication campagnes, vues, ML |
| IA | **Model serving** (endpoint Claude par défaut) | Extraction vision des scans, synthèses, recommandations |
| Preuves | **Volume UC** | Scans PDF/images des feuilles de comptage |
| Orchestration | **Lakeflow Jobs** (`jobs/`, bundle DAB) | Publication Delta, ML causes racines |

Détails : [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Démarrage local (5 minutes, sans workspace)

```bash
cd app && pip install -r requirements.txt && cd ..
python3 -m uvicorn app.main:app --port 8000
# http://localhost:8000 → « Générer une campagne simulée » pour une démo complète
```

En local : SQLite remplace Lakebase, le LLM et l'ERP sont simulés — tous les
flux (scans compris) se testent de bout en bout. Tests : `python3 -m pytest app/tests/`.

Frontend (uniquement si vous modifiez `frontend/`) :

```bash
cd frontend && npm ci && npm run build   # émet dans app/static/
```

## Déploiement sur Databricks

1. **Unity Catalog** : exécuter `sql/uc_setup.sql` (catalogue `inventaire`,
   schéma `campagnes`, volume `scans`, droits).
2. **Lakebase** : créer (ou réutiliser) une instance
   (`databricks postgres create-project`, voir skill/docs Lakebase).
3. **Frontend** : `cd frontend && npm ci && npm run build` (déjà compilé dans
   `app/static/` dans cette livraison).
4. **Bundle** :
   ```bash
   databricks bundle validate -t dev --profile <PROFILE>
   databricks bundle deploy   -t dev --profile <PROFILE>
   ```
5. **Ressources de l'app** (UI Databricks Apps → Configure → + Add resource),
   clés attendues par `app/app.yaml` :
   - `sql-warehouse` (Can use) → entrepôt SQL,
   - `serving-endpoint` (Can query) → endpoint LLM (ex :
     `databricks-claude-sonnet-4-5`),
   - `database` (Can connect and create) → instance Lakebase.
6. **Variables d'environnement** (dans `app/app.yaml`) : `ERP_CATALOG` /
   `ERP_SCHEMA` (tables D365 répliquées), `SCANS_VOLUME_PATH`.
7. **Droits UC du service principal de l'app** : voir `sql/uc_setup.sql` §3.
8. Démarrer l'app, ouvrir l'URL, vérifier `/api/health`.

## Migration du dossier Excel historique

```bash
python3 tools/import_legacy_excel.py "/chemin/INVENTAIRES 20260613" \
    --api <URL de l'app> --code INV-2026-Q2 --cutoff 2026-06-13
```

Le script crée la campagne, importe BOM FINALE (en signalant les doublons),
zones (41 onglets), articles, exclusions, snapshots avant/après et les 649
lignes de comptage réelles, puis déclenche le moteur.

**Validation effectuée sur le dossier réel « INVENTAIRES 20260613 »** :
- la chaîne de normalisation reproduit exactement les sorties Power Query
  historiques — BDL : 235/235 références, **0 divergence** ; les seules
  différences (±1 à ±2 pièces sur 25 références) proviennent de défauts du
  fichier source que l'app met en évidence ;
- découvertes sur les données réelles : **79 arêtes de BOM dupliquées**
  (blocs collés en double), **2 semi-finis MOM OK silencieusement perdus**
  par le INNER JOIN historique (dont 1 842 pièces de `mass-00050164`,
  référence apparaissant à −1,16 M€ au TOP ECARTS), **24 semi-finis
  MOM Waiting sans nomenclature** (quantités perdues par l'ancien
  éclatement), **27 incohérences d'unité** ;
- là où l'ancien processus avalait ces pertes en silence, l'app **bloque la
  génération du journal** tant que les anomalies bloquantes ne sont pas
  corrigées, avec un message actionnable.

## Structure du dépôt

```
databricks-inventory-app/
├── app/                # Databricks App (FastAPI + build React dans static/)
│   ├── core/           # config, base (Lakebase/SQLite), auth, audit
│   ├── models/orm.py   # modèle de données complet (16 tables)
│   ├── services/       # moteur, journal, imports, scans LLM, simulation,
│   │                   # comparaison, analytics, ML, IA, intégrations
│   ├── routers/        # API REST (campagnes, référentiels, comptages,
│   │                   # scans, journal, analyses, admin)
│   ├── tests/          # 8 tests (moteur vérifié à la main + flux API complet)
│   ├── app.yaml        # manifeste Databricks Apps (ressources via valueFrom)
│   └── requirements.txt
├── frontend/           # source React/TypeScript (Vite)
├── jobs/               # notebooks Lakeflow : publication Delta, ML causes
├── sql/uc_setup.sql    # mise en place Unity Catalog
├── tools/import_legacy_excel.py  # migration du dossier Excel historique
├── databricks.yml      # Databricks Asset Bundle (app + jobs)
└── docs/ARCHITECTURE.md
```
