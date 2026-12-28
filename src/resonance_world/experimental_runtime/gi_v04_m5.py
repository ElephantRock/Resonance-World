"""GI-v0.4.1 — Abstract Principle Book (M5), Deterministic Baselines & Equivalence Gate.

Implements Stage GI-v0.4.1 from ``docs/gi-v04-design-spec.md`` (offline / zero-GPU):

1. ``M5Principle`` & ``AbstractPrincipleBook`` with full falsifiable lifecycle:
   ``proposed -> source_validated -> active | abstained | suspended``.
   - No single-shot crystallization: requires independent source validation.
   - Proposer cannot self-ratify (``validator_id != proposer_id``).
   - Emits immutable M5 lifecycle events on the versioned GI-v0.4 ``WorldKernel``.
   - Consumes strictly ``PublicEvidenceRecord`` (zero hidden truth / family / root).
2. Clean attribution (``DecisionAttribution``) separating M1 vs M5 responsibility.
3. Deterministic baselines fit strictly on the public source ledger:
   - ``SYMBOLIC_RULE`` (exact local-key M1 lookup + failed-action elimination fallback).
   - ``SYMBOLIC_KEYWORD`` (frozen word-order / bigram / negation features + elimination).
4. ``verify_a8_a9_minus_m5_equivalence`` machine-verifying byte-identical prompt
   digests, routing, evidence order, actions, and cost before any arm merge.
"""

from __future__ import annotations

import copy
import re
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from resonance_world.experimental_runtime import WorldKernel
from resonance_world.experimental_runtime.gi_v04_arena import (
    ArmMemoryState,
    GIV04WorldSpec,
    PublicEvidenceRecord,
    PublicIncidentReport,
    sha256_json,
)

# Frozen prospective mapping from abstract action_class to public executable actions.
ACTION_CLASS_MAP: dict[str, tuple[str, ...]] = {
    "expand_capacity": ("scale_pool",),
    "restrict_concurrency": ("throttle_concurrency",),
    "absorb_miss_burst": ("stale_while_revalidate",),
    "isolate_failing_dependency": ("trip_circuit_breaker",),
}

ACTION_TO_CLASS: dict[str, str] = {
    action: cls for cls, actions in ACTION_CLASS_MAP.items() for action in actions
}

M5_VALID_STATUSES: frozenset[str] = frozenset(
    {"proposed", "source_validated", "active", "abstained", "suspended"}
)

_NEUTRAL_PLACEHOLDER = "[NEUTRAL_CONTEXT_SLOT]"
_NEUTRAL_SLOT_FILLER = (
    "pattern=neutral_unassigned | applies_if=['neutral_unassigned'] | "
    "excluded_if=['neutral_unassigned'] | "
    "observed_examples=['neutral operational telemetry placeholder entry one for length parity.', "
    "'neutral operational telemetry placeholder entry two for length parity.'] | "
    "verified_action=none | failed_actions=[neutral_a, neutral_b, neutral_c] | "
    "predicted=neutral_placeholder_no_effect | "
    "falsifier=neutral_placeholder_no_effect"
)

_OPPOSITE_CUES: dict[str, tuple[str, ...]] = {
    "concurrency_up=>throughput_up,wait_down": ("concurrency_up=>wait_up,throughput_down",),
    "concurrency_up=>wait_up,throughput_down": ("concurrency_up=>throughput_up,wait_down",),
}

_SOURCE_PREFIX_RE = re.compile(
    r"^(?:incident|alert|telemetry|ticket|report|notice|probe)\s+(?:on\s+|for\s+)?(?:svc|src|tgt|adp)-[0-9a-f]+\s*:\s*",
    re.IGNORECASE,
)
_ALIAS_TOKEN_RE = re.compile(r"\b(?:svc|src|tgt|adp)-[0-9a-f]+\b", re.IGNORECASE)


