"""Offline unit & ablation tests for Generational Intelligence Track (GI-v0.1, v0.2, v0.3)."""

from __future__ import annotations

import json
from pathlib import Path

from resonance_world.experimental_runtime.generational_intelligence import (
    ABLATION_PRESETS,
    ALL_ABLATION_PRESETS,
    GI_MANIFEST_SCHEMA,
    GI_V02_PRESETS,
    GI_V03_PRESETS,
    GI_V03_REGIMES,
    ConceptualLawBook,
    HeterogeneousMockBackend,
    ReframingTracker,
    SymbolicRuleBackend,
    run_gi_ablation_suite,
    run_gi_v03_stress_suite,
    verify_gi_ablation_manifest,
)
from resonance_world.experimental_runtime.living_ops_m2 import (
    GraphEvidenceClaim,
    MultiHopConfig,
    _build_m2_world_spec,
)


def test_m1_conceptual_law_book_distills_and_deprecates_on_shift() -> None:
    book = ConceptualLawBook()
    book.ingest_claim(
        GraphEvidenceClaim(
            claim_id="c0",
            seq=0,
            generation=1,
            kind="dep_edge",
            source_pair=("auth", "gateway"),
            target_pair=("billing", "storage"),
            action="bridge:queue",
            succeeded=True,
        )
    )
    book.ingest_claim(
        GraphEvidenceClaim(
            claim_id="c1",
            seq=1,
            generation=1,
            kind="rare_root",
            source_pair=("billing", "storage"),
            target_pair=None,
            action="quarantine_pair",
            succeeded=True,
        )
    )
    active, deprecated, root = book.resolve_for_symptom(("auth", "gateway"))
    assert root == ("billing", "storage")
    assert active is not None and active.action == "quarantine_pair"
    assert active.support_count == 1
    assert deprecated == ()

    # Regime shift introduces a contradicting verified action for the same root pair.
    book.ingest_claim(
        GraphEvidenceClaim(
            claim_id="c2",
            seq=2,
            generation=3,
            kind="rare_root",
            source_pair=("billing", "storage"),
            target_pair=None,
            action="drain_and_failover",
            succeeded=True,
        )
    )
    active2, deprecated2, _ = book.resolve_for_symptom(("auth", "gateway"))
    assert active2 is not None and active2.action == "drain_and_failover"
    assert active2.valid_since_gen == 3
    assert len(deprecated2) == 1
    assert deprecated2[0].action == "quarantine_pair"
    assert deprecated2[0].status == "DEPRECATED"
    assert deprecated2[0].invalidated_at_gen == 3


def test_m3_reframing_tracker_triggers_on_failure_and_resets_on_success() -> None:
    tracker = ReframingTracker()
    pair = ("auth", "billing")
    assert tracker.should_reframe(pair) is False

    tracker.record_outcome(pair, "quarantine_pair", succeeded=False, was_reframed=False)
    assert tracker.should_reframe(pair) is True
    assert tracker.failed_actions_for(pair) == ("quarantine_pair",)

    tracker.record_outcome(pair, "drain_and_failover", succeeded=True, was_reframed=True)
    assert tracker.should_reframe(pair) is False
    assert tracker.trigger_count == 1
    assert tracker.triggered_successes == 1


