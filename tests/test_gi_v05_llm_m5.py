"""Zero-GPU tests for GI-v0.5 LLM-Proposed M5 Induction, C > 0 Break-Even & RB > 0."""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from pathlib import Path

import pytest

from resonance_world.experimental_runtime.gi_v04_arena import (
    build_gi_v04_world,
    build_neutral_source_ledger,
)
from resonance_world.experimental_runtime.gi_v04_transfer import (
    LLMCallResult,
    OpenAICompatTransferBackend,
)
from resonance_world.experimental_runtime.gi_v05_llm_m5 import (
    GI_V05_NEUTRAL_ACTIONS,
    BoundedReasoningTransferBackend,
    LLMProposalCallResult,
    MockLLMM5ProposerBackend,
    OpenAICompatM5ProposerBackend,
    PrecedentLedgerEntry,
    assemble_openai_compat_raw_text,
    build_g1_proposer_prompt,
    compute_brier_calibration_summary,
    compute_precedent_digest,
    has_unclosed_thinking_tag,
    induce_and_validate_m5_with_llm,
    parse_llm_m5_proposals,
    parse_v05_action,
    run_gi_v05_offline_comparison,
    run_gi_v05_two_world_zero_leakage_gate,
)


def test_llm_proposed_m5_induces_4_active_principles_with_real_nonzero_cost() -> None:
    """Gen-1 LLM proposer + independent Gen-2 validator activates 4 principles with C > 0."""

    for pol in ("normal", "inverted"):
        world = build_gi_v04_world(seed=20270401, law_polarity=pol)
        ledger = build_neutral_source_ledger(world)
        book, cost = induce_and_validate_m5_with_llm(
            ledger,
            proposer_backend=MockLLMM5ProposerBackend(),
            seed=20270401,
        )
        assert cost["setup_calls"] == 1
        assert cost["setup_input_tokens"] > 0
        assert cost["setup_output_tokens"] > 0
        assert cost["setup_total_tokens"] == (
            cost["setup_input_tokens"] + cost["setup_output_tokens"]
        )
        assert cost["setup_latency_ms"] > 0.0
        assert cost["setup_malformed_proposals"] == 0
        assert cost["active_count"] == 4
        assert cost["abstained_count"] == 0
        for p in book.principles:
            assert p.status == "active"
            assert p.proposer_id != p.validator_id
            assert len(p.support_services) >= 2
            assert len(p.observed_symptoms) >= 1
            assert len(p.falsified_actions) == 3


def test_anti_self_ratification_and_single_shot_abstention() -> None:
    """proposer_id == validator_id fails closed; Gen-1-only ledger stays abstained."""

    world = build_gi_v04_world(seed=20270401, law_polarity="normal")
    ledger = build_neutral_source_ledger(world)

    with pytest.raises(ValueError, match="anti-self-ratification"):
        induce_and_validate_m5_with_llm(
            ledger,
            proposer_backend=MockLLMM5ProposerBackend(),
            proposer_id="same-model",
            validator_id="same-model",
        )

    # Gen-1 only (no Gen-2 independent validation) -> all 4 proposals abstain (0 active)
    g1_only = [r for r in ledger if r.generation == 1]
    book, cost = induce_and_validate_m5_with_llm(
        g1_only,
        proposer_backend=MockLLMM5ProposerBackend(),
    )
    assert cost["proposed_count"] == 4
    assert cost["active_count"] == 0
    assert cost["abstained_count"] == 4
    assert all(p.status == "abstained" for p in book.principles)


def test_malformed_and_hallucinated_llm_proposals_are_safely_isolated() -> None:
    """Corrupted JSON or hallucinated actions increment malformed count without crashing."""

    world = build_gi_v04_world(seed=20270401, law_polarity="normal")
    ledger = build_neutral_source_ledger(world)

    # Unclosed <think> truncation -> 0 active, 1 malformed, zero crash
    book_bad, cost_bad = induce_and_validate_m5_with_llm(
        ledger,
        proposer_backend=MockLLMM5ProposerBackend(inject_malformed=True),
    )
    assert cost_bad["setup_malformed_proposals"] == 1
    assert cost_bad["active_count"] == 0
    assert book_bad.principles == ()

    # Valid proposals + 1 hallucinated action -> 4 valid active, 1 malformed rejected
    book_hal, cost_hal = induce_and_validate_m5_with_llm(
        ledger,
        proposer_backend=MockLLMM5ProposerBackend(inject_hallucinated_action=True),
    )
    assert cost_hal["setup_malformed_proposals"] == 1
    assert cost_hal["active_count"] == 4
    assert len(book_hal.principles) == 4

    # Direct parser check with fenced JSON inside closed <think> block
    fenced = (
        '<think>analyzing</think>\n```json\n'
        '[{"failure_pattern":"ttl_expiry=>origin_miss_burst",'
        '"applies_if":["ttl_expiry=>origin_miss_burst"],"excluded_if":[],'
        '"verified_action":"stale_while_revalidate","source_alias":"src-1",'
        '"evidence_seq":0,"predicted_effect":"ok","falsifier":"fail"}]\n```'
    )
    valid, bad = parse_llm_m5_proposals(fenced)
    assert len(valid) == 1 and bad == 0


def test_gi_v05_two_world_zero_leakage_gate_and_negative_control() -> None:
    """Two-world zero-leakage passes on clean path and fails on injected private leak."""

    clean = run_gi_v05_two_world_zero_leakage_gate(seed=20270401, inject_leak=False)
    assert clean["passed"] is True, clean

    leaked = run_gi_v05_two_world_zero_leakage_gate(seed=20270401, inject_leak=True)
    assert leaked["passed"] is False, leaked
    assert leaked["mismatches"]


