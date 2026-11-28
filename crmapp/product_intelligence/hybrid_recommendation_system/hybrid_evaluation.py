"""Warm-start evaluation for FP-Growth, Item-Based CF and hybrid cross-selling."""

from collections import defaultdict
import random

from crmapp.product_intelligence.cross_selling.cross_sell_ml import (
    CrossSellMLEngine,
)
from crmapp.product_intelligence.hybrid_recommendation_system.collaborative_filtering.item_based_cf import (
    ItemBasedCollaborativeFiltering,
)
from crmapp.product_intelligence.recommendations.scoring_engine import (
    ProductScoringEngine,
)


def _normalise_records(purchase_records, source_crm=None):
    records = []

    for original in purchase_records:
        if not isinstance(original, dict):
            continue

        record = dict(original)
        crm = str(
            record.get("source_crm") or source_crm or ""
        ).strip().lower()

        if not crm:
            continue

        if source_crm is not None and crm != str(source_crm).strip().lower():
            continue

        record["source_crm"] = crm

        customer_key = CrossSellMLEngine._customer_key(record, crm)
        basket_key = CrossSellMLEngine._basket_key(record, crm)
        product_key = CrossSellMLEngine._product_key(record, crm)

        if customer_key is None or basket_key is None or product_key is None:
            continue

        if ":" in product_key:
            if product_key.split(":", 1)[0].strip().lower() != crm:
                continue

        records.append(record)

    return records


def _metrics(query_results, k):
    hits = sum(
        1 for result in query_results
        if result["target"] in result["recommendations"][:k]
    )
    query_count = len(query_results)
    recommended_count = sum(
        min(len(result["recommendations"]), k)
        for result in query_results
    )

    precision = hits / (query_count * k) if query_count else 0.0
    recall = hits / query_count if query_count else 0.0
    hit_rate = recall
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision + recall else 0.0
    )

    return {
        f"precision_at_{k}": round(precision, 4),
        f"recall_at_{k}": round(recall, 4),
        f"hit_rate_at_{k}": round(hit_rate, 4),
        f"f1_at_{k}": round(f1, 4),
        "successful_hits": hits,
        "recommended_items": recommended_count,
    }


def _rank_candidates(candidates, scoring_engine, limit):
    if not candidates:
        return []

    # Only FP-Growth and CF numerical evidence is included.
    # Other production bonuses are deliberately excluded.
    ranked = scoring_engine.score_candidates(
        candidates=candidates,
        customer_features=[],
    )

    return [
        item["product_key"]
        for item in ranked[:limit]
    ]


