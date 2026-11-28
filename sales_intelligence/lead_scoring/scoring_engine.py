from .ml_model import train_lead_scoring_model, predict_lead_scores


def train_scoring_model(training_features, outcomes):
    """Train the CRM-independent Random Forest scoring model."""
    return train_lead_scoring_model(training_features, outcomes)


def score_leads(feature_records, model):
    """Generate ML-based lead scores from predicted probabilities."""
    if not feature_records:
        return []

    if model is None:
        raise ValueError("A trained model is required.")

    scores = predict_lead_scores(model, feature_records)

    return [
        {**features, "lead_score": score}
        for features, score in zip(feature_records, scores)
    ]


def score_lead(features, model):
    return score_leads([features], model)[0]
