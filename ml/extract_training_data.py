"""Extract and clean training datasets from local MySQL `crmdb`.

Outputs into `ml/data/`:
  1. catalog_products.csv     - Master active product/service catalog + branch presence
  2. customer_clusters.csv    - Customer profiles for K-Means clustering (no sqft/pest intake)
  3. service_baskets.csv      - Transaction item baskets for FP-Growth cross-sell rules
  4. service_upsell.csv       - Service/AMC records for XGBoost AMC/tier propensity
  5. lead_conversion.csv      - Lead + followup records for XGBoost conversion propensity
  6. amc_renewal_history.csv  - AMC contracts + schedules/visits/feedback for renewal/churn
  7. customer_feedback_latest.csv - Latest ServiceFeedback per customer (0 rows initially)
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd

from db_config import get_mysql_connection

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"

EFFECTIVENESS_SCORE_MAP = {
    "worked_completely": 4,
    "mostly_worked": 3,
    "partially_worked": 2,
    "did_not_work": 1,
}

SCHEDULE_SCORE_MAP = {
    "on_time": 4,
    "minor_delay": 3,
    "late": 2,
    "rescheduled": 1,
}

PLAN_FIT_MAP = {
    "just_right": 0,
    "too_light": 1,
    "too_heavy": -1,
}


def normalize_text(val: object, default: str = "Unknown") -> str:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return default
    text = re.sub(r"\s+", " ", str(val)).strip()
    if not text or text.lower() in {"null", "none", "nan", "not selected", "na", "n/a", "xyz"}:
        return default
    return text


def normalize_designation(val: object) -> str:
    text = normalize_text(val, "Unknown").lower()
    if text == "unknown":
        return "Unknown"
    if any(k in text for k in ("resedential", "residential", "home", "owner", "individual")):
        return "Residential / Owner"
    if any(k in text for k in ("qa", "quality", "audit", "compliance", "food")):
        return "QA / Compliance"
    if any(k in text for k in ("director", "ceo", "founder", "zonal", "head", "vp")):
        return "Director / Head"
    if any(k in text for k in ("operation", "facility", "plant", "admin", "purchase")):
        return "Operations / Facility / Purchase"
    if any(k in text for k in ("branch manager", "regional manager", "manager")):
        return "Manager"
    if any(k in text for k in ("sales", "coordinator", "co-ordinator", "executive")):
        return "Sales / Coordinator"
    return "Other"


def normalize_lead_type(val: object) -> str:
    text = normalize_text(val, "Unknown")
    mapping = {
        "lossoforder": "Loss of Order",
        "loss of order": "Loss of Order",
        "notinterested": "Not Interested",
        "not interested": "Not Interested",
        "hot": "Hot",
        "warm": "Warm",
        "cold": "Cold",
    }
    return mapping.get(text.lower(), text)


def parse_frequency_annual(freq_val: object) -> float:
    """Convert CRM frequency strings ('3', '12', 'Fortnight', 'Weekly', 'Daily') to visits/year."""
    if freq_val is None or (isinstance(freq_val, float) and pd.isna(freq_val)):
        return 1.0
    s = str(freq_val).strip().lower()
    if s.isdigit():
        return float(max(1, int(s)))
    if "daily" in s:
        return 365.0
    if "week" in s:
        return 52.0
    if "fortnight" in s:
        return 26.0
    if "month" in s:
        return 12.0
    if "quarter" in s:
        return 4.0
    return 1.0


def fetch_df(conn, sql: str) -> pd.DataFrame:
    cur = conn.cursor()
    cur.execute(sql)
    cols = [desc[0] for desc in cur.description]
    rows = cur.fetchall()
    return pd.DataFrame(rows, columns=cols)


def extract_catalog(conn) -> pd.DataFrame:
    products = fetch_df(
        conn,
        """
        SELECT product_id, product_name, category, hsn_code, standard_unit, description
        FROM crmapp_product
        ORDER BY product_id
        """,
    )
    products["product_name"] = products["product_name"].apply(lambda x: normalize_text(x, ""))
    products["category"] = products["category"].apply(lambda x: normalize_text(x, "Other"))
    products = products[products["product_name"] != ""].copy()

    # Map which branches have historically sold/quoted each product (fallback: all branches)
    branch_prod = fetch_df(
        conn,
        """
        SELECT DISTINCT s.branch_id, sp.product_id
        FROM crmapp_serviceproduct sp
        JOIN crmapp_service_management s ON s.id = sp.service_id
        WHERE s.branch_id IS NOT NULL
        UNION
        SELECT DISTINCT q.branch_id, qs.product_id
        FROM crmapp_quotation_management_selected_services qs
        JOIN crmapp_quotation_management q ON q.id = qs.quotation_management_id
        WHERE q.branch_id IS NOT NULL
        """,
    )
    branch_map = (
        branch_prod.groupby("product_id")["branch_id"]
        .apply(lambda s: ",".join(str(int(b)) for b in sorted(set(s))))
        .to_dict()
    )
    products["observed_branch_ids"] = products["product_id"].map(branch_map).fillna("")
    # Deduplicate same product_name (keep first product_id while merging observed branches)
    if products["product_name"].duplicated().any():
        merged_branches = (
            products.groupby("product_name")["observed_branch_ids"]
            .apply(lambda s: ",".join(sorted({b for x in s for b in str(x).split(",") if b.strip()})))
            .to_dict()
        )
        products = products.drop_duplicates(subset=["product_name"], keep="first").copy()
        products["observed_branch_ids"] = products["product_name"].map(merged_branches).fillna("")
    return products


def extract_feedback_summary(conn) -> pd.DataFrame:
    """Aggregate latest ServiceFeedback per customer (returns empty df cleanly if 0 rows)."""
    fb = fetch_df(
        conn,
        """
        SELECT
            id AS feedback_id,
            customer_id,
            branch_id,
            amc_contract_id,
            service_id,
            feedback_stage,
            q1_service_effectiveness,
            q2_arrival_schedule,
            q3_technician_conduct,
            q4_site_usage_changed,
            q5_plan_frequency_fit,
            q6_overall_satisfaction,
            q7_renewal_recommendation,
            q8_other_pests,
            q9_uncovered_areas,
            submitted_at
        FROM crmapp_service_feedback
        ORDER BY submitted_at DESC, id DESC
        """,
    )
    if fb.empty:
        return pd.DataFrame(
            columns=[
                "customer_id",
                "has_feedback",
                "fb_effectiveness_score",
                "fb_schedule_score",
                "fb_conduct_rating",
                "fb_site_changed",
                "fb_plan_fit_code",
                "fb_satisfaction",
                "fb_nps",
                "fb_other_pests_json",
                "fb_uncovered_areas_json",
                "fb_other_pests_count",
                "fb_uncovered_areas_count",
            ]
        )

    def count_non_none(raw_val) -> tuple[str, int]:
        if raw_val is None or raw_val == "":
            return "[]", 0
        try:
            items = raw_val if isinstance(raw_val, list) else json.loads(raw_val)
        except Exception:
            items = []
        clean = [str(x) for x in items if str(x) != "none"]
        return json.dumps(clean), len(clean)

    fb["has_feedback"] = 1
    fb["fb_effectiveness_score"] = fb["q1_service_effectiveness"].map(EFFECTIVENESS_SCORE_MAP)
    fb["fb_schedule_score"] = fb["q2_arrival_schedule"].map(SCHEDULE_SCORE_MAP)
    fb["fb_conduct_rating"] = pd.to_numeric(fb["q3_technician_conduct"], errors="coerce")
    fb["fb_site_changed"] = fb["q4_site_usage_changed"].apply(
        lambda v: 1 if v in (1, True, "1") else (0 if v in (0, False, "0") else None)
    )
    fb["fb_plan_fit_code"] = fb["q5_plan_frequency_fit"].map(PLAN_FIT_MAP)
    fb["fb_satisfaction"] = pd.to_numeric(fb["q6_overall_satisfaction"], errors="coerce")
    fb["fb_nps"] = pd.to_numeric(fb["q7_renewal_recommendation"], errors="coerce")

    pests = fb["q8_other_pests"].apply(count_non_none)
    fb["fb_other_pests_json"] = [p[0] for p in pests]
    fb["fb_other_pests_count"] = [p[1] for p in pests]

    areas = fb["q9_uncovered_areas"].apply(count_non_none)
    fb["fb_uncovered_areas_json"] = [a[0] for a in areas]
    fb["fb_uncovered_areas_count"] = [a[1] for a in areas]

    # Latest feedback per customer
    latest = fb.dropna(subset=["customer_id"]).drop_duplicates(subset=["customer_id"], keep="first")
    cols = [
        "customer_id",
        "has_feedback",
        "fb_effectiveness_score",
        "fb_schedule_score",
        "fb_conduct_rating",
        "fb_site_changed",
        "fb_plan_fit_code",
        "fb_satisfaction",
        "fb_nps",
        "fb_other_pests_json",
        "fb_uncovered_areas_json",
        "fb_other_pests_count",
        "fb_uncovered_areas_count",
    ]
    return latest[cols].copy()


def extract_customer_clusters(conn, fb_latest: pd.DataFrame) -> pd.DataFrame:
    customers = fetch_df(
        conn,
        """
        SELECT
            c.id AS customer_id,
            c.branch_id,
            COALESCE(b.branch_name, 'Unknown') AS branch_name,
            c.customer_type,
            c.designation,
            c.contactperson,
            c.or_name,
            c.primarycontact,
            c.shifttopartycity,
            c.shifttopartystate,
            c.shifttopartypostal
        FROM crmapp_customer_details c
        LEFT JOIN crmapp_branch b ON c.branch_id = b.id
        """,
    )

    lead_seg = fetch_df(
        conn,
        """
        SELECT primarycontact,
               MAX(NULLIF(TRIM(customersegment), '')) AS lead_segment,
               MAX(NULLIF(TRIM(customer_type), '')) AS lead_customer_type
        FROM crmapp_lead_management
        WHERE primarycontact IS NOT NULL
        GROUP BY primarycontact
        """,
    )

    svc_stats = fetch_df(
        conn,
        """
        SELECT
            customer_id,
            MAX(NULLIF(TRIM(segment), '')) AS service_segment,
            MAX(NULLIF(TRIM(property_type), '')) AS property_type,
            COUNT(*) AS service_count,
            SUM(CASE WHEN contract_type IN ('AMC', 'Warranty') THEN 1 ELSE 0 END) AS amc_service_count,
            AVG(COALESCE(total_price_with_gst, total_price, total_charges, 0)) AS avg_service_amount
        FROM crmapp_service_management
        WHERE customer_id IS NOT NULL
        GROUP BY customer_id
        """,
    )

    quote_stats = fetch_df(
        conn,
        """
        SELECT
            customer_id,
            COUNT(*) AS quote_count,
            AVG(COALESCE(total_price_with_gst, total_price, total_charges, 0)) AS avg_quote_amount
        FROM crmapp_quotation_management
        WHERE customer_id IS NOT NULL AND is_latest = 1
        GROUP BY customer_id
        """,
    )

    df = customers.merge(lead_seg, on="primarycontact", how="left")
    df = df.merge(svc_stats, on="customer_id", how="left")
    df = df.merge(quote_stats, on="customer_id", how="left")
    df = df.merge(fb_latest, on="customer_id", how="left")

    df["customer_type"] = df.apply(
        lambda r: normalize_text(
            r["customer_type"],
            normalize_text(
                r["lead_customer_type"],
                "Organization" if normalize_text(r["or_name"], "") != "" else "Unknown",
            ),
        ),
        axis=1,
    )
    df["designation_group"] = df["designation"].apply(normalize_designation)
    df["has_org_contacts"] = (
        df["contactperson"].apply(lambda x: normalize_text(x, "") != "")
        | df["or_name"].apply(lambda x: normalize_text(x, "") != "")
    ).astype(int)
    df["segment"] = df.apply(
        lambda r: normalize_text(r["service_segment"], normalize_text(r["lead_segment"], "Unknown")),
        axis=1,
    )
    df["property_type"] = df["property_type"].apply(lambda x: normalize_text(x, "Unknown"))
    df["city"] = df["shifttopartycity"].apply(lambda x: normalize_text(x, "Unknown").title())
    df["state"] = df["shifttopartystate"].apply(lambda x: normalize_text(x, "Unknown").title())
    df["postal_prefix3"] = df["shifttopartypostal"].apply(
        lambda x: re.sub(r"\D", "", str(x or ""))[:3] or "000"
    )
    df["branch_id"] = df["branch_id"].fillna(0).astype(int)
    df["service_count"] = df["service_count"].fillna(0).astype(int)
    df["amc_service_count"] = df["amc_service_count"].fillna(0).astype(int)
    df["quote_count"] = df["quote_count"].fillna(0).astype(int)
    df["avg_service_amount"] = df["avg_service_amount"].fillna(0.0).round(2)
    df["avg_quote_amount"] = df["avg_quote_amount"].fillna(0.0).round(2)
    df["has_feedback"] = df["has_feedback"].fillna(0).astype(int)

    keep_cols = [
        "customer_id",
        "branch_id",
        "branch_name",
        "customer_type",
        "designation_group",
        "has_org_contacts",
        "segment",
        "property_type",
        "city",
        "state",
        "postal_prefix3",
        "service_count",
        "amc_service_count",
        "quote_count",
        "avg_service_amount",
        "avg_quote_amount",
        "has_feedback",
    ]
    return df[keep_cols].copy()


def extract_service_baskets(conn, catalog_df: pd.DataFrame) -> pd.DataFrame:
    """Build itemized transaction baskets from quotes, services, and AMC text descriptions."""
    quote_items = fetch_df(
        conn,
        """
        SELECT
            CONCAT('QUOTE_', q.id) AS transaction_id,
            'Quote' AS transaction_type,
            q.customer_id,
            q.branch_id,
            COALESCE(c.customer_type, 'Unknown') AS customer_type,
            q.quotation_date AS transaction_date,
            p.product_id,
            p.product_name,
            p.category
        FROM crmapp_quotation_management_selected_services qs
        JOIN crmapp_quotation_management q ON q.id = qs.quotation_management_id
        JOIN crmapp_product p ON p.product_id = qs.product_id
        LEFT JOIN crmapp_customer_details c ON c.id = q.customer_id
        WHERE q.is_latest = 1
        """,
    )

    service_items = fetch_df(
        conn,
        """
        SELECT
            CONCAT('SVC_', s.id) AS transaction_id,
            CONCAT('Service_', s.contract_type) AS transaction_type,
            s.customer_id,
            s.branch_id,
            COALESCE(c.customer_type, 'Unknown') AS customer_type,
            s.service_date AS transaction_date,
            p.product_id,
            p.product_name,
            p.category
        FROM crmapp_serviceproduct sp
        JOIN crmapp_service_management s ON s.id = sp.service_id
        JOIN crmapp_product p ON p.product_id = sp.product_id
        LEFT JOIN crmapp_customer_details c ON c.id = s.customer_id
        """,
    )

    # Also match AMC service_description/notes against catalog product names
    amcs = fetch_df(
        conn,
        """
        SELECT
            a.id AS amc_id,
            a.customer_id,
            a.branch_id,
            COALESCE(c.customer_type, 'Unknown') AS customer_type,
            a.start_date AS transaction_date,
            CONCAT_WS(' ', COALESCE(a.service_description, ''), COALESCE(a.notes, '')) AS full_text
        FROM amc_amccontract a
        LEFT JOIN crmapp_customer_details c ON c.id = a.customer_id
        """,
    )
    amc_rows = []
    prod_lookup = catalog_df[["product_id", "product_name", "category"]].to_dict("records")
    for _, row in amcs.iterrows():
        txt = str(row["full_text"] or "").lower()
        if not txt.strip():
            continue
        for p in prod_lookup:
            pname = p["product_name"].lower()
            if len(pname) >= 5 and pname in txt:
                amc_rows.append(
                    {
                        "transaction_id": f"AMC_{int(row['amc_id'])}",
                        "transaction_type": "AMC_Text",
                        "customer_id": row["customer_id"],
                        "branch_id": row["branch_id"],
                        "customer_type": row["customer_type"],
                        "transaction_date": row["transaction_date"],
                        "product_id": p["product_id"],
                        "product_name": p["product_name"],
                        "category": p["category"],
                    }
                )
    amc_items = pd.DataFrame(amc_rows) if amc_rows else pd.DataFrame(columns=quote_items.columns)

    baskets = pd.concat([quote_items, service_items, amc_items], ignore_index=True)
    baskets["branch_id"] = baskets["branch_id"].fillna(0).astype(int)
    baskets["customer_type"] = baskets["customer_type"].apply(lambda x: normalize_text(x, "Unknown"))
    baskets["product_name"] = baskets["product_name"].apply(lambda x: normalize_text(x, ""))
    baskets = baskets[baskets["product_name"] != ""].drop_duplicates(
        subset=["transaction_id", "product_id"]
    )
    return baskets


def extract_service_upsell(conn, fb_latest: pd.DataFrame) -> pd.DataFrame:
    """Service-level dataset for XGBoost Model 3A (AMC/Warranty Upgrade Propensity)."""
    df = fetch_df(
        conn,
        """
        SELECT
            s.id AS service_id,
            s.customer_id,
            s.branch_id,
            COALESCE(c.customer_type, 'Unknown') AS customer_type,
            c.designation,
            c.primarycontact,
            c.shifttopartycity AS customer_city,
            s.segment,
            s.property_type,
            s.contract_type,
            s.contract_status,
            s.gst_status,
            s.is_approved,
            COALESCE(s.total_price_with_gst, s.total_price, s.total_charges, 0) AS amount,
            s.frequency_count,
            s.service_date,
            s.lead_date,
            COALESCE(sp_agg.product_count, 0) AS product_count,
            COALESCE(sp_agg.has_fumigation, 0) AS has_fumigation,
            COALESCE(sp_agg.has_product_sale, 0) AS has_product_sale,
            COALESCE(sp_agg.has_pest_control, 0) AS has_pest_control,
            COALESCE(res_agg.reschedule_count, 0) AS reschedule_count,
            COALESCE(wa_agg.allocation_count, 0) AS allocation_count,
            COALESCE(wa_agg.completed_allocations, 0) AS completed_allocations,
            COALESCE(cust_hist.prior_service_count, 0) AS customer_total_services
        FROM crmapp_service_management s
        LEFT JOIN crmapp_customer_details c ON c.id = s.customer_id
        LEFT JOIN (
            SELECT
                sp.service_id,
                COUNT(*) AS product_count,
                MAX(CASE WHEN p.category = 'Fumigation' THEN 1 ELSE 0 END) AS has_fumigation,
                MAX(CASE WHEN p.category = 'Product Sale' THEN 1 ELSE 0 END) AS has_product_sale,
                MAX(CASE WHEN p.category = 'Pest Control' THEN 1 ELSE 0 END) AS has_pest_control
            FROM crmapp_serviceproduct sp
            JOIN crmapp_product p ON p.product_id = sp.product_id
            GROUP BY sp.service_id
        ) sp_agg ON sp_agg.service_id = s.id
        LEFT JOIN (
            SELECT service_id, COUNT(*) AS reschedule_count
            FROM crmapp_reschedule
            WHERE service_id IS NOT NULL
            GROUP BY service_id
        ) res_agg ON res_agg.service_id = s.id
        LEFT JOIN (
            SELECT
                service_id,
                COUNT(*) AS allocation_count,
                SUM(CASE WHEN status = 'Completed' THEN 1 ELSE 0 END) AS completed_allocations
            FROM crmapp_workallocation
            GROUP BY service_id
        ) wa_agg ON wa_agg.service_id = s.id
        LEFT JOIN (
            SELECT customer_id, COUNT(*) AS prior_service_count
            FROM crmapp_service_management
            WHERE customer_id IS NOT NULL
            GROUP BY customer_id
        ) cust_hist ON cust_hist.customer_id = s.customer_id
        WHERE s.is_complaint = 0 AND s.contract_type IN ('One Time', 'AMC', 'Warranty')
        """,
    )

    lead_seg = fetch_df(
        conn,
        """
        SELECT primarycontact, MAX(NULLIF(TRIM(customersegment), '')) AS lead_segment
        FROM crmapp_lead_management
        WHERE primarycontact IS NOT NULL
        GROUP BY primarycontact
        """,
    )
    df = df.merge(lead_seg, on="primarycontact", how="left")
    df = df.merge(fb_latest, on="customer_id", how="left")

    df["branch_id"] = df["branch_id"].fillna(0).astype(int)
    df["customer_type"] = df["customer_type"].apply(lambda x: normalize_text(x, "Unknown"))
    df["designation_group"] = df["designation"].apply(normalize_designation)
    df["segment"] = df.apply(
        lambda r: normalize_text(r["segment"], normalize_text(r["lead_segment"], "Unknown")),
        axis=1,
    )
    df["property_type"] = df["property_type"].apply(lambda x: normalize_text(x, "Unknown"))
    df["city"] = df["customer_city"].apply(lambda x: normalize_text(x, "Unknown").title())
    df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0.0)
    df["is_gst"] = (df["gst_status"] == "GST").astype(int)
    df["has_feedback"] = df["has_feedback"].fillna(0).astype(int)
    df["target_is_amc_or_warranty"] = df["contract_type"].isin(["AMC", "Warranty"]).astype(int)

    drop_raw = ["designation", "primarycontact", "customer_city", "lead_segment"]
    return df.drop(columns=drop_raw)


def extract_lead_conversion(conn, fb_latest: pd.DataFrame) -> pd.DataFrame:
    """Lead-level dataset for XGBoost Model 3B (Lead Win / Conversion Propensity)."""
    df = fetch_df(
        conn,
        """
        SELECT
            l.id AS lead_id,
            l.branch_id,
            l.sourceoflead,
            l.customer_type,
            l.customersegment,
            l.state,
            l.city,
            l.typeoflead,
            l.stage,
            l.enquirydate,
            l.firstfollowupdate,
            c.id AS matched_customer_id,
            COALESCE(f_agg.followup_count, 0) AS followup_count,
            COALESCE(f_agg.close_win_count, 0) AS close_win_count,
            COALESCE(f_agg.close_loss_count, 0) AS close_loss_count,
            COALESCE(f_agg.done_pest_control_before, 0) AS done_pest_control_before,
            COALESCE(q_agg.quote_count, 0) AS quote_count,
            COALESCE(q_agg.max_quote_amount, 0) AS max_quote_amount,
            COALESCE(s_agg.service_count, 0) AS converted_service_count
        FROM crmapp_lead_management l
        LEFT JOIN crmapp_customer_details c ON c.primarycontact = l.primarycontact
        LEFT JOIN (
            SELECT
                lead_id,
                COUNT(*) AS followup_count,
                SUM(CASE WHEN order_status = 'Close Win' THEN 1 ELSE 0 END) AS close_win_count,
                SUM(CASE WHEN order_status = 'Close Loss' THEN 1 ELSE 0 END) AS close_loss_count,
                MAX(CASE WHEN LOWER(COALESCE(done_pest_control, '')) = 'yes' THEN 1 ELSE 0 END) AS done_pest_control_before
            FROM crmapp_main_followup
            GROUP BY lead_id
        ) f_agg ON f_agg.lead_id = l.id
        LEFT JOIN (
            SELECT
                customer_id,
                COUNT(*) AS quote_count,
                MAX(COALESCE(total_price_with_gst, total_price, total_charges, 0)) AS max_quote_amount
            FROM crmapp_quotation_management
            WHERE customer_id IS NOT NULL
            GROUP BY customer_id
        ) q_agg ON q_agg.customer_id = c.id
        LEFT JOIN (
            SELECT
                customer_id,
                COUNT(*) AS service_count
            FROM crmapp_service_management
            WHERE customer_id IS NOT NULL
            GROUP BY customer_id
        ) s_agg ON s_agg.customer_id = c.id
        """,
    )

    df = df.merge(fb_latest, left_on="matched_customer_id", right_on="customer_id", how="left")

    df["branch_id"] = df["branch_id"].fillna(0).astype(int)
    df["sourceoflead"] = df["sourceoflead"].apply(lambda x: normalize_text(x, "Unknown"))
    df["customer_type"] = df["customer_type"].apply(lambda x: normalize_text(x, "Unknown"))
    df["customersegment"] = df["customersegment"].apply(lambda x: normalize_text(x, "Unknown"))
    df["state"] = df["state"].apply(lambda x: normalize_text(x, "Unknown").title())
    df["city"] = df["city"].apply(lambda x: normalize_text(x, "Unknown").title())
    df["typeoflead_clean"] = df["typeoflead"].apply(normalize_lead_type)
    df["has_feedback"] = df["has_feedback"].fillna(0).astype(int)

    # Derive binary ground-truth target_won (1 = Won, 0 = Lost, NaN = Still Open/Pending)
    def label_lead(row) -> float | None:
        if row["converted_service_count"] > 0 or row["close_win_count"] > 0:
            return 1.0
        if row["close_loss_count"] > 0 or row["typeoflead_clean"] in ("Loss of Order", "Not Interested"):
            return 0.0
        return None

    df["target_won"] = df.apply(label_lead, axis=1)
    return df


def extract_amc_renewal_history(conn, fb_latest: pd.DataFrame) -> pd.DataFrame:
    """AMC contract + schedule + visit + feedback dataset (ready for renewal/churn training)."""
    df = fetch_df(
        conn,
        """
        SELECT
            a.id AS amc_id,
            a.contract_number,
            a.customer_id,
            a.service_id,
            a.branch_id,
            a.amc_type,
            a.start_date,
            a.end_date,
            a.frequency,
            a.total_amount,
            a.per_visit_amount,
            a.status,
            a.is_active,
            a.renewal_status,
            COALESCE(sch.planned_visits, 0) AS planned_visits,
            COALESCE(sch.completed_visits, 0) AS completed_visits,
            COALESCE(vis.total_visits, 0) AS total_visits,
            COALESCE(vis.allocated_visits, 0) AS allocated_visits,
            COALESCE(vis.cancelled_visits, 0) AS cancelled_visits,
            COALESCE(vis.complaint_visits, 0) AS complaint_visits,
            vis.last_visit_date,
            COALESCE(res.reschedule_count, 0) AS reschedule_count
        FROM amc_amccontract a
        LEFT JOIN (
            SELECT
                amc_id,
                COUNT(*) AS planned_visits,
                SUM(CASE WHEN is_completed = 1 THEN 1 ELSE 0 END) AS completed_visits
            FROM amc_amcserviceschedule
            GROUP BY amc_id
        ) sch ON sch.amc_id = a.id
        LEFT JOIN (
            SELECT
                amc_id,
                COUNT(*) AS total_visits,
                SUM(CASE WHEN allocation_status = 'ALLOCATED' THEN 1 ELSE 0 END) AS allocated_visits,
                SUM(CASE WHEN allocation_status = 'CANCELLED' THEN 1 ELSE 0 END) AS cancelled_visits,
                SUM(CASE WHEN has_complaint = 1 THEN 1 ELSE 0 END) AS complaint_visits,
                MAX(service_date) AS last_visit_date
            FROM amc_amcservicevisit
            GROUP BY amc_id
        ) vis ON vis.amc_id = a.id
        LEFT JOIN (
            SELECT service_id, COUNT(*) AS reschedule_count
            FROM crmapp_reschedule
            GROUP BY service_id
        ) res ON res.service_id = a.service_id
        """,
    )
    df = df.merge(fb_latest, on="customer_id", how="left")
    df["annual_frequency"] = df["frequency"].apply(parse_frequency_annual)
    df["schedule_completion_rate"] = (
        df["completed_visits"] / df["planned_visits"].replace(0, pd.NA)
    ).fillna(0.0).round(4)
    df["has_feedback"] = df["has_feedback"].fillna(0).astype(int)

    def derive_renewal_label(r) -> float | None:
        if r["renewal_status"] == "APPROVED":
            return 1.0
        if r["status"] == "Cancelled" or r["renewal_status"] in ("REJECTED", "NOT_RENEWED"):
            return 0.0
        return None

    df["target_renewed"] = df.apply(derive_renewal_label, axis=1)
    return df


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = get_mysql_connection()
    try:
        catalog = extract_catalog(conn)
        fb_latest = extract_feedback_summary(conn)
        clusters = extract_customer_clusters(conn, fb_latest)
        baskets = extract_service_baskets(conn, catalog)
        upsell = extract_service_upsell(conn, fb_latest)
        leads = extract_lead_conversion(conn, fb_latest)
        amc_hist = extract_amc_renewal_history(conn, fb_latest)

        outputs = {
            "catalog_products.csv": catalog,
            "customer_feedback_latest.csv": fb_latest,
            "customer_clusters.csv": clusters,
            "service_baskets.csv": baskets,
            "service_upsell.csv": upsell,
            "lead_conversion.csv": leads,
            "amc_renewal_history.csv": amc_hist,
        }
        print("=== Extracted Training Data into ml/data/ ===")
        for fname, frame in outputs.items():
            out_path = DATA_DIR / fname
            frame.to_csv(out_path, index=False, encoding="utf-8")
            print(f"  {fname}: {len(frame)} rows, {len(frame.columns)} cols")

        labeled_leads = leads["target_won"].dropna()
        print(
            f"Lead conversion labels -> Won(1): {int((labeled_leads == 1).sum())}, "
            f"Lost(0): {int((labeled_leads == 0).sum())}, "
            f"Open(unlabeled): {int(leads['target_won'].isna().sum())}"
        )
        print(
            f"Service upsell labels -> AMC/Warranty(1): {int((upsell['target_is_amc_or_warranty'] == 1).sum())}, "
            f"One Time(0): {int((upsell['target_is_amc_or_warranty'] == 0).sum())}"
        )
        labeled_amc = amc_hist["target_renewed"].dropna()
        print(
            f"AMC renewal labels -> Renewed(1): {int((labeled_amc == 1).sum())}, "
            f"Churned/Cancelled(0): {int((labeled_amc == 0).sum())}, "
            f"Pending/Active: {int(amc_hist['target_renewed'].isna().sum())}"
        )
    finally:
        conn.close()


if __name__ == "__main__":
    main()
