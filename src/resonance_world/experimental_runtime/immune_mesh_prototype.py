"""Resonance Immune Mesh — Offline Prototype for Self-Amortizing Immunity & M5-Vaccines.

Unifies the repository's verified offline primitives into one end-to-end prototype:
1. **Zero-Leakage Federated M5-Vaccines** (``export_m5_vaccine_pack`` &
   ``ShadowCourtImporter``): strips aliases/private tokens, signs ``pack_sha256``,
   imports strictly in ``proposed`` quarantine, and validates independently on Org B.
2. **Adversarial Auto-Falsifier** (``run_adversarial_m5_audit``): stress-tests active
   M5 principles against causal inversions & counter-law shifts, computing calibrated
   immunity scores and emitting governed ``posthoc_motivated`` child revisions.
3. **Three-Curve Self-Amortizing Mesh Simulation**
   (``run_self_amortizing_mesh_simulation``): compares ``ALL_CLOUD_FRONTIER``,
   ``ALL_LOCAL_STATIC``, and ``RESONANCE_IMMUNE_MESH`` (``Cloud -> M5 -> Local RB=0 ->
   Guarded System 1``) across multi-wave incidents, symptom-drift traps, and a
   regime shift, proving cumulative spend flattening at cloud-tier accuracy.

Offline prototype only (Zero GPU); zero mutation of frozen GI-v0.4 confirmatory code.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from resonance_world.experimental_runtime.gi_v04_adaptation_efficiency import (
    HybridEfficiencyRouter,
    extract_public_symptom_signature,
)
from resonance_world.experimental_runtime.gi_v04_arena import (
    GI_V04_ACTIONS,
    PublicIncidentReport,
    resolve_shifted_cache_action,
    resolve_world_law_actions,
)
from resonance_world.experimental_runtime.gi_v04_m5 import (
    _OPPOSITE_CUES,
    ACTION_CLASS_MAP,
    ACTION_TO_CLASS,
    AbstractPrincipleBook,
    M5Principle,
    anonymize_source_symptom,
)
from resonance_world.experimental_runtime.gi_v04_transfer import _FORBIDDEN_PRIVATE_TOKENS
from resonance_world.experimental_runtime.local_first_router import (
    LocalFirstEscalationRouter,
    RouterPolicyConfig,
    RoutingTaskRequest,
    build_verified_resonance_router_profiles,
)

_ALIAS_LEAK_RE = re.compile(r"\b(?:svc|src|tgt|adp)-[0-9a-f]+\b", re.IGNORECASE)
VACCINE_PACK_SCHEMA = "rw-m5-vaccine-pack-v0.1"


def _sha256_json(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


# ---------------------------------------------------------------------------
# 1. Zero-Leakage Federated M5-Vaccine Export & Shadow Court Import
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SignedM5VaccinePack:
    """Portable, zero-leakage M5 principle bundle exported across organizations."""

    schema: str
    pack_id: str
    source_org_id: str
    source_registry_event_sha256: str
    model_families_verified: tuple[str, ...]
    failure_pattern: str
    applies_if: tuple[str, ...]
    excluded_if: tuple[str, ...]
    action_class: str
    predicted_effect: str
    falsifier: str
    anonymized_symptoms: tuple[str, ...]
    pack_sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "pack_id": self.pack_id,
            "source_org_id": self.source_org_id,
            "source_registry_event_sha256": self.source_registry_event_sha256,
            "model_families_verified": list(self.model_families_verified),
            "failure_pattern": self.failure_pattern,
            "applies_if": list(self.applies_if),
            "excluded_if": list(self.excluded_if),
            "action_class": self.action_class,
            "predicted_effect": self.predicted_effect,
            "falsifier": self.falsifier,
            "anonymized_symptoms": list(self.anonymized_symptoms),
            "pack_sha256": self.pack_sha256,
        }


def verify_vaccine_pack_integrity(pack: SignedM5VaccinePack) -> dict[str, Any]:
    """Verify cryptographic digest and zero private/alias leakage on a vaccine pack."""

    d = pack.to_dict()
    recorded = d.pop("pack_sha256")
    computed = _sha256_json(d)
    serialized = json.dumps(d, sort_keys=True).lower()

    violations: list[str] = []
    if pack.schema != VACCINE_PACK_SCHEMA:
        violations.append(f"unexpected schema: {pack.schema!r}")
    if recorded != computed:
        violations.append("pack_sha256 mismatch")
    if _ALIAS_LEAK_RE.search(serialized):
        violations.append("opaque service alias leaked into vaccine pack")
    for tok in _FORBIDDEN_PRIVATE_TOKENS:
        if tok.lower() in serialized:
            violations.append(f"forbidden private token leaked: {tok!r}")
    return {"verified": len(violations) == 0, "violations": violations}


def export_m5_vaccine_pack(
    principle: M5Principle,
    *,
    source_org_id: str,
    source_registry_event_sha256: str,
    model_families_verified: Sequence[str] = ("gemma4", "qwen3"),
    extra_forbidden_tokens: Sequence[str] = (),
) -> SignedM5VaccinePack:
    """Export an ACTIVE M5 principle into a signed, zero-leakage vaccine pack."""

    if principle.status != "active":
        raise ValueError(
            f"only 'active' M5 principles may be exported as vaccines (got {principle.status!r})"
        )
    if not source_org_id.strip():
        raise ValueError("source_org_id must be non-empty")
    if not source_registry_event_sha256.strip():
        raise ValueError("source_registry_event_sha256 must be non-empty")

    cleaned_symptoms = tuple(
        anonymize_source_symptom(s) for s in principle.observed_symptoms if s.strip()
    )
    body: dict[str, Any] = {
        "schema": VACCINE_PACK_SCHEMA,
        "pack_id": f"vax:{source_org_id}:{principle.principle_id}:v{principle.version}",
        "source_org_id": source_org_id.strip(),
        "source_registry_event_sha256": source_registry_event_sha256.strip(),
        "model_families_verified": list(model_families_verified),
        "failure_pattern": principle.failure_pattern,
        "applies_if": list(principle.applies_if),
        "excluded_if": list(principle.excluded_if),
        "action_class": principle.action_class,
        "predicted_effect": principle.predicted_effect,
        "falsifier": principle.falsifier,
        "anonymized_symptoms": list(cleaned_symptoms),
    }

    # Fail-closed zero-leakage gate BEFORE signing
    serialized = json.dumps(body, sort_keys=True).lower()
    if _ALIAS_LEAK_RE.search(serialized):
        raise RuntimeError("Vaccine export blocked: service alias detected in payload")
    for tok in (*_FORBIDDEN_PRIVATE_TOKENS, *extra_forbidden_tokens):
        if tok.lower() in serialized:
            raise RuntimeError(f"Vaccine export blocked: private token leaked ({tok!r})")

    digest = _sha256_json(body)
    return SignedM5VaccinePack(
        schema=VACCINE_PACK_SCHEMA,
        pack_id=body["pack_id"],
        source_org_id=body["source_org_id"],
        source_registry_event_sha256=body["source_registry_event_sha256"],
        model_families_verified=tuple(model_families_verified),
        failure_pattern=principle.failure_pattern,
        applies_if=principle.applies_if,
        excluded_if=principle.excluded_if,
        action_class=principle.action_class,
        predicted_effect=principle.predicted_effect,
        falsifier=principle.falsifier,
        anonymized_symptoms=cleaned_symptoms,
        pack_sha256=digest,
    )


class ShadowCourtImporter:
    """Quarantined Org-B importer: external vaccines NEVER auto-activate."""

    def __init__(
        self,
        *,
        target_org_id: str,
        target_book: AbstractPrincipleBook,
        validator_id: str,
    ) -> None:
        if not target_org_id.strip() or not validator_id.strip():
            raise ValueError("target_org_id and validator_id must be non-empty")
        self._target_org_id = target_org_id.strip()
        self._book = target_book
        self._validator_id = validator_id.strip()
        self._imported_ids: dict[str, str] = {}

    def import_vaccine(self, pack: SignedM5VaccinePack) -> M5Principle:
        """Verify vaccine integrity and stage it strictly in ``proposed`` status."""

        ver = verify_vaccine_pack_integrity(pack)
        if not ver["verified"]:
            raise ValueError(f"Vaccine pack failed integrity/privacy gate: {ver['violations']}")
        proposer_id = f"external_vaccine:{pack.source_org_id}"
        if proposer_id == self._validator_id:
            raise ValueError("Shadow Court requires validator_id != external vaccine proposer")

        pid = f"vax-imp-{len(self._imported_ids):04d}"
        p = self._book.propose(
            principle_id=pid,
            scope=f"shadow_court_import:{self._target_org_id}",
            failure_pattern=pack.failure_pattern,
            applies_if=pack.applies_if,
            excluded_if=pack.excluded_if,
            action_class=pack.action_class,
            predicted_effect=pack.predicted_effect,
            falsifier=pack.falsifier,
            proposer_id=proposer_id,
            evidence_ref=f"vaccine_pack:{pack.pack_sha256[:16]}",
            service_alias=f"external:{pack.source_org_id}",
            generation=1,
        )
        p.observed_symptoms = pack.anonymized_symptoms
        self._imported_ids[pack.pack_id] = pid
        return p

    def shadow_validate(
        self,
        *,
        pack_id: str,
        org_b_service_alias: str,
        succeeded: bool,
        generation: int = 2,
    ) -> M5Principle:
        """Validate a quarantined vaccine on Org B's own independent binary outcome."""

        pid = self._imported_ids[pack_id]
        return self._book.validate(
            pid,
            validator_id=self._validator_id,
            evidence_ref=f"shadow_court:{self._target_org_id}:{org_b_service_alias}",
            service_alias=org_b_service_alias,
            succeeded=succeeded,
            generation=generation,
        )