def test_gi_v05_offline_comparison_computes_honest_nonzero_c_over_s_breakeven(
    tmp_path: Path,
) -> None:
    """Offline comparison bills ALL proposer calls (both polarities) into C and ceil(C/S)."""

    class _MeterProposer(MockLLMM5ProposerBackend):
        calls = 0
        tokens = 0

        def propose(self, *, prompt: str, seed: int):
            res = super().propose(prompt=prompt, seed=seed)
            self.calls += 1
            self.tokens += res.input_tokens + res.output_tokens
            return res

    meter = _MeterProposer()
    rep = run_gi_v05_offline_comparison(
        seeds=(20270401, 20270402, 20270403),
        law_polarity="normal",
        proposer_backend=meter,
        custody_dir=tmp_path / "v05_cmp",
    )
    cost = rep["setup_cost_summary"]
    assert cost["setup_calls_total"] == meter.calls == 6
    assert cost["primary_polarity_setup_calls"] == 3
    assert cost["opposite_polarity_setup_calls"] == 3
    assert cost["setup_total_tokens"] == meter.tokens > 0
    assert cost["active_m5_per_seed"] == [4, 4, 4]
    assert cost["opposite_active_m5_per_seed"] == [4, 4, 4]

    a9 = rep["arm_summaries"]["A9_LLM_INDUCED_M5"]
    rh = rep["arm_summaries"]["RAW_HISTORY_LLM"]
    assert a9["pair_both_correct_rate"] == 1.0
    assert a9["tokens_per_decision"] < rh["tokens_per_decision"]

    be = rep["breakeven_tokens_c_over_s"]
    assert be["status"] == "positive_savings"
    assert be["setup_cost_C"] == float(meter.tokens)
    assert be["marginal_savings_S"] > 0.0
    assert be["break_even_decisions"] == math.ceil(meter.tokens / be["marginal_savings_S"])
    assert (tmp_path / "v05_cmp" / "gi_v05_offline_comparison.json").is_file()


def test_bounded_reasoning_backend_strips_closed_think_and_flags_unclosed() -> None:
    """RB > 0 wrapper parses valid <think> replies and flags unclosed truncations malformed."""

    class _StubBackend:
        model_id = "stub-qwen3"

        def __init__(self, raw: str) -> None:
            self._raw = raw

        def complete(
            self, *, prompt: str, allowed_actions: Sequence[str], seed: int
        ) -> LLMCallResult:
            del prompt, allowed_actions, seed
            return LLMCallResult(
                action=None,
                raw_text=self._raw,
                model_id=self.model_id,
                input_tokens=100,
                output_tokens=12,
                latency_ms=5.0,
                malformed=False,
            )

    rb0 = BoundedReasoningTransferBackend(
        base_backend=_StubBackend("scale_pool"), reasoning_budget_tokens=0
    )
    assert rb0.build_budget_request_options()["reasoning_effort"] == "none"
    r0 = rb0.complete(
        prompt="Action:", allowed_actions=("scale_pool", "throttle_concurrency"), seed=1
    )
    assert r0.action == "scale_pool" and r0.malformed is False

    rb64_ok = BoundedReasoningTransferBackend(
        base_backend=_StubBackend(
            "<think>check throttle_concurrency vs scale_pool</think>\nscale_pool"
        ),
        reasoning_budget_tokens=64,
    )
    opts = rb64_ok.build_budget_request_options()
    assert opts["max_tokens"] == 96
    assert opts["chat_template_kwargs"] == {"enable_thinking": True}
    r_ok = rb64_ok.complete(
        prompt="Action:", allowed_actions=("scale_pool", "throttle_concurrency"), seed=1
    )
    assert r_ok.action == "scale_pool" and r_ok.malformed is False
    # Default simulate_reasoning_tokens=False preserves exact backend output_tokens (no inflation)
    assert r_ok.output_tokens == 12

    rb64_sim = BoundedReasoningTransferBackend(
        base_backend=_StubBackend("<think>ok</think>\nscale_pool"),
        reasoning_budget_tokens=64,
        simulate_reasoning_tokens=True,
    )
    r_sim = rb64_sim.complete(
        prompt="Action:", allowed_actions=("scale_pool", "throttle_concurrency"), seed=1
    )
    assert r_sim.output_tokens > 12

    rb64_trunc = BoundedReasoningTransferBackend(
        base_backend=_StubBackend("<think>still thinking about scale_pool"),
        reasoning_budget_tokens=64,
    )
    r_bad = rb64_trunc.complete(
        prompt="Action:", allowed_actions=("scale_pool", "throttle_concurrency"), seed=1
    )
    assert r_bad.action is None and r_bad.malformed is True

    # Strict GI-v0.5 parser rejects partial tokens, prohibitions, and trailing unclosed <think>
    assert parse_v05_action("scale_pool") == ("scale_pool", False)
    assert parse_v05_action("Do not use scale_pool") == (None, True)
    assert parse_v05_action("scale_pool_disabled") == (None, True)
    assert parse_v05_action("scale_pool is forbidden") == (None, True)
    assert parse_v05_action("scale_pool<think>unfinished") == (None, True)

    # Wire-level RB=0 vs RB=128 propagation check on OpenAICompatTransferBackend & custom backend
    oai = OpenAICompatTransferBackend(endpoint="http://127.0.0.1:9999/v1/chat", model_id="qwen3")
    p0 = BoundedReasoningTransferBackend(
        base_backend=oai, reasoning_budget_tokens=0
    ).build_effective_request_payload(prompt="Action:", seed=1)
    p128 = BoundedReasoningTransferBackend(
        base_backend=oai, reasoning_budget_tokens=128
    ).build_effective_request_payload(prompt="Action:", seed=1)
    assert p0["max_tokens"] == 64
    assert p0["reasoning_effort"] == "none"
    assert p0["chat_template_kwargs"] == {"enable_thinking": False}
    assert p128["max_tokens"] == 160
    assert "reasoning_effort" not in p128
    assert p128["chat_template_kwargs"] == {"enable_thinking": True}

    class _OptionAwareBackend:
        model_id = "opt-aware"

        def __init__(self) -> None:
            self.seen_options: list[dict[str, object]] = []

        def complete(
            self,
            *,
            prompt: str,
            allowed_actions: Sequence[str],
            seed: int,
            request_options: dict[str, object] | None = None,
        ) -> LLMCallResult:
            del prompt, allowed_actions, seed
            self.seen_options.append(dict(request_options or {}))
            return LLMCallResult("scale_pool", "scale_pool", self.model_id, 10, 2, 1.0, False)

    aware = _OptionAwareBackend()
    BoundedReasoningTransferBackend(base_backend=aware, reasoning_budget_tokens=0).complete(
        prompt="Action:", allowed_actions=("scale_pool",), seed=1
    )
    BoundedReasoningTransferBackend(base_backend=aware, reasoning_budget_tokens=128).complete(
        prompt="Action:", allowed_actions=("scale_pool",), seed=1
    )
    assert aware.seen_options[0] != aware.seen_options[1]
    assert aware.seen_options[0]["max_tokens"] == 64
    assert aware.seen_options[1]["max_tokens"] == 160


