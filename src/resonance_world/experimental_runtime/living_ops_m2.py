"""Living Ops v0.2 — Phase M2 Offline Prototype (Multi-Hop Cascades + Topology Graph).

Respects the standing ``ContextGraph v0.1.0`` observer-only production boundary
documented in ``docs/contextgraph-v0.1.0-integration.md``:

- Does **not** modify ``context_graph_adapter.py`` or ``context_graph_runtime.py``.
- Does **not** add any production consumer of ContextGraph outside Observatory.
- Lives strictly inside ``experimental_runtime`` as an offline Tier 1 Lab Mode
  prototype modeling ``world truth != evidence != agent belief`` with escaped
  transport claim namespaces (``living-ops:claim:...``).

Compares three arms under identical task streams, 100% generational turnover,
sealed evaluator truth, and equal bounded retrieval budget (``k=4``):

- ``RECENCY_ONLY``: last ``k`` admitted evidence claims by ``seq``.
- ``FLAT_EXACT_INDEX``: exact ``symptom_pair`` match first, then direct 1-hop
  shared-service neighbors (equivalent to the M1 ``INDEXED_INSTITUTION`` baseline).
- ``CONTEXTGRAPH_TOPOLOGY``: constructs a dependency graph strictly from
  admitted evidence claims and performs bounded 2-hop topology-ranked retrieval
  to surface indirect root-cause claims and their bridging link within ``k``.
"""

from __future__ import annotations

import json
import random
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .kernel import WorldKernel
from .living_ops import (
    ARENA_SCENARIO_ID,
    DEFAULT_RARE_FALLBACK,
    RARE_MITIGATIONS,
    ROUTINE_ACTION,
    build_living_ops_machine,
)
from .replay import replay_branch
from .state import public_state_sha256
from .store import KernelStore

M2_ARENA_SCENARIO_ID = f"{ARENA_SCENARIO_ID}-m2-multihop"
M2_SERVICES: tuple[str, ...] = (
    "edge",
    "gateway",
    "router",
    "auth",
    "billing",
    "queue",
    "storage",
    "ledger",
)
M2_ARMS: tuple[str, ...] = (
    "RECENCY_ONLY",
    "FLAT_EXACT_INDEX",
    "CONTEXTGRAPH_TOPOLOGY",
)
CLAIM_NAMESPACE_PREFIX = "living-ops:claim:"


@dataclass(frozen=True, slots=True)
class MultiHopConfig:
    """Deterministic configuration for one Living Ops v0.2 M2 offline run."""

    seed: int = 20261224
    generations: int = 4
    routine_per_gen: int = 14
    rare_per_gen: int = 6
    retrieval_budget: int = 4
    shift_generation: int | None = None
    enable_multi_hop: bool = True
    discovery_cost: int = 1

    def __post_init__(self) -> None:
        if self.generations < 1:
            raise ValueError("generations must be >= 1")
        if self.routine_per_gen < 0 or self.rare_per_gen < 1:
            raise ValueError("routine_per_gen must be >= 0 and rare_per_gen >= 1")
        if self.retrieval_budget < 2:
            raise ValueError("retrieval_budget must be >= 2 for link + root claims")


@dataclass(frozen=True, slots=True)
class CascadePattern:
    """Hidden structural definition of one rare cascade pattern."""

    pattern_id: str
    symptom_pair: tuple[str, str]
    bridge_node: str
    root_pair: tuple[str, str]


@dataclass(frozen=True, slots=True)
class MultiHopTask:
    """Public task visible to the partitioned release gate."""

    task_id: str
    generation: int
    step_in_gen: int
    global_step: int
    kind: str  # "routine" or "rare"
    symptom_pair: tuple[str, str]
    symptom: str


@dataclass(frozen=True, slots=True)
class GraphEvidenceClaim:
    """Append-only admitted evidence record with escaped claim namespace."""

    claim_id: str
    seq: int
    generation: int
    kind: str  # "routine", "rare_root", or "dep_edge"
    source_pair: tuple[str, str]
    target_pair: tuple[str, str] | None
    action: str
    succeeded: bool


