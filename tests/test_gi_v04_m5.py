"""Offline zero-GPU unit & gate tests for GI-v0.4.1 (M5 lifecycle & deterministic baselines)."""

from __future__ import annotations

import copy
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from resonance_world.experimental_runtime import KernelStore, WorldKernel, replay_branch
from resonance_world.experimental_runtime.gi_v04_arena import (
    GI_V04_BRANCHES,
    ArmMemoryState,
    PublicEvidenceRecord,
    build_gi_v04_machine,
    build_gi_v04_world,
    build_neutral_source_ledger,
    derive_arm_memory_from_ledger,
    freeze_post_g2_snapshot,
    run_frozen_branches,
    run_solvability_gate,
    run_two_world_leakage_gate,
)
from resonance_world.experimental_runtime.gi_v04_m5 import (
    AbstractPrincipleBook,
    SymbolicKeywordV04Policy,
    SymbolicRuleV04Policy,
    build_neutral_m5_slot,
    emit_m5_event,
    extract_m5_from_public_ledger,
    extract_order_features,
    m5_hybrid_decision_fn,
    verify_a8_a9_minus_m5_equivalence,
    verify_g2_lexical_disjointness,
)


def test_m5_lifecycle_blocks_single_shot_and_self_ratification() -> None:
    """M5 refuses single-shot crystallization, self-ratification, and paraphrase inflation."""

    book = AbstractPrincipleBook(min_independent_support=2, suspend_failure_threshold=1)
    p = book.propose(
        principle_id="p-test",
        scope="global",
        failure_pattern="ttl_expiry=>origin_miss_burst",
        applies_if=("ttl_expiry=>origin_miss_burst",),
        excluded_if=(),
        action_class="absorb_miss_burst",
        predicted_effect="stale_while_revalidate succeeds",
        falsifier="stale_while_revalidate fails",
        proposer_id="agent-proposer",
        evidence_ref="seq:1",
        service_alias="src-a",
        generation=1,
    )
    assert p.status == "proposed"

    # Self-ratification must be rejected
    with pytest.raises(ValueError, match="self-ratify"):
        book.validate(
            "p-test",
            validator_id="agent-proposer",
            evidence_ref="seq:2",
            service_alias="src-b",
            succeeded=True,
            generation=2,
        )

    # Paraphrase of the same service must NOT activate the principle
    book.validate(
        "p-test",
        validator_id="agent-validator",
        evidence_ref="seq:2",
        service_alias="src-a",
        succeeded=True,
        generation=2,
        is_paraphrase_of_existing=True,
    )
    assert p.status == "source_validated"
    assert len(p.support_services) == 1

    # Second DISTINCT service activates the principle
    book.validate(
        "p-test",
        validator_id="agent-validator",
        evidence_ref="seq:3",
        service_alias="src-b",
        succeeded=True,
        generation=2,
    )
    assert p.status == "active"
    assert len(p.support_services) == 2

    # Clean failure attribution suspends ONLY the used principle
    book.record_execution_outcome(
        "p-test", service_alias="tgt-x", succeeded=False, generation=3
    )
    assert p.status == "suspended"
    assert p.failure_count == 1


def test_m5_abstains_on_insufficient_evidence_and_emits_immutable_kernel_events() -> None:
    """Single-support principle abstains cleanly and M5 transitions replay deterministically."""

    book = AbstractPrincipleBook(min_independent_support=2)
    p = book.propose(
        principle_id="p-solo",
        scope="global",
        failure_pattern="concurrency_up=>throughput_up,wait_down",
        applies_if=("concurrency_up=>throughput_up,wait_down",),
        excluded_if=(),
        action_class="expand_capacity",
        predicted_effect="scale_pool succeeds",
        falsifier="scale_pool fails",
        proposer_id="compiler",
        evidence_ref="seq:0",
        service_alias="src-0",
        generation=1,
    )
    book.finalize_insufficient_evidence("p-solo")
    assert p.status == "abstained"

    machine = build_gi_v04_machine()
    with closing(KernelStore()) as store:
        kernel = WorldKernel.create("m5-events-test", machine, store=store, branch_id="source_g2")
        emit_m5_event(kernel, p, kind="m5_principle_proposed")
        p.status = "abstained"
        emit_m5_event(kernel, p, kind="m5_principle_suspended")
        kernel.checkpoint("sealed")
        assert kernel.state.public["m5:p-solo"] == "v1:abstained"
        replay = replay_branch(store, "source_g2", machine)
        assert replay.all_checkpoints_matched is True


