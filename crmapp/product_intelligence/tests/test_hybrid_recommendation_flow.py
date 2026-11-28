from unittest import TestCase
from unittest.mock import patch

from crmapp.product_intelligence.recommendations.recommendation_engine import (
    ProductRecommendationEngine,
)


class FakeProductAdapter:
    def get_universal_products(self):
        return [
            {
                "source_crm": "demo_a",
                "product_id": 1,
                "source_product_id": 1,
                "product_key": "demo_a:1",
                "product_name": "Purchased Product",
                "category": "A",
            },
            {
                "source_crm": "demo_a",
                "product_id": 2,
                "source_product_id": 2,
                "product_key": "demo_a:2",
                "product_name": "FP-Growth Product",
                "category": "B",
            },
            {
                "source_crm": "demo_a",
                "product_id": 3,
                "source_product_id": 3,
                "product_key": "demo_a:3",
                "product_name": "CF Product",
                "category": "C",
            },
            {
                "source_crm": "demo_a",
                "product_id": 4,
                "source_product_id": 4,
                "product_key": "demo_a:4",
                "product_name": "Hybrid Product",
                "category": "D",
            },
        ]


class FakeServiceAdapter:
    def get_universal_service_products(self):
        return [
            {
                "source_crm": "demo_a",
                "customer_id": 10,
                "product_id": 1,
                "source_product_id": 1,
                "product_key": "demo_a:1",
                "service_id": 100,
                "quantity": 1,
            }
        ]


class FakeQuotationAdapter:
    def get_universal_quotation_products(self):
        return []


class FakeAmcAdapter:
    def get_universal_amc_products(self):
        return []


class FakeEligibility:
    def is_eligible(self, product):
        return True


class TestHybridRecommendationFlow(TestCase):
    @patch(
        "crmapp.product_intelligence.recommendations."
        "recommendation_engine.ItemBasedCollaborativeFiltering"
    )
    @patch(
        "crmapp.product_intelligence.recommendations."
        "recommendation_engine.CrossSellMLEngine"
    )
    def test_fp_growth_cf_and_hybrid_evidence_reach_final_output(
        self, mock_fp_class, mock_cf_class
    ):
        mock_fp = mock_fp_class.return_value
        mock_cf = mock_cf_class.return_value

        mock_fp.recommend.return_value = [
            {
                "product_key": "demo_a:2",
                "support": 0.30,
                "confidence": 0.75,
                "lift": 1.50,
                "source_products": ["demo_a:1"],
            },
            {
                "product_key": "demo_a:4",
                "support": 0.25,
                "confidence": 0.65,
                "lift": 1.30,
                "source_products": ["demo_a:1"],
            },
        ]

        mock_cf.recommend.return_value = [
            {
                "product_key": "demo_a:3",
                "score": 0.70,
                "similarity": 0.70,
                "source_products": ["demo_a:1"],
                "supporting_customer_count": 3,
            },
            {
                "product_key": "demo_a:4",
                "score": 0.90,
                "similarity": 0.90,
                "source_products": ["demo_a:1"],
                "supporting_customer_count": 4,
            },
        ]

        engine = ProductRecommendationEngine(
            source_crm="demo_a",
            product_adapter=FakeProductAdapter(),
            service_adapter=FakeServiceAdapter(),
            quotation_adapter=FakeQuotationAdapter(),
            amc_adapter=FakeAmcAdapter(),
            eligibility=FakeEligibility(),
            allow_historical_cross_sell=False,
        )

        results = engine.recommend(customer_id=10)
        by_key = {item["product_key"]: item for item in results}

        self.assertIn("demo_a:2", by_key)
        self.assertIn("demo_a:3", by_key)
        self.assertIn("demo_a:4", by_key)

        self.assertEqual(
            by_key["demo_a:2"]["relationship_source"],
            "ML_ASSOCIATION",
        )
        self.assertEqual(
            by_key["demo_a:3"]["relationship_source"],
            "ITEM_BASED_CF",
        )
        self.assertEqual(
            by_key["demo_a:4"]["relationship_source"],
            "HYBRID_ML",
        )

        self.assertAlmostEqual(
            by_key["demo_a:4"]["ml_confidence"], 0.65
        )
        self.assertAlmostEqual(
            by_key["demo_a:4"]["cf_similarity"], 0.90
        )
        self.assertEqual(
            by_key["demo_a:4"]["cf_supporting_customer_count"], 4
        )

        self.assertNotIn("demo_a:1", by_key)

        mock_fp.fit.assert_called_once()
        mock_cf.fit.assert_called_once()


if __name__ == "__main__":
    import unittest
    unittest.main()
