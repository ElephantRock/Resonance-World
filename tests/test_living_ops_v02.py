"""Offline tests for the Living Ops v0.2 institutional-memory arena."""

from __future__ import annotations

from resonance_world.experimental_runtime.living_ops import (
    DEFAULT_RARE_FALLBACK,
    EvidenceClaim,
    IncidentTask,
    LivingOpsConfig,
    _propose_action,
    _retrieve_evidence,
    run_living_ops_comparison,
)


def test_living_ops_default_comparison_flushes_recency_and_replays_cleanly() -> None:
    report = run_living_ops_comparison(LivingOpsConfig())
    assert report["all_replays_matched"] is True

    arms = report["arms"]
    assert arms["RESET"]["rare_accuracy_later"] == 0.0
    assert arms["RECENCY_ONLY"]["rare_accuracy_later"] == 0.0
    assert arms["INDEXED_INSTITUTION"]["rare_accuracy_later"] == 1.0
    assert arms["INDEXED_INSTITUTION"]["zero_repeat_rate"] == 1.0
    assert arms["RECENCY_ONLY"]["repeat_rare_failures"] > 0
    assert (
        arms["INDEXED_INSTITUTION"]["total_discovery_retries"]
        < arms["RECENCY_ONLY"]["total_discovery_retries"]
    )
    assert report["contrasts"]["indexed_minus_recency_later"] == 1.0
    # Equal bounded retrieval budget and identical append-only ledger size.
    assert (
        arms["INDEXED_INSTITUTION"]["retrieval_budget"]
        == arms["RECENCY_ONLY"]["retrieval_budget"]
    )
    assert (
        arms["INDEXED_INSTITUTION"]["ledger_size"]
        == arms["RECENCY_ONLY"]["ledger_size"]
    )


def test_living_ops_is_deterministic_across_repeated_runs() -> None:
    first = run_living_ops_comparison(LivingOpsConfig(seed=42))
    second = run_living_ops_comparison(LivingOpsConfig(seed=42))
    assert first == second


def test_living_ops_without_routine_flood_lets_recency_recover() -> None:
    """No-forced-sign control: when routine traffic does not flush the window,
    RECENCY_ONLY retains rare evidence and closes the gap."""

    report = run_living_ops_comparison(
        LivingOpsConfig(routine_per_gen=0, rare_per_gen=4, retrieval_budget=6, num_rare_patterns=4)
    )
    assert report["all_replays_matched"] is True
    assert report["arms"]["RECENCY_ONLY"]["rare_accuracy_later"] > 0.5
    assert report["contrasts"]["indexed_minus_recency_later"] < 0.5


def test_living_ops_regime_shift_penalizes_stale_memory_and_recovers() -> None:
    """Two-sided property: after a hidden coupling shift at generation 3,
    INDEXED_INSTITUTION incurs staleness failures then updates to the new fix."""

    report = run_living_ops_comparison(LivingOpsConfig(generations=5, shift_generation=3))
    assert report["all_replays_matched"] is True
    per_gen = report["arms"]["INDEXED_INSTITUTION"]["per_generation_rare_rate"]
    assert per_gen[1] == 1.0  # generation 2 uses generation 1 evidence
    assert per_gen[2] < 1.0   # generation 3 pays staleness cost after the shift
    assert per_gen[3] == 1.0  # generation 4 recovers using updated evidence


def test_retrieve_evidence_respects_budget_and_policy_cannot_peek_truth() -> None:
    task = IncidentTask(
        task_id="t0",
        generation=2,
        step_in_gen=0,
        global_step=20,
        kind="rare",
        service_pair=("auth", "billing"),
        symptom="cascade:auth+billing",
    )
    ledger = [
        EvidenceClaim(
            seq=0,
            generation=1,
            service_pair=("auth", "billing"),
            kind="rare",
            action="circuit_break",
            succeeded=True,
        ),
        *[
            EvidenceClaim(
                seq=i,
                generation=1,
                service_pair=("storage", "gateway"),
                kind="routine",
                action="standard_patch",
                succeeded=True,
            )
            for i in range(1, 10)
        ],
    ]
    assert _retrieve_evidence("RESET", ledger, task, budget=4) == []
    recency = _retrieve_evidence("RECENCY_ONLY", ledger, task, budget=4)
    indexed = _retrieve_evidence("INDEXED_INSTITUTION", ledger, task, budget=4)
    assert len(recency) == 4
    # Only the 1 topology-matching claim exists; unrelated routine noise is excluded.
    assert len(indexed) == 1
    assert _propose_action(task, recency) == DEFAULT_RARE_FALLBACK
    assert _propose_action(task, indexed) == "circuit_break"
