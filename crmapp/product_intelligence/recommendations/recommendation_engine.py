
from crmapp.product_intelligence.cross_selling.cross_sell_ml import (
    CrossSellMLEngine,
)
from crmapp.product_intelligence.hybrid_recommendation_system.collaborative_filtering.item_based_cf import (
    ItemBasedCollaborativeFiltering,
)
from crmapp.product_intelligence.universal_features.customer_product_features import (
    UniversalCustomerProductFeatures,
)
from crmapp.product_intelligence.recommendations.candidate_generator import (
    ProductCandidateGenerator,
)
from crmapp.product_intelligence.recommendations.association_metrics import (
    ProductAssociationMetrics,
)
from crmapp.product_intelligence.recommendations.scoring_engine import (
    ProductScoringEngine,
)
from crmapp.product_intelligence.recommendations.output import (
    ProductRecommendationOutput,
)
from crmapp.product_intelligence.recommendations.eligibility import (
    ProductEligibility,
)
from crmapp.product_intelligence.recommendations.amc_renewal_engine import (
    AMCRenewalEngine,
)


class ProductRecommendationEngine:
    """CRM-independent product and AMC recommendation pipeline."""

    def __init__(
        self,
        source_crm,
        product_adapter,
        service_adapter,
        quotation_adapter,
        amc_adapter,
        eligibility=None,
        amc_renewal_engine=None,
        product_relationships=None,
        allow_historical_cross_sell=True,
        invoice_adapter=None,
    ):
        """Initialize the shared engine with injected CRM components."""

        if not source_crm or not str(source_crm).strip():
            raise ValueError("source_crm must be provided.")

        self.source_crm = str(source_crm).strip().lower()

        adapters = {
            "product_adapter": product_adapter,
            "service_adapter": service_adapter,
            "quotation_adapter": quotation_adapter,
            "amc_adapter": amc_adapter,
        }

        missing = [
            name for name, adapter in adapters.items()
            if adapter is None
        ]

        if missing:
            raise ValueError(
                "All CRM adapters must be injected. Missing: "
                + ", ".join(missing)
            )

        self.product_relationships = list(
            product_relationships or []
        )
        self.allow_historical_cross_sell = bool(
            allow_historical_cross_sell
        )

        self.product_adapter = product_adapter
        self.service_adapter = service_adapter
        self.quotation_adapter = quotation_adapter
        self.amc_adapter = amc_adapter
        self.invoice_adapter = invoice_adapter

        self.customer_feature_builder = (
            UniversalCustomerProductFeatures()
        )
        self.candidate_generator = ProductCandidateGenerator()
        self.association_metrics_engine = ProductAssociationMetrics()

        # Hybrid cross-selling models.
        self.cross_sell_ml_engine = CrossSellMLEngine()
        self.item_based_cf_engine = ItemBasedCollaborativeFiltering()

        self.scoring_engine = ProductScoringEngine()
        self.output_formatter = ProductRecommendationOutput()

        self.eligibility = (
            eligibility
            if eligibility is not None
            else ProductEligibility()
        )

        self.amc_renewal_engine = (
            amc_renewal_engine
            if amc_renewal_engine is not None
            else AMCRenewalEngine()
        )

    def _product_key(self, record):
        """Return a CRM-namespaced product identity."""

        explicit_key = record.get("product_key")
        if explicit_key:
            key = str(explicit_key).strip()
            key_crm = key.split(":", 1)[0].strip().lower()

            if ":" in key and key_crm != self.source_crm:
                return None

            return key or None

        source_crm = str(
            record.get("source_crm") or self.source_crm
        ).strip().lower()

        if source_crm != self.source_crm:
            return None

        product_id = record.get(
            "source_product_id",
            record.get("product_id"),
        )

        if product_id is None:
            return None

        product_id = str(product_id).strip()
        if not product_id:
            return None

        return f"{self.source_crm}:{product_id}"

    def _belongs_to_selected_crm(self, record):
        """Prevent records from different CRM namespaces from mixing."""

        record_crm = str(
            record.get("source_crm") or self.source_crm
        ).strip().lower()

        if record_crm != self.source_crm:
            return False

        product_key = record.get("product_key")
        if product_key and ":" in str(product_key):
            key_crm = str(product_key).split(":", 1)[0]
            if key_crm.strip().lower() != self.source_crm:
                return False

        return True

    def _belongs_to_customer(self, record, customer_id):
        """Use the shared customer matcher with CRM isolation."""

        return self.candidate_generator._belongs_to_customer(
            record,
            customer_id,
            self.source_crm,
        )

    def recommend(self, customer_id):
        """Generate hybrid product recommendations for one customer."""

        products = self.product_adapter.get_universal_products()
        service_products = (
            self.service_adapter.get_universal_service_products()
        )
        quotation_products = (
            self.quotation_adapter.get_universal_quotation_products()
        )
        amc_products = (
            self.amc_adapter.get_universal_amc_products()
        )

        invoice_products = (
            self.invoice_adapter.get_universal_invoice_products()
            if self.invoice_adapter is not None
            else []
        )

        # Train only on invoice products mapped unambiguously to the
        # CRM's catalogue.
        invoice_products = [
            record
            for record in invoice_products
            if record.get("product_id") is not None
            and record.get("product_key")
            and record.get(
                "product_mapping_status", "matched"
            ) == "matched"
        ]

        # Isolate all records to the configured CRM.
        products = [
            record for record in products
            if self._belongs_to_selected_crm(record)
        ]
        service_products = [
            record for record in service_products
            if self._belongs_to_selected_crm(record)
        ]
        quotation_products = [
            record for record in quotation_products
            if self._belongs_to_selected_crm(record)
        ]
        amc_products = [
            record for record in amc_products
            if self._belongs_to_selected_crm(record)
        ]
        invoice_products = [
            record for record in invoice_products
            if self._belongs_to_selected_crm(record)
        ]

        product_map = {
            self._product_key(product): product
            for product in products
            if self._product_key(product) is not None
        }

        customer_features = (
            self.customer_feature_builder.build_customer_features(
                customer_id=customer_id,
                service_products=service_products,
                quotation_products=quotation_products,
                amc_products=amc_products,
                source_crm=self.source_crm,
            )
        )

        association_metrics = self.association_metrics_engine.build(
            service_products
        )

        candidates = self.candidate_generator.generate(
            customer_id=customer_id,
            service_products=service_products,
            quotation_products=quotation_products,
            amc_products=amc_products,
            source_crm=self.source_crm,
            product_catalog=products,
            configured_relationships=self.product_relationships,
            allow_historical_cross_sell=(
                self.allow_historical_cross_sell
            ),
        )

        # Train both models on service and matched invoice purchases.
        purchase_records = service_products + invoice_products

        self.cross_sell_ml_engine.fit(
            purchase_records,
            source_crm=self.source_crm,
        )
        self.item_based_cf_engine.fit(
            purchase_records,
            source_crm=self.source_crm,
        )

        customer_purchase_records = [
            record
            for record in purchase_records
            if self._belongs_to_customer(record, customer_id)
        ]

        purchased_keys = {
            key
            for record in customer_purchase_records
            if (key := self._product_key(record)) is not None
        }

        # Cold-start: requirement relevance, customer-type popularity,
        # quotation interest, then overall catalogue popularity.
        # Existing customers retain the original hybrid ML path.
        if not customer_purchase_records:
            import re
            from collections import Counter

            customer_profile = (
                self.service_adapter.get_customer_profile(customer_id)
                if hasattr(self.service_adapter, "get_customer_profile")
                else None
            )
            profile = customer_profile if isinstance(customer_profile, dict) else {}
            customer_type = str(profile.get("customer_type") or "").strip().casefold()

            matching_records = [
                record for record in purchase_records
                if customer_type
                and str(record.get("customer_type") or "").strip().casefold()
                == customer_type
            ]

            popularity = Counter(
                key for record in purchase_records
                if (key := self._product_key(record)) is not None
                and key in product_map
            )
            type_popularity = Counter(
                key for record in matching_records
                if (key := self._product_key(record)) is not None
                and key in product_map
            )

            quotation_interest = {
                key
                for record in quotation_products
                if self._belongs_to_customer(record, customer_id)
                if (key := self._product_key(record)) is not None
            }

            raw_requirements = profile.get("requirements") or []
            attributes = profile.get("attributes") or {}
            if isinstance(attributes, dict):
                raw_requirements = list(raw_requirements) + list(attributes.values())

            stop_words = {
                "and", "the", "for", "with", "from", "customer",
                "product", "products", "residential", "commercial",
                "industrial", "institutional",
            }

            def profile_terms(value):
                words = re.findall(r"[a-z0-9]+", str(value or "").lower())
                return {word for word in words if len(word) > 2 and word not in stop_words}

            requirement_terms = set()
            for value in raw_requirements:
                requirement_terms.update(profile_terms(value))

            for product_key, product in product_map.items():
                searchable_text = " ".join(
                    str(product.get(field, "") or "")
                    for field in ("product_name", "description", "category")
                )
                relevance_score = len(
                    requirement_terms.intersection(profile_terms(searchable_text))
                )
                frequency = popularity.get(product_key, 0)
                type_frequency = type_popularity.get(product_key, 0)
                is_quoted = product_key in quotation_interest

                if relevance_score:
                    relationship_source = "REQUIREMENT_MATCH_PRODUCT_COLD_START"
                    relationship_reason = (
                        "Matches the customer's recorded lead requirements."
                    )
                elif is_quoted:
                    relationship_source = "QUOTATION_INTEREST_COLD_START"
                    relationship_reason = (
                        "Included in this customer's quotation history."
                    )
                elif type_frequency:
                    relationship_source = "CUSTOMER_TYPE_PRODUCT_COLD_START"
                    relationship_reason = (
                        f"Popular among customers with type "
                        f"{profile.get('customer_type')}."
                    )
                else:
                    relationship_source = "POPULARITY_COLD_START"
                    relationship_reason = (
                        "Popular product fallback for a customer "
                        "without purchase history."
                    )

                candidates.append({
                    **product,
                    "candidate_type": "CROSS_SELL",
                    "service_count": frequency,
                    "total_quantity": 0,
                    "amc_visit_count": 0,
                    "amc_count": 0,
                    "source_products": [],
                    "co_occurrence_count": frequency,
                    "quotation_interest": is_quoted,
                    "relationship_source": relationship_source,
                    "relationship_strength": relevance_score or type_frequency or frequency,
                    "relationship_reason": relationship_reason,
                    "customer_type_match": bool(type_frequency),
                    "requirement_match_score": relevance_score,
                    "ml_support": None,
                    "ml_confidence": None,
                    "ml_lift": None,
                    "cf_similarity": None,
                    "cf_score": None,
                })

            candidates.sort(
                key=lambda item: (
                    item.get("requirement_match_score", 0),
                    item.get("quotation_interest", False),
                    item.get("customer_type_match", False),
                    item.get("service_count", 0),
                ),
                reverse=True,
            )

        # Model predictions.
        fp_predictions = (
            self.cross_sell_ml_engine.recommend(purchased_keys)
            if customer_purchase_records else []
        )
        cf_predictions = (
            self.item_based_cf_engine.recommend(
                purchased_product_keys=purchased_keys
            )
            if customer_purchase_records else []
        )

        # Exclude products already purchased, quoted, or covered by AMC.
        excluded_keys = set()

        for records in (
            service_products,
            invoice_products,
            quotation_products,
            amc_products,
        ):
            for record in records:
                if self._belongs_to_customer(record, customer_id):
                    key = self._product_key(record)
                    if key is not None:
                        excluded_keys.add(key)

        candidate_by_key = {
            key: candidate
            for candidate in candidates
            if (key := self._product_key(candidate)) is not None
        }

        # Merge FP-Growth evidence.
        for prediction in fp_predictions:
            target_key = prediction.get("product_key")

            if (
                not target_key
                or target_key in excluded_keys
                or target_key not in product_map
            ):
                continue

            candidate = candidate_by_key.get(target_key)

            if candidate is not None:
                if candidate.get("candidate_type") != "CROSS_SELL":
                    continue

                candidate["ml_support"] = prediction["support"]
                candidate["ml_confidence"] = prediction["confidence"]
                candidate["ml_lift"] = prediction["lift"]

                if candidate.get("cf_similarity") is not None:
                    candidate["relationship_source"] = "HYBRID_ML"
                else:
                    candidate["relationship_source"] = "ML_ASSOCIATION"
                continue

            candidate = {
                **product_map[target_key],
                "candidate_type": "CROSS_SELL",
                "service_count": 0,
                "total_quantity": 0,
                "amc_visit_count": 0,
                "amc_count": 0,
                "source_products": prediction.get(
                    "source_products", []
                ),
                "co_occurrence_count": 0,
                "quotation_interest": False,
                "relationship_source": "ML_ASSOCIATION",
                "relationship_strength": round(
                    prediction["confidence"] * 100
                ),
                "relationship_reason": (
                    "FP-Growth association: confidence "
                    f"{prediction['confidence']:.1%}, lift "
                    f"{prediction['lift']:.2f}"
                ),
                "ml_support": prediction["support"],
                "ml_confidence": prediction["confidence"],
                "ml_lift": prediction["lift"],
            }

            candidates.append(candidate)
            candidate_by_key[target_key] = candidate

        # Merge Item-Based Collaborative Filtering evidence.
        for prediction in cf_predictions:
            target_key = prediction.get("product_key")

            if (
                not target_key
                or target_key in excluded_keys
                or target_key not in product_map
            ):
                continue

            candidate = candidate_by_key.get(target_key)

            if candidate is not None:
                if candidate.get("candidate_type") != "CROSS_SELL":
                    continue

                candidate["cf_similarity"] = prediction["similarity"]
                candidate["cf_score"] = prediction["score"]
                candidate["cf_source_products"] = prediction.get(
                    "source_products", []
                )
                candidate["cf_supporting_customer_count"] = (
                    prediction.get("supporting_customer_count", 0)
                )

                candidate["relationship_source"] = (
                    "HYBRID_ML"
                    if candidate.get("ml_confidence") is not None
                    else "ITEM_BASED_CF"
                )

                candidate["relationship_strength"] = max(
                    candidate.get("relationship_strength", 0),
                    round(prediction["similarity"] * 100),
                )
                continue

            candidate = {
                **product_map[target_key],
                "candidate_type": "CROSS_SELL",
                "service_count": 0,
                "total_quantity": 0,
                "amc_visit_count": 0,
                "amc_count": 0,
                "source_products": prediction.get(
                    "source_products", []
                ),
                "co_occurrence_count": 0,
                "quotation_interest": False,
                "relationship_source": "ITEM_BASED_CF",
                "relationship_strength": round(
                    prediction["similarity"] * 100
                ),
                "relationship_reason": (
                    "Item-based collaborative filtering: similarity "
                    f"{prediction['similarity']:.3f}"
                ),
                "cf_similarity": prediction["similarity"],
                "cf_score": prediction["score"],
                "cf_source_products": prediction.get(
                    "source_products", []
                ),
                "cf_supporting_customer_count": (
                    prediction.get("supporting_customer_count", 0)
                ),
            }

            candidates.append(candidate)
            candidate_by_key[target_key] = candidate

        # Apply the shared eligibility policy.
        eligible_candidates = []

        for candidate in candidates:
            product_key = self._product_key(candidate)
            product = product_map.get(product_key)

            if product is None:
                continue

            if product_key in excluded_keys:
                continue

            if not self.eligibility.is_eligible(product):
                continue

            eligible_candidates.append(candidate)

        # The scoring engine must incorporate cf_similarity as well as
        # FP-Growth confidence/lift for a true hybrid ranking.
        scored_candidates = self.scoring_engine.score_candidates(
            candidates=eligible_candidates,
            customer_features=customer_features,
            association_metrics_engine=self.association_metrics_engine,
            association_metrics=association_metrics,
        )

        recommendations = []

        for candidate in scored_candidates:
            product_key = self._product_key(candidate)
            product = product_map.get(product_key)

            if product is None:
                continue

            recommendations.append({
                "product_id": candidate.get("product_id"),
                "source_crm": (
                    product.get("source_crm") or self.source_crm
                ),
                "source_product_id": product.get(
                    "source_product_id",
                    candidate.get("source_product_id"),
                ),
                "product_key": product_key,
                "product_name": product.get(
                    "product_name",
                    product.get("name", str(product_key)),
                ),
                "category": product.get("category"),
                "candidate_type": candidate.get("candidate_type"),
                "score": candidate.get("score", 0),
                "reasons": candidate.get("reasons", []),
                "source_products": candidate.get(
                    "source_products", []
                ),
                "co_occurrence_count": candidate.get(
                    "co_occurrence_count", 0
                ),
                "quotation_interest": candidate.get(
                    "quotation_interest", False
                ),
                "relationship_source": candidate.get(
                    "relationship_source"
                ),
                "relationship_strength": candidate.get(
                    "relationship_strength", 0
                ),
                "relationship_reason": candidate.get(
                    "relationship_reason"
                ),
                "ml_support": candidate.get("ml_support"),
                "ml_confidence": candidate.get("ml_confidence"),
                "ml_lift": candidate.get("ml_lift"),
                "cf_similarity": candidate.get("cf_similarity"),
                "cf_score": candidate.get("cf_score"),
                "cf_source_products": candidate.get(
                    "cf_source_products", []
                ),
                "cf_supporting_customer_count": candidate.get(
                    "cf_supporting_customer_count", 0
                ),
                "upgrade_source_product_key": candidate.get(
                    "upgrade_source_product_key"
                ),
                "upgrade_reason": candidate.get("upgrade_reason"),
            })

        formatted_recommendations = (
            self.output_formatter.format_recommendations(
                customer_id=customer_id,
                recommendations=recommendations,
            )
        )

        if not customer_purchase_records:
            formatted_recommendations = [
                item for item in formatted_recommendations
                if (item.get("score") or 0) > 0
            ][:10]

        return formatted_recommendations

    def recommend_amc_renewals(self, customer_id=None, today=None):
        """Generate AMC renewal recommendations for this CRM."""

        contracts = self.amc_adapter.get_universal_amc_contracts()

        contracts = [
            contract
            for contract in contracts
            if self._belongs_to_selected_crm(contract)
        ]

        recommendations = (
            self.amc_renewal_engine.generate_recommendations(
                contracts,
                today=today,
            )
        )

        if customer_id is not None:
            requested_customer = str(customer_id)
            recommendations = [
                item
                for item in recommendations
                if (
                    str(item.get("customer_id")) == requested_customer
                    and self._belongs_to_selected_crm(item)
                )
            ]

        return recommendations

    def recommend_all(self, customer_id, today=None):
        """Return product and AMC renewal recommendations together."""

        return {
            "customer_id": customer_id,
            "source_crm": self.source_crm,
            "product_recommendations": self.recommend(customer_id),
            "amc_renewal_recommendations": (
                self.recommend_amc_renewals(
                    customer_id=customer_id,
                    today=today,
                )
            ),
        }
