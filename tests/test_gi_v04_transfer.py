"""Offline zero-GPU tests for GI-v0.4.2 frozen transfer pilot & pre-call prompt audit."""

from __future__ import annotations

from pathlib import Path

from resonance_world.experimental_runtime.gi_v04_arena import (
    ArmMemoryState,
    PublicIncidentReport,
    build_gi_v04_world,
    build_neutral_source_ledger,
    run_two_world_leakage_gate,
)
from resonance_world.experimental_runtime.gi_v04_transfer import (
    GI_V04_2_ARMS,
    MockTransferLLMBackend,
    audit_transfer_prompts_before_call,
    build_transfer_prompt,
    parse_v04_action,
    prepare_arm_memories,
    run_gi_v04_2_transfer_pilot,
)


def test_pre_call_prompt_audit_passes_clean_and_catches_violations() -> None:
    """Pre-call audit passes clean 6-arm memories and catches leakage/truncation/abstained M5."""

    world = build_gi_v04_world(seed=20270401, law_polarity="normal")
    ledger = build_neutral_source_ledger(world)
    memories, setup_meta = prepare_arm_memories(source_ledger=ledger, arms=GI_V04_2_ARMS)
    assert setup_meta["m5_active_count"] == 2
    assert setup_meta["m5_abstained_count"] == 2

    clean = audit_transfer_prompts_before_call(
        world=world, source_ledger=ledger, memories=memories
    )
    assert clean["passed"] is True, clean
    assert clean["full_ledger_fit"] is True
    assert clean["a8_minus_m5_equivalent"] is True

    # Violation 1: truncate RAW_HISTORY_LLM source ledger -> must fail full-fit audit
    bad_hist = dict(memories)
    trunc_mem = ArmMemoryState.from_dict(memories["RAW_HISTORY_LLM"].to_dict())
    trunc_mem.public_ledger = trunc_mem.public_ledger[:4]
    bad_hist["RAW_HISTORY_LLM"] = trunc_mem
    res_trunc = audit_transfer_prompts_before_call(
        world=world, source_ledger=ledger, memories=bad_hist
    )
    assert res_trunc["passed"] is False
    assert res_trunc["full_ledger_fit"] is False

    # Violation 2: leak an abstained M5 principle into A9 -> must fail audit
    bad_m5 = dict(memories)
    leaked_m5 = ArmMemoryState.from_dict(memories["A9_ABSTRACT_PRINCIPLES"].to_dict())
    leaked_m5.m5_principles.append(
        {"principle_id": "p-bad", "status": "abstained", "action_class": "expand_capacity"}
    )
    bad_m5["A9_ABSTRACT_PRINCIPLES"] = leaked_m5
    res_m5 = audit_transfer_prompts_before_call(
        world=world, source_ledger=ledger, memories=bad_m5
    )
    assert res_m5["passed"] is False
    assert any("non-active M5" in v for v in res_m5["violations"])


def test_gi_v04_2_offline_mock_pilot_3_seeds_6_arms_and_custody(tmp_path: Path) -> None:
    """Full 3-seed, 6-arm offline pilot verifies G1/G2 split, discordance, cost, and custody."""

    report = run_gi_v04_2_transfer_pilot(
        custody_dir=tmp_path / "pilot",
        llm_backend=MockTransferLLMBackend(),
    )
    assert report["claim_status"] == "exploratory_pilot_only"
    assert report["pre_call_audits_passed"] is True
    assert report["custody_verification"]["verified"] is True, report["custody_verification"]
    # 3 seeds * 6 arms * 12 transfer decisions = 216 total decisions
    assert report["custody_verification"]["total_decisions"] == 216
    # 2 deterministic arms (72 decisions, 0 LLM calls) + 4 LLM arms (144 LLM calls)
    assert report["custody_verification"]["total_llm_calls"] == 144

    for arm in GI_V04_2_ARMS:
        s = report["arm_summaries"][arm]
        assert s["decisions_total"] == 36
        assert s["pairs_total"] == 18
        assert set(s["by_axis"].keys()) == {"paraphrase", "causal_inversion", "local_law_shift"}
        for axis_metrics in s["by_axis"].values():
            assert axis_metrics["pairs_total"] == 6
        assert 0.0 <= s["g1_pair_rate"] <= 1.0
        assert 0.0 <= s["g2_pair_rate"] <= 1.0

    # Paired discordance against A9 is computed for all 5 competitors
    assert set(report["paired_discordance_vs_a9"].keys()) == set(GI_V04_2_ARMS) - {
        "A9_ABSTRACT_PRINCIPLES"
    }
    for disc in report["paired_discordance_vs_a9"].values():
        assert disc["paired_units"] == 18
        assert (
            disc["a9_only_wins"] + disc["comp_only_wins"] + disc["both_win"] + disc["both_lose"]
            == 18
        )

    # Decisive control RAW_HISTORY_LLM achieves 100% on mock pilot (full ledger access)
    assert report["arm_summaries"]["RAW_HISTORY_LLM"]["pair_both_correct_rate"] == 1.0


