"""Report containing ML-generated lead scores."""


def create_scoring_report(scored_leads):
    return {
        "total_leads": len(scored_leads),
        "model": "Random Forest Classifier",
        "model_type": "development",
        "production_ready": False,
        "scoring_notice": (
            "Experimental ML scores trained on synthetic data. "
            "Not validated for production use."
        ),
        "leads": [
            {
                "lead_id": lead.get("lead_id"),
                "customer": lead.get("customer"),
                "lead_score": lead.get("lead_score"),
            }
            for lead in scored_leads
        ],
    }
