"""Zero-GPU tests for LocalFirstEscalationRouter (AgentPassport + W9 Criticality Pricing)."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

import pytest

from resonance_world.experimental_runtime.local_first_router import (
    LocalFirstEscalationRouter,
    ModelRouteProfile,
    RouterPolicyConfig,
    RoutingTaskRequest,
    build_verified_resonance_router_profiles,
)
from resonance_world.protocol import AgentPassport, CapabilityScore, EvidenceRef, Metric
from resonance_world.w9_criticality import SourceCostBudgetRule


def test_router_offloads_system1_routes_local_first_and_escalates_high_criticality() -> None:
    """System-1 offload, local-first RB=0 routing, and W9 criticality cloud escalation."""

    router = LocalFirstEscalationRouter(
        profiles=build_verified_resonance_router_profiles(),
        policy=RouterPolicyConfig(
            min_local_capability=0.70,
            force_cloud_criticality_threshold=0.85,
            w9_budget_rule=SourceCostBudgetRule(max_budget_pp=2.0),
            cloud_spend_cap_usd=0.10,
        ),
    )

    # 1. Verified non-drifted M1 rule -> System 1 deterministic (0 LLM calls, $0.00)
    r_s1 = router.route(
        RoutingTaskRequest(
            task_id="t_s1",
            capability_domain="g1_same_schema",
            criticality=0.95,
            system1_rule_matched=True,
            symptom_drifted=False,
        )
    )
    assert r_s1.selected_tier == "system1_deterministic"
    assert r_s1.estimated_cost_usd == 0.0
    assert r_s1.escalated is False

    # 2. Same alias but symptom drifted -> bypasses System 1, routes to best local RB=0 model
    r_loc = router.route(
        RoutingTaskRequest(
            task_id="t_g1_drift",
            capability_domain="g1_same_schema",
            criticality=0.40,
            system1_rule_matched=True,
            symptom_drifted=True,
        )
    )
    assert r_loc.selected_tier == "local_llm"
    assert r_loc.selected_agent_id == "gemma-4-12b-it-local-rb0"
    assert r_loc.reasoning_budget_tokens == 0
    assert r_loc.estimated_cost_usd == 0.0
    assert r_loc.w9_budget_allowed is True
    assert r_loc.passport_sha256 is not None and len(r_loc.passport_sha256) == 64

    # 3. Low-criticality G2 cross-schema -> stays local on Gemma 4 (cap=0.8611, low W9 risk)
    r_g2_low = router.route(
        RoutingTaskRequest(
            task_id="t_g2_low",
            capability_domain="g2_cross_schema",
            criticality=0.15,
        )
    )
    assert r_g2_low.selected_tier == "local_llm"
    assert r_g2_low.selected_agent_id == "gemma-4-12b-it-local-rb0"

    # 4. Higher-criticality G2 where W9 conservative loss > 2.0 pp -> escalates to cloud
    r_g2_w9 = router.route(
        RoutingTaskRequest(
            task_id="t_g2_w9",
            capability_domain="g2_cross_schema",
            criticality=0.60,
        )
    )
    assert r_g2_w9.selected_tier == "cloud_llm"
    assert r_g2_w9.selected_agent_id == "glm-5.4-cloud-frontier"
    assert r_g2_w9.escalated is True
    assert r_g2_w9.w9_budget_allowed is False
    assert "exceeds_w9_source_cost_budget" in r_g2_w9.reason

    # 5. Multi-hop shift below local capability floor (0.4259 < 0.70) -> escalates to cloud
    r_shift = router.route(
        RoutingTaskRequest(
            task_id="t_shift",
            capability_domain="multi_hop_shift",
            criticality=0.30,
        )
    )
    assert r_shift.selected_tier == "cloud_llm"
    assert "below_local_capability_floor" in r_shift.reason

    summary = router.summary()
    assert summary["total_routed"] == 5
    assert summary["system1_count"] == 1
    assert summary["local_llm_count"] == 2
    assert summary["cloud_llm_count"] == 2
    assert summary["cloud_spend_usd"] == 0.04
    assert summary["estimated_savings_vs_all_cloud_usd"] == 0.06
    assert len(summary["ledger_sha256"]) == 64


def test_router_enforces_hard_spend_cap_and_passport_provenance_and_malformed_guards() -> None:
    """Spend cap blocks overspend; malformed or unverified passports are excluded."""

    ev = EvidenceRef(uri="audit:test", sha256="a" * 64)
    bad_malformed = AgentPassport(
        agent_id="broken-local",
        source_field_id="f",
        passport_version="0.1",
        checkpoint_id="c1",
        observed_cycles=1,
        completed_tasks=50,
        success_rate=0.99,
        capability_vector=(CapabilityScore("g2_cross_schema", 0.99, 50, (ev,)),),
        calibration_metrics=(Metric("malformed_rate", 0.40, (ev,)),),
        evidence_refs=(ev,),
        issued_at=datetime(2026, 12, 28, tzinfo=UTC),
    )
    unverified_no_refs = AgentPassport(
        agent_id="unverified-local",
        source_field_id="f",
        passport_version="0.1",
        checkpoint_id="c1",
        observed_cycles=1,
        completed_tasks=50,
        success_rate=0.99,
        capability_vector=(CapabilityScore("g2_cross_schema", 0.99, 50),),
        evidence_refs=(),
        issued_at=datetime(2026, 12, 28, tzinfo=UTC),
    )

    profiles = (
        ModelRouteProfile(passport=bad_malformed, tier="local_llm", cost_per_call_usd=0.0),
        ModelRouteProfile(passport=unverified_no_refs, tier="local_llm", cost_per_call_usd=0.0),
        *build_verified_resonance_router_profiles(),
    )

    # Tiny spend cap ($0.02 = 1 cloud call) with local fallback enabled
    router = LocalFirstEscalationRouter(
        profiles=profiles,
        policy=RouterPolicyConfig(
            cloud_spend_cap_usd=0.02,
            allow_local_fallback_on_spend_cap=True,
        ),
    )
    # 1st high-criticality call uses cloud ($0.02 spent; broken/unverified ignored)
    r1 = router.route(RoutingTaskRequest("c1", "g2_cross_schema", criticality=0.95))
    assert r1.selected_tier == "cloud_llm"

    # 2nd high-criticality call hits spend cap -> degrades safely to verified Gemma 4
    r2 = router.route(RoutingTaskRequest("c2", "g2_cross_schema", criticality=0.95))
    assert r2.selected_tier == "local_llm"
    assert r2.selected_agent_id == "gemma-4-12b-it-local-rb0"
    assert r2.degraded_spend_cap_fallback is True
    assert "cloud_spend_cap_exhausted" in r2.reason

    # With allow_local_fallback_on_spend_cap=False -> fails closed instead of silent overspend
    strict_router = LocalFirstEscalationRouter(
        profiles=build_verified_resonance_router_profiles(),
        policy=RouterPolicyConfig(
            cloud_spend_cap_usd=0.0,
            allow_local_fallback_on_spend_cap=False,
        ),
    )
    with pytest.raises(RuntimeError, match="cloud_spend_cap_exhausted"):
        strict_router.route(RoutingTaskRequest("c3", "g2_cross_schema", criticality=0.95))

    # Local-only deployment (no cloud profile) must NOT mislabel fallback as spend-cap exhaustion
    local_only = [p for p in build_verified_resonance_router_profiles() if p.tier == "local_llm"]
    lo_router = LocalFirstEscalationRouter(profiles=local_only)
    r_lo = lo_router.route(RoutingTaskRequest("lo1", "g2_cross_schema", criticality=0.95))
    assert r_lo.selected_tier == "local_llm"
    assert r_lo.degraded_spend_cap_fallback is False
    assert r_lo.reason.startswith("local_fallback_no_cloud_profile:")


def test_verified_router_profiles_document_hashes_and_qwen_malformed_provenance() -> None:
    """Every EvidenceRef SHA-256 matches its checked-in repo document and exact pilot sample."""

    repo_root = Path(__file__).resolve().parents[1]
    profiles = {p.passport.agent_id: p for p in build_verified_resonance_router_profiles()}
    for profile in profiles.values():
        for ref in profile.passport.evidence_refs:
            doc_rel = ref.uri.split("#", 1)[0]
            doc_path = repo_root / doc_rel
            assert doc_path.is_file(), f"Missing referenced doc: {doc_rel}"
            assert hashlib.sha256(doc_path.read_bytes()).hexdigest() == ref.sha256

    qwen_metrics = {
        m.name: m.value for m in profiles["qwen3-14b-local-rb0"].passport.calibration_metrics
    }
    assert qwen_metrics["malformed_rate"] == pytest.approx(0.0139, abs=1e-4)
    assert qwen_metrics["s8_malformed_rate"] == 0.0