def anonymize_source_symptom(report_text: str) -> str:
    """Strip opaque service-alias headers strictly from a public G1 source report."""

    cleaned = _SOURCE_PREFIX_RE.sub("", report_text.strip())
    cleaned = _ALIAS_TOKEN_RE.sub("<service>", cleaned)
    return " ".join(cleaned.split())

_PRESCRIPTIVE_G2_HINT_TOKENS: tuple[str, ...] = (
    "isolat",
    "shedding",
    "cutting calls",
    "circuit",
    "scale_pool",
    "throttle",
    "revalidate",
)

# Frozen public linguistic feature rules (order-sensitive bigrams & negation pairs).
_BIGRAM_RE = re.compile(r"[a-z0-9]+")


def _normalize_tokens(text: str) -> tuple[str, ...]:
    return tuple(_BIGRAM_RE.findall(text.lower()))


def extract_order_features(text: str) -> frozenset[str]:
    """Extract order-sensitive bigrams, trigrams, and canonical directional cues.

    Designed so bag-of-words-identical causal inversions such as:
      "throughput rose and wait dropped" vs "wait rose and throughput dropped"
    produce strictly disjoint directional features.
    """

    tokens = _normalize_tokens(text)
    feats: set[str] = set()
    # Strip opaque aliases (svc-xxxx, src-xxxx, tgt-xxxx, adp-xxxx) from n-grams
    filtered = [
        t
        for i, t in enumerate(tokens)
        if not (i > 0 and tokens[i - 1] in {"svc", "src", "tgt", "adp"})
        and t not in {"svc", "src", "tgt", "adp"}
    ]
    for i in range(len(filtered) - 1):
        feats.add(f"bi:{filtered[i]}_{filtered[i + 1]}")
    for i in range(len(filtered) - 2):
        feats.add(f"tri:{filtered[i]}_{filtered[i + 1]}_{filtered[i + 2]}")
    # Negation window tags
    for i, t in enumerate(filtered):
        if t in {"not", "no", "never", "without", "zero"} and i + 1 < len(filtered):
            feats.add(f"neg:{filtered[i + 1]}")
    return frozenset(feats)


def _extract_direction_signature(text: str) -> tuple[str, ...]:
    """Extract compact, order-sensitive public pattern cues for M5 compilation."""

    feats = extract_order_features(text)
    cues: list[str] = []
    if "bi:throughput_rose" in feats and "bi:wait_dropped" in feats:
        cues.append("concurrency_up=>throughput_up,wait_down")
    elif "bi:wait_rose" in feats and "bi:throughput_dropped" in feats:
        cues.append("concurrency_up=>wait_up,throughput_down")
    if any(
        k in feats
        for k in (
            "bi:ttl_rollover",
            "bi:ttl_expiry",
            "bi:ttl_expiration",
            "bi:key_expiry",
            "bi:cache_evictions",
            "bi:miss_storm",
            "bi:miss_burst",
        )
    ):
        cues.append("ttl_expiry=>origin_miss_burst")
    if any(
        k in feats
        for k in (
            "bi:100_timeouts",
            "bi:100_timeout",
            "bi:degraded_partner",
            "bi:failing_partner",
            "bi:external_rpc",
            "bi:partner_4",
            "bi:partner_9",
        )
    ):
        cues.append("dependency_stall=>caller_backlog")
    return tuple(cues)


