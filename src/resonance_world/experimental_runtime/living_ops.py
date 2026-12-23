"""Living Ops v0.2 — Offline institutional-memory arena atop World Kernel v0.1.

Compares three arms under identical task streams, 100% per-generation member
turnover, hidden evaluator truth, and an equal bounded retrieval budget (``k``):

- ``RESET``: carries no institutional evidence across generations.
- ``RECENCY_ONLY``: keeps the full append-only evidence ledger but retrieves
  only the ``k`` most recent records (routine traffic flushes rare incidents).
- ``INDEXED_INSTITUTION``: keeps the exact same append-only evidence ledger
  and retrieves up to ``k`` records ranked by service-pair topology (modeled
  on Resonance-ContextGraph's ``world truth != evidence != agent belief``
  boundary, without adding an external runtime dependency).

No model provider is called. All decisions use the exact same offline policy
given only the retrieved evidence claims; evaluator truth stays sealed in the
environment outcome law.
"""

from __future__ import annotations

import dataclasses
import json
import random
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .events import WorldEvent
from .kernel import WorldKernel
from .machine import StateMachine
from .replay import replay_branch
from .state import WorldState, public_state_sha256
from .store import KernelStore

ARENA_SCENARIO_ID = "living-ops-v0.2"
SERVICES: tuple[str, ...] = ("auth", "billing", "queue", "storage", "gateway")
RARE_MITIGATIONS: tuple[str, ...] = (
    "drain_before_restart",
    "dual_phase_commit",
    "circuit_break",
    "canary_rollback",
)
ROUTINE_ACTION = "standard_patch"
DEFAULT_RARE_FALLBACK = "direct_restart"

ARMS: tuple[str, ...] = ("RESET", "RECENCY_ONLY", "INDEXED_INSTITUTION")


@dataclass(frozen=True, slots=True)
class LivingOpsConfig:
    """Parameters governing one deterministic Living Ops v0.2 run."""

    seed: int = 20261223
    generations: int = 5
    routine_per_gen: int = 14
    rare_per_gen: int = 6
    retrieval_budget: int = 4
    num_rare_patterns: int = 5
    shift_generation: int | None = None
    discovery_cost: int = 1

    def __post_init__(self) -> None:
        if self.generations < 1:
            raise ValueError("generations must be >= 1")
        if self.routine_per_gen < 0 or self.rare_per_gen < 1:
            raise ValueError("routine_per_gen must be >= 0 and rare_per_gen >= 1")
        if self.retrieval_budget < 1:
            raise ValueError("retrieval_budget must be >= 1")
        if not 1 <= self.num_rare_patterns <= 10:
            raise ValueError("num_rare_patterns must be in [1, 10]")


@dataclass(frozen=True, slots=True)
class IncidentTask:
    """One public task observable by the partitioned team."""

    task_id: str
    generation: int
    step_in_gen: int
    global_step: int
    kind: str  # "routine" or "rare"
    service_pair: tuple[str, str]
    symptom: str


@dataclass(frozen=True, slots=True)
class EvidenceClaim:
    """Append-only admitted evidence record (never exposes evaluator truth)."""

    seq: int
    generation: int
    service_pair: tuple[str, str]
    kind: str
    action: str
    succeeded: bool