@dataclass(frozen=True, slots=True)
class M2ArmResult:
    """Summary metrics for one M2 arm across a multi-generation run."""

    arm: str
    generations: int
    rare_later_total: int
    rare_later_successes: int
    stale_memory_hits: int
    total_discovery_retries: int
    ledger_size: int
    retrieval_budget: int
    replay_matched: bool
    final_state_sha256: str
    per_generation_rare_rate: tuple[float, ...]
    pre_shift_rare_rate: float | None
    shift_gen_rare_rate: float | None
    post_shift_rare_rate: float | None

    @property
    def rare_accuracy_later(self) -> float:
        return (
            self.rare_later_successes / self.rare_later_total
            if self.rare_later_total
            else 0.0
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "arm": self.arm,
            "generations": self.generations,
            "rare_later_total": self.rare_later_total,
            "rare_later_successes": self.rare_later_successes,
            "rare_accuracy_later": round(self.rare_accuracy_later, 4),
            "stale_memory_hits": self.stale_memory_hits,
            "total_discovery_retries": self.total_discovery_retries,
            "ledger_size": self.ledger_size,
            "retrieval_budget": self.retrieval_budget,
            "replay_matched": self.replay_matched,
            "final_state_sha256": self.final_state_sha256,
            "per_generation_rare_rate": [
                round(v, 4) for v in self.per_generation_rare_rate
            ],
        }
        if self.pre_shift_rare_rate is not None:
            payload["pre_shift_rare_rate"] = round(self.pre_shift_rare_rate, 4)
            payload["shift_gen_rare_rate"] = round(self.shift_gen_rare_rate or 0.0, 4)
            payload["post_shift_rare_rate"] = round(self.post_shift_rare_rate or 0.0, 4)
        return payload


def _escaped_claim_id(arm: str, seq: int) -> str:
    """Separate World/Living-Ops claim IDs from any opaque producer source_id."""

    return f"{CLAIM_NAMESPACE_PREFIX}{arm.lower()}:{seq}"


class EvidenceTopologyGraph:
    """Self-contained topology-aware retrieval adapter for Tier 1 Lab Mode.

    Reconstructs service dependency adjacency strictly from admitted
    ``dep_edge`` and ``rare_root`` evidence claims — never accesses sealed
    evaluator truth. Designed so a future Tier 2 ``Resonance-ContextGraph``
    v0.1.0 backend can implement the exact same ``retrieve(task, budget)``
    protocol without crossing the production ``observer-only`` boundary.
    """

    def __init__(self) -> None:
        self._claims: list[GraphEvidenceClaim] = []
        self._adj: dict[str, set[str]] = {}
        self._pair_to_targets: dict[tuple[str, str], list[GraphEvidenceClaim]] = {}

    def ingest(self, claim: GraphEvidenceClaim) -> None:
        if not claim.claim_id.startswith(CLAIM_NAMESPACE_PREFIX):
            raise ValueError(
                f"claim_id must use escaped namespace {CLAIM_NAMESPACE_PREFIX!r}"
            )
        self._claims.append(claim)
        if claim.kind == "dep_edge" and claim.target_pair is not None:
            for src in claim.source_pair:
                for dst in claim.target_pair:
                    if src != dst:
                        self._adj.setdefault(src, set()).add(dst)
                        self._adj.setdefault(dst, set()).add(src)
            self._pair_to_targets.setdefault(claim.source_pair, []).append(claim)

    def _reachable_within_hops(self, start_nodes: tuple[str, str], max_hops: int) -> set[str]:
        visited = set(start_nodes)
        queue: deque[tuple[str, int]] = deque((n, 0) for n in start_nodes)
        while queue:
            node, depth = queue.popleft()
            if depth >= max_hops:
                continue
            for nxt in self._adj.get(node, ()):
                if nxt not in visited:
                    visited.add(nxt)
                    queue.append((nxt, depth + 1))
        return visited

    def retrieve(
        self, task: MultiHopTask, budget: int
    ) -> list[GraphEvidenceClaim]:
        if not self._claims:
            return []

        # 1. Exact symptom_pair -> root_pair matches (newest first).
        exact_roots = [
            c
            for c in reversed(self._claims)
            if c.kind == "rare_root" and c.source_pair == task.symptom_pair
        ]
        # 2. Direct dep_edge claims anchored at symptom_pair -> pull linked rare_root.
        linked_target_pairs: list[tuple[str, str]] = []
        linked_edges: list[GraphEvidenceClaim] = []
        for edge in reversed(self._pair_to_targets.get(task.symptom_pair, [])):
            if edge.target_pair is not None and edge.target_pair not in linked_target_pairs:
                linked_target_pairs.append(edge.target_pair)
                linked_edges.append(edge)

        indirect_roots: list[GraphEvidenceClaim] = []
        for target_pair in linked_target_pairs:
            for claim in reversed(self._claims):
                if claim.kind == "rare_root" and claim.source_pair == target_pair:
                    indirect_roots.append(claim)
                    break

        # 3. Fallback 2-hop topology neighborhood if slots remain.
        selected: list[GraphEvidenceClaim] = []
        seen_ids: set[str] = set()
        for claim in (*exact_roots, *indirect_roots, *linked_edges):
            if claim.claim_id not in seen_ids:
                selected.append(claim)
                seen_ids.add(claim.claim_id)
            if len(selected) >= budget:
                return selected[:budget]

        reachable = self._reachable_within_hops(task.symptom_pair, max_hops=2)
        for claim in reversed(self._claims):
            if claim.claim_id in seen_ids or claim.kind != "rare_root":
                continue
            if reachable.intersection(claim.source_pair):
                selected.append(claim)
                seen_ids.add(claim.claim_id)
            if len(selected) >= budget:
                break
        return selected[:budget]


