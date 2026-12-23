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
    DEFAULT_SEED,
    MeteredLiveClient,
    Tier1LiveConfig,
    aggregate_multi_seed_reports,
    parse_rare_action,
    run_multi_seed_tier1_comparison,
    run_tier1_live_comparison,
)
from resonance_world.experimental_runtime.send_ledger import PhysicalSendCapExceeded


def _mock_evidence_following_llm(url, api_key, body, timeout_seconds):
    """Offline stand-in that picks the highest-seq matching rare succeeded claim."""

    prompt = body["messages"][0]["content"]
    match = re.search(r"service_pair=([a-z]+\+[a-z]+)", prompt)
    pair = match.group(1) if match else ""
    matches = re.findall(
        rf"seq=(\d+)\s+gen=\d+\s+pair={re.escape(pair)}\s+kind=rare\s+action=([a-z_]+)\s+succeeded=True",
        prompt,
    )
    if matches:
        reply = max(matches, key=lambda item: int(item[0]))[1]
    else:
        reply = DEFAULT_RARE_FALLBACK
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


def test_tier1_regime_shift_penalizes_stale_memory_and_recovers(tmp_path) -> None:
    report = run_tier1_live_comparison(
        custody_dir=tmp_path,
        credential_provider=lambda: "sk-test-key",
        arena_config=LivingOpsConfig(
            generations=4, rare_per_gen=6, routine_per_gen=14, shift_generation=3
        ),
        live_config=Tier1LiveConfig(send_cap=60),
        http_post=_mock_evidence_following_llm,
    )
    assert report["all_replays_matched"] is True
    assert report["shift_generation"] == 3
    assert report["sends_used"] == 48
    idx = report["arms"]["INDEXED_INSTITUTION"]
    assert idx["stale_memory_hits"] > 0
    assert idx["per_generation_rare_rate"][1] == 1.0
    assert idx["shift_gen_rare_rate"] < 1.0
    assert idx["post_shift_rare_rate"] == 1.0


def test_tier1_distractors_and_shuffle_preserve_budget_and_test_seq_ranking(
    tmp_path,
) -> None:
    seen_prompts: list[str] = []

    def recording_highest_seq_post(url, api_key, body, timeout_seconds):
        seen_prompts.append(body["messages"][0]["content"])
        return _mock_evidence_following_llm(url, api_key, body, timeout_seconds)

    def naive_first_match_post(url, api_key, body, timeout_seconds):
        prompt = body["messages"][0]["content"]
        match = re.search(r"service_pair=([a-z]+\+[a-z]+)", prompt)
        pair = match.group(1) if match else ""
        first = re.search(
            rf"pair={re.escape(pair)}\s+kind=rare\s+action=([a-z_]+)\s+succeeded=True",
            prompt,
        )
        reply = first.group(1) if first else DEFAULT_RARE_FALLBACK
        return 200, json.dumps({"choices": [{"message": {"content": reply}}]})  # noqa: E501

    clean_cfg = Tier1LiveConfig(send_cap=60)
    hard_cfg = Tier1LiveConfig(
        send_cap=60, distractors_per_prompt=2, shuffle_prompt_evidence=True
    )
    assert hard_cfg.campaign_id() != clean_cfg.campaign_id()

    strong = run_tier1_live_comparison(
        custody_dir=tmp_path / "strong",
        credential_provider=lambda: "sk-test-key",
        arena_config=LivingOpsConfig(
            generations=3, rare_per_gen=6, routine_per_gen=14, retrieval_budget=4
        ),
        live_config=hard_cfg,
        http_post=recording_highest_seq_post,
    )
    assert strong["all_replays_matched"] is True
    assert strong["distractors_per_prompt"] == 2
    assert strong["shuffle_prompt_evidence"] is True
    assert strong["arms"]["INDEXED_INSTITUTION"]["rare_accuracy_later"] == 1.0
    assert strong["arms"]["RECENCY_ONLY"]["rare_accuracy_later"] == 0.0
    for prompt in seen_prompts:
        evidence_lines = [line for line in prompt.splitlines() if line.startswith("- seq=")]
        assert len(evidence_lines) <= 4

    naive = run_tier1_live_comparison(
        custody_dir=tmp_path / "naive",
        credential_provider=lambda: "sk-test-key",
        arena_config=LivingOpsConfig(
            generations=3, rare_per_gen=6, routine_per_gen=14, retrieval_budget=4
        ),
        live_config=hard_cfg,
        http_post=naive_first_match_post,
    )
    assert naive["arms"]["INDEXED_INSTITUTION"]["rare_accuracy_later"] < 1.0


