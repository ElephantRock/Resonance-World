"""Offline tests for Living Ops v0.2 Phase M2 (Multi-Hop Cascades + Topology Graph)."""

from __future__ import annotations

import pytest

from resonance_world.experimental_runtime.living_ops_m2 import (
    CLAIM_NAMESPACE_PREFIX,
    EvidenceTopologyGraph,
    GraphEvidenceClaim,
    MultiHopConfig,
    MultiHopTask,
    run_m2_comparison,
    run_m2_topology_drift_comparison,
)


def test_m2_contextgraph_separates_from_flat_and_recency_on_multi_hop() -> None:
    report = run_m2_comparison(
        MultiHopConfig(seed=20261224, generations=4, enable_multi_hop=True)
    )
    assert report["all_replays_matched"] is True
    assert report["enable_multi_hop"] is True
    arms = report["arms"]
    assert arms["CONTEXTGRAPH_TOPOLOGY"]["rare_accuracy_later"] == 1.0
    assert arms["FLAT_EXACT_INDEX"]["rare_accuracy_later"] < 0.35
    assert arms["RECENCY_ONLY"]["rare_accuracy_later"] == 0.0
    assert report["contextgraph_minus_recency_later"] == 1.0
    assert report["contextgraph_minus_flat_later"] >= 0.65


def test_m2_negative_control_no_multi_hop_ties_flat_index() -> None:
    report = run_m2_comparison(
        MultiHopConfig(seed=20261224, generations=4, enable_multi_hop=False)
    )
    assert report["all_replays_matched"] is True
    assert report["contextgraph_minus_flat_later"] == 0.0
    assert report["arms"]["CONTEXTGRAPH_TOPOLOGY"]["rare_accuracy_later"] == 1.0
    assert report["arms"]["FLAT_EXACT_INDEX"]["rare_accuracy_later"] == 1.0
    assert report["arms"]["RECENCY_ONLY"]["rare_accuracy_later"] == 0.0


def test_m2_regime_shift_penalizes_stale_graph_memory_and_recovers() -> None:
    report = run_m2_comparison(
        MultiHopConfig(
            seed=20261224, generations=4, shift_generation=3, enable_multi_hop=True
        )
    )
    assert report["all_replays_matched"] is True
    cg = report["arms"]["CONTEXTGRAPH_TOPOLOGY"]
    assert cg["stale_memory_hits"] == 5
    assert cg["pre_shift_rare_rate"] > 0.0
    assert cg["shift_gen_rare_rate"] < 1.0
    assert cg["post_shift_rare_rate"] == 1.0
    assert report["contextgraph_minus_flat_later"] > 0.5


def test_m2_is_deterministic_across_repeated_runs() -> None:
    cfg = MultiHopConfig(
        seed=20261225, generations=4, shift_generation=3, enable_multi_hop=True
    )
    first = run_m2_comparison(cfg)
    second = run_m2_comparison(cfg)
    assert first == second


def test_m2_topology_graph_enforces_escaped_claim_namespace() -> None:
    graph = EvidenceTopologyGraph()
    with pytest.raises(ValueError, match=CLAIM_NAMESPACE_PREFIX):
        graph.ingest(
            GraphEvidenceClaim(
                claim_id="raw-producer-id-123",
                seq=0,
                generation=1,
                kind="rare_root",
                source_pair=("auth", "storage"),
                target_pair=None,
                action="circuit_break",
                succeeded=True,
            )
        )