def test_full_7_arm_ablation_suite_attribution_and_offline_verify(tmp_path: Path) -> None:
    cfg = MultiHopConfig(seed=20270201, generations=4, shift_generation=3, enable_multi_hop=True)
    _, symptom_to_pattern, _, _ = _build_m2_world_spec(cfg)
    all_pairs = list(symptom_to_pattern.keys())

    # Complementary blind spots: primary misses first half, secondary misses second half.
    primary = HeterogeneousMockBackend(
        model_id="mock-family-alpha",
        blind_pairs=frozenset(all_pairs[:3]),
    )
    secondary = HeterogeneousMockBackend(
        model_id="mock-family-beta",
        blind_pairs=frozenset(all_pairs[3:]),
    )

    report = run_gi_ablation_suite(
        primary_backend=primary,
        secondary_backend=secondary,
        config=cfg,
        ablations=tuple(ABLATION_PRESETS.values()),
        custody_dir=tmp_path,
    )

    assert report["schema"] == GI_MANIFEST_SCHEMA
    assert report["all_replays_matched"] is True
    assert set(report["arms"].keys()) == set(ABLATION_PRESETS.keys())

    # Equal call budget invariant across all 7 arms (24 rare calls each).
    for arm_name, arm_data in report["arms"].items():
        assert arm_data["calls"] == 24, arm_name
        assert arm_data["replay_matched"] is True

    # M2 diversity arm must route calls across BOTH backends under equal budget (24 total).
    div_counts = report["arms"]["A2_DIVERSITY"]["backend_call_counts"]
    assert set(div_counts.keys()) == {"mock-family-alpha", "mock-family-beta"}
    assert div_counts["mock-family-alpha"] > 0 and div_counts["mock-family-beta"] > 0
    assert sum(div_counts.values()) == 24

    # BASE must use only primary backend.
    assert report["arms"]["BASE"]["backend_call_counts"] == {"mock-family-alpha": 24}

    # Each mechanism should produce measurable lift over BASE on heterogeneous blind spots.
    synergy = report["attribution"]["synergy_summary"]
    assert synergy["delta_m1_compression"] > 0.0
    assert synergy["delta_m2_diversity"] > 0.0
    assert synergy["delta_m3_reframing"] > 0.0
    assert synergy["delta_full_gi"] >= synergy["delta_m1_compression"]

    # Independent offline verification must pass with zero mismatches.
    verification = verify_gi_ablation_manifest(report["manifest_path"])
    assert verification["verified"] is True
    assert verification["mismatches"] == []
    assert verification["checked_sqlite_files"] == 7
    assert verification["checked_receipt_files"] == 7
    assert verification["checked_receipts"] == 7 * 24


def test_m4_shift_detector_suspends_pre_shift_laws_without_false_alarms() -> None:
    book = ConceptualLawBook(shift_failure_threshold=1)
    # Seed two pre-shift (Gen 1) distilled laws.
    for seq, (src, root, act) in enumerate(
        [
            (("auth", "gateway"), ("billing", "storage"), "quarantine_pair"),
            (("cache", "search"), ("queue", "worker"), "drain_and_failover"),
        ]
    ):
        book.ingest_claim(
            GraphEvidenceClaim(
                claim_id=f"e{seq}",
                seq=seq * 2,
                generation=1,
                kind="dep_edge",
                source_pair=src,
                target_pair=root,
                action="bridge:bus",
                succeeded=True,
            )
        )
        book.ingest_claim(
            GraphEvidenceClaim(
                claim_id=f"r{seq}",
                seq=seq * 2 + 1,
                generation=1,
                kind="rare_root",
                source_pair=root,
                target_pair=None,
                action=act,
                succeeded=True,
            )
        )

    law1, _, _ = book.resolve_for_symptom(("auth", "gateway"))
    law2, _, _ = book.resolve_for_symptom(("cache", "search"))
    assert law1 is not None and law2 is not None

    # Gen 1 & Gen 2 successes must NOT trigger shift detection.
    book.record_law_outcome(("auth", "gateway"), "quarantine_pair", generation=1, succeeded=True)
    book.record_law_outcome(("auth", "gateway"), "quarantine_pair", generation=2, succeeded=True)
    assert book.suspected_shift_gen is None
    assert book.shift_detections == 0
    assert book.is_law_suspended(law1) is False
    assert book.is_law_suspended(law2) is False

    # First Gen 3 failure against an active pre-shift law triggers generation-level suspension.
    book.record_law_outcome(("auth", "gateway"), "quarantine_pair", generation=3, succeeded=False)
    assert book.suspected_shift_gen == 3
    assert book.shift_detections == 1
    assert book.is_law_suspended(law1) is True
    assert book.is_law_suspended(law2) is True

    # Once a new Gen-3 law is verified for pair 1, it is active (not suspended),
    # while pair 2's older Gen-1 law remains suspended.
    book.ingest_claim(
        GraphEvidenceClaim(
            claim_id="r_new",
            seq=10,
            generation=3,
            kind="rare_root",
            source_pair=("billing", "storage"),
            target_pair=None,
            action="shed_noncritical_load",
            succeeded=True,
        )
    )
    law1_new, _, _ = book.resolve_for_symptom(("auth", "gateway"))
    assert law1_new is not None and law1_new.valid_since_gen == 3
    assert book.is_law_suspended(law1_new) is False
    assert book.is_law_suspended(law2) is True

    # A Gen-4 failure against an ALREADY-suspended Gen-1 law must NOT trigger a false Gen-4 shift
    # or suspend valid Gen-3 laws.
    triggered_again = book.record_law_outcome(
        ("cache", "search"), "drain_and_failover", generation=4, succeeded=False
    )
    assert triggered_again is False
    assert book.suspected_shift_gen == 3
    assert book.shift_detections == 1
    assert book.is_law_suspended(law1_new) is False


