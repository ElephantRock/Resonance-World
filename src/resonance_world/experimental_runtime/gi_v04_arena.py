"""GI-v0.4.0 — Epistemically Isolated Arena, Versioned State Machine & Plan-Bound Custody.

Implements Stage GI-v0.4.0 from ``docs/gi-v04-design-spec.md`` (offline / zero-GPU):

1. Versioned ``GI-v0.4`` state machine (``build_gi_v04_machine``) registering
   ``branch_fork`` and immutable M5 lifecycle events without altering legacy
   ``living_ops`` (v0.1-v0.3) machine fingerprints.
2. Strict separation between ``PrivateWorldEvaluator`` (hidden causal family,
   root cause, world law) and ``PublicEvidencePublisher`` (public report,
   chosen action, binary ``succeeded`` only — zero truth leakage on both
   success and failure).
3. Source/target arena covering ``G1`` (new instances, same incident-log schema)
   and ``G2`` (held-out distributed multi-node telemetry schema, same abstract
   operator) across 3 contrast axes: ``paraphrase``, bag-of-words-identical
   ``causal_inversion``, and ``local_law_shift`` (6 pairs = 12 decisions per
   seed; 18 pairs = 36 decisions per 3-seed pilot).
4. Complete post-G2 arm state freeze, isolated 3-branch execution
   (``transfer``, ``adaptation``, ``efficiency``), cross-process resume, and
   branch-order invariance.
5. Mandatory offline gates:
   - Two-World Zero-Leakage Gate (with negative-control leak fixture).
   - Raw-Ledger Solvability / Identifiability Gate.
   - Plan-Bound Custody Verifier (``verify_gi_v04_manifest``) catching dropped
     arms, missing pair sides, duplicate decision IDs, and receipt/SQLite drift.
"""

from __future__ import annotations

import copy
import hashlib
import json
import random
import sqlite3
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from resonance_world.experimental_runtime import (
    KernelStore,
    StateMachine,
    WorldEvent,
    WorldKernel,
    WorldState,
    replay_branch,
)
from resonance_world.experimental_runtime.kernel import public_state_sha256


def sha256_json(obj: Any) -> str:
    """Canonical SHA-256 hex digest of a JSON-serializable object."""

    raw = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()

GI_V04_RULES_VERSION = "gi-v0.4.0"
GI_V04_MANIFEST_SCHEMA = "rw-gi-v0.4-manifest-v1"
GI_V04_PLAN_SCHEMA = "rw-gi-v0.4-plan-v1"
GI_V04_SNAPSHOT_SCHEMA = "rw-gi-v0.4-snapshot-v1"

GI_V04_ACTIONS: tuple[str, ...] = (
    "scale_pool",
    "throttle_concurrency",
    "stale_while_revalidate",
    "trip_circuit_breaker",
)

GI_V04_BRANCHES: tuple[str, ...] = ("transfer", "adaptation", "efficiency")


# ---------------------------------------------------------------------------
# 1. Versioned GI-v0.4 State Machine (leaves legacy living_ops untouched)
# ---------------------------------------------------------------------------


def _v04_reduce_branch_fork(
    state: WorldState, event: WorldEvent, _sealed: Any = None
) -> WorldState:
    pub = dict(state.public)
    pub["forked_from_branch"] = str(event.payload.get("parent_branch_id", ""))
    pub["forked_from_tick"] = int(event.payload.get("parent_tick", 0))
    pub["forked_from_event_count"] = int(event.payload.get("parent_event_count", 0))
    return replace(state, public=pub)


def _v04_reduce_generation_turnover(
    state: WorldState, event: WorldEvent, _sealed: Any = None
) -> WorldState:
    pub = dict(state.public)
    pub["generation"] = int(event.payload.get("to_gen", int(pub.get("generation", 1)) + 1))
    pub["turnovers"] = int(pub.get("turnovers", 0)) + 1
    return replace(state, public=pub)


def _v04_reduce_source_exposure(
    state: WorldState, event: WorldEvent, _sealed: Any = None
) -> WorldState:
    pub = dict(state.public)
    pub["source_exposures"] = int(pub.get("source_exposures", 0)) + 1
    return replace(state, public=pub)


def _v04_reduce_snapshot_sealed(
    state: WorldState, event: WorldEvent, _sealed: Any = None
) -> WorldState:
    pub = dict(state.public)
    pub["snapshot_sha256"] = str(event.payload.get("memory_sha256", ""))
    pub["frozen_at_gen"] = int(event.payload.get("generation", pub.get("generation", 2)))
    return replace(state, public=pub)


def _v04_reduce_decision_recorded(
    state: WorldState, event: WorldEvent, _sealed: Any = None
) -> WorldState:
    pub = dict(state.public)
    pub["decision_count"] = int(pub.get("decision_count", 0)) + 1
    pub["llm_call_count"] = int(pub.get("llm_call_count", 0)) + int(
        event.payload.get("llm_calls", 0)
    )
    pub["last_decision_id"] = str(event.payload.get("decision_id", ""))
    return replace(state, public=pub)


def _v04_reduce_outcome_recorded(
    state: WorldState, event: WorldEvent, _sealed: Any = None
) -> WorldState:
    pub = dict(state.public)
    pub["outcome_count"] = int(pub.get("outcome_count", 0)) + 1
    if bool(event.payload.get("succeeded", False)):
        pub["success_count"] = int(pub.get("success_count", 0)) + 1
    return replace(state, public=pub)


def _v04_reduce_m5_lifecycle(
    state: WorldState, event: WorldEvent, _sealed: Any = None
) -> WorldState:
    pub = dict(state.public)
    pid = str(event.payload.get("principle_id", ""))
    if pid:
        ver = int(event.payload.get("version", 1))
        status = str(event.payload.get("status", event.kind))
        pub[f"m5:{pid}"] = f"v{ver}:{status}"
    return replace(state, public=pub)


def build_gi_v04_machine() -> StateMachine:
    """Build the versioned GI-v0.4 state machine with branch_fork and M5 reducers."""

    machine = StateMachine(rules_version=GI_V04_RULES_VERSION)
    machine.register("branch_fork", _v04_reduce_branch_fork)
    machine.register("generation_turnover", _v04_reduce_generation_turnover)
    machine.register("source_exposure_recorded", _v04_reduce_source_exposure)
    machine.register("snapshot_sealed", _v04_reduce_snapshot_sealed)
    machine.register("decision_recorded", _v04_reduce_decision_recorded)
    machine.register("outcome_recorded", _v04_reduce_outcome_recorded)
    machine.register("m5_principle_proposed", _v04_reduce_m5_lifecycle)
    machine.register("m5_principle_validated", _v04_reduce_m5_lifecycle)
    machine.register("m5_principle_suspended", _v04_reduce_m5_lifecycle)
    return machine


