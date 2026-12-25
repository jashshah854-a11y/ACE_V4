from importlib.util import find_spec
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from intake import stream_loader
from intake.stream_loader import prepare_run_data


pytestmark = pytest.mark.skipif(
    find_spec("pyarrow") is None and find_spec("fastparquet") is None,
    reason="stream ingestion requires a Parquet engine",
)


def test_new_baseline_is_encoded_once_and_survives_a_retry(tmp_path, monkeypatch):
    source = tmp_path / "input.csv"
    run = tmp_path / "run"
    source.write_text("amount\n10\n20\n", encoding="utf-8")
    monkeypatch.setattr(stream_loader, "_BASELINE_COPY_MIN_BYTES", 1, raising=False)
    with patch.object(pd.DataFrame, "to_parquet", autospec=True,
                      side_effect=pd.DataFrame.to_parquet) as encode:
        prepare_run_data(str(source), str(run))
        assert encode.call_count == 1

    sample = run / "artifacts" / "sample.parquet"
    baseline = run / "artifacts" / "baseline_sample.parquet"
    original = baseline.read_bytes()
    assert sample.read_bytes() == original
    assert pd.read_parquet(baseline)["amount"].tolist() == [10, 20]

    source.write_text("amount\n30\n40\n", encoding="utf-8")
    prepare_run_data(str(source), str(run))
    assert pd.read_parquet(sample)["amount"].tolist() == [30, 40]
    assert baseline.read_bytes() == original


def test_failed_copy_does_not_leave_a_partial_baseline(tmp_path, monkeypatch):
    source = tmp_path / "input.csv"
    run = tmp_path / "run"
    source.write_text("amount\n3\n9\n", encoding="utf-8")
    monkeypatch.setattr(stream_loader, "_BASELINE_COPY_MIN_BYTES", 1, raising=False)

    partial_paths = []

    def fail_copy(src, dst):
        partial_paths.append(dst)
        dst.write_bytes(b"partial")
        raise OSError("simulated short write")

    with monkeypatch.context() as context:
        context.setattr("intake.stream_loader.shutil.copy", fail_copy)
        with pytest.raises(OSError, match="simulated short write"):
            prepare_run_data(str(source), str(run))

    baseline = run / "artifacts" / "baseline_sample.parquet"
    assert len(partial_paths) == 1 and not partial_paths[0].exists()
    assert (run / "artifacts" / "baseline_profile.json").exists()
    assert pd.read_parquet(run / "artifacts" / "sample.parquet")["amount"].tolist() == [3, 9]
    assert not baseline.exists()
    prepare_run_data(str(source), str(run))
    assert pd.read_parquet(baseline)["amount"].tolist() == [3, 9]


def test_failed_profile_keeps_current_sample_without_publishing_baseline(tmp_path, monkeypatch):
    source = tmp_path / "input.csv"
    run = tmp_path / "run"
    source.write_text("amount\n3\n9\n", encoding="utf-8")

    def fail_profile(frame):
        raise ValueError("profile unavailable")

    with monkeypatch.context() as context:
        context.setattr("intake.stream_loader.profile_dataframe", fail_profile)
        with pytest.raises(ValueError, match="profile unavailable"):
            prepare_run_data(str(source), str(run))
    assert pd.read_parquet(run / "artifacts" / "sample.parquet")["amount"].tolist() == [3, 9]
    assert not (run / "artifacts" / "baseline_sample.parquet").exists()
    source.write_text("amount\n11\n22\n", encoding="utf-8")
    prepare_run_data(str(source), str(run))
    assert pd.read_parquet(run / "artifacts" / "baseline_sample.parquet")["amount"].tolist() == [11, 22]


def test_small_sample_uses_the_direct_encoder(tmp_path):
    source, run = tmp_path / "input.csv", tmp_path / "run"
    source.write_text("amount\n3\n9\n", encoding="utf-8")
    with patch.object(pd.DataFrame, "to_parquet", autospec=True,
                      side_effect=pd.DataFrame.to_parquet) as encode:
        prepare_run_data(str(source), str(run))
    assert encode.call_count == 2
    baseline = run / "artifacts" / "baseline_sample.parquet"
    assert baseline.stat().st_size < stream_loader._BASELINE_COPY_MIN_BYTES
    assert pd.read_parquet(baseline)["amount"].tolist() == [3, 9]


def test_default_threshold_reuses_a_large_parquet_file(tmp_path):
    frame = pd.DataFrame(np.random.default_rng(7).normal(size=(10_000, 12)),
                         columns=[f"measure_{i}" for i in range(12)])
    sample, baseline = tmp_path / "sample.parquet", tmp_path / "baseline_sample.parquet"
    frame.to_parquet(sample, index=False)
    assert sample.stat().st_size >= stream_loader._BASELINE_COPY_MIN_BYTES
    with patch.object(pd.DataFrame, "to_parquet", side_effect=AssertionError("encoded twice")):
        stream_loader._save_initial_sample_baseline(frame, sample, baseline)
    assert baseline.read_bytes() == sample.read_bytes()


def test_encode_failure_precedes_profile_writes(tmp_path, monkeypatch):
    source = tmp_path / "input.csv"
    run = tmp_path / "run"
    source.write_text("amount\n3\n9\n", encoding="utf-8")

    def fail_encode(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(pd.DataFrame, "to_parquet", fail_encode)
    with pytest.raises(OSError, match="disk full"):
        prepare_run_data(str(source), str(run))
    assert not (run / "artifacts" / "schema_profile.json").exists()
    assert not (run / "artifacts" / "baseline_profile.json").exists()
    assert not (run / "artifacts" / "baseline_sample.parquet").exists()