def test_gi_v02_shift_detector_arms_reduce_stale_hits_and_verify_offline(
    tmp_path: Path,
) -> None:
    assert set(GI_V02_PRESETS.keys()) == {"A7_COMP_SHIFT", "A8_COMP_DIV_SHIFT"}
    cfg = MultiHopConfig(seed=20270201, generations=4, shift_generation=3, enable_multi_hop=True)
    _, symptom_to_pattern, _, _ = _build_m2_world_spec(cfg)
    all_pairs = list(symptom_to_pattern.keys())

    primary = HeterogeneousMockBackend(
        model_id="mock-family-alpha",
        blind_pairs=frozenset(all_pairs[:3]),
    )
    secondary = HeterogeneousMockBackend(
        model_id="mock-family-beta",
        blind_pairs=frozenset(all_pairs[3:]),
    )

    selected = [
        ALL_ABLATION_PRESETS[name]
        for name in ("BASE", "A1_COMPRESSION", "A4_COMP_DIV", "A7_COMP_SHIFT", "A8_COMP_DIV_SHIFT")
    ]
    report = run_gi_ablation_suite(
        primary_backend=primary,
        secondary_backend=secondary,
        config=cfg,
        ablations=selected,
        policy_id="gi-v0.2-mock",
        custody_dir=tmp_path,
    )

    assert report["all_replays_matched"] is True
    arms = report["arms"]
    for name in ("BASE", "A1_COMPRESSION", "A4_COMP_DIV", "A7_COMP_SHIFT", "A8_COMP_DIV_SHIFT"):
        assert arms[name]["calls"] == 24
        assert arms[name]["replay_matched"] is True

    # Non-M4 arms must report zero M4 telemetry.
    for name in ("BASE", "A1_COMPRESSION", "A4_COMP_DIV"):
        assert arms[name]["mechanisms"]["m4_shift_detections"] == 0
        assert arms[name]["mechanisms"]["m4_laws_suspended_prompts"] == 0

    # M4 arms must detect the Gen-3 shift, suspend pre-shift prompts, and reduce stale hits.
    for m4_arm, base_m1_arm in (
        ("A7_COMP_SHIFT", "A1_COMPRESSION"),
        ("A8_COMP_DIV_SHIFT", "A4_COMP_DIV"),
    ):
        assert arms[m4_arm]["mechanisms"]["m4_shift_detections"] == 1
        assert arms[m4_arm]["mechanisms"]["m4_laws_suspended_prompts"] > 0
        assert arms[m4_arm]["stale_memory_hits"] < arms[base_m1_arm]["stale_memory_hits"]

    verification = verify_gi_ablation_manifest(report["manifest_path"])
    assert verification["verified"] is True
    assert verification["mismatches"] == []
    assert verification["checked_sqlite_files"] == 5
    assert verification["checked_receipts"] == 5 * 24