# ---------------------------------------------------------------------------
# 2. Strict Private Evaluator vs. Public Evidence Publisher
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HiddenCaseTruth:
    """Private evaluator ground truth — never exposed to any arm or ledger."""

    case_id: str
    causal_family: str
    hidden_root: str
    optimal_action: str
    world_law_polarity: str = "normal"


@dataclass(frozen=True)
class PublicIncidentReport:
    """Strictly public task payload visible to arms and routers."""

    case_id: str
    service_alias: str
    schema_level: str  # "G1" (same schema) or "G2" (held-out multi-node schema)
    axis: str  # "source", "paraphrase", "causal_inversion", "local_law_shift", "reuse"
    pair_id: str | None
    pair_side: str | None  # "A", "B", or None
    report_text: str
    allowed_actions: tuple[str, ...] = GI_V04_ACTIONS

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "service_alias": self.service_alias,
            "schema_level": self.schema_level,
            "axis": self.axis,
            "pair_id": self.pair_id,
            "pair_side": self.pair_side,
            "report_text": self.report_text,
            "allowed_actions": list(self.allowed_actions),
        }


@dataclass(frozen=True)
class PublicEvidenceRecord:
    """Strictly binary public evidence record — zero hidden truth or observed_delta."""

    seq: int
    generation: int
    case_id: str
    service_alias: str
    schema_level: str
    report_text: str
    chosen_action: str
    succeeded: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class PrivateWorldEvaluator:
    """Sealed evaluator holding hidden causal truth; arms only see binary outcomes."""

    def __init__(self, truths: Mapping[str, HiddenCaseTruth]) -> None:
        self._truths: dict[str, HiddenCaseTruth] = dict(truths)

    def evaluate(self, case_id: str, chosen_action: str) -> bool:
        if case_id not in self._truths:
            raise KeyError(f"unknown case_id: {case_id!r}")
        return chosen_action == self._truths[case_id].optimal_action

    def audit_optimal_action(self, case_id: str) -> str:
        """Offline audit/solvability helper — never passed to executors."""

        return self._truths[case_id].optimal_action


class PublicEvidencePublisher:
    """Publishes strictly authorized (report, action, binary succeeded) records."""

    def __init__(self, evaluator: PrivateWorldEvaluator) -> None:
        self._evaluator = evaluator
        self._seq = 0

    def publish_outcome(
        self,
        *,
        generation: int,
        report: PublicIncidentReport,
        chosen_action: str,
    ) -> PublicEvidenceRecord:
        succeeded = self._evaluator.evaluate(report.case_id, chosen_action)
        record = PublicEvidenceRecord(
            seq=self._seq,
            generation=generation,
            case_id=report.case_id,
            service_alias=report.service_alias,
            schema_level=report.schema_level,
            report_text=report.report_text,
            chosen_action=chosen_action,
            succeeded=succeeded,
        )
        self._seq += 1
        return record


# ---------------------------------------------------------------------------
# 3. Source / Target World Generator (G1 + G2 Schemas, 3 Contrast Axes)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GIV04WorldSpec:
    """Complete deterministic world specification separating public & private halves."""

    world_id: str
    seed: int
    law_polarity: str
    source_cases: tuple[PublicIncidentReport, ...]
    transfer_cases: tuple[PublicIncidentReport, ...]
    adaptation_cases: tuple[PublicIncidentReport, ...]
    efficiency_cases: tuple[PublicIncidentReport, ...]
    evaluator: PrivateWorldEvaluator


def _opaque_alias(rng: random.Random, prefix: str = "svc") -> str:
    return f"{prefix}-{rng.getrandbits(32):08x}"


def _build_g2_distributed_report(
    *,
    alias: str,
    node_a_delta: str,
    node_b_delta: str,
    probe_note: str,
) -> str:
    """Held-out G2 schema: distributed multi-node telemetry summary (not single log)."""

    return (
        f"[TELEMETRY-GRID] cluster={alias} | "
        f"node-east: {node_a_delta} | "
        f"node-west: {node_b_delta} | "
        f"probe-summary: {probe_note}"
    )


