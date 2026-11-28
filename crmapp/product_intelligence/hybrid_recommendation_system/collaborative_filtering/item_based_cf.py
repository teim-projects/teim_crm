"""CRM-independent item-based collaborative filtering for cross-selling."""

from collections import defaultdict

import pandas as pd
from sklearn.metrics.pairwise import cosine_similarity


class ItemBasedCollaborativeFiltering:
    """Recommend unseen products using customer-item cosine similarity."""

    def __init__(self, min_similarity=0.0):
        if not 0 <= min_similarity <= 1:
            raise ValueError("min_similarity must be between 0 and 1.")

        self.min_similarity = float(min_similarity)
        self.similarity_matrix_ = pd.DataFrame()
        self.customer_items_ = {}
        self.item_customers_ = {}
        self.training_customer_count_ = 0
        self.training_product_count_ = 0
        self.training_record_count_ = 0
        self.source_crm_ = None

    @staticmethod
    def _resolve_crm(record, source_crm=None):
        value = record.get("source_crm") or source_crm
        if value is None or not str(value).strip():
            return None
        return str(value).strip().lower()

    @classmethod
    def _product_key(cls, record, source_crm=None):
        crm = cls._resolve_crm(record, source_crm)
        if crm is None:
            return None

        explicit_key = record.get("product_key")
        if explicit_key is not None and str(explicit_key).strip():
            key = str(explicit_key).strip()

            # Reject explicitly cross-CRM product identities.
            if ":" in key and key.split(":", 1)[0].strip().lower() != crm:
                return None

            return key

        product_id = record.get("source_product_id")
        if product_id is None or not str(product_id).strip():
            product_id = record.get("product_id")

        if product_id is None or not str(product_id).strip():
            return None

        return f"{crm}:{str(product_id).strip()}"

    def fit(self, purchase_records, source_crm=None):
        """Learn item similarities from customer-level purchase history.

        Each customer contributes at most one interaction per product.
        Customer IDs are namespaced by CRM to prevent identity collisions.
        Records missing customer or product identity are excluded.
        """
        self.similarity_matrix_ = pd.DataFrame()
        self.customer_items_ = {}
        self.item_customers_ = {}
        self.training_customer_count_ = 0
        self.training_product_count_ = 0
        self.training_record_count_ = 0

        requested_crm = (
            str(source_crm).strip().lower()
            if source_crm is not None and str(source_crm).strip()
            else None
        )
        self.source_crm_ = requested_crm

        customer_items = defaultdict(set)

        for original in purchase_records:
            if not isinstance(original, dict):
                continue

            record = dict(original)
            crm = self._resolve_crm(record, requested_crm)

            if crm is None:
                continue

            if requested_crm is not None and crm != requested_crm:
                continue

            customer_id = record.get("customer_id")
            if customer_id is None or not str(customer_id).strip():
                continue

            product_key = self._product_key(record, crm)
            if product_key is None:
                continue

            # One interaction per customer and product, regardless of
            # how many services or invoices contain that product.
            customer_key = (crm, str(customer_id).strip())
            customer_items[customer_key].add(product_key)
            self.training_record_count_ += 1

        self.customer_items_ = {
            customer: products
            for customer, products in customer_items.items()
            if products
        }

        self.training_customer_count_ = len(self.customer_items_)
        all_products = sorted({
            product
            for products in self.customer_items_.values()
            for product in products
        })
        self.training_product_count_ = len(all_products)

        item_customers = defaultdict(set)
        for customer, products in self.customer_items_.items():
            for product in products:
                item_customers[product].add(customer)

        self.item_customers_ = dict(item_customers)

        if len(all_products) < 2 or not self.customer_items_:
            return self

        # Binary customer-item matrix: a product is 1 if the customer
        # has purchased it, otherwise 0.
        customers = list(self.customer_items_)
        matrix = pd.DataFrame(
            [
                [product in self.customer_items_[customer]
                 for product in all_products]
                for customer in customers
            ],
            index=customers,
            columns=all_products,
            dtype=float,
        )

        similarities = cosine_similarity(matrix.T)
        self.similarity_matrix_ = pd.DataFrame(
            similarities,
            index=all_products,
            columns=all_products,
        )

        return self

    def recommend(self, purchased_product_keys, limit=10):
        """Rank unseen products by similarity to products already purchased."""
        if limit < 1 or self.similarity_matrix_.empty:
            return []

        purchased = {
            str(key).strip()
            for key in purchased_product_keys
            if key is not None and str(key).strip()
        }

        known_products = set(self.similarity_matrix_.columns)
        purchased_known = purchased & known_products

        if not purchased_known:
            return []

        scores = defaultdict(float)
        supporting_products = defaultdict(list)

        for source in sorted(purchased_known):
            similarities = self.similarity_matrix_[source]

            for target, similarity in similarities.items():
                if target in purchased or target == source:
                    continue

                similarity = float(similarity)
                if similarity <= self.min_similarity:
                    continue

                scores[target] += similarity
                supporting_products[target].append({
                    "product_key": source,
                    "similarity": similarity,
                })

        ranked = []
        for target, score in scores.items():
            evidence = sorted(
                supporting_products[target],
                key=lambda item: item["similarity"],
                reverse=True,
            )

            ranked.append({
                "product_key": target,
                "score": round(score, 6),
                "similarity": round(
                    score / len(evidence), 6
                ) if evidence else 0.0,
                "source_products": [
                    item["product_key"] for item in evidence
                ],
                "similarity_evidence": evidence,
                "supporting_customer_count": len(
                    self.item_customers_.get(target, set())
                ),
                "model": "ITEM_BASED_COLLABORATIVE_FILTERING",
            })

        return sorted(
            ranked,
            key=lambda item: (
                item["score"],
                item["supporting_customer_count"],
                item["product_key"],
            ),
            reverse=True,
        )[:limit]