def test_m4_partial_shift_restores_reconfirmed_unchanged_laws() -> None:
    """When 1 of 5 laws shifts in Gen 3, re-confirming the 4 unchanged laws must unsuspend them."""

    book = ConceptualLawBook(shift_failure_threshold=1)
    pairs = [
        (("auth", "storage"), "circuit_break"),
        (("billing", "ledger"), "canary_rollback"),
        (("cache", "search"), "drain_before_restart"),
        (("queue", "worker"), "dual_phase_commit"),
        (("edge", "gateway"), "circuit_break"),
    ]
    for seq, (root, act) in enumerate(pairs):
        book.ingest_claim(
            GraphEvidenceClaim(f"g1_{seq}", seq, 1, "rare_root", root, None, act, True)
        )

    # Pair 0 fails in Gen 3 -> triggers shift alert, suspending all 5 Gen-1 laws.
    assert book.record_law_outcome(pairs[0][0], pairs[0][1], generation=3, succeeded=False) is True
    assert book.suspected_shift_gen == 3
    for root, _ in pairs:
        law, _, _ = book.resolve_for_symptom(root)
        assert law is not None and book.is_law_suspended(law) is True

    # Re-confirm unchanged pairs 1..4 in Gen 3 with the SAME actions.
    for idx in range(1, 5):
        root, act = pairs[idx]
        book.ingest_claim(
            GraphEvidenceClaim(f"g3_{idx}", 10 + idx, 3, "rare_root", root, None, act, True)
        )
        law, _, _ = book.resolve_for_symptom(root)
        assert law is not None
        assert law.valid_since_gen == 1
        assert law.last_verified_gen == 3
        assert law.support_count == 2
        assert book.is_law_suspended(law) is False

    # Pair 0 was NOT re-confirmed with a Gen-3 claim yet, so it remains suspended.
    law0, _, _ = book.resolve_for_symptom(pairs[0][0])
    assert law0 is not None and book.is_law_suspended(law0) is True


def test_verify_gi_ablation_manifest_rejects_empty_and_tampered_manifests(
    tmp_path: Path,
) -> None:
    """Verifier must reject empty manifests and tampered scores even if SQLite is intact."""

    empty_manifest = tmp_path / "empty-manifest.json"
    empty_manifest.write_text(json.dumps({"schema": GI_MANIFEST_SCHEMA}), encoding="utf-8")
    empty_res = verify_gi_ablation_manifest(empty_manifest)
    assert empty_res["verified"] is False
    assert empty_res["checked_sqlite_files"] == 0
    assert empty_res["mismatches"]

    # Produce a valid 1-arm manifest, then tamper ONLY with rare_later_successes.
    cfg = MultiHopConfig(seed=20270201, generations=4, shift_generation=3, enable_multi_hop=True)
    _, symptom_to_pattern, _, _ = _build_m2_world_spec(cfg)
    all_pairs = list(symptom_to_pattern.keys())
    primary = HeterogeneousMockBackend(
        model_id="mock-family-alpha",
        blind_pairs=frozenset(all_pairs[:3]),
    )
    report = run_gi_ablation_suite(
        primary_backend=primary,
        config=cfg,
        ablations=[ALL_ABLATION_PRESETS["A1_COMPRESSION"]],
        custody_dir=tmp_path,
    )
    manifest_path = Path(report["manifest_path"])
    assert verify_gi_ablation_manifest(manifest_path)["verified"] is True

    tampered = json.loads(manifest_path.read_text(encoding="utf-8"))
    tampered["arms"]["A1_COMPRESSION"]["rare_later_successes"] += 1
    tampered_path = tmp_path / "tampered-manifest.json"
    tampered_path.write_text(json.dumps(tampered, indent=2), encoding="utf-8")
    tampered_res = verify_gi_ablation_manifest(tampered_path)
    assert tampered_res["verified"] is False
    assert any("rare_later_successes mismatch" in m for m in tampered_res["mismatches"])


