from collections import defaultdict

import pandas as pd
from mlxtend.frequent_patterns import fpgrowth, association_rules


class CrossSellMLEngine:
    """CRM-independent FP-Growth cross-selling model."""

    def __init__(
        self,
        min_support=0.002,
        min_confidence=0.20,
        min_lift=1.0,
    ):
        if not 0 < min_support <= 1:
            raise ValueError("min_support must be in (0, 1].")
        if not 0 <= min_confidence <= 1:
            raise ValueError("min_confidence must be in [0, 1].")
        if min_lift < 0:
            raise ValueError("min_lift must be non-negative.")

        self.min_support = min_support
        self.min_confidence = min_confidence
        self.min_lift = min_lift
        self.rules_ = pd.DataFrame()
        self.training_basket_count_ = 0
        self.training_product_count_ = 0

    @staticmethod
    def _crm_key(record, source_crm=None):
        value = record.get("source_crm") or source_crm or "unknown_crm"
        return str(value).strip().lower()

    @classmethod
    def _basket_key(cls, record, source_crm=None):
        """Return a typed, CRM-scoped key for a genuine purchase transaction."""
        crm = cls._crm_key(record, source_crm)
        for field in ("service_id", "transaction_id", "quotation_id", "invoice_id"):
            value = record.get(field)
            if value is not None and str(value).strip():
                return crm, field, str(value).strip()
        return None

    @classmethod
    def _customer_key(cls, record, source_crm=None):
        """Return a CRM-scoped customer identity; never use it as a purchase basket."""
        customer_id = record.get("customer_id")
        if customer_id is None or not str(customer_id).strip():
            return None
        return cls._crm_key(record, source_crm), str(customer_id).strip()

    @classmethod
    def _product_key(cls, record, source_crm=None):
        explicit_key = record.get("product_key")
        if explicit_key is not None and str(explicit_key).strip():
            return str(explicit_key).strip()

        product_id = record.get("source_product_id")
        if product_id is None or not str(product_id).strip():
            product_id = record.get("product_id")

        if product_id is None or not str(product_id).strip():
            return None

        return f"{cls._crm_key(record, source_crm)}:{str(product_id).strip()}"

    def fit(self, purchase_records, source_crm=None):
        """Learn association rules from transaction-level purchase records.

        Records without a genuine transaction/basket identifier are excluded:
        customer identity alone is not evidence that products were bought together.
        An explicit source_crm supplies identity for records that omit that field.
        """
        normalised_records = []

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

            normalised_records.append(record)

        baskets = defaultdict(set)

        for record in normalised_records:
            basket_key = self._basket_key(record, source_crm)
            product_key = self._product_key(record, source_crm)

            if basket_key is None or product_key is None:
                continue

            baskets[basket_key].add(product_key)

        # Single-product transactions contribute to support calculations.
        self.training_basket_count_ = len(baskets)
        products = sorted({
            product
            for basket_products in baskets.values()
            for product in basket_products
        })
        self.training_product_count_ = len(products)

        if len(baskets) < 2 or len(products) < 2:
            self.rules_ = pd.DataFrame()
            return self

        matrix = pd.DataFrame(
            [
                [product in basket_products for product in products]
                for basket_products in baskets.values()
            ],
            columns=products,
            dtype=bool,
        )

        frequent = fpgrowth(
            matrix,
            min_support=self.min_support,
            use_colnames=True,
        )

        if frequent.empty:
            self.rules_ = pd.DataFrame()
            return self

        rules = association_rules(
            frequent,
            metric="confidence",
            min_threshold=self.min_confidence,
        )

        if rules.empty:
            self.rules_ = rules
            return self

        self.rules_ = rules[
            (rules["lift"] >= self.min_lift)
            & (rules["antecedents"].map(len) == 1)
            & (rules["consequents"].map(len) == 1)
        ].copy()

        return self

    def recommend(self, purchased_product_keys, limit=10):
        """Recommend unseen products supported by learned association rules."""
        if limit < 1 or self.rules_.empty:
            return []

        purchased = {str(key) for key in purchased_product_keys}
        scores = {}

        for _, rule in self.rules_.iterrows():
            source = next(iter(rule["antecedents"]))
            target = next(iter(rule["consequents"]))

            if source not in purchased or target in purchased:
                continue

            item = scores.setdefault(
                target,
                {
                    "product_key": target,
                    "support": float(rule["support"]),
                    "confidence": float(rule["confidence"]),
                    "lift": float(rule["lift"]),
                    "source_products": [],
                },
            )

            if source not in item["source_products"]:
                item["source_products"].append(source)

            if (
                rule["confidence"] > item["confidence"]
                or (
                    rule["confidence"] == item["confidence"]
                    and rule["lift"] > item["lift"]
                )
            ):
                item["support"] = float(rule["support"])
                item["confidence"] = float(rule["confidence"])
                item["lift"] = float(rule["lift"])

        return sorted(
            scores.values(),
            key=lambda item: (
                item["confidence"],
                item["lift"],
                item["support"],
            ),
            reverse=True,
        )[:limit]