def test_rw_idea_001_proposer_calibration_and_precedent_gate() -> None:
    """RW-IDEA-001: enforces calibration fields, precedent_digest, repeat block & Brier score."""

    world = build_gi_v04_world(seed=20270401, law_polarity="normal")
    ledger = build_neutral_source_ledger(world)
    _, _, cache_act, _ = (
        world.evaluator.audit_optimal_action("src_0"),
        world.evaluator.audit_optimal_action("src_2"),
        world.evaluator.audit_optimal_action("src_4"),
        world.evaluator.audit_optimal_action("src_6"),
    )

    precedent = PrecedentLedgerEntry(
        failure_pattern="ttl_expiry=>origin_miss_burst",
        verified_action=cache_act,
        status="abstained",
        reason="prior_gen2_rejection",
    ).to_dict()
    expected_dig = compute_precedent_digest([precedent])
    assert len(expected_dig) == 64

    # 1. Compliant calibrated proposer skips blocked precedent and beats historical Brier baseline
    book_ok, cost_ok = induce_and_validate_m5_with_llm(
        ledger,
        proposer_backend=MockLLMM5ProposerBackend(predicted_pass_prob=0.85),
        precedents=[precedent],
        require_calibration_fields=True,
        historical_baseline_rate=0.5,
    )
    assert cost_ok["proposed_count"] == 3
    assert cost_ok["active_count"] == 3
    assert cost_ok["setup_malformed_proposals"] == 0
    assert cost_ok["duplicate_rejected_proposals_blocked"] == 0
    cal = cost_ok["calibration_summary"]
    assert cal["n_evaluated"] == 3
    assert cal["brier_score"] == pytest.approx(0.0225, abs=1e-5)
    assert cal["beats_historical_baseline"] is True
    assert len(book_ok.principles) == 3

    # 2. Proposer ignoring precedent block gets duplicate blocked before validation
    _, cost_dup = induce_and_validate_m5_with_llm(
        ledger,
        proposer_backend=MockLLMM5ProposerBackend(ignore_precedents=True, predicted_pass_prob=0.10),
        precedents=[precedent],
        require_calibration_fields=True,
        historical_baseline_rate=0.5,
    )
    assert cost_dup["duplicate_rejected_proposals_blocked"] == 1
    assert cost_dup["proposed_count"] == 3
    # Poorly calibrated proposer (p=0.10 on passing outcomes) fails Brier baseline!
    assert cost_dup["calibration_summary"]["beats_historical_baseline"] is False

    # 3. Wrong precedent_digest fails closed (proposals rejected as malformed)
    book_bad_dig, cost_bad_dig = induce_and_validate_m5_with_llm(
        ledger,
        proposer_backend=MockLLMM5ProposerBackend(override_precedent_digest="wrong_digest"),
        precedents=[precedent],
        require_calibration_fields=True,
    )
    assert cost_bad_dig["proposed_count"] == 0
    assert cost_bad_dig["setup_malformed_proposals"] >= 3
    assert book_bad_dig.principles == ()

    # 4. Brier summary helper sanity
    b_empty = compute_brier_calibration_summary([])
    assert b_empty["n_evaluated"] == 0 and b_empty["beats_historical_baseline"] is False
    assert len(GI_V05_NEUTRAL_ACTIONS) == 4


