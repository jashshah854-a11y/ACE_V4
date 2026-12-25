from unittest.mock import Mock, patch

import pandas as pd
import pytest

from agents import scanner
from core.data_profile import build_data_profile
from schema_scanner.scanner import scan_dataset


@pytest.mark.parametrize("cached", [False, True])
def test_scanner_parses_one_csv_and_writes_both_artifacts(tmp_path, monkeypatch, cached):
    source = tmp_path / "cleaned_uploaded.csv"
    source.write_text("amount,units\n3,1\n6,2\n9,3\n", encoding="utf-8")
    expected_scan = scan_dataset(str(source))
    expected_profile = build_data_profile(pd.read_csv(source))
    monkeypatch.setattr(scanner, "load_cache", lambda key: expected_profile if cached else None)
    save = Mock()
    monkeypatch.setattr(scanner, "save_cache", save)
    state = Mock(run_path=tmp_path)
    state.get_file_path.return_value = str(source)

    with patch.object(pd, "read_csv", wraps=pd.read_csv) as read_csv:
        scanner.ScannerAgent(None, state).run()

    assert read_csv.call_count == 1
    artifacts = dict(call.args for call in state.write.call_args_list)
    assert artifacts["data_profile_pending"] == expected_profile
    assert artifacts["schema_scan_output"] == {**expected_scan, "quality_score": 1.0}
    assert expected_profile["row_count"] == 3
    assert expected_scan["stats"]["amount"]["mean"] == 6
    assert save.call_count == int(not cached)


def test_path_scanner_still_returns_error_for_an_unreadable_file(tmp_path):
    scan = scan_dataset(str(tmp_path / "missing.csv"))
    assert scan["error"].startswith("Failed to load dataset:")


def test_profile_can_retry_after_scan_read_failed(tmp_path, monkeypatch):
    source = tmp_path / "cleaned_uploaded.csv"
    source.write_text("amount\n3\n9\n", encoding="utf-8")
    state = Mock(run_path=tmp_path)
    state.get_file_path.return_value = str(source)
    monkeypatch.setattr(scanner, "load_cache", lambda key: None)
    monkeypatch.setattr(scanner, "save_cache", Mock())
    recovered = pd.read_csv(source)

    with patch.object(pd, "read_csv", side_effect=[OSError("temporary read failure"), recovered]) as read:
        scanner.ScannerAgent(None, state).run()

    artifacts = dict(call.args for call in state.write.call_args_list)
    assert read.call_count == 2
    assert "temporary read failure" in artifacts["schema_scan_output"]["error"]
    assert artifacts["data_profile_pending"]["row_count"] == 2
