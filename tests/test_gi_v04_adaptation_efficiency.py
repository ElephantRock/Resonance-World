"""Offline verification tests for GI-v0.4.3 Adaptation & Efficiency branches.

Zero GPU calls. Validates:
1. Interactive Adaptation across stable, noisy_stable, and single_family_shift
   (zero false alarms on 1-trial noise, M5 suspension after threshold=2,
   recovery on shifted family, zero collateral impact on intact families).
2. Hybrid Efficiency Router (System-1 offload on unchanged repeats, escalation
   on same-alias symptom-changed traps vs unguarded SYMBOLIC_RULE stale error,
   and C/S economic break-even accounting).
3. Two-World Zero-Leakage Gate on interactive System-2 update paths + negative control.
4. Full 3-seed 6-arm GI-v0.4.3 suite with branch-order invariance and explicit
   separation of semantic_gain from economic_gain.
"""

from __future__ import annotations

from pathlib import Path

from resonance_world.experimental_runtime.gi_v04_adaptation_efficiency import (
    AdaptiveMockLLMBackend,
    build_interactive_prompt,
    compute_economic_breakeven,
    run_adaptation_branch,
    run_efficiency_branch,
    run_gi_v04_3_suite,
    run_two_world_interactive_zero_leakage_gate,
)
from resonance_world.experimental_runtime.gi_v04_arena import (
    build_gi_v04_world,
    build_neutral_source_ledger,
    freeze_post_g2_snapshot,
)
from resonance_world.experimental_runtime.gi_v04_transfer import (
    GI_V04_2_ARMS,
    prepare_arm_memories,
)


def test_adaptation_stable_noisy_and_single_family_shift_recovery_and_collateral(
    tmp_path: Path,
) -> None:
    """Adaptation resists 1-trial noise, suspends only shifted M5, and protects intact families."""

    world = build_gi_v04_world(seed=20270401, law_polarity="normal")
    ledger = build_neutral_source_ledger(world)
    memories, _ = prepare_arm_memories(source_ledger=ledger, arms=GI_V04_2_ARMS)
    backend = AdaptiveMockLLMBackend()

    dir_a9 = tmp_path / "snap_a9"
    dir_a9.mkdir(parents=True, exist_ok=True)
    snap_a9 = dir_a9 / "snapshot.json"
    freeze_post_g2_snapshot(
        world=world,
        arm_id="A9_ABSTRACT_PRINCIPLES",
        source_ledger=ledger,
        store_path=dir_a9 / "kernel.sqlite",
        snapshot_path=snap_a9,
        memory_override=memories["A9_ABSTRACT_PRINCIPLES"],
    )
    res_a9 = run_adaptation_branch(
        world=world,
        arm_id="A9_ABSTRACT_PRINCIPLES",
        snapshot_path=snap_a9,
        llm_backend=backend,
        falsification_threshold=2,
    )
    assert res_a9["pre_call_audit_passed"] is True, res_a9["prompt_audit_violations"]

    # 1. Stable & Noisy-Stable: zero false alarms (1 transient blip must NOT suspend M5)
    assert res_a9["regimes"]["stable"]["false_alarm_rate"] == 0.0
    assert res_a9["regimes"]["stable"]["accuracy"] == 1.0
    assert res_a9["regimes"]["noisy_stable"]["false_alarm_rate"] == 0.0
    assert res_a9["regimes"]["noisy_stable"]["suspended_principles"] == []

    # 2. Single-Family Shift: recovers on shifted cache family with 0 collateral on intact families
    shift = res_a9["regimes"]["single_family_shift"]
    assert shift["initial_shift_loss"] == 1.0
    assert shift["trials_to_recovery"] is not None
    assert shift["trials_to_recovery"] <= 3
    assert len(shift["suspended_principles"]) == 1
    assert shift["collateral_impact_intact_error_rate"] == 0.0

    # Verify threshold=1 triggers suspension immediately on shifted family while intact stays active
    dir_t1 = tmp_path / "snap_a9_t1"
    dir_t1.mkdir(parents=True, exist_ok=True)
    snap_a9_t1 = dir_t1 / "snapshot.json"
    freeze_post_g2_snapshot(
        world=world,
        arm_id="A9_ABSTRACT_PRINCIPLES",
        source_ledger=ledger,
        store_path=dir_t1 / "kernel.sqlite",
        snapshot_path=snap_a9_t1,
        memory_override=memories["A9_ABSTRACT_PRINCIPLES"],
    )
    res_t1 = run_adaptation_branch(
        world=world,
        arm_id="A9_ABSTRACT_PRINCIPLES",
        snapshot_path=snap_a9_t1,
        llm_backend=backend,
        falsification_threshold=1,
    )
    assert len(res_t1["regimes"]["single_family_shift"]["suspended_principles"]) == 1
    assert res_t1["regimes"]["single_family_shift"]["collateral_impact_intact_error_rate"] == 0.0
    # And confirm threshold=1 DOES suffer a false alarm under noisy_stable (proving T=2 value)
    assert res_t1["regimes"]["noisy_stable"]["false_alarm_rate"] > 0.0