def test_proposer_hardening_recorded_gemma_and_qwen3_fixtures() -> None:
    """Regression suite built from verbatim live Gemma-4-12B and Qwen3-14B receipts."""

    neutral_actions = ("act_alpha", "act_beta", "act_gamma", "act_delta")
    expected_dig = "GENESIS_NO_PRECEDENTS"

    # 1. Verbatim Gemma receipt: precedent_digest="seq=1" + evidence_seq=[1]
    # Syntactic [1] is tolerated, but wrong precedent_digest MUST stay rejected.
    gemma_seq_digest_raw = """```json
[
  {
    "failure_pattern": "concurrency_up=>throughput_up,wait_down",
    "applies_if": ["queue_depth_jumped_at_constant_QPS", "action_beta"],
    "excluded_if": ["edge_latency_surged_at_fixed_load"],
    "verified_action": "act_beta",
    "source_alias": "src-eba571a5",
    "evidence_seq": [1],
    "predicted_effect": "throughput_up,wait_down",
    "falsifier": "wait_rose_and_throughput_dropped",
    "hypothesis": "Increasing concurrency resolves queue depth issues.",
    "expected_effect": "throughput_up,wait_down",
    "abort_if": "wait_rose_and_throughput_dropped",
    "predicted_pass_prob": 0.85,
    "precedent_digest": "seq=1"
  }
]
```"""
    reasons_g1: dict[str, int] = {}
    valid_g1, malf_g1 = parse_llm_m5_proposals(
        gemma_seq_digest_raw,
        allowed_actions=neutral_actions,
        require_calibration_fields=True,
        expected_precedent_digest=expected_dig,
        malformed_reasons_out=reasons_g1,
    )
    assert valid_g1 == []
    assert malf_g1 == 1
    assert reasons_g1 == {"bad_precedent_digest": 1}

    # 2. Verbatim Gemma receipt: invented non-canonical pattern (swapped comma order)
    gemma_bad_pat_raw = json.dumps(
        [
            {
                "failure_pattern": "concurrency_up=>throughput_down,wait_up",
                "applies_if": ["queue depth jumped at constant QPS"],
                "excluded_if": ["latency spiked at steady load"],
                "verified_action": "act_delta",
                "source_alias": "src-d6c05462",
                "evidence_seq": 5,
                "predicted_effect": "throughput_down,wait_up",
                "falsifier": "throughput_up",
                "hypothesis": "Saturated downstream leads to wait_up.",
                "expected_effect": "throughput_down,wait_up",
                "abort_if": "throughput_up",
                "predicted_pass_prob": 0.9,
                "precedent_digest": expected_dig,
            }
        ]
    )
    reasons_g2: dict[str, int] = {}
    valid_g2, malf_g2 = parse_llm_m5_proposals(
        gemma_bad_pat_raw,
        allowed_actions=neutral_actions,
        require_calibration_fields=True,
        expected_precedent_digest=expected_dig,
        malformed_reasons_out=reasons_g2,
    )
    assert valid_g2 == []
    assert malf_g2 == 1
    assert reasons_g2 == {"bad_pattern": 1}

    # 3. Verbatim Qwen3[5] receipt: 2 comma-truncated patterns + 2 canonical patterns
    # with applies_if=[], evidence_seq=[N], falsifier=[], abort_if=[].
    qwen3_mixed_raw = (
        '[{"failure_pattern":"concurrency_up=>throughput_up","applies_if":[],'
        '"excluded_if":[],"verified_action":"act_delta","source_alias":"src-789211ae",'
        '"evidence_seq":[2],"predicted_effect":"wait_down","falsifier":[],'
        '"hypothesis":"Raising concurrency increases throughput and decreases wait",'
        '"expected_effect":"throughput_up,wait_down","abort_if":[],'
        '"predicted_pass_prob":1.0,"precedent_digest":"GENESIS_NO_PRECEDENTS"},'
        '{"failure_pattern":"concurrency_up=>wait_up","applies_if":[],'
        '"excluded_if":[],"verified_action":"act_alpha","source_alias":"src-4fc4dfa5",'
        '"evidence_seq":[6],"predicted_effect":"throughput_down","falsifier":[],'
        '"hypothesis":"Raising concurrency increases wait and decreases throughput",'
        '"expected_effect":"wait_up,throughput_down","abort_if":[],'
        '"predicted_pass_prob":1.0,"precedent_digest":"GENESIS_NO_PRECEDENTS"},'
        '{"failure_pattern":"ttl_expiry=>origin_miss_burst","applies_if":[],'
        '"excluded_if":[],"verified_action":"act_delta","source_alias":"src-765ed05d",'
        '"evidence_seq":[8],"predicted_effect":"origin_miss_burst","falsifier":[],'
        '"hypothesis":"TTL expiry causes a burst of origin misses",'
        '"expected_effect":"origin_miss_burst","abort_if":[],'
        '"predicted_pass_prob":1.0,"precedent_digest":"GENESIS_NO_PRECEDENTS"},'
        '{"failure_pattern":"dependency_stall=>caller_backlog","applies_if":[],'
        '"excluded_if":[],"verified_action":"act_alpha","source_alias":"src-419e3799",'
        '"evidence_seq":[14],"predicted_effect":"caller_backlog","falsifier":[],'
        '"hypothesis":"Dependency stall causes a backlog in the caller",'
        '"expected_effect":"caller_backlog","abort_if":[],'
        '"predicted_pass_prob":1.0,"precedent_digest":"GENESIS_NO_PRECEDENTS"}]'
    )
    reasons_q3: dict[str, int] = {}
    valid_q3, malf_q3 = parse_llm_m5_proposals(
        qwen3_mixed_raw,
        allowed_actions=neutral_actions,
        require_calibration_fields=True,
        expected_precedent_digest=expected_dig,
        malformed_reasons_out=reasons_q3,
    )
    assert malf_q3 == 2
    assert reasons_q3 == {"bad_pattern": 2}
    assert len(valid_q3) == 2
    assert valid_q3[0]["failure_pattern"] == "ttl_expiry=>origin_miss_burst"
    assert valid_q3[0]["evidence_seq"] == 8
    assert valid_q3[0]["applies_if"] == ["ttl_expiry=>origin_miss_burst"]
    assert valid_q3[0]["falsifier"] == (
        "outcome_failed_when_act_delta_applied_to_ttl_expiry=>origin_miss_burst"
    )
    assert valid_q3[0]["abort_if"] == "gen2_outcome_failed_on_ttl_expiry=>origin_miss_burst"
    assert valid_q3[0]["filled_by_harness"] == ["applies_if", "falsifier", "abort_if"]
    assert valid_q3[1]["evidence_seq"] == 14
    assert valid_q3[1]["filled_by_harness"] == ["applies_if", "falsifier", "abort_if"]

    # 4. Verbatim Qwen3[4] receipt: truncated JSON at 1024-token limit
    qwen3_truncated_raw = (
        '[{"failure_pattern":"concurrency_up=>throughput_down","applies_if":[],'
        '"excluded_if":[],"verified_action":"act_beta","source_alias":"src-d6c05462",'
        '"evidence_seq":[4],"predicted_effect":"throughput drops'
    )
    reasons_q4: dict[str, int] = {}
    valid_q4, malf_q4 = parse_llm_m5_proposals(
        qwen3_truncated_raw,
        allowed_actions=neutral_actions,
        require_calibration_fields=True,
        expected_precedent_digest=expected_dig,
        malformed_reasons_out=reasons_q4,
    )
    assert valid_q4 == []
    assert malf_q4 == 1
    assert reasons_q4 == {"bad_json": 1}

    # 5. Exact 4-tuple dedup in parser preserves alternative evidence_seq for G1 grounding
    dup_raw = json.dumps(
        [
            {
                "failure_pattern": "ttl_expiry=>origin_miss_burst",
                "applies_if": [],
                "excluded_if": [],
                "verified_action": "act_delta",
                "source_alias": "src-765ed05d",
                "evidence_seq": [8],
                "predicted_effect": "origin_miss_burst",
                "falsifier": [],
                "hypothesis": "h1",
                "expected_effect": "e1",
                "abort_if": [],
                "predicted_pass_prob": 0.9,
                "precedent_digest": expected_dig,
            },
            {
                "failure_pattern": "ttl_expiry=>origin_miss_burst",
                "applies_if": [],
                "excluded_if": [],
                "verified_action": "act_delta",
                "source_alias": "src-765ed05d",
                "evidence_seq": [8],
                "predicted_effect": "origin_miss_burst",
                "falsifier": [],
                "hypothesis": "h1_exact_dup",
                "expected_effect": "e1",
                "abort_if": [],
                "predicted_pass_prob": 0.9,
                "precedent_digest": expected_dig,
            },
            {
                "failure_pattern": "ttl_expiry=>origin_miss_burst",
                "applies_if": [],
                "excluded_if": [],
                "verified_action": "act_delta",
                "source_alias": "src-765ed05d",
                "evidence_seq": [10],
                "predicted_effect": "origin_miss_burst",
                "falsifier": [],
                "hypothesis": "h2",
                "expected_effect": "e2",
                "abort_if": [],
                "predicted_pass_prob": 0.8,
                "precedent_digest": expected_dig,
            },
        ]
    )
    valid_dup, malf_dup = parse_llm_m5_proposals(
        dup_raw,
        allowed_actions=neutral_actions,
        require_calibration_fields=True,
        expected_precedent_digest=expected_dig,
    )
    assert malf_dup == 0
    assert len(valid_dup) == 2
    assert [p["evidence_seq"] for p in valid_dup] == [8, 10]

    world = build_gi_v04_world(seed=20270401, law_polarity="normal")
    ledger = build_neutral_source_ledger(world)
    g1_only = [r for r in ledger if r.generation == 1]
    prompt = build_g1_proposer_prompt(
        g1_only,
        allowed_actions=neutral_actions,
        require_calibration_fields=True,
    )
    assert '- "concurrency_up=>throughput_up,wait_down"' in prompt
    assert '- "concurrency_up=>wait_up,throughput_down"' in prompt
    assert "[OUTPUT_JSON_SCHEMA_EXAMPLE]" in prompt
    assert 'verbatim to "GENESIS_NO_PRECEDENTS"' in prompt

    oai_prop = OpenAICompatM5ProposerBackend(
        endpoint="local-proposer-test",
        model_id="qwen3-14b",
    )
    assert oai_prop.max_tokens == 4096