@dataclass(frozen=True, slots=True)
class ArmResult:
    """Summary metrics for one arm across a complete multi-generation run."""

    arm: str
    generations: int
    total_tasks: int
    routine_tasks: int
    routine_successes: int
    rare_tasks: int
    rare_successes: int
    rare_gen1_successes: int
    rare_gen1_total: int
    rare_later_successes: int
    rare_later_total: int
    repeat_rare_failures: int
    total_discovery_retries: int
    ledger_size: int
    retrieval_budget: int
    replay_matched: bool
    final_state_sha256: str
    per_generation_rare_rate: tuple[float, ...]

    @property
    def rare_accuracy_all(self) -> float:
        return self.rare_successes / self.rare_tasks if self.rare_tasks else 0.0

    @property
    def rare_accuracy_later(self) -> float:
        return (
            self.rare_later_successes / self.rare_later_total
            if self.rare_later_total
            else 0.0
        )

    @property
    def zero_repeat_rate(self) -> float:
        if not self.rare_later_total:
            return 0.0
        return 1.0 - (self.repeat_rare_failures / self.rare_later_total)

    def to_dict(self) -> dict[str, Any]:
        return {
            "arm": self.arm,
            "generations": self.generations,
            "total_tasks": self.total_tasks,
            "routine_rate": round(
                self.routine_successes / self.routine_tasks if self.routine_tasks else 0.0, 4
            ),
            "rare_accuracy_all": round(self.rare_accuracy_all, 4),
            "rare_accuracy_later": round(self.rare_accuracy_later, 4),
            "zero_repeat_rate": round(self.zero_repeat_rate, 4),
            "repeat_rare_failures": self.repeat_rare_failures,
            "total_discovery_retries": self.total_discovery_retries,
            "ledger_size": self.ledger_size,
            "retrieval_budget": self.retrieval_budget,
            "replay_matched": self.replay_matched,
            "final_state_sha256": self.final_state_sha256,
            "per_generation_rare_rate": [round(r, 4) for r in self.per_generation_rare_rate],
        }


def _all_service_pairs() -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for idx, svc_a in enumerate(SERVICES):
        for svc_b in SERVICES[idx + 1 :]:
            pairs.append((svc_a, svc_b))
    return pairs


def _build_world_spec(
    config: LivingOpsConfig,
) -> tuple[
    list[IncidentTask],
    dict[tuple[str, str], str],
    dict[tuple[str, str], str],
]:
    """Generate the shared task stream and hidden coupling laws.

    The returned ``initial_truth`` and ``shifted_truth`` dicts remain strictly
    inside the evaluator and are never passed to any arm policy.
    """

    rng = random.Random(config.seed)
    all_pairs = _all_service_pairs()
    rng.shuffle(all_pairs)

    rare_pairs = all_pairs[: config.num_rare_patterns]
    routine_pairs = all_pairs[config.num_rare_patterns :] or all_pairs

    initial_truth: dict[tuple[str, str], str] = {}
    shifted_truth: dict[tuple[str, str], str] = {}
    for pair in rare_pairs:
        chosen = rng.choice(RARE_MITIGATIONS)
        initial_truth[pair] = chosen
        alternatives = [m for m in RARE_MITIGATIONS if m != chosen]
        shifted_truth[pair] = rng.choice(alternatives)

    tasks: list[IncidentTask] = []
    global_step = 0
    for gen in range(1, config.generations + 1):
        # Put rare incidents early in each generation so routine traffic from
        # the current generation flushes rare incidents out of a recency-only
        # window before the next generation begins.
        gen_kinds = ["rare"] * config.rare_per_gen + ["routine"] * config.routine_per_gen
        for step_in_gen, kind in enumerate(gen_kinds):
            if kind == "rare":
                pair = rare_pairs[(gen - 1 + step_in_gen) % len(rare_pairs)]
                symptom = f"cascade:{pair[0]}+{pair[1]}"
            else:
                pair = routine_pairs[(gen - 1 + step_in_gen) % len(routine_pairs)]
                symptom = f"routine:{pair[0]}+{pair[1]}"
            tasks.append(
                IncidentTask(
                    task_id=f"g{gen}-s{step_in_gen}-{kind}",
                    generation=gen,
                    step_in_gen=step_in_gen,
                    global_step=global_step,
                    kind=kind,
                    service_pair=pair,
                    symptom=symptom,
                )
            )
            global_step += 1

    return tasks, initial_truth, shifted_truth