def test_efficiency_hybrid_router_offload_trap_guard_and_economic_breakeven(
    tmp_path: Path,
) -> None:
    """Hybrid router offloads repeats (0 LLM), catches symptom-changed trap, and computes C/S."""

    world = build_gi_v04_world(seed=20270401, law_polarity="normal")
    ledger = build_neutral_source_ledger(world)
    memories, _ = prepare_arm_memories(source_ledger=ledger, arms=GI_V04_2_ARMS)
    backend = AdaptiveMockLLMBackend()

    results = {}
    for arm in ("SYMBOLIC_RULE", "RAW_HISTORY_LLM", "A9_ABSTRACT_PRINCIPLES"):
        sdir = tmp_path / f"snap_{arm}"
        sdir.mkdir(parents=True, exist_ok=True)
        snap = sdir / "snapshot.json"
        freeze_post_g2_snapshot(
            world=world,
            arm_id=arm,
            source_ledger=ledger,
            store_path=sdir / "kernel.sqlite",
            snapshot_path=snap,
            memory_override=memories[arm],
        )
        results[arm] = run_efficiency_branch(
            world=world,
            source_ledger=ledger,
            arm_id=arm,
            snapshot_path=snap,
            llm_backend=backend,
        )
        assert results[arm]["pre_call_audit_passed"] is True

    # Unguarded SYMBOLIC_RULE gets 100% on unchanged repeats but 100% stale-rule error on trap
    assert results["SYMBOLIC_RULE"]["repeat_accuracy"] == 1.0
    assert results["SYMBOLIC_RULE"]["stale_rule_error_rate"] == 1.0
    assert results["SYMBOLIC_RULE"]["llm_calls"] == 0

    # Hybrid A9 offloads 3/4 repeats to System 1 (0 LLM calls) and escalates trap -> 0% stale error
    assert results["A9_ABSTRACT_PRINCIPLES"]["system1_offload_ratio"] == 0.75
    assert results["A9_ABSTRACT_PRINCIPLES"]["llm_calls"] == 1
    assert results["A9_ABSTRACT_PRINCIPLES"]["repeat_accuracy"] == 1.0
    assert results["A9_ABSTRACT_PRINCIPLES"]["stale_rule_error_rate"] == 0.0
    assert results["A9_ABSTRACT_PRINCIPLES"]["overall_accuracy"] == 1.0

    # RAW_HISTORY_LLM calls LLM on all 4 decisions -> much higher token usage than Hybrid A9
    assert results["RAW_HISTORY_LLM"]["llm_calls"] == 4
    assert results["A9_ABSTRACT_PRINCIPLES"]["total_tokens"] < (
        results["RAW_HISTORY_LLM"]["total_tokens"]
    )

    # Verify C/S break-even helper (both positive savings and quality-gated rejection)
    pos = compute_economic_breakeven(
        setup_cost_c=250.0,
        arm_marginal_cost=100.0,
        baseline_marginal_cost=300.0,
        arm_accuracy=1.0,
        baseline_accuracy=1.0,
    )
    assert pos["status"] == "positive_savings"
    assert pos["marginal_savings_S"] == 200.0
    assert pos["break_even_decisions"] == 2  # ceil(250 / 200) = 2

    rej = compute_economic_breakeven(
        setup_cost_c=100.0,
        arm_marginal_cost=50.0,
        baseline_marginal_cost=300.0,
        arm_accuracy=0.75,
        baseline_accuracy=1.0,
    )
    assert rej["status"] == "lower_quality_than_baseline"
    assert rej["break_even_decisions"] is None


