"""Offline unit & ablation tests for Generational Intelligence Track (GI-v0.1)."""

from __future__ import annotations

from pathlib import Path

from resonance_world.experimental_runtime.generational_intelligence import (
    ABLATION_PRESETS,
    GI_MANIFEST_SCHEMA,
    ConceptualLawBook,
    HeterogeneousMockBackend,
    ReframingTracker,
    run_gi_ablation_suite,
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