def test_gi_v03_unified_shuffle_and_decoupled_collision_align_pre_shift_prompts(
    tmp_path: Path,
) -> None:
    """With GI-v0.3 controls enabled, A4 and A8 receive byte-identical Gen 1-2 prompts."""

    cfg = MultiHopConfig(seed=20270201, generations=4, shift_generation=3, enable_multi_hop=True)
    _, symptom_to_pattern, _, _ = _build_m2_world_spec(cfg)
    all_pairs = list(symptom_to_pattern.keys())
    primary = HeterogeneousMockBackend(model_id="mock-alpha", blind_pairs=frozenset(all_pairs[:3]))
    secondary = HeterogeneousMockBackend(model_id="mock-beta", blind_pairs=frozenset(all_pairs[3:]))

    report = run_gi_ablation_suite(
        primary_backend=primary,
        secondary_backend=secondary,
        config=cfg,
        ablations=[
            ALL_ABLATION_PRESETS["A4_COMP_DIV"],
            ALL_ABLATION_PRESETS["A8_COMP_DIV_SHIFT"],
        ],
        unify_shuffle_key=True,
        decouple_collision_guard=True,
        custody_dir=tmp_path,
    )
    assert report["all_replays_matched"] is True
    assert report["v03_controls"]["unify_shuffle_key"] is True
    assert report["v03_controls"]["decouple_collision_guard"] is True

    a4_receipts = [
        json.loads(line)
        for line in Path(report["arms"]["A4_COMP_DIV"]["receipts_jsonl"]).read_text(
            encoding="utf-8"
        ).splitlines()
        if line.strip()
    ]
    a8_receipts = [
        json.loads(line)
        for line in Path(report["arms"]["A8_COMP_DIV_SHIFT"]["receipts_jsonl"]).read_text(
            encoding="utf-8"
        ).splitlines()
        if line.strip()
    ]
    # First 12 rare tasks are Gen 1 + Gen 2 (pre-shift); digests must match 100%.
    assert len(a4_receipts) == len(a8_receipts) == 24
    for idx in range(12):
        assert a4_receipts[idx]["input_digest"] == a8_receipts[idx]["input_digest"]


def test_gi_v03_symbolic_rule_arm_runs_zero_llm_and_verifies(
    tmp_path: Path,
) -> None:
    """SYMBOLIC_RULE runs with SymbolicRuleBackend, computes delta_vs_symbolic, and verifies."""

    assert "SYMBOLIC_RULE" in GI_V03_PRESETS
    cfg = MultiHopConfig(seed=20270201, generations=4, shift_generation=3, enable_multi_hop=True)
    _, symptom_to_pattern, _, _ = _build_m2_world_spec(cfg)
    all_pairs = list(symptom_to_pattern.keys())
    primary = HeterogeneousMockBackend(model_id="mock-alpha", blind_pairs=frozenset(all_pairs[:3]))
    secondary = HeterogeneousMockBackend(model_id="mock-beta", blind_pairs=frozenset(all_pairs[3:]))
    symbolic = SymbolicRuleBackend()

    report = run_gi_ablation_suite(
        primary_backend=primary,
        secondary_backend=secondary,
        config=cfg,
        ablations=[
            ALL_ABLATION_PRESETS["SYMBOLIC_RULE"],
            ALL_ABLATION_PRESETS["A1_COMPRESSION"],
            ALL_ABLATION_PRESETS["A8_COMP_DIV_SHIFT"],
        ],
        unify_shuffle_key=True,
        decouple_collision_guard=True,
        symbolic_backend=symbolic,
        custody_dir=tmp_path,
    )
    assert report["all_replays_matched"] is True
    sym_receipts = [
        json.loads(line)
        for line in Path(report["arms"]["SYMBOLIC_RULE"]["receipts_jsonl"]).read_text(
            encoding="utf-8"
        ).splitlines()
        if line.strip()
    ]
    assert len(sym_receipts) == 24
    assert all(r["model_id"] == symbolic.artifact.model_id for r in sym_receipts)
    assert report["arms"]["SYMBOLIC_RULE"]["rare_accuracy_later"] >= 0.7
    assert "A8_COMP_DIV_SHIFT" in report["attribution"]
    assert "delta_vs_symbolic" in report["attribution"]["A8_COMP_DIV_SHIFT"]
    assert "delta_vs_symbolic" in report["attribution"]["A1_COMPRESSION"]

    verify = verify_gi_ablation_manifest(Path(report["manifest_path"]))
    assert verify["verified"] is True
    assert verify["checked_sqlite_files"] == 3