# ---------------------------------------------------------------------------
# 1. Clean Attribution & M5 Principle Contract
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DecisionAttribution:
    """Per-decision attribution preventing double-counting across M1 and M5."""

    used_layer: str
    artifact_id: str | None
    artifact_version: int | None
    executed_action: str
    source_derivation: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class M5Principle:
    """Auditable, falsifiable abstract principle record (never exposes hidden labels)."""

    principle_id: str
    version: int
    scope: str
    parent_version: int | None
    failure_pattern: str
    applies_if: tuple[str, ...]
    excluded_if: tuple[str, ...]
    action_class: str
    predicted_effect: str
    falsifier: str
    proposer_id: str
    validator_id: str | None = None
    status: str = "proposed"
    evidence_refs: tuple[str, ...] = ()
    support_services: tuple[str, ...] = ()
    falsifications: tuple[str, ...] = ()
    falsified_actions: tuple[str, ...] = ()
    observed_symptoms: tuple[str, ...] = ()
    last_verified_gen: int = 1
    failure_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "principle_id": self.principle_id,
            "version": self.version,
            "scope": self.scope,
            "parent_version": self.parent_version,
            "failure_pattern": self.failure_pattern,
            "applies_if": list(self.applies_if),
            "excluded_if": list(self.excluded_if),
            "action_class": self.action_class,
            "predicted_effect": self.predicted_effect,
            "falsifier": self.falsifier,
            "proposer_id": self.proposer_id,
            "validator_id": self.validator_id,
            "status": self.status,
            "evidence_refs": list(self.evidence_refs),
            "support_services": list(self.support_services),
            "falsifications": list(self.falsifications),
            "falsified_actions": list(self.falsified_actions),
            "observed_symptoms": list(self.observed_symptoms),
            "last_verified_gen": self.last_verified_gen,
            "failure_count": self.failure_count,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> M5Principle:
        return cls(
            principle_id=str(data["principle_id"]),
            version=int(data["version"]),
            scope=str(data["scope"]),
            parent_version=(
                int(data["parent_version"]) if data.get("parent_version") is not None else None
            ),
            failure_pattern=str(data["failure_pattern"]),
            applies_if=tuple(str(x) for x in data.get("applies_if", ())),
            excluded_if=tuple(str(x) for x in data.get("excluded_if", ())),
            action_class=str(data["action_class"]),
            predicted_effect=str(data["predicted_effect"]),
            falsifier=str(data["falsifier"]),
            proposer_id=str(data["proposer_id"]),
            validator_id=str(data["validator_id"]) if data.get("validator_id") else None,
            status=str(data.get("status", "proposed")),
            evidence_refs=tuple(str(x) for x in data.get("evidence_refs", ())),
            support_services=tuple(str(x) for x in data.get("support_services", ())),
            falsifications=tuple(str(x) for x in data.get("falsifications", ())),
            falsified_actions=tuple(str(x) for x in data.get("falsified_actions", ())),
            observed_symptoms=tuple(str(x) for x in data.get("observed_symptoms", ())),
            last_verified_gen=int(data.get("last_verified_gen", 1)),
            failure_count=int(data.get("failure_count", 0)),
        )

    def matches_report(self, report: PublicIncidentReport) -> bool:
        """Check whether this principle's public trigger matches ``report``."""

        cues = set(_extract_direction_signature(report.report_text))
        if not self.applies_if:
            return False
        if not all(cond in cues for cond in self.applies_if):
            return False
        if any(excl in cues for excl in self.excluded_if):
            return False
        return True

    def resolve_action(self, allowed_actions: Sequence[str]) -> str | None:
        candidates = ACTION_CLASS_MAP.get(self.action_class, ())
        for cand in candidates:
            if cand in allowed_actions:
                return cand
        return None