def test_two_world_zero_leakage_gate_on_interactive_system2_paths_and_negative_control(
    tmp_path: Path,
) -> None:
    """Two-World Zero-Leakage Gate passes on interactive paths and catches injected leak."""

    clean = run_two_world_interactive_zero_leakage_gate(
        work_dir=tmp_path / "clean",
        seed=20270401,
        inject_leak=False,
    )
    assert clean["passed"] is True, clean

    leaked = run_two_world_interactive_zero_leakage_gate(
        work_dir=tmp_path / "leaked",
        seed=20270401,
        inject_leak=True,
    )
    assert leaked["passed"] is False
    assert len(leaked["mismatches"]) >= 1


def test_gi_v04_3_full_suite_branch_order_invariance_and_separated_closeout(
    tmp_path: Path,
) -> None:
    """Full 3-seed 6-arm GI-v0.4.3 suite is branch-order invariant and separates semantic/econ."""

    fwd = run_gi_v04_3_suite(
        custody_dir=tmp_path / "fwd",
        llm_backend=AdaptiveMockLLMBackend(),
        branch_order=("adaptation", "efficiency"),
    )
    rev = run_gi_v04_3_suite(
        custody_dir=tmp_path / "rev",
        llm_backend=AdaptiveMockLLMBackend(),
        branch_order=("efficiency", "adaptation"),
    )

    assert fwd["claim_status"] == "exploratory_pilot_only"
    assert fwd["pre_call_audits_passed"] is True
    assert rev["pre_call_audits_passed"] is True

    # Branch-order invariance: exact same receipts digests regardless of execution order
    assert fwd["branch_digests"] == rev["branch_digests"]

    # Separated closeout report keys exist for all 6 arms
    assert set(fwd["semantic_gain"].keys()) == set(GI_V04_2_ARMS)
    assert set(fwd["economic_gain"].keys()) == set(GI_V04_2_ARMS)

    # Hybrid A9 achieves positive token savings over RAW_HISTORY_LLM at equal (100%) accuracy
    a9_econ = fwd["economic_gain"]["A9_ABSTRACT_PRINCIPLES"]
    assert a9_econ["system1_offload_ratio"] == 0.75
    assert a9_econ["breakeven_vs_raw_history_tokens"]["status"] == "positive_savings"
    assert a9_econ["breakeven_vs_raw_history_tokens"]["marginal_savings_S"] > 0