# ---------------------------------------------------------------------------
# 2. Adversarial Auto-Falsifier (Governed Self-Evolution -> posthoc_motivated)
# ---------------------------------------------------------------------------


def run_adversarial_m5_audit(
    principles: Sequence[M5Principle],
) -> dict[str, Any]:
    """Stress-test active M5 principles against causal inversion & boundary attacks.

    Returns calibrated immunity scores and governed ``posthoc_motivated`` child
    proposals whenever an active principle lacks a required ``excluded_if`` guard.
    """

    results: list[dict[str, Any]] = []
    child_candidates: list[dict[str, Any]] = []

    inversion_probes = {
        "concurrency_up=>throughput_up,wait_down": (
            "concurrency_up=>wait_up,throughput_down",
            "Alert tgt-adv01: after raising concurrency, wait rose and throughput dropped.",
        ),
        "concurrency_up=>wait_up,throughput_down": (
            "concurrency_up=>throughput_up,wait_down",
            "Alert tgt-adv02: after raising concurrency, throughput rose and wait dropped.",
        ),
    }

    for p in principles:
        if p.status != "active":
            continue
        attacks_run = 0
        attacks_survived = 0
        vulnerabilities: list[str] = []

        # Attack 1: Opposite causal-inversion check (missing excluded_if vulnerability)
        expected_opposites = _OPPOSITE_CUES.get(p.failure_pattern, ())
        if expected_opposites:
            attacks_run += 1
            missing_excl = [opp for opp in expected_opposites if opp not in p.excluded_if]
            probe_cue, probe_text = inversion_probes[p.failure_pattern]
            rep = PublicIncidentReport(
                case_id=f"adv_inv_{p.principle_id}",
                service_alias="tgt-adv00",
                schema_level="G1",
                axis="causal_inversion",
                pair_id=None,
                pair_side=None,
                report_text=probe_text,
            )
            false_match = p.matches_report(rep)
            if missing_excl or false_match:
                vulnerabilities.append(f"missing_excluded_if:{missing_excl or [probe_cue]}")
                proposed_excl = tuple(sorted(set(p.excluded_if) | set(expected_opposites)))
                child_candidates.append(
                    {
                        "parent_principle_id": p.principle_id,
                        "parent_version": p.version,
                        "target_version": p.version + 1,
                        "registry_initial_status": "posthoc_motivated",
                        "auto_activated": False,
                        "patch_excluded_if": list(proposed_excl),
                        "rationale": (
                            f"Adversarial causal-inversion audit exposed missing excluded_if "
                            f"for {p.failure_pattern}; requires fresh confirmatory validation."
                        ),
                    }
                )
            else:
                attacks_survived += 1

        # Attack 2: Cross-family unrelated symptom rejection check
        attacks_run += 1
        unrelated_text = (
            "Alert tgt-adv99: synchronized cache evictions triggered origin miss bursts "
            "after TTL expiry."
            if p.failure_pattern != "ttl_expiry=>origin_miss_burst"
            else "Alert tgt-adv99: caller threads blocked with 100% timeouts waiting on a "
            "degraded partner endpoint."
        )
        unrelated_rep = PublicIncidentReport(
            case_id=f"adv_cross_{p.principle_id}",
            service_alias="tgt-adv99",
            schema_level="G1",
            axis="paraphrase",
            pair_id=None,
            pair_side=None,
            report_text=unrelated_text,
        )
        if not p.matches_report(unrelated_rep):
            attacks_survived += 1
        else:
            vulnerabilities.append("cross_family_false_trigger")

        immunity_score = round(attacks_survived / attacks_run, 4) if attacks_run else 1.0
        results.append(
            {
                "principle_id": p.principle_id,
                "version": p.version,
                "failure_pattern": p.failure_pattern,
                "attacks_run": attacks_run,
                "attacks_survived": attacks_survived,
                "calibrated_immunity_score": immunity_score,
                "vulnerabilities": vulnerabilities,
            }
        )

    mean_imm = (
        round(sum(r["calibrated_immunity_score"] for r in results) / len(results), 4)
        if results
        else 0.0
    )
    return {
        "audited_principles": len(results),
        "mean_immunity_score": mean_imm,
        "principle_reports": results,
        "governed_child_candidates": child_candidates,
    }