def test_m5_compiler_from_public_ledger_and_inverted_world_polarity() -> None:
    """M5 compiled purely from public source ledger covers all 4 causal laws & falsifications."""

    allowed = (
        "scale_pool",
        "throttle_concurrency",
        "stale_while_revalidate",
        "trip_circuit_breaker",
    )
    for polarity in ("normal", "inverted"):
        world = build_gi_v04_world(seed=20270401, law_polarity=polarity)
        ledger = build_neutral_source_ledger(world)
        book = extract_m5_from_public_ledger(ledger, min_independent_support=2)
        by_pattern = {p.failure_pattern: p for p in book.principles}

        # All 4 causal laws (including both concurrency polarities) have G1 proposal + G2 validation
        assert set(by_pattern.keys()) == {
            "concurrency_up=>throughput_up,wait_down",
            "concurrency_up=>wait_up,throughput_down",
            "ttl_expiry=>origin_miss_burst",
            "dependency_stall=>caller_backlog",
        }
        for pat, principle in by_pattern.items():
            assert principle.status == "active", (polarity, pat)
            assert len(principle.support_services) == 2
            assert len(principle.observed_symptoms) == 2
            assert all("src-" not in s for s in principle.observed_symptoms)
            chosen = principle.resolve_action(allowed)
            assert chosen is not None
            assert len(principle.falsified_actions) == 3
            assert chosen not in principle.falsified_actions
            assert set(principle.falsified_actions) | {chosen} == set(allowed)

        # Opposite concurrency principles explicitly populate excluded_if
        assert by_pattern["concurrency_up=>throughput_up,wait_down"].excluded_if == (
            "concurrency_up=>wait_up,throughput_down",
        )
        assert by_pattern["concurrency_up=>wait_up,throughput_down"].excluded_if == (
            "concurrency_up=>throughput_up,wait_down",
        )
        # Anonymized G1 observed_symptoms share zero order features with held-out G2 targets
        m5_symptom_feats = set()
        for principle in by_pattern.values():
            for s in principle.observed_symptoms:
                m5_symptom_feats.update(extract_order_features(s))
        for case in world.transfer_cases:
            if case.schema_level == "G2":
                assert m5_symptom_feats.isdisjoint(extract_order_features(case.report_text))

        # Active M5 actions match the local world's full-derangement polarity
        expected_cache = (
            "stale_while_revalidate" if polarity == "normal" else "trip_circuit_breaker"
        )
        expected_circuit = (
            "trip_circuit_breaker" if polarity == "normal" else "stale_while_revalidate"
        )
        expected_conc_pos = "scale_pool" if polarity == "normal" else "throttle_concurrency"
        expected_conc_neg = "throttle_concurrency" if polarity == "normal" else "scale_pool"
        assert by_pattern["ttl_expiry=>origin_miss_burst"].resolve_action(allowed) == expected_cache
        assert (
            by_pattern["dependency_stall=>caller_backlog"].resolve_action(allowed)
            == expected_circuit
        )
        assert (
            by_pattern["concurrency_up=>throughput_up,wait_down"].resolve_action(allowed)
            == expected_conc_pos
        )
        assert (
            by_pattern["concurrency_up=>wait_up,throughput_down"].resolve_action(allowed)
            == expected_conc_neg
        )