def test_pre_call_audit_fail_closed_blocks_llm_calls_in_adaptation_and_efficiency(
    tmp_path: Path,
) -> None:
    """Pre-call audit violation in Adaptation or Efficiency raises BEFORE any LLM call."""

    import pytest

    class _CountingBackend(AdaptiveMockLLMBackend):
        def __init__(self) -> None:
            super().__init__()
            self.calls = 0

        def complete(self, *, prompt: str, allowed_actions, seed: int):  # type: ignore[override]
            self.calls += 1
            return super().complete(prompt=prompt, allowed_actions=allowed_actions, seed=seed)

    world = build_gi_v04_world(seed=20270401, law_polarity="normal")
    ledger = build_neutral_source_ledger(world)
    memories, _ = prepare_arm_memories(source_ledger=ledger, arms=("A9_ABSTRACT_PRINCIPLES",))
    leaked_mem = memories["A9_ABSTRACT_PRINCIPLES"]
    leaked_mem.m5_principles[0]["predicted_effect"] = "leaked hidden_root token"

    sdir = tmp_path / "fail_closed"
    sdir.mkdir(parents=True, exist_ok=True)
    snap = sdir / "snapshot.json"
    freeze_post_g2_snapshot(
        world=world,
        arm_id="A9_ABSTRACT_PRINCIPLES",
        source_ledger=ledger,
        store_path=sdir / "kernel.sqlite",
        snapshot_path=snap,
        memory_override=leaked_mem,
    )

    adp_backend = _CountingBackend()
    with pytest.raises(RuntimeError, match="Pre-call audit failed in Adaptation"):
        run_adaptation_branch(
            world=world,
            arm_id="A9_ABSTRACT_PRINCIPLES",
            snapshot_path=snap,
            llm_backend=adp_backend,
            regimes=("stable",),
        )
    assert adp_backend.calls == 0

    eff_backend = _CountingBackend()
    with pytest.raises(RuntimeError, match="Pre-call audit failed in Efficiency"):
        run_efficiency_branch(
            world=world,
            source_ledger=ledger,
            arm_id="A9_ABSTRACT_PRINCIPLES",
            snapshot_path=snap,
            llm_backend=eff_backend,
        )
    assert eff_backend.calls == 0


def test_adaptation_matches_all_four_seed_law_variants_both_polarities_and_a9_minus_m5(
    tmp_path: Path,
) -> None:
    """Adaptation respects seed-driven law_variants across all 4 seeds x 2 polarities."""

    backend = AdaptiveMockLLMBackend()
    for seed in (20270401, 20270402, 20270403, 20270404):
        for pol in ("normal", "inverted"):
            world = build_gi_v04_world(seed=seed, law_polarity=pol)
            ledger = build_neutral_source_ledger(world)
            memories, _ = prepare_arm_memories(
                source_ledger=ledger, arms=("A9_ABSTRACT_PRINCIPLES", "A9_MINUS_M5")
            )
            # Verify A9_MINUS_M5 interactive prompt renders neutral slot cleanly
            p_minus = build_interactive_prompt(
                arm_id="A9_MINUS_M5",
                report=world.adaptation_cases[0],
                memory=memories["A9_MINUS_M5"],
                interactive_history=(),
            )
            assert "[MEMORY_SLOT: ACTIVE_M5_PRINCIPLES]" in p_minus
            assert "[NEUTRAL_CONTEXT_SLOT]#0" in p_minus
            assert "DETERMINISTIC:A9_MINUS_M5" not in p_minus

            sdir = tmp_path / f"s{seed}_{pol}"
            sdir.mkdir(parents=True, exist_ok=True)
            snap = sdir / "snapshot.json"
            freeze_post_g2_snapshot(
                world=world,
                arm_id="A9_ABSTRACT_PRINCIPLES",
                source_ledger=ledger,
                store_path=sdir / "kernel.sqlite",
                snapshot_path=snap,
                memory_override=memories["A9_ABSTRACT_PRINCIPLES"],
            )
            res = run_adaptation_branch(
                world=world,
                arm_id="A9_ABSTRACT_PRINCIPLES",
                snapshot_path=snap,
                llm_backend=backend,
                falsification_threshold=2,
            )
            assert res["pre_call_audit_passed"] is True, (seed, pol)
            assert res["regimes"]["stable"]["accuracy"] == 1.0, (
                seed,
                pol,
                res["regimes"]["stable"],
            )
            assert res["regimes"]["stable"]["false_alarm_rate"] == 0.0, (seed, pol)
            assert res["regimes"]["noisy_stable"]["false_alarm_rate"] == 0.0, (seed, pol)
            shift = res["regimes"]["single_family_shift"]
            assert shift["initial_shift_loss"] == 1.0, (seed, pol)
            assert shift["trials_to_recovery"] is not None and shift["trials_to_recovery"] <= 3, (
                seed,
                pol,
                shift,
            )
            assert shift["collateral_impact_intact_error_rate"] == 0.0, (seed, pol, shift)


