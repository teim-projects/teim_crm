
import math

import numpy as np
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score


def evaluate_kmeans(
    X_scaled,
    k_range=range(2, 7),
    random_state=42,
    min_cluster_fraction=0.01,
    absolute_min_cluster_size=5,
):
    """
    Evaluate K-Means using silhouette score and cluster-size checks.

    Rejects solutions that create extremely small clusters.
    """

    n_samples = len(X_scaled)

    if n_samples < 3:
        return []

    n_distinct = len(np.unique(X_scaled, axis=0))

    if n_distinct < 2:
        return []

    min_cluster_size = max(
        absolute_min_cluster_size,
        math.ceil(n_samples * min_cluster_fraction),
    )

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

        unique_labels, cluster_sizes = np.unique(
            labels,
            return_counts=True,
        )

        if len(unique_labels) < 2:
            continue

        if len(unique_labels) >= n_samples:
            continue

        # Reject solutions containing very small clusters.
        if cluster_sizes.min() < min_cluster_size:
            continue

        score = silhouette_score(
            X_scaled,
            labels,
        )

        results.append(
            {
                "k": k,
                "inertia": model.inertia_,
                "silhouette": score,
                "cluster_sizes": cluster_sizes.tolist(),
                "minimum_cluster_size": int(cluster_sizes.min()),
            }
        )

    return results


def fit_kmeans(
    X_scaled,
    n_clusters,
    random_state=42,
):
    """
    Fit the final K-Means model with valid cluster-count bounds.
    """

    n_samples = len(X_scaled)

    if n_samples == 0:
        raise ValueError(
            "Cannot fit K-Means on empty feature data."
        )

    n_distinct = len(np.unique(X_scaled, axis=0))

    effective_k = max(
        1,
        min(int(n_clusters), n_samples, n_distinct),
    )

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
    Choose a safe cluster count when silhouette evaluation
    is not possible.
    """

    n_samples = len(X_scaled)

    if n_samples == 0:
        return None

    n_distinct = len(np.unique(X_scaled, axis=0))

    return max(
        1,
        min(max_k, n_samples, n_distinct),
    )


def select_best_k(evaluation_results):
    """
    Select the K with the highest silhouette score
    among solutions that pass the cluster-size check.
    """

    if not evaluation_results:
        raise ValueError(
            "No valid K-Means evaluation results provided."
        )

    best_result = max(
        evaluation_results,
        key=lambda result: (
            result["silhouette"],
            -result["k"],
        ),
    )

    return best_result["k"]
