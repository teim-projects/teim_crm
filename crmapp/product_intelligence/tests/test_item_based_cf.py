from django.test import SimpleTestCase

from crmapp.product_intelligence.hybrid_recommendation_system.collaborative_filtering.item_based_cf import (
    ItemBasedCollaborativeFiltering,
)


class ItemBasedCollaborativeFilteringTests(SimpleTestCase):
    def setUp(self):
        self.records = [
            {"source_crm": "demo_a", "customer_id": 1, "product_id": 10},
            {"source_crm": "demo_a", "customer_id": 1, "product_id": 20},
            {"source_crm": "demo_a", "customer_id": 2, "product_id": 10},
            {"source_crm": "demo_a", "customer_id": 2, "product_id": 20},
            {"source_crm": "demo_a", "customer_id": 2, "product_id": 30},
            {"source_crm": "demo_a", "customer_id": 3, "product_id": 20},
            {"source_crm": "demo_a", "customer_id": 3, "product_id": 30},
            {"source_crm": "demo_b", "customer_id": 1, "product_id": 10},
        ]

    def test_crm_isolation(self):
        model = ItemBasedCollaborativeFiltering().fit(
            self.records, source_crm="demo_a"
        )
        self.assertEqual(model.training_customer_count_, 3)
        self.assertEqual(model.training_product_count_, 3)
        self.assertNotIn("demo_b:10", model.similarity_matrix_.columns)

    def test_duplicate_customer_product_interactions_are_deduplicated(self):
        records = self.records + [
            {"source_crm": "demo_a", "customer_id": 1, "product_id": 10},
            {"source_crm": "demo_a", "customer_id": 1, "product_id": 10},
        ]
        model = ItemBasedCollaborativeFiltering().fit(
            records, source_crm="demo_a"
        )
        self.assertEqual(
            model.similarity_matrix_.loc["demo_a:10", "demo_a:20"],
            ItemBasedCollaborativeFiltering().fit(
                self.records, source_crm="demo_a"
            ).similarity_matrix_.loc["demo_a:10", "demo_a:20"],
        )

    def test_empty_history_returns_no_recommendations(self):
        model = ItemBasedCollaborativeFiltering().fit(
            [], source_crm="demo_a"
        )
        self.assertEqual(model.recommend(["demo_a:10"]), [])

    def test_already_purchased_products_are_excluded(self):
        model = ItemBasedCollaborativeFiltering().fit(
            self.records, source_crm="demo_a"
        )
        results = model.recommend(["demo_a:10", "demo_a:20"])
        keys = {item["product_key"] for item in results}
        self.assertNotIn("demo_a:10", keys)
        self.assertNotIn("demo_a:20", keys)

    def test_recommendations_are_ranked_by_similarity(self):
        model = ItemBasedCollaborativeFiltering().fit(
            self.records, source_crm="demo_a"
        )
        results = model.recommend(["demo_a:10"])
        self.assertGreaterEqual(len(results), 2)
        self.assertEqual(results[0]["product_key"], "demo_a:20")
        self.assertGreater(
            results[0]["similarity"], results[1]["similarity"]
        )

    def test_records_without_identity_are_ignored(self):
        model = ItemBasedCollaborativeFiltering().fit(
            [
                {"source_crm": "demo_a", "product_id": 10},
                {"source_crm": "demo_a", "customer_id": 1},
                {"source_crm": "demo_a", "customer_id": 2},
            ],
            source_crm="demo_a",
        )
        self.assertEqual(model.training_customer_count_, 0)
        self.assertTrue(model.similarity_matrix_.empty)