def test_suspended_m5_principle_renders_falsified_actions() -> None:
    """Suspended M5 principles appear under [SUSPENDED_M5_PRINCIPLES] with falsified_actions."""

    from resonance_world.experimental_runtime.gi_v04_adaptation_efficiency import (
        build_adaptation_episodes,
        build_interactive_prompt,
    )

    world = build_gi_v04_world(seed=20270501, law_polarity="normal")
    ledger = build_neutral_source_ledger(world)
    memories, _ = prepare_arm_memories(source_ledger=ledger, arms=("A9_ABSTRACT_PRINCIPLES",))
    mem = memories["A9_ABSTRACT_PRINCIPLES"]

    target_p = next(
        p for p in mem.m5_principles if "ttl_expiry=>origin_miss_burst" in p["failure_pattern"]
    )
    episodes, _ = build_adaptation_episodes(world, "single_family_shift")
    # Before suspension: clean prompt with no exclusion wording
    clean_prompt = build_interactive_prompt(
        arm_id="A9_ABSTRACT_PRINCIPLES",
        report=episodes[0].report,
        memory=memories["A9_ABSTRACT_PRINCIPLES"],
        interactive_history=(),
    )
    assert "[SUSPENDED_M5_PRINCIPLES]" not in clean_prompt
    assert "do NOT repeat" not in clean_prompt

    # After suspension: renders [SUSPENDED_M5_PRINCIPLES] with falsified_actions & untried_actions
    target_p["status"] = "suspended"
    target_p["falsified_actions"] = ["stale_while_revalidate"]
    prompt = build_interactive_prompt(
        arm_id="A9_ABSTRACT_PRINCIPLES",
        report=episodes[0].report,
        memory=mem,
        interactive_history=(),
    )
    assert "[SUSPENDED_M5_PRINCIPLES]" in prompt
    assert f"- SUSPENDED {target_p['principle_id']}:" in prompt
    assert "falsified_actions=['stale_while_revalidate']" in prompt
    assert "untried_actions=" in prompt
    assert "'stale_while_revalidate'" not in prompt.split("untried_actions=", 1)[1].splitlines()[0]
    assert f"- {target_p['principle_id']}:" not in prompt


def test_gi_v04_3_suite_supports_inverted_law_polarity(tmp_path: Path) -> None:
    """run_gi_v04_3_suite supports law_polarity='inverted' and rejects invalid polarities."""

    import pytest

    norm = run_gi_v04_3_suite(
        custody_dir=tmp_path / "norm",
        llm_backend=AdaptiveMockLLMBackend(),
        law_polarity="normal",
    )
    inv = run_gi_v04_3_suite(
        custody_dir=tmp_path / "inv",
        llm_backend=AdaptiveMockLLMBackend(),
        law_polarity="inverted",
    )

    assert norm["law_polarity"] == "normal"
    assert inv["law_polarity"] == "inverted"
    assert inv["pre_call_audits_passed"] is True
    assert inv["branch_digests"] != norm["branch_digests"]

    a9_sem = inv["semantic_gain"]["A9_ABSTRACT_PRINCIPLES"]
    assert a9_sem["adaptation"]["noisy_false_alarm_rate"] == 0.0
    assert a9_sem["adaptation"]["collateral_impact_intact_error_rate"] == 0.0
    assert a9_sem["efficiency_semantic"]["overall_accuracy"] == 1.0
    assert a9_sem["efficiency_semantic"]["stale_rule_error_rate"] == 0.0

    a9_econ = inv["economic_gain"]["A9_ABSTRACT_PRINCIPLES"]
    assert a9_econ["system1_offload_ratio"] == 0.75
    assert a9_econ["breakeven_vs_raw_history_tokens"]["status"] == "positive_savings"

    with pytest.raises(ValueError, match="unsupported law_polarity"):
        run_gi_v04_3_suite(
            custody_dir=tmp_path / "bad",
            llm_backend=AdaptiveMockLLMBackend(),
            law_polarity="invalid",
        )