def test_tier1_separates_length_truncations_from_malformed_responses(tmp_path) -> None:
    assert Tier1LiveConfig().max_output_tokens == 1024
    calls = {"n": 0}

    def mixed_post(url, api_key, body, timeout_seconds):
        calls["n"] += 1
        if calls["n"] == 1:
            # Reasoning consumed all tokens: empty content + finish_reason=length.
            return 200, json.dumps(
                {"choices": [{"finish_reason": "length", "message": {"content": ""}}]}
            )
        if calls["n"] == 2:
            # Truncated partial text + finish_reason=length.
            return 200, json.dumps(
                {
                    "choices": [
                        {"finish_reason": "length", "message": {"content": "circuit_"}}
                    ]
                }
            )
        if calls["n"] == 3:
            # Genuine formatting error with normal stop.
            return 200, json.dumps(
                {
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {"content": "I choose circuit_break"},
                        }
                    ]
                }
            )
        return _mock_evidence_following_llm(url, api_key, body, timeout_seconds)

    report = run_tier1_live_comparison(
        custody_dir=tmp_path,
        credential_provider=lambda: "sk-test-key",
        arena_config=LivingOpsConfig(generations=2, rare_per_gen=2, routine_per_gen=4),
        live_config=Tier1LiveConfig(send_cap=20),
        http_post=mixed_post,
    )
    assert report["max_output_tokens"] == 1024
    assert report["all_replays_matched"] is True
    rec = report["arms"]["RECENCY_ONLY"]
    assert rec["length_truncations"] == 2
    assert rec["malformed_responses"] == 1
    assert rec["transport_errors"] == 0
    idx = report["arms"]["INDEXED_INSTITUTION"]
    assert idx["length_truncations"] == 0
    assert idx["malformed_responses"] == 0


def test_tier1_seed_campaign_id_isolation_and_multi_seed_gate(tmp_path) -> None:
    default_cfg = Tier1LiveConfig(
        model="glm-5.3-Flash", distractors_per_prompt=2, shuffle_prompt_evidence=True
    )
    same_seed_cfg = Tier1LiveConfig(
        model="glm-5.3-Flash",
        distractors_per_prompt=2,
        shuffle_prompt_evidence=True,
        seed=DEFAULT_SEED,
    )
    other_seed_cfg = Tier1LiveConfig(
        model="glm-5.3-Flash",
        distractors_per_prompt=2,
        shuffle_prompt_evidence=True,
        seed=DEFAULT_SEED + 1,
    )
    assert default_cfg.campaign_id() == same_seed_cfg.campaign_id()
    assert default_cfg.campaign_id() != other_seed_cfg.campaign_id()

    multi = run_multi_seed_tier1_comparison(
        seeds=[20261223, 20261224, 20261225],
        custody_dir=tmp_path,
        credential_provider=lambda: "sk-test-key",
        arena_config=LivingOpsConfig(
            generations=4, rare_per_gen=6, routine_per_gen=14, shift_generation=3
        ),
        live_config=Tier1LiveConfig(
            send_cap=60, distractors_per_prompt=2, shuffle_prompt_evidence=True
        ),
        http_post=_mock_evidence_following_llm,
    )
    assert multi["mode"] == "tier1-lab-mode-multi-seed"
    summary = multi["summary"]
    assert summary["seed_count"] == 3
    assert summary["seeds"] == [20261223, 20261224, 20261225]
    assert summary["total_sends_used"] == 144
    assert summary["operational_error_rate"] == 0.0
    assert summary["all_replays_matched"] is True
    assert summary["m1_gate"]["passed"] is True
    assert len(list(tmp_path.glob("send-ledger-*.jsonl"))) == 3

    failing = aggregate_multi_seed_reports(
        [
            {
                "seed": 1,
                "sends_used": 10,
                "all_replays_matched": True,
                "indexed_minus_recency_later": 0.25,
                "arms": {
                    "INDEXED_INSTITUTION": {
                        "live_calls": 10,
                        "transport_errors": 0,
                        "length_truncations": 1,
                        "malformed_responses": 0,
                        "rare_accuracy_later": 0.25,
                    }
                },
            }
        ]
    )
    assert failing["operational_error_rate"] == 0.1
    assert failing["m1_gate"]["delta_ge_threshold_all_seeds"] is False
    assert failing["m1_gate"]["error_rate_le_threshold"] is False
    assert failing["m1_gate"]["passed"] is False
