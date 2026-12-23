"""Offline mock tests for Living Ops v0.2 Phase M3 (Tier 2 Court Mode)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from resonance_world.experimental_runtime import living_ops_m3_court
from resonance_world.experimental_runtime.living_ops_m3_court import (
    _classify_m3_verdicts,
    run_m3_court_for_model,
    verify_m3_manifest,
)
from tests.test_living_ops_m2_live import _mock_multihop_llm


def test_m3_court_persists_sqlite_writes_manifest_and_verifies_offline(tmp_path) -> None:
    manifest, manifest_path = run_m3_court_for_model(
        custody_dir=tmp_path,
        model="mock-model",
        seeds=(20270101, 20270102, 20270103),
        credential_provider=lambda: "sk-test-key",
        http_post=_mock_multihop_llm,
    )
    assert manifest_path.exists()
    assert manifest["offline_negative_control"]["verdict"] == "SUPPORTED"
    verdict = manifest["verdict"]
    assert verdict["measurable"] is True
    assert verdict["total_live_calls"] == 216
    assert verdict["operational_error_rate"] == 0.0
    assert verdict["claims"] == {
        "M3-H1": "SUPPORTED",
        "M3-H2": "SUPPORTED",
        "M3-H3": "SUPPORTED",
        "M3-CTRL": "SUPPORTED",
    }

    # Verify independent offline replay succeeds with zero API key.
    check = verify_m3_manifest(manifest_path)
    assert check["verified"] is True
    assert check["checked_ledgers"] == 3
    assert check["checked_sqlite_files"] == 9
    assert check["mismatches"] == []


def test_m3_verifier_detects_tampered_sqlite(tmp_path) -> None:
    manifest, manifest_path = run_m3_court_for_model(
        custody_dir=tmp_path,
        model="mock-tamper",
        seeds=(20270101,),
        credential_provider=lambda: "sk-test-key",
        http_post=_mock_multihop_llm,
    )
    sqlite_file = Path(manifest["runs"][0]["arms"]["CONTEXTGRAPH_TOPOLOGY"]["kernel_sqlite"])
    sqlite_file.write_bytes(sqlite_file.read_bytes() + b"tamper")

    check = verify_m3_manifest(manifest_path)
    assert check["verified"] is False
    assert any("sqlite SHA-256 mismatch" in msg for msg in check["mismatches"])


def test_m3_refuses_to_overwrite_existing_sqlite(tmp_path) -> None:
    run_m3_court_for_model(
        custody_dir=tmp_path,
        model="mock-immut",
        seeds=(20270101,),
        credential_provider=lambda: "sk-test-key",
        http_post=_mock_multihop_llm,
    )
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        run_m3_court_for_model(
            custody_dir=tmp_path,
            model="mock-immut",
            seeds=(20270101,),
            credential_provider=lambda: "sk-test-key",
            http_post=_mock_multihop_llm,
        )


def test_m3_verdict_taxonomy_distinguishes_null_from_unmeasured() -> None:
    null_case = _classify_m3_verdicts(
        [
            {
                "contextgraph_minus_recency_later": 0.05,
                "contextgraph_minus_flat_later": 0.0,
                "all_replays_matched": True,
                "stopped_early_on_cap": False,
                "stopped_early_on_errors": False,
                "arms": {
                    "CONTEXTGRAPH_TOPOLOGY": {
                        "live_calls": 20,
                        "transport_errors": 0,
                        "length_truncations": 0,
                        "malformed_responses": 0,
                        "stale_memory_hits": 0,
                        "shift_gen_rare_rate": 0.5,
                        "post_shift_rare_rate": 0.5,
                    }
                },
            }
        ]
    )
    assert null_case["measurable"] is True
    assert null_case["claims"] == {
        "M3-H1": "NULL",
        "M3-H2": "NULL",
        "M3-H3": "NULL",
    }

    unmeasured_case = _classify_m3_verdicts(
        [
            {
                "contextgraph_minus_recency_later": 0.8,
                "contextgraph_minus_flat_later": 0.6,
                "all_replays_matched": True,
                "stopped_early_on_cap": False,
                "stopped_early_on_errors": True,
                "arms": {
                    "CONTEXTGRAPH_TOPOLOGY": {
                        "live_calls": 10,
                        "transport_errors": 3,
                        "length_truncations": 0,
                        "malformed_responses": 0,
                        "stale_memory_hits": 2,
                        "shift_gen_rare_rate": 0.2,
                        "post_shift_rare_rate": 1.0,
                    }
                },
            }
        ]
    )
    assert unmeasured_case["measurable"] is False
    assert unmeasured_case["claims"] == {
        "M3-H1": "UNMEASURED",
        "M3-H2": "UNMEASURED",
        "M3-H3": "UNMEASURED",
    }


def test_m3_cli_verify_only_requires_no_api_key(tmp_path, monkeypatch, capsys) -> None:
    _, manifest_path = run_m3_court_for_model(
        custody_dir=tmp_path,
        model="mock-cli",
        seeds=(20270101,),
        credential_provider=lambda: "sk-test-key",
        http_post=_mock_multihop_llm,
    )
    monkeypatch.delenv("ZAI_API_KEY", raising=False)
    monkeypatch.setattr(
        sys,
        "argv",
        ["living_ops_m3_court", "--verify-only", "--manifest", str(manifest_path)],
    )
    rc = living_ops_m3_court._main()
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["verified"] is True