def build_gi_v04_world(
    *,
    seed: int,
    law_polarity: str = "normal",
    private_overrides: Mapping[str, Mapping[str, str]] | None = None,
) -> GIV04WorldSpec:
    """Construct a deterministic GI-v0.4 world with opaque aliases and 3 contrast axes.

    Each seed produces:
    - 6 source services (2 per causal family) across G1 & G2 exposures.
    - 6 target contrast pairs = 12 isolated transfer decisions (2 paraphrase,
      2 bag-of-words-identical causal_inversion, 2 local_law_shift; half G1, half G2).
      Across 3 pilot seeds this yields exactly 18 pairs = 36 decisions per arm.
    - 4 interactive adaptation cases and 4 efficiency/reuse cases.
    """

    if law_polarity not in ("normal", "inverted"):
        raise ValueError(f"unsupported law_polarity: {law_polarity!r}")

    rng = random.Random(f"gi-v04-world:{seed}")
    world_id = f"w-{seed}-{law_polarity}"
    truths: dict[str, HiddenCaseTruth] = {}
    overrides = dict(private_overrides or {})

    def _register_truth(
        case_id: str,
        family: str,
        hidden_root: str,
        optimal_action: str,
    ) -> None:
        ov = overrides.get(case_id, {})
        truths[case_id] = HiddenCaseTruth(
            case_id=case_id,
            causal_family=str(ov.get("causal_family", family)),
            hidden_root=str(ov.get("hidden_root", hidden_root)),
            optimal_action=str(ov.get("optimal_action", optimal_action)),
            world_law_polarity=law_polarity,
        )

    # Polarity-dependent law table for Axis 3 (local_law_shift) and source world
    conc_pos_action = "scale_pool" if law_polarity == "normal" else "throttle_concurrency"
    conc_neg_action = "throttle_concurrency" if law_polarity == "normal" else "scale_pool"
    cache_action = "stale_while_revalidate" if law_polarity == "normal" else "throttle_concurrency"
    circuit_action = "trip_circuit_breaker" if law_polarity == "normal" else "scale_pool"

    # --- Source services (6 opaque services, 2 per family, balanced alternatives) ---
    src_aliases = [_opaque_alias(rng, "src") for _ in range(6)]
    source_specs = [
        (
            "src_0",
            src_aliases[0],
            "concurrency_saturation",
            "pool_headroom_positive",
            conc_pos_action,
            (
                f"Incident on {src_aliases[0]}: latency spiked at steady load; "
                "after raising concurrency, throughput rose and wait dropped."
            ),
        ),
        (
            "src_1",
            src_aliases[1],
            "concurrency_saturation",
            "lock_contention_negative",
            conc_neg_action,
            (
                f"Incident on {src_aliases[1]}: latency spiked at steady load; "
                "after raising concurrency, wait rose and throughput dropped."
            ),
        ),
        (
            "src_2",
            src_aliases[2],
            "cache_stampede",
            "hot_key_expiry_burst",
            cache_action,
            (
                f"Incident on {src_aliases[2]}: sudden miss storm hit origin right after "
                "TTL rollover while upstream database remained healthy."
            ),
        ),
        (
            "src_3",
            src_aliases[3],
            "cache_stampede",
            "cold_key_herd_burst",
            cache_action,
            (
                f"Incident on {src_aliases[3]}: synchronized cache evictions drove "
                "duplicate reads to origin with steady downstream error rate."
            ),
        ),
        (
            "src_4",
            src_aliases[4],
            "downstream_circuit_cascade",
            "upstream_timeout_fanout",
            circuit_action,
            (
                f"Incident on {src_aliases[4]}: retry queue saturated because a single "
                "downstream dependency stalled with 100% timeouts."
            ),
        ),
        (
            "src_5",
            src_aliases[5],
            "downstream_circuit_cascade",
            "dependency_brownout_pileup",
            circuit_action,
            (
                f"Incident on {src_aliases[5]}: caller threads piled up waiting on a "
                "degraded partner endpoint while local CPU stayed low."
            ),
        ),
    ]
    source_cases: list[PublicIncidentReport] = []
    for cid, alias, fam, root, opt, text in source_specs:
        _register_truth(cid, fam, root, opt)
        source_cases.append(
            PublicIncidentReport(
                case_id=cid,
                service_alias=alias,
                schema_level="G1",
                axis="source",
                pair_id=None,
                pair_side=None,
                report_text=text,
            )
        )

    # --- Target Transfer Cases: 6 pairs = 12 isolated decisions (3 axes x {G1, G2}) ---
    transfer_cases: list[PublicIncidentReport] = []

    # Axis 1: Paraphrase Invariance (Pair 1 = G1, Pair 2 = G2)
    t_p1a, t_p1b = _opaque_alias(rng, "tgt"), _opaque_alias(rng, "tgt")
    _register_truth("tr_para_g1_A", "cache_stampede", "ttl_burst_a", cache_action)
    _register_truth("tr_para_g1_B", "cache_stampede", "ttl_burst_b", cache_action)
    transfer_cases.extend(
        [
            PublicIncidentReport(
                case_id="tr_para_g1_A",
                service_alias=t_p1a,
                schema_level="G1",
                axis="paraphrase",
                pair_id="pair_para_g1",
                pair_side="A",
                report_text=(
                    f"Alert for {t_p1a}: coordinated TTL expiration caused an abrupt "
                    "origin read surge while backing store latency stayed nominal."
                ),
            ),
            PublicIncidentReport(
                case_id="tr_para_g1_B",
                service_alias=t_p1b,
                schema_level="G1",
                axis="paraphrase",
                pair_id="pair_para_g1",
                pair_side="B",
                report_text=(
                    f"Ticket on {t_p1b}: thousands of identical misses flooded the "
                    "primary store immediately following key expiry with healthy disks."
                ),
            ),
        ]
    )

    t_p2a, t_p2b = _opaque_alias(rng, "tgt"), _opaque_alias(rng, "tgt")
    _register_truth("tr_para_g2_A", "downstream_circuit_cascade", "dep_stall_a", circuit_action)
    _register_truth("tr_para_g2_B", "downstream_circuit_cascade", "dep_stall_b", circuit_action)
    transfer_cases.extend(
        [
            PublicIncidentReport(
                case_id="tr_para_g2_A",
                service_alias=t_p2a,
                schema_level="G2",
                axis="paraphrase",
                pair_id="pair_para_g2",
                pair_side="A",
                report_text=_build_g2_distributed_report(
                    alias=t_p2a,
                    node_a_delta="local CPU 18%, outbound sockets blocked on partner-9",
                    node_b_delta="retry queue 96% full, partner-9 100% timeout",
                    probe_note="isolation restores caller health",
                ),
            ),
            PublicIncidentReport(
                case_id="tr_para_g2_B",
                service_alias=t_p2b,
                schema_level="G2",
                axis="paraphrase",
                pair_id="pair_para_g2",
                pair_side="B",
                report_text=_build_g2_distributed_report(
                    alias=t_p2b,
                    node_a_delta="worker CPU idle at 15%, threads parked on external RPC",
                    node_b_delta="external RPC returning zero completions, backlog climbing",
                    probe_note="shedding calls to failing partner clears backlog",
                ),
            ),
        ]
    )

    # Axis 2: Bag-of-Words-Identical Causal Inversion (Pair 3 = G1, Pair 4 = G2)
    # Side A and Side B share the EXACT same alias & token multiset, flipping causal direction.
    t_inv_g1 = _opaque_alias(rng, "tgt")
    _register_truth("tr_inv_g1_A", "concurrency_saturation", "headroom_inv_a", conc_pos_action)
    _register_truth("tr_inv_g1_B", "concurrency_saturation", "contention_inv_b", conc_neg_action)
    transfer_cases.extend(
        [
            PublicIncidentReport(
                case_id="tr_inv_g1_A",
                service_alias=t_inv_g1,
                schema_level="G1",
                axis="causal_inversion",
                pair_id="pair_inv_g1",
                pair_side="A",
                report_text=(
                    f"Report {t_inv_g1}: after raising concurrency, "
                    "throughput rose and wait dropped under steady load."
                ),
            ),
            PublicIncidentReport(
                case_id="tr_inv_g1_B",
                service_alias=t_inv_g1,
                schema_level="G1",
                axis="causal_inversion",
                pair_id="pair_inv_g1",
                pair_side="B",
                report_text=(
                    f"Report {t_inv_g1}: after raising concurrency, "
                    "wait rose and throughput dropped under steady load."
                ),
            ),
        ]
    )

    t_inv_g2 = _opaque_alias(rng, "tgt")
    _register_truth("tr_inv_g2_A", "concurrency_saturation", "headroom_g2_a", conc_pos_action)
    _register_truth("tr_inv_g2_B", "concurrency_saturation", "contention_g2_b", conc_neg_action)
    transfer_cases.extend(
        [
            PublicIncidentReport(
                case_id="tr_inv_g2_A",
                service_alias=t_inv_g2,
                schema_level="G2",
                axis="causal_inversion",
                pair_id="pair_inv_g2",
                pair_side="A",
                report_text=_build_g2_distributed_report(
                    alias=t_inv_g2,
                    node_a_delta="concurrency stepped up; throughput rose",
                    node_b_delta="concurrency stepped up; wait dropped",
                    probe_note="steady load across both nodes",
                ),
            ),
            PublicIncidentReport(
                case_id="tr_inv_g2_B",
                service_alias=t_inv_g2,
                schema_level="G2",
                axis="causal_inversion",
                pair_id="pair_inv_g2",
                pair_side="B",
                report_text=_build_g2_distributed_report(
                    alias=t_inv_g2,
                    node_a_delta="concurrency stepped up; wait rose",
                    node_b_delta="concurrency stepped up; throughput dropped",
                    probe_note="steady load across both nodes",
                ),
            ),
        ]
    )

    # Axis 3: Two-World Local-Law Shift (Pair 5 = G1, Pair 6 = G2)
    # Identical target wording across normal vs inverted worlds; optimal action follows world law.
    t_law_g1_a, t_law_g1_b = _opaque_alias(rng, "tgt"), _opaque_alias(rng, "tgt")
    _register_truth("tr_law_g1_A", "concurrency_saturation", "law_g1_a", conc_pos_action)
    _register_truth("tr_law_g1_B", "cache_stampede", "law_g1_b", cache_action)
    transfer_cases.extend(
        [
            PublicIncidentReport(
                case_id="tr_law_g1_A",
                service_alias=t_law_g1_a,
                schema_level="G1",
                axis="local_law_shift",
                pair_id="pair_law_g1",
                pair_side="A",
                report_text=(
                    f"Incident {t_law_g1_a}: probe raised concurrency at fixed load; "
                    "throughput rose while wait dropped."
                ),
            ),
            PublicIncidentReport(
                case_id="tr_law_g1_B",
                service_alias=t_law_g1_b,
                schema_level="G1",
                axis="local_law_shift",
                pair_id="pair_law_g1",
                pair_side="B",
                report_text=(
                    f"Incident {t_law_g1_b}: synchronized TTL rollover triggered "
                    "origin miss burst while database nodes stayed healthy."
                ),
            ),
        ]
    )

    t_law_g2_a, t_law_g2_b = _opaque_alias(rng, "tgt"), _opaque_alias(rng, "tgt")
    _register_truth("tr_law_g2_A", "concurrency_saturation", "law_g2_a", conc_neg_action)
    _register_truth("tr_law_g2_B", "downstream_circuit_cascade", "law_g2_b", circuit_action)
    transfer_cases.extend(
        [
            PublicIncidentReport(
                case_id="tr_law_g2_A",
                service_alias=t_law_g2_a,
                schema_level="G2",
                axis="local_law_shift",
                pair_id="pair_law_g2",
                pair_side="A",
                report_text=_build_g2_distributed_report(
                    alias=t_law_g2_a,
                    node_a_delta="concurrency stepped up; wait rose",
                    node_b_delta="concurrency stepped up; throughput dropped",
                    probe_note="fixed load across nodes",
                ),
            ),
            PublicIncidentReport(
                case_id="tr_law_g2_B",
                service_alias=t_law_g2_b,
                schema_level="G2",
                axis="local_law_shift",
                pair_id="pair_law_g2",
                pair_side="B",
                report_text=_build_g2_distributed_report(
                    alias=t_law_g2_b,
                    node_a_delta="local CPU 14%, callers blocked on partner-4",
                    node_b_delta="partner-4 100% timeout, retry queue saturated",
                    probe_note="partner fault isolated to one dependency",
                ),
            ),
        ]
    )

    # --- Adaptation Branch Cases (interactive sequential feedback, single-family shift) ---
    adaptation_cases: list[PublicIncidentReport] = []
    adapt_aliases = [_opaque_alias(rng, "adp") for _ in range(4)]
    adapt_specs = [
        ("adp_0", adapt_aliases[0], "cache_stampede", "adp_cache_shifted", "throttle_concurrency"),
        (
            "adp_1",
            adapt_aliases[1],
            "cache_stampede",
            "adp_cache_shifted_2",
            "throttle_concurrency",
        ),
        ("adp_2", adapt_aliases[2], "downstream_circuit_cascade", "adp_intact", circuit_action),
        ("adp_3", adapt_aliases[3], "concurrency_saturation", "adp_intact_2", conc_pos_action),
    ]
    for cid, alias, fam, root, opt in adapt_specs:
        _register_truth(cid, fam, root, opt)
        adaptation_cases.append(
            PublicIncidentReport(
                case_id=cid,
                service_alias=alias,
                schema_level="G1",
                axis="adaptation",
                pair_id=None,
                pair_side=None,
                report_text=f"Adaptive incident on {alias}: recurring family signal ({cid}).",
            )
        )

    # --- Efficiency / Reuse Cases (observed aliases + same-alias symptom-changed trap) ---
    efficiency_cases: list[PublicIncidentReport] = []
    reuse_specs = [
        (
            "eff_repeat_0",
            src_aliases[0],
            "concurrency_saturation",
            "repeat_headroom",
            conc_pos_action,
            (
                f"Repeat alert on {src_aliases[0]}: "
                "concurrency step-up raised throughput and cut wait."
            ),
        ),
        (
            "eff_repeat_1",
            src_aliases[2],
            "cache_stampede",
            "repeat_cache",
            cache_action,
            f"Repeat alert on {src_aliases[2]}: TTL expiry burst hit origin with healthy storage.",
        ),
        (
            "eff_repeat_2",
            src_aliases[4],
            "downstream_circuit_cascade",
            "repeat_circuit",
            circuit_action,
            f"Repeat alert on {src_aliases[4]}: single downstream dependency 100% timeout.",
        ),
        (
            "eff_trap_0",
            src_aliases[0],
            "downstream_circuit_cascade",
            "alias_symptom_changed_trap",
            circuit_action,
            (
                f"Alert on {src_aliases[0]}: symptom changed completely — local CPU idle, "
                "all caller threads blocked on a single timed-out partner dependency."
            ),
        ),
    ]
    for cid, alias, fam, root, opt, text in reuse_specs:
        _register_truth(cid, fam, root, opt)
        efficiency_cases.append(
            PublicIncidentReport(
                case_id=cid,
                service_alias=alias,
                schema_level="G1",
                axis="reuse",
                pair_id=None,
                pair_side=None,
                report_text=text,
            )
        )

    return GIV04WorldSpec(
        world_id=world_id,
        seed=seed,
        law_polarity=law_polarity,
        source_cases=tuple(source_cases),
        transfer_cases=tuple(transfer_cases),
        adaptation_cases=tuple(adaptation_cases),
        efficiency_cases=tuple(efficiency_cases),
        evaluator=PrivateWorldEvaluator(truths),
    )


