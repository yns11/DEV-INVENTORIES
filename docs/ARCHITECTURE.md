# Architecture — solution Inventaires industriels

Document technique de la solution remplaçant le dispositif Excel/papier
analysé dans le dossier « INVENTAIRES 20260613 ». Il complète le README et le
document de cadrage.

## 1. Correspondance ancien → nouveau

| Dispositif historique | Fragilité constatée | Remplacement |
|---|---|---|
| Feuilles papier + ressaisie dans l'onglet DATA | Ressaisie manuelle, aucune trace du compteur | Saisie directe multi-utilisateurs **ou** scan lu par LLM vision avec revue humaine ; compteur, horodatage et origine tracés sur chaque ligne |
| 42 onglets de zones du classeur VRAC | Onglets libres, sections hétérogènes | Table `zones` typée (VRAC_GENERIQUE / VRAC / ETIQUETTE / EXTERNE), statut d'avancement, double comptage paramétrable |
| Requêtes Power Query DATA→ECLATEE→MOMOK→BDL→JOURNAL | INNER JOIN silencieux (pertes), plages de tables non étendues, doublons sommés sans contrôle | Moteur de normalisation versionné : mêmes règles métier, mais chaque perte potentielle devient une **anomalie bloquante** visible |
| BOM FINALE locale au classeur | Non historisée, 79 arêtes dupliquées | `bom_lines` versionnée **par campagne**, doublons agrégés et signalés à l'import |
| A EXCLURE / LISTE SF / LISTE PF | Tables locales sans gouvernance | Attributs du référentiel article par campagne (`excluded`, `kind`) |
| STOCK AVANT / APRES (exports D365) | Fichiers posés à la main | Snapshots importés (fichier) ou capturés depuis les tables ERP UC, horodatés, figés au gel |
| BILAN INVENTAIRE (TOP ECARTS, TCD, #REF!) | Formules cassées, dates d'anciennes campagnes | Table `variances` recalculée idempotemment ; analyses par axe, ABC, segments — sans formule |
| Standard assignable causes (14) | Onglet statique | Table `assignable_causes` de référence + suggestion automatique + validation humaine/ML tracée |
| PPT Executive Summary manuel | Restitution manuelle | Synthèses & recommandations IA générées depuis les chiffres, stockées et traçées |

## 2. Modèle de données (Lakebase / SQLite)

Une campagne = un dossier immuable. Toutes les tables métier portent
`campaign_id` ; les référentiels sont **copiés** (jamais partagés) lors d'une
duplication. Suppressions logiques (`deleted`) partout.

- `campaigns` — cycle de vie, seuils (valeur, %, divergence double comptage,
  photo), liens duplication / campagne d'ajustement.
- `articles` — référentiel gelé : unité, **prix standard gelé**, programme,
  produit, type (COMPOSANT / SEMI_FINI / PRODUIT_FINI), exclusion, criticité.
- `bom_lines` — nomenclature gelée (mère → fille × quantité, rebut %).
- `zones` — périmètre physique : entrepôt + emplacement, type de comptage.
- `stock_snapshots` — photos AVANT / APRES (toutes localisations).
- `count_sheets` / `count_lines` — feuilles (passe 1/2/3, origine SAISIE /
  IMPORT_FICHIER / SCAN_LLM / SIMULATION) et lignes (référence brute et
  résolue, quantité, source BDL / MOM_WAITING / MOM_OK / ETIQUETTE / EXTERNE,
  zéro explicite, anomalies, confiance LLM).
- `scan_documents` — preuve documentaire (chemin volume UC, réponse LLM,
  statut CHARGE → A_VALIDER → INTEGRE).
- `recount_tasks` — propositions de recomptage (motif, priorité, suivi).
- `journal_runs` / `journal_lines` — lots de journal VRAC GENERIQUE
  (clé d'idempotence = hash du contenu, décomposition par origine conservée).
- `variances` — écarts par article (livre, mouvements, compté direct/éclaté,
  écart qté/valeur/%, score d'aberration, cause suggérée/validée).
- `stock_movements` — mouvements de cut-off et de période (ERP ou manuels).
- `assignable_causes`, `audit_events`, `app_users`, `ai_reports`.

## 3. Moteur de réconciliation (`app/services/engine.py`)

Recalcul **idempotent**, déclenché à chaque action contenant des lignes de
comptage (saisie, modification, suppression, import, intégration de scan,
simulation) :

1. **Résolution** des références contre le référentiel gelé (tolérance de
   casse) ;
2. **Contrôles en ligne** — bloquants : REF_INCONNUE, QTE_MANQUANTE (le zéro
   doit être explicite), QTE_NEGATIVE, UNITE_INCOHERENTE, MOM_SANS_BOM ;
   alertes : doublon de feuille, décimale sur pièce, source incompatible avec
   le type de zone, photo requise au-delà du seuil, article exclu/inactif ;
3. **Arbitrage des passes** (règle partagée avec le journal) : la passe 3
   (arbitrage) prime ; sinon moyenne des passes 1 et 2 ; sinon poids 1 —
   sans cet arbitrage, un double comptage doublerait le stock physique ;
4. **Normalisation** : BDL / ETIQUETTE / EXTERNE directement au niveau article ;
   MOM_OK maintenu au semi-fini ; MOM_WAITING **éclaté** par la BOM gelée
   (quantité × coefficient × (1 + rebut %)) avec conservation du parent ;
5. **Écarts** : `écart = physique normalisé − (stock livre du périmètre des
   zones + mouvements de cut-off admissibles)`, valorisé au prix gelé.
   Le périmètre du stock livre est déduit des zones de la campagne
   (entrepôt/emplacement) ; le journal VRAC reste strictement
   B06VRAC/GENERIQUE ;
6. **Détection statistique** : score robuste (médiane/MAD) du ratio
   compté/attendu — les fautes de frappe (chiffre en trop) ressortent ;
7. **Recomptages proposés** : écart valorisé ≥ seuil, écart relatif ≥ seuil,
   divergence entre passes > seuil, référence critique, stock livre sans
   comptage, comptage sans stock livre — sans écraser les décisions humaines ;
8. **Cause suggérée** par règles (éclatement dominant → mécanisme de
   consommation ERP/backflush ; produit fini → expédition/retour ; etc.),
   affinée par le job ML sur l'historique.

## 4. Journal VRAC GENERIQUE (`app/services/journal.py`)

- périmètre : zones VRAC_GENERIQUE uniquement ; articles exclus retirés ;
  références au stock livre non comptées incluses à 0 (comptage complet) ;
- **blocage** si des anomalies bloquantes subsistent ;
- lot **idempotent** : même contenu → même lot (clé = hash du contenu) ;
- workflow : BROUILLON → APPROUVE (Finance) → EXPORTE (CSV D365) → POSTE
  (numéro de journal ERP tracé) ; chaque étape auditée ;
- chaque ligne conserve sa décomposition (BDL, MOM_OK, éclatement par parent).

## 5. Intégrations Databricks (`app/services/integrations.py`)

- **Lakebase** : `PGHOST`/`PGUSER`/… injectés par la ressource `database` ;
  schéma applicatif dédié (`APP_PG_SCHEMA`) ; SQLite en local (tests inclus).
- **Entrepôt SQL** : lecture des tables ERP répliquées
  (`erp.dynamics365.inventory_onhand` / `inventory_transactions`) pour la
  capture de snapshots, les mouvements de cut-off et la comparaison
  inter-inventaires. Bascule automatique sur les mouvements locaux hors
  workspace.
- **Model serving** : client compatible OpenAI via `WorkspaceClient` ;
  extraction vision des scans (prompt structuré JSON avec confiance par
  ligne) et synthèses IA. Client simulé déterministe en local.
- **Volume UC** : stockage des scans (preuve documentaire référencée, jamais
  stockée en base transactionnelle).
- Aucune clé ni secret dans le code : `app.yaml` + `valueFrom` uniquement.

## 6. Sécurité et rôles

Plateforme : OAuth Databricks Apps, identité utilisateur transmise par
`x-forwarded-email`. Applicatif : rôles ADMIN / GESTIONNAIRE / COMPTEUR /
FINANCE / LECTURE avec capacités (`app/core/auth.py`) — ex. seule la Finance
approuve un journal ; seuls gestionnaires/admins gèlent une campagne. Chaque
action significative écrit un `audit_events`.

## 7. Vérifications effectuées

- **8 tests automatisés** (`app/tests/`) : moteur (éclatement BOM, contrôles,
  zéro explicite, recomptages, idempotence — chiffres attendus calculés à la
  main) et flux API complet (cycle de vie, CRUD, imports aux formats
  historiques, scan → LLM → intégration, journal → approbation → export →
  comptabilisation, duplication, comparaison, IA, rôles) ;
- **Rejeu du dossier réel « INVENTAIRES 20260613 »** : parseurs validés sur
  les fichiers réels (1 436 lignes d'export D365, 42 onglets, 2 110 arêtes de
  BOM, 634 lignes DATA) ; la normalisation reproduit les sorties Power Query
  historiques (BDL : 235/235 réfs, 0 divergence) ; divergences résiduelles
  toutes imputables à des défauts du fichier source (doublons de BOM, pertes
  silencieuses des INNER JOIN) désormais détectés et bloqués par l'app ;
- **Frontend compilé** sans erreur TypeScript (strict) ; smoke test HTTP de
  la SPA et de l'API ;
- correction vérifiée de la course de commit FastAPI (dépendances `yield` en
  `scope="function"` : commit avant l'envoi de la réponse).

## 8. Limites connues et suites proposées

- L'import D365 (journal de comptage) se fait par export CSV approuvé ; une
  intégration API D365 directe (OData `InventoryCountingJournals`) peut
  remplacer l'étape manuelle — le lot idempotent et le statut POSTE sont déjà
  prévus pour cela.
- Le classifieur ML des causes exige un historique de causes validées
  (≥ 50) ; en deçà, les règles embarquées s'appliquent.
- L'extraction LLM est revue humainement ligne à ligne par conception
  (confiance affichée) ; ne jamais intégrer un scan sans revue.
