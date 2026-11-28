import os
import django
from collections import defaultdict

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "crm.settings")
django.setup()

from crmapp.product_intelligence.adapters.seva.service import SevaServiceAdapter
from crmapp.product_intelligence.adapters.seva.service_catalog import SevaServiceCatalogAdapter
from crmapp.product_intelligence.cross_selling.cross_sell_ml import CrossSellMLEngine
from crmapp.product_intelligence.hybrid_recommendation_system.collaborative_filtering.item_based_cf import ItemBasedCollaborativeFiltering

SOURCE = "seva"
K = 5

history_adapter = SevaServiceAdapter()
catalog_adapter = SevaServiceCatalogAdapter()
catalogue = {
    str(x["product_key"]): x
    for x in catalog_adapter.get_universal_services()
    if x.get("product_key") and str(x.get("source_crm", "")).lower() == SOURCE
}
records = [
    r for r in history_adapter.get_universal_service_products()
    if str(r.get("source_crm", "")).lower() == SOURCE
    and r.get("customer_id") is not None
    and r.get("transaction_id") is not None
    and r.get("product_key")
    and str(r["product_key"]) in catalogue
]

customer_products = defaultdict(set)
for r in records:
    customer_products[str(r["customer_id"])].add(str(r["product_key"]))

models = ("FP-Growth", "Collaborative Filtering", "Hybrid")
stats = {
    name: {"queries": 0, "hits": 0, "recommended": 0}
    for name in models
}

for customer_id, product_keys in sorted(customer_products.items()):
    if len(product_keys) < 2:
        continue

    for target in sorted(product_keys):
        query_keys = product_keys - {target}
        train_records = [
            r for r in records
            if not (
                str(r["customer_id"]) == customer_id
                and str(r["product_key"]) == target
            )
        ]

        fp = CrossSellMLEngine()
        cf = ItemBasedCollaborativeFiltering()
        fp.fit(train_records, source_crm=SOURCE)
        cf.fit(train_records, source_crm=SOURCE)

        fp_results = [
            x for x in fp.recommend(query_keys, limit=K)
            if str(x.get("product_key")) in catalogue
            and str(x.get("product_key")) not in query_keys
        ]
        cf_results = [
            x for x in cf.recommend(query_keys, limit=K)
            if str(x.get("product_key")) in catalogue
            and str(x.get("product_key")) not in query_keys
        ]

        merged = {}
        for item in fp_results:
            key = str(item.get("product_key"))
            merged.setdefault(key, {})["fp_growth"] = item
        for item in cf_results:
            key = str(item.get("product_key"))
            merged.setdefault(key, {})["collaborative_filtering"] = item

        hybrid_results = [
            (key, evidence) for key, evidence in merged.items()
        ]
        hybrid_results.sort(
            key=lambda pair: (
                bool(pair[1].get("fp_growth"))
                and bool(pair[1].get("collaborative_filtering")),
                pair[1].get("fp_growth", {}).get("confidence", 0),
                pair[1].get("fp_growth", {}).get("lift", 0),
                pair[1].get("collaborative_filtering", {}).get("similarity", 0),
            ),
            reverse=True,
        )

        predictions = {
            "FP-Growth": [str(x["product_key"]) for x in fp_results[:K]],
            "Collaborative Filtering": [str(x["product_key"]) for x in cf_results[:K]],
            "Hybrid": [key for key, _ in hybrid_results[:K]],
        }

        for name, items in predictions.items():
            stats[name]["queries"] += 1
            stats[name]["recommended"] += len(items)
            if target in items:
                stats[name]["hits"] += 1

print("\n========== SERVICE LEAVE-ONE-OUT EVALUATION ==========")
print(f"Source CRM: {SOURCE}")
print(f"Eligible customers: {sum(len(v) >= 2 for v in customer_products.values())}")
print(f"Total evaluation queries: {stats['Hybrid']['queries']}")
print(f"Service history records: {len(records)}")
print(f"Catalogue services: {len(catalogue)}")
print(f"Top-K: {K}")

for name in models:
    s = stats[name]
    q, hits, recommended = s["queries"], s["hits"], s["recommended"]
    precision = hits / (q * K) if q else 0
    recall = hits / q if q else 0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0
    hit_rate = hits / q if q else 0
    print(f"\n{name}")
    print(f"  Hits: {hits}/{q}")
    print(f"  Precision@{K}: {precision:.4f}")
    print(f"  Recall@{K}: {recall:.4f}")
    print(f"  Hit Rate@{K}: {hit_rate:.4f}")
    print(f"  F1@{K}: {f1:.4f}")
    print(f"  Recommended items: {recommended}")

print("\nNote: Leave-one-service-out is a diagnostic evaluation.")
print("Repeated queries from the same customer are correlated; results are not a production accuracy guarantee.")
