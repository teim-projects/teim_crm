import numpy as np
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score


def evaluate_kmeans(
    X_scaled,
    k_range=range(2, 7),
    random_state=42,
):
    """
    Evaluate K-Means for multiple values of K.

    Returns inertia and silhouette score for each valid K.
    Silhouette score requires at least 3 samples and 2 <= n_labels < n_samples.
    """

    n_samples = len(X_scaled)
    if n_samples < 3:
        return []

    n_distinct = len(np.unique(X_scaled, axis=0))
    if n_distinct < 2:
        return []

    results = []

    for k in k_range:
        if k < 2 or k >= n_samples or k > n_distinct:
            continue

        model = KMeans(
            n_clusters=k,
            random_state=random_state,
            n_init=10,
        )

        labels = model.fit_predict(X_scaled)
        n_labels = len(np.unique(labels))

        if not (1 < n_labels < n_samples):
            continue

        results.append(
            {
                "k": k,
                "inertia": model.inertia_,
                "silhouette": silhouette_score(
                    X_scaled,
                    labels,
                ),
            }
        )

    return results


def fit_kmeans(
    X_scaled,
    n_clusters,
    random_state=42,
):
    """
    Fit the final K-Means model, clamping n_clusters to valid bounds.
    """

    n_samples = len(X_scaled)
    if n_samples == 0:
        raise ValueError("Cannot fit K-Means on empty feature data.")

    n_distinct = len(np.unique(X_scaled, axis=0))
    effective_k = max(1, min(int(n_clusters), n_samples, n_distinct))

    model = KMeans(
        n_clusters=effective_k,
        random_state=random_state,
        n_init=10,
    )

    labels = model.fit_predict(X_scaled)

    return {
        "model": model,
        "labels": labels,
        "n_clusters": effective_k,
    }


def select_fallback_k(X_scaled, max_k=2):
    """
    Choose a safe cluster count when silhouette evaluation is not possible
    (e.g., fewer than 3 samples or fewer than 2 distinct feature vectors).
    """

    n_samples = len(X_scaled)
    if n_samples == 0:
        return None

    n_distinct = len(np.unique(X_scaled, axis=0))
    return max(1, min(max_k, n_samples, n_distinct))


def select_best_k(evaluation_results):
    """
    Select K using the highest silhouette score.

    Inertia is retained as an evaluation metric,
    while silhouette score determines the recommended K.
    """

    if not evaluation_results:
        raise ValueError(
            "No K-Means evaluation results provided."
        )

    best_result = max(
        evaluation_results,
        key=lambda result: result["silhouette"],
    )

    return best_result["k"]