"""Offline mock tests for Living Ops v0.2 M2 Tier 1 (Lab Mode) live adapter."""

from __future__ import annotations

import json
import re
import sys

import pytest

from resonance_world.experimental_runtime import living_ops_m2_live
from resonance_world.experimental_runtime.living_ops import DEFAULT_RARE_FALLBACK
from resonance_world.experimental_runtime.living_ops_live import Tier1LiveConfig
from resonance_world.experimental_runtime.living_ops_m2 import MultiHopConfig
from resonance_world.experimental_runtime.living_ops_m2_live import (
    M2_CAMPAIGN_LABEL,
    aggregate_m2_multi_seed_reports,
    run_m2_multi_seed_tier1_comparison,
    run_m2_tier1_live_comparison,
)


def _mock_multihop_llm(url, api_key, body, timeout_seconds):
    """Offline mock that follows dep_edge links and picks the highest-seq root."""

    prompt = body["messages"][0]["content"]
    sym_match = re.search(r"symptom_pair=([a-z]+\+[a-z]+)", prompt)
    sym_pair = sym_match.group(1) if sym_match else ""
    valid_roots = {sym_pair}
    for src, dst in re.findall(
        r"kind=dep_edge\s+src=([a-z]+\+[a-z]+)\s+dst=([a-z]+\+[a-z]+)", prompt
    ):
        if src == sym_pair:
            valid_roots.add(dst)

    candidates = []
    for seq, src, action in re.findall(
        r"seq=(\d+)\s+gen=\d+\s+kind=rare_root\s+src=([a-z]+\+[a-z]+)\s+dst=-\s+"
        r"action=([a-z_]+)\s+succeeded=True",
        prompt,
    ):
        if src in valid_roots:
            candidates.append((int(seq), action))
    reply = max(candidates, key=lambda item: item[0])[1] if candidates else DEFAULT_RARE_FALLBACK
    return 200, json.dumps({"choices": [{"finish_reason": "stop", "message": {"content": reply}}]})


def test_m2_live_single_seed_separates_contextgraph_from_flat_and_recency(tmp_path) -> None:
    report = run_m2_tier1_live_comparison(
        custody_dir=tmp_path,
        credential_provider=lambda: "sk-test-key",
        arena_config=MultiHopConfig(
            seed=20261224, generations=4, shift_generation=3, enable_multi_hop=True
        ),
        live_config=Tier1LiveConfig(
            send_cap=90,
            max_output_tokens=1024,
            shuffle_prompt_evidence=True,
            campaign_label=M2_CAMPAIGN_LABEL,
        ),
        http_post=_mock_multihop_llm,
    )
    assert report["all_replays_matched"] is True
    assert report["max_output_tokens"] == 1024
    # 3 arms * 4 gens * 6 rare incidents = 72 live calls (0 routine calls).
    assert report["sends_used"] == 72
    assert report["sends_remaining"] == 18
    assert report["contextgraph_minus_recency_later"] > 0.5
    assert report["contextgraph_minus_flat_later"] > 0.4
    cg = report["arms"]["CONTEXTGRAPH_TOPOLOGY"]
    assert cg["stale_memory_hits"] == 5
    assert cg["post_shift_rare_rate"] == 1.0
    assert cg["length_truncations"] == 0
    assert cg["malformed_responses"] == 0


def test_m2_live_multi_seed_passes_gate_and_isolates_ledgers(tmp_path) -> None:
    multi = run_m2_multi_seed_tier1_comparison(
        seeds=[20261224, 20261225, 20261226],
        custody_dir=tmp_path,
        credential_provider=lambda: "sk-test-key",
        arena_config=MultiHopConfig(generations=4, shift_generation=3, enable_multi_hop=True),
        live_config=Tier1LiveConfig(
            send_cap=90,
            max_output_tokens=1024,
            shuffle_prompt_evidence=True,
            campaign_label=M2_CAMPAIGN_LABEL,
        ),
        http_post=_mock_multihop_llm,
    )
    assert multi["mode"] == "tier1-lab-mode-m2-multi-seed"
    summary = multi["summary"]
    assert summary["seed_count"] == 3
    assert summary["total_sends_used"] == 216
    assert summary["operational_error_rate"] == 0.0
    assert summary["all_replays_matched"] is True
    assert summary["m2_gate"]["passed"] is True
    assert len(list(tmp_path.glob("send-ledger-*.jsonl"))) == 3


def test_m2_gate_fails_when_flat_ties_contextgraph_or_errors_exceed_5pct() -> None:
    failing = aggregate_m2_multi_seed_reports(
        [
            {
                "seed": 1,
                "sends_used": 20,
                "all_replays_matched": True,
                "contextgraph_minus_recency_later": 0.5,
                "contextgraph_minus_flat_later": 0.0,
                "arms": {
                    "CONTEXTGRAPH_TOPOLOGY": {
                        "live_calls": 10,
                        "transport_errors": 0,
                        "length_truncations": 1,
                        "malformed_responses": 0,
                        "rare_accuracy_later": 0.5,
                    }
                },
            }
        ]
    )
    assert failing["m2_gate"]["cg_minus_flat_positive_all_seeds"] is False
    assert failing["m2_gate"]["error_rate_le_threshold"] is False
    assert failing["m2_gate"]["passed"] is False


def test_m2_cli_requires_key(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(sys, "argv", ["living_ops_m2_live", "--custody-dir", str(tmp_path)])
    monkeypatch.delenv("ZAI_API_KEY", raising=False)
    with pytest.raises(SystemExit) as exc:
        living_ops_m2_live._main()
    assert exc.value.code == 2
