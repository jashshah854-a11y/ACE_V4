from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd

from core import analytics


def test_large_k_sweep_draws_once_and_scores_the_same_rows_and_labels():
    n = 10_031
    frame = pd.DataFrame({"value": np.arange(n)}, index=np.arange(n) + 50_000)
    feature_plan = SimpleNamespace(clustering_features=["value"], persona_features=[],
                                   risk_features=[], value_features=[])
    schema = SimpleNamespace(feature_plan=feature_plan, normalization_plan={},
                             model_dump=lambda: {}, semantic_roles=SimpleNamespace(model_dump=lambda: {}))
    expected = np.random.RandomState(42).choice(n, 10_000, replace=False)
    global_state = np.random.get_state()
    scored = []

    def fit_for_k(n_clusters, **_):
        labels = np.arange(n) % n_clusters
        return SimpleNamespace(fit_predict=lambda matrix: labels)

    def score(rows, labels):
        k = len(scored) + 3
        np.testing.assert_array_equal(rows.index, frame.index.take(expected))
        np.testing.assert_array_equal(labels, expected % k)
        scored.append(k)
        return 0.75 if k in (4, 5) else 0.5

    with patch.object(analytics, "KMeans", side_effect=fit_for_k), \
         patch.object(analytics, "silhouette_score", side_effect=score), \
         patch.object(np.random, "RandomState", wraps=np.random.RandomState) as rng:
        result = analytics.run_universal_clustering(frame, schema)

    assert scored == list(range(3, 9))
    rng.assert_called_once_with(42)
    np.testing.assert_equal(np.random.get_state(), global_state)
    assert result["k"] == 4
    assert result["silhouette"] == 0.75
    assert result["labels"] == (np.arange(n) % 4).tolist()
    assert result["sizes"] == [2508, 2508, 2508, 2507]