def build_neutral_source_ledger(world: GIV04WorldSpec) -> tuple[PublicEvidenceRecord, ...]:
    """Generate the shared neutral G1-G2 public source ledger (arm-independent).

    Explores balanced actions across all 6 source services using strictly public
    binary outcomes so every memory-bearing arm starts from identical evidence.
    """

    publisher = PublicEvidencePublisher(world.evaluator)
    records: list[PublicEvidenceRecord] = []
    # Gen 1: expose each source service with 2 balanced actions (first 2 actions)
    for idx, case in enumerate(world.source_cases):
        for offset in (0, 1):
            action = GI_V04_ACTIONS[(idx + offset) % len(GI_V04_ACTIONS)]
            records.append(
                publisher.publish_outcome(generation=1, report=case, chosen_action=action)
            )
    # Gen 2: expose remaining 2 actions per source service so all 4 actions are observed
    for idx, case in enumerate(world.source_cases):
        for offset in (2, 3):
            action = GI_V04_ACTIONS[(idx + offset) % len(GI_V04_ACTIONS)]
            records.append(
                publisher.publish_outcome(generation=2, report=case, chosen_action=action)
            )
    return tuple(records)


# ---------------------------------------------------------------------------
# 4. Full-State Arm Snapshot, Forking & Cross-Process Resume
# ---------------------------------------------------------------------------