def test_deterministic_baselines_symbolic_rule_and_keyword_order_sensitivity() -> None:
    """SYMBOLIC_RULE tracks coverage + elimination; SYMBOLIC_KEYWORD splits BoW-identical pairs."""

    world = build_gi_v04_world(seed=20270401, law_polarity="normal")
    ledger = build_neutral_source_ledger(world)

    mem_rule = derive_arm_memory_from_ledger("SYMBOLIC_RULE", ledger)
    rule_policy = SymbolicRuleV04Policy()
    for case in world.efficiency_cases:
        act, layer, calls = rule_policy.decide(case, mem_rule)
        assert calls == 0
        assert act in case.allowed_actions
        assert layer == "system1_rule"
    assert rule_policy.coverage_ratio == 1.0

    # SYMBOLIC_KEYWORD must separate the BoW-identical causal_inversion pair cleanly
    mem_kw = derive_arm_memory_from_ledger("SYMBOLIC_KEYWORD", ledger)
    kw_policy = SymbolicKeywordV04Policy()
    inv_sides = {c.pair_side: c for c in world.transfer_cases if c.pair_id == "pair_inv_g1"}
    act_a, layer_a, calls_a = kw_policy.decide(inv_sides["A"], mem_kw)
    act_b, layer_b, calls_b = kw_policy.decide(inv_sides["B"], mem_kw)
    assert calls_a == 0 and calls_b == 0
    assert layer_a == "symbolic_keyword_order" and layer_b == "symbolic_keyword_order"
    assert act_a == world.evaluator.audit_optimal_action(inv_sides["A"].case_id)
    assert act_b == world.evaluator.audit_optimal_action(inv_sides["B"].case_id)
    assert act_a != act_b


def test_a8_vs_a9_minus_m5_equivalence_gate() -> None:
    """Equivalence gate approves neutral placeholder parity and rejects real M5 divergence."""

    world = build_gi_v04_world(seed=20270401, law_polarity="normal")
    ledger = build_neutral_source_ledger(world)
    a8_mem = derive_arm_memory_from_ledger("A8_ISOLATED_LAWS", ledger)

    a9_neutral = ArmMemoryState.from_dict(copy.deepcopy(a8_mem.to_dict()))
    a9_neutral.arm_id = "A9_MINUS_M5"
    a9_neutral.m5_principles = build_neutral_m5_slot(3)

    # Exact identical A8 vs A8-copy passes; differing arm_id/neutral slot MUST be rejected.
    a8_copy = ArmMemoryState.from_dict(copy.deepcopy(a8_mem.to_dict()))
    eq = verify_a8_a9_minus_m5_equivalence(
        cases=world.transfer_cases,
        a8_memory=a8_mem,
        a9_minus_m5_memory=a8_copy,
    )
    assert eq["equivalent"] is True, eq
    assert eq["checked_cases"] == 12

    neq_slot = verify_a8_a9_minus_m5_equivalence(
        cases=world.transfer_cases,
        a8_memory=a8_mem,
        a9_minus_m5_memory=a9_neutral,
    )
    assert neq_slot["equivalent"] is False

    # Inject a real M5 principle into A9_MINUS_M5 -> equivalence gate MUST reject
    book = extract_m5_from_public_ledger(ledger, min_independent_support=2)
    a9_non_equiv = ArmMemoryState.from_dict(copy.deepcopy(a8_mem.to_dict()))
    a9_non_equiv.m5_principles = book.to_list()
    neq = verify_a8_a9_minus_m5_equivalence(
        cases=world.transfer_cases,
        a8_memory=a8_mem,
        a9_minus_m5_memory=a9_non_equiv,
    )
    assert neq["equivalent"] is False
    assert len(neq["mismatches"]) > 0


