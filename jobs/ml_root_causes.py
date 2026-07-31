# Databricks notebook source
# MAGIC %md
# MAGIC # ML — classification des causes racines d'écarts
# MAGIC
# MAGIC Entraîne un classifieur sur l'historique des campagnes publiées dans Delta
# MAGIC (job `publish_to_delta`) : les causes validées par les humains
# MAGIC (`cause_source = 'HUMAIN'`) servent d'étiquettes, et le modèle propose des
# MAGIC causes pour les écarts non qualifiés des campagnes suivantes.
# MAGIC
# MAGIC Complète les règles embarquées dans l'app (temps réel) par un modèle
# MAGIC appris (bilan / préparation) suivi dans MLflow + Unity Catalog.

# COMMAND ----------
dbutils.widgets.text("uc_catalog", "inventaire")
dbutils.widgets.text("uc_schema", "campagnes")
UC = f"`{dbutils.widgets.get('uc_catalog')}`.`{dbutils.widgets.get('uc_schema')}`"

import mlflow
import pandas as pd

df = spark.sql(f"""
    SELECT v.ref, v.program, v.product, v.product_type,
           v.book_qty, v.counted_qty, v.counted_exploded_qty, v.counted_direct_qty,
           v.delta_qty, v.delta_value, v.delta_pct, v.anomaly_score,
           v.price_std, v.cause_code, v.cause_source
    FROM {UC}.variances v
""").toPandas()

labeled = df[(df.cause_source == "HUMAIN") & df.cause_code.notna()].copy()
print(f"{len(labeled)} écarts qualifiés par un humain (jeu d'entraînement)")

# COMMAND ----------
if len(labeled) >= 50 and labeled.cause_code.nunique() >= 2:
    from sklearn.compose import ColumnTransformer
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.model_selection import cross_val_score
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import OneHotEncoder

    NUM = ["book_qty", "counted_qty", "counted_exploded_qty", "counted_direct_qty",
           "delta_qty", "delta_value", "price_std"]
    CAT = ["program", "product", "product_type"]

    X = labeled[NUM + CAT].fillna({c: "?" for c in CAT}).fillna(0)
    y = labeled["cause_code"]

    pipe = Pipeline([
        ("prep", ColumnTransformer([
            ("cat", OneHotEncoder(handle_unknown="ignore"), CAT),
        ], remainder="passthrough")),
        ("clf", RandomForestClassifier(n_estimators=300, class_weight="balanced", random_state=42)),
    ])

    with mlflow.start_run(run_name="root-cause-classifier"):
        scores = cross_val_score(pipe, X, y, cv=min(5, y.value_counts().min()))
        pipe.fit(X, y)
        mlflow.log_metric("cv_accuracy_mean", scores.mean())
        mlflow.sklearn.log_model(pipe, "model", input_example=X.head(3))
        print(f"Précision (validation croisée) : {scores.mean():.2%}")

        # scoring des écarts non qualifiés
        todo = df[df.cause_code.isna()].copy()
        if len(todo):
            Xt = todo[NUM + CAT].fillna({c: "?" for c in CAT}).fillna(0)
            todo["ml_cause"] = pipe.predict(Xt)
            todo["ml_confidence"] = pipe.predict_proba(Xt).max(axis=1)
            spark.createDataFrame(
                todo[["ref", "ml_cause", "ml_confidence"]]
            ).write.mode("overwrite").saveAsTable(f"{UC.replace('`','')}.ml_cause_suggestions")
            print(f"{len(todo)} suggestions publiées dans ml_cause_suggestions")
else:
    print(
        "Historique insuffisant pour entraîner un modèle fiable (< 50 écarts qualifiés) : "
        "les règles embarquées de l'application restent la référence."
    )

# COMMAND ----------
# MAGIC %md
# MAGIC ## Détection d'anomalies multi-variée (Isolation Forest)
# MAGIC Signale les profils d'écarts inhabituels, au-delà du score robuste embarqué.

# COMMAND ----------
if len(df) >= 100:
    from sklearn.ensemble import IsolationForest

    NUM2 = ["book_qty", "counted_qty", "delta_qty", "delta_value", "price_std"]
    Xa = df[NUM2].fillna(0)
    iso = IsolationForest(n_estimators=200, contamination=0.05, random_state=42).fit(Xa)
    df["iso_score"] = -iso.score_samples(Xa)
    top = df.nlargest(30, "iso_score")[["ref", "delta_value", "iso_score"]]
    spark.createDataFrame(top).write.mode("overwrite").saveAsTable(
        f"{UC.replace('`','')}.ml_anomalies"
    )
    print("Top anomalies multi-variées publiées dans ml_anomalies")