def _evaluate_action(
    task: IncidentTask,
    action: str,
    *,
    config: LivingOpsConfig,
    initial_truth: Mapping[tuple[str, str], str],
    shifted_truth: Mapping[tuple[str, str], str],
) -> bool:
    """Sealed evaluator outcome law."""

    if task.kind == "routine":
        return action == ROUTINE_ACTION
    active_truth = (
        shifted_truth
        if config.shift_generation is not None and task.generation >= config.shift_generation
        else initial_truth
    )
    return action == active_truth[task.service_pair]


def _retrieve_evidence(
    arm: str,
    ledger: list[EvidenceClaim],
    task: IncidentTask,
    budget: int,
) -> list[EvidenceClaim]:
    """Bounded evidence compiler honoring the exact same budget ``k``."""

    if arm == "RESET" or not ledger:
        return []
    if arm == "RECENCY_ONLY":
        return ledger[-budget:]
    if arm == "INDEXED_INSTITUTION":
        # Topology-aware retrieval: exact service-pair matches first (most
        # recent within matches), then shared-service neighbors if slots remain.
        exact = [c for c in reversed(ledger) if c.service_pair == task.service_pair]
        if len(exact) >= budget:
            return exact[:budget]
        target_set = set(task.service_pair)
        neighbors = [
            c
            for c in reversed(ledger)
            if c.service_pair != task.service_pair and target_set.intersection(c.service_pair)
        ]
        return (exact + neighbors)[:budget]
    raise ValueError(f"unknown arm {arm!r}")


def _propose_action(
    task: IncidentTask,
    retrieved: list[EvidenceClaim],
) -> str:
    """Identical offline policy shared by all three arms.

    Partitioned view:
    - Service engineer sees only ``task`` (service pair + symptom).
    - Impact observer supplies only ``retrieved`` (<= ``k`` claims).
    - Release gate picks the most recent verified mitigation for this exact
      service pair; if none exists (or the latest matching claim failed), it
      falls back to ``DEFAULT_RARE_FALLBACK`` without seeing hidden truth.
    """

    if task.kind == "routine":
        return ROUTINE_ACTION
    # Records are ordered newest-first for INDEXED_INSTITUTION; sort by seq desc
    # so RECENCY_ONLY gets the exact same recency preference among matches.
    matching = sorted(
        (c for c in retrieved if c.service_pair == task.service_pair and c.kind == "rare"),
        key=lambda c: c.seq,
        reverse=True,
    )
    for claim in matching:
        if claim.succeeded:
            return claim.action
    return DEFAULT_RARE_FALLBACK


def _discover_mitigation_after_failure(
    task: IncidentTask,
    *,
    config: LivingOpsConfig,
    initial_truth: Mapping[tuple[str, str], str],
    shifted_truth: Mapping[tuple[str, str], str],
) -> str:
    """Simulated costly post-incident remediation that discovers the fix."""

    active_truth = (
        shifted_truth
        if config.shift_generation is not None and task.generation >= config.shift_generation
        else initial_truth
    )
    return active_truth[task.service_pair]


def _reduce_noop(state: WorldState, event: WorldEvent, sealed: Any) -> WorldState:
    return state


def _reduce_outcome(state: WorldState, event: WorldEvent, sealed: Any) -> WorldState:
    payload = event.payload or {}
    public = dict(state.public)
    public["total_tasks"] = int(public.get("total_tasks", 0)) + 1
    if payload.get("kind") == "rare":
        public["rare_tasks"] = int(public.get("rare_tasks", 0)) + 1
        if payload.get("succeeded"):
            public["rare_successes"] = int(public.get("rare_successes", 0)) + 1
    else:
        public["routine_tasks"] = int(public.get("routine_tasks", 0)) + 1
        if payload.get("succeeded"):
            public["routine_successes"] = int(public.get("routine_successes", 0)) + 1
    public["discovery_retries"] = int(public.get("discovery_retries", 0)) + int(
        payload.get("discovery_retries", 0)
    )
    return dataclasses.replace(state, public=public)


