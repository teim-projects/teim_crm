"""Train K-Means, FP-Growth, and XGBoost models on extracted `ml/data/` CSVs.

Saves artifacts into `ml/artifacts/`:
  - kmeans_pipeline.joblib
  - cluster_profiles.json
  - customer_cluster_map.csv
  - fpgrowth_rules.csv
  - product_popularity.csv
  - xgb_upsell_model.joblib
  - xgb_lead_model.joblib
  - training_metrics.json
"""

from __future__ import annotations

import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from mlxtend.frequent_patterns import association_rules, fpgrowth
from mlxtend.preprocessing import TransactionEncoder
from sklearn.cluster import KMeans
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.metrics import (
    average_precision_score,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
    silhouette_score,
)
from sklearn.model_selection import StratifiedKFold, cross_val_score, train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from xgboost import XGBClassifier

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
ARTIFACT_DIR = BASE_DIR / "artifacts"

FEEDBACK_FEATURE_COLS = [
    "has_feedback",
    "fb_effectiveness_score",
    "fb_schedule_score",
    "fb_conduct_rating",
    "fb_site_changed",
    "fb_plan_fit_code",
    "fb_satisfaction",
    "fb_nps",
    "fb_other_pests_count",
    "fb_uncovered_areas_count",
]


def collapse_rare_categories(series: pd.Series, min_count: int = 10, other_label: str = "Other") -> pd.Series:
    counts = series.astype(str).value_counts()
    keep = set(counts[counts >= min_count].index)
    return series.astype(str).where(series.astype(str).isin(keep), other_label)


def train_kmeans(customers_df: pd.DataFrame, baskets_df: pd.DataFrame, upsell_df: pd.DataFrame) -> tuple[dict, pd.DataFrame]:
    """Train K-Means on cold-start intake features and profile each cluster's top catalog SKUs."""
    df = customers_df.copy()
    df["branch_str"] = df["branch_id"].astype(str)
    df["city_clean"] = collapse_rare_categories(df["city"], min_count=12)
    df["state_clean"] = collapse_rare_categories(df["state"], min_count=10)
    df["postal_clean"] = collapse_rare_categories(df["postal_prefix3"], min_count=12)

    cat_cols = ["branch_str", "customer_type", "designation_group", "segment", "city_clean", "state_clean", "postal_clean"]
    num_cols = ["has_org_contacts"]

    preprocessor = ColumnTransformer(
        transformers=[
            (
                "cat",
                Pipeline([
                    ("imp", SimpleImputer(strategy="most_frequent")),
                    ("ohe", OneHotEncoder(handle_unknown="ignore", sparse_output=False)),
                ]),
                cat_cols,
            ),
            (
                "num",
                Pipeline([
                    ("imp", SimpleImputer(strategy="median")),
                    ("scaler", StandardScaler()),
                ]),
                num_cols,
            ),
        ]
    )

    X = preprocessor.fit_transform(df[cat_cols + num_cols])

    best_k = 4
    best_score = -1.0
    scores_by_k = {}
    for k in range(3, 8):
        km = KMeans(n_clusters=k, random_state=42, n_init=20)
        labels = km.fit_predict(X)
        sil = float(silhouette_score(X, labels))
        scores_by_k[k] = round(sil, 4)
        if sil > best_score:
            best_score = sil
            best_k = k

    final_km = KMeans(n_clusters=best_k, random_state=42, n_init=20)
    df["cluster_id"] = final_km.fit_predict(X)

    # Save preprocessing + KMeans as one inference bundle
    kmeans_bundle = {
        "preprocessor": preprocessor,
        "model": final_km,
        "cat_cols": cat_cols,
        "num_cols": num_cols,
        "frequent_cities": sorted(set(df["city_clean"]) - {"Other"}),
        "frequent_states": sorted(set(df["state_clean"]) - {"Other"}),
        "frequent_postals": sorted(set(df["postal_clean"]) - {"Other"}),
        "best_k": best_k,
        "silhouette_scores": scores_by_k,
    }
    joblib.dump(kmeans_bundle, ARTIFACT_DIR / "kmeans_pipeline.joblib")

    # Profile each cluster with historical catalog products & AMC ratio
    cust_cluster = df[["customer_id", "cluster_id"]].copy()
    cust_cluster.to_csv(ARTIFACT_DIR / "customer_cluster_map.csv", index=False)

    baskets_c = baskets_df.dropna(subset=["customer_id"]).merge(cust_cluster, on="customer_id", how="inner")
    upsell_c = upsell_df.dropna(subset=["customer_id"]).merge(cust_cluster, on="customer_id", how="inner")

    profiles = {}
    for cid in range(best_k):
        sub_c = df[df["cluster_id"] == cid]
        sub_b = baskets_c[baskets_c["cluster_id"] == cid]
        sub_u = upsell_c[upsell_c["cluster_id"] == cid]

        top_products = (
            sub_b.groupby(["product_id", "product_name", "category"])
            .size()
            .reset_index(name="count")
            .sort_values("count", ascending=False)
            .head(8)
            .to_dict("records")
        )
        amc_rate = float(sub_u["target_is_amc_or_warranty"].mean()) if len(sub_u) > 0 else 0.0
        median_amount = float(sub_u["amount"].median()) if len(sub_u) > 0 else 0.0

        dom_type = sub_c["customer_type"].mode().iloc[0] if len(sub_c) > 0 else "Unknown"
        dom_seg = sub_c["segment"].mode().iloc[0] if len(sub_c) > 0 else "Unknown"
        dom_branch = sub_c["branch_name"].mode().iloc[0] if len(sub_c) > 0 else "Unknown"

        profiles[str(cid)] = {
            "cluster_id": int(cid),
            "size": int(len(sub_c)),
            "label": f"{dom_type} | {dom_seg} | {dom_branch}",
            "dominant_customer_type": dom_type,
            "dominant_segment": dom_seg,
            "dominant_branch": dom_branch,
            "amc_rate": round(amc_rate, 4),
            "median_service_amount": round(median_amount, 2),
            "top_products": top_products,
        }

    with open(ARTIFACT_DIR / "cluster_profiles.json", "w", encoding="utf-8") as f:
        json.dump(profiles, f, indent=2)

    metrics = {"best_k": best_k, "best_silhouette": round(best_score, 4), "silhouette_by_k": scores_by_k}
    return metrics, cust_cluster