def test_post_suspension_prompt_excludes_only_session_falsified_action_leaving_3_untried(
    tmp_path: Path,
) -> None:
    """Regression test: suspending M5 must NOT inherit pre-shift G1-G2 falsified_actions."""

    from resonance_world.experimental_runtime.gi_v04_arena import resolve_shifted_cache_action
    from resonance_world.experimental_runtime.gi_v04_transfer import LLMCallResult

    class _SpyBackend(AdaptiveMockLLMBackend):
        def __init__(self) -> None:
            super().__init__()
            self.suspended_prompts: list[str] = []

        def complete(self, *, prompt: str, allowed_actions, seed: int):  # type: ignore[override]
            if "[SUSPENDED_M5_PRINCIPLES]" in prompt:
                self.suspended_prompts.append(prompt)
            return super().complete(prompt=prompt, allowed_actions=allowed_actions, seed=seed)

    world = build_gi_v04_world(seed=20270501, law_polarity="normal")
    ledger = build_neutral_source_ledger(world)
    memories, _ = prepare_arm_memories(source_ledger=ledger, arms=("A9_ABSTRACT_PRINCIPLES",))
    # Confirm snapshot starts with 3 pre-shift falsified_actions on p-0003
    p_cache = next(
        p
        for p in memories["A9_ABSTRACT_PRINCIPLES"].m5_principles
        if "ttl_expiry=>origin_miss_burst" in p["failure_pattern"]
    )
    assert len(p_cache["falsified_actions"]) == 3

    sdir = tmp_path / "post_susp"
    sdir.mkdir(parents=True, exist_ok=True)
    snap = sdir / "snapshot.json"
    freeze_post_g2_snapshot(
        world=world,
        arm_id="A9_ABSTRACT_PRINCIPLES",
        source_ledger=ledger,
        store_path=sdir / "kernel.sqlite",
        snapshot_path=snap,
        memory_override=memories["A9_ABSTRACT_PRINCIPLES"],
    )

    spy = _SpyBackend()
    res = run_adaptation_branch(
        world=world,
        arm_id="A9_ABSTRACT_PRINCIPLES",
        snapshot_path=snap,
        llm_backend=spy,
        falsification_threshold=2,
        regimes=("single_family_shift",),
    )
    assert res["pre_call_audit_passed"] is True
    assert spy.suspended_prompts, "Expected at least one post-suspension prompt"

    first_post = spy.suspended_prompts[0]
    susp_line = next(ln for ln in first_post.splitlines() if ln.startswith("- SUSPENDED p-"))
    assert "falsified_actions=['stale_while_revalidate']" in susp_line
    assert "untried_actions=[]" not in susp_line
    shifted_opt = resolve_shifted_cache_action(20270501, "normal")
    untried_seg = susp_line.split("untried_actions=", 1)[1]
    assert f"'{shifted_opt}'" in untried_seg

    # Also verify malformed responses are never credited and do not corrupt M5 suspension
    class _AlwaysMalformedBackend:
        model_id = "mock-malformed-v04"

        def complete(self, *, prompt: str, allowed_actions, seed: int) -> LLMCallResult:
            del prompt, allowed_actions, seed
            return LLMCallResult(
                action=None,
                raw_text="NOT_AN_ACTION",
                model_id=self.model_id,
                input_tokens=50,
                output_tokens=4,
                latency_ms=1.0,
                malformed=True,
            )

    sdir_mal = tmp_path / "malformed"
    sdir_mal.mkdir(parents=True, exist_ok=True)
    snap_mal = sdir_mal / "snapshot.json"
    freeze_post_g2_snapshot(
        world=world,
        arm_id="A9_ABSTRACT_PRINCIPLES",
        source_ledger=ledger,
        store_path=sdir_mal / "kernel.sqlite",
        snapshot_path=snap_mal,
        memory_override=memories["A9_ABSTRACT_PRINCIPLES"],
    )
    mal_adp = run_adaptation_branch(
        world=world,
        arm_id="A9_ABSTRACT_PRINCIPLES",
        snapshot_path=snap_mal,
        llm_backend=_AlwaysMalformedBackend(),
        regimes=("noisy_stable",),
    )
    ns = mal_adp["regimes"]["noisy_stable"]
    assert ns["malformed_count"] == ns["trials_total"]
    assert ns["accuracy"] == 0.0
    assert ns["false_alarm_count"] == 0

    mal_eff = run_efficiency_branch(
        world=world,
        source_ledger=ledger,
        arm_id="RAW_HISTORY_LLM",
        snapshot_path=snap_mal,
        llm_backend=_AlwaysMalformedBackend(),
    )
    assert mal_eff["malformed_count"] == mal_eff["decisions_total"]
    assert mal_eff["overall_accuracy"] == 0.0