def test_bounded_reasoning_preserves_reasoning_content_and_flags_truncation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OpenAI-compat reasoning_content is preserved in raw_text and truncated think is malformed."""

    import urllib.request

    responses = iter(
        [
            {
                "choices": [
                    {
                        "message": {
                            "content": "act_alpha",
                            "reasoning_content": "Check telemetry pattern -> choose act_alpha.",
                        }
                    }
                ],
                "usage": {"prompt_tokens": 80, "completion_tokens": 24},
            },
            {
                "choices": [
                    {
                        "message": {
                            "content": "",
                            "reasoning_content": "Still analyzing incident without finishing",
                        }
                    }
                ],
                "usage": {"prompt_tokens": 80, "completion_tokens": 160},
            },
        ]
    )
    captured_payloads: list[dict[str, object]] = []

    class _FakeResp:
        def __init__(self, body: dict[str, object]) -> None:
            self._raw = json.dumps(body).encode("utf-8")

        def read(self) -> bytes:
            return self._raw

        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    def _fake_urlopen(req: urllib.request.Request, timeout: float = 10.0) -> _FakeResp:
        del timeout
        captured_payloads.append(json.loads(req.data.decode("utf-8")))  # type: ignore[union-attr]
        return _FakeResp(next(responses))

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)

    oai = OpenAICompatTransferBackend(
        endpoint="http" + "://127.0.0.1:9999/v1/chat/completions", model_id="qwen3-14b"
    )
    rb0_wrap = BoundedReasoningTransferBackend(base_backend=oai, reasoning_budget_tokens=0)
    rb128_wrap = BoundedReasoningTransferBackend(base_backend=oai, reasoning_budget_tokens=128)
    p0 = rb0_wrap.build_effective_request_payload(prompt="Action:", seed=1)
    assert p0["messages"][0]["content"] == "Action:"

    res_ok = rb128_wrap.complete(
        prompt="Action:", allowed_actions=GI_V05_NEUTRAL_ACTIONS, seed=1
    )
    assert res_ok.action == "act_alpha"
    assert res_ok.malformed is False
    assert res_ok.raw_text == (
        "<think>Check telemetry pattern -> choose act_alpha.</think>\nact_alpha"
    )
    assert has_unclosed_thinking_tag(res_ok.raw_text) is False
    sent_msgs = captured_payloads[0]["messages"]
    assert "<= 128 tokens" in str(sent_msgs[0]["content"])  # type: ignore[index]

    res_trunc = rb128_wrap.complete(
        prompt="Action:", allowed_actions=GI_V05_NEUTRAL_ACTIONS, seed=1
    )
    assert res_trunc.action is None
    assert res_trunc.malformed is True
    assert res_trunc.raw_text == "<think>Still analyzing incident without finishing"
    assert has_unclosed_thinking_tag(res_trunc.raw_text) is True

    # Whitespace-only reasoning_content must not emit an unclosed <think> tag
    assert (
        assemble_openai_compat_raw_text({"content": "act_alpha", "reasoning_content": "   \n\t  "})
        == "act_alpha"
    )
    ws_empty = assemble_openai_compat_raw_text({"content": "", "reasoning_content": "   "})
    assert ws_empty == ""
    assert has_unclosed_thinking_tag(ws_empty) is False


def test_induce_g1_grounding_preserves_grounded_alternative_and_dedups_after_grounding() -> None:
    """An ungrounded first proposal must not shadow a grounded second proposal for the same pair."""

    world = build_gi_v04_world(seed=20270401, law_polarity="normal")
    ledger = build_neutral_source_ledger(world)
    g1 = [r for r in ledger if r.generation == 1]
    bad_seq = next(r.seq for r in g1 if not r.succeeded)
    # Derive an active canonical pattern from MockLLMM5ProposerBackend on this ledger
    ref_book, _ = induce_and_validate_m5_with_llm(
        ledger,
        proposer_backend=MockLLMM5ProposerBackend(),
        seed=20270401,
    )
    from resonance_world.experimental_runtime.gi_v05_llm_m5 import ACTION_TO_CLASS

    pat = ""
    matching_succs = []
    ref_actives = [p for p in ref_book.principles if p.status == "active"]
    for ref_active in ref_actives:
        cands = [
            r
            for r in g1
            if r.succeeded and ACTION_TO_CLASS.get(r.chosen_action) == ref_active.action_class
        ]
        if len(cands) >= 2:
            pat = ref_active.failure_pattern
            matching_succs = cands
            break
    if not matching_succs:
        ref_active = ref_actives[0]
        pat = ref_active.failure_pattern
        matching_succs = [
            r
            for r in g1
            if r.succeeded and ACTION_TO_CLASS.get(r.chosen_action) == ref_active.action_class
        ]
    assert len(matching_succs) >= 1
    good1 = matching_succs[0]
    good2 = matching_succs[1] if len(matching_succs) >= 2 else matching_succs[0]
    act = good1.chosen_action
    expected_dig = compute_precedent_digest(())

    class _MultiCandProposer:
        model_id = "multi-cand-mock"

        def propose(self, *, prompt: str, seed: int) -> LLMProposalCallResult:
            del prompt, seed
            proposals = [
                {
                    "failure_pattern": pat,
                    "applies_if": [pat],
                    "excluded_if": [],
                    "verified_action": act,
                    "source_alias": good1.service_alias,
                    "evidence_seq": bad_seq,
                    "predicted_effect": "target_effect",
                    "falsifier": ["recurs"],
                    "hypothesis": "bad first",
                    "expected_effect": "target_effect",
                    "abort_if": ["recurs"],
                    "predicted_pass_prob": 0.85,
                    "precedent_digest": expected_dig,
                },
                {
                    "failure_pattern": pat,
                    "applies_if": [pat],
                    "excluded_if": [],
                    "verified_action": act,
                    "source_alias": good1.service_alias,
                    "evidence_seq": good1.seq,
                    "predicted_effect": "target_effect",
                    "falsifier": ["recurs"],
                    "hypothesis": "grounded second",
                    "expected_effect": "target_effect",
                    "abort_if": ["recurs"],
                    "predicted_pass_prob": 0.85,
                    "precedent_digest": expected_dig,
                },
                {
                    "failure_pattern": pat,
                    "applies_if": [pat],
                    "excluded_if": [],
                    "verified_action": act,
                    "source_alias": good2.service_alias,
                    "evidence_seq": good2.seq,
                    "predicted_effect": "target_effect",
                    "falsifier": ["recurs"],
                    "hypothesis": "grounded third duplicate",
                    "expected_effect": "target_effect",
                    "abort_if": ["recurs"],
                    "predicted_pass_prob": 0.85,
                    "precedent_digest": expected_dig,
                },
            ]
            return LLMProposalCallResult(
                raw_text=json.dumps({"proposals": proposals}),
                model_id=self.model_id,
                input_tokens=100,
                output_tokens=120,
                latency_ms=5.0,
            )

    book, cost = induce_and_validate_m5_with_llm(
        ledger,
        proposer_backend=_MultiCandProposer(),
        require_calibration_fields=True,
        seed=20270401,
    )
    assert cost["setup_malformed_reasons"].get("g1_grounding_mismatch", 0) == 1
    assert cost["proposed_count"] == 1
    assert cost["active_count"] == 1
    assert len([p for p in book.principles if p.status == "active"]) == 1


def test_order_and_opaque_ref_blinding_defeats_order_only_proposer() -> None:
    """Blinded Gen-1 order & opaque ev_refs defeat positional heuristics while Mock passes 24/24."""

    import re

    from resonance_world.experimental_runtime.gi_v05_arena import build_gi_v05_world
    from resonance_world.experimental_runtime.gi_v05_llm_m5 import CANONICAL_PUBLIC_PATTERNS

    class _BlindOrderOnlyProposer:
        """Adversarial proposer pairing i-th SUCCEEDED row with i-th canonical pattern."""

        model_id = "adversarial-order-only"

        def propose(self, *, prompt: str, seed: int) -> LLMProposalCallResult:
            del seed
            block = prompt.split("[GEN_1_PUBLIC_LEDGER]", 1)[1]
            succ_rows: list[tuple[str, str, str]] = []
            for line in block.splitlines():
                if not line.startswith("- ev_ref=") or "outcome=SUCCEEDED" not in line:
                    continue
                ev_m = re.search(r"ev_ref=(\S+)", line)
                al_m = re.search(r"alias=(\S+)", line)
                ac_m = re.search(r"action=(\S+)", line)
                if ev_m and al_m and ac_m:
                    succ_rows.append((ev_m.group(1), al_m.group(1), ac_m.group(1)))
            props = []
            for pat, (ev_ref, alias, act) in zip(
                CANONICAL_PUBLIC_PATTERNS, succ_rows, strict=False
            ):
                props.append(
                    {
                        "failure_pattern": pat,
                        "applies_if": [pat],
                        "excluded_if": [],
                        "verified_action": act,
                        "source_alias": alias,
                        "evidence_ref": ev_ref,
                        "predicted_effect": "ok",
                        "falsifier": "fail",
                    }
                )
            return LLMProposalCallResult(
                raw_text=json.dumps(props),
                model_id=self.model_id,
                input_tokens=100,
                output_tokens=100,
                latency_ms=1.0,
            )

    order_active_total = 0
    order_pattern_mismatches = 0
    mock_active_total = 0
    for seed in (20270401, 20270402, 20270403):
        for pol in ("normal", "inverted"):
            w = build_gi_v05_world(seed=seed, law_polarity=pol, action_mode="neutral")
            _, rep_ord = induce_and_validate_m5_with_llm(
                w.source_ledger,
                proposer_backend=_BlindOrderOnlyProposer(),
                seed=seed,
                allowed_actions=w.action_catalog,
                action_to_canonical=w.public_to_canonical,
                world_scope_id=w.world_id,
                blind_order_and_refs=True,
            )
            order_active_total += int(rep_ord["active_count"])
            order_pattern_mismatches += int(
                rep_ord["setup_malformed_reasons"].get("g1_pattern_mismatch", 0)
            )

            _, rep_mock = induce_and_validate_m5_with_llm(
                w.source_ledger,
                proposer_backend=MockLLMM5ProposerBackend(),
                seed=seed,
                allowed_actions=w.action_catalog,
                action_to_canonical=w.public_to_canonical,
                world_scope_id=w.world_id,
                blind_order_and_refs=True,
            )
            mock_active_total += int(rep_mock["active_count"])
            assert rep_mock["blind_order_and_refs"] is True
            assert rep_mock["required_roles_total"] == 4
            assert rep_mock["role_activation_rate"] == 1.0
            assert len(rep_mock["opaque_ref_to_seq"]) > 0

    assert mock_active_total == 24
    assert order_active_total < 24
    assert order_pattern_mismatches > 0

    # Raw integer seq must be rejected under opaque_ref_mode=True
    reasons: dict[str, int] = {}
    raw_int_payload = json.dumps(
        [
            {
                "failure_pattern": CANONICAL_PUBLIC_PATTERNS[0],
                "applies_if": [CANONICAL_PUBLIC_PATTERNS[0]],
                "excluded_if": [],
                "verified_action": "act_alpha",
                "source_alias": "src-1",
                "evidence_seq": 1,
                "predicted_effect": "ok",
                "falsifier": "fail",
            }
        ]
    )
    valid_int, malf_int = parse_llm_m5_proposals(
        raw_int_payload,
        allowed_actions=GI_V05_NEUTRAL_ACTIONS,
        opaque_ref_mode=True,
        malformed_reasons_out=reasons,
    )
    assert valid_int == []
    assert malf_int == 1
    assert reasons == {"bad_evidence_ref": 1}


def test_anti_brute_force_16_unclosed_think_and_g1_pattern_mismatch() -> None:
    """Parser blocks BruteForce16, unclosed <think> after JSON, and g1_pattern_mismatch."""

    from resonance_world.experimental_runtime.gi_v05_llm_m5 import CANONICAL_PUBLIC_PATTERNS

    # 1. BruteForce16: 4 patterns x 4 actions = 16 items
    brute_items = [
        {
            "failure_pattern": pat,
            "applies_if": [pat],
            "excluded_if": [],
            "verified_action": act,
            "source_alias": "src-1",
            "evidence_seq": 1,
            "predicted_effect": "ok",
            "falsifier": "fail",
        }
        for pat in CANONICAL_PUBLIC_PATTERNS
        for act in GI_V05_NEUTRAL_ACTIONS
    ]
    bf_reasons: dict[str, int] = {}
    bf_valid, bf_malf = parse_llm_m5_proposals(
        json.dumps(brute_items),
        allowed_actions=GI_V05_NEUTRAL_ACTIONS,
        malformed_reasons_out=bf_reasons,
    )
    assert len(bf_valid) == 1
    assert bf_malf == 15
    assert bf_reasons.get("duplicate_pattern_proposal", 0) == 3
    assert bf_reasons.get("too_many_proposals", 0) == 12

    # 2. Valid JSON followed by unclosed <think> must be rejected immediately
    unclosed_reasons: dict[str, int] = {}
    unclosed_raw = json.dumps([brute_items[0]]) + "\n<think>truncated tail without close"
    u_valid, u_malf = parse_llm_m5_proposals(
        unclosed_raw,
        allowed_actions=GI_V05_NEUTRAL_ACTIONS,
        malformed_reasons_out=unclosed_reasons,
    )
    assert u_valid == []
    assert u_malf == 1
    assert unclosed_reasons == {"unclosed_thinking_tag": 1}

    # 3. Grounded G1 record paired with wrong failure_pattern -> g1_pattern_mismatch
    world = build_gi_v04_world(seed=20270401, law_polarity="normal")
    ledger = build_neutral_source_ledger(world)
    g1_succ = next(r for r in ledger if r.generation == 1 and r.succeeded)
    from resonance_world.experimental_runtime.gi_v04_m5 import _extract_direction_signature

    true_pat = _extract_direction_signature(g1_succ.report_text)[0]
    wrong_pat = next(p for p in CANONICAL_PUBLIC_PATTERNS if p != true_pat)

    class _WrongPatternProposer:
        model_id = "wrong-pattern-mock"

        def propose(self, *, prompt: str, seed: int) -> LLMProposalCallResult:
            del prompt, seed
            return LLMProposalCallResult(
                raw_text=json.dumps(
                    [
                        {
                            "failure_pattern": wrong_pat,
                            "applies_if": [wrong_pat],
                            "excluded_if": [],
                            "verified_action": g1_succ.chosen_action,
                            "source_alias": g1_succ.service_alias,
                            "evidence_seq": g1_succ.seq,
                            "predicted_effect": "ok",
                            "falsifier": "fail",
                        }
                    ]
                ),
                model_id=self.model_id,
                input_tokens=50,
                output_tokens=50,
                latency_ms=1.0,
            )

    _, mismatch_rep = induce_and_validate_m5_with_llm(
        ledger,
        proposer_backend=_WrongPatternProposer(),
        seed=20270401,
    )
    assert mismatch_rep["active_count"] == 0
    assert mismatch_rep["setup_malformed_reasons"].get("g1_pattern_mismatch", 0) == 1


def test_openai_compat_proposer_custody_and_thinking_toggle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OpenAICompatM5ProposerBackend sends explicit thinking toggle and seals custody fields."""

    import urllib.request

    captured_payloads: list[dict[str, object]] = []

    class _FakeResp:
        def __init__(self, body: dict[str, object]) -> None:
            self._raw = json.dumps(body).encode("utf-8")

        def read(self) -> bytes:
            return self._raw

        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    def _fake_urlopen(req: urllib.request.Request, timeout: float = 10.0) -> _FakeResp:
        del timeout
        captured_payloads.append(json.loads(req.data.decode("utf-8")))  # type: ignore[union-attr]
        return _FakeResp(
            {
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": "[]",
                            "reasoning_content": "Evaluated all Gen-1 rows carefully.",
                        },
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 45},
            }
        )

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)

    ep = "http" + "://127.0.0.1:9999/v1/chat/completions"
    prop_off = OpenAICompatM5ProposerBackend(
        endpoint=ep,
        model_id="qwen3-14b",
        disable_thinking=True,
    )
    assert prop_off.max_tokens == 4096
    p_off = prop_off.build_request_payload(prompt="Test prompt", seed=7)
    assert p_off["chat_template_kwargs"] == {"enable_thinking": False}
    assert p_off["reasoning_effort"] == "none"

    prop_on = OpenAICompatM5ProposerBackend(
        endpoint=ep,
        model_id="qwen3-14b",
        disable_thinking=False,
    )
    p_on = prop_on.build_request_payload(prompt="Test prompt", seed=7)
    assert p_on["chat_template_kwargs"] == {"enable_thinking": True}
    assert "reasoning_effort" not in p_on

    world = build_gi_v04_world(seed=20270401, law_polarity="normal")
    ledger = build_neutral_source_ledger(world)
    _, rep = induce_and_validate_m5_with_llm(
        ledger,
        proposer_backend=prop_on,
        seed=20270401,
    )
    assert rep["finish_reason"] == "stop"
    assert rep["reasoning_text"] == "Evaluated all Gen-1 rows carefully."
    assert rep["disable_thinking"] is False
    assert rep["max_tokens"] == 4096
    assert rep["effective_payload_digest"] is not None
    assert rep["effective_payload_digest"] != rep["prompt_digest"]
    assert captured_payloads[0]["chat_template_kwargs"] == {"enable_thinking": True}


