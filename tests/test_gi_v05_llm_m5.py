"""Zero-GPU tests for GI-v0.5 LLM-Proposed M5 Induction, C > 0 Break-Even & RB > 0."""

from __future__ import annotations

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
    MockLLMM5ProposerBackend,
    PrecedentLedgerEntry,
    compute_brier_calibration_summary,
    compute_precedent_digest,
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