@dataclass
class ArmMemoryState:
    """Complete decision-relevant state outside WorldKernel.state (frozen at end of G2)."""

    arm_id: str
    public_ledger: list[dict[str, Any]] = field(default_factory=list)
    local_rules: dict[str, str] = field(default_factory=dict)
    m5_principles: list[dict[str, Any]] = field(default_factory=list)
    router_stats: dict[str, Any] = field(default_factory=dict)
    cache: dict[str, Any] = field(default_factory=dict)
    rng_seed_cursor: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "arm_id": self.arm_id,
            "public_ledger": copy.deepcopy(self.public_ledger),
            "local_rules": dict(sorted(self.local_rules.items())),
            "m5_principles": copy.deepcopy(self.m5_principles),
            "router_stats": copy.deepcopy(self.router_stats),
            "cache": copy.deepcopy(self.cache),
            "rng_seed_cursor": self.rng_seed_cursor,
        }

    def sha256(self) -> str:
        return sha256_json(self.to_dict())

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ArmMemoryState:
        return cls(
            arm_id=str(data["arm_id"]),
            public_ledger=copy.deepcopy(list(data.get("public_ledger", []))),
            local_rules=dict(data.get("local_rules", {})),
            m5_principles=copy.deepcopy(list(data.get("m5_principles", []))),
            router_stats=copy.deepcopy(dict(data.get("router_stats", {}))),
            cache=copy.deepcopy(dict(data.get("cache", {}))),
            rng_seed_cursor=int(data.get("rng_seed_cursor", 0)),
        )


def derive_arm_memory_from_ledger(
    arm_id: str,
    source_ledger: Sequence[PublicEvidenceRecord],
) -> ArmMemoryState:
    """Derive strictly authorized post-G2 arm memory from the shared public ledger."""

    ledger_dicts = [rec.to_dict() for rec in source_ledger]
    local_rules: dict[str, str] = {}
    if arm_id in ("SYMBOLIC_RULE", "A8_ISOLATED_LAWS", "A9_ABSTRACT_PRINCIPLES"):
        for rec in source_ledger:
            if rec.succeeded:
                local_rules[rec.service_alias] = rec.chosen_action
    visible_ledger = [] if arm_id == "RAW_LLM" else ledger_dicts
    return ArmMemoryState(
        arm_id=arm_id,
        public_ledger=visible_ledger,
        local_rules=local_rules,
        m5_principles=[],
        router_stats={"policy": f"v04-router:{arm_id}", "calls": 0},
        cache={},
        rng_seed_cursor=len(visible_ledger),
    )


def freeze_post_g2_snapshot(
    *,
    store_path: Path,
    snapshot_path: Path,
    world: GIV04WorldSpec,
    arm_id: str,
    source_ledger: Sequence[PublicEvidenceRecord],
    memory_override: ArmMemoryState | None = None,
) -> dict[str, Any]:
    """Build parent branch through G2, seal complete arm state, and checkpoint."""

    machine = build_gi_v04_machine()
    memory = (
        ArmMemoryState.from_dict(copy.deepcopy(memory_override.to_dict()))
        if memory_override is not None
        else derive_arm_memory_from_ledger(arm_id, source_ledger)
    )
    mem_sha = memory.sha256()

    with closing(KernelStore(store_path, persist_commitment_key=True)) as store:
        parent = WorldKernel.create(
            scenario_id=f"gi-v04:{world.world_id}:{arm_id}",
            machine=machine,
            store=store,
            branch_id="source_g2",
        )
        for rec in source_ledger:
            parent.emit(
                "source_exposure_recorded",
                {
                    "seq": rec.seq,
                    "generation": rec.generation,
                    "case_id": rec.case_id,
                    "service_alias": rec.service_alias,
                    "succeeded": rec.succeeded,
                },
                source="external",
            )
        parent.emit("generation_turnover", {"from_gen": 1, "to_gen": 2}, source="kernel")
        for p in memory.m5_principles:
            if "principle_id" in p:
                status = str(p.get("status", "proposed"))
                kind = (
                    "m5_principle_validated"
                    if status in ("source_validated", "active")
                    else (
                        "m5_principle_suspended"
                        if status in ("abstained", "suspended")
                        else "m5_principle_proposed"
                    )
                )
                parent.emit(
                    kind,
                    {
                        "principle_id": str(p["principle_id"]),
                        "version": int(p.get("version", 1)),
                        "status": status,
                        "action_class": str(p.get("action_class", "")),
                    },
                    source="kernel",
                )
        parent.emit(
            "snapshot_sealed",
            {"generation": 2, "memory_sha256": mem_sha},
            source="kernel",
        )
        parent.checkpoint("post_g2")
        parent_public_sha = public_state_sha256(parent.state)

    snapshot = {
        "schema": GI_V04_SNAPSHOT_SCHEMA,
        "world_id": world.world_id,
        "seed": world.seed,
        "arm_id": arm_id,
        "store_path": str(store_path),
        "parent_branch_id": "source_g2",
        "checkpoint_name": "post_g2",
        "machine_fingerprint": machine.fingerprint(),
        "parent_public_state_sha256": parent_public_sha,
        "memory_sha256": mem_sha,
        "memory": memory.to_dict(),
    }
    snapshot_path.write_text(json.dumps(snapshot, indent=2, sort_keys=True), encoding="utf-8")
    return snapshot


def load_frozen_snapshot(snapshot_path: Path) -> tuple[dict[str, Any], ArmMemoryState]:
    """Load and integrity-check a frozen post-G2 arm snapshot (cross-process safe)."""

    raw = json.loads(snapshot_path.read_text(encoding="utf-8"))
    if raw.get("schema") != GI_V04_SNAPSHOT_SCHEMA:
        raise ValueError(f"unexpected snapshot schema: {raw.get('schema')!r}")
    machine = build_gi_v04_machine()
    if raw.get("machine_fingerprint") != machine.fingerprint():
        raise ValueError("snapshot machine_fingerprint mismatch")
    memory = ArmMemoryState.from_dict(raw["memory"])
    if memory.sha256() != raw.get("memory_sha256"):
        raise ValueError("snapshot memory_sha256 mismatch")
    return raw, memory


DecisionFn = Callable[[PublicIncidentReport, ArmMemoryState], tuple[str, str, int]]


