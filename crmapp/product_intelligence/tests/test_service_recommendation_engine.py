from unittest.mock import Mock

from django.test import SimpleTestCase

from crmapp.product_intelligence.recommendations.service_recommendation_engine import (
    ServiceRecommendationEngine,
)


class ServiceRecommendationEngineTests(SimpleTestCase):

    def setUp(self):
        self.service_a = {
            "source_crm": "seva",
            "product_key": "seva:101",
            "service_id": 101,
            "service_name": "Termite Treatment",
        }
        self.service_b = {
            "source_crm": "seva",
            "product_key": "seva:102",
            "service_id": 102,
            "service_name": "Rodent Control",
        }

        self.catalog = Mock()
        self.catalog.get_universal_services.return_value = [
            self.service_a,
            self.service_b,
        ]

        self.history = Mock()
        self.history.get_universal_service_products.return_value = [
            {
                "source_crm": "seva",
                "customer_id": 1,
                "transaction_id": 10,
                "product_key": "seva:101",
            },
            {
                "source_crm": "seva",
                "customer_id": 2,
                "transaction_id": 11,
                "product_key": "seva:102",
            },
        ]

        self.fp = Mock()
        self.cf = Mock()

        self.engine = ServiceRecommendationEngine(
            source_crm="seva",
            history_adapter=self.history,
            catalog_adapter=self.catalog,
            fp_growth_model=self.fp,
            collaborative_model=self.cf,
        )

    def test_existing_customer_gets_merged_hybrid_recommendations(self):
        self.fp.recommend.return_value = [{
            "product_key": "seva:102",
            "confidence": 0.8,
            "lift": 1.5,
        }]
        self.cf.recommend.return_value = [{
            "product_key": "seva:102",
            "similarity": 0.7,
            "score": 0.7,
        }]

        results = self.engine.recommend(customer_id=1)

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["product_key"], "seva:102")
        self.assertEqual(
            results[0]["recommendation_type"],
            "HYBRID_ML_CROSS_SELL",
        )
        self.assertIn("fp_growth", results[0])
        self.assertIn("collaborative_filtering", results[0])

    def test_purchased_service_is_not_recommended(self):
        self.fp.recommend.return_value = [{
            "product_key": "seva:101",
            "confidence": 0.9,
            "lift": 2.0,
        }]
        self.cf.recommend.return_value = []

        results = self.engine.recommend(customer_id=1)

        self.assertNotIn(
            "seva:101",
            [item["product_key"] for item in results],
        )

    def test_cold_start_gets_popular_service_suggestions(self):
        results = self.engine.recommend(customer_id=99)

        self.assertTrue(results)
        self.assertEqual(
            results[0]["recommendation_type"],
            "POPULAR_SERVICE_COLD_START",
        )
        self.fp.fit.assert_not_called()
        self.cf.fit.assert_not_called()

    def test_services_outside_catalogue_are_excluded(self):
        self.history.get_universal_service_products.return_value.append({
            "source_crm": "seva",
            "customer_id": 1,
            "transaction_id": 12,
            "product_key": "seva:999",
        })

        self.fp.recommend.return_value = [{
            "product_key": "seva:999",
            "confidence": 0.9,
            "lift": 2.0,
        }]
        self.cf.recommend.return_value = []

        results = self.engine.recommend(customer_id=1)

        self.assertNotIn(
            "seva:999",
            [item["product_key"] for item in results],
        )