class AbstractPrincipleBook:
    """Lifecycle-managed registry of M5 principles with strict anti-self-ratification."""

    def __init__(
        self,
        *,
        min_independent_support: int = 2,
        suspend_failure_threshold: int = 1,
    ) -> None:
        if min_independent_support < 1:
            raise ValueError("min_independent_support must be >= 1")
        if suspend_failure_threshold < 1:
            raise ValueError("suspend_failure_threshold must be >= 1")
        self._min_independent_support = min_independent_support
        self._suspend_failure_threshold = suspend_failure_threshold
        self._principles: dict[str, M5Principle] = {}
        self._proposer_services: dict[str, set[str]] = {}

    @property
    def principles(self) -> tuple[M5Principle, ...]:
        return tuple(self._principles[k] for k in sorted(self._principles))

    def to_list(self) -> list[dict[str, Any]]:
        return [p.to_dict() for p in self.principles]

    @classmethod
    def from_list(
        cls,
        items: Sequence[Mapping[str, Any]],
        *,
        min_independent_support: int = 2,
        suspend_failure_threshold: int = 1,
    ) -> AbstractPrincipleBook:
        book = cls(
            min_independent_support=min_independent_support,
            suspend_failure_threshold=suspend_failure_threshold,
        )
        for raw in items:
            p = M5Principle.from_dict(raw)
            book._principles[p.principle_id] = p
            book._proposer_services[p.principle_id] = set()
        return book

    def propose(
        self,
        *,
        principle_id: str,
        scope: str,
        failure_pattern: str,
        applies_if: Sequence[str],
        excluded_if: Sequence[str],
        action_class: str,
        predicted_effect: str,
        falsifier: str,
        proposer_id: str,
        evidence_ref: str,
        service_alias: str,
        generation: int,
        parent_version: int | None = None,
    ) -> M5Principle:
        """Create a new principle strictly in ``proposed`` state (no single-shot activation)."""

        if action_class not in ACTION_CLASS_MAP:
            raise ValueError(f"unknown action_class: {action_class!r}")
        if principle_id in self._principles:
            raise ValueError(f"principle_id already exists: {principle_id!r}")
        principle = M5Principle(
            principle_id=principle_id,
            version=(parent_version + 1) if parent_version is not None else 1,
            scope=scope,
            parent_version=parent_version,
            failure_pattern=failure_pattern,
            applies_if=tuple(applies_if),
            excluded_if=tuple(excluded_if),
            action_class=action_class,
            predicted_effect=predicted_effect,
            falsifier=falsifier,
            proposer_id=proposer_id,
            validator_id=None,
            status="proposed",
            evidence_refs=(evidence_ref,),
            support_services=(service_alias,),
            falsifications=(),
            last_verified_gen=generation,
            failure_count=0,
        )
        self._principles[principle_id] = principle
        self._proposer_services[principle_id] = {service_alias}
        return principle

    def validate(
        self,
        principle_id: str,
        *,
        validator_id: str,
        evidence_ref: str,
        service_alias: str,
        succeeded: bool,
        generation: int,
        is_paraphrase_of_existing: bool = False,
    ) -> M5Principle:
        """Independently validate or falsify a principle.

        Enforces:
        - Proposer cannot self-ratify (``validator_id != proposer_id``).
        - Paraphrases of an already-counted incident do not inflate independent support.
        - Single observation stays ``proposed`` or ``source_validated``, never ``active``
          unless ``len(distinct_support_services) >= min_independent_support``.
        """

        p = self._principles[principle_id]
        if validator_id == p.proposer_id:
            raise ValueError("proposer cannot self-ratify an M5 principle")

        p.validator_id = validator_id
        p.last_verified_gen = generation
        if evidence_ref not in p.evidence_refs:
            p.evidence_refs = (*p.evidence_refs, evidence_ref)

        if not succeeded:
            if service_alias not in p.falsifications:
                p.falsifications = (*p.falsifications, service_alias)
            p.failure_count += 1
            p.status = "abstained" if p.status in ("proposed", "source_validated") else "suspended"
            return p

        if not is_paraphrase_of_existing and service_alias not in p.support_services:
            p.support_services = (*p.support_services, service_alias)

        if p.falsifications:
            p.status = "abstained"
        elif len(p.support_services) >= self._min_independent_support:
            p.status = "active"
        else:
            p.status = "source_validated"
        return p

    def finalize_insufficient_evidence(self, principle_id: str) -> M5Principle:
        """Explicitly mark any un-activated principle as ``abstained``."""

        p = self._principles[principle_id]
        if p.status in ("proposed", "source_validated"):
            p.status = "abstained"
        return p

    def record_execution_outcome(
        self,
        principle_id: str,
        *,
        service_alias: str,
        succeeded: bool,
        generation: int,
    ) -> M5Principle:
        """Attribute a runtime outcome solely to the active principle used."""

        p = self._principles[principle_id]
        p.last_verified_gen = generation
        if not succeeded:
            p.failure_count += 1
            if service_alias not in p.falsifications:
                p.falsifications = (*p.falsifications, service_alias)
            if p.failure_count >= self._suspend_failure_threshold:
                p.status = "suspended"
        return p

    def match_active(self, report: PublicIncidentReport) -> M5Principle | None:
        """Return the highest-support active principle matching ``report``, or ``None``."""

        matches = [
            p
            for p in self.principles
            if p.status == "active"
            and p.matches_report(report)
            and p.resolve_action(report.allowed_actions) is not None
        ]
        if not matches:
            return None
        matches.sort(key=lambda x: (-len(x.support_services), -x.last_verified_gen, x.principle_id))
        return matches[0]


def emit_m5_event(
    kernel: WorldKernel,
    principle: M5Principle,
    *,
    kind: str,
) -> None:
    """Record an immutable M5 lifecycle transition onto the GI-v0.4 kernel."""

    if kind not in {
        "m5_principle_proposed",
        "m5_principle_validated",
        "m5_principle_suspended",
    }:
        raise ValueError(f"unsupported M5 event kind: {kind!r}")
    kernel.emit(
        kind,
        {
            "principle_id": principle.principle_id,
            "version": principle.version,
            "status": principle.status,
            "action_class": principle.action_class,
        },
        source="kernel",
    )


def extract_m5_from_public_ledger(
    source_ledger: Sequence[PublicEvidenceRecord],
    *,
    min_independent_support: int = 2,
    proposer_id: str = "m5-compiler-g1",
    validator_id: str = "m5-validator-g2",
) -> AbstractPrincipleBook:
    """Compile an ``AbstractPrincipleBook`` strictly from authorized public evidence.

    Never inspects hidden causal families, roots, or optimal actions.
    Uses binary ``succeeded`` outcomes and order-sensitive public cues only.
    """

    book = AbstractPrincipleBook(min_independent_support=min_independent_support)
    g1_successes: dict[str, list[PublicEvidenceRecord]] = defaultdict(list)
    g1_failures: dict[str, list[PublicEvidenceRecord]] = defaultdict(list)
    g2_records_by_cue: dict[str, list[PublicEvidenceRecord]] = defaultdict(list)
    failed_actions_by_cue: dict[str, set[str]] = defaultdict(set)

    for rec in source_ledger:
        cues = _extract_direction_signature(rec.report_text)
        if not rec.succeeded:
            for cue in cues:
                failed_actions_by_cue[cue].add(rec.chosen_action)
            if rec.generation == 1:
                for cue in cues:
                    g1_failures[cue].append(rec)
            elif rec.generation >= 2:
                for cue in cues:
                    g2_records_by_cue[cue].append(rec)
            continue
        if rec.generation == 1:
            for cue in cues:
                g1_successes[cue].append(rec)
        else:
            for cue in cues:
                g2_records_by_cue[cue].append(rec)

    # Proposals are frozen strictly from Generation-1 public records so no principle
    # can ever be proposed and validated purely from Generation-2, and validation
    # requires strictly Generation-2+ independent records (never Gen-1 alone).
    idx = 0
    for cue in sorted(g1_successes):
        g1_recs = g1_successes[cue]
        actions_seen = Counter(r.chosen_action for r in g1_recs)
        if len(actions_seen) > 1:
            dominant_action = sorted(actions_seen.keys())[0]
            first = g1_recs[0]
            pid = f"p-{idx:04d}"
            idx += 1
            book.propose(
                principle_id=pid,
                scope="global",
                failure_pattern=cue,
                applies_if=(cue,),
                excluded_if=(),
                action_class=ACTION_TO_CLASS[dominant_action],
                predicted_effect=f"{dominant_action} yields succeeded=True",
                falsifier=f"{dominant_action} yields succeeded=False on matching cue",
                proposer_id=proposer_id,
                evidence_ref=f"seq:{first.seq}",
                service_alias=first.service_alias,
                generation=first.generation,
            )
            book.finalize_insufficient_evidence(pid)
            continue

        chosen_action = g1_recs[0].chosen_action
        first = g1_recs[0]
        pid = f"p-{idx:04d}"
        idx += 1
        principle = book.propose(
            principle_id=pid,
            scope="global",
            failure_pattern=cue,
            applies_if=(cue,),
            excluded_if=_OPPOSITE_CUES.get(cue, ()),
            action_class=ACTION_TO_CLASS[chosen_action],
            predicted_effect=f"{chosen_action} yields succeeded=True",
            falsifier=f"{chosen_action} yields succeeded=False on matching cue",
            proposer_id=proposer_id,
            evidence_ref=f"seq:{first.seq}",
            service_alias=first.service_alias,
            generation=first.generation,
        )
        principle.falsified_actions = tuple(
            sorted(a for a in failed_actions_by_cue.get(cue, set()) if a != chosen_action)
        )
        supporting_symptoms: set[str] = {anonymize_source_symptom(first.report_text)}
        # Record any Gen-1 matching-action failures as explicit falsifications.
        for rec in g1_failures.get(cue, []):
            if rec.chosen_action == chosen_action:
                book.validate(
                    pid,
                    validator_id=validator_id,
                    evidence_ref=f"seq:{rec.seq}",
                    service_alias=rec.service_alias,
                    succeeded=False,
                    generation=rec.generation,
                    is_paraphrase_of_existing=(rec.service_alias == first.service_alias),
                )
        # Validate strictly with independent Generation-2+ records sharing the same cue.
        for rec in g2_records_by_cue.get(cue, []):
            is_dup = rec.service_alias == first.service_alias
            if not rec.succeeded and rec.chosen_action == chosen_action:
                book.validate(
                    pid,
                    validator_id=validator_id,
                    evidence_ref=f"seq:{rec.seq}",
                    service_alias=rec.service_alias,
                    succeeded=False,
                    generation=rec.generation,
                    is_paraphrase_of_existing=is_dup,
                )
            elif rec.succeeded and rec.chosen_action == chosen_action:
                supporting_symptoms.add(anonymize_source_symptom(rec.report_text))
                book.validate(
                    pid,
                    validator_id=validator_id,
                    evidence_ref=f"seq:{rec.seq}",
                    service_alias=rec.service_alias,
                    succeeded=True,
                    generation=rec.generation,
                    is_paraphrase_of_existing=is_dup,
                )
            elif rec.succeeded and rec.chosen_action != chosen_action:
                book.validate(
                    pid,
                    validator_id=validator_id,
                    evidence_ref=f"seq:{rec.seq}",
                    service_alias=rec.service_alias,
                    succeeded=False,
                    generation=rec.generation,
                    is_paraphrase_of_existing=is_dup,
                )
        principle.observed_symptoms = tuple(sorted(s for s in supporting_symptoms if s))
        book.finalize_insufficient_evidence(pid)

    return book


# ---------------------------------------------------------------------------
# 2. Deterministic Baselines: SYMBOLIC_RULE & SYMBOLIC_KEYWORD
# ---------------------------------------------------------------------------


def _failed_actions_for_alias(
    public_ledger: Sequence[Mapping[str, Any]],
    service_alias: str,
) -> set[str]:
    return {
        str(rec["chosen_action"])
        for rec in public_ledger
        if rec.get("service_alias") == service_alias and not bool(rec.get("succeeded", False))
    }


class SymbolicRuleV04Policy:
    """Zero-LLM exact local-key lookup (M1) with non-trivial elimination fallback."""

    def __init__(self) -> None:
        self.total_decisions = 0
        self.rule_hits = 0

    @property
    def coverage_ratio(self) -> float:
        if self.total_decisions == 0:
            return 0.0
        return self.rule_hits / self.total_decisions

    def decide(
        self,
        report: PublicIncidentReport,
        memory: ArmMemoryState,
    ) -> tuple[str, str, int]:
        self.total_decisions += 1
        if report.service_alias in memory.local_rules:
            action = memory.local_rules[report.service_alias]
            if action in report.allowed_actions:
                self.rule_hits += 1
                return action, "system1_rule", 0
        # Legitimate non-trivial fallback: eliminate previously failed actions on this alias
        failed = _failed_actions_for_alias(memory.public_ledger, report.service_alias)
        for cand in report.allowed_actions:
            if cand not in failed:
                return cand, "symbolic_fallback_elimination", 0
        return report.allowed_actions[0], "symbolic_fallback_default", 0


class SymbolicKeywordV04Policy:
    """Zero-LLM baseline using frozen word-order/bigram/negation features + elimination."""

    def decide(
        self,
        report: PublicIncidentReport,
        memory: ArmMemoryState,
    ) -> tuple[str, str, int]:
        # First honor exact verified M1 rule if present
        if report.service_alias in memory.local_rules:
            action = memory.local_rules[report.service_alias]
            if action in report.allowed_actions:
                return action, "system1_rule", 0

        target_feats = extract_order_features(report.report_text)
        failed_on_alias = _failed_actions_for_alias(memory.public_ledger, report.service_alias)

        action_scores: dict[str, int] = dict.fromkeys(report.allowed_actions, 0)
        for rec in memory.public_ledger:
            act = str(rec.get("chosen_action", ""))
            if act not in action_scores:
                continue
            rec_feats = extract_order_features(str(rec.get("report_text", "")))
            overlap = len(target_feats & rec_feats)
            if overlap == 0:
                continue
            if bool(rec.get("succeeded", False)):
                action_scores[act] += overlap * 2
            else:
                action_scores[act] -= overlap

        candidates = [a for a in report.allowed_actions if a not in failed_on_alias]
        if not candidates:
            candidates = list(report.allowed_actions)
        best = max(candidates, key=lambda a: (action_scores[a], -report.allowed_actions.index(a)))
        return best, "symbolic_keyword_order", 0


def m5_hybrid_decision_fn(
    report: PublicIncidentReport,
    memory: ArmMemoryState,
) -> tuple[str, str, int]:
    """Hybrid decision function: M1 local rule -> active M5 principle -> fallback."""

    if report.service_alias in memory.local_rules:
        act = memory.local_rules[report.service_alias]
        if act in report.allowed_actions:
            return act, "system1_rule", 0

    if memory.m5_principles:
        book = AbstractPrincipleBook.from_list(memory.m5_principles, min_independent_support=1)
        matched = book.match_active(report)
        if matched is not None:
            resolved = matched.resolve_action(report.allowed_actions)
            if resolved is not None:
                return resolved, f"m5_principle:{matched.principle_id}:v{matched.version}", 0

    # Fallback when no M1 rule and no active M5 principle matches (would invoke System 2)
    failed = _failed_actions_for_alias(memory.public_ledger, report.service_alias)
    for cand in report.allowed_actions:
        if cand not in failed:
            return cand, "system2_mock", 1
    return report.allowed_actions[0], "system2_mock", 1


# ---------------------------------------------------------------------------
# 3. A8_ISOLATED_LAWS vs. A9_MINUS_M5 Equivalence Gate
# ---------------------------------------------------------------------------


def build_neutral_m5_slot(length: int) -> list[dict[str, Any]]:
    """Build equal-length neutral placeholder content for ``A9_MINUS_M5`` ablation."""

    return [
        {
            "slot": _NEUTRAL_PLACEHOLDER,
            "status": "neutral_slot",
            "index": i,
            "filler": _NEUTRAL_SLOT_FILLER,
        }
        for i in range(length)
    ]


def _canonical_decision_view(
    report: PublicIncidentReport,
    memory: ArmMemoryState,
    *,
    strip_neutral_slot: bool = False,
) -> dict[str, Any]:
    principles = (
        []
        if (
            strip_neutral_slot
            and all(p.get("slot") == _NEUTRAL_PLACEHOLDER for p in memory.m5_principles)
        )
        else memory.m5_principles
    )
    return {
        "report": report.to_public_dict(),
        "local_rules": dict(sorted(memory.local_rules.items())),
        "ledger_order": [
            (r["seq"], r["case_id"], r["chosen_action"], r["succeeded"])
            for r in memory.public_ledger
        ],
        "effective_m5": principles,
        "router_policy": memory.router_stats.get("policy", ""),
    }


def verify_a8_a9_minus_m5_equivalence(
    *,
    cases: Sequence[PublicIncidentReport],
    a8_memory: ArmMemoryState,
    a9_minus_m5_memory: ArmMemoryState,
    prompt_digest_fn: Any = None,
) -> dict[str, Any]:
    """Machine-verify whether ``A8_ISOLATED_LAWS`` and ``A9_MINUS_M5`` are truly equivalent.

    Checks visible state (including neutral slots), evidence order, routing policy,
    rendered prompt digest (when ``prompt_digest_fn`` is supplied), chosen action,
    and call count across every case.
    """

    mismatches: list[str] = []
    a8_policy = SymbolicRuleV04Policy()
    a9_policy = SymbolicRuleV04Policy()

    for case in cases:
        mem_a8 = ArmMemoryState.from_dict(copy.deepcopy(a8_memory.to_dict()))
        mem_a9 = ArmMemoryState.from_dict(copy.deepcopy(a9_minus_m5_memory.to_dict()))
        view_a8 = _canonical_decision_view(case, mem_a8, strip_neutral_slot=False)
        view_a9 = _canonical_decision_view(case, mem_a9, strip_neutral_slot=False)
        if sha256_json(view_a8) != sha256_json(view_a9):
            mismatches.append(f"{case.case_id}: visible state, neutral slot, or routing diverged")

        if prompt_digest_fn is not None:
            d_a8 = prompt_digest_fn("A8_ISOLATED_LAWS", case, mem_a8)
            d_a9 = prompt_digest_fn("A9_MINUS_M5", case, mem_a9)
            if d_a8 != d_a9:
                mismatches.append(
                    f"{case.case_id}: rendered prompt digest diverged ({d_a8[:12]} != {d_a9[:12]})"
                )

        act_a8, layer_a8, calls_a8 = a8_policy.decide(case, mem_a8)
        act_a9, layer_a9, calls_a9 = a9_policy.decide(case, mem_a9)
        if (act_a8, layer_a8, calls_a8) != (act_a9, layer_a9, calls_a9):
            mismatches.append(
                f"{case.case_id}: decision mismatch "
                f"({(act_a8, layer_a8, calls_a8)} != {(act_a9, layer_a9, calls_a9)})"
            )

    return {
        "equivalent": len(mismatches) == 0,
        "checked_cases": len(cases),
        "mismatches": mismatches,
    }


def verify_g2_lexical_disjointness(world: GIV04WorldSpec) -> dict[str, Any]:
    """Verify G2 target reports share zero order-features with G1 source & have no action hints.

    Ensures held-out G2 distributed telemetry cannot be solved by surface n-gram
    matching (``SYMBOLIC_KEYWORD``) and does not inject prescriptive pretraining-prior
    hints (e.g., ``isolating/shedding/cutting``) into ``probe-summary``.
    """

    source_features: set[str] = set()
    for src in world.source_cases:
        source_features.update(extract_order_features(src.report_text))

    violations: list[str] = []
    checked_g2 = 0
    for case in world.transfer_cases:
        if case.schema_level != "G2":
            continue
        checked_g2 += 1
        g2_feats = extract_order_features(case.report_text)
        overlap = sorted(g2_feats & source_features)
        if overlap:
            violations.append(f"{case.case_id}: shared G1/G2 order features {overlap}")
        low = case.report_text.lower()
        for hint in _PRESCRIPTIVE_G2_HINT_TOKENS:
            if hint in low:
                violations.append(f"{case.case_id}: prescriptive hint token {hint!r} in G2 text")

    return {
        "passed": len(violations) == 0,
        "checked_g2_cases": checked_g2,
        "violations": violations,
    }