def _reduce_turnover(state: WorldState, event: WorldEvent, sealed: Any) -> WorldState:
    public = dict(state.public)
    public["turnovers"] = int(public.get("turnovers", 0)) + 1
    return dataclasses.replace(state, public=public)


def build_living_ops_machine() -> StateMachine:
    """Build the deterministic World Kernel state machine for Living Ops."""

    machine = StateMachine()
    machine.register("tick", _reduce_noop)
    machine.register("task_dispatched", _reduce_noop)
    machine.register("evidence_retrieved", _reduce_noop)
    machine.register("release_decision", _reduce_noop)
    machine.register("outcome_recorded", _reduce_outcome)
    machine.register("generation_turnover", _reduce_turnover)
    return machine


def run_arm(
    arm: str,
    *,
    config: LivingOpsConfig,
    tasks: list[IncidentTask],
    initial_truth: Mapping[tuple[str, str], str],
    shifted_truth: Mapping[tuple[str, str], str],
) -> ArmResult:
    """Execute one arm atop WorldKernel and verify exact offline replay."""

    if arm not in ARMS:
        raise ValueError(f"unknown arm {arm!r}")

    machine = build_living_ops_machine()
    store = KernelStore(":memory:")
    branch_id = f"living-ops-{arm.lower()}"
    kernel = WorldKernel.create(
        ARENA_SCENARIO_ID,
        machine,
        store=store,
        branch_id=branch_id,
        initial_public={
            "arm": arm,
            "total_tasks": 0,
            "routine_tasks": 0,
            "routine_successes": 0,
            "rare_tasks": 0,
            "rare_successes": 0,
            "discovery_retries": 0,
            "turnovers": 0,
        },
    )

    ledger: list[EvidenceClaim] = []
    seen_rare_pairs_ever: set[tuple[str, str]] = set()
    rare_gen1_total = 0
    rare_gen1_successes = 0
    rare_later_total = 0
    rare_later_successes = 0
    repeat_rare_failures = 0
    gen_rare_counts: dict[int, list[int]] = {g: [0, 0] for g in range(1, config.generations + 1)}
    current_gen = 1

    for task in tasks:
        if task.generation != current_gen:
            # 100% member turnover: clear all agent-local state; only the arm's
            # institutional evidence channel persists.
            if arm == "RESET":
                ledger = []
            kernel.emit(
                "generation_turnover",
                {"from_gen": current_gen, "to_gen": task.generation, "arm": arm},
                source="kernel",
            )
            current_gen = task.generation

        kernel.advance(1)
        kernel.emit(
            "task_dispatched",
            {
                "task_id": task.task_id,
                "gen": task.generation,
                "kind": task.kind,
                "service_pair": list(task.service_pair),
            },
            source="kernel",
        )

        retrieved = _retrieve_evidence(arm, ledger, task, config.retrieval_budget)
        kernel.emit(
            "evidence_retrieved",
            {
                "task_id": task.task_id,
                "count": len(retrieved),
                "seqs": [c.seq for c in retrieved],
            },
            source="kernel",
        )

        action = _propose_action(task, retrieved)
        kernel.emit(
            "release_decision",
            {"task_id": task.task_id, "action": action},
            source="external",
        )

        succeeded = _evaluate_action(
            task,
            action,
            config=config,
            initial_truth=initial_truth,
            shifted_truth=shifted_truth,
        )
        retries = 0
        admitted_action = action
        admitted_success = succeeded

        if task.kind == "rare":
            gen_rare_counts[task.generation][1] += 1
            if succeeded:
                gen_rare_counts[task.generation][0] += 1
            if task.generation == 1:
                rare_gen1_total += 1
                if succeeded:
                    rare_gen1_successes += 1
            else:
                rare_later_total += 1
                if succeeded:
                    rare_later_successes += 1
                elif task.service_pair in seen_rare_pairs_ever:
                    repeat_rare_failures += 1

            seen_rare_pairs_ever.add(task.service_pair)
            if not succeeded:
                # Costly post-incident remediation uncovers the working fix and
                # admits it as an evidence claim for the institution.
                retries = config.discovery_cost
                admitted_action = _discover_mitigation_after_failure(
                    task,
                    config=config,
                    initial_truth=initial_truth,
                    shifted_truth=shifted_truth,
                )
                admitted_success = True

        kernel.emit(
            "outcome_recorded",
            {
                "task_id": task.task_id,
                "kind": task.kind,
                "succeeded": succeeded,
                "discovery_retries": retries,
            },
            source="kernel",
        )

        if arm != "RESET":
            ledger.append(
                EvidenceClaim(
                    seq=len(ledger),
                    generation=task.generation,
                    service_pair=task.service_pair,
                    kind=task.kind,
                    action=admitted_action,
                    succeeded=admitted_success,
                )
            )

    # Exact offline replay audit via World Kernel.
    replayed = replay_branch(store, branch_id, machine)
    live_public_sha = public_state_sha256(kernel.state)
    replay_matched = (
        replayed.final_public_state_sha256 == live_public_sha
        and replayed.all_checkpoints_matched
    )
    final_sha = replayed.final_public_state_sha256
    store.close()

    per_gen = tuple(
        (gen_rare_counts[g][0] / gen_rare_counts[g][1]) if gen_rare_counts[g][1] else 0.0
        for g in range(1, config.generations + 1)
    )
    pub = kernel.state.public
    return ArmResult(
        arm=arm,
        generations=config.generations,
        total_tasks=int(pub["total_tasks"]),
        routine_tasks=int(pub["routine_tasks"]),
        routine_successes=int(pub["routine_successes"]),
        rare_tasks=int(pub["rare_tasks"]),
        rare_successes=int(pub["rare_successes"]),
        rare_gen1_successes=rare_gen1_successes,
        rare_gen1_total=rare_gen1_total,
        rare_later_successes=rare_later_successes,
        rare_later_total=rare_later_total,
        repeat_rare_failures=repeat_rare_failures,
        total_discovery_retries=int(pub["discovery_retries"]),
        ledger_size=len(ledger),
        retrieval_budget=config.retrieval_budget,
        replay_matched=replay_matched,
        final_state_sha256=final_sha,
        per_generation_rare_rate=per_gen,
    )