def test_gi_v03_four_stress_regimes_and_shift_threshold() -> None:
    """All 4 regimes replay cleanly, STABLE has 0 false alarms, and threshold=2 damps noise."""

    assert set(GI_V03_REGIMES.keys()) == {
        "STABLE",
        "NOISY_STABLE",
        "PARTIAL_SHIFT",
        "FULL_SHIFT_VAR",
    }
    cfg = MultiHopConfig(seed=20270201, generations=4, shift_generation=3, enable_multi_hop=True)
    _, symptom_to_pattern, _, _ = _build_m2_world_spec(cfg)
    all_pairs = list(symptom_to_pattern.keys())
    primary = HeterogeneousMockBackend(model_id="mock-alpha", blind_pairs=frozenset(all_pairs[:3]))
    secondary = HeterogeneousMockBackend(model_id="mock-beta", blind_pairs=frozenset(all_pairs[3:]))

    suite_t1 = run_gi_v03_stress_suite(
        primary_backend=primary,
        secondary_backend=secondary,
        seeds=(20270201,),
        shift_failure_threshold=1,
    )
    suite_t2 = run_gi_v03_stress_suite(
        primary_backend=primary,
        secondary_backend=secondary,
        seeds=(20270201,),
        shift_failure_threshold=2,
    )
    assert suite_t1["all_replays_matched"] is True
    assert suite_t2["all_replays_matched"] is True

    # STABLE regime must have 0 M4 shift detections.
    stable_a8 = suite_t1["regimes"]["STABLE"]["arms"]["A8_COMP_DIV_SHIFT"]
    assert stable_a8["m4_shift_detections"] == 0
    assert stable_a8["false_alarms"] == 0

    # NOISY_STABLE: threshold=2 should not trigger more false alarms than threshold=1.
    noisy_t1 = suite_t1["regimes"]["NOISY_STABLE"]["arms"]["A8_COMP_DIV_SHIFT"]
    noisy_t2 = suite_t2["regimes"]["NOISY_STABLE"]["arms"]["A8_COMP_DIV_SHIFT"]
    assert noisy_t2["m4_shift_detections"] <= noisy_t1["m4_shift_detections"]


