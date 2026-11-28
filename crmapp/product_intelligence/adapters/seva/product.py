from crmapp.models import Product
from crmapp.product_intelligence.universal_features.product_identity import (
    UniversalProductIdentity,
)


class SevaProductAdapter:
    """SEVA-specific physical product catalogue adapter."""

    SOURCE_CRM = "seva"
    PRODUCT_CATEGORY = "Product Sale"
    EXCLUDED_TERMS = (
        "transportation charges",
        "installation charges",
        "service charges",
        "handling charges",
        "other charges",
    )

    def get_all_products(self):
        return Product.objects.filter(
            category__iexact=self.PRODUCT_CATEGORY
        ).order_by("product_name")

    def _is_recommendable(self, product):
        name = (product.product_name or "").strip().lower()
        return bool(name) and not any(
            term in name for term in self.EXCLUDED_TERMS
        )

    def get_product(self, product_id):
        product = Product.objects.filter(
            product_id=product_id,
            category__iexact=self.PRODUCT_CATEGORY,
        ).first()
        return product if product and self._is_recommendable(product) else None

    def to_universal_product(self, product):
        identity = UniversalProductIdentity.build(
            source_crm=self.SOURCE_CRM,
            source_product_id=product.product_id,
        )
        return {
            "source_crm": self.SOURCE_CRM,
            "source_product_id": product.product_id,
            "product_id": product.product_id,
            "product_name": product.product_name,
            "description": product.description,
            "category": product.category,
            "standard_unit": product.standard_unit,
            "recommendation_type": "PRODUCT",
            **identity,
        }

    def get_universal_products(self):
        return [
            self.to_universal_product(product)
            for product in self.get_all_products()
            if self._is_recommendable(product)
        ]