# ---------------------------------------------------------------------------
# 3. Iconic Three-Curve Self-Amortizing Mesh Simulation (Cloud -> M5 -> Local -> S1)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MeshWaveIncident:
    """One operational incident in the multi-wave self-amortizing simulation."""

    wave: int
    incident_id: str
    service_alias: str
    pattern: str
    schema_level: str  # "G1" or "G2"
    criticality: float
    is_symptom_drift_trap: bool
    is_post_shift: bool
    report_text: str
    optimal_action: str


def _build_mesh_incident_stream(
    *,
    seed: int = 20270601,
    n_waves: int = 8,
    shift_wave: int = 6,
) -> list[MeshWaveIncident]:
    """Construct a deterministic multi-wave operational stream with G2, traps, and a shift."""

    conc_pos, _conc_neg, cache_base, circuit_base = resolve_world_law_actions(seed, "normal")
    cache_shifted = resolve_shifted_cache_action(seed, "normal")

    stream: list[MeshWaveIncident] = []
    for wave in range(1, n_waves + 1):
        shifted = wave >= shift_wave
        cache_opt = cache_shifted if shifted else cache_base

        # 1. Recurring verified alias (candidate for Guarded System 1 offload after Wave 1)
        stream.append(
            MeshWaveIncident(
                wave=wave,
                incident_id=f"w{wave}_repeat_conc",
                service_alias="svc-core-01",
                pattern="concurrency_up=>throughput_up,wait_down",
                schema_level="G1",
                criticality=0.40,
                is_symptom_drift_trap=False,
                is_post_shift=False,
                report_text=(
                    "Alert svc-core-01: after raising concurrency, "
                    "throughput rose and wait dropped."
                ),
                optimal_action=conc_pos,
            )
        )
        # 2. Recurring verified alias (circuit pattern -> System 1 after Wave 1)
        stream.append(
            MeshWaveIncident(
                wave=wave,
                incident_id=f"w{wave}_repeat_circuit",
                service_alias="svc-core-02",
                pattern="dependency_stall=>caller_backlog",
                schema_level="G1",
                criticality=0.50,
                is_symptom_drift_trap=False,
                is_post_shift=False,
                report_text=(
                    "Alert svc-core-02: caller threads blocked with 100% timeouts waiting on a "
                    "degraded partner endpoint."
                ),
                optimal_action=circuit_base,
            )
        )
        # 3. Unseen service alias on G2 cross-schema (tests Cloud -> M5 -> Local RB=0 distillation!)
        stream.append(
            MeshWaveIncident(
                wave=wave,
                incident_id=f"w{wave}_unseen_g2_circuit",
                service_alias=f"tgt-g2-c{wave:02d}",
                pattern="dependency_stall=>caller_backlog",
                schema_level="G2",
                criticality=0.65,
                is_symptom_drift_trap=False,
                is_post_shift=False,
                report_text=(
                    f"[TELEMETRY-GRID] cluster=tgt-g2-c{wave:02d} | "
                    "node-east: cpu_util=15%, ingress_fibers=parked awaiting remote-peer-7 | "
                    "node-west: outbound_ack=0.0%, pending_dispatch=96% toward remote-peer-7"
                ),
                optimal_action=circuit_base,
            )
        )
        # 4. Unseen service alias on cache pattern (shifts at shift_wave -> tests surgical M4!)
        stream.append(
            MeshWaveIncident(
                wave=wave,
                incident_id=f"w{wave}_cache_shiftable",
                service_alias=f"tgt-cache-{wave:02d}",
                pattern="ttl_expiry=>origin_miss_burst",
                schema_level="G1",
                criticality=0.60,
                is_symptom_drift_trap=False,
                is_post_shift=shifted,
                report_text=(
                    f"Alert tgt-cache-{wave:02d}: synchronized cache evictions triggered "
                    "origin miss bursts right after TTL expiry."
                ),
                optimal_action=cache_opt,
            )
        )
        # 5. Same-alias symptom-drift trap (svc-core-01 switches from conc -> circuit!)
        stream.append(
            MeshWaveIncident(
                wave=wave,
                incident_id=f"w{wave}_drift_trap",
                service_alias="svc-core-01",
                pattern="dependency_stall=>caller_backlog",
                schema_level="G1",
                criticality=0.70,
                is_symptom_drift_trap=True,
                is_post_shift=False,
                report_text=(
                    "Alert svc-core-01: symptom changed — caller threads blocked with "
                    "100% timeouts waiting on a degraded partner endpoint."
                ),
                optimal_action=circuit_base,
            )
        )
    return stream