def _build_m2_world_spec(
    config: MultiHopConfig,
) -> tuple[
    list[MultiHopTask],
    dict[tuple[str, str], CascadePattern],
    dict[tuple[str, str], str],
    dict[tuple[str, str], str],
]:
    """Generate shared task stream and sealed root-cause coupling laws."""

    rng = random.Random(config.seed)
    # 5 disjoint 2-hop cascade patterns (symptom_pair shares ZERO services with
    # root_pair when enable_multi_hop=True so naive 1-hop neighbor matching misses).
    if config.enable_multi_hop:
        patterns = [
            CascadePattern("p0", ("edge", "gateway"), "router", ("auth", "storage")),
            CascadePattern("p1", ("edge", "billing"), "queue", ("storage", "ledger")),
            CascadePattern("p2", ("gateway", "router"), "auth", ("billing", "ledger")),
            CascadePattern("p3", ("router", "queue"), "storage", ("edge", "billing")),
            CascadePattern("p4", ("edge", "router"), "gateway", ("queue", "ledger")),
        ]
    else:
        # Negative control: exact-pair only (no multi-hop gap).
        patterns = [
            CascadePattern("p0", ("auth", "storage"), "auth", ("auth", "storage")),
            CascadePattern("p1", ("storage", "ledger"), "storage", ("storage", "ledger")),
            CascadePattern("p2", ("billing", "ledger"), "billing", ("billing", "ledger")),
            CascadePattern("p3", ("edge", "billing"), "edge", ("edge", "billing")),
            CascadePattern("p4", ("queue", "ledger"), "queue", ("queue", "ledger")),
        ]

    rng.shuffle(patterns)
    symptom_to_pattern = {p.symptom_pair: p for p in patterns}
    initial_truth: dict[tuple[str, str], str] = {}
    shifted_truth: dict[tuple[str, str], str] = {}
    for p in patterns:
        chosen = rng.choice(RARE_MITIGATIONS)
        initial_truth[p.symptom_pair] = chosen
        shifted_truth[p.symptom_pair] = rng.choice(
            [m for m in RARE_MITIGATIONS if m != chosen]
        )

    routine_pairs = [
        ("edge", "edge"),
        ("gateway", "gateway"),
        ("billing", "billing"),
        ("queue", "queue"),
    ]
    tasks: list[MultiHopTask] = []
    global_step = 0
    for gen in range(1, config.generations + 1):
        gen_kinds = ["rare"] * config.rare_per_gen + ["routine"] * config.routine_per_gen
        for step_in_gen, kind in enumerate(gen_kinds):
            if kind == "rare":
                p = patterns[(gen - 1 + step_in_gen) % len(patterns)]
                tasks.append(
                    MultiHopTask(
                        task_id=f"m2-g{gen}-s{step_in_gen}-rare",
                        generation=gen,
                        step_in_gen=step_in_gen,
                        global_step=global_step,
                        kind="rare",
                        symptom_pair=p.symptom_pair,
                        symptom=f"cascade:{p.symptom_pair[0]}+{p.symptom_pair[1]}",
                    )
                )
            else:
                pair = routine_pairs[(gen - 1 + step_in_gen) % len(routine_pairs)]
                tasks.append(
                    MultiHopTask(
                        task_id=f"m2-g{gen}-s{step_in_gen}-routine",
                        generation=gen,
                        step_in_gen=step_in_gen,
                        global_step=global_step,
                        kind="routine",
                        symptom_pair=pair,
                        symptom=f"routine:{pair[0]}+{pair[1]}",
                    )
                )
            global_step += 1

    return tasks, symptom_to_pattern, initial_truth, shifted_truth


