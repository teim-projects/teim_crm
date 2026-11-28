from crmapp.models import Product
from crmapp.product_intelligence.universal_features.product_identity import (
    UniversalProductIdentity,
)


class SevaServiceCatalogAdapter:
    """SEVA-specific service catalogue adapter."""

    SOURCE_CRM = "seva"
    SERVICE_CATEGORIES = ("Pest Control", "Fumigation")
    EXCLUDED_TERMS = (
        "transportation charges",
        "installation charges",
        "service charges",
        "handling charges",
        "container leakage testing charges",
    )

    def get_all_services(self):
        return Product.objects.filter(
            category__in=self.SERVICE_CATEGORIES
        ).order_by("product_name")

    def _is_recommendable(self, product):
        name = (product.product_name or "").strip().lower()
        return bool(name) and not any(
            term in name for term in self.EXCLUDED_TERMS
        )

    def to_universal_service(self, product):
        identity = UniversalProductIdentity.build(
            source_crm=self.SOURCE_CRM,
            source_product_id=product.product_id,
        )
        return {
            "source_crm": self.SOURCE_CRM,
            "source_product_id": product.product_id,
            "service_id": product.product_id,
            "service_name": product.product_name,
            "description": product.description,
            "category": product.category,
            "standard_unit": product.standard_unit,
            "recommendation_type": "SERVICE",
            **identity,
        }

    def get_universal_services(self):
        return [
            self.to_universal_service(service)
            for service in self.get_all_services()
            if self._is_recommendable(service)
        ]
