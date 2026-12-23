"""Offline mock tests for Living Ops v0.2 Tier 1 (Lab Mode) live adapter."""

from __future__ import annotations

import json
import re
import sys

import pytest

from resonance_world.experimental_runtime import living_ops_live
from resonance_world.experimental_runtime.living_ops import (
    DEFAULT_RARE_FALLBACK,
    LivingOpsConfig,
)
from resonance_world.experimental_runtime.living_ops_live import (
    MeteredLiveClient,
    Tier1LiveConfig,
    parse_rare_action,
    run_tier1_live_comparison,
)
from resonance_world.experimental_runtime.send_ledger import PhysicalSendCapExceeded


def _mock_evidence_following_llm(url, api_key, body, timeout_seconds):
    """Offline stand-in that follows retrieved evidence in the prompt."""

    prompt = body["messages"][0]["content"]
    match = re.search(r"service_pair=([a-z]+\+[a-z]+)", prompt)
    pair = match.group(1) if match else ""
    evidence_line = re.search(
        rf"pair={re.escape(pair)} kind=rare action=([a-z_]+) succeeded=True", prompt
    )
    reply = evidence_line.group(1) if evidence_line else DEFAULT_RARE_FALLBACK
    return 200, json.dumps({"choices": [{"message": {"content": reply}}]})


def test_tier1_live_comparison_only_sends_rare_incidents_and_replays(tmp_path) -> None:
    report = run_tier1_live_comparison(
        custody_dir=tmp_path,
        credential_provider=lambda: "sk-test-key",
        arena_config=LivingOpsConfig(generations=3, rare_per_gen=6, routine_per_gen=14),
        live_config=Tier1LiveConfig(send_cap=60),
        http_post=_mock_evidence_following_llm,
    )
    assert report["all_replays_matched"] is True
    assert report["stopped_early_on_cap"] is False
    # 3 gens * 6 rare incidents * 2 arms = 36 live calls (0 routine calls).
    assert report["sends_used"] == 36
    assert report["sends_remaining"] == 24
    assert report["arms"]["RECENCY_ONLY"]["live_calls"] == 18
    assert report["arms"]["INDEXED_INSTITUTION"]["live_calls"] == 18
    assert report["arms"]["RECENCY_ONLY"]["rare_accuracy_later"] == 0.0
    assert report["arms"]["INDEXED_INSTITUTION"]["rare_accuracy_later"] == 1.0
    assert report["indexed_minus_recency_later"] == 1.0


def test_tier1_cap_persists_across_client_reconstruction(tmp_path) -> None:
    cfg = Tier1LiveConfig(send_cap=2)
    first = MeteredLiveClient(
        custody_dir=tmp_path,
        credential_provider=lambda: "sk-key",
        live_config=cfg,
        http_post=_mock_evidence_following_llm,
    )
    assert first.decide_rare_action("a", "service_pair=auth+billing")[1] == "succeeded"
    assert first.decide_rare_action("b", "service_pair=auth+billing")[1] == "succeeded"
    assert first.sends_remaining == 0

    second = MeteredLiveClient(
        custody_dir=tmp_path,
        credential_provider=lambda: "sk-key",
        live_config=cfg,
        http_post=_mock_evidence_following_llm,
    )
    with pytest.raises(PhysicalSendCapExceeded, match="cap exhausted"):
        second.decide_rare_action("c", "service_pair=auth+billing")
    assert second.sends_remaining == 0


def test_tier1_errors_and_malformed_stay_in_denominator_without_leaking_key(
    tmp_path,
) -> None:
    secret = "sk-do-not-leak-in-ledger"
    script = iter(["timeout", "err", (200, '{"choices":[{"message":{"content":"bad_act"}}]}')])

    def scripted_post(url, api_key, body, timeout_seconds):
        item = next(script)
        if item == "timeout":
            raise TimeoutError("timed out")
        if item == "err":
            raise RuntimeError(f"boom Bearer {api_key}")
        return item

    client = MeteredLiveClient(
        custody_dir=tmp_path,
        credential_provider=lambda: secret,
        live_config=Tier1LiveConfig(send_cap=5),
        http_post=scripted_post,
    )
    assert client.decide_rare_action("t1", "p1") == (None, "timeout")
    assert client.decide_rare_action("t2", "p2") == (None, "unknown-outcome")
    assert client.decide_rare_action("t3", "p3") == (None, "malformed-action")
    assert client.sends_used == 3

    ledger_text = next(tmp_path.glob("send-ledger-*.jsonl")).read_text(encoding="utf-8")
    assert secret not in ledger_text


def test_parse_rare_action_strict() -> None:
    assert parse_rare_action("  `circuit_break`  ") == "circuit_break"
    assert parse_rare_action("direct_restart") == "direct_restart"
    assert parse_rare_action("I think maybe circuit_break") is None


def test_tier1_cli_requires_key_and_refuses_relative_custody(
    tmp_path, monkeypatch
) -> None:
    with pytest.raises(ValueError, match="absolute"):
        MeteredLiveClient(custody_dir="relative/dir", credential_provider=lambda: "k")

    monkeypatch.setattr(sys, "argv", ["living_ops_live", "--custody-dir", str(tmp_path)])
    monkeypatch.delenv("ZAI_API_KEY", raising=False)
    with pytest.raises(SystemExit) as exc:
        living_ops_live._main()
    assert exc.value.code == 2


def test_tier1_stops_early_on_consecutive_http_errors(tmp_path) -> None:
    def failing_post(url, api_key, body, timeout_seconds):
        return 429, '{"error":{"message":"rate limit"}}'

    report = run_tier1_live_comparison(
        custody_dir=tmp_path,
        credential_provider=lambda: "sk-test-key",
        arena_config=LivingOpsConfig(generations=3, rare_per_gen=6, routine_per_gen=14),
        live_config=Tier1LiveConfig(send_cap=60, max_consecutive_errors=3),
        http_post=failing_post,
    )
    assert report["stopped_early_on_errors"] is True
    assert report["stopped_early_on_cap"] is False
    assert report["sends_used"] == 3
    assert report["sends_remaining"] == 57
    assert report["http_status_counts"] == {"http-error:429": 3}
    assert report["all_replays_matched"] is True
