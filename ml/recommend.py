"""Unified 3-Algorithm Catalog-First Recommendation Engine for Seva Facility Services.

Combines:
  1. K-Means Clustering (cold-start facility/account grouping)
  2. FP-Growth Association Rules (cross-sell add-ons strictly from crmapp_product)
  3. XGBoost Classifiers (AMC/tier upsell propensity & lead conversion score)
  4. Friction & ServiceFeedback (q1-q9) live rule layer (works immediately with 0 feedback rows)
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

import joblib
import pandas as pd

from db_config import get_mysql_connection
from extract_training_data import normalize_designation, normalize_text

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
ARTIFACT_DIR = BASE_DIR / "artifacts"

# Keyword mapping from ServiceFeedback Q8/Q9 choices -> catalog product_name search terms
FEEDBACK_PEST_TO_KEYWORDS = {
    "cockroaches": ["cockroach"],
    "rodents_rats": ["rodent", "rat", "bait station"],
    "termites": ["termite"],
    "bedbugs": ["bedbug", "bed bug"],
    "mosquitoes_flies": ["mosquito", "fly", "flying insect"],
    "stored_grain_pests": ["fumigation", "cocoon", "hermetic", "silo"],
}

FEEDBACK_AREA_TO_KEYWORDS = {
    "kitchen_pantry": ["cockroach", "fly catcher", "green drain"],
    "warehouse_godown": ["fumigation", "rodent", "bait station", "fly catcher"],
    "society_common_area": ["mosquito", "drainage", "rodent", "general pest"],
    "doors_entry_seals": ["raxit", "seal", "rodexit", "rodent"],
}


class SevaRecommender:
    def __init__(self) -> None:
        self.catalog = pd.read_csv(DATA_DIR / "catalog_products.csv").drop_duplicates(
            subset=["product_name"], keep="first"
        )
        self.kmeans_bundle = joblib.load(ARTIFACT_DIR / "kmeans_pipeline.joblib")
        with open(ARTIFACT_DIR / "cluster_profiles.json", "r", encoding="utf-8") as f:
            self.cluster_profiles = json.load(f)
        self.rules = pd.read_csv(ARTIFACT_DIR / "fpgrowth_rules.csv")
        self.popularity = pd.read_csv(ARTIFACT_DIR / "product_popularity.csv")
        self.upsell_bundle = joblib.load(ARTIFACT_DIR / "xgb_upsell_model.joblib")
        self.lead_bundle = joblib.load(ARTIFACT_DIR / "xgb_lead_model.joblib")

        self.valid_names = set(self.catalog["product_name"])
        self.catalog_by_name = self.catalog.set_index("product_name").to_dict("index")

    def _branch_allows_product(self, product_name: str, branch_id: int | None) -> bool:
        if not branch_id or product_name not in self.catalog_by_name:
            return True
        raw_branches = str(self.catalog_by_name[product_name].get("observed_branch_ids", "") or "")
        if not raw_branches or raw_branches == "nan":
            return True
        allowed = {b.strip() for b in raw_branches.split(",") if b.strip()}
        return str(int(branch_id)) in allowed

    def predict_cluster(self, profile: dict[str, Any]) -> dict[str, Any]:
        freq_cities = set(self.kmeans_bundle["frequent_cities"])
        freq_states = set(self.kmeans_bundle["frequent_states"])
        freq_postals = set(self.kmeans_bundle["frequent_postals"])

        city = normalize_text(profile.get("city"), "Unknown").title()
        state = normalize_text(profile.get("state"), "Unknown").title()
        postal = re.sub(r"\D", "", str(profile.get("postal") or ""))[:3] or "000"

        row = pd.DataFrame(
            [
                {
                    "branch_str": str(int(profile.get("branch_id") or 0)),
                    "customer_type": normalize_text(profile.get("customer_type"), "Unknown"),
                    "designation_group": normalize_designation(profile.get("designation")),
                    "segment": normalize_text(profile.get("segment"), "Unknown"),
                    "city_clean": city if city in freq_cities else "Other",
                    "state_clean": state if state in freq_states else "Other",
                    "postal_clean": postal if postal in freq_postals else "Other",
                    "has_org_contacts": int(bool(profile.get("has_org_contacts", 0))),
                }
            ]
        )
        X = self.kmeans_bundle["preprocessor"].transform(
            row[self.kmeans_bundle["cat_cols"] + self.kmeans_bundle["num_cols"]]
        )
        cid = int(self.kmeans_bundle["model"].predict(X)[0])
        return self.cluster_profiles[str(cid)]

    def score_upsell_propensity(self, features: dict[str, Any]) -> float:
        row = {}
        for c in self.upsell_bundle["cat_cols"]:
            row[c] = str(features.get(c, "Unknown"))
        for n in self.upsell_bundle["num_cols"]:
            val = features.get(n, 0)
            row[n] = 0 if val is None else val
        X = pd.DataFrame([row])
        return round(float(self.upsell_bundle["pipeline"].predict_proba(X)[0][1]), 4)

    def score_lead_conversion(self, features: dict[str, Any]) -> float:
        row = {}
        for c in self.lead_bundle["cat_cols"]:
            row[c] = str(features.get(c, "Unknown"))
        for n in self.lead_bundle["num_cols"]:
            val = features.get(n, 0)
            row[n] = 0 if val is None else val
        X = pd.DataFrame([row])
        return round(float(self.lead_bundle["pipeline"].predict_proba(X)[0][1]), 4)

    def get_cross_sell_items(
        self,
        owned_products: list[str],
        branch_id: int | None,
        cluster_profile: dict[str, Any],
        feedback: dict[str, Any] | None = None,
        max_items: int = 8,
        min_cluster_orders: int = 10,
    ) -> list[dict[str, Any]]:
        owned_set = set(owned_products)
        owned_low = " | ".join(x.lower() for x in owned_products)
        has_occupied_pest_history = any(
            k in owned_low
            for k in ("bedbug", "cockroach", "rodent", "general pest", "mosquito", "spider", "fly")
        )
        has_pre_construction_termite = "pre construction" in owned_low or "pre-construction" in owned_low

        def _lifecycle_allows(prod_name: str, from_feedback: bool = False) -> bool:
            low = prod_name.lower()
            if has_occupied_pest_history and ("pre construction" in low or "pre-construction" in low):
                return False
            if not from_feedback and has_pre_construction_termite and "post construction" in low:
                return False
            return True

        candidates: dict[str, dict[str, Any]] = {}

        # 1) Strong FP-Growth rules triggered by owned products
        if owned_set and not self.rules.empty:
            for _, r in self.rules.iterrows():
                conf = float(r["confidence"])
                lift = float(r["lift"])
                if conf < 0.15 or lift < 1.1:
                    continue
                ants = set(str(r["antecedent_items"]).split(" | "))
                cons = str(r["consequent_item"])
                if cons in owned_set or cons not in self.valid_names:
                    continue
                if not self._branch_allows_product(cons, branch_id) or not _lifecycle_allows(cons):
                    continue
                if ants.issubset(owned_set):
                    score = 3.0 + conf * min(lift, 10.0)
                    reason = f"Paired with {', '.join(sorted(ants))} (conf={conf:.0%}, lift={lift:.2f})"
                    if cons not in candidates or score > candidates[cons]["score"]:
                        candidates[cons] = {
                            "product_id": int(self.catalog_by_name[cons]["product_id"]),
                            "product_name": cons,
                            "category": self.catalog_by_name[cons]["category"],
                            "source": "FP-Growth",
                            "score": round(score, 4),
                            "reason": reason,
                        }

        # 2) Direct ServiceFeedback Q8 (other pests) & Q9 (uncovered areas) catalog triggers
        if feedback:
            pest_tags = [p for p in (feedback.get("q8_other_pests") or []) if p != "none"]
            area_tags = [a for a in (feedback.get("q9_uncovered_areas") or []) if a != "none"]

            def match_keywords(tag: str, kw_list: list[str], source_label: str) -> None:
                for prod_name, meta in self.catalog_by_name.items():
                    if prod_name in owned_set:
                        continue
                    if not self._branch_allows_product(prod_name, branch_id) or not _lifecycle_allows(prod_name, from_feedback=True):
                        continue
                    low = prod_name.lower()
                    if any(kw in low for kw in kw_list):
                        pop_rows = self.popularity[self.popularity["product_name"] == prod_name]
                        pop_boost = float(pop_rows["tx_count"].sum()) * 0.01
                        score = 8.0 + min(pop_boost, 2.0)
                        reason = f"Feedback indicated '{tag}'"
                        if prod_name not in candidates or score > candidates[prod_name]["score"]:
                            candidates[prod_name] = {
                                "product_id": int(meta["product_id"]),
                                "product_name": prod_name,
                                "category": meta["category"],
                                "source": source_label,
                                "score": round(score, 4),
                                "reason": reason,
                            }

            for ptag in pest_tags:
                if ptag in FEEDBACK_PEST_TO_KEYWORDS:
                    match_keywords(ptag, FEEDBACK_PEST_TO_KEYWORDS[ptag], "ServiceFeedback (Q8 Pest)")
            for atag in area_tags:
                if atag in FEEDBACK_AREA_TO_KEYWORDS:
                    match_keywords(atag, FEEDBACK_AREA_TO_KEYWORDS[atag], "ServiceFeedback (Q9 Area)")

        # 3) Cluster peer recommendations when no direct rule/feedback matches exist (or cold-start)
        if not candidates:
            for item in cluster_profile.get("top_products", []):
                count = int(item.get("count", 0))
                if count < min_cluster_orders:
                    continue
                pname = item["product_name"]
                if pname in owned_set or pname not in self.valid_names:
                    continue
                if not self._branch_allows_product(pname, branch_id) or not _lifecycle_allows(pname):
                    continue
                candidates[pname] = {
                    "product_id": int(item["product_id"]),
                    "product_name": pname,
                    "category": item["category"],
                    "source": f"K-Means Cluster #{cluster_profile['cluster_id']}",
                    "score": round(0.5 + min(float(count) / 200.0, 0.9), 4),
                    "reason": f"Popular in cluster '{cluster_profile['label']}' ({count} orders)",
                }

        ranked = sorted(candidates.values(), key=lambda x: x["score"], reverse=True)
        return ranked[:max_items]

    def apply_friction_and_feedback_guardrails(
        self,
        base_upsell_prob: float,
        reschedule_count: int = 0,
        cancelled_visits: int = 0,
        complaint_count: int = 0,
        feedback: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Step 3 guardrail: adjust upsell aggressiveness when friction/feedback issues exist."""
        adjusted = base_upsell_prob
        churn_flags = []
        upsell_boost_reasons = []

        if reschedule_count >= 2:
            adjusted -= 0.15
            churn_flags.append(f"{reschedule_count} service reschedules")
        if cancelled_visits >= 1:
            adjusted -= 0.18
            churn_flags.append(f"{cancelled_visits} cancelled visit(s)")
        if complaint_count >= 1:
            adjusted -= 0.25
            churn_flags.append(f"{complaint_count} active/past complaint(s)")

        if feedback:
            q1 = feedback.get("q1_service_effectiveness")
            q2 = feedback.get("q2_arrival_schedule")
            q3 = feedback.get("q3_technician_conduct")
            q4 = feedback.get("q4_site_usage_changed")
            q5 = feedback.get("q5_plan_frequency_fit")
            q6 = feedback.get("q6_overall_satisfaction")
            q7 = feedback.get("q7_renewal_recommendation")

            if q1 in ("partially_worked", "did_not_work"):
                adjusted -= 0.20
                churn_flags.append(f"Feedback Q1 effectiveness: {q1}")
            if q2 in ("late", "rescheduled"):
                adjusted -= 0.10
                churn_flags.append(f"Feedback Q2 arrival: {q2}")
            if q3 is not None and int(q3) <= 2:
                adjusted -= 0.12
                churn_flags.append(f"Feedback Q3 low conduct rating ({q3}/5)")
            if q6 is not None and int(q6) <= 2:
                adjusted -= 0.20
                churn_flags.append(f"Feedback Q6 low satisfaction ({q6}/5)")
            if q7 is not None and int(q7) <= 6:
                adjusted -= 0.15
                churn_flags.append(f"Feedback Q7 Detractor NPS ({q7}/10)")

            if q5 == "too_light":
                adjusted += 0.20
                upsell_boost_reasons.append("Feedback Q5: current plan 'too_light' (needs higher frequency/AMC)")
            elif q5 == "too_heavy":
                adjusted -= 0.15
                churn_flags.append("Feedback Q5: current plan 'too_heavy' (avoid frequency upsell)")
            if q4 is True or q4 == 1:
                adjusted += 0.12
                upsell_boost_reasons.append("Feedback Q4: site storage/occupancy changed")
            if q1 == "worked_completely" and (q6 is None or int(q6) >= 4) and (q7 is None or int(q7) >= 9):
                adjusted += 0.10
                upsell_boost_reasons.append("High satisfaction & Promoter NPS")

        adjusted = round(max(0.01, min(0.99, adjusted)), 4)

        if churn_flags:
            action = "Service Recovery & Steady Maintenance Plan (hold aggressive upsell)"
        elif adjusted >= 0.60:
            action = "Strong Upsell Fit: Recommend Comprehensive AMC / Higher Visit Cadence"
        elif adjusted >= 0.35:
            action = "Moderate Upsell Fit: Pitch Multi-Visit / Standard AMC Upgrade"
        else:
            action = "Keep Entry / One-Time or Warranty Plan + Cross-Sell Add-Ons"

        return {
            "base_upsell_probability": base_upsell_prob,
            "adjusted_upsell_probability": adjusted,
            "recommended_upsell_action": action,
            "friction_churn_flags": churn_flags,
            "upsell_boost_reasons": upsell_boost_reasons,
        }

    def recommend_for_cold_start_lead(self, lead_profile: dict[str, Any]) -> dict[str, Any]:
        cluster_prof = self.predict_cluster(lead_profile)
        lead_win_prob = self.score_lead_conversion(
            {
                "branch_str": str(int(lead_profile.get("branch_id") or 0)),
                "sourceoflead": normalize_text(lead_profile.get("sourceoflead"), "Unknown"),
                "customer_type": normalize_text(lead_profile.get("customer_type"), "Unknown"),
                "customersegment": normalize_text(lead_profile.get("segment"), "Unknown"),
                "state": normalize_text(lead_profile.get("state"), "Unknown").title(),
                "city": normalize_text(lead_profile.get("city"), "Unknown").title(),
                "followup_count": int(lead_profile.get("followup_count", 0)),
                "done_pest_control_before": int(lead_profile.get("done_pest_control_before", 0)),
                "quote_count": int(lead_profile.get("quote_count", 0)),
                "max_quote_amount": float(lead_profile.get("max_quote_amount", 0.0)),
            }
        )
        upsell_prob = self.score_upsell_propensity(
            {
                "branch_str": str(int(lead_profile.get("branch_id") or 0)),
                "customer_type": normalize_text(lead_profile.get("customer_type"), "Unknown"),
                "designation_group": normalize_designation(lead_profile.get("designation")),
                "segment": normalize_text(lead_profile.get("segment"), "Unknown"),
                "property_type": normalize_text(lead_profile.get("property_type"), "Unknown"),
                "city": normalize_text(lead_profile.get("city"), "Unknown").title(),
                "cluster_id": str(cluster_prof["cluster_id"]),
                "amount": float(lead_profile.get("estimated_budget", cluster_prof["median_service_amount"])),
                "is_gst": 1 if lead_profile.get("customer_type") == "Organization" else 0,
                "product_count": 1,
                "has_fumigation": 0,
                "has_product_sale": 0,
                "has_pest_control": 1,
                "reschedule_count": 0,
                "customer_total_services": 0,
            }
        )
        cross_sell = self.get_cross_sell_items(
            owned_products=lead_profile.get("interested_products", []),
            branch_id=lead_profile.get("branch_id"),
            cluster_profile=cluster_prof,
            feedback=None,
            top_n=5,
        )
        return {
            "mode": "cold_start_lead",
            "cluster": {
                "cluster_id": cluster_prof["cluster_id"],
                "label": cluster_prof["label"],
                "cluster_amc_rate": cluster_prof["amc_rate"],
            },
            "lead_win_probability": lead_win_prob,
            "upsell_assessment": self.apply_friction_and_feedback_guardrails(upsell_prob),
            "recommended_catalog_services": cross_sell,
        }

    def recommend_for_customer(
        self, customer_id: int, feedback_override: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        conn = get_mysql_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT id, branch_id, customer_type, designation, contactperson, or_name,
                       shifttopartycity, shifttopartystate, shifttopartypostal, fullname, primarycontact
                FROM crmapp_customer_details
                WHERE id = %s
                """,
                (customer_id,),
            )
            c_row = cur.fetchone()
            if not c_row:
                raise ValueError(f"Customer ID {customer_id} not found in crmdb.")

            (
                cid,
                branch_id,
                ctype,
                desig,
                cperson,
                or_name,
                city,
                state,
                postal,
                fullname,
                primarycontact,
            ) = c_row

            cur.execute(
                """
                SELECT DISTINCT p.product_name
                FROM crmapp_serviceproduct sp
                JOIN crmapp_service_management s ON s.id = sp.service_id
                JOIN crmapp_product p ON p.product_id = sp.product_id
                WHERE s.customer_id = %s
                UNION
                SELECT DISTINCT p.product_name
                FROM crmapp_quotation_management_selected_services qs
                JOIN crmapp_quotation_management q ON q.id = qs.quotation_management_id
                JOIN crmapp_product p ON p.product_id = qs.product_id
                WHERE q.customer_id = %s AND q.is_latest = 1
                """,
                (cid, cid),
            )
            owned_products = [r[0] for r in cur.fetchall()]

            cur.execute(
                """
                SELECT segment, property_type, contract_type,
                       COALESCE(total_price_with_gst, total_price, total_charges, 0),
                       gst_status
                FROM crmapp_service_management
                WHERE customer_id = %s
                ORDER BY id DESC
                """,
                (cid,),
            )
            svc_rows = cur.fetchall()
            latest_seg = svc_rows[0][0] if svc_rows else None
            latest_prop = svc_rows[0][1] if svc_rows else None
            latest_amt = float(svc_rows[0][3]) if svc_rows else 0.0
            is_gst = 1 if (svc_rows and svc_rows[0][4] == "GST") else 0

            if not latest_seg and primarycontact:
                cur.execute(
                    "SELECT customersegment FROM crmapp_lead_management WHERE primarycontact=%s LIMIT 1",
                    (primarycontact,),
                )
                lrow = cur.fetchone()
                if lrow:
                    latest_seg = lrow[0]

            cur.execute(
                """
                SELECT COUNT(*)
                FROM crmapp_reschedule r
                JOIN crmapp_service_management s ON s.id = r.service_id
                WHERE s.customer_id = %s
                """,
                (cid,),
            )
            reschedule_count = int(cur.fetchone()[0])

            cur.execute(
                """
                SELECT
                    SUM(CASE WHEN v.allocation_status = 'CANCELLED' THEN 1 ELSE 0 END),
                    SUM(CASE WHEN v.has_complaint = 1 THEN 1 ELSE 0 END)
                FROM amc_amcservicevisit v
                JOIN amc_amccontract a ON a.id = v.amc_id
                WHERE a.customer_id = %s
                """,
                (cid,),
            )
            vrow = cur.fetchone()
            cancelled_visits = int(vrow[0] or 0)
            complaint_count = int(vrow[1] or 0)

            feedback = feedback_override
            if feedback is None:
                cur.execute(
                    """
                    SELECT q1_service_effectiveness, q2_arrival_schedule, q3_technician_conduct,
                           q4_site_usage_changed, q5_plan_frequency_fit, q6_overall_satisfaction,
                           q7_renewal_recommendation, q8_other_pests, q9_uncovered_areas
                    FROM crmapp_service_feedback
                    WHERE customer_id = %s
                    ORDER BY submitted_at DESC, id DESC
                    LIMIT 1
                    """,
                    (cid,),
                )
                frow = cur.fetchone()
                if frow:
                    feedback = {
                        "q1_service_effectiveness": frow[0],
                        "q2_arrival_schedule": frow[1],
                        "q3_technician_conduct": frow[2],
                        "q4_site_usage_changed": bool(frow[3]) if frow[3] is not None else None,
                        "q5_plan_frequency_fit": frow[4],
                        "q6_overall_satisfaction": frow[5],
                        "q7_renewal_recommendation": frow[6],
                        "q8_other_pests": json.loads(frow[7]) if isinstance(frow[7], str) else (frow[7] or []),
                        "q9_uncovered_areas": json.loads(frow[8]) if isinstance(frow[8], str) else (frow[8] or []),
                    }
        finally:
            conn.close()

        cluster_prof = self.predict_cluster(
            {
                "branch_id": branch_id,
                "customer_type": ctype,
                "designation": desig,
                "segment": latest_seg,
                "city": city,
                "state": state,
                "postal": postal,
                "has_org_contacts": bool(cperson or or_name),
            }
        )

        has_purchase_history = bool(svc_rows or owned_products)

        upsell_assessment = None
        if has_purchase_history:
            upsell_prob = self.score_upsell_propensity(
                {
                    "branch_str": str(int(branch_id or 0)),
                    "customer_type": normalize_text(ctype, "Unknown"),
                    "designation_group": normalize_designation(desig),
                    "segment": normalize_text(latest_seg, "Unknown"),
                    "property_type": normalize_text(latest_prop, "Unknown"),
                    "city": normalize_text(city, "Unknown").title(),
                    "cluster_id": str(cluster_prof["cluster_id"]),
                    "amount": latest_amt,
                    "is_gst": is_gst,
                    "product_count": len(owned_products),
                    "has_fumigation": int(any(self.catalog_by_name.get(p, {}).get("category") == "Fumigation" for p in owned_products)),
                    "has_product_sale": int(any(self.catalog_by_name.get(p, {}).get("category") == "Product Sale" for p in owned_products)),
                    "has_pest_control": int(any(self.catalog_by_name.get(p, {}).get("category") == "Pest Control" for p in owned_products)),
                    "reschedule_count": reschedule_count,
                    "customer_total_services": len(svc_rows),
                }
            )
            upsell_assessment = self.apply_friction_and_feedback_guardrails(
                upsell_prob,
                reschedule_count=reschedule_count,
                cancelled_visits=cancelled_visits,
                complaint_count=complaint_count,
                feedback=feedback,
            )

        cross_sell = self.get_cross_sell_items(
            owned_products=owned_products,
            branch_id=branch_id,
            cluster_profile=cluster_prof,
            feedback=feedback,
        )

        return {
            "mode": "returning_customer" if has_purchase_history else "new_customer",
            "has_purchase_history": has_purchase_history,
            "customer": {"id": cid, "name": fullname, "branch_id": branch_id, "customer_type": ctype},
            "owned_catalog_items": owned_products,
            "cluster": {
                "cluster_id": cluster_prof["cluster_id"],
                "label": cluster_prof["label"],
                "cluster_amc_rate": cluster_prof["amc_rate"],
            },
            "upsell_assessment": upsell_assessment,
            "cross_sell_recommendations": cross_sell,
            "feedback_used": feedback is not None,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="Test Seva 3-Algorithm Recommender")
    parser.add_argument("--customer-id", type=int, help="Recommend for an existing crmdb customer ID")
    parser.add_argument("--cold-start-demo", action="store_true", help="Run cold-start new lead demo")
    parser.add_argument("--feedback-demo", action="store_true", help="Simulate customer feedback on customer_id")
    args = parser.parse_args()

    rec = SevaRecommender()

    if args.cold_start_demo:
        out = rec.recommend_for_cold_start_lead(
            {
                "branch_id": 1,
                "customer_type": "Individual",
                "segment": "Residential",
                "city": "Pune",
                "state": "Maharashtra",
                "postal": "411033",
                "sourceoflead": "Google",
                "interested_products": ["Cockroach Management Service"],
            }
        )
        print(json.dumps(out, indent=2))

    if args.customer_id:
        fb_sim = None
        if args.feedback_demo:
            fb_sim = {
                "q1_service_effectiveness": "worked_completely",
                "q2_arrival_schedule": "on_time",
                "q3_technician_conduct": 5,
                "q4_site_usage_changed": True,
                "q5_plan_frequency_fit": "too_light",
                "q6_overall_satisfaction": 5,
                "q7_renewal_recommendation": 9,
                "q8_other_pests": ["rodents_rats"],
                "q9_uncovered_areas": ["doors_entry_seals"],
            }
        out = rec.recommend_for_customer(args.customer_id, feedback_override=fb_sim)
        print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
