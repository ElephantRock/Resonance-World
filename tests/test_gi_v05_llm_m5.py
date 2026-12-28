"""Zero-GPU tests for GI-v0.5 LLM-Proposed M5 Induction, C > 0 Break-Even & RB > 0."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from resonance_world.experimental_runtime.gi_v04_arena import (
    build_gi_v04_world,
    build_neutral_source_ledger,
)
from resonance_world.experimental_runtime.gi_v04_transfer import LLMCallResult
from resonance_world.experimental_runtime.gi_v05_llm_m5 import (
    BoundedReasoningTransferBackend,
    MockLLMM5ProposerBackend,
    induce_and_validate_m5_with_llm,
    parse_llm_m5_proposals,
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
    """Offline comparison yields C > 0, S > 0, and finite positive break-even ceil(C/S)."""

    rep = run_gi_v05_offline_comparison(
        seeds=(20270401, 20270402, 20270403),
        law_polarity="normal",
        custody_dir=tmp_path / "v05_cmp",
    )
    assert rep["setup_cost_summary"]["setup_calls_total"] == 3
    assert rep["setup_cost_summary"]["setup_total_tokens"] > 0
    assert rep["setup_cost_summary"]["active_m5_per_seed"] == [4, 4, 4]

    a9 = rep["arm_summaries"]["A9_LLM_INDUCED_M5"]
    rh = rep["arm_summaries"]["RAW_HISTORY_LLM"]
    assert a9["pair_both_correct_rate"] == 1.0
    assert a9["tokens_per_decision"] < rh["tokens_per_decision"]

    be = rep["breakeven_tokens_c_over_s"]
    assert be["status"] == "positive_savings"
    assert be["setup_cost_C"] > 0.0
    assert be["marginal_savings_S"] > 0.0
    assert be["break_even_decisions"] is not None and be["break_even_decisions"] > 0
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