def test_v04_1_reruns_all_isolation_solvability_and_resume_gates(tmp_path: Path) -> None:
    """Re-verify zero-leakage, negative control, solvability, and cross-process resume with M5."""

    # 1. Two-world zero-leakage gate with SYMBOLIC_KEYWORD & M5 hybrid policy
    for name, fn in (
        ("kw", SymbolicKeywordV04Policy().decide),
        ("m5", m5_hybrid_decision_fn),
    ):
        clean = run_two_world_leakage_gate(
            work_dir=tmp_path / f"leak-{name}-clean",
            seed=20270401,
            decision_fn=fn,
        )
        assert clean["passed"] is True, (name, clean)
        leaked = run_two_world_leakage_gate(
            work_dir=tmp_path / f"leak-{name}-bad",
            seed=20270401,
            decision_fn=fn,
            inject_leak_field="hidden_root",
        )
        assert leaked["passed"] is False, (name, leaked)

    # 2. Raw-ledger solvability gate
    w_n = build_gi_v04_world(seed=20270401, law_polarity="normal")
    w_i = build_gi_v04_world(seed=20270401, law_polarity="inverted")
    assert run_solvability_gate(worlds=(w_n, w_i))["passed"] is True

    # 3. Cross-process resume & branch-order invariance with M5 hybrid policy
    ledger = build_neutral_source_ledger(w_n)
    fwd_dir = tmp_path / "m5-fwd"
    rev_dir = tmp_path / "m5-rev"
    fwd_dir.mkdir()
    rev_dir.mkdir()
    snap_fwd = fwd_dir / "snapshot.json"
    snap_rev = rev_dir / "snapshot.json"
    freeze_post_g2_snapshot(
        store_path=fwd_dir / "kernel.sqlite",
        snapshot_path=snap_fwd,
        world=w_n,
        arm_id="A9_ABSTRACT_PRINCIPLES",
        source_ledger=ledger,
    )
    freeze_post_g2_snapshot(
        store_path=rev_dir / "kernel.sqlite",
        snapshot_path=snap_rev,
        world=w_n,
        arm_id="A9_ABSTRACT_PRINCIPLES",
        source_ledger=ledger,
    )
    res_fwd = run_frozen_branches(
        snapshot_path=snap_fwd,
        world=w_n,
        receipts_dir=fwd_dir / "receipts",
        decision_fn=m5_hybrid_decision_fn,
        branch_order=GI_V04_BRANCHES,
    )
    res_rev = run_frozen_branches(
        snapshot_path=snap_rev,
        world=w_n,
        receipts_dir=rev_dir / "receipts",
        decision_fn=m5_hybrid_decision_fn,
        branch_order=tuple(reversed(GI_V04_BRANCHES)),
    )
    for b in GI_V04_BRANCHES:
        assert (
            res_fwd["branches"][b]["final_public_state_sha256"]
            == res_rev["branches"][b]["final_public_state_sha256"]
        )

    verify_code = "\n".join(
        [
            "from pathlib import Path",
            "from contextlib import closing",
            (
                "from resonance_world.experimental_runtime.gi_v04_arena import "
                "build_gi_v04_machine, load_frozen_snapshot"
            ),
            "from resonance_world.experimental_runtime import KernelStore, replay_branch",
            f"snap, _ = load_frozen_snapshot(Path({str(snap_fwd)!r}))",
            "m = build_gi_v04_machine()",
            "with closing(KernelStore(Path(snap['store_path']))) as s:",
            "    for b in ('source_g2', 'transfer', 'adaptation', 'efficiency'):",
            "        r = replay_branch(s, b, m)",
            "        assert r.all_checkpoints_matched and r.checkpoint_verifications, b",
        ]
    )
    subprocess.run([sys.executable, "-B", "-c", verify_code], check=True, timeout=30)


