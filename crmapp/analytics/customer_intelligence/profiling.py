
def profile_clusters(
    customer_features,
    labels,
    feature_names,
):
    """
    Generate business-friendly K-Means cluster profiles.
    """

    if len(customer_features) != len(labels):
        raise ValueError(
            "Customer features and cluster labels "
            "must have the same length."
        )

    clusters = {}

    for customer, label in zip(customer_features, labels):
        clusters.setdefault(int(label), []).append(customer)

    profiles = []
    total_customers = len(customer_features)

    for cluster, members in sorted(clusters.items()):
        profile = {
            "cluster": cluster,
            "customer_count": len(members),
            "customer_percentage": round(
                len(members) / total_customers * 100, 2
            ) if total_customers else 0,
        }

        for feature in feature_names:
            values = [
                float(customer.get(feature, 0) or 0)
                for customer in members
            ]

            profile[f"avg_{feature}"] = round(
                sum(values) / len(values), 2
            )

        profiles.append(profile)

    # Assign business-friendly names using actual cluster averages.
    for profile in profiles:
        lead = profile.get("avg_lead_count", 0)
        active = profile.get("avg_active_leads", 0)
        followups = profile.get("avg_followup_count", 0)
        payments = profile.get("avg_payment_count", 0)
        services = profile.get("avg_completed_service_count", 0)
        amc = profile.get("avg_amc_contract_count", 0)
        inactivity = profile.get("avg_days_since_last_activity", 0)

        # Customers without recent transaction/service activity.
        if inactivity >= 1800:

            if lead < 0.5 and active < 0.5 and followups < 0.5:
                name = "No Recorded Engagement"
                description = (
                    "Customers with no meaningful recorded lead, "
                    "follow-up, payment or service activity."
                )
                action = (
                    "Verify customer records and initiate re-engagement campaigns."
                )

            elif followups >= 0.5:
                name = "Lead Follow-up Customers"
                description = (
                    "Customers with recorded leads and follow-up interactions, "
                    "but limited recent service or transaction activity."
                )
                action = (
                    "Review pending opportunities and prioritize lead conversion."
                )

            elif active >= 0.5:
                name = "Active Lead Prospects"
                description = (
                    "Customers with active leads but limited recorded "
                    "follow-up or completed business activity."
                )
                action = (
                    "Schedule follow-ups and move active leads towards conversion."
                )

            else:
                name = "Inactive CRM Prospects"
                description = (
                    "Customers with limited recent recorded business activity."
                )
                action = (
                    "Validate customer details and assess re-engagement potential."
                )

        elif amc >= max(payments, services, 0.5):
            name = "AMC Customers"
            description = (
                "Customers with comparatively strong AMC contract activity."
            )
            action = (
                "Focus on contract retention, renewals and service quality."
            )

        elif services >= max(payments, amc, 0.5):
            name = "Service-Oriented Customers"
            description = (
                "Customers whose recorded activity is primarily completed services."
            )
            action = (
                "Promote maintenance plans and relevant service offerings."
            )

        elif payments >= max(services, amc, 0.5):
            name = "Payment-Active Customers"
            description = (
                "Customers showing comparatively stronger payment activity."
            )
            action = (
                "Encourage repeat business and relevant cross-selling."
            )

        else:
            name = "Moderate Activity Customers"
            description = (
                "Customers showing some recorded activity across CRM touchpoints."
            )
            action = (
                "Maintain engagement and identify further business opportunities."
            )

        profile["cluster_name"] = name
        profile["description"] = description
        profile["recommended_action"] = action

    return profiles
