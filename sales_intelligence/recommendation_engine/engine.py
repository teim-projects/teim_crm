"""CRM-independent recommendations based on recorded sales activity."""


def get_lead_recommendation(lead):
    """Recommend a next action using recorded CRM activity."""

    score = lead.get("lead_score")
    followups = lead.get("followup_count") or 0
    activity_age = lead.get("activity_age_days")
    has_quotation = bool(lead.get("has_quotation", False))

    if has_quotation:
        bucket = "Quotation Follow-up"
        reason = "A quotation is recorded for this lead."
        action = (
            "Review the quotation status, check the customer's response, "
            "address outstanding questions, and agree on the next step."
        )

    elif followups == 0:
        bucket = "Needs Engagement"
        reason = "No follow-up activity is recorded for this lead."
        action = (
            "Review the customer's details, confirm their requirements "
            "and budget, and record the contact outcome."
        )

    elif activity_age is None or activity_age > 7:
        bucket = "Follow-up Overdue"
        reason = "The last recorded activity is missing or more than seven days old."
        action = (
            "Review the last interaction, reconnect where appropriate, "
            "and record the next follow-up."
        )

    else:
        bucket = "Needs Sales Progress"
        reason = "The lead has recorded activity and needs its next sales step."
        action = (
            "Review the current sales stage, clarify outstanding "
            "requirements, and record the next appropriate sales step."
        )

    return {
        "lead_id": lead.get("lead_id"),
        "customer": lead.get("customer"),
        "lead_score": score,
        "bucket": bucket,
        "reason": reason,
        "recommended_action": action,
    }


def recommend_leads(scored_leads):
    return [get_lead_recommendation(lead) for lead in scored_leads]


def bucket_leads(recommendations):
    buckets = {}

    for recommendation in recommendations:
        bucket_name = recommendation["bucket"]

        if bucket_name not in buckets:
            buckets[bucket_name] = {
                "bucket": bucket_name,
                "count": 0,
                "leads": [],
            }

        buckets[bucket_name]["count"] += 1
        buckets[bucket_name]["leads"].append(recommendation)

    return list(buckets.values())