def train_fpgrowth(baskets_df: pd.DataFrame, catalog_df: pd.DataFrame) -> dict:
    """Mine FP-Growth cross-sell rules over valid catalog products."""
    valid_products = catalog_df.set_index("product_name")["product_id"].to_dict()
    cat_lookup = catalog_df.set_index("product_name")["category"].to_dict()

    # 1. Transaction-level baskets (quotes + services + AMC descriptions)
    tx_groups = (
        baskets_df[baskets_df["product_name"].isin(valid_products)]
        .groupby("transaction_id")["product_name"]
        .apply(lambda s: sorted(set(s)))
        .tolist()
    )

    # 2. Customer-level multi-order baskets (for repeat buyers across orders)
    cust_groups = (
        baskets_df[baskets_df["product_name"].isin(valid_products)]
        .dropna(subset=["customer_id"])
        .groupby("customer_id")["product_name"]
        .apply(lambda s: sorted(set(s)))
        .tolist()
    )

    # Deduplicate/combine multi-item baskets alongside single-item support baseline
    all_tx = [t for t in tx_groups if len(t) >= 1]
    multi_item_tx = [t for t in tx_groups if len(t) >= 2] + [c for c in cust_groups if len(c) >= 2]

    te = TransactionEncoder()
    te_ary = te.fit(all_tx).transform(all_tx)
    encoded_df = pd.DataFrame(te_ary, columns=te.columns_)

    freq_items = fpgrowth(encoded_df, min_support=0.005, use_colnames=True, max_len=3)
    rules = pd.DataFrame()
    if not freq_items.empty:
        rules = association_rules(freq_items, metric="confidence", min_threshold=0.12)
        if not rules.empty:
            rules = rules[(rules["lift"] > 1.05) & (rules["consequents"].apply(len) == 1)].copy()
            rules["antecedent_items"] = rules["antecedents"].apply(lambda s: " | ".join(sorted(s)))
            rules["consequent_item"] = rules["consequents"].apply(lambda s: next(iter(s)))
            rules["consequent_product_id"] = rules["consequent_item"].map(valid_products)
            rules["consequent_category"] = rules["consequent_item"].map(cat_lookup)
            rules["antecedent_len"] = rules["antecedents"].apply(len)
            rules = rules.sort_values(["lift", "confidence", "support"], ascending=False)

    out_cols = [
        "antecedent_items",
        "antecedent_len",
        "consequent_item",
        "consequent_product_id",
        "consequent_category",
        "support",
        "confidence",
        "lift",
        "conviction",
    ]
    if not rules.empty:
        rules[out_cols].to_csv(ARTIFACT_DIR / "fpgrowth_rules.csv", index=False)
    else:
        pd.DataFrame(columns=out_cols).to_csv(ARTIFACT_DIR / "fpgrowth_rules.csv", index=False)

    # Global & branch-level popularity fallback
    pop = (
        baskets_df[baskets_df["product_name"].isin(valid_products)]
        .groupby(["branch_id", "product_id", "product_name", "category"])
        .size()
        .reset_index(name="tx_count")
        .sort_values(["branch_id", "tx_count"], ascending=[True, False])
    )
    pop.to_csv(ARTIFACT_DIR / "product_popularity.csv", index=False)

    return {
        "total_baskets": len(all_tx),
        "multi_item_baskets": len(multi_item_tx),
        "frequent_itemsets": int(len(freq_items)),
        "association_rules": int(len(rules)),
    }