def test_track_b_plan_bound_custody_manifest_and_tamper_detection(tmp_path: Path) -> None:
    """run_gi_v04_3_suite writes a plan-bound manifest verified by verify_gi_v04_manifest."""

    import json

    from resonance_world.experimental_runtime.gi_v04_arena import (
        FrozenExperimentPlan,
        verify_gi_v04_manifest,
    )

    cdir = tmp_path / "track_b_custody"
    report = run_gi_v04_3_suite(
        custody_dir=cdir,
        llm_backend=AdaptiveMockLLMBackend(),
        seeds=(20270501,),
        arms=("A9_ABSTRACT_PRINCIPLES", "RAW_HISTORY_LLM"),
        law_polarity="normal",
        plan_id="gi-v04-3-custody-test",
        claim_status="candidate_confirmatory_pending_independent_review",
    )
    assert report["plan_id"] == "gi-v04-3-custody-test"
    assert report["claim_status"] == "candidate_confirmatory_pending_independent_review"
    assert report["custody_verification"]["verified"] is True
    assert report["custody_verification"]["legacy_telemetry_events"] == 0

    # H4 explicit denominators reported transparently
    a9_adp = report["semantic_gain"]["A9_ABSTRACT_PRINCIPLES"]["adaptation"]
    assert a9_adp["noisy_false_alarm_count"] == 0
    assert a9_adp["noisy_active_m5_opportunities"] == 4
    assert a9_adp["noisy_tested_family_opportunities"] == 3
    assert a9_adp["intact_decisions_total"] == 4

    manifest_path = cdir / "gi-v04-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    b_entry = manifest["seeds"]["20270501"]["arms"]["A9_ABSTRACT_PRINCIPLES"]["branches"][
        "efficiency"
    ]
    rpath = cdir / b_entry["receipts_jsonl_rel"]
    lines = rpath.read_text(encoding="utf-8").splitlines()
    rec0 = json.loads(lines[0])
    rec0["input_tokens"] = int(rec0["input_tokens"]) + 77
    rpath.write_text("\n".join([json.dumps(rec0, sort_keys=True), *lines[1:]]) + "\n", "utf-8")

    plan = FrozenExperimentPlan(
        plan_id="gi-v04-3-custody-test",
        seeds=(20270501,),
        arms=("A9_ABSTRACT_PRINCIPLES", "RAW_HISTORY_LLM"),
        branches=(
            "adaptation_stable",
            "adaptation_noisy_stable",
            "adaptation_single_family_shift",
            "efficiency",
        ),
        expected_transfer_pairs=(),
        expected_schema_levels=("G1",),
        law_polarity="normal",
        executor_id="mock-transfer-llm-v04",
    )
    bad = verify_gi_v04_manifest(manifest_path, plan)
    assert bad["verified"] is False
    assert any("input_tokens" in m for m in bad["mismatches"]), bad



