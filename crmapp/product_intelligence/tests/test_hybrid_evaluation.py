from unittest import TestCase

from crmapp.product_intelligence.hybrid_recommendation_system.hybrid_evaluation import (
    evaluate_hybrid_cross_sell,
)


class HybridEvaluationTests(TestCase):

    def make_records(self, customers=8, baskets=5):
        records = []
        patterns = [
            ["A", "B"],
            ["A", "C"],
            ["A", "D"],
            ["B", "C"],
            ["A", "B"],
        ]

        for customer_num in range(1, customers + 1):
            for basket_num in range(1, baskets + 1):
                products = patterns[(basket_num - 1) % len(patterns)]
                for product in products:
                    records.append({
                        "source_crm": "demo_crm",
                        "customer_id": f"customer_{customer_num}",
                        "service_id": f"service_{customer_num}_{basket_num}",
                        "product_id": product,
                        "source_product_id": product,
                        "product_key": f"demo_crm:{product}",
                    })
        return records

    def test_all_three_models_return_metrics(self):
        result = evaluate_hybrid_cross_sell(
            self.make_records(),
            source_crm="demo_crm",
            test_size=0.20,
            random_state=42,
            k=3,
            min_support=0.01,
            min_confidence=0.10,
            min_lift=0.0,
        )

        self.assertEqual(
            result["evaluation_protocol"],
            "warm_start_customer_basket_holdout",
        )
        self.assertIn("fp_growth", result["results"])
        self.assertIn("collaborative_filtering", result["results"])
        self.assertIn("hybrid", result["results"])

        for metrics in result["results"].values():
            self.assertIn("precision_at_3", metrics)
            self.assertIn("recall_at_3", metrics)
            self.assertIn("hit_rate_at_3", metrics)
            self.assertIn("f1_at_3", metrics)

    def test_test_size_controls_held_out_baskets(self):
        result_20 = evaluate_hybrid_cross_sell(
            self.make_records(baskets=10),
            source_crm="demo_crm",
            test_size=0.20,
            random_state=42,
            k=3,
            min_support=0.01,
            min_confidence=0.10,
            min_lift=0.0,
        )
        result_30 = evaluate_hybrid_cross_sell(
            self.make_records(baskets=10),
            source_crm="demo_crm",
            test_size=0.30,
            random_state=42,
            k=3,
            min_support=0.01,
            min_confidence=0.10,
            min_lift=0.0,
        )

        self.assertEqual(result_20["test_baskets"], 16)
        self.assertEqual(result_30["test_baskets"], 24)

    def test_crm_isolation(self):
        records = self.make_records()
        other_crm_records = self.make_records()

        for record in other_crm_records:
            record["source_crm"] = "other_crm"
            record["customer_id"] = "other_" + record["customer_id"]
            record["service_id"] = "other_" + record["service_id"]
            record["product_key"] = "other_crm:" + record["product_id"]

        result = evaluate_hybrid_cross_sell(
            records + other_crm_records,
            source_crm="demo_crm",
            test_size=0.20,
            random_state=42,
            k=3,
            min_support=0.01,
            min_confidence=0.10,
            min_lift=0.0,
        )

        self.assertEqual(result["training_customers"], 8)
        self.assertEqual(result["test_customers"], 8)

    def test_mixed_crm_requires_source_crm(self):
        records = self.make_records()
        other = self.make_records()

        for record in other:
            record["source_crm"] = "other_crm"
            record["customer_id"] = "other_" + record["customer_id"]
            record["service_id"] = "other_" + record["service_id"]
            record["product_key"] = "other_crm:" + record["product_id"]

        with self.assertRaises(ValueError):
            evaluate_hybrid_cross_sell(records + other)

    def test_insufficient_repeat_basket_history(self):
        records = self.make_records(customers=4, baskets=1)

        with self.assertRaises(ValueError):
            evaluate_hybrid_cross_sell(
                records,
                source_crm="demo_crm",
            )

