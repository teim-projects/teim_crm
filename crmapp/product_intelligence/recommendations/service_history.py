from collections import defaultdict


class ServiceHistoryProcessor:
    """
    Processes historical service transactions independently
    from the existing product recommendation engine.
    """

    def build_customer_history(self, records):
        customer_history = defaultdict(list)

        for record in records:
            customer_id = record.get("customer_id")
            service_id = record.get("service_id")
            service_name = record.get("product_name")

            if customer_id is None or service_id is None or not service_name:
                continue

            customer_history[customer_id].append({
                "service_id": service_id,
                "transaction_id": record.get("transaction_id"),
                "service_key": record.get("product_key"),
                "service_name": service_name,
                "category": record.get("category"),
                "service_date": record.get("service_date"),
                "contract_type": record.get("contract_type"),
                "quantity": record.get("quantity"),
                "price": record.get("price"),
            })

        return dict(customer_history)

    def build_transaction_baskets(self, records):
        baskets = defaultdict(set)

        for record in records:
            transaction_id = record.get("transaction_id")
            service_key = record.get("product_key")

            if transaction_id is None or service_key is None:
                continue

            baskets[transaction_id].add(service_key)

        return {
            transaction_id: sorted(service_keys)
            for transaction_id, service_keys in baskets.items()
        }