def evaluate_hybrid_cross_sell(
    purchase_records,
    test_size=0.20,
    random_state=42,
    k=5,
    min_support=0.002,
    min_confidence=0.20,
    min_lift=1.0,
    source_crm=None,
):
    """Compare FP-Growth, CF and hybrid ranking on warm-start test baskets.

    For each customer with at least two multi-product baskets, one basket
    is held out. The customer's other transactions remain in training.

    A target is evaluated only when it was not already purchased by that
    customer in the training history.
    """
    if not 0 < test_size < 1:
        raise ValueError("test_size must be between 0 and 1.")

    if k < 1:
        raise ValueError("k must be at least 1.")

    records = _normalise_records(purchase_records, source_crm)

    crm_values = {record["source_crm"] for record in records}
    if source_crm is None:
        if len(crm_values) != 1:
            raise ValueError(
                "Specify source_crm when evaluating mixed-CRM or empty data."
            )
        selected_crm = next(iter(crm_values))
    else:
        selected_crm = str(source_crm).strip().lower()

    baskets = defaultdict(set)
    records_by_basket = defaultdict(list)
    customer_by_basket = {}

    for record in records:
        basket_key = CrossSellMLEngine._basket_key(
            record, record["source_crm"]
        )
        customer_key = CrossSellMLEngine._customer_key(
            record, record["source_crm"]
        )
        product_key = CrossSellMLEngine._product_key(
            record, record["source_crm"]
        )

        previous = customer_by_basket.get(basket_key)
        if previous is not None and previous != customer_key:
            raise ValueError(
                "A transaction basket contains inconsistent customer identities."
            )

        customer_by_basket[basket_key] = customer_key
        baskets[basket_key].add(product_key)
        records_by_basket[basket_key].append(record)

    customer_baskets = defaultdict(list)

    for basket_key, products in baskets.items():
        if len(products) >= 2:
            customer_baskets[customer_by_basket[basket_key]].append(
                basket_key
            )

    eligible_customers = {
        customer: basket_ids
        for customer, basket_ids in customer_baskets.items()
        if len(basket_ids) >= 2
    }

    if not eligible_customers:
        raise ValueError(
            "Warm-start evaluation requires customers with at least "
            "two multi-product transaction baskets."
        )

    rng = random.Random(random_state)
    test_baskets = set()

    for basket_ids in eligible_customers.values():
        ordered_baskets = sorted(basket_ids)
        test_count = max(1, round(len(ordered_baskets) * test_size))
        test_count = min(test_count, len(ordered_baskets) - 1)

        test_baskets.update(
            rng.sample(ordered_baskets, test_count)
        )

    train_records = [
        record
        for basket_key, basket_records in records_by_basket.items()
        if basket_key not in test_baskets
        for record in basket_records
    ]

    if not train_records:
        raise ValueError("The training split is empty.")

    fp_model = CrossSellMLEngine(
        min_support=min_support,
        min_confidence=min_confidence,
        min_lift=min_lift,
    ).fit(train_records, source_crm=selected_crm)

    cf_model = ItemBasedCollaborativeFiltering().fit(
        train_records, source_crm=selected_crm
    )

    training_customer_products = defaultdict(set)

    for record in train_records:
        customer_key = CrossSellMLEngine._customer_key(
            record, record["source_crm"]
        )
        product_key = CrossSellMLEngine._product_key(
            record, record["source_crm"]
        )

        if customer_key and product_key:
            training_customer_products[customer_key].add(product_key)

    scoring_engine = ProductScoringEngine()
    query_results = []
    skipped_known_targets = 0

    for basket_key in sorted(test_baskets):
        customer_key = customer_by_basket[basket_key]
        products = sorted(baskets[basket_key])
        previously_purchased = training_customer_products.get(
            customer_key, set()
        )

        for target in products:
            if target in previously_purchased:
                skipped_known_targets += 1
                continue

            context = [
                product for product in products
                if product != target
            ]

            fp_predictions = fp_model.recommend(context, limit=k)
            cf_predictions = cf_model.recommend(
                purchased_product_keys=context,
                limit=k,
            )

            fp_candidates = {}
            cf_candidates = {}
            hybrid_candidates = {}

            def base_candidate(product_key):
                return {
                    "product_key": product_key,
                    "candidate_type": "CROSS_SELL",
                    "co_occurrence_count": 0,
                    "source_products": [],
                    "quotation_interest": False,
                }

            for prediction in fp_predictions:
                key = prediction["product_key"]
                candidate = base_candidate(key)
                candidate.update({
                    "ml_support": prediction["support"],
                    "ml_confidence": prediction["confidence"],
                    "ml_lift": prediction["lift"],
                })
                fp_candidates[key] = candidate
                hybrid_candidates[key] = dict(candidate)

            for prediction in cf_predictions:
                key = prediction["product_key"]
                candidate = base_candidate(key)
                candidate.update({
                    "cf_similarity": prediction["similarity"],
                    "cf_score": prediction["score"],
                    "cf_supporting_customer_count": (
                        prediction["supporting_customer_count"]
                    ),
                })
                cf_candidates[key] = candidate

                if key in hybrid_candidates:
                    hybrid_candidates[key].update(candidate)
                else:
                    hybrid_candidates[key] = dict(candidate)

            query_results.append({
                "target": target,
                "recommendations": {
                    "fp_growth": _rank_candidates(
                        list(fp_candidates.values()),
                        scoring_engine,
                        k,
                    ),
                    "collaborative_filtering": _rank_candidates(
                        list(cf_candidates.values()),
                        scoring_engine,
                        k,
                    ),
                    "hybrid": _rank_candidates(
                        list(hybrid_candidates.values()),
                        scoring_engine,
                        k,
                    ),
                },
            })

    if not query_results:
        raise ValueError(
            "No eligible unseen-product evaluation queries were generated. "
            "More repeat-customer purchase history is required."
        )

    results = {}

    for model_name in (
        "fp_growth",
        "collaborative_filtering",
        "hybrid",
    ):
        model_queries = [
            {
                "target": query["target"],
                "recommendations": query["recommendations"][model_name],
            }
            for query in query_results
        ]
        results[model_name] = _metrics(model_queries, k)

    return {
        "evaluation_protocol": "warm_start_customer_basket_holdout",
        "independent_customer_validation": False,
        "training_records": len(train_records),
        "training_customers": len(training_customer_products),
        "training_baskets": fp_model.training_basket_count_,
        "training_products_fp_growth": fp_model.training_product_count_,
        "training_products_cf": cf_model.training_product_count_,
        "test_customers": len(test_baskets),
        "test_baskets": len(test_baskets),
        "evaluation_queries": len(query_results),
        "skipped_targets_already_purchased": skipped_known_targets,
        "learned_fp_growth_rules": len(fp_model.rules_),
        "k": k,
        "results": results,
        "warning": (
            "Warm-start evaluation only. Results apply to customers with "
            "previous purchase history, not completely new customers."
        ),
        "metric_note": (
            "Each query has one held-out target; therefore Recall@K equals "
            "Hit Rate@K. Precision@K = hits / (queries * K)."
        ),
    }