def test_gi_v03_per_law_suspension_isolates_failed_laws_and_improves_partial_shift() -> None:
    """per_law suspension suspends only the failing root law and lifts PARTIAL_SHIFT."""

    book = ConceptualLawBook(shift_failure_threshold=1, suspension_scope="per_law")
    pairs = [
        (("auth", "gateway"), "quarantine_shard"),
        (("billing", "storage"), "rollback_epoch"),
        (("search", "cache"), "drain_replica"),
    ]
    for seq, (root, act) in enumerate(pairs):
        book.ingest_claim(
            GraphEvidenceClaim(f"g1_{seq}", seq, 1, "rare_root", root, None, act, True)
        )

    # Only pair 0 fails in Gen 3 -> ONLY pair 0 is suspended; pairs 1..2 stay active.
    assert book.record_law_outcome(pairs[0][0], pairs[0][1], generation=3, succeeded=False) is True
    law0, _, _ = book.resolve_for_symptom(pairs[0][0])
    assert law0 is not None
    assert book.is_law_suspended(law0) is True
    assert book.law_suspended_gen(law0) == 3

    for root, _ in pairs[1:]:
        law_i, _, _ = book.resolve_for_symptom(root)
        assert law_i is not None
        assert book.is_law_suspended(law_i) is False
        assert book.law_suspended_gen(law_i) is None

    # Stress check on PARTIAL_SHIFT & FULL_SHIFT_VAR: global vs per_law.
    cfg = MultiHopConfig(seed=20270201, generations=4, shift_generation=3, enable_multi_hop=True)
    _, symptom_to_pattern, _, _ = _build_m2_world_spec(cfg)
    all_pairs = list(symptom_to_pattern.keys())
    primary = HeterogeneousMockBackend(model_id="mock-alpha", blind_pairs=frozenset(all_pairs[:3]))
    secondary = HeterogeneousMockBackend(model_id="mock-beta", blind_pairs=frozenset(all_pairs[3:]))
    regimes = (GI_V03_REGIMES["PARTIAL_SHIFT"], GI_V03_REGIMES["FULL_SHIFT_VAR"])

    g_suite = run_gi_v03_stress_suite(
        primary_backend=primary,
        secondary_backend=secondary,
        seeds=(20270201,),
        regimes=regimes,
        shift_failure_threshold=1,
        suspension_scope="global",
    )
    p_suite = run_gi_v03_stress_suite(
        primary_backend=primary,
        secondary_backend=secondary,
        seeds=(20270201,),
        regimes=regimes,
        shift_failure_threshold=1,
        suspension_scope="per_law",
    )
    assert g_suite["all_replays_matched"] is True
    assert p_suite["all_replays_matched"] is True
    assert p_suite["suspension_scope"] == "per_law"
    g_part = g_suite["regimes"]["PARTIAL_SHIFT"]["arms"]["A8_COMP_DIV_SHIFT"]["later_rate"]
    p_part = p_suite["regimes"]["PARTIAL_SHIFT"]["arms"]["A8_COMP_DIV_SHIFT"]["later_rate"]
    assert p_part > g_part