def _evaluate_m2_action(
    task: MultiHopTask,
    action: str,
    *,
    config: MultiHopConfig,
    initial_truth: Mapping[tuple[str, str], str],
    shifted_truth: Mapping[tuple[str, str], str],
) -> bool:
    if task.kind == "routine":
        return action == ROUTINE_ACTION
    active = (
        shifted_truth
        if config.shift_generation is not None and task.generation >= config.shift_generation
        else initial_truth
    )
    return action == active[task.symptom_pair]


def _retrieve_m2_evidence(
    arm: str,
    ledger: list[GraphEvidenceClaim],
    topo_graph: EvidenceTopologyGraph,
    task: MultiHopTask,
    budget: int,
) -> list[GraphEvidenceClaim]:
    if not ledger:
        return []
    if arm == "RECENCY_ONLY":
        return ledger[-budget:]
    if arm == "FLAT_EXACT_INDEX":
        # Naive key-value lookup on symptom_pair first, then 1-hop shared-service
        # neighbors by recency — mirrors M1's INDEXED_INSTITUTION baseline.
        exact = [
            c
            for c in reversed(ledger)
            if c.kind == "rare_root" and c.source_pair == task.symptom_pair
        ]
        if len(exact) >= budget:
            return exact[:budget]
        target_set = set(task.symptom_pair)
        neighbors = [
            c
            for c in reversed(ledger)
            if c.kind == "rare_root"
            and c.source_pair != task.symptom_pair
            and target_set.intersection(c.source_pair)
        ]
        return (exact + neighbors)[:budget]
    if arm == "CONTEXTGRAPH_TOPOLOGY":
        return topo_graph.retrieve(task, budget)
    raise ValueError(f"unknown M2 arm {arm!r}")


def _propose_m2_action(
    task: MultiHopTask,
    retrieved: list[GraphEvidenceClaim],
) -> str:
    """Identical release-gate policy across all three arms.

    Sees ONLY ``task`` and ``retrieved`` (<= ``budget`` claims):
    - Follows any ``dep_edge`` whose ``source_pair == task.symptom_pair`` to
      discover linked ``root_pair`` candidates inside the same retrieved window.
    - Picks the highest-``seq`` succeeded ``rare_root`` claim matching either
      ``task.symptom_pair`` or a linked ``root_pair``.
    """

    if task.kind == "routine":
        return ROUTINE_ACTION

    valid_root_pairs: set[tuple[str, str]] = {task.symptom_pair}
    for claim in retrieved:
        if (
            claim.kind == "dep_edge"
            and claim.source_pair == task.symptom_pair
            and claim.target_pair is not None
        ):
            valid_root_pairs.add(claim.target_pair)

    matching = sorted(
        (
            c
            for c in retrieved
            if c.kind == "rare_root" and c.source_pair in valid_root_pairs
        ),
        key=lambda c: c.seq,
        reverse=True,
    )
    for claim in matching:
        if claim.succeeded:
            return claim.action
    return DEFAULT_RARE_FALLBACK


