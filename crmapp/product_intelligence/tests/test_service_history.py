from django.test import SimpleTestCase

from crmapp.product_intelligence.recommendations.service_history import (
    ServiceHistoryProcessor,
)


class ServiceHistoryProcessorTests(SimpleTestCase):

    def setUp(self):
        self.processor = ServiceHistoryProcessor()

    def test_groups_history_by_customer(self):
        records = [
            {
                "customer_id": 1,
                "service_id": 101,
                "transaction_id": 101,
                "product_key": "seva:8",
                "product_name": "Rodent Management",
            },
            {
                "customer_id": 1,
                "service_id": 102,
                "transaction_id": 102,
                "product_key": "seva:9",
                "product_name": "General Pest Control",
            },
        ]

        result = self.processor.build_customer_history(records)

        self.assertEqual(len(result[1]), 2)
        self.assertEqual(result[1][0]["service_name"], "Rodent Management")

    def test_builds_transaction_baskets(self):
        records = [
            {"transaction_id": 101, "product_key": "seva:8"},
            {"transaction_id": 101, "product_key": "seva:9"},
            {"transaction_id": 102, "product_key": "seva:8"},
        ]

        result = self.processor.build_transaction_baskets(records)

        self.assertEqual(result[101], ["seva:8", "seva:9"])
        self.assertEqual(result[102], ["seva:8"])

    def test_ignores_incomplete_records(self):
        records = [
            {"customer_id": 1, "service_id": 101, "product_name": ""},
            {"customer_id": None, "service_id": 102, "product_name": "Service"},
        ]

        result = self.processor.build_customer_history(records)

        self.assertEqual(result, {})
