"""Offline tests for Living Ops v0.2 Phase M2 (Multi-Hop Cascades + Topology Graph)."""

from __future__ import annotations

import pytest

from resonance_world.experimental_runtime.living_ops_m2 import (
    CLAIM_NAMESPACE_PREFIX,
    EvidenceTopologyGraph,
    GraphEvidenceClaim,
    MultiHopConfig,
    run_m2_comparison,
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
