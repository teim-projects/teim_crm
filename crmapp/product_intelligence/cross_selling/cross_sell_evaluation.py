"""Held-out evaluation for the CRM-independent FP-Growth cross-sell model."""

from collections import defaultdict

from sklearn.model_selection import train_test_split

from .cross_sell_ml import CrossSellMLEngine


def evaluate_cross_sell_model(
    purchase_records,
    test_size=0.20,
    random_state=42,
    k=5,
    evaluation_mode="customer_level",
    min_support=0.002,
    min_confidence=0.20,
    min_lift=1.0,
    source_crm=None,
):
    """Split customers first, train on their full transaction history, then test.

    Only genuine transaction-level baskets establish co-purchase evidence.
    Customer-level mode keeps all records for a customer on one side of the split.
    """
    if evaluation_mode not in {"customer_level", "basket_level_diagnostic"}:
        raise ValueError("Unsupported evaluation_mode.")
    if not 0 < test_size < 1:
        raise ValueError("test_size must be between 0 and 1.")
    if k < 1:
        raise ValueError("k must be at least 1.")

    records = []
    for original in purchase_records:
        if not isinstance(original, dict):
            continue

        record = dict(original)
        record_crm = record.get("source_crm")

        if source_crm is not None:
            requested_crm = str(source_crm).strip().lower()
            if record_crm is not None and str(record_crm).strip():
                if str(record_crm).strip().lower() != requested_crm:
                    continue
            else:
                record["source_crm"] = requested_crm

        records.append(record)

    baskets = defaultdict(set)
    records_by_basket = defaultdict(list)
    group_by_basket = {}
    records_by_group = defaultdict(list)

    for record in records:
        basket_key = CrossSellMLEngine._basket_key(record, source_crm)
        product_key = CrossSellMLEngine._product_key(record, source_crm)

        # Records without a real transaction ID cannot train or evaluate
        # co-purchase relationships.
        if basket_key is None or product_key is None:
            continue

        customer_key = CrossSellMLEngine._customer_key(record, source_crm)

        if evaluation_mode == "basket_level_diagnostic":
            group_key = ("diagnostic_basket", basket_key)
        elif customer_key is not None:
            group_key = ("customer",) + customer_key
        else:
            # Missing customer identity: isolate the transaction rather than
            # guessing that it belongs to another customer.
            group_key = ("anonymous_basket", basket_key)

        previous_group = group_by_basket.get(basket_key)
        if previous_group is not None and previous_group != group_key:
            raise ValueError(
                "A service/transaction basket contains inconsistent customer identities."
            )

        group_by_basket[basket_key] = group_key
        baskets[basket_key].add(product_key)
        records_by_basket[basket_key].append(record)
        records_by_group[group_key].append(record)

    eligible_baskets = {
        key: products for key, products in baskets.items()
        if len(products) >= 2
    }

    if len(eligible_baskets) < 2:
        raise ValueError(
            "At least two multi-product transaction baskets are required."
        )

    group_ids = list(records_by_group)
    if len(group_ids) < 2:
        raise ValueError(
            "At least two independent customer/basket groups are required."
        )

    train_groups, test_groups = train_test_split(
        group_ids,
        test_size=test_size,
        random_state=random_state,
        shuffle=True,
    )
    train_group_set = set(train_groups)
    test_group_set = set(test_groups)

    # Include single-product transactions from training customers too.
    train_records = [
        record
        for group in train_groups
        for record in records_by_group[group]
    ]

    test_ids = [
        basket_id
        for basket_id in eligible_baskets
        if group_by_basket[basket_id] in test_group_set
    ]

    if not test_ids:
        raise ValueError(
            "The held-out split contains no multi-product test baskets. "
            "Use more real multi-product data or try a different random_state; "
            "do not evaluate on training customers."
        )

    model = CrossSellMLEngine(
        min_support=min_support,
        min_confidence=min_confidence,
        min_lift=min_lift,
    )
    model.fit(train_records)

    hits = 0
    recommended_count = 0
    query_count = 0

    for basket_id in test_ids:
        products = sorted(eligible_baskets[basket_id])

        for target in products:
            context_products = [product for product in products if product != target]
            predictions = model.recommend(context_products, limit=k)
            recommended_keys = [
                prediction["product_key"] for prediction in predictions
            ]

            query_count += 1
            recommended_count += len(recommended_keys)
            if target in recommended_keys:
                hits += 1

    if query_count == 0:
        raise ValueError("No eligible held-out evaluation queries were generated.")

    precision_at_k = hits / (query_count * k)
    returned_item_precision = hits / recommended_count if recommended_count else 0.0
    recall_at_k = hits / query_count
    hit_rate_at_k = hits / query_count
    f1_at_k = (
        2 * precision_at_k * recall_at_k / (precision_at_k + recall_at_k)
        if precision_at_k + recall_at_k else 0.0
    )

    return {
        "algorithm": "FP-Growth Association Rules",
        "evaluation_mode": evaluation_mode,
        "independent_customer_validation": evaluation_mode == "customer_level",
        "min_support": min_support,
        "min_confidence": min_confidence,
        "min_lift": min_lift,
        "train_groups": len(train_groups),
        "test_groups": len(test_groups),
        "training_records": len(train_records),
        "training_baskets": model.training_basket_count_,
        "training_products": model.training_product_count_,
        "learned_rules": len(model.rules_),
        "train_baskets": sum(
            1 for basket_id in eligible_baskets
            if group_by_basket[basket_id] in train_group_set
        ),
        "test_baskets": len(test_ids),
        "evaluation_queries": query_count,
        f"precision_at_{k}": round(precision_at_k, 4),
        f"recall_at_{k}": round(recall_at_k, 4),
        f"hit_rate_at_{k}": round(hit_rate_at_k, 4),
        f"f1_at_{k}": round(f1_at_k, 4),
        "recommended_items": recommended_count,
        "successful_hits": hits,
        "precision_definition": "successful_hits / (evaluation_queries * K)",
        "returned_item_precision": round(returned_item_precision, 4),
        "warning": (
            "Small held-out sample: interpret metrics cautiously."
            if len(test_ids) < 10 else ""
        ) if evaluation_mode == "customer_level" else
        "Diagnostic only: basket-level split does not ensure customer independence.",
        "metric_note": (
            "Recall@K equals Hit Rate@K because each query has one held-out target. "
            "Returned-item precision uses only items actually returned."
        ),
    }


def evaluate_cross_sell_model_by_basket(
    purchase_records,
    test_size=0.20,
    random_state=42,
    k=5,
    min_support=0.005,
    min_confidence=0.20,
    min_lift=1.0,
    source_crm=None,
):
    """Run a basket-level diagnostic; not independent customer validation."""
    return evaluate_cross_sell_model(
        purchase_records,
        test_size=test_size,
        random_state=random_state,
        k=k,
        evaluation_mode="basket_level_diagnostic",
        min_support=min_support,
        min_confidence=min_confidence,
        min_lift=min_lift,
        source_crm=source_crm,
    )