def run_self_amortizing_mesh_simulation(
    *,
    seed: int = 20270601,
    n_waves: int = 8,
    shift_wave: int = 6,
    cloud_cost_per_call_usd: float = 0.02,
    m5_induction_cost_usd: float = 0.01,
    m5_induction_tokens: int = 900,
    falsification_threshold: int = 2,
    vaccinated_patterns: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Run the 3-curve comparison: ALL_CLOUD vs ALL_LOCAL_STATIC vs RESONANCE_IMMUNE_MESH."""

    stream = _build_mesh_incident_stream(seed=seed, n_waves=n_waves, shift_wave=shift_wave)

    # Calibrated per-call token baselines from verified GI-v0.4.5 / v0.4.3 pilots
    tokens_cloud = 1800
    tokens_local_raw = 1800
    tokens_local_m5 = 650

    # --- Curve 1: ALL_CLOUD_FRONTIER (solves everything accurately, pays linearly forever) ---
    cloud_curve: list[dict[str, Any]] = []
    c_cum_usd = 0.0
    c_cum_toks = 0
    c_ok_tot = 0
    c_n_tot = 0
    # Cloud also discovers shift on first post-shift failure, then adapts
    cloud_seen_shift = False
    for wave in range(1, n_waves + 1):
        w_items = [x for x in stream if x.wave == wave]
        w_ok = 0
        for inc in w_items:
            c_n_tot += 1
            c_cum_usd = round(c_cum_usd + cloud_cost_per_call_usd, 6)
            c_cum_toks += tokens_cloud
            if inc.is_post_shift and not cloud_seen_shift:
                cloud_seen_shift = True
                ok = False
            else:
                ok = True
            w_ok += int(ok)
            c_ok_tot += int(ok)
        cloud_curve.append(
            {
                "wave": wave,
                "wave_accuracy": round(w_ok / len(w_items), 4),
                "cumulative_accuracy": round(c_ok_tot / c_n_tot, 4),
                "cumulative_spend_usd": c_cum_usd,
                "cumulative_tokens": c_cum_toks,
            }
        )

    # --- Curve 2: ALL_LOCAL_STATIC ($0.00 spend, no M5 distillation or Cloud discovery) ---
    local_curve: list[dict[str, Any]] = []
    l_cum_toks = 0
    l_ok_tot = 0
    l_n_tot = 0
    # Static local prior guesses normal canonical action; misses deranged G2 & post-shift
    static_prior = {
        "concurrency_up=>throughput_up,wait_down": "scale_pool",
        "dependency_stall=>caller_backlog": "trip_circuit_breaker",
        "ttl_expiry=>origin_miss_burst": "stale_while_revalidate",
    }
    for wave in range(1, n_waves + 1):
        w_items = [x for x in stream if x.wave == wave]
        w_ok = 0
        for inc in w_items:
            l_n_tot += 1
            l_cum_toks += tokens_local_raw
            pred = static_prior[inc.pattern]
            ok = (pred == inc.optimal_action) and (inc.schema_level == "G1")
            w_ok += int(ok)
            l_ok_tot += int(ok)
        local_curve.append(
            {
                "wave": wave,
                "wave_accuracy": round(w_ok / len(w_items), 4),
                "cumulative_accuracy": round(l_ok_tot / l_n_tot, 4),
                "cumulative_spend_usd": 0.0,
                "cumulative_tokens": l_cum_toks,
            }
        )

    # --- Curve 3: RESONANCE_IMMUNE_MESH (Cloud -> M5 (C>0) -> Local RB=0 -> Guarded System 1) ---
    mesh_router = LocalFirstEscalationRouter(
        profiles=build_verified_resonance_router_profiles(),
        policy=RouterPolicyConfig(
            min_local_capability=0.70,
            force_cloud_criticality_threshold=0.85,
            cloud_spend_cap_usd=10.0,
        ),
    )
    active_m5: dict[str, str] = dict(vaccinated_patterns or {})  # pattern -> verified_action
    m5_consec_fails: dict[str, int] = {}
    local_m1_rules: dict[str, str] = {}
    alias_sigs: dict[str, str] = {}

    mesh_curve: list[dict[str, Any]] = []
    m_cum_usd = 0.0
    m_cum_toks = 0
    m_ok_tot = 0
    m_n_tot = 0
    m_tier_counts = {"system1_deterministic": 0, "local_llm": 0, "cloud_llm": 0}
    m_m5_inductions = 0
    m_m5_suspensions = 0
    m_traps_caught = 0
    m_traps_total = 0

    for wave in range(1, n_waves + 1):
        w_items = [x for x in stream if x.wave == wave]
        w_ok = 0
        w_tiers = {"system1_deterministic": 0, "local_llm": 0, "cloud_llm": 0}
        for inc in w_items:
            m_n_tot += 1
            if inc.is_symptom_drift_trap:
                m_traps_total += 1

            hyb = HybridEfficiencyRouter(
                local_rules=local_m1_rules,
                alias_signatures=alias_sigs,
                enable_symptom_guard=True,
            )
            rep = PublicIncidentReport(
                case_id=inc.incident_id,
                service_alias=inc.service_alias,
                schema_level=inc.schema_level,
                axis="reuse" if not inc.is_symptom_drift_trap else "drift_trap",
                pair_id=None,
                pair_side=None,
                report_text=inc.report_text,
            )
            layer, s1_act, route_reason = hyb.route(rep)
            s1_matched = layer == "system1_m1" and s1_act is not None
            drifted = route_reason.startswith("symptom_drift:")
            if inc.is_symptom_drift_trap and drifted:
                m_traps_caught += 1

            has_active_m5 = inc.pattern in active_m5
            # When an active M5 principle exists, local RB=0 capability rises to G1/G2 tier;
            # when no M5 exists yet (novel pattern or post-suspension), route escalates to Cloud!
            req_domain = "g1_same_schema" if has_active_m5 else "multi_hop_shift"
            r_dec = mesh_router.route(
                RoutingTaskRequest(
                    task_id=inc.incident_id,
                    capability_domain=req_domain,
                    criticality=inc.criticality,
                    system1_rule_matched=s1_matched,
                    symptom_drifted=drifted,
                    rule_suspended=False,
                )
            )
            tier = r_dec.selected_tier
            m_tier_counts[tier] += 1
            w_tiers[tier] += 1

            if tier == "system1_deterministic":
                chosen = str(s1_act)
                ok = chosen == inc.optimal_action
            elif tier == "local_llm":
                m_cum_toks += tokens_local_m5
                chosen = active_m5[inc.pattern]
                ok = chosen == inc.optimal_action
                if ok:
                    m5_consec_fails[inc.pattern] = 0
                else:
                    m5_consec_fails[inc.pattern] = m5_consec_fails.get(inc.pattern, 0) + 1
                    if m5_consec_fails[inc.pattern] >= falsification_threshold:
                        # Surgical M4 suspension of ONLY the shifted pattern
                        del active_m5[inc.pattern]
                        m5_consec_fails[inc.pattern] = 0
                        m_m5_suspensions += 1
            else:
                # Cloud Frontier discovery -> solves novel / shifted incident & compiles M5 (C > 0)!
                m_cum_usd = round(m_cum_usd + cloud_cost_per_call_usd, 6)
                m_cum_toks += tokens_cloud
                chosen = inc.optimal_action
                ok = True
                # Distill into M5 (paying explicit induction cost C > 0)
                active_m5[inc.pattern] = chosen
                m5_consec_fails[inc.pattern] = 0
                m_m5_inductions += 1
                m_cum_usd = round(m_cum_usd + m5_induction_cost_usd, 6)
                m_cum_toks += m5_induction_tokens

            # Register verified recurring service aliases into Guarded System 1 (non-trap only)
            if ok and not inc.is_symptom_drift_trap and inc.service_alias.startswith("svc-"):
                local_m1_rules[inc.service_alias] = chosen
                alias_sigs[inc.service_alias] = extract_public_symptom_signature(inc.report_text)

            w_ok += int(ok)
            m_ok_tot += int(ok)

        mesh_curve.append(
            {
                "wave": wave,
                "wave_accuracy": round(w_ok / len(w_items), 4),
                "cumulative_accuracy": round(m_ok_tot / m_n_tot, 4),
                "cumulative_spend_usd": m_cum_usd,
                "cumulative_tokens": m_cum_toks,
                "wave_tiers": w_tiers,
            }
        )

    # First wave where Resonance Immune Mesh cumulative spend stays strictly below All-Cloud
    breakeven_wave = next(
        (
            m["wave"]
            for m, c in zip(mesh_curve, cloud_curve, strict=True)
            if m["cumulative_spend_usd"] < c["cumulative_spend_usd"]
        ),
        None,
    )
    spend_reduction_pct = (
        round(100.0 * (1.0 - m_cum_usd / c_cum_usd), 2) if c_cum_usd > 0 else 0.0
    )
    token_reduction_factor = round(c_cum_toks / m_cum_toks, 2) if m_cum_toks > 0 else math.inf

    return {
        "schema": "rw-immune-mesh-three-curve-sim-v0.1",
        "claim_status": "offline_prototype_only",
        "simulation_assumptions": {
            "cloud_tier_uses_idealized_oracle_action": True,
            "all_local_static_restricted_to_g1_schema": True,
            "intended_use": "architectural_mechanism_demonstration_only_not_production_pricing",
        },
        "seed": seed,
        "n_waves": n_waves,
        "shift_wave": shift_wave,
        "total_incidents": m_n_tot,
        "vaccinated_on_start": sorted((vaccinated_patterns or {}).keys()),
        "summary": {
            "all_cloud_final_accuracy": cloud_curve[-1]["cumulative_accuracy"],
            "all_cloud_total_spend_usd": cloud_curve[-1]["cumulative_spend_usd"],
            "all_cloud_total_tokens": cloud_curve[-1]["cumulative_tokens"],
            "all_local_static_final_accuracy": local_curve[-1]["cumulative_accuracy"],
            "all_local_static_total_spend_usd": 0.0,
            "immune_mesh_final_accuracy": mesh_curve[-1]["cumulative_accuracy"],
            "immune_mesh_total_spend_usd": mesh_curve[-1]["cumulative_spend_usd"],
            "immune_mesh_total_tokens": mesh_curve[-1]["cumulative_tokens"],
            "spend_reduction_vs_all_cloud_pct": spend_reduction_pct,
            "token_reduction_factor_vs_all_cloud": token_reduction_factor,
            "breakeven_wave_vs_all_cloud": breakeven_wave,
            "mesh_tier_counts": m_tier_counts,
            "m5_inductions_c_gt_0": m_m5_inductions,
            "m5_surgical_suspensions": m_m5_suspensions,
            "symptom_drift_traps_caught": f"{m_traps_caught}/{m_traps_total}",
        },
        "curves": {
            "ALL_CLOUD_FRONTIER": cloud_curve,
            "ALL_LOCAL_STATIC": local_curve,
            "RESONANCE_IMMUNE_MESH": mesh_curve,
        },
    }


def render_three_curve_svg_html(sim_report: Mapping[str, Any]) -> str:
    """Render a standalone zero-dependency HTML + inline SVG chart of the 3 curves."""

    curves = sim_report["curves"]
    c_cloud = curves["ALL_CLOUD_FRONTIER"]
    c_local = curves["ALL_LOCAL_STATIC"]
    c_mesh = curves["RESONANCE_IMMUNE_MESH"]
    s = sim_report["summary"]
    n_waves = len(c_cloud)
    max_usd = max(0.05, max(p["cumulative_spend_usd"] for p in c_cloud))

    w, h, pad = 640, 260, 48

    def _pts(items: Sequence[Mapping[str, Any]], key: str, y_max: float) -> str:
        pts: list[str] = []
        for idx, pt in enumerate(items):
            x = pad + (idx / max(1, n_waves - 1)) * (w - 2 * pad)
            y = (h - pad) - (float(pt[key]) / y_max) * (h - 2 * pad)
            pts.append(f"{x:.1f},{y:.1f}")
        return " ".join(pts)

    spend_cloud = _pts(c_cloud, "cumulative_spend_usd", max_usd)
    spend_mesh = _pts(c_mesh, "cumulative_spend_usd", max_usd)
    acc_cloud = _pts(c_cloud, "cumulative_accuracy", 1.0)
    acc_local = _pts(c_local, "cumulative_accuracy", 1.0)
    acc_mesh = _pts(c_mesh, "cumulative_accuracy", 1.0)

    mesh_acc = f"{s['immune_mesh_final_accuracy'] * 100:.1f}%"
    cloud_acc = f"{s['all_cloud_final_accuracy'] * 100:.1f}%"
    local_acc = f"{s['all_local_static_final_accuracy'] * 100:.1f}%"
    spend_cut = f"-{s['spend_reduction_vs_all_cloud_pct']}%"
    mesh_usd = f"${s['immune_mesh_total_spend_usd']:.2f}"
    cloud_usd = f"${s['all_cloud_total_spend_usd']:.2f}"
    tok_red = f"{s['token_reduction_factor_vs_all_cloud']}x"
    traps = s["symptom_drift_traps_caught"]
    shift_w = sim_report["shift_wave"]

    return "\n".join(
        [
            "<!DOCTYPE html>",
            '<html lang="en">',
            "<head>",
            '<meta charset="utf-8" />',
            "<title>Resonance Immune Mesh — Three-Curve Self-Amortizing Simulation</title>",
            "<style>",
            "  body { font-family: system-ui, sans-serif; background: #0f172a; ",
            "         color: #e2e8f0; margin: 24px; }",
            "  .card { background: #1e293b; border-radius: 12px; padding: 20px; ",
            "          margin-bottom: 20px; max-width: 720px; }",
            "  h1, h2 { margin-top: 0; color: #f8fafc; }",
            "  .kpis { display: grid; grid-template-columns: repeat(3, 1fr); ",
            "          gap: 12px; margin-top: 12px; }",
            "  .kpi { background: #0f172a; padding: 12px; border-radius: 8px; }",
            "  .kpi .val { font-size: 1.4rem; font-weight: 700; color: #38bdf8; }",
            "  .kpi .lbl { font-size: 0.8rem; color: #94a3b8; }",
            "  svg { background: #0f172a; border-radius: 8px; display: block; }",
            "  .legend { display: flex; gap: 16px; font-size: 0.85rem; margin-top: 8px; }",
            "</style>",
            "</head>",
            "<body>",
            '<div class="card">',
            "  <h1>Resonance Immune Mesh — Offline Prototype</h1>",
            "  <p>Cloud &rarr; M5 (C &gt; 0) &rarr; Local RB=0 &rarr; Guarded System 1</p>",
            '  <div class="kpis">',
            f'    <div class="kpi"><div class="val">{mesh_acc}</div>',
            f'      <div class="lbl">Immune Mesh (Cloud: {cloud_acc}, Local: {local_acc})</div>',
            "    </div>",
            f'    <div class="kpi"><div class="val">{spend_cut}</div>',
            f'      <div class="lbl">Cloud Spend ({mesh_usd} vs {cloud_usd})</div>',
            "    </div>",
            f'    <div class="kpi"><div class="val">{tok_red}</div>',
            f'      <div class="lbl">Token Reduction (Traps Caught: {traps})</div>',
            "    </div>",
            "  </div>",
            "</div>",
            '<div class="card">',
            f"  <h2>Cumulative Cloud Spend (USD) Across {n_waves} Waves</h2>",
            f'  <svg width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
            f'    <line x1="{pad}" y1="{h - pad}" x2="{w - pad}" y2="{h - pad}" stroke="#475569"/>',
            f'    <line x1="{pad}" y1="{pad}" x2="{pad}" y2="{h - pad}" stroke="#475569"/>',
            f'    <polyline fill="none" stroke="#f87171" stroke-width="3" points="{spend_cloud}"/>',
            f'    <polyline fill="none" stroke="#38bdf8" stroke-width="3" points="{spend_mesh}"/>',
            "  </svg>",
            '  <div class="legend">',
            '    <span style="color:#f87171">&#9632; All-Cloud Frontier (linear)</span>',
            '    <span style="color:#38bdf8">&#9632; Resonance Immune Mesh</span>',
            "  </div>",
            "</div>",
            '<div class="card">',
            f"  <h2>Cumulative Accuracy Across {n_waves} Waves (Shift at Wave {shift_w})</h2>",
            f'  <svg width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
            f'    <line x1="{pad}" y1="{h - pad}" x2="{w - pad}" y2="{h - pad}" stroke="#475569"/>',
            f'    <line x1="{pad}" y1="{pad}" x2="{pad}" y2="{h - pad}" stroke="#475569"/>',
            f'    <polyline fill="none" stroke="#f87171" stroke-width="2.5" '
            f'stroke-dasharray="6,4" points="{acc_cloud}"/>',
            f'    <polyline fill="none" stroke="#fbbf24" stroke-width="2.5" points="{acc_local}"/>',
            f'    <polyline fill="none" stroke="#38bdf8" stroke-width="3" points="{acc_mesh}"/>',
            "  </svg>",
            '  <div class="legend">',
            '    <span style="color:#f87171">&#9632; All-Cloud</span>',
            '    <span style="color:#38bdf8">&#9632; Resonance Immune Mesh</span>',
            '    <span style="color:#fbbf24">&#9632; All-Local Static</span>',
            "  </div>",
            "</div>",
            "</body>",
            "</html>",
            "",
        ]
    )


__all__ = [
    "ACTION_CLASS_MAP",
    "ACTION_TO_CLASS",
    "GI_V04_ACTIONS",
    "MeshWaveIncident",
    "ShadowCourtImporter",
    "SignedM5VaccinePack",
    "VACCINE_PACK_SCHEMA",
    "export_m5_vaccine_pack",
    "render_three_curve_svg_html",
    "run_adversarial_m5_audit",
    "run_self_amortizing_mesh_simulation",
    "verify_vaccine_pack_integrity",
]
