from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from core import analytics


@pytest.mark.parametrize("copy_on_write", [False, True])
@pytest.mark.parametrize("existing_cluster", [
    [10] * 9,
    ["original"] * 9,
])
def test_fingerprints_preserve_input_without_a_full_deep_copy(copy_on_write, existing_cluster):
    df = pd.DataFrame({"value": range(9), "income": range(10, 19), "cluster": existing_cluster,
                       "unused": ["text"] * 9}, index=range(20, 29))
    original = df.copy()
    feature_plan = SimpleNamespace(clustering_features=["value"], persona_features=["cluster"],
                                   risk_features=[], value_features=[])
    roles = {"income_like": ["income", "absent"], "unmapped": ["unused"],
             "id_fields": ["value"], "multiple": ["value", "income", "income"]}
    schema = SimpleNamespace(feature_plan=feature_plan, normalization_plan={},
                             model_dump=lambda: {}, semantic_roles=SimpleNamespace(model_dump=lambda: roles))
    copy_frame = pd.DataFrame.copy
    get_item = pd.DataFrame.__getitem__
    wide_deep_copies = []
    sliced_columns = []

    def record_copy(frame, deep=True):
        if deep and {"unused", "risk_score"} <= set(frame.columns):
            wide_deep_copies.append(frame.shape)
        return copy_frame(frame, deep=deep)

    def fit_for_k(n_clusters, **_):
        return SimpleNamespace(fit_predict=lambda matrix: np.arange(len(matrix)) % n_clusters)

    def record_slice(frame, key):
        if isinstance(key, pd.Series) and key.dtype == bool and "cluster" in frame.columns:
            sliced_columns.append(set(frame.columns))
        return get_item(frame, key)

    with pd.option_context("mode.copy_on_write", copy_on_write), \
         patch.object(pd.DataFrame, "copy", record_copy), \
         patch.object(pd.DataFrame, "__getitem__", record_slice), \
         patch.object(analytics, "KMeans", side_effect=fit_for_k), \
         patch.object(analytics, "silhouette_score", return_value=0.5):
        result = analytics.run_universal_clustering(df, schema)

    assert wide_deep_copies == []
    assert sliced_columns == [{"value", "income", "cluster"}] * 3
    assert result["labels"] == [0, 1, 2] * 3
    assert result["sizes"] == [3, 3, 3]
    for k in range(3):
        means = result["fingerprints"][f"cluster_{k}"]["feature_means"]
        assert means["value"] == k + 3
        if isinstance(existing_cluster[0], int):
            assert means["cluster"] == k
        else:
            assert "cluster" not in means
        assert result["fingerprints"][f"cluster_{k}"]["role_summaries"] == {
            "income_like": k + 13, "unmapped": 0.0, "multiple": (3 * k + 29) / 3,
        }
    pd.testing.assert_frame_equal(df, original)
    result["labels"][0] = 99
    pd.testing.assert_frame_equal(df, original)
    df.loc[df.index[0], "value"] = -1000
    assert result["fingerprints"]["cluster_0"]["feature_means"]["value"] == 3