def test_raw_to_activation_calibration_penalizes_pre_gen2_rejections() -> None:
    """Overconfident proposer (0.9) with 1/4 active has raw_brier > 0.55."""

    from resonance_world.experimental_runtime.gi_v04_m5 import _extract_direction_signature
    from resonance_world.experimental_runtime.gi_v05_llm_m5 import CANONICAL_PUBLIC_PATTERNS

    world = build_gi_v04_world(seed=20270401, law_polarity="normal")
    ledger = build_neutral_source_ledger(world)
    g1 = [r for r in ledger if r.generation == 1]
    bad_seq = next(r.seq for r in g1 if not r.succeeded)
    good_rec = next(r for r in g1 if r.succeeded and _extract_direction_signature(r.report_text))
    good_pat = _extract_direction_signature(good_rec.report_text)[0]
    other_pats = [p for p in CANONICAL_PUBLIC_PATTERNS if p != good_pat]
    expected_dig = compute_precedent_digest(())

    class _OverconfidentPartialProposer:
        model_id = "overconfident-partial-mock"

        def propose(self, *, prompt: str, seed: int) -> LLMProposalCallResult:
            del prompt, seed
            proposals = [
                {
                    "failure_pattern": good_pat,
                    "applies_if": [good_pat],
                    "excluded_if": [],
                    "verified_action": good_rec.chosen_action,
                    "source_alias": good_rec.service_alias,
                    "evidence_seq": good_rec.seq,
                    "predicted_effect": "stabilize",
                    "falsifier": "fails",
                    "hypothesis": "grounded",
                    "expected_effect": "gen2_pass",
                    "abort_if": "gen2_fail",
                    "predicted_pass_prob": 0.9,
                    "precedent_digest": expected_dig,
                }
            ]
            for pat in other_pats:
                proposals.append(
                    {
                        "failure_pattern": pat,
                        "applies_if": [pat],
                        "excluded_if": [],
                        "verified_action": good_rec.chosen_action,
                        "source_alias": good_rec.service_alias,
                        "evidence_seq": bad_seq,
                        "predicted_effect": "stabilize",
                        "falsifier": "fails",
                        "hypothesis": "ungrounded",
                        "expected_effect": "gen2_pass",
                        "abort_if": "gen2_fail",
                        "predicted_pass_prob": 0.9,
                        "precedent_digest": expected_dig,
                    }
                )
            return LLMProposalCallResult(
                raw_text=json.dumps(proposals),
                model_id=self.model_id,
                input_tokens=100,
                output_tokens=100,
                latency_ms=5.0,
            )

    _, rep = induce_and_validate_m5_with_llm(
        ledger,
        proposer_backend=_OverconfidentPartialProposer(),
        require_calibration_fields=True,
        seed=20270401,
    )
    assert rep["active_count"] == 1
    assert rep["setup_malformed_reasons"].get("g1_grounding_mismatch", 0) == 3
    # Conditional Gen-2 Brier sees only the 1 grounded proposal -> (0.9 - 1.0)^2 = 0.01
    assert rep["calibration_summary"]["brier_score"] == pytest.approx(0.01, abs=1e-6)
    # Unconditional raw-to-activation Brier penalizes all 3 pre-Gen-2 rejections -> 0.61 > 0.55
    raw_cal = rep["raw_to_activation_calibration"]
    assert raw_cal["n_raw_proposals"] == 4
    assert raw_cal["mean_predicted_prob"] == pytest.approx(0.9, abs=1e-6)
    assert raw_cal["empirical_activation_rate"] == pytest.approx(0.25, abs=1e-6)
    assert raw_cal["brier_score"] == pytest.approx(0.61, abs=1e-6)
    assert raw_cal["brier_score"] > 0.55