def test_gi_v04_2_malformed_response_counted_separately_and_inverted_polarity(
    tmp_path: Path,
) -> None:
    """Malformed LLM outputs are flagged in denominator; inverted polarity flips RAW_HISTORY/A9."""

    act, bad = parse_v04_action("scale_pool")
    assert act == "scale_pool" and bad is False
    act2, bad2 = parse_v04_action("scale_pool or throttle_concurrency")
    assert act2 is None and bad2 is True

    world = build_gi_v04_world(seed=20270401, law_polarity="normal")
    target_alias = world.transfer_cases[0].service_alias
    malformed_report = run_gi_v04_2_transfer_pilot(
        custody_dir=tmp_path / "malformed",
        llm_backend=MockTransferLLMBackend(malformed_service_aliases=frozenset({target_alias})),
        seeds=(20270401,),
        arms=("RAW_LLM", "RAW_HISTORY_LLM", "A9_ABSTRACT_PRINCIPLES"),
        plan_id="gi-v04-2-malformed-test",
    )
    assert malformed_report["custody_verification"]["verified"] is True
    for arm in ("RAW_LLM", "RAW_HISTORY_LLM", "A9_ABSTRACT_PRINCIPLES"):
        assert malformed_report["arm_summaries"][arm]["cost"]["malformed_count"] == 1

    # Inverted world polarity: RAW_HISTORY_LLM adapts to inverted world law while RAW_LLM fails it
    inv_report = run_gi_v04_2_transfer_pilot(
        custody_dir=tmp_path / "inverted",
        llm_backend=MockTransferLLMBackend(),
        seeds=(20270401,),
        arms=("RAW_LLM", "RAW_HISTORY_LLM", "A9_ABSTRACT_PRINCIPLES"),
        law_polarity="inverted",
        plan_id="gi-v04-2-inverted-test",
    )
    assert inv_report["custody_verification"]["verified"] is True
    assert (
        inv_report["arm_summaries"]["RAW_HISTORY_LLM"]["pair_both_correct_rate"]
        > inv_report["arm_summaries"]["RAW_LLM"]["pair_both_correct_rate"]
    )
    assert (
        inv_report["arm_summaries"]["A9_ABSTRACT_PRINCIPLES"]["pair_both_correct_rate"]
        > inv_report["arm_summaries"]["RAW_LLM"]["pair_both_correct_rate"]
    )


def test_gi_v04_2_prompt_paths_pass_two_world_zero_leakage_gate(tmp_path: Path) -> None:
    """Re-verify Two-World Zero-Leakage Gate directly on GI-v0.4.2 LLM prompt paths."""

    backend = MockTransferLLMBackend()
    for arm_id in ("RAW_HISTORY_LLM", "A9_ABSTRACT_PRINCIPLES"):

        def _llm_policy(
            report: PublicIncidentReport,
            mem: ArmMemoryState,
            _arm: str = arm_id,
        ) -> tuple[str, str, int]:
            prompt = build_transfer_prompt(arm_id=_arm, report=report, memory=mem)
            res = backend.complete(prompt=prompt, allowed_actions=report.allowed_actions, seed=1)
            return res.action or report.allowed_actions[0], f"llm:{res.model_id}", 1

        clean = run_two_world_leakage_gate(
            work_dir=tmp_path / f"v042-clean-{arm_id}",
            seed=20270401,
            decision_fn=_llm_policy,
        )
        assert clean["passed"] is True, (arm_id, clean)

        leaked = run_two_world_leakage_gate(
            work_dir=tmp_path / f"v042-leak-{arm_id}",
            seed=20270401,
            decision_fn=_llm_policy,
            inject_leak_field="hidden_root",
        )
        assert leaked["passed"] is False, (arm_id, leaked)
