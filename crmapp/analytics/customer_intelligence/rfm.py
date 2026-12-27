
DEFAULT_VALUE_THRESHOLDS = {
    "high": 12,
    "medium": 9,
}


def _quintile_scores(customers, metric, higher_is_better=True):
    """
    Assign scores from 1 to 5 using quintile ranking.

    Best-performing quintile receives 5.
    Lowest-performing quintile receives 1.
    """

    sorted_customers = sorted(
        customers.items(),
        key=lambda item: (
            item[1][metric],
            item[0],
        ),
        reverse=higher_is_better,
    )

    total = len(sorted_customers)
    scores = {}

    for position, (customer_id, data) in enumerate(sorted_customers):
        quintile = min(4, (position * 5) // total)
        score = 5 - quintile
        scores[customer_id] = score

    return scores


def calculate_rfm(transaction_features, analysis_date):
    """
    Calculate Recency, Frequency and Monetary metrics
    with standard 1-5 quintile scores.
    """

    rfm_customers = {}

    for customer_id, data in transaction_features.items():
        frequency = data.get("transaction_count", 0)
        latest_activity = data.get("latest_invoice")
        monetary = float(data.get("monetary", 0) or 0)

        if frequency <= 0 or not latest_activity or monetary <= 0:
            continue

        # Support both date and datetime values.
        if hasattr(latest_activity, "date"):
            latest_activity = latest_activity.date()

        recency = (analysis_date - latest_activity).days

        rfm_customers[customer_id] = {
            "recency": recency,
            "frequency": frequency,
            "monetary": monetary,
        }

    if not rfm_customers:
        return {}

    # R: Lower recency is better.
    r_scores = _quintile_scores(
        rfm_customers,
        "recency",
        higher_is_better=False,
    )

    # F: Higher frequency is better.
    f_scores = _quintile_scores(
        rfm_customers,
        "frequency",
        higher_is_better=True,
    )

    # M: Higher monetary value is better.
    m_scores = _quintile_scores(
        rfm_customers,
        "monetary",
        higher_is_better=True,
    )

    for customer_id, data in rfm_customers.items():
        data["R"] = r_scores[customer_id]
        data["F"] = f_scores[customer_id]
        data["M"] = m_scores[customer_id]

        data["rfm_score"] = (
            f"{data['R']}{data['F']}{data['M']}"
        )

        total_score = (
            data["R"] + data["F"] + data["M"]
        )

        if total_score >= DEFAULT_VALUE_THRESHOLDS["high"]:
            data["customer_value"] = "High Value"
        elif total_score >= DEFAULT_VALUE_THRESHOLDS["medium"]:
            data["customer_value"] = "Medium Value"
        else:
            data["customer_value"] = "Low Value"

    return rfm_customers

def assign_rfm_segment(r_score, f_score):
    """
    Assign one mutually exclusive behavioural segment
    using the customer's R and F scores.

    Covers every possible R/F combination from 1 to 5.
    Existing High/Medium/Low customer_value classification
    is not modified.
    """

    if r_score >= 4 and f_score >= 4:
        return "Champions"

    if r_score == 3 and f_score >= 4:
        return "Loyal Customers"

    if r_score >= 4 and f_score in (2, 3):
        return "Potential Loyalists"

    if r_score == 5 and f_score == 1:
        return "Recent Customers"

    if r_score == 4 and f_score == 1:
        return "Promising Customers"

    if r_score == 3 and f_score <= 3:
        return "Customers Needing Attention"

    if r_score == 2 and f_score in (1, 2):
        return "About to Sleep"

    if r_score == 2 and f_score == 3:
        return "At Risk"

    if r_score <= 2 and f_score >= 4:
        return "Can't Lose Them"

    if r_score == 1 and f_score in (2, 3):
        return "Hibernating"

    if r_score == 1 and f_score == 1:
        return "Lost Customers"

    return "Unclassified"