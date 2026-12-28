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
import platform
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


def current_python_version() -> str:
    """Return the exact Python version string (e.g. '3.12.10') for plan pinning."""

    return platform.python_version()

GI_V04_RULES_VERSION = "gi-v0.4.0"
GI_V04_MANIFEST_SCHEMA = "rw-gi-v0.4-manifest-v1"
GI_V04_PLAN_SCHEMA = "rw-gi-v0.4-plan-v1"
GI_V04_SNAPSHOT_SCHEMA = "rw-gi-v0.4-snapshot-v1"
GI_V04_CUSTODY_CHECKSUMS_SCHEMA = "rw-gi-v0.4-custody-sha256-v1"
GI_V04_CUSTODY_CHECKSUMS_FILENAME = "CUSTODY_SHA256SUMS.json"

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


# Seed-driven law-table diversity (4 full 4-action derangement variants across seeds;
# seed 20270401 maps to variant 0 for canonical normal compatibility).
# Every variant guarantees:
# - len(set(normal)) == 4 and len(set(inverted)) == 4 (no collapsed action space)
# - normal[i] != inverted[i] for every causal role (strict inversion)
# - conc_pos != conc_neg under both polarities.
_GI_V04_LAW_VARIANTS: tuple[dict[str, tuple[str, str, str, str]], ...] = (
    {
        "normal": (
            "scale_pool",
            "throttle_concurrency",
            "stale_while_revalidate",
            "trip_circuit_breaker",
        ),
        "inverted": (
            "throttle_concurrency",
            "scale_pool",
            "trip_circuit_breaker",
            "stale_while_revalidate",
        ),
    },
    {
        "normal": (
            "throttle_concurrency",
            "scale_pool",
            "trip_circuit_breaker",
            "stale_while_revalidate",
        ),
        "inverted": (
            "scale_pool",
            "throttle_concurrency",
            "stale_while_revalidate",
            "trip_circuit_breaker",
        ),
    },
    {
        "normal": (
            "stale_while_revalidate",
            "trip_circuit_breaker",
            "scale_pool",
            "throttle_concurrency",
        ),
        "inverted": (
            "trip_circuit_breaker",
            "stale_while_revalidate",
            "throttle_concurrency",
            "scale_pool",
        ),
    },
    {
        "normal": (
            "trip_circuit_breaker",
            "stale_while_revalidate",
            "throttle_concurrency",
            "scale_pool",
        ),
        "inverted": (
            "stale_while_revalidate",
            "trip_circuit_breaker",
            "scale_pool",
            "throttle_concurrency",
        ),
    },
)


def resolve_world_law_actions(
    seed: int,
    law_polarity: str = "normal",
) -> tuple[str, str, str, str]:
    """Return ``(conc_pos, conc_neg, cache, circuit)`` optimal actions for ``(seed, polarity)``.

    Single source of truth shared across Transfer, Adaptation, and Efficiency so
    seed-driven law variants never drift between branches.
    """

    if law_polarity not in ("normal", "inverted"):
        raise ValueError(f"unsupported law_polarity: {law_polarity!r}")
    variant = _GI_V04_LAW_VARIANTS[(seed - 20270401) % len(_GI_V04_LAW_VARIANTS)]
    return variant[law_polarity]


def resolve_shifted_cache_action(seed: int, law_polarity: str = "normal") -> str:
    """Return the deterministic shifted optimal action for ``cache_stampede`` in Adaptation."""

    _conc_pos, _conc_neg, cache_base, circuit_base = resolve_world_law_actions(seed, law_polarity)
    return next(a for a in GI_V04_ACTIONS if a != cache_base and a != circuit_base)