def test_gi_v03_escalating_suspension_starts_per_law_then_escalates_global() -> None:
    """escalating suspends only the 1st failing law, then escalates globally on 2nd distinct law."""

    book = ConceptualLawBook(shift_failure_threshold=2, suspension_scope="escalating")
    pairs = [
        (("auth", "gateway"), "quarantine_shard"),
        (("billing", "storage"), "rollback_epoch"),
        (("search", "cache"), "drain_replica"),
    ]
    for seq, (root, act) in enumerate(pairs):
        book.ingest_claim(
            GraphEvidenceClaim(f"g1_{seq}", seq, 1, "rare_root", root, None, act, True)
        )

    # 1st failure (pair 0): ONLY pair 0 suspended; pairs 1 & 2 remain active; no global escalation.
    assert book.record_law_outcome(pairs[0][0], pairs[0][1], generation=3, succeeded=False) is True
    law0, _, _ = book.resolve_for_symptom(pairs[0][0])
    law1, _, _ = book.resolve_for_symptom(pairs[1][0])
    law2, _, _ = book.resolve_for_symptom(pairs[2][0])
    assert law0 is not None and book.is_law_suspended(law0) is True
    assert law1 is not None and book.is_law_suspended(law1) is False
    assert law2 is not None and book.is_law_suspended(law2) is False
    assert book.suspected_shift_gen is None
    assert book.shift_detections == 0

    # 2nd distinct law fails (pair 1) in Gen 3 -> escalates globally, suspending pair 2 as well.
    assert book.record_law_outcome(pairs[1][0], pairs[1][1], generation=3, succeeded=False) is True
    assert book.suspected_shift_gen == 3
    assert book.shift_detections == 1
    assert book.is_law_suspended(law1) is True
    assert book.is_law_suspended(law2) is True

    # Re-confirming unchanged pair 2 in Gen 3 restores it cleanly.
    book.ingest_claim(
        GraphEvidenceClaim("g3_2", 20, 3, "rare_root", pairs[2][0], None, pairs[2][1], True)
    )
    law2_after, _, _ = book.resolve_for_symptom(pairs[2][0])
    assert law2_after is not None and book.is_law_suspended(law2_after) is False

    # 4-regime offline stress check with escalating scope.
    cfg = MultiHopConfig(seed=20270201, generations=4, shift_generation=3, enable_multi_hop=True)
    _, symptom_to_pattern, _, _ = _build_m2_world_spec(cfg)
    all_pairs = list(symptom_to_pattern.keys())
    primary = HeterogeneousMockBackend(model_id="mock-alpha", blind_pairs=frozenset(all_pairs[:3]))
    secondary = HeterogeneousMockBackend(model_id="mock-beta", blind_pairs=frozenset(all_pairs[3:]))
    e_suite = run_gi_v03_stress_suite(
        primary_backend=primary,
        secondary_backend=secondary,
        seeds=(20270201,),
        shift_failure_threshold=2,
        suspension_scope="escalating",
    )
    assert e_suite["all_replays_matched"] is True
    assert e_suite["suspension_scope"] == "escalating"
    assert e_suite["regimes"]["STABLE"]["arms"]["A8_COMP_DIV_SHIFT"]["false_alarms"] == 0


def test_gi_v03_regime_spec_preserves_custom_task_counts() -> None:
    """Passing regime_spec preserves custom routine_per_gen and rare_per_gen from base config."""

    cfg = MultiHopConfig(seed=20270201, generations=2, routine_per_gen=0, rare_per_gen=1)
    backend = HeterogeneousMockBackend(model_id="mock-alpha", blind_pairs=frozenset())
    without_regime = run_gi_ablation_suite(
        primary_backend=backend,
        config=cfg,
        ablations=[ALL_ABLATION_PRESETS["A7_COMP_SHIFT"]],
    )
    with_regime = run_gi_ablation_suite(
        primary_backend=backend,
        config=cfg,
        ablations=[ALL_ABLATION_PRESETS["A7_COMP_SHIFT"]],
        regime_spec=GI_V03_REGIMES["STABLE"],
    )
    assert without_regime["all_replays_matched"] is True
    assert with_regime["all_replays_matched"] is True
    assert without_regime["total_compute"]["calls"] == 2
    assert with_regime["total_compute"]["calls"] == 2


def test_gi_v03_shift_threshold_only_records_v03_controls() -> None:
    """Overriding only shift_failure_threshold records v03_controls while defaults stay legacy."""

    cfg = MultiHopConfig(seed=20270201, generations=2, routine_per_gen=0, rare_per_gen=1)
    backend = HeterogeneousMockBackend(model_id="mock-alpha", blind_pairs=frozenset())
    legacy = run_gi_ablation_suite(
        primary_backend=backend,
        config=cfg,
        ablations=[ALL_ABLATION_PRESETS["A7_COMP_SHIFT"]],
    )
    threshold_only = run_gi_ablation_suite(
        primary_backend=backend,
        config=cfg,
        ablations=[ALL_ABLATION_PRESETS["A7_COMP_SHIFT"]],
        shift_failure_threshold=3,
    )
    assert legacy["all_replays_matched"] is True
    assert threshold_only["all_replays_matched"] is True
    assert "v03_controls" not in legacy
    assert threshold_only["v03_controls"]["shift_failure_threshold"] == 3
    assert threshold_only["v03_controls"]["suspension_scope"] == "global"
    assert threshold_only["v03_controls"]["regime"] is None