def test_edge_lifecycle_threshold_suspension_prunes_direct_and_two_hop_retrieval() -> None:
    """Suspended edges resist 1-trial noise and are pruned from BOTH direct and 2-hop BFS."""

    g = EvidenceTopologyGraph(falsification_threshold=2, escalating_threshold_cap=3)
    src = ("edge", "gateway")
    old_root = ("auth", "storage")
    g.ingest(
        GraphEvidenceClaim(
            claim_id=f"{CLAIM_NAMESPACE_PREFIX}t:0",
            seq=0,
            generation=1,
            kind="dep_edge",
            source_pair=src,
            target_pair=old_root,
            action="bridge:router",
            succeeded=True,
        )
    )
    g.ingest(
        GraphEvidenceClaim(
            claim_id=f"{CLAIM_NAMESPACE_PREFIX}t:1",
            seq=1,
            generation=1,
            kind="rare_root",
            source_pair=old_root,
            target_pair=None,
            action="circuit_break",
            succeeded=True,
        )
    )
    task = MultiHopTask("t0", 2, 0, 1, "rare", src, "cascade")

    # 1 transient failure -> remains active (no false alarm)
    r1 = g.record_edge_outcome(src, old_root, succeeded=False, generation=2)
    assert r1["transitioned"] is False
    assert r1["to_status"] == "active"
    assert len(g.retrieve(task, budget=4)) == 2

    # 2nd consecutive failure -> suspended; pruned from BOTH direct lookup AND 2-hop adjacency
    r2 = g.record_edge_outcome(src, old_root, succeeded=False, generation=2)
    assert r2["transitioned"] is True
    assert r2["to_status"] == "suspended"
    assert (src, old_root) in g.suspended_edges()
    assert g.retrieve(task, budget=4) == []
    assert g._reachable_within_hops(src, max_hops=2) == set(src)

    # Reinstating via positive outcome escalates threshold 2 -> 3 and restores retrieval
    r3 = g.record_edge_outcome(src, old_root, succeeded=True, generation=3)
    assert r3["transitioned"] is True
    assert r3["to_status"] == "active"
    st = g.edge_state(src, old_root)
    assert st is not None
    assert st["version"] == 3
    assert st["effective_threshold"] == 3
    assert len(g.retrieve(task, budget=4)) == 2


def test_invalidated_edge_blocks_silent_reingest_and_supports_snapshot_restore() -> None:
    """Invalidated edges cannot be silently reactivated by stale dep_edge ingest."""

    g = EvidenceTopologyGraph()
    src = ("edge", "gateway")
    old_root = ("auth", "storage")
    g.ingest(
        GraphEvidenceClaim(
            claim_id=f"{CLAIM_NAMESPACE_PREFIX}inv:0",
            seq=0,
            generation=1,
            kind="dep_edge",
            source_pair=src,
            target_pair=old_root,
            action="bridge:router",
            succeeded=True,
        )
    )
    assert g.invalidate_edge(src, old_root, reason="service_decommissioned") is True
    assert (src, old_root) in g.invalidated_edges()

    # Stale ingest must NOT silently reactivate an invalidated edge
    g.ingest(
        GraphEvidenceClaim(
            claim_id=f"{CLAIM_NAMESPACE_PREFIX}inv:1",
            seq=1,
            generation=2,
            kind="dep_edge",
            source_pair=src,
            target_pair=old_root,
            action="bridge:router",
            succeeded=True,
        )
    )
    assert (src, old_root) in g.invalidated_edges()
    assert g.active_edges() == ()

    # Snapshot + restore round-trip preserves exact invalidated status & events
    snap = g.snapshot_state()
    g2 = EvidenceTopologyGraph()
    g2.ingest(
        GraphEvidenceClaim(
            claim_id=f"{CLAIM_NAMESPACE_PREFIX}inv:0",
            seq=0,
            generation=1,
            kind="dep_edge",
            source_pair=src,
            target_pair=old_root,
            action="bridge:router",
            succeeded=True,
        )
    )
    g2.restore_state(snap)
    assert g2.invalidated_edges() == ((src, old_root),)
    assert g2.active_edges() == ()
    assert len(g2.lifecycle_events()) == 1

    # Explicit reinstate_edge reactivates it with a version bump
    assert g2.reinstate_edge(src, old_root, generation=3) is True
    assert g2.active_edges() == ((src, old_root),)


def test_m2_topology_drift_benchmark_separates_lifecycle_guarded_from_static_graph() -> None:
    """Lifecycle-guarded graph eliminates stale-edge leakage with 0 false alarms & 0 collateral."""

    report = run_m2_topology_drift_comparison(
        falsification_threshold=2, escalating_threshold_cap=3
    )
    static = report["STATIC_APPEND_ONLY"]
    guarded = report["LIFECYCLE_GUARDED"]

    # Static append-only graph leaks stale old_root both before and after rediscovery
    assert static["pre_rediscovery_stale_root_leaked"] is True
    assert static["post_rediscovery_stale_edge_retrieved"] is True

    # Lifecycle-guarded graph eliminates stale-edge leakage with 0 false alarms & 0 collateral
    assert guarded["noisy_false_alarm_suspensions"] == 0
    assert guarded["pre_rediscovery_stale_root_leaked"] is False
    assert guarded["post_rediscovery_stale_edge_retrieved"] is False
    assert guarded["post_drift_action_correct"] is True
    assert guarded["intact_action_correct"] is True
    assert guarded["intact_collateral_suspensions"] == 0
    assert guarded["suspended_edges_count"] == 1
    assert guarded["active_edges_count"] == 2