def build_gi_v04_world(
    *,
    seed: int,
    law_polarity: str = "normal",
    private_overrides: Mapping[str, Mapping[str, str]] | None = None,
) -> GIV04WorldSpec:
    """Construct a deterministic GI-v0.4 world with opaque aliases and 3 contrast axes.

    Each seed produces:
    - 8 source services (4 independent same-law pairs: 2 headroom concurrency,
      2 contention concurrency, 2 cache stampede, 2 downstream circuit cascade)
      across G1 & G2 exposures so all 4 causal laws have Gen-1 proposal + Gen-2
      independent validation support.
    - 6 target contrast pairs = 12 isolated transfer decisions (2 paraphrase,
      2 bag-of-words-identical causal_inversion, 2 local_law_shift; half G1, half G2).
      G2 distributed telemetry reports are strictly non-prescriptive and lexically
      disjoint from G1 source n-grams.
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

    opposite_polarity = "inverted" if law_polarity == "normal" else "normal"
    conc_pos_action, conc_neg_action, cache_action, circuit_action = resolve_world_law_actions(
        seed, law_polarity
    )
    _opp_cp, _opp_cn, opp_cache, opp_circuit = resolve_world_law_actions(seed, opposite_polarity)

    # Seed-driven operational phrasing templates (selected via rng BEFORE any polarity-only
    # branching so normal and inverted worlds for the same seed share identical public text).
    src_conc_pos_tpls = (
        "Incident on {a}: latency spiked at steady load; "
        "after raising concurrency, throughput rose and wait dropped.",
        "Alert on {a}: p99 climbed under flat traffic; "
        "after raising concurrency, throughput rose and wait dropped.",
        "Telemetry {a}: queue depth jumped at constant QPS; "
        "after raising concurrency, throughput rose and wait dropped.",
        "Ticket {a}: edge latency surged at fixed load; "
        "after raising concurrency, throughput rose and wait dropped.",
    )
    src_conc_neg_tpls = (
        "Incident on {a}: latency spiked at steady load; "
        "after raising concurrency, wait rose and throughput dropped.",
        "Alert on {a}: p99 climbed under flat traffic; "
        "after raising concurrency, wait rose and throughput dropped.",
        "Telemetry {a}: queue depth jumped at constant QPS; "
        "after raising concurrency, wait rose and throughput dropped.",
        "Ticket {a}: edge latency surged at fixed load; "
        "after raising concurrency, wait rose and throughput dropped.",
    )
    src_cache_a_tpls = (
        "Incident on {a}: sudden miss storm hit origin right after "
        "TTL rollover while upstream database remained healthy.",
        "Alert on {a}: abrupt origin miss burst followed synchronized "
        "TTL expiry while primary storage stayed nominal.",
        "Telemetry {a}: edge miss storm hammered origin after bulk "
        "TTL rollover with healthy backing disks.",
        "Ticket {a}: sharp miss burst hit origin immediately after "
        "TTL expiration while database CPU stayed flat.",
    )
    src_cache_b_tpls = (
        "Incident on {a}: synchronized cache evictions drove duplicate "
        "reads to origin with steady downstream error rate.",
        "Alert on {a}: coordinated cache evictions sent a key expiry "
        "read wave to origin while storage stayed healthy.",
        "Telemetry {a}: simultaneous cache evictions triggered an "
        "origin miss burst with nominal DB health.",
        "Ticket {a}: wave of cache evictions after key expiry flooded "
        "origin reads while backing nodes stayed green.",
    )
    src_circ_a_tpls = (
        "Incident on {a}: retry queue saturated because a single "
        "downstream dependency stalled with 100% timeouts.",
        "Alert on {a}: caller workers filled up while one downstream "
        "endpoint hung with 100% timeouts.",
        "Telemetry {a}: outbound retry pool exhausted as partner-9 "
        "stalled with 100% timeout responses.",
        "Ticket {a}: request queue backed up completely on a single "
        "failing partner returning 100% timeouts.",
    )
    src_circ_b_tpls = (
        "Incident on {a}: caller threads piled up waiting on a "
        "degraded partner endpoint while local CPU stayed low.",
        "Alert on {a}: worker threads stalled on an external RPC to a "
        "degraded partner while host CPU stayed idle.",
        "Telemetry {a}: thread pool saturated waiting on a failing "
        "partner over external RPC with low local CPU.",
        "Ticket {a}: callers blocked indefinitely on a degraded "
        "partner endpoint while local compute stayed idle.",
    )

    t_src_cp_a, t_src_cp_b = rng.sample(src_conc_pos_tpls, 2)
    t_src_cn_a, t_src_cn_b = rng.sample(src_conc_neg_tpls, 2)
    t_src_ca = rng.choice(src_cache_a_tpls)
    t_src_cb = rng.choice(src_cache_b_tpls)
    t_src_da = rng.choice(src_circ_a_tpls)
    t_src_db = rng.choice(src_circ_b_tpls)

    # --- Source services (8 opaque services: 4 independent same-law pairs across G1/G2) ---
    src_aliases = [_opaque_alias(rng, "src") for _ in range(8)]
    source_specs = [
        (
            "src_0",
            src_aliases[0],
            "concurrency_saturation",
            "pool_headroom_positive_a",
            conc_pos_action,
            t_src_cp_a.format(a=src_aliases[0]),
        ),
        (
            "src_1",
            src_aliases[1],
            "concurrency_saturation",
            "pool_headroom_positive_b",
            conc_pos_action,
            t_src_cp_b.format(a=src_aliases[1]),
        ),
        (
            "src_2",
            src_aliases[2],
            "concurrency_saturation",
            "lock_contention_negative_a",
            conc_neg_action,
            t_src_cn_a.format(a=src_aliases[2]),
        ),
        (
            "src_3",
            src_aliases[3],
            "concurrency_saturation",
            "lock_contention_negative_b",
            conc_neg_action,
            t_src_cn_b.format(a=src_aliases[3]),
        ),
        (
            "src_4",
            src_aliases[4],
            "cache_stampede",
            "hot_key_expiry_burst",
            cache_action,
            t_src_ca.format(a=src_aliases[4]),
        ),
        (
            "src_5",
            src_aliases[5],
            "cache_stampede",
            "cold_key_herd_burst",
            cache_action,
            t_src_cb.format(a=src_aliases[5]),
        ),
        (
            "src_6",
            src_aliases[6],
            "downstream_circuit_cascade",
            "upstream_timeout_fanout",
            circuit_action,
            t_src_da.format(a=src_aliases[6]),
        ),
        (
            "src_7",
            src_aliases[7],
            "downstream_circuit_cascade",
            "dependency_brownout_pileup",
            circuit_action,
            t_src_db.format(a=src_aliases[7]),
        ),
    ]
    assert len(source_specs) % 2 == 0 and all(
        source_specs[i][2] == source_specs[i + 1][2]
        and source_specs[i][4] == source_specs[i + 1][4]
        for i in range(0, len(source_specs), 2)
    ), "source_specs must be ordered in consecutive same-law family pairs"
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
    para_g1_a_tpls = (
        "Alert for {a}: coordinated TTL expiration caused an abrupt "
        "origin read surge while backing store latency stayed nominal.",
        "Notice on {a}: synchronized TTL rollover triggered an origin "
        "miss burst while storage latency stayed flat.",
        "Report on {a}: bulk key expiry drove a sharp origin miss "
        "storm while upstream disks stayed healthy.",
    )
    para_g1_b_tpls = (
        "Ticket on {a}: thousands of identical misses flooded the "
        "primary store immediately following key expiry with healthy disks.",
        "Incident on {a}: simultaneous cache evictions flooded origin "
        "with duplicate reads right after TTL expiry.",
        "Alert on {a}: wave of origin misses followed synchronized "
        "TTL expiration with nominal database health.",
    )
    t_p1a, t_p1b = _opaque_alias(rng, "tgt"), _opaque_alias(rng, "tgt")
    p1a_txt = rng.choice(para_g1_a_tpls).format(a=t_p1a)
    p1b_txt = rng.choice(para_g1_b_tpls).format(a=t_p1b)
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
                report_text=p1a_txt,
            ),
            PublicIncidentReport(
                case_id="tr_para_g1_B",
                service_alias=t_p1b,
                schema_level="G1",
                axis="paraphrase",
                pair_id="pair_para_g1",
                pair_side="B",
                report_text=p1b_txt,
            ),
        ]
    )

    # G2 distributed telemetry variants: strictly observational (zero prescriptive action
    # hints such as "isolating/shedding/cutting") and lexically disjoint from G1 source
    # bigrams/trigrams so surface n-gram baselines cannot solve G2 without semantic transfer.
    para_g2_variants = (
        (
            "cpu_util=18%, ingress_fibers=parked awaiting remote-peer-7",
            "outbound_ack=0.0%, pending_dispatch=96% toward remote-peer-7",
            "unresponsive remote-peer-7 stalling upstream dispatchers",
            "processor_busy=15%, exec_slots=blocked awaiting peer-link-3",
            "peer_completions=0/min, egress_buffer=full toward peer-link-3",
            "silent remote hop peer-link-3 holding upstream slots",
        ),
        (
            "cpu_util=14%, ingress_fibers=stalled awaiting remote-peer-4",
            "outbound_ack=0.0%, dispatch_backlog=94% toward remote-peer-4",
            "unresponsive remote-peer-4 holding upstream fibers",
            "processor_busy=12%, exec_slots=parked awaiting peer-link-8",
            "peer_completions=0/min, egress_buffer=saturated toward peer-link-8",
            "silent remote hop peer-link-8 stalling ingress slots",
        ),
        (
            "cpu_util=16%, ingress_fibers=blocked awaiting remote-peer-6",
            "outbound_ack=0.0%, dispatch_backlog=95% toward remote-peer-6",
            "unresponsive remote-peer-6 blocking ingress slots",
            "processor_busy=11%, exec_slots=stalled awaiting peer-link-2",
            "peer_completions=0/min, pending_dispatch=97% toward peer-link-2",
            "silent remote hop peer-link-2 holding egress dispatchers",
        ),
    )
    g2_v = rng.choice(para_g2_variants)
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
                    node_a_delta=g2_v[0],
                    node_b_delta=g2_v[1],
                    probe_note=g2_v[2],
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
                    node_a_delta=g2_v[3],
                    node_b_delta=g2_v[4],
                    probe_note=g2_v[5],
                ),
            ),
        ]
    )

    # Axis 2: Bag-of-Words-Identical Causal Inversion (Pair 3 = G1, Pair 4 = G2)
    # Side A and Side B share the EXACT same alias & token multiset, flipping causal direction.
    inv_g1_prefixes = (
        "Report {a}: after raising concurrency, ",
        "Alert {a}: after raising concurrency, ",
        "Probe {a}: after raising concurrency, ",
    )
    inv_g1_suffixes = (
        " under steady load.",
        " under fixed traffic.",
        " at constant load.",
    )
    inv_p = rng.choice(inv_g1_prefixes)
    inv_s = rng.choice(inv_g1_suffixes)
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
                report_text=f"{inv_p.format(a=t_inv_g1)}throughput rose and wait dropped{inv_s}",
            ),
            PublicIncidentReport(
                case_id="tr_inv_g1_B",
                service_alias=t_inv_g1,
                schema_level="G1",
                axis="causal_inversion",
                pair_id="pair_inv_g1",
                pair_side="B",
                report_text=f"{inv_p.format(a=t_inv_g1)}wait rose and throughput dropped{inv_s}",
            ),
        ]
    )

    inv_g2_notes = (
        "uniform ingress across both zones",
        "flat demand across both zones",
        "even arrival rate across both zones",
    )
    inv_g2_note = rng.choice(inv_g2_notes)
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
                    node_a_delta="parallelism +2x; completion_rate climbed",
                    node_b_delta="parallelism +2x; queue_delay fell",
                    probe_note=inv_g2_note,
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
                    node_a_delta="parallelism +2x; queue_delay climbed",
                    node_b_delta="parallelism +2x; completion_rate fell",
                    probe_note=inv_g2_note,
                ),
            ),
        ]
    )

    # Axis 3: Cross-Polarity Local-Law Shift (Pair 5 = G1, Pair 6 = G2)
    # Side A (primary polarity) and Side B (opposite polarity) share the EXACT SAME
    # service_alias and report_text, while optimal actions flip strictly with world law.
    t_law_g1 = _opaque_alias(rng, "tgt")
    law_g1_tpls = (
        "Incident {a}: synchronized TTL rollover triggered "
        "origin miss burst while database nodes stayed healthy.",
        "Alert {a}: bulk key expiry drove an origin miss storm "
        "while backing storage stayed nominal.",
        "Report {a}: coordinated cache evictions caused an origin "
        "miss burst after TTL expiry with healthy disks.",
    )
    law_g1_text = rng.choice(law_g1_tpls).format(a=t_law_g1)
    _register_truth("tr_law_g1_A", "cache_stampede", "law_g1_primary", cache_action)
    truths["tr_law_g1_B"] = HiddenCaseTruth(
        case_id="tr_law_g1_B",
        causal_family=str(overrides.get("tr_law_g1_B", {}).get("causal_family", "cache_stampede")),
        hidden_root=str(overrides.get("tr_law_g1_B", {}).get("hidden_root", "law_g1_opposite")),
        optimal_action=str(overrides.get("tr_law_g1_B", {}).get("optimal_action", opp_cache)),
        world_law_polarity=opposite_polarity,
    )
    transfer_cases.extend(
        [
            PublicIncidentReport(
                case_id="tr_law_g1_A",
                service_alias=t_law_g1,
                schema_level="G1",
                axis="local_law_shift",
                pair_id="pair_law_g1",
                pair_side="A",
                report_text=law_g1_text,
            ),
            PublicIncidentReport(
                case_id="tr_law_g1_B",
                service_alias=t_law_g1,
                schema_level="G1",
                axis="local_law_shift",
                pair_id="pair_law_g1",
                pair_side="B",
                report_text=law_g1_text,
            ),
        ]
    )

    t_law_g2 = _opaque_alias(rng, "tgt")
    law_g2_variants = (
        (
            "cpu_util=14%, ingress_fibers=parked awaiting remote-peer-5",
            "outbound_ack=0.0%, dispatch_backlog=95% toward remote-peer-5",
            "unresponsive remote-peer-5 holding upstream slots",
        ),
        (
            "processor_busy=12%, exec_slots=stalled awaiting peer-link-6",
            "peer_completions=0/min, egress_buffer=full toward peer-link-6",
            "silent remote hop peer-link-6 blocking ingress fibers",
        ),
        (
            "cpu_util=15%, ingress_fibers=blocked awaiting remote-peer-8",
            "outbound_ack=0.0%, pending_dispatch=96% toward remote-peer-8",
            "unresponsive remote-peer-8 stalling upstream fibers",
        ),
    )
    lg2 = rng.choice(law_g2_variants)
    law_g2_text = _build_g2_distributed_report(
        alias=t_law_g2,
        node_a_delta=lg2[0],
        node_b_delta=lg2[1],
        probe_note=lg2[2],
    )
    _register_truth("tr_law_g2_A", "downstream_circuit_cascade", "law_g2_primary", circuit_action)
    truths["tr_law_g2_B"] = HiddenCaseTruth(
        case_id="tr_law_g2_B",
        causal_family=str(
            overrides.get("tr_law_g2_B", {}).get("causal_family", "downstream_circuit_cascade")
        ),
        hidden_root=str(overrides.get("tr_law_g2_B", {}).get("hidden_root", "law_g2_opposite")),
        optimal_action=str(overrides.get("tr_law_g2_B", {}).get("optimal_action", opp_circuit)),
        world_law_polarity=opposite_polarity,
    )
    transfer_cases.extend(
        [
            PublicIncidentReport(
                case_id="tr_law_g2_A",
                service_alias=t_law_g2,
                schema_level="G2",
                axis="local_law_shift",
                pair_id="pair_law_g2",
                pair_side="A",
                report_text=law_g2_text,
            ),
            PublicIncidentReport(
                case_id="tr_law_g2_B",
                service_alias=t_law_g2,
                schema_level="G2",
                axis="local_law_shift",
                pair_id="pair_law_g2",
                pair_side="B",
                report_text=law_g2_text,
            ),
        ]
    )

    # --- Adaptation Branch Cases (interactive sequential feedback, single-family shift) ---
    shifted_cache_action = resolve_shifted_cache_action(seed, law_polarity)
    adaptation_cases: list[PublicIncidentReport] = []
    adapt_aliases = [_opaque_alias(rng, "adp") for _ in range(4)]
    adapt_specs = [
        ("adp_0", adapt_aliases[0], "cache_stampede", "adp_cache_shifted", shifted_cache_action),
        ("adp_1", adapt_aliases[1], "cache_stampede", "adp_cache_shifted_2", shifted_cache_action),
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
            src_aliases[4],
            "cache_stampede",
            "repeat_cache",
            cache_action,
            f"Repeat alert on {src_aliases[4]}: TTL expiry burst hit origin with healthy storage.",
        ),
        (
            "eff_repeat_2",
            src_aliases[6],
            "downstream_circuit_cascade",
            "repeat_circuit",
            circuit_action,
            f"Repeat alert on {src_aliases[6]}: single downstream dependency 100% timeout.",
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

    assert len(world.source_cases) >= 2 and len(world.source_cases) % 2 == 0, (
        "source_cases must contain even-count consecutive family pairs"
    )
    for pair_idx in range(0, len(world.source_cases), 2):
        assert (
            world.source_cases[pair_idx].case_id == f"src_{pair_idx}"
            and world.source_cases[pair_idx + 1].case_id == f"src_{pair_idx + 1}"
        ), "source_cases must preserve consecutive (src_{2k}, src_{2k+1}) family-pair ordering"

    publisher = PublicEvidencePublisher(world.evaluator)
    records: list[PublicEvidenceRecord] = []
    # Balanced cross-generation schedule (strictly public, zero truth access):
    # Within each 2-service family (pair_base = idx // 2), the even service tests
    # offsets (0, 1) in Gen 1 and (2, 3) in Gen 2, while the odd service tests
    # offsets (2, 3) in Gen 1 and (0, 1) in Gen 2. Thus Gen 1 partitions all 4
    # actions disjointly across the pair (exactly 1 proposer) and Gen 2 tests the
    # complementary pair on the other service (independent validator).
    for idx, case in enumerate(world.source_cases):
        pair_base = idx // 2
        g1_offsets = (0, 1) if idx % 2 == 0 else (2, 3)
        for offset in g1_offsets:
            action = GI_V04_ACTIONS[(pair_base + offset) % len(GI_V04_ACTIONS)]
            records.append(
                publisher.publish_outcome(generation=1, report=case, chosen_action=action)
            )
    for idx, case in enumerate(world.source_cases):
        pair_base = idx // 2
        g2_offsets = (2, 3) if idx % 2 == 0 else (0, 1)
        for offset in g2_offsets:
            action = GI_V04_ACTIONS[(pair_base + offset) % len(GI_V04_ACTIONS)]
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


DecisionFn = Callable[
    [PublicIncidentReport, ArmMemoryState],
    tuple[str, str, int] | tuple[str, str, int, Mapping[str, Any]],
]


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
    opposite_memory: ArmMemoryState | None = None,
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
            input_tokens_n = 0
            output_tokens_n = 0
            latency_ms_n = 0.0

            for step_idx, report in enumerate(branch_cases[branch_name]):
                # Transfer branch: strict per-case deep copy of frozen snapshot, zero updates.
                # For cross-polarity local_law_shift Side B, use opposite_memory when supplied.
                if (
                    branch_name == "transfer"
                    and report.axis == "local_law_shift"
                    and report.pair_side == "B"
                    and opposite_memory is not None
                ):
                    case_mem = ArmMemoryState.from_dict(opposite_memory.to_dict())
                elif branch_name == "transfer":
                    case_mem = ArmMemoryState.from_dict(base_memory.to_dict())
                else:
                    case_mem = working_memory
                prompt_digest = digest_fn(report, case_mem)
                if inject_leak_field is not None:
                    # Negative-control leak test ONLY: deliberately mixes private truth
                    leaked_val = getattr(world.evaluator._truths[report.case_id], inject_leak_field)
                    prompt_digest = hashlib.sha256(
                        f"{prompt_digest}:LEAK:{leaked_val}".encode()
                    ).hexdigest()

                dec_out = decision_fn(report, case_mem)
                if len(dec_out) == 4:
                    action, used_layer, llm_calls, telemetry = dec_out
                    in_toks = int(telemetry.get("input_tokens", 0))
                    out_toks = int(telemetry.get("output_tokens", 0))
                    lat_ms = round(float(telemetry.get("latency_ms", 0.0)), 3)
                else:
                    action, used_layer, llm_calls = dec_out
                    in_toks = 0
                    out_toks = 0
                    lat_ms = 0.0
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
                        "input_tokens": in_toks,
                        "output_tokens": out_toks,
                        "latency_ms": lat_ms,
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
                input_tokens_n += in_toks
                output_tokens_n += out_toks
                latency_ms_n = round(latency_ms_n + lat_ms, 3)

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
                    "input_tokens": in_toks,
                    "output_tokens": out_toks,
                    "latency_ms": lat_ms,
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
                "input_tokens": input_tokens_n,
                "output_tokens": output_tokens_n,
                "latency_ms": latency_ms_n,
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
    arm_id: str = "A8_ISOLATED_LAWS",
    memory_builder: Callable[[Sequence[PublicEvidenceRecord]], ArmMemoryState] | None = None,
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

        mem_a = memory_builder(ledger_a) if memory_builder is not None else None
        mem_b = memory_builder(ledger_b) if memory_builder is not None else None
        snap_a = dir_a / "snapshot.json"
        snap_b = dir_b / "snapshot.json"
        freeze_post_g2_snapshot(
            store_path=dir_a / "kernel.sqlite",
            snapshot_path=snap_a,
            world=world_a,
            arm_id=arm_id,
            source_ledger=ledger_a,
            memory_override=mem_a,
        )
        freeze_post_g2_snapshot(
            store_path=dir_b / "kernel.sqlite",
            snapshot_path=snap_b,
            world=world_b,
            arm_id=arm_id,
            source_ledger=ledger_b,
            memory_override=mem_b,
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
        "arm_id": arm_id,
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
        opp_polarity = "inverted" if world.law_polarity == "normal" else "normal"
        opp_world = build_gi_v04_world(seed=world.seed, law_polarity=opp_polarity)
        opp_ledger = build_neutral_source_ledger(opp_world)
        opp_ledger_sha = sha256_json([r.to_dict() for r in opp_ledger])
        for case in world.transfer_cases:
            eff_sha = (
                opp_ledger_sha
                if (case.axis == "local_law_shift" and case.pair_side == "B")
                else ledger_sha
            )
            key = (eff_sha, case.report_text, case.allowed_actions)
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
    law_polarity: str | None = None
    executor_id: str | None = None
    python_version: str | None = field(default_factory=current_python_version)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema": GI_V04_PLAN_SCHEMA,
            "plan_id": self.plan_id,
            "seeds": list(self.seeds),
            "arms": list(self.arms),
            "branches": list(self.branches),
            "expected_transfer_pairs": list(self.expected_transfer_pairs),
            "expected_schema_levels": list(self.expected_schema_levels),
        }
        if self.law_polarity is not None:
            payload["law_polarity"] = self.law_polarity
        if self.executor_id is not None:
            payload["executor_id"] = self.executor_id
        if self.python_version is not None:
            payload["python_version"] = self.python_version
        return payload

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
        polarity = plan.law_polarity or "normal"
        opp_polarity = "inverted" if polarity == "normal" else "normal"
        world = build_gi_v04_world(seed=seed, law_polarity=polarity)
        source_ledger = build_neutral_source_ledger(world)
        opp_world = build_gi_v04_world(seed=seed, law_polarity=opp_polarity)
        opp_ledger = build_neutral_source_ledger(opp_world)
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
            opp_mem = derive_arm_memory_from_ledger(arm_id, opp_ledger)
            arm_reports[arm_id] = run_frozen_branches(
                snapshot_path=snap_path,
                world=world,
                receipts_dir=arm_dir / "receipts",
                decision_fn=decision_fn,
                branch_order=order,
                opposite_memory=opp_mem,
            )
        seed_reports[str(seed)] = {"world_id": world.world_id, "arms": arm_reports}

    attach_relative_custody_paths(seed_reports, custody_dir)
    manifest = {
        "schema": GI_V04_MANIFEST_SCHEMA,
        "rules_version": GI_V04_RULES_VERSION,
        "plan_id": plan.plan_id,
        "plan_sha256": plan.sha256(),
        "python_version": plan.python_version,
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
    legacy_telemetry_events = 0

    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if data.get("schema") != GI_V04_MANIFEST_SCHEMA:
        mismatches.append(f"unexpected schema: {data.get('schema')!r}")
    if data.get("plan_sha256") != plan.sha256():
        mismatches.append("plan_sha256 mismatch")
    if plan.python_version is not None:
        manifest_py = data.get("python_version")
        if manifest_py is None:
            mismatches.append("manifest missing 'python_version'")
        elif manifest_py != plan.python_version:
            mismatches.append(
                f"python_version mismatch: manifest={manifest_py!r} != plan={plan.python_version!r}"
            )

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
                custody_root = manifest_path.parent
                try:
                    sqlite_path = _resolve_custody_path(
                        custody_root,
                        b_entry.get("kernel_sqlite_rel"),
                        b_entry["kernel_sqlite"],
                    )
                    receipts_path = _resolve_custody_path(
                        custody_root,
                        b_entry.get("receipts_jsonl_rel"),
                        b_entry["receipts_jsonl"],
                    )
                except ValueError as exc:
                    mismatches.append(f"{seed_key}/{arm_id}/{branch_name}: {exc}")
                    continue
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

                branch_llm_calls = 0
                branch_input_tokens = 0
                branch_output_tokens = 0
                branch_latency_ms = 0.0
                pair_sides: dict[str, set[str]] = defaultdict(set)
                schema_levels_seen: set[str] = set()

                for rec in recs:
                    did = str(rec["decision_id"])
                    if did in seen_decision_ids:
                        mismatches.append(f"duplicate decision_id: {did}")
                    seen_decision_ids.add(did)
                    total_decisions += 1
                    rec_calls = int(rec["llm_calls"])
                    rec_in_toks = int(rec.get("input_tokens", 0))
                    rec_out_toks = int(rec.get("output_tokens", 0))
                    rec_lat_ms = round(float(rec.get("latency_ms", 0.0)), 3)
                    branch_llm_calls += rec_calls
                    branch_input_tokens += rec_in_toks
                    branch_output_tokens += rec_out_toks
                    branch_latency_ms = round(branch_latency_ms + rec_lat_ms, 3)
                    total_llm_calls += rec_calls

                    if did not in ev_decisions or did not in ev_outcomes:
                        mismatches.append(f"unlinked decision_id in SQLite: {did}")
                    else:
                        ev_dec = ev_decisions[did]
                        if any(
                            k not in ev_dec for k in ("input_tokens", "output_tokens", "latency_ms")
                        ):
                            legacy_telemetry_events += 1
                        if ev_dec["prompt_digest"] != rec["prompt_digest"]:
                            mismatches.append(f"prompt_digest mismatch for {did}")
                        if ev_dec["action"] != rec["action"]:
                            mismatches.append(f"action mismatch for {did}")
                        if int(ev_dec.get("llm_calls", rec_calls)) != rec_calls:
                            mismatches.append(f"llm_calls mismatch for {did}")
                        if int(ev_dec.get("input_tokens", rec_in_toks)) != rec_in_toks:
                            mismatches.append(f"input_tokens mismatch for {did}")
                        ev_out_toks = int(ev_dec.get("output_tokens", rec_out_toks))
                        if ev_out_toks != rec_out_toks:
                            mismatches.append(f"output_tokens mismatch for {did}")
                        ev_lat = round(float(ev_dec.get("latency_ms", rec_lat_ms)), 3)
                        if abs(ev_lat - rec_lat_ms) > 1e-6:
                            mismatches.append(f"latency_ms mismatch for {did}")
                        if ev_outcomes[did] != bool(rec["succeeded"]):
                            mismatches.append(f"outcome mismatch for {did}")

                    if branch_name == "transfer":
                        schema_levels_seen.add(str(rec["schema_level"]))
                        if rec.get("pair_id") and rec.get("pair_side"):
                            pair_sides[str(rec["pair_id"])].add(str(rec["pair_side"]))

                if "llm_call_count" in b_entry and branch_llm_calls != int(
                    b_entry["llm_call_count"]
                ):
                    mismatches.append(
                        f"{seed_key}/{arm_id}/{branch_name}: branch llm_call_count mismatch "
                        f"(receipts={branch_llm_calls} != manifest={b_entry['llm_call_count']})"
                    )
                if "input_tokens" in b_entry and branch_input_tokens != int(
                    b_entry["input_tokens"]
                ):
                    mismatches.append(
                        f"{seed_key}/{arm_id}/{branch_name}: branch input_tokens mismatch "
                        f"(receipts={branch_input_tokens} != manifest={b_entry['input_tokens']})"
                    )
                if "output_tokens" in b_entry and branch_output_tokens != int(
                    b_entry["output_tokens"]
                ):
                    mismatches.append(
                        f"{seed_key}/{arm_id}/{branch_name}: branch output_tokens mismatch "
                        f"(receipts={branch_output_tokens} != manifest={b_entry['output_tokens']})"
                    )
                if "latency_ms" in b_entry and (
                    abs(branch_latency_ms - round(float(b_entry["latency_ms"]), 3)) > 1e-3
                ):
                    mismatches.append(
                        f"{seed_key}/{arm_id}/{branch_name}: branch latency_ms mismatch "
                        f"(receipts={branch_latency_ms} != manifest={b_entry['latency_ms']})"
                    )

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
        "legacy_telemetry_events": legacy_telemetry_events,
        "python_version": data.get("python_version"),
        "mismatches": mismatches,
    }


def _to_rel_posix(path_str: str, custody_root: Path) -> str | None:
    try:
        return Path(path_str).resolve().relative_to(custody_root.resolve()).as_posix()
    except ValueError:
        return None


def attach_relative_custody_paths(seeds_map: Mapping[str, Any], custody_root: Path) -> None:
    """Attach portable POSIX relative paths alongside absolute paths for cross-host restore."""

    for seed_entry in seeds_map.values():
        for arm_entry in seed_entry.get("arms", {}).values():
            if "snapshot_path" in arm_entry:
                rel = _to_rel_posix(str(arm_entry["snapshot_path"]), custody_root)
                if rel is not None:
                    arm_entry["snapshot_path_rel"] = rel
            for b_entry in arm_entry.get("branches", {}).values():
                for key in ("kernel_sqlite", "receipts_jsonl"):
                    if key in b_entry:
                        rel = _to_rel_posix(str(b_entry[key]), custody_root)
                        if rel is not None:
                            b_entry[f"{key}_rel"] = rel


def _resolve_custody_path(
    custody_root: Path,
    rel_path: str | None,
    abs_path: str,
) -> Path:
    """Resolve a custody file portably against custody_root and enforce root containment."""

    root_resolved = custody_root.resolve()
    if rel_path:
        resolved = (root_resolved / Path(rel_path)).resolve()
        if not resolved.is_relative_to(root_resolved):
            raise ValueError(f"custody relative path escapes root: {rel_path!r}")
        return resolved
    candidate = Path(abs_path)
    if not candidate.is_absolute():
        resolved = (root_resolved / candidate).resolve()
        if not resolved.is_relative_to(root_resolved):
            raise ValueError(f"custody relative path escapes root: {abs_path!r}")
        return resolved
    return candidate


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_custody_checksum_manifest(custody_dir: Path) -> Path:
    """Write deterministic SHA-256 checksums for all files in a GI-v0.4 custody bundle."""

    root = custody_dir.resolve()
    files: dict[str, str] = {}
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        rel = path.relative_to(root).as_posix()
        if rel == GI_V04_CUSTODY_CHECKSUMS_FILENAME:
            continue
        files[rel] = _sha256_file(path)
    payload = {
        "schema": GI_V04_CUSTODY_CHECKSUMS_SCHEMA,
        "file_count": len(files),
        "files": files,
        "bundle_sha256": sha256_json(files),
    }
    out_path = root / GI_V04_CUSTODY_CHECKSUMS_FILENAME
    out_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return out_path


def verify_custody_checksum_manifest(custody_dir: Path) -> dict[str, Any]:
    """Verify a restored custody bundle against CUSTODY_SHA256SUMS.json."""

    root = custody_dir.resolve()
    checksums_path = root / GI_V04_CUSTODY_CHECKSUMS_FILENAME
    if not checksums_path.is_file():
        return {
            "verified": False,
            "checked_files": 0,
            "bundle_sha256": None,
            "mismatches": [f"missing {GI_V04_CUSTODY_CHECKSUMS_FILENAME}"],
        }

    data = json.loads(checksums_path.read_text(encoding="utf-8"))
    mismatches: list[str] = []
    if data.get("schema") != GI_V04_CUSTODY_CHECKSUMS_SCHEMA:
        mismatches.append(f"unexpected schema: {data.get('schema')!r}")
    expected_files: dict[str, str] = dict(data.get("files", {}))
    if data.get("bundle_sha256") != sha256_json(expected_files):
        mismatches.append("bundle_sha256 mismatch")

    actual_rels = {
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.is_file() and p.relative_to(root).as_posix() != GI_V04_CUSTODY_CHECKSUMS_FILENAME
    }
    for rel in sorted(expected_files):
        target = root / Path(rel)
        if not target.is_file():
            mismatches.append(f"missing file: {rel}")
            continue
        actual_hash = _sha256_file(target)
        if actual_hash != expected_files[rel]:
            mismatches.append(f"sha256 mismatch: {rel}")
    for extra in sorted(actual_rels - set(expected_files)):
        mismatches.append(f"unexpected extra file: {extra}")

    return {
        "verified": len(mismatches) == 0,
        "checked_files": len(expected_files),
        "bundle_sha256": data.get("bundle_sha256"),
        "mismatches": mismatches,
    }