def test_m5_strict_gen2_validation_and_gen1_falsification() -> None:
    """M5 never activates from Gen-1 alone and records Gen-1 matching-action failures."""

    # 1. Real balanced source ledger: every active principle has Gen-1 proposal + Gen-2 validation
    for polarity in ("normal", "inverted"):
        world = build_gi_v04_world(seed=20270401, law_polarity=polarity)
        ledger = build_neutral_source_ledger(world)
        book = extract_m5_from_public_ledger(ledger, min_independent_support=2)
        by_seq = {f"seq:{r.seq}": r for r in ledger}
        active = [p for p in book.principles if p.status == "active"]
        assert len(active) == 4
        for p in active:
            first_rec = by_seq[p.evidence_refs[0]]
            assert first_rec.generation == 1
            assert any(
                by_seq[ref].generation >= 2 and by_seq[ref].service_alias != first_rec.service_alias
                for ref in p.evidence_refs[1:]
            ), (polarity, p.failure_pattern, p.evidence_refs)

    # 2. Gen-1-only dual-service successes MUST remain abstained (never active without Gen-2)
    report_txt = "After TTL expiry, cache misses surged and origin traffic spiked."
    g1_only_ledger = (
        PublicEvidenceRecord(
            seq=0,
            generation=1,
            case_id="g1_a",
            service_alias="src-a",
            schema_level="G1",
            report_text=report_txt,
            chosen_action="stale_while_revalidate",
            succeeded=True,
        ),
        PublicEvidenceRecord(
            seq=1,
            generation=1,
            case_id="g1_b",
            service_alias="src-b",
            schema_level="G1",
            report_text=report_txt,
            chosen_action="stale_while_revalidate",
            succeeded=True,
        ),
    )
    g1_book = extract_m5_from_public_ledger(g1_only_ledger, min_independent_support=2)
    assert len(g1_book.principles) == 1
    assert g1_book.principles[0].status == "abstained"

    # 3. Gen-1 failure of the same cue + action MUST be recorded as a falsification
    g1_fail_ledger = (
        PublicEvidenceRecord(
            seq=0,
            generation=1,
            case_id="g1_a",
            service_alias="src-a",
            schema_level="G1",
            report_text=report_txt,
            chosen_action="stale_while_revalidate",
            succeeded=True,
        ),
        PublicEvidenceRecord(
            seq=1,
            generation=1,
            case_id="g1_b",
            service_alias="src-b",
            schema_level="G1",
            report_text=report_txt,
            chosen_action="stale_while_revalidate",
            succeeded=False,
        ),
        PublicEvidenceRecord(
            seq=2,
            generation=2,
            case_id="g2_c",
            service_alias="src-c",
            schema_level="G1",
            report_text=report_txt,
            chosen_action="stale_while_revalidate",
            succeeded=True,
        ),
    )
    fail_book = extract_m5_from_public_ledger(g1_fail_ledger, min_independent_support=2)
    assert len(fail_book.principles) == 1
    assert len(fail_book.principles[0].falsifications) >= 1
    assert fail_book.principles[0].status != "active"


def test_symbolic_keyword_cannot_exploit_lexically_disjoint_g2_schema() -> None:
    """SYMBOLIC_KEYWORD works on same-schema G1 but falls near chance on held-out G2."""

    kw = SymbolicKeywordV04Policy()
    for pol in ("normal", "inverted"):
        g2_ok = 0
        g2_tot = 0
        for seed in (20270401, 20270402, 20270403):
            w = build_gi_v04_world(seed=seed, law_polarity=pol)
            assert verify_g2_lexical_disjointness(w)["passed"] is True
            led = build_neutral_source_ledger(w)
            mem = derive_arm_memory_from_ledger("SYMBOLIC_KEYWORD", led)
            opp_pol = "inverted" if pol == "normal" else "normal"
            opp_w = build_gi_v04_world(seed=seed, law_polarity=opp_pol)
            opp_mem = derive_arm_memory_from_ledger(
                "SYMBOLIC_KEYWORD", build_neutral_source_ledger(opp_w)
            )
            for case in w.transfer_cases:
                if case.schema_level != "G2":
                    continue
                use_mem = (
                    opp_mem if (case.axis == "local_law_shift" and case.pair_side == "B") else mem
                )
                act, _, calls = kw.decide(case, use_mem)
                assert calls == 0
                g2_tot += 1
                g2_ok += int(act == w.evaluator.audit_optimal_action(case.case_id))
        assert g2_tot == 18
        assert (g2_ok / g2_tot) <= 0.40, (pol, g2_ok, g2_tot)
