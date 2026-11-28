from collections import defaultdict
from datetime import date, datetime

from crmapp.models import lead_management, main_followup


def _age_in_days(value):
    if not value:
        return None
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return max((date.today() - value).days, 0)
    return None


def _normalise(value):
    return " ".join(str(value or "").strip().lower().replace("&", " and ").split())


def _source_group(value):
    value = _normalise(value)
    if "google" in value:
        return "google"
    if "employee" in value:
        return "employee_reference"
    if value in {"indiamart", "tradeindia", "justdial"}:
        return "marketplace"
    if any(word in value for word in ("customer", "referral", "renewal", "bni", "lions")):
        return "relationship"
    return "other"


def _category_group(value):
    value = _normalise(value)
    if "fumig" in value:
        return "fumigation"
    if "product" in value:
        return "product"
    if "pest" in value:
        return "pest_control"
    return "other"


def _categorical_profile(lead):
    source = _source_group(getattr(lead, "sourceoflead", None))

    segment_value = _normalise(getattr(lead, "customersegment", None))
    if "residential" in segment_value:
        segment = "residential"
    elif "industrial" in segment_value or "commercial" in segment_value:
        segment = "commercial"
    else:
        segment = "unknown"

    customer_value = _normalise(getattr(lead, "customer_type", None))
    if customer_value in {"individual", "person"}:
        customer_type = "individual"
    elif customer_value in {"organization", "organisation", "company"}:
        customer_type = "organization"
    else:
        customer_type = "unknown"

    category = _category_group(getattr(lead, "maincategory", None))

    # One universal categorical input, composed only from SEVA lead attributes.
    return "|".join((source, segment, customer_type, category))


def _build_seva_data(queryset=None):
    leads = list(
        queryset if queryset is not None else lead_management.objects.all()
    )
    if not leads:
        return [], {}

    lead_ids = [lead.pk for lead in leads]
    followups_by_lead = defaultdict(list)
    latest_followups = {}

    followups = main_followup.objects.filter(
        lead_id__in=lead_ids
    ).order_by("lead_id", "-id")

    for followup in followups:
        followups_by_lead[followup.lead_id].append(followup)
        latest_followups.setdefault(followup.lead_id, followup)

    records = []

    for lead in leads:
        latest = latest_followups.get(lead.pk)
        followups_for_lead = followups_by_lead[lead.pk]
        enquiry_date = getattr(lead, "enquirydate", None)
        latest_activity = getattr(latest, "created_at", None) if latest else None

        # Model inputs use only the selected lead-creation attributes.
        # Neutral numeric defaults prevent post-outcome activity from leaking.
        records.append({
            "source_crm": "seva",
            "lead_id": str(lead.pk),
            "customer": str(getattr(lead, "customername", "") or "Unnamed Lead"),

            "source_quality": 0.0,
            "stage_strength": 0.0,
            "followup_count": 0,
            "engagement_level": 0.0,
            "lead_age_days": 0.0,
            "activity_age_days": 0,
            "has_quotation": 0,
            "quote_value": 0.0,
            "is_qualified": 0,
            "is_service_lead": 0,
            "lead_type": _categorical_profile(lead),
        })

    return records, latest_followups


def get_seva_lead_features(queryset=None):
    """Map SEVA leads to the existing CRM-independent feature contract."""
    records, _ = _build_seva_data(queryset)
    return records


def get_seva_training_data(queryset=None):
    """Return features aligned with the latest recorded Close Win/Close Loss."""
    leads = list(
        queryset if queryset is not None else lead_management.objects.all()
    )
    feature_records, latest_followups = _build_seva_data(leads)
    features_by_id = {record["lead_id"]: record for record in feature_records}

    training_features = []
    outcome_records = []

    for lead in leads:
        latest = latest_followups.get(lead.pk)
        if not latest:
            continue

        status = str(getattr(latest, "order_status", "") or "").strip().lower()
        if status == "close win":
            converted = True
        elif status == "close loss":
            converted = False
        else:
            continue

        training_features.append(features_by_id[str(lead.pk)])
        outcome_records.append({
            "lead_id": str(lead.pk),
            "converted": converted,
        })

    return training_features, outcome_records
