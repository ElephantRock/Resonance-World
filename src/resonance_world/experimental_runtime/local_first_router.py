"""Hybrid Local-First Escalation Router unifying AgentPassport & W9 Criticality Pricing.

Implements Use Case 4 from ``docs/practical-applications.md`` by connecting
three previously independent verified assets inside ``Resonance-World``:

1. **Layer-1 Deterministic Offload** (``M1`` verified local rule + symptom-drift guard):
   Zero-LLM routing when a verified rule matches and has not drifted or suspended.
2. **Evidence-Backed ``AgentPassport`` Profiles** (``resonance_world.protocol``):
   Selects local vs. cloud executors strictly from audited capability vectors,
   sample sizes, malformed rates, and calibrated reasoning budgets (``RB=0``).
3. **W9 ``calibrated_criticality_pricing``** (``resonance_world.w9_criticality``):
   Evaluates conservative marginal failure loss (``MarginalSourceCostEstimate``
   against ``SourceCostBudgetRule``) to route routine/standard tasks to ``$0.00``
   local models while escalating high-criticality or low-confidence tasks to
   cloud frontier models under a hard spend cap.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from resonance_world.protocol import AgentPassport, CapabilityScore, EvidenceRef, Metric
from resonance_world.w9_criticality import (
    DEFAULT_CONSERVATIVE_Z,
    MarginalSourceCostEstimate,
    SourceCostBudgetRule,
)

VALID_TIERS: frozenset[str] = frozenset({"local_llm", "cloud_llm"})


def _sha256_json(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _passport_metric(passport: AgentPassport, name: str, default: float) -> float:
    for group in (
        passport.calibration_metrics,
        passport.adaptation_metrics,
        passport.specialization_metrics,
        passport.collaboration_metrics,
    ):
        for m in group:
            if m.name == name:
                return float(m.value)
    return default


def _passport_capability(
    passport: AgentPassport,
    domain: str,
) -> tuple[float, int, str]:
    """Return ``(score, sample_size, source_label)`` for ``domain`` from an AgentPassport."""

    for cap in passport.capability_vector:
        if cap.name == domain:
            return float(cap.score), int(cap.sample_size), f"capability:{domain}"
    if passport.portable_capability_score is not None:
        return (
            float(passport.portable_capability_score),
            int(passport.completed_tasks),
            "portable_capability_score",
        )
    return float(passport.success_rate), int(passport.completed_tasks), "success_rate"


@dataclass(frozen=True, slots=True)
class ModelRouteProfile:
    """Binds a verified ``AgentPassport`` to operational routing tier and cost metadata."""

    passport: AgentPassport
    tier: str  # "local_llm" or "cloud_llm"
    cost_per_call_usd: float
    reasoning_budget_tokens: int = 0
    enabled: bool = True

    def __post_init__(self) -> None:
        if self.tier not in VALID_TIERS:
            raise ValueError(f"unsupported routing tier: {self.tier!r}")
        if self.cost_per_call_usd < 0.0:
            raise ValueError("cost_per_call_usd must be non-negative")
        if self.reasoning_budget_tokens < 0:
            raise ValueError("reasoning_budget_tokens must be >= 0")

    @property
    def agent_id(self) -> str:
        return self.passport.agent_id

    @property
    def passport_sha256(self) -> str:
        return hashlib.sha256(self.passport.canonical_bytes()).hexdigest()


@dataclass(frozen=True, slots=True)
class RoutingTaskRequest:
    """Incoming operational task submitted to the hybrid router."""

    task_id: str
    capability_domain: str
    criticality: float  # [0.0, 1.0] operational blast-radius weight
    system1_rule_matched: bool = False
    symptom_drifted: bool = False
    rule_suspended: bool = False
    estimated_failure_loss_pp: float | None = None
    failure_loss_se_pp: float = 0.25
    evidence_refs: tuple[str, ...] = ("router:public_telemetry",)

    def __post_init__(self) -> None:
        if not self.task_id:
            raise ValueError("task_id must be non-empty")
        if not self.capability_domain:
            raise ValueError("capability_domain must be non-empty")
        if not 0.0 <= self.criticality <= 1.0:
            raise ValueError("criticality must lie in [0.0, 1.0]")
        if self.failure_loss_se_pp < 0.0:
            raise ValueError("failure_loss_se_pp must be non-negative")


@dataclass(frozen=True, slots=True)
class RouterPolicyConfig:
    """Calibrated policy thresholds combining passport floors with W9 source-cost budgets."""

    min_local_capability: float = 0.70
    min_capability_sample_size: int = 12
    max_malformed_rate: float = 0.05
    force_cloud_criticality_threshold: float = 0.85
    w9_budget_rule: SourceCostBudgetRule = SourceCostBudgetRule(
        max_budget_pp=2.0,
        conservative_z=DEFAULT_CONSERVATIVE_Z,
    )
    cloud_spend_cap_usd: float = 5.0
    require_passport_evidence_refs: bool = True
    allow_local_fallback_on_spend_cap: bool = True


@dataclass(frozen=True, slots=True)
class RoutingDecisionReceipt:
    """Immutable, hashable audit receipt emitted for every routed task."""

    decision_id: str
    task_id: str
    capability_domain: str
    criticality: float
    selected_tier: str  # "system1_deterministic" | "local_llm" | "cloud_llm"
    selected_agent_id: str
    passport_sha256: str | None
    reasoning_budget_tokens: int
    capability_score_used: float
    capability_source: str
    w9_budget_cost_pp: float
    w9_budget_allowed: bool
    estimated_cost_usd: float
    escalated: bool
    degraded_spend_cap_fallback: bool
    reason: str
    receipt_sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision_id": self.decision_id,
            "task_id": self.task_id,
            "capability_domain": self.capability_domain,
            "criticality": self.criticality,
            "selected_tier": self.selected_tier,
            "selected_agent_id": self.selected_agent_id,
            "passport_sha256": self.passport_sha256,
            "reasoning_budget_tokens": self.reasoning_budget_tokens,
            "capability_score_used": round(self.capability_score_used, 6),
            "capability_source": self.capability_source,
            "w9_budget_cost_pp": round(self.w9_budget_cost_pp, 6),
            "w9_budget_allowed": self.w9_budget_allowed,
            "estimated_cost_usd": round(self.estimated_cost_usd, 6),
            "escalated": self.escalated,
            "degraded_spend_cap_fallback": self.degraded_spend_cap_fallback,
            "reason": self.reason,
            "receipt_sha256": self.receipt_sha256,
        }


class LocalFirstEscalationRouter:
    """Auditable 3-tier router: System-1 deterministic -> Local LLM (RB=0) -> Cloud LLM."""

    def __init__(
        self,
        *,
        profiles: Sequence[ModelRouteProfile],
        policy: RouterPolicyConfig | None = None,
        source_field_id: str = "resonance-ops-field",
    ) -> None:
        if not profiles:
            raise ValueError("profiles must contain at least one ModelRouteProfile")
        agent_ids = [p.agent_id for p in profiles]
        if len(agent_ids) != len(set(agent_ids)):
            raise ValueError("profile agent_ids must be unique")
        self._profiles: tuple[ModelRouteProfile, ...] = tuple(profiles)
        self._policy = policy or RouterPolicyConfig()
        self._source_field_id = source_field_id
        self._receipts: list[RoutingDecisionReceipt] = []
        self._cloud_spend_usd: float = 0.0

    def _is_profile_eligible(
        self, profile: ModelRouteProfile, domain: str
    ) -> tuple[bool, float, int, str, str]:
        if not profile.enabled:
            return False, 0.0, 0, "disabled", "profile_disabled"
        if self._policy.require_passport_evidence_refs and not profile.passport.evidence_refs:
            return False, 0.0, 0, "missing_evidence", "missing_passport_evidence_refs"
        malformed = _passport_metric(profile.passport, "malformed_rate", 0.0)
        if malformed > self._policy.max_malformed_rate + 1e-12:
            return False, 0.0, 0, "malformed_guard", f"malformed_rate={malformed:.4f}"
        score, sample_n, src = _passport_capability(profile.passport, domain)
        if sample_n < self._policy.min_capability_sample_size:
            return False, score, sample_n, src, f"insufficient_samples={sample_n}"
        return True, score, sample_n, src, "eligible"

    def _rank_candidates(
        self,
        tier: str,
        domain: str,
    ) -> list[tuple[ModelRouteProfile, float, str]]:
        ranked: list[tuple[tuple[float, float, float, str], ModelRouteProfile, float, str]] = []
        for prof in self._profiles:
            if prof.tier != tier:
                continue
            ok, score, _n, src, _why = self._is_profile_eligible(prof, domain)
            if not ok:
                continue
            eff = _passport_metric(prof.passport, "successes_per_1k_output_tokens", 0.0)
            lat = _passport_metric(prof.passport, "median_latency_ms", 1000.0)
            # Highest capability first, then efficiency, then lower latency, then agent_id tie-break
            sort_key = (-score, -eff, lat, prof.agent_id)
            ranked.append((sort_key, prof, score, src))
        ranked.sort(key=lambda item: item[0])
        return [(prof, score, src) for _, prof, score, src in ranked]

    def _w9_marginal_risk_estimate(
        self,
        *,
        task: RoutingTaskRequest,
        local_profile: ModelRouteProfile,
        local_capability: float,
        best_cloud_capability: float | None,
    ) -> MarginalSourceCostEstimate:
        """Compute W9 conservative source-loss risk (pp) of running locally vs. cloud."""

        if task.estimated_failure_loss_pp is not None:
            raw_loss_pp = float(task.estimated_failure_loss_pp)
        else:
            ref_cap = (
                max(local_capability, best_cloud_capability)
                if best_cloud_capability is not None
                else 1.0
            )
            capability_gap = max(0.0, ref_cap - local_capability)
            # Scale capability gap by task criticality in percentage points (0..100)
            raw_loss_pp = round(task.criticality * capability_gap * 100.0, 6)

        return MarginalSourceCostEstimate(
            source_field_id=self._source_field_id,
            agent_id=local_profile.agent_id,
            already_unavailable_agent_ids=frozenset(),
            estimated_loss_pp=raw_loss_pp,
            standard_error_pp=task.failure_loss_se_pp,
            evidence_refs=task.evidence_refs,
            conservative_z=self._policy.w9_budget_rule.conservative_z,
        )

    def _emit_receipt(self, payload: Mapping[str, Any]) -> RoutingDecisionReceipt:
        digest = _sha256_json(payload)
        rec = RoutingDecisionReceipt(
            decision_id=str(payload["decision_id"]),
            task_id=str(payload["task_id"]),
            capability_domain=str(payload["capability_domain"]),
            criticality=float(payload["criticality"]),
            selected_tier=str(payload["selected_tier"]),
            selected_agent_id=str(payload["selected_agent_id"]),
            passport_sha256=(
                str(payload["passport_sha256"]) if payload["passport_sha256"] is not None else None
            ),
            reasoning_budget_tokens=int(payload["reasoning_budget_tokens"]),
            capability_score_used=float(payload["capability_score_used"]),
            capability_source=str(payload["capability_source"]),
            w9_budget_cost_pp=float(payload["w9_budget_cost_pp"]),
            w9_budget_allowed=bool(payload["w9_budget_allowed"]),
            estimated_cost_usd=float(payload["estimated_cost_usd"]),
            escalated=bool(payload["escalated"]),
            degraded_spend_cap_fallback=bool(payload["degraded_spend_cap_fallback"]),
            reason=str(payload["reason"]),
            receipt_sha256=digest,
        )
        self._receipts.append(rec)
        return rec

    def route(self, task: RoutingTaskRequest) -> RoutingDecisionReceipt:
        """Route one task across Layer-1 System 1, Local LLM, or Cloud LLM."""

        decision_id = f"route:{len(self._receipts):06d}:{task.task_id}"

        # Tier 0: Deterministic System-1 offload when verified rule matches cleanly
        if task.system1_rule_matched and not task.symptom_drifted and not task.rule_suspended:
            return self._emit_receipt(
                {
                    "decision_id": decision_id,
                    "task_id": task.task_id,
                    "capability_domain": task.capability_domain,
                    "criticality": task.criticality,
                    "selected_tier": "system1_deterministic",
                    "selected_agent_id": "system1_m1_rule",
                    "passport_sha256": None,
                    "reasoning_budget_tokens": 0,
                    "capability_score_used": 1.0,
                    "capability_source": "verified_local_m1_rule",
                    "w9_budget_cost_pp": 0.0,
                    "w9_budget_allowed": True,
                    "estimated_cost_usd": 0.0,
                    "escalated": False,
                    "degraded_spend_cap_fallback": False,
                    "reason": "system1_m1_offload",
                }
            )

        local_cands = self._rank_candidates("local_llm", task.capability_domain)
        cloud_cands = self._rank_candidates("cloud_llm", task.capability_domain)
        best_cloud_cap = cloud_cands[0][1] if cloud_cands else None

        # Evaluate local-first eligibility + W9 conservative source-loss pricing
        escalation_reason = "no_eligible_local_profile"
        best_local_w9_cost = 0.0
        w9_allowed = False

        if local_cands:
            local_prof, local_cap, local_src = local_cands[0]
            w9_est = self._w9_marginal_risk_estimate(
                task=task,
                local_profile=local_prof,
                local_capability=local_cap,
                best_cloud_capability=best_cloud_cap,
            )
            best_local_w9_cost = w9_est.budget_cost_pp
            w9_allowed = self._policy.w9_budget_rule.allows(
                current_budget_pp=0.0, estimate=w9_est
            )
            crit_ok = task.criticality < self._policy.force_cloud_criticality_threshold
            cap_ok = local_cap >= self._policy.min_local_capability

            if crit_ok and cap_ok and w9_allowed:
                return self._emit_receipt(
                    {
                        "decision_id": decision_id,
                        "task_id": task.task_id,
                        "capability_domain": task.capability_domain,
                        "criticality": task.criticality,
                        "selected_tier": "local_llm",
                        "selected_agent_id": local_prof.agent_id,
                        "passport_sha256": local_prof.passport_sha256,
                        "reasoning_budget_tokens": local_prof.reasoning_budget_tokens,
                        "capability_score_used": local_cap,
                        "capability_source": local_src,
                        "w9_budget_cost_pp": best_local_w9_cost,
                        "w9_budget_allowed": True,
                        "estimated_cost_usd": local_prof.cost_per_call_usd,
                        "escalated": False,
                        "degraded_spend_cap_fallback": False,
                        "reason": "local_first_within_w9_budget",
                    }
                )
            reasons: list[str] = []
            if not crit_ok:
                reasons.append("high_criticality")
            if not cap_ok:
                reasons.append("below_local_capability_floor")
            if not w9_allowed:
                reasons.append("exceeds_w9_source_cost_budget")
            escalation_reason = "+".join(reasons)

        # Escalate to Cloud Frontier within hard spend cap
        cloud_cap_exhausted = False
        if cloud_cands:
            cloud_prof, cloud_cap, cloud_src = cloud_cands[0]
            if (
                self._cloud_spend_usd + cloud_prof.cost_per_call_usd
                <= self._policy.cloud_spend_cap_usd + 1e-12
            ):
                self._cloud_spend_usd = round(
                    self._cloud_spend_usd + cloud_prof.cost_per_call_usd, 6
                )
                return self._emit_receipt(
                    {
                        "decision_id": decision_id,
                        "task_id": task.task_id,
                        "capability_domain": task.capability_domain,
                        "criticality": task.criticality,
                        "selected_tier": "cloud_llm",
                        "selected_agent_id": cloud_prof.agent_id,
                        "passport_sha256": cloud_prof.passport_sha256,
                        "reasoning_budget_tokens": cloud_prof.reasoning_budget_tokens,
                        "capability_score_used": cloud_cap,
                        "capability_source": cloud_src,
                        "w9_budget_cost_pp": best_local_w9_cost,
                        "w9_budget_allowed": w9_allowed,
                        "estimated_cost_usd": cloud_prof.cost_per_call_usd,
                        "escalated": True,
                        "degraded_spend_cap_fallback": False,
                        "reason": f"escalated_to_cloud:{escalation_reason}",
                    }
                )
            cloud_cap_exhausted = True
            escalation_reason = f"cloud_spend_cap_exhausted({escalation_reason})"

        # Bounded fail-safe fallback when cloud is unavailable or spend cap exhausted
        if local_cands and self._policy.allow_local_fallback_on_spend_cap:
            local_prof, local_cap, local_src = local_cands[0]
            fallback_reason = (
                f"degraded_local_fallback:{escalation_reason}"
                if cloud_cap_exhausted
                else f"local_fallback_no_cloud_profile:{escalation_reason}"
            )
            return self._emit_receipt(
                {
                    "decision_id": decision_id,
                    "task_id": task.task_id,
                    "capability_domain": task.capability_domain,
                    "criticality": task.criticality,
                    "selected_tier": "local_llm",
                    "selected_agent_id": local_prof.agent_id,
                    "passport_sha256": local_prof.passport_sha256,
                    "reasoning_budget_tokens": local_prof.reasoning_budget_tokens,
                    "capability_score_used": local_cap,
                    "capability_source": local_src,
                    "w9_budget_cost_pp": best_local_w9_cost,
                    "w9_budget_allowed": False,
                    "estimated_cost_usd": local_prof.cost_per_call_usd,
                    "escalated": False,
                    "degraded_spend_cap_fallback": cloud_cap_exhausted,
                    "reason": fallback_reason,
                }
            )

        raise RuntimeError(f"No route available for task {task.task_id!r}: {escalation_reason}")

    def summary(self) -> dict[str, Any]:
        """Return auditable routing telemetry and savings vs. all-cloud execution."""

        total = len(self._receipts)
        s1_n = sum(1 for r in self._receipts if r.selected_tier == "system1_deterministic")
        loc_n = sum(1 for r in self._receipts if r.selected_tier == "local_llm")
        cld_n = sum(1 for r in self._receipts if r.selected_tier == "cloud_llm")
        deg_n = sum(1 for r in self._receipts if r.degraded_spend_cap_fallback)
        actual_spend = round(sum(r.estimated_cost_usd for r in self._receipts), 6)

        cloud_costs = [p.cost_per_call_usd for p in self._profiles if p.tier == "cloud_llm"]
        ref_cloud_cost = min(cloud_costs) if cloud_costs else 0.0
        all_cloud_cost = round(total * ref_cloud_cost, 6)
        savings_usd = round(max(0.0, all_cloud_cost - actual_spend), 6)

        return {
            "total_routed": total,
            "system1_count": s1_n,
            "local_llm_count": loc_n,
            "cloud_llm_count": cld_n,
            "degraded_fallback_count": deg_n,
            "system1_offload_rate": round(s1_n / total, 4) if total else 0.0,
            "local_llm_rate": round(loc_n / total, 4) if total else 0.0,
            "cloud_escalation_rate": round(cld_n / total, 4) if total else 0.0,
            "cloud_spend_usd": round(self._cloud_spend_usd, 6),
            "cloud_spend_cap_usd": self._policy.cloud_spend_cap_usd,
            "all_cloud_counterfactual_usd": all_cloud_cost,
            "estimated_savings_vs_all_cloud_usd": savings_usd,
            "ledger_sha256": _sha256_json([r.to_dict() for r in self._receipts]),
        }


def build_verified_resonance_router_profiles() -> tuple[ModelRouteProfile, ...]:
    """Construct AgentPassport routing profiles with exact document SHA-256 provenance.

    Notes on metric provenance:
    - Local ``g1_same_schema`` & ``g2_cross_schema`` come from exploratory GI-v0.4.5
      (36 pairs per schema across 6 seeds x 2 polarities; 72 pairs / 144 decisions total).
    - Local ``multi_hop_shift`` & ``successes_per_1k_output_tokens`` come from Living Ops
      M4 (54 tasks, RB=0).
    - Local ``malformed_rate`` reflects the exact GI-v0.4.5 A9 transfer sample
      (Gemma 4: ``0/144 = 0.0``; Qwen3: ``2/144 = 0.0139``), while ``s8_malformed_rate``
      records the separate §8 characterization sample (``0/60 = 0.0`` for both).
    - Cloud ``glm-5.4-cloud-frontier`` uses the empirically measured Living Ops M4
      ``multi_hop_shift = 0.6481`` (54 tasks) alongside illustrative modeled
      ``g1_same_schema`` / ``g2_cross_schema`` / efficiency priors for routing demos.
    """

    ts = datetime(2026, 12, 28, 0, 0, tzinfo=UTC)
    ev_v045_doc = EvidenceRef(
        uri="docs/gi-v04-4-to-v04-5-and-v04-3-closeout.md",
        sha256="0ff099cd7a7e2de183e83e6957e56f7e7580dd8465a38081676be98a7f12f9c9",
        kind="exploratory_closeout_doc",
    )
    ev_s8_doc = EvidenceRef(
        uri="docs/gi-v04-s8-characterization-record.md",
        sha256="a284ef762fa4471d816d7b65ac3aa4f82b414a46a90baa59608d3a8b978e2722",
        kind="s8_characterization_doc",
    )
    ev_cloud = EvidenceRef(
        uri="docs/practical-applications.md#use-case-4",
        sha256="2ebfdc41fdc154cfe4799c815530a0b6a3758942c8768a55d472774507fca7c7",
        kind="illustrative_cloud_baseline_doc",
    )

    p_gemma = AgentPassport(
        agent_id="gemma-4-12b-it-local-rb0",
        source_field_id="resonance-local-rtx3080ti",
        passport_version="0.1",
        checkpoint_id="gi-v0.4.5-exploratory-and-m4",
        observed_cycles=8,
        completed_tasks=72,
        success_rate=0.9306,
        portable_capability_score=0.8611,
        capability_vector=(
            CapabilityScore("g1_same_schema", 1.0, 36, (ev_v045_doc,)),
            CapabilityScore("g2_cross_schema", 0.8611, 36, (ev_v045_doc,)),
            CapabilityScore("multi_hop_shift", 0.4259, 54, (ev_cloud,)),
        ),
        calibration_metrics=(
            Metric("successes_per_1k_output_tokens", 64.43, (ev_cloud,)),
            Metric("median_latency_ms", 846.5, (ev_s8_doc,)),
            Metric("malformed_rate", 0.0, (ev_v045_doc,)),
            Metric("s8_malformed_rate", 0.0, (ev_s8_doc,)),
        ),
        evidence_refs=(ev_v045_doc, ev_s8_doc),
        issued_at=ts,
    )
    p_qwen = AgentPassport(
        agent_id="qwen3-14b-local-rb0",
        source_field_id="resonance-local-rtx3080ti",
        passport_version="0.1",
        checkpoint_id="gi-v0.4.5-exploratory-and-m4",
        observed_cycles=8,
        completed_tasks=72,
        success_rate=0.6944,
        portable_capability_score=0.50,
        capability_vector=(
            CapabilityScore("g1_same_schema", 0.8889, 36, (ev_v045_doc,)),
            CapabilityScore("g2_cross_schema", 0.50, 36, (ev_v045_doc,)),
            CapabilityScore("multi_hop_shift", 0.3704, 54, (ev_cloud,)),
        ),
        calibration_metrics=(
            Metric("successes_per_1k_output_tokens", 77.92, (ev_cloud,)),
            Metric("median_latency_ms", 2890.8, (ev_s8_doc,)),
            # 2/144 malformed A9 responses in GI-v0.4.5 pilot; 0/60 in S8 characterization
            Metric("malformed_rate", 0.0139, (ev_v045_doc,)),
            Metric("s8_malformed_rate", 0.0, (ev_s8_doc,)),
        ),
        evidence_refs=(ev_v045_doc, ev_s8_doc),
        issued_at=ts,
    )
    p_cloud = AgentPassport(
        agent_id="glm-5.4-cloud-frontier",
        source_field_id="resonance-cloud-frontier",
        passport_version="0.1",
        checkpoint_id="living-ops-m4-measured-plus-illustrative-g1g2-prior",
        observed_cycles=6,
        completed_tasks=54,
        success_rate=0.95,
        portable_capability_score=0.92,
        capability_vector=(
            CapabilityScore("g1_same_schema", 1.0, 36, (ev_cloud,)),
            CapabilityScore("g2_cross_schema", 0.94, 36, (ev_cloud,)),
            CapabilityScore("multi_hop_shift", 0.6481, 54, (ev_cloud,)),
        ),
        calibration_metrics=(
            Metric("successes_per_1k_output_tokens", 40.0, (ev_cloud,)),
            Metric("median_latency_ms", 1800.0, (ev_cloud,)),
            Metric("malformed_rate", 0.0, (ev_cloud,)),
        ),
        evidence_refs=(ev_cloud,),
        issued_at=ts,
    )

    return (
        ModelRouteProfile(
            passport=p_gemma, tier="local_llm", cost_per_call_usd=0.0, reasoning_budget_tokens=0
        ),
        ModelRouteProfile(
            passport=p_qwen, tier="local_llm", cost_per_call_usd=0.0, reasoning_budget_tokens=0
        ),
        ModelRouteProfile(
            passport=p_cloud, tier="cloud_llm", cost_per_call_usd=0.02, reasoning_budget_tokens=64
        ),
    )


__all__ = [
    "LocalFirstEscalationRouter",
    "ModelRouteProfile",
    "RouterPolicyConfig",
    "RoutingDecisionReceipt",
    "RoutingTaskRequest",
    "build_verified_resonance_router_profiles",
]