def _usable_feedback_cols(df: pd.DataFrame) -> tuple[list[str], bool]:
    """Enable feedback ML features only once >= 50 real feedback rows exist."""
    if "has_feedback" not in df.columns or int((df["has_feedback"] == 1).sum()) < 50:
        return [], False
    usable = []
    for c in FEEDBACK_FEATURE_COLS:
        if c in df.columns and df[c].notna().sum() >= 30 and df[c].nunique(dropna=True) > 1:
            usable.append(c)
    return usable, len(usable) > 0


def train_xgb_classifier(
    df: pd.DataFrame,
    target_col: str,
    cat_cols: list[str],
    num_cols: list[str],
    artifact_name: str,
) -> dict:
    """Train and cross-validate an XGBoost binary classifier cleanly without target leakage."""
    work = df.dropna(subset=[target_col]).copy()
    work[target_col] = work[target_col].astype(int)

    fb_cols, fb_active = _usable_feedback_cols(work)
    all_num = num_cols + fb_cols

    for c in cat_cols:
        work[c] = collapse_rare_categories(work[c].fillna("Unknown"), min_count=5)

    X = work[cat_cols + all_num]
    y = work[target_col]

    pos = int((y == 1).sum())
    neg = int((y == 0).sum())
    scale_pos_weight = float(neg / pos) if pos > 0 else 1.0

    preprocessor = ColumnTransformer(
        transformers=[
            (
                "cat",
                Pipeline([
                    ("imp", SimpleImputer(strategy="most_frequent")),
                    ("ohe", OneHotEncoder(handle_unknown="ignore", sparse_output=False)),
                ]),
                cat_cols,
            ),
            (
                "num",
                Pipeline([
                    ("imp", SimpleImputer(strategy="median")),
                    ("scaler", StandardScaler()),
                ]),
                all_num,
            ),
        ]
    )

    clf = XGBClassifier(
        n_estimators=160,
        max_depth=4,
        learning_rate=0.06,
        subsample=0.85,
        colsample_bytree=0.85,
        scale_pos_weight=scale_pos_weight,
        eval_metric="logloss",
        random_state=42,
    )

    pipe = Pipeline([("prep", preprocessor), ("xgb", clf)])

    # 5-fold Stratified CV
    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    cv_auc = cross_val_score(pipe, X, y, cv=cv, scoring="roc_auc")

    # 80/20 Holdout evaluation
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, stratify=y, random_state=42
    )
    pipe.fit(X_train, y_train)
    probs = pipe.predict_proba(X_test)[:, 1]
    preds = (probs >= 0.5).astype(int)

    holdout_metrics = {
        "rows_total": int(len(work)),
        "pos_count": pos,
        "neg_count": neg,
        "feedback_ml_features_active": fb_active,
        "cv_roc_auc_mean": round(float(cv_auc.mean()), 4),
        "cv_roc_auc_std": round(float(cv_auc.std()), 4),
        "holdout_roc_auc": round(float(roc_auc_score(y_test, probs)), 4),
        "holdout_pr_auc": round(float(average_precision_score(y_test, probs)), 4),
        "holdout_precision": round(float(precision_score(y_test, preds, zero_division=0)), 4),
        "holdout_recall": round(float(recall_score(y_test, preds, zero_division=0)), 4),
        "holdout_f1": round(float(f1_score(y_test, preds, zero_division=0)), 4),
    }

    # Refit on 100% of labeled data before saving artifact
    pipe.fit(X, y)
    feature_names = pipe.named_steps["prep"].get_feature_names_out()
    importances = pipe.named_steps["xgb"].feature_importances_
    top_feats = [
        {"feature": str(fn), "importance": round(float(imp), 4)}
        for fn, imp in sorted(zip(feature_names, importances), key=lambda t: t[1], reverse=True)[:10]
    ]
    holdout_metrics["top_features"] = top_feats

    bundle = {
        "pipeline": pipe,
        "cat_cols": cat_cols,
        "num_cols": all_num,
        "feedback_ml_features_active": fb_active,
        "metrics": holdout_metrics,
    }
    joblib.dump(bundle, ARTIFACT_DIR / artifact_name)
    return holdout_metrics


