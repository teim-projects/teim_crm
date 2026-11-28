from collections import Counter

from crmapp.product_intelligence.cross_selling.cross_sell_ml import (
    CrossSellMLEngine,
)
from crmapp.product_intelligence.hybrid_recommendation_system.collaborative_filtering.item_based_cf import (
    ItemBasedCollaborativeFiltering,
)
from crmapp.product_intelligence.recommendations.scoring_engine import ProductScoringEngine


class ServiceRecommendationEngine:
    """CRM-independent hybrid service recommendation engine."""

    def __init__(
        self,
        source_crm,
        history_adapter,
        catalog_adapter,
        profile_adapter=None,
        fp_growth_model=None,
        collaborative_model=None,
    ):
        if not source_crm:
            raise ValueError("source_crm is required")
        if history_adapter is None or catalog_adapter is None:
            raise ValueError(
                "history_adapter and catalog_adapter are required"
            )

        self.source_crm = str(source_crm).strip().lower()
        self.history_adapter = history_adapter
        self.catalog_adapter = catalog_adapter
        self.profile_adapter = profile_adapter or history_adapter
        self.fp_growth_model = fp_growth_model or CrossSellMLEngine()
        self.collaborative_model = (
            collaborative_model or ItemBasedCollaborativeFiltering()
        )

    def _get_catalogue(self):
        services = self.catalog_adapter.get_universal_services()
        return {
            str(service["product_key"]): service
            for service in services
            if service.get("product_key")
            and str(service.get("source_crm", "")).lower() == self.source_crm
        }

    def _get_service_history(self, catalogue):
        records = self.history_adapter.get_universal_service_products()
        return [
            record for record in records
            if str(record.get("source_crm", "")).lower() == self.source_crm
            and record.get("product_key")
            and str(record["product_key"]) in catalogue
            and record.get("customer_id") is not None
            and record.get("transaction_id") is not None
        ]

    def _build_result(
        self,
        service,
        recommendation_type,
        fp_growth=None,
        collaborative_filtering=None,
    ):
        return {
            **service,
            "recommendation_type": recommendation_type,
            "fp_growth": fp_growth or {},
            "collaborative_filtering": collaborative_filtering or {},
        }

    def _recommend_for_existing_customer(
        self, customer_id, records, catalogue, limit
    ):
        customer_records = [
            record for record in records
            if str(record.get("customer_id")) == str(customer_id)
        ]
        purchased_keys = {
            str(record["product_key"]) for record in customer_records
        }

        self.fp_growth_model.fit(records, source_crm=self.source_crm)
        self.collaborative_model.fit(records, source_crm=self.source_crm)

        fp_results = self.fp_growth_model.recommend(
            purchased_keys, limit=limit
        )
        cf_results = self.collaborative_model.recommend(
            purchased_keys, limit=limit
        )

        merged = {}

        for item in fp_results:
            key = str(item.get("product_key"))
            if key in catalogue and key not in purchased_keys:
                merged.setdefault(key, {})["fp_growth"] = item

        for item in cf_results:
            key = str(item.get("product_key"))
            if key in catalogue and key not in purchased_keys:
                merged.setdefault(key, {})["collaborative_filtering"] = item

        results = []
        for key, evidence in merged.items():
            results.append(
                self._build_result(
                    catalogue[key],
                    recommendation_type="HYBRID_ML_CROSS_SELL",
                    fp_growth=evidence.get("fp_growth", {}),
                    collaborative_filtering=evidence.get(
                        "collaborative_filtering", {}
                    ),
                )
            )

        results = [
            ProductScoringEngine.score_hybrid_evidence(item)
            for item in results
        ]
        results.sort(key=lambda item: item["score"], reverse=True)
        return results[:limit]

    def _recommend_for_cold_start(
        self, records, catalogue, limit, customer_profile=None
    ):
        import re

        profile = customer_profile if isinstance(customer_profile, dict) else {}
        customer_type = profile.get("customer_type")

        matching_records = [
            record for record in records
            if customer_type
            and str(record.get("customer_type", "")).strip().lower()
            == str(customer_type).strip().lower()
        ]

        ranking_records = matching_records or records
        popularity = Counter(
            str(record["product_key"])
            for record in records
            if str(record.get("product_key")) in catalogue
        )
        type_popularity = Counter(
            str(record["product_key"])
            for record in matching_records
            if str(record.get("product_key")) in catalogue
        )

        raw_requirements = profile.get("requirements") or []
        attributes = profile.get("attributes") or {}
        if isinstance(attributes, dict):
            raw_requirements = list(raw_requirements) + list(attributes.values())

        stop_words = {
            "and", "the", "for", "with", "from", "customer",
            "service", "services", "residential", "commercial",
            "industrial", "institutional",
        }

        def terms(value):
            words = re.findall(r"[a-z0-9]+", str(value or "").lower())
            return {word for word in words if len(word) > 2 and word not in stop_words}

        requirement_terms = set()
        for value in raw_requirements:
            requirement_terms.update(terms(value))

        results = []
        for key, service_data in catalogue.items():
            searchable_text = " ".join(
                str(service_data.get(field, "") or "")
                for field in ("service_name", "description", "category")
            )
            matched_terms = requirement_terms.intersection(terms(searchable_text))
            relevance_score = len(matched_terms)

            count = popularity.get(str(key), 0)
            type_count = type_popularity.get(str(key), 0)

            if relevance_score:
                recommendation_type = "REQUIREMENT_MATCH_SERVICE_COLD_START"
            elif type_count:
                recommendation_type = "CUSTOMER_TYPE_SERVICE_COLD_START"
            else:
                recommendation_type = "POPULAR_SERVICE_COLD_START"

            service = self._build_result(
                service_data,
                recommendation_type=recommendation_type,
            )
            service["historical_frequency"] = count
            service["customer_type_match"] = bool(type_count)
            service["requirement_match_score"] = relevance_score
            results.append((
                relevance_score,
                type_count,
                count,
                service,
            ))

        results.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        return [item[3] for item in results[:limit]]
    def recommend(self, customer_id, limit=10):
        if customer_id is None or limit < 1:
            return []

        catalogue = self._get_catalogue()
        if not catalogue:
            return []

        records = self._get_service_history(catalogue)
        customer_records = [
            record for record in records
            if str(record.get("customer_id")) == str(customer_id)
        ]

        if not customer_records:
            customer_profile = None
            get_profile = getattr(
                self.profile_adapter, "get_customer_profile", None
            )
            if callable(get_profile):
                profile = get_profile(customer_id)
                if isinstance(profile, dict):
                    customer_profile = profile

            return self._recommend_for_cold_start(
                records, catalogue, limit, customer_profile
            )

        return self._recommend_for_existing_customer(
            customer_id, records, catalogue, limit
        )