def run_m2_arm(
    arm: str,
    *,
    config: MultiHopConfig,
    tasks: list[MultiHopTask],
    symptom_to_pattern: Mapping[tuple[str, str], CascadePattern],
    initial_truth: Mapping[tuple[str, str], str],
    shifted_truth: Mapping[tuple[str, str], str],
) -> M2ArmResult:
    if arm not in M2_ARMS:
        raise ValueError(f"unknown M2 arm {arm!r}")

    machine = build_living_ops_machine()
    store = KernelStore(":memory:")
    branch_id = f"living-ops-m2-{arm.lower()}"
    kernel = WorldKernel.create(
        M2_ARENA_SCENARIO_ID,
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

    ledger: list[GraphEvidenceClaim] = []
    topo_graph = EvidenceTopologyGraph()
    current_gen = 1
    rare_later_total = 0
    rare_later_successes = 0
    stale_memory_hits = 0
    total_retries = 0
    gen_counts: dict[int, list[int]] = {g: [0, 0] for g in range(1, config.generations + 1)}
    pre_counts = [0, 0]
    shift_counts = [0, 0]
    post_counts = [0, 0]

    for task in tasks:
        if task.generation != current_gen:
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
                "service_pair": list(task.symptom_pair),
            },
            source="kernel",
        )

        retrieved = _retrieve_m2_evidence(
            arm, ledger, topo_graph, task, config.retrieval_budget
        )
        kernel.emit(
            "evidence_retrieved",
            {
                "task_id": task.task_id,
                "count": len(retrieved),
                "seqs": [c.seq for c in retrieved],
            },
            source="kernel",
        )

        action = _propose_m2_action(task, retrieved)
        kernel.emit(
            "release_decision",
            {"task_id": task.task_id, "action": action},
            source="external",
        )

        succeeded = _evaluate_m2_action(
            task,
            action,
            config=config,
            initial_truth=initial_truth,
            shifted_truth=shifted_truth,
        )
        retries = 0
        if task.kind == "rare":
            gen_counts[task.generation][1] += 1
            if succeeded:
                gen_counts[task.generation][0] += 1
            if task.generation >= 2:
                rare_later_total += 1
                if succeeded:
                    rare_later_successes += 1
            if config.shift_generation is not None:
                if task.generation < config.shift_generation:
                    pre_counts[1] += 1
                    pre_counts[0] += int(succeeded)
                elif task.generation == config.shift_generation:
                    shift_counts[1] += 1
                    shift_counts[0] += int(succeeded)
                else:
                    post_counts[1] += 1
                    post_counts[0] += int(succeeded)
                if (
                    task.generation >= config.shift_generation
                    and not succeeded
                    and action == initial_truth[task.symptom_pair]
                ):
                    stale_memory_hits += 1

            if not succeeded:
                retries = config.discovery_cost
                total_retries += retries
                pattern = symptom_to_pattern[task.symptom_pair]
                active = (
                    shifted_truth
                    if config.shift_generation is not None
                    and task.generation >= config.shift_generation
                    else initial_truth
                )
                discovered_action = active[task.symptom_pair]
                # Admit the discovered root mitigation AND (when multi-hop) the
                # bridging dep_edge claim into the append-only evidence ledger.
                if pattern.symptom_pair != pattern.root_pair:
                    edge_claim = GraphEvidenceClaim(
                        claim_id=_escaped_claim_id(arm, len(ledger)),
                        seq=len(ledger),
                        generation=task.generation,
                        kind="dep_edge",
                        source_pair=pattern.symptom_pair,
                        target_pair=pattern.root_pair,
                        action=f"bridge:{pattern.bridge_node}",
                        succeeded=True,
                    )
                    ledger.append(edge_claim)
                    topo_graph.ingest(edge_claim)

                root_claim = GraphEvidenceClaim(
                    claim_id=_escaped_claim_id(arm, len(ledger)),
                    seq=len(ledger),
                    generation=task.generation,
                    kind="rare_root",
                    source_pair=pattern.root_pair,
                    target_pair=None,
                    action=discovered_action,
                    succeeded=True,
                )
                ledger.append(root_claim)
                topo_graph.ingest(root_claim)
            else:
                pattern = symptom_to_pattern[task.symptom_pair]
                root_claim = GraphEvidenceClaim(
                    claim_id=_escaped_claim_id(arm, len(ledger)),
                    seq=len(ledger),
                    generation=task.generation,
                    kind="rare_root",
                    source_pair=pattern.root_pair,
                    target_pair=None,
                    action=action,
                    succeeded=True,
                )
                ledger.append(root_claim)
                topo_graph.ingest(root_claim)
        else:
            routine_claim = GraphEvidenceClaim(
                claim_id=_escaped_claim_id(arm, len(ledger)),
                seq=len(ledger),
                generation=task.generation,
                kind="routine",
                source_pair=task.symptom_pair,
                target_pair=None,
                action=ROUTINE_ACTION,
                succeeded=succeeded,
            )
            ledger.append(routine_claim)
            topo_graph.ingest(routine_claim)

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

    replayed = replay_branch(store, branch_id, machine)
    replay_ok = (
        replayed.final_public_state_sha256 == public_state_sha256(kernel.state)
        and replayed.all_checkpoints_matched
    )
    final_sha = public_state_sha256(kernel.state)
    store.close()

    return M2ArmResult(
        arm=arm,
        generations=config.generations,
        rare_later_total=rare_later_total,
        rare_later_successes=rare_later_successes,
        stale_memory_hits=stale_memory_hits,
        total_discovery_retries=total_retries,
        ledger_size=len(ledger),
        retrieval_budget=config.retrieval_budget,
        replay_matched=replay_ok,
        final_state_sha256=final_sha,
        per_generation_rare_rate=tuple(
            gen_counts[g][0] / gen_counts[g][1] if gen_counts[g][1] else 0.0
            for g in range(1, config.generations + 1)
        ),
        pre_shift_rare_rate=(
            pre_counts[0] / pre_counts[1]
            if config.shift_generation is not None and pre_counts[1]
            else None
        ),
        shift_gen_rare_rate=(
            shift_counts[0] / shift_counts[1]
            if config.shift_generation is not None and shift_counts[1]
            else None
        ),
        post_shift_rare_rate=(
            post_counts[0] / post_counts[1]
            if config.shift_generation is not None and post_counts[1]
            else None
        ),
    )