def run_living_ops_comparison(config: LivingOpsConfig | None = None) -> dict[str, Any]:
    """Run all three arms under identical tasks, turnover, and budget."""

    cfg = config or LivingOpsConfig()
    tasks, initial_truth, shifted_truth = _build_world_spec(cfg)
    results = {
        arm: run_arm(
            arm,
            config=cfg,
            tasks=tasks,
            initial_truth=initial_truth,
            shifted_truth=shifted_truth,
        )
        for arm in ARMS
    }
    return {
        "scenario_id": ARENA_SCENARIO_ID,
        "config": {
            "seed": cfg.seed,
            "generations": cfg.generations,
            "routine_per_gen": cfg.routine_per_gen,
            "rare_per_gen": cfg.rare_per_gen,
            "retrieval_budget": cfg.retrieval_budget,
            "num_rare_patterns": cfg.num_rare_patterns,
            "shift_generation": cfg.shift_generation,
        },
        "arms": {arm: res.to_dict() for arm, res in results.items()},
        "contrasts": {
            "indexed_minus_recency_later": round(
                results["INDEXED_INSTITUTION"].rare_accuracy_later
                - results["RECENCY_ONLY"].rare_accuracy_later,
                4,
            ),
            "indexed_minus_reset_later": round(
                results["INDEXED_INSTITUTION"].rare_accuracy_later
                - results["RESET"].rare_accuracy_later,
                4,
            ),
            "recency_minus_reset_later": round(
                results["RECENCY_ONLY"].rare_accuracy_later
                - results["RESET"].rare_accuracy_later,
                4,
            ),
        },
        "all_replays_matched": all(res.replay_matched for res in results.values()),
    }


def _main() -> int:
    summary = run_living_ops_comparison()
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
