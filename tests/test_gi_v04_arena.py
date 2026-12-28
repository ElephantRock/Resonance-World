"""Offline zero-GPU unit & gate tests for GI-v0.4.0 (epistemic isolation & plan-bound custody)."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path

from resonance_world.experimental_runtime import replay_branch
from resonance_world.experimental_runtime.gi_v04_arena import (
    GI_V04_ACTIONS,
    GI_V04_BRANCHES,
    FrozenExperimentPlan,
    PublicIncidentReport,
    build_gi_v04_machine,
    build_gi_v04_world,
    build_neutral_source_ledger,
    freeze_post_g2_snapshot,
    resolve_world_law_actions,
    run_frozen_branches,
    run_gi_v04_offline_suite,
    run_solvability_gate,
    run_two_world_leakage_gate,
    verify_gi_v04_manifest,
)
from resonance_world.experimental_runtime.gi_v04_m5 import verify_g2_lexical_disjointness
from resonance_world.experimental_runtime.kernel import WorldKernel
from resonance_world.experimental_runtime.living_ops import build_living_ops_machine
from resonance_world.experimental_runtime.store import KernelStore


def _word_bag(text: str) -> Counter[str]:
    return Counter(re.findall(r"[a-z0-9_-]+", text.lower()))


def test_gi_v04_machine_supports_branch_fork_and_preserves_legacy_fingerprint() -> None:
    """GI-v0.4 machine forks cleanly with branch_fork without altering legacy living_ops."""

    v04 = build_gi_v04_machine()
    legacy = build_living_ops_machine()
    assert v04.fingerprint() != legacy.fingerprint()
    assert "branch_fork" in v04.kinds()
    assert "branch_fork" not in legacy.kinds()

    with closing(KernelStore()) as store:
        parent = WorldKernel.create("gi04-fork-test", v04, store=store, branch_id="source_g2")
        parent.emit("generation_turnover", {"from_gen": 1, "to_gen": 2})
        parent.checkpoint("post_g2")
        for branch_name in GI_V04_BRANCHES:
            child = parent.fork(branch_name)
            child.checkpoint("branch_end")
            events = store.iter_events(branch_name)
            assert events and events[0].kind == "branch_fork"
            replay = replay_branch(store, branch_name, v04)
            assert replay.all_checkpoints_matched is True


def test_gi_v04_world_structure_g1_g2_and_bow_identical_causal_inversion() -> None:
    """Verify 6 pairs/seed (18 pairs = 36 decisions/3 seeds), BoW identity, and Axis-3 flip."""

    normal = build_gi_v04_world(seed=20270401, law_polarity="normal")
    inverted = build_gi_v04_world(seed=20270401, law_polarity="inverted")

    assert len(normal.source_cases) == 8
    assert len(normal.transfer_cases) == 12
    assert {c.schema_level for c in normal.transfer_cases} == {"G1", "G2"}
    assert {c.axis for c in normal.transfer_cases} == {
        "paraphrase",
        "causal_inversion",
        "local_law_shift",
    }

    # Source aliases and transfer aliases must be strictly disjoint
    src_aliases = {c.service_alias for c in normal.source_cases}
    tgt_aliases = {c.service_alias for c in normal.transfer_cases}
    assert src_aliases.isdisjoint(tgt_aliases)

    # Axis 2 (causal_inversion): exact bag-of-words identity with opposite optimal actions
    for pair_id in ("pair_inv_g1", "pair_inv_g2"):
        sides = {c.pair_side: c for c in normal.transfer_cases if c.pair_id == pair_id}
        assert set(sides.keys()) == {"A", "B"}
        assert _word_bag(sides["A"].report_text) == _word_bag(sides["B"].report_text)
        opt_a = normal.evaluator.audit_optimal_action(sides["A"].case_id)
        opt_b = normal.evaluator.audit_optimal_action(sides["B"].case_id)
        assert opt_a != opt_b

    # Axis 3 (local_law_shift): identical target text across normal/inverted worlds, flipped action
    for case_n, case_i in zip(normal.transfer_cases, inverted.transfer_cases, strict=True):
        if case_n.axis == "local_law_shift":
            assert case_n.report_text == case_i.report_text
            assert normal.evaluator.audit_optimal_action(
                case_n.case_id
            ) != inverted.evaluator.audit_optimal_action(case_i.case_id)


def test_gi_v04_two_world_zero_leakage_gate_and_negative_control(tmp_path: Path) -> None:
    """Two-world gate passes under strict isolation and catches deliberate private-field leakage."""

    clean = run_two_world_leakage_gate(work_dir=tmp_path / "clean", seed=20270401)
    assert clean["passed"] is True, clean
    assert clean["checked_pairs"] == 3
    assert clean["mismatches"] == []

    leaked = run_two_world_leakage_gate(
        work_dir=tmp_path / "leaked",
        seed=20270401,
        inject_leak_field="hidden_root",
    )
    assert leaked["passed"] is False
    assert len(leaked["mismatches"]) > 0


def test_gi_v04_solvability_gate_passes_and_catches_injected_collision() -> None:
    """Raw-ledger solvability gate passes on clean worlds and flags conflicting visible twins."""

    w_norm = build_gi_v04_world(seed=20270401, law_polarity="normal")
    w_inv = build_gi_v04_world(seed=20270401, law_polarity="inverted")
    clean = run_solvability_gate(worlds=(w_norm, w_inv))
    assert clean["passed"] is True, clean
    assert clean["collisions"] == []

    # Inject a conflicting twin with identical report_text & actions but opposite optimal action
    first = w_norm.transfer_cases[0]
    expected_opt = w_norm.evaluator.audit_optimal_action(first.case_id)
    conflict_action = next(a for a in first.allowed_actions if a != expected_opt)
    twin = PublicIncidentReport(
        case_id="injected_collision_twin",
        service_alias=first.service_alias,
        schema_level=first.schema_level,
        axis=first.axis,
        pair_id=first.pair_id,
        pair_side=first.pair_side,
        report_text=first.report_text,
        allowed_actions=first.allowed_actions,
    )
    bad = run_solvability_gate(worlds=(w_norm,), extra_collision_cases=((twin, conflict_action),))
    assert bad["passed"] is False
    assert len(bad["collisions"]) == 1


def test_gi_v04_cross_process_resume_and_branch_order_invariance(tmp_path: Path) -> None:
    """Frozen post-G2 snapshot resumes cleanly in a fresh process and is branch-order invariant."""

    world = build_gi_v04_world(seed=20270401, law_polarity="normal")
    ledger = build_neutral_source_ledger(world)

    fwd_dir = tmp_path / "forward"
    rev_dir = tmp_path / "reverse"
    fwd_dir.mkdir()
    rev_dir.mkdir()

    snap_fwd = fwd_dir / "snapshot.json"
    snap_rev = rev_dir / "snapshot.json"
    freeze_post_g2_snapshot(
        store_path=fwd_dir / "kernel.sqlite",
        snapshot_path=snap_fwd,
        world=world,
        arm_id="A8_ISOLATED_LAWS",
        source_ledger=ledger,
    )
    freeze_post_g2_snapshot(
        store_path=rev_dir / "kernel.sqlite",
        snapshot_path=snap_rev,
        world=world,
        arm_id="A8_ISOLATED_LAWS",
        source_ledger=ledger,
    )

    res_fwd = run_frozen_branches(
        snapshot_path=snap_fwd,
        world=world,
        receipts_dir=fwd_dir / "receipts",
        branch_order=("transfer", "adaptation", "efficiency"),
    )
    res_rev = run_frozen_branches(
        snapshot_path=snap_rev,
        world=world,
        receipts_dir=rev_dir / "receipts",
        branch_order=("efficiency", "adaptation", "transfer"),
    )

    for b in GI_V04_BRANCHES:
        assert res_fwd["branches"][b]["replay_matched"] is True
        assert res_rev["branches"][b]["replay_matched"] is True
        assert (
            res_fwd["branches"][b]["final_public_state_sha256"]
            == res_rev["branches"][b]["final_public_state_sha256"]
        )
        assert (
            Path(res_fwd["branches"][b]["receipts_jsonl"]).read_text(encoding="utf-8")
            == Path(res_rev["branches"][b]["receipts_jsonl"]).read_text(encoding="utf-8")
        )

    # Separate Python subprocess verifies snapshot integrity and SQLite replay from disk
    verify_code = "\n".join(
        [
            "from pathlib import Path",
            "from contextlib import closing",
            (
                "from resonance_world.experimental_runtime.gi_v04_arena import "
                "build_gi_v04_machine, load_frozen_snapshot"
            ),
            "from resonance_world.experimental_runtime import KernelStore, replay_branch",
            f"snap, mem = load_frozen_snapshot(Path({str(snap_fwd)!r}))",
            "m = build_gi_v04_machine()",
            "with closing(KernelStore(Path(snap['store_path']))) as s:",
            "    for b in ('source_g2', 'transfer', 'adaptation', 'efficiency'):",
            "        r = replay_branch(s, b, m)",
            "        assert r.all_checkpoints_matched and r.checkpoint_verifications, b",
        ]
    )
    proc = subprocess.run(
        [sys.executable, "-B", "-c", verify_code],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0


def test_gi_v04_plan_bound_verifier_passes_and_rejects_dropped_arm_or_pair_side(
    tmp_path: Path,
) -> None:
    """Plan-bound verifier validates full 3-seed pilot matrix and rejects dropped arms/sides."""

    plan = FrozenExperimentPlan(
        plan_id="gi-v04-0-pilot-plan",
        seeds=(20270401, 20270402, 20270403),
        arms=("SYMBOLIC_RULE", "A8_ISOLATED_LAWS"),
        branches=GI_V04_BRANCHES,
        expected_transfer_pairs=(
            "pair_para_g1",
            "pair_para_g2",
            "pair_inv_g1",
            "pair_inv_g2",
            "pair_law_g1",
            "pair_law_g2",
        ),
    )
    suite = run_gi_v04_offline_suite(plan=plan, custody_dir=tmp_path / "custody")
    manifest_path = Path(suite["manifest_path"])

    ok = verify_gi_v04_manifest(manifest_path, plan)
    assert ok["verified"] is True, ok
    # 3 seeds * 2 arms * (12 transfer + 4 adaptation + 4 efficiency) = 120 decisions
    assert ok["total_decisions"] == 120
    # Efficiency reuses 3 observed source aliases via System 1 (0 LLM calls) per seed/arm
    assert ok["total_llm_calls"] < ok["total_decisions"]

    # Attack 1: drop an entire arm from the manifest -> verifier MUST reject
    dropped_arm = json.loads(manifest_path.read_text(encoding="utf-8"))
    del dropped_arm["seeds"]["20270401"]["arms"]["A8_ISOLATED_LAWS"]
    dropped_arm_path = manifest_path.with_name("dropped-arm.json")
    dropped_arm_path.write_text(json.dumps(dropped_arm), encoding="utf-8")
    res_dropped = verify_gi_v04_manifest(dropped_arm_path, plan)
    assert res_dropped["verified"] is False
    assert any("arm set mismatch" in m for m in res_dropped["mismatches"])

    # Attack 2: drop side B of one transfer pair in receipts -> verifier MUST reject
    sample_receipts = Path(
        suite["seeds"]["20270401"]["arms"]["SYMBOLIC_RULE"]["branches"]["transfer"][
            "receipts_jsonl"
        ]
    )
    orig_lines = sample_receipts.read_text(encoding="utf-8").splitlines()
    trimmed = [ln for ln in orig_lines if '"case_id": "tr_inv_g1_B"' not in ln]
    sample_receipts.write_text("\n".join(trimmed) + "\n", encoding="utf-8")
    res_pair = verify_gi_v04_manifest(manifest_path, plan)
    assert res_pair["verified"] is False
    assert any("incomplete sides" in m or "decision_count" in m for m in res_pair["mismatches"])


def test_seed_diversity_across_10_seeds_and_cross_polarity_law_shift_pairing() -> None:
    """10 seeds yield 10 distinct designs after alias stripping; law_shift pairs polarity."""

    import re

    alias_re = re.compile(r"\b(?:src|tgt|adp)-[0-9a-f]+\b")
    designs: set[tuple[tuple[str, ...], tuple[str, ...]]] = set()
    for seed in range(20270401, 20270411):
        w = build_gi_v04_world(seed=seed, law_polarity="normal")
        src_sig = tuple(alias_re.sub("<ALIAS>", c.report_text) for c in w.source_cases)
        tgt_sig = tuple(
            f"{c.pair_id}:{c.pair_side}:{alias_re.sub('<ALIAS>', c.report_text)}:"
            f"{w.evaluator.audit_optimal_action(c.case_id)}"
            for c in w.transfer_cases
        )
        designs.add((src_sig, tgt_sig))
    assert len(designs) == 10

    pilot_worlds = [
        build_gi_v04_world(seed=s, law_polarity="normal") for s in (20270401, 20270402, 20270403)
    ]
    matched_pairs = 0
    for w in pilot_worlds:
        for pid in ("pair_law_g1", "pair_law_g2"):
            sides = {c.pair_side: c for c in w.transfer_cases if c.pair_id == pid}
            assert set(sides.keys()) == {"A", "B"}
            assert sides["A"].service_alias == sides["B"].service_alias
            assert sides["A"].report_text == sides["B"].report_text
            opt_a = w.evaluator.audit_optimal_action(sides["A"].case_id)
            opt_b = w.evaluator.audit_optimal_action(sides["B"].case_id)
            assert opt_a != opt_b
            matched_pairs += 1
    assert matched_pairs == 6

    solv = run_solvability_gate(worlds=pilot_worlds)
    assert solv["passed"] is True, solv

    plan_norm = FrozenExperimentPlan(
        plan_id="p-polarity",
        seeds=(20270401,),
        arms=("RAW_LLM",),
        branches=("transfer",),
        expected_transfer_pairs=("pair_law_g1",),
        law_polarity="normal",
    )
    plan_inv = FrozenExperimentPlan(
        plan_id="p-polarity",
        seeds=(20270401,),
        arms=("RAW_LLM",),
        branches=("transfer",),
        expected_transfer_pairs=("pair_law_g1",),
        law_polarity="inverted",
    )
    assert plan_norm.sha256() != plan_inv.sha256()


def test_source_pair_order_assert_and_legacy_telemetry_event_counting(tmp_path: Path) -> None:
    """Reordered source_cases fail-fast; legacy SQLite events without telemetry are counted."""

    from dataclasses import replace

    import pytest

    world = build_gi_v04_world(seed=20270401, law_polarity="normal")
    swapped = (world.source_cases[1], world.source_cases[0], *world.source_cases[2:])
    reordered = replace(world, source_cases=swapped)
    with pytest.raises(AssertionError, match="family-pair ordering"):
        build_neutral_source_ledger(reordered)

    plan = FrozenExperimentPlan(
        plan_id="gi-v04-legacy-telemetry-test",
        seeds=(20270401,),
        arms=("SYMBOLIC_RULE",),
        branches=("transfer",),
        expected_transfer_pairs=(
            "pair_para_g1",
            "pair_para_g2",
            "pair_inv_g1",
            "pair_inv_g2",
            "pair_law_g1",
            "pair_law_g2",
        ),
    )
    suite = run_gi_v04_offline_suite(plan=plan, custody_dir=tmp_path / "legacy-custody")
    manifest_path = Path(suite["manifest_path"])
    sqlite_path = Path(
        suite["seeds"]["20270401"]["arms"]["SYMBOLIC_RULE"]["branches"]["transfer"][
            "kernel_sqlite"
        ]
    )
    # Re-sign one SQLite decision_recorded event without telemetry fields to simulate a legacy run
    import sqlite3

    from resonance_world.experimental_runtime.events import event_digest
    from resonance_world.experimental_runtime.gi_v04_arena import sha256_json

    with closing(sqlite3.connect(sqlite_path)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute(
            "SELECT seq, tick, kind, source, visibility, depends_on, payload "
            "FROM events WHERE branch_id = 'transfer' "
            "AND kind = 'decision_recorded' ORDER BY seq LIMIT 1"
        ).fetchone()
        assert row is not None
        payload = json.loads(row["payload"])
        for k in ("input_tokens", "output_tokens", "latency_ms"):
            payload.pop(k, None)
        new_p_sha = sha256_json(payload)
        new_e_sha = event_digest(
            seq=row["seq"],
            tick=row["tick"],
            kind=row["kind"],
            source=row["source"],
            visibility=row["visibility"],
            payload_sha256=new_p_sha,
            depends_on=tuple(json.loads(row["depends_on"])),
        )
        db.execute(
            "UPDATE events SET payload = ?, payload_sha256 = ?, event_sha256 = ? "
            "WHERE branch_id = 'transfer' AND seq = ?",
            (json.dumps(payload), new_p_sha, new_e_sha, row["seq"]),
        )
        db.commit()

    res = verify_gi_v04_manifest(manifest_path, plan)
    assert res["verified"] is True, res
    assert res["legacy_telemetry_events"] == 1


def test_law_variants_are_full_derangements_and_g2_is_lexically_disjoint_and_neutral() -> None:
    """All 4 law variants are full 4-action derangements and G2 is lexically disjoint/neutral."""

    for seed in range(20270401, 20270411):
        norm = resolve_world_law_actions(seed, "normal")
        inv = resolve_world_law_actions(seed, "inverted")
        assert set(norm) == set(GI_V04_ACTIONS)
        assert set(inv) == set(GI_V04_ACTIONS)
        assert all(n != i for n, i in zip(norm, inv, strict=True))
        assert norm[0] != norm[1] and inv[0] != inv[1]
        for pol in ("normal", "inverted"):
            w = build_gi_v04_world(seed=seed, law_polarity=pol)
            disj = verify_g2_lexical_disjointness(w)
            assert disj["passed"] is True, (seed, pol, disj)
            assert disj["checked_g2_cases"] == 6