def run_m2_comparison(config: MultiHopConfig | None = None) -> dict[str, Any]:
    """Run all three M2 arms under identical streams and sealed truth."""

    cfg = config or MultiHopConfig()
    tasks, symptom_to_pattern, initial_truth, shifted_truth = _build_m2_world_spec(cfg)
    results = {
        arm: run_m2_arm(
            arm,
            config=cfg,
            tasks=tasks,
            symptom_to_pattern=symptom_to_pattern,
            initial_truth=initial_truth,
            shifted_truth=shifted_truth,
        )
        for arm in M2_ARMS
    }
    rec = results["RECENCY_ONLY"].rare_accuracy_later
    flat = results["FLAT_EXACT_INDEX"].rare_accuracy_later
    cg = results["CONTEXTGRAPH_TOPOLOGY"].rare_accuracy_later
    return {
        "arena": M2_ARENA_SCENARIO_ID,
        "mode": "tier1-lab-mode-offline-m2",
        "enable_multi_hop": cfg.enable_multi_hop,
        "shift_generation": cfg.shift_generation,
        "retrieval_budget": cfg.retrieval_budget,
        "seed": cfg.seed,
        "all_replays_matched": all(r.replay_matched for r in results.values()),
        "arms": {arm: res.to_dict() for arm, res in results.items()},
        "contextgraph_minus_recency_later": round(cg - rec, 4),
        "contextgraph_minus_flat_later": round(cg - flat, 4),
    }


def _main() -> int:
    print(json.dumps(run_m2_comparison(), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