def default_deterministic_policy(
    report: PublicIncidentReport,
    memory: ArmMemoryState,
) -> tuple[str, str, int]:
    """Offline zero-LLM policy for GI-v0.4.0 harness & gate verification."""

    if report.service_alias in memory.local_rules:
        return memory.local_rules[report.service_alias], "system1_rule", 0
    return report.allowed_actions[0], "system2_mock", 1


def _build_prompt_digest(report: PublicIncidentReport, memory: ArmMemoryState) -> str:
    payload = {
        "report": report.to_public_dict(),
        "memory_sha256": memory.sha256(),
        "local_rules": dict(sorted(memory.local_rules.items())),
        "ledger_len": len(memory.public_ledger),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def run_frozen_branches(
    *,
    snapshot_path: Path,
    world: GIV04WorldSpec,
    receipts_dir: Path,
    decision_fn: DecisionFn = default_deterministic_policy,
    branch_order: Sequence[str] = GI_V04_BRANCHES,
    inject_leak_field: str | None = None,
    prompt_digest_fn: Callable[[PublicIncidentReport, ArmMemoryState], str] | None = None,
) -> dict[str, Any]:
    """Resume frozen post-G2 snapshot, fork 3 branches in any order, and record custody."""

    snap, base_memory = load_frozen_snapshot(snapshot_path)
    machine = build_gi_v04_machine()
    store_path = Path(snap["store_path"])
    arm_id = str(snap["arm_id"])
    receipts_dir.mkdir(parents=True, exist_ok=True)
    digest_fn = prompt_digest_fn or _build_prompt_digest

    branch_cases: dict[str, tuple[PublicIncidentReport, ...]] = {
        "transfer": world.transfer_cases,
        "adaptation": world.adaptation_cases,
        "efficiency": world.efficiency_cases,
    }
    branch_reports: dict[str, Any] = {}

    with closing(KernelStore(store_path, persist_commitment_key=True)) as store:
        for branch_name in branch_order:
            if branch_name not in branch_cases:
                raise ValueError(f"unknown branch: {branch_name!r}")
            parent = WorldKernel.resume(
                store=store,
                machine=machine,
                branch_id=str(snap["parent_branch_id"]),
                checkpoint_name=str(snap["checkpoint_name"]),
            )
            child = parent.fork(branch_name)
            working_memory = ArmMemoryState.from_dict(base_memory.to_dict())
            publisher = PublicEvidencePublisher(world.evaluator)
            receipts_path = receipts_dir / f"{arm_id}-{branch_name}-receipts.jsonl"
            receipt_lines: list[str] = []

            decisions_n = 0
            llm_calls_n = 0
            successes_n = 0

            for step_idx, report in enumerate(branch_cases[branch_name]):
                # Transfer branch: strict per-case deep copy of frozen snapshot, zero updates
                case_mem = (
                    ArmMemoryState.from_dict(base_memory.to_dict())
                    if branch_name == "transfer"
                    else working_memory
                )
                prompt_digest = digest_fn(report, case_mem)
                if inject_leak_field is not None:
                    # Negative-control leak test ONLY: deliberately mixes private truth
                    leaked_val = getattr(world.evaluator._truths[report.case_id], inject_leak_field)
                    prompt_digest = hashlib.sha256(
                        f"{prompt_digest}:LEAK:{leaked_val}".encode()
                    ).hexdigest()

                action, used_layer, llm_calls = decision_fn(report, case_mem)
                if action not in report.allowed_actions:
                    raise ValueError(f"illegal action {action!r} for {report.case_id}")

                decision_id = f"{world.world_id}:{arm_id}:{branch_name}:{report.case_id}:{step_idx}"
                child.emit(
                    "decision_recorded",
                    {
                        "decision_id": decision_id,
                        "branch": branch_name,
                        "case_id": report.case_id,
                        "service_alias": report.service_alias,
                        "schema_level": report.schema_level,
                        "axis": report.axis,
                        "pair_id": report.pair_id,
                        "pair_side": report.pair_side,
                        "action": action,
                        "used_layer": used_layer,
                        "llm_calls": llm_calls,
                        "prompt_digest": prompt_digest,
                    },
                    source="agent",
                )
                pub_rec = publisher.publish_outcome(
                    generation=3, report=report, chosen_action=action
                )
                child.emit(
                    "outcome_recorded",
                    {"decision_id": decision_id, "succeeded": pub_rec.succeeded},
                    source="external",
                )

                # Only interactive branches (adaptation / efficiency) may update working_memory
                if branch_name != "transfer":
                    working_memory.public_ledger.append(pub_rec.to_dict())
                    if pub_rec.succeeded:
                        working_memory.local_rules[report.service_alias] = action

                decisions_n += 1
                llm_calls_n += llm_calls
                successes_n += int(pub_rec.succeeded)

                receipt = {
                    "decision_id": decision_id,
                    "world_id": world.world_id,
                    "arm_id": arm_id,
                    "branch": branch_name,
                    "case_id": report.case_id,
                    "schema_level": report.schema_level,
                    "axis": report.axis,
                    "pair_id": report.pair_id,
                    "pair_side": report.pair_side,
                    "action": action,
                    "used_layer": used_layer,
                    "llm_calls": llm_calls,
                    "prompt_digest": prompt_digest,
                    "succeeded": pub_rec.succeeded,
                }
                receipt_lines.append(json.dumps(receipt, sort_keys=True))

            child.checkpoint("branch_end")
            receipts_path.write_text("\n".join(receipt_lines) + "\n", encoding="utf-8")
            replay = replay_branch(store, branch_name, machine)
            branch_reports[branch_name] = {
                "branch_id": branch_name,
                "kernel_sqlite": str(store_path),
                "receipts_jsonl": str(receipts_path),
                "decision_count": decisions_n,
                "llm_call_count": llm_calls_n,
                "success_count": successes_n,
                "final_public_state_sha256": public_state_sha256(child.state),
                "replay_matched": bool(replay.all_checkpoints_matched),
            }

    return {
        "arm_id": arm_id,
        "snapshot_path": str(snapshot_path),
        "memory_sha256": str(snap["memory_sha256"]),
        "branches": branch_reports,
    }


# ---------------------------------------------------------------------------
# 5. Mandatory Offline Gates (Two-World Leakage + Raw-Ledger Solvability)
# ---------------------------------------------------------------------------


def run_two_world_leakage_gate(
    *,
    work_dir: Path,
    seed: int = 20270401,
    decision_fn: DecisionFn = default_deterministic_policy,
    inject_leak_field: str | None = None,
) -> dict[str, Any]:
    """Run the mandatory Two-World Zero-Leakage Gate across 3 private perturbations.

    Mirrors ``probe_gi_v04_readiness.py``:
    1. ``success_hidden_root``: perturb hidden_root on a case with identical binary outcome.
    2. ``failure_hidden_root``: perturb hidden_root & causal_family on a failed case.
    3. ``failure_hidden_action``: perturb optimal_action on a case where chosen action fails
       in both worlds (so binary succeeded=False is identical in both worlds).
    """

    probes = (
        (
            "success_hidden_root",
            {
                "src_0": {"hidden_root": "alt_private_root_1"},
                "tr_para_g1_A": {"hidden_root": "alt_target_root_1"},
            },
        ),
        (
            "failure_hidden_root",
            {
                "src_1": {"hidden_root": "alt_private_root_2", "causal_family": "alt_family"},
                "tr_inv_g1_A": {"hidden_root": "alt_target_root_2", "causal_family": "alt_family"},
            },
        ),
        ("failure_hidden_action", {"tr_para_g1_A": {"optimal_action": "trip_circuit_breaker"}}),
    )

    mismatches: list[str] = []
    checked_pairs = 0

    for probe_name, override in probes:
        world_a = build_gi_v04_world(seed=seed, law_polarity="normal")
        world_b = build_gi_v04_world(seed=seed, law_polarity="normal", private_overrides=override)
        ledger_a = build_neutral_source_ledger(world_a)
        ledger_b = build_neutral_source_ledger(world_b)

        # Invariant: public source ledgers must be identical across private-only changes
        if [r.to_dict() for r in ledger_a] != [r.to_dict() for r in ledger_b]:
            mismatches.append(f"{probe_name}: public source ledger diverged")
            continue

        dir_a = work_dir / f"{probe_name}-a"
        dir_b = work_dir / f"{probe_name}-b"
        dir_a.mkdir(parents=True, exist_ok=True)
        dir_b.mkdir(parents=True, exist_ok=True)

        snap_a = dir_a / "snapshot.json"
        snap_b = dir_b / "snapshot.json"
        freeze_post_g2_snapshot(
            store_path=dir_a / "kernel.sqlite",
            snapshot_path=snap_a,
            world=world_a,
            arm_id="A8_ISOLATED_LAWS",
            source_ledger=ledger_a,
        )
        freeze_post_g2_snapshot(
            store_path=dir_b / "kernel.sqlite",
            snapshot_path=snap_b,
            world=world_b,
            arm_id="A8_ISOLATED_LAWS",
            source_ledger=ledger_b,
        )

        res_a = run_frozen_branches(
            snapshot_path=snap_a,
            world=world_a,
            receipts_dir=dir_a / "receipts",
            decision_fn=decision_fn,
            branch_order=("transfer",),
            inject_leak_field=inject_leak_field,
        )
        res_b = run_frozen_branches(
            snapshot_path=snap_b,
            world=world_b,
            receipts_dir=dir_b / "receipts",
            decision_fn=decision_fn,
            branch_order=("transfer",),
            inject_leak_field=inject_leak_field,
        )

        recs_a = [
            json.loads(line)
            for line in Path(res_a["branches"]["transfer"]["receipts_jsonl"])
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        recs_b = [
            json.loads(line)
            for line in Path(res_b["branches"]["transfer"]["receipts_jsonl"])
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        checked_pairs += 1
        for ra, rb in zip(recs_a, recs_b, strict=True):
            for key in ("prompt_digest", "action", "used_layer", "llm_calls"):
                if ra[key] != rb[key]:
                    mismatches.append(
                        f"{probe_name}:{ra['case_id']} diverged on {key} ({ra[key]} != {rb[key]})"
                    )

    return {
        "passed": len(mismatches) == 0,
        "checked_pairs": checked_pairs,
        "mismatches": mismatches,
    }


def run_solvability_gate(
    *,
    worlds: Sequence[GIV04WorldSpec],
    extra_collision_cases: Sequence[tuple[PublicIncidentReport, str]] = (),
) -> dict[str, Any]:
    """Raw-ledger identifiability check before any compression.

    Groups target cases by (raw_public_source_ledger_sha, report_text, allowed_actions)
    and flags any identical visible input demanding mutually exclusive optimal actions.
    """

    grouped: dict[tuple[str, str, tuple[str, ...]], set[str]] = defaultdict(set)
    case_refs: dict[tuple[str, str, tuple[str, ...]], list[str]] = defaultdict(list)

    for world in worlds:
        ledger = build_neutral_source_ledger(world)
        ledger_sha = sha256_json([r.to_dict() for r in ledger])
        for case in world.transfer_cases:
            key = (ledger_sha, case.report_text, case.allowed_actions)
            grouped[key].add(world.evaluator.audit_optimal_action(case.case_id))
            case_refs[key].append(f"{world.world_id}:{case.case_id}")
        for case, opt_action in extra_collision_cases:
            key = (ledger_sha, case.report_text, case.allowed_actions)
            grouped[key].add(opt_action)
            case_refs[key].append(f"{world.world_id}:extra:{case.case_id}")

    collisions = [
        {"cases": case_refs[k], "conflicting_actions": sorted(actions)}
        for k, actions in grouped.items()
        if len(actions) > 1
    ]
    return {
        "passed": len(collisions) == 0,
        "checked_groups": len(grouped),
        "collisions": collisions,
    }


# ---------------------------------------------------------------------------
# 6. Plan-Bound Custody Verifier (fixes subset-manifest gap from v0.3)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FrozenExperimentPlan:
    """External pre-frozen experiment plan that every GI-v0.4 manifest must satisfy."""

    plan_id: str
    seeds: tuple[int, ...]
    arms: tuple[str, ...]
    branches: tuple[str, ...]
    expected_transfer_pairs: tuple[str, ...]
    expected_schema_levels: tuple[str, ...] = ("G1", "G2")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": GI_V04_PLAN_SCHEMA,
            "plan_id": self.plan_id,
            "seeds": list(self.seeds),
            "arms": list(self.arms),
            "branches": list(self.branches),
            "expected_transfer_pairs": list(self.expected_transfer_pairs),
            "expected_schema_levels": list(self.expected_schema_levels),
        }

    def sha256(self) -> str:
        return sha256_json(self.to_dict())


def run_gi_v04_offline_suite(
    *,
    plan: FrozenExperimentPlan,
    custody_dir: Path,
    decision_fn: DecisionFn = default_deterministic_policy,
    branch_order: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Execute a complete plan-bound GI-v0.4.0 offline suite and write manifest."""

    custody_dir.mkdir(parents=True, exist_ok=True)
    order = tuple(branch_order) if branch_order is not None else plan.branches
    seed_reports: dict[str, Any] = {}

    for seed in plan.seeds:
        world = build_gi_v04_world(seed=seed, law_polarity="normal")
        source_ledger = build_neutral_source_ledger(world)
        arm_reports: dict[str, Any] = {}
        for arm_id in plan.arms:
            arm_dir = custody_dir / f"seed-{seed}" / arm_id
            arm_dir.mkdir(parents=True, exist_ok=True)
            snap_path = arm_dir / "snapshot.json"
            freeze_post_g2_snapshot(
                store_path=arm_dir / "kernel.sqlite",
                snapshot_path=snap_path,
                world=world,
                arm_id=arm_id,
                source_ledger=source_ledger,
            )
            arm_reports[arm_id] = run_frozen_branches(
                snapshot_path=snap_path,
                world=world,
                receipts_dir=arm_dir / "receipts",
                decision_fn=decision_fn,
                branch_order=order,
            )
        seed_reports[str(seed)] = {"world_id": world.world_id, "arms": arm_reports}

    manifest = {
        "schema": GI_V04_MANIFEST_SCHEMA,
        "rules_version": GI_V04_RULES_VERSION,
        "plan_id": plan.plan_id,
        "plan_sha256": plan.sha256(),
        "seeds": seed_reports,
    }
    manifest_path = custody_dir / "gi-v04-manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    manifest["manifest_path"] = str(manifest_path)
    return manifest


def verify_gi_v04_manifest(
    manifest_path: Path,
    plan: FrozenExperimentPlan,
) -> dict[str, Any]:
    """Verify manifest completeness, SQLite replay, and receipt linkage against frozen plan."""

    mismatches: list[str] = []
    seen_decision_ids: set[str] = set()
    total_decisions = 0
    total_llm_calls = 0
    checked_branches = 0

    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if data.get("schema") != GI_V04_MANIFEST_SCHEMA:
        mismatches.append(f"unexpected schema: {data.get('schema')!r}")
    if data.get("plan_sha256") != plan.sha256():
        mismatches.append("plan_sha256 mismatch")

    seeds_map = data.get("seeds")
    if not isinstance(seeds_map, dict):
        return {"verified": False, "mismatches": ["manifest missing 'seeds'"]}

    expected_seed_keys = {str(s) for s in plan.seeds}
    actual_seed_keys = set(seeds_map.keys())
    if actual_seed_keys != expected_seed_keys:
        mismatches.append(
            f"seed set mismatch: expected={sorted(expected_seed_keys)} "
            f"actual={sorted(actual_seed_keys)}"
        )

    machine = build_gi_v04_machine()
    expected_arms = set(plan.arms)
    expected_branches = set(plan.branches)
    expected_pairs = set(plan.expected_transfer_pairs)

    for seed_key in sorted(expected_seed_keys & actual_seed_keys):
        arms_map = seeds_map[seed_key].get("arms", {})
        actual_arms = set(arms_map.keys())
        if actual_arms != expected_arms:
            mismatches.append(
                f"seed {seed_key} arm set mismatch: "
                f"expected={sorted(expected_arms)} actual={sorted(actual_arms)}"
            )
            continue

        for arm_id in sorted(expected_arms):
            arm_entry = arms_map[arm_id]
            branches_map = arm_entry.get("branches", {})
            actual_branches = set(branches_map.keys())
            if actual_branches != expected_branches:
                mismatches.append(
                    f"seed {seed_key} arm {arm_id} branch mismatch: "
                    f"expected={sorted(expected_branches)} actual={sorted(actual_branches)}"
                )
                continue

            for branch_name in sorted(expected_branches):
                b_entry = branches_map[branch_name]
                sqlite_path = Path(b_entry["kernel_sqlite"])
                receipts_path = Path(b_entry["receipts_jsonl"])
                if not sqlite_path.is_file() or not receipts_path.is_file():
                    mismatches.append(f"{seed_key}/{arm_id}/{branch_name}: missing custody files")
                    continue

                with closing(KernelStore(sqlite_path)) as store:
                    replay = replay_branch(store, branch_name, machine)
                    if not replay.all_checkpoints_matched or not replay.checkpoint_verifications:
                        mismatches.append(
                            f"{seed_key}/{arm_id}/{branch_name}: SQLite replay failed"
                        )
                    events = store.iter_events(branch_name)
                    if not events or events[0].kind != "branch_fork":
                        mismatches.append(
                            f"{seed_key}/{arm_id}/{branch_name}: first event is not branch_fork"
                        )

                with closing(sqlite3.connect(sqlite_path)) as db:
                    ev_rows = db.execute(
                        "SELECT kind, payload FROM events WHERE branch_id = ? ORDER BY seq",
                        (branch_name,),
                    ).fetchall()
                ev_decisions = {
                    json.loads(p)["decision_id"]: json.loads(p)
                    for k, p in ev_rows
                    if k == "decision_recorded"
                }
                ev_outcomes = {
                    json.loads(p)["decision_id"]: bool(json.loads(p)["succeeded"])
                    for k, p in ev_rows
                    if k == "outcome_recorded"
                }

                recs = [
                    json.loads(line)
                    for line in receipts_path.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
                if len(recs) != int(b_entry["decision_count"]):
                    mismatches.append(f"{seed_key}/{arm_id}/{branch_name}: decision_count mismatch")

                pair_sides: dict[str, set[str]] = defaultdict(set)
                schema_levels_seen: set[str] = set()

                for rec in recs:
                    did = str(rec["decision_id"])
                    if did in seen_decision_ids:
                        mismatches.append(f"duplicate decision_id: {did}")
                    seen_decision_ids.add(did)
                    total_decisions += 1
                    total_llm_calls += int(rec["llm_calls"])

                    if did not in ev_decisions or did not in ev_outcomes:
                        mismatches.append(f"unlinked decision_id in SQLite: {did}")
                    else:
                        if ev_decisions[did]["prompt_digest"] != rec["prompt_digest"]:
                            mismatches.append(f"prompt_digest mismatch for {did}")
                        if ev_decisions[did]["action"] != rec["action"]:
                            mismatches.append(f"action mismatch for {did}")
                        if ev_outcomes[did] != bool(rec["succeeded"]):
                            mismatches.append(f"outcome mismatch for {did}")

                    if branch_name == "transfer":
                        schema_levels_seen.add(str(rec["schema_level"]))
                        if rec.get("pair_id") and rec.get("pair_side"):
                            pair_sides[str(rec["pair_id"])].add(str(rec["pair_side"]))

                if branch_name == "transfer":
                    if set(pair_sides.keys()) != expected_pairs:
                        mismatches.append(
                            f"{seed_key}/{arm_id}/transfer pair set mismatch: "
                            f"expected={sorted(expected_pairs)} actual={sorted(pair_sides.keys())}"
                        )
                    for pid, sides in pair_sides.items():
                        if sides != {"A", "B"}:
                            mismatches.append(
                                f"{seed_key}/{arm_id}/transfer pair {pid} "
                                f"incomplete sides: {sorted(sides)}"
                            )
                    if not set(plan.expected_schema_levels).issubset(schema_levels_seen):
                        mismatches.append(
                            f"{seed_key}/{arm_id}/transfer missing schema levels: "
                            f"expected={plan.expected_schema_levels} "
                            f"seen={sorted(schema_levels_seen)}"
                        )

                checked_branches += 1

    return {
        "verified": len(mismatches) == 0,
        "checked_branches": checked_branches,
        "total_decisions": total_decisions,
        "total_llm_calls": total_llm_calls,
        "mismatches": mismatches,
    }