def main() -> None:
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)

    catalog_df = pd.read_csv(DATA_DIR / "catalog_products.csv")
    customers_df = pd.read_csv(DATA_DIR / "customer_clusters.csv")
    baskets_df = pd.read_csv(DATA_DIR / "service_baskets.csv")
    upsell_df = pd.read_csv(DATA_DIR / "service_upsell.csv")
    leads_df = pd.read_csv(DATA_DIR / "lead_conversion.csv")
    amc_df = pd.read_csv(DATA_DIR / "amc_renewal_history.csv")

    print("1) Training K-Means clustering...")
    kmeans_metrics, cust_cluster_map = train_kmeans(customers_df, baskets_df, upsell_df)
    print("  K-Means:", kmeans_metrics)

    print("2) Mining FP-Growth association rules...")
    fp_metrics = train_fpgrowth(baskets_df, catalog_df)
    print("  FP-Growth:", fp_metrics)

    # Merge cluster_id into upsell and lead datasets
    upsell_m = upsell_df.merge(cust_cluster_map, on="customer_id", how="left")
    upsell_m["cluster_id"] = upsell_m["cluster_id"].fillna(-1).astype(int).astype(str)
    upsell_m["branch_str"] = upsell_m["branch_id"].astype(str)

    print("3A) Training XGBoost Service AMC/Tier Upsell Propensity...")
    upsell_metrics = train_xgb_classifier(
        df=upsell_m,
        target_col="target_is_amc_or_warranty",
        cat_cols=["branch_str", "customer_type", "designation_group", "segment", "property_type", "city", "cluster_id"],
        num_cols=["amount", "is_gst", "product_count", "has_fumigation", "has_product_sale", "has_pest_control", "reschedule_count", "customer_total_services"],
        artifact_name="xgb_upsell_model.joblib",
    )
    print("  XGBoost Upsell:", {k: v for k, v in upsell_metrics.items() if k != "top_features"})

    leads_m = leads_df.merge(cust_cluster_map, left_on="matched_customer_id", right_on="customer_id", how="left")
    leads_m["cluster_id"] = leads_m["cluster_id"].fillna(-1).astype(int).astype(str)
    leads_m["branch_str"] = leads_m["branch_id"].astype(str)

    print("3B) Training XGBoost Lead-to-Service Conversion Propensity...")
    lead_metrics = train_xgb_classifier(
        df=leads_m,
        target_col="target_won",
        cat_cols=["branch_str", "sourceoflead", "customer_type", "customersegment", "state", "city"],
        num_cols=["followup_count", "done_pest_control_before", "quote_count", "max_quote_amount"],
        artifact_name="xgb_lead_model.joblib",
    )
    print("  XGBoost Lead Conversion:", {k: v for k, v in lead_metrics.items() if k != "top_features"})

    # 3C Renewal model check
    labeled_amc = amc_df["target_renewed"].dropna()
    if len(labeled_amc) >= 30 and labeled_amc.nunique() == 2:
        amc_m = amc_df.merge(cust_cluster_map, on="customer_id", how="left")
        amc_m["cluster_id"] = amc_m["cluster_id"].fillna(-1).astype(int).astype(str)
        amc_m["branch_str"] = amc_m["branch_id"].fillna(0).astype(int).astype(str)
        renewal_metrics = train_xgb_classifier(
            df=amc_m,
            target_col="target_renewed",
            cat_cols=["branch_str", "amc_type", "cluster_id"],
            num_cols=["total_amount", "per_visit_amount", "annual_frequency", "planned_visits", "completed_visits", "schedule_completion_rate", "cancelled_visits", "complaint_visits", "reschedule_count"],
            artifact_name="xgb_renewal_model.joblib",
        )
    else:
        renewal_metrics = {
            "status": "deferred_insufficient_labeled_renewals",
            "labeled_rows": int(len(labeled_amc)),
            "note": "Model 3C trains automatically once >=30 AMC contracts have APPROVED/REJECTED/NOT_RENEWED/Cancelled outcomes; friction & feedback guardrails handle churn signals today.",
        }
    print("  XGBoost AMC Renewal:", renewal_metrics)

    all_metrics = {
        "kmeans": kmeans_metrics,
        "fpgrowth": fp_metrics,
        "xgb_upsell": upsell_metrics,
        "xgb_lead_conversion": lead_metrics,
        "xgb_amc_renewal": renewal_metrics,
    }
    with open(ARTIFACT_DIR / "training_metrics.json", "w", encoding="utf-8") as f:
        json.dump(all_metrics, f, indent=2)

    print(f"\nAll trained artifacts saved to {ARTIFACT_DIR}")


if __name__ == "__main__":
    main()
