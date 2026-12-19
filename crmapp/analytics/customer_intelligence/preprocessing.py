
import numpy as np
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import StandardScaler


DEFAULT_CLUSTER_FEATURES = [
    "lead_count",
    "active_leads",
    "followup_count",
    "payment_count",
    "completed_service_count",
    "amc_contract_count",
    "days_since_last_activity",
]


def prepare_customer_features(
    customer_features,
    feature_names=None,
    log_transform_features=None,
):
    """
    Prepare customer-level behavioral features for K-Means.

    Steps:
    1. Select meaningful CRM activity features.
    2. Convert values to numeric.
    3. Handle missing values using the median.
    4. Log-transform skewed activity counts.
    5. Standardize features.
    """

    feature_names = feature_names or DEFAULT_CLUSTER_FEATURES

    log_transform_features = (
        log_transform_features
        if log_transform_features is not None
        else [
            "lead_count",
            "active_leads",
            "followup_count",
            "payment_count",
            "completed_service_count",
            "amc_contract_count",
            "days_since_last_activity",
        ]
    )

    if not customer_features:
        empty_matrix = np.empty((0, len(feature_names)), dtype=float)

        return {
            "customer_ids": [],
            "feature_names": feature_names,
            "X": empty_matrix,
            "X_scaled": empty_matrix.copy(),
            "imputer": None,
            "scaler": None,
        }

    customer_ids = [
        customer["customer_id"]
        for customer in customer_features
    ]

    matrix = []

    for customer in customer_features:
        row = []

        for feature in feature_names:
            value = customer.get(feature)

            try:
                value = float(value)
            except (TypeError, ValueError):
                value = np.nan

            if not np.isfinite(value):
                value = np.nan

            row.append(value)

        matrix.append(row)

    X = np.array(matrix, dtype=float)

    # Remove features that contain no usable values or have no variation.
    valid_columns = [
        index
        for index in range(X.shape[1])
        if np.isfinite(X[:, index]).any()
        and np.nanstd(X[:, index]) > 0
    ]

    if not valid_columns:
        empty_matrix = np.empty((len(customer_ids), 0), dtype=float)

        return {
            "customer_ids": customer_ids,
            "feature_names": [],
            "X": empty_matrix,
            "X_scaled": empty_matrix.copy(),
            "imputer": None,
            "scaler": None,
        }

    X = X[:, valid_columns]
    feature_names = [
        feature_names[index]
        for index in valid_columns
    ]

    imputer = SimpleImputer(strategy="median")
    X = imputer.fit_transform(X)

    for index, feature in enumerate(feature_names):
        if feature in log_transform_features:
            X[:, index] = np.log1p(np.maximum(X[:, index], 0))

    scaler = StandardScaler()
    X_scaled = scaler.fit_transform(X)

    return {
        "customer_ids": customer_ids,
        "feature_names": feature_names,
        "X": X,
        "X_scaled": X_scaled,
        "imputer": imputer,
        "scaler": scaler,
    }
