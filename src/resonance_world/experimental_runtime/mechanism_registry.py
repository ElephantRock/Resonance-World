"""Independent §7 ERL Judge & Append-Only Mechanism Governance Registry.

Implements the constitutional authority separation and versioned JSON registry
defined in ``docs/mechanism-governance-v0.1.md`` (§1, §2, §4, §7, §8, §10, §12):

- **Authority separation (§7):** Enforces ``proposer_id != acceptor_id``; an
  experiment execution pipeline may emit candidate evidence only and can never
  unilaterally promote its own registry status.
- **Registry state ladder (§1):** Enforces ordered transitions and prohibits
  direct jumps from ``posthoc_motivated`` to ``discovery_supported``.
- **Append-only hash-chained promotion log (§7, §10):** Every acceptance or
  rejection event is hash-chained (``prev_event_sha256 -> event_sha256``) and
  independently verifiable via ``verify_registry_integrity``.
- **Independent GI-v0.4 confirmatory reviewer**
  (``review_gi_v04_confirmatory_candidate``): Audits plan SHA-256 binding, §8
  characterization completeness, custody/clean-room restore status, mandatory §2
  result-record schema, and within-model Option A decision rules without erasing
  verified lower-level evidence when a secondary boundary (e.g., ``H4``) fails.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REGISTRY_SCHEMA = "rw-mechanism-registry-v0.1"
EVENT_SCHEMA = "rw-mechanism-promotion-event-v0.1"

PROSPECTIVE_LADDER: tuple[str, ...] = (
    "posthoc_motivated",
    "proposed",
    "discovery_supported",
    "internally_replicated",
    "schema_generalized",
    "model_generalized",
    "naturalistic_validated",
    "integration_eligible",
    "evolution_eligible",
)
VALID_REGISTRY_STATES: frozenset[str] = frozenset((*PROSPECTIVE_LADDER, "historical_record"))

REQUIRED_S2_RESULT_FIELDS: tuple[str, ...] = (
    "point_estimate",
    "confidence_interval",
    "analyzable_n",
    "information_or_discordance_structure",
    "raw_p_value_if_used",
    "adjusted_p_value_if_applicable",
    "registered_power_assumptions",
    "sensitivity_to_key_information_assumptions",
)

REQUIRED_S8_METRICS: tuple[str, ...] = (
    "unique_response_rate",
    "action_output_entropy",
    "repeat_response_rate",
    "valid_contract_rate",
    "between_replicate_variance",
)


def _canonical_sha256(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def validate_state_transition(from_status: str, to_status: str) -> None:
    """Validate a registry transition against §1 and §4 of mechanism-governance-v0.1."""

    if from_status not in VALID_REGISTRY_STATES:
        raise ValueError(f"unsupported from_status: {from_status!r}")
    if to_status not in VALID_REGISTRY_STATES:
        raise ValueError(f"unsupported to_status: {to_status!r}")
    if from_status == "historical_record":
        raise ValueError(
            "historical_record nodes are immutable and not directly promotion_eligible"
        )
    if from_status == "posthoc_motivated" and to_status != "proposed":
        raise ValueError(
            "§1/§4 violation: posthoc_motivated may ONLY transition to 'proposed' "
            f"(attempted {from_status!r} -> {to_status!r})"
        )
    if to_status == "historical_record":
        raise ValueError("cannot transition into historical_record")
    if from_status == to_status:
        return  # Rejection / boundary-update event retaining current status
    if PROSPECTIVE_LADDER.index(to_status) < PROSPECTIVE_LADDER.index(from_status):
        raise ValueError(
            "§1 non-erasure violation: cannot downgrade registry state "
            f"({from_status!r} -> {to_status!r}); record failed boundaries instead"
        )


def build_promotion_event(
    *,
    registry_node: str,
    from_status: str,
    to_status: str,
    proposer_id: str,
    acceptor: str,
    preregistration_hash_or_issue: str,
    candidate_result_hash: str,
    review_commit_or_record: str,
    verdict: str,
    highest_supported_scope: str,
    failed_boundaries: Sequence[str] = (),
    audit_checks: Mapping[str, Any] | None = None,
    prev_event_sha256: str = "GENESIS",
    acceptance_timestamp: str | None = None,
) -> dict[str, Any]:
    """Construct a hash-chained §7 append-only promotion/review event."""

    if not proposer_id or not proposer_id.strip():
        raise ValueError("proposer_id must be non-empty")
    if not acceptor or not acceptor.strip():
        raise ValueError("acceptor must be non-empty")
    if proposer_id.strip() == acceptor.strip():
        raise ValueError(
            f"§7 authority separation violation: proposer_id == acceptor ({acceptor!r})"
        )
    if verdict not in ("promoted", "rejected"):
        raise ValueError(f"unsupported verdict: {verdict!r}")
    validate_state_transition(from_status, to_status)

    ts = acceptance_timestamp or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    body: dict[str, Any] = {
        "schema": EVENT_SCHEMA,
        "registry_node": registry_node,
        "from_status": from_status,
        "to_status": to_status,
        "proposer_id": proposer_id.strip(),
        "acceptor": acceptor.strip(),
        "preregistration_hash_or_issue": preregistration_hash_or_issue,
        "candidate_result_hash": candidate_result_hash,
        "acceptance_timestamp": ts,
        "review_commit_or_record": review_commit_or_record,
        "verdict": verdict,
        "highest_supported_scope": highest_supported_scope,
        "failed_boundaries": list(failed_boundaries),
        "audit_checks": dict(audit_checks or {}),
        "prev_event_sha256": prev_event_sha256,
    }
    body["event_sha256"] = _canonical_sha256(body)
    return body


def verify_registry_integrity(registry_data: Mapping[str, Any]) -> dict[str, Any]:
    """Verify append-only event hash chain, §7 authority separation, and node state parity."""

    mismatches: list[str] = []
    if registry_data.get("schema") != REGISTRY_SCHEMA:
        mismatches.append(f"unexpected registry schema: {registry_data.get('schema')!r}")

    nodes = registry_data.get("nodes")
    events = registry_data.get("events")
    if not isinstance(nodes, dict):
        return {"verified": False, "mismatches": ["registry missing 'nodes' mapping"]}
    if not isinstance(events, list):
        return {"verified": False, "mismatches": ["registry missing 'events' list"]}

    for node_id, node in nodes.items():
        status = node.get("status")
        if status not in VALID_REGISTRY_STATES:
            mismatches.append(f"node {node_id}: invalid status {status!r}")

    prev_hash = "GENESIS"
    last_status_by_node: dict[str, str] = {}
    for idx, ev in enumerate(events):
        if not isinstance(ev, dict):
            mismatches.append(f"event[{idx}]: not a mapping")
            continue
        if ev.get("prev_event_sha256") != prev_hash:
            mismatches.append(
                f"event[{idx}]: prev_event_sha256 mismatch "
                f"(expected {prev_hash}, got {ev.get('prev_event_sha256')})"
            )
        recorded_sha = ev.get("event_sha256")
        body = {k: v for k, v in ev.items() if k != "event_sha256"}
        computed_sha = _canonical_sha256(body)
        if recorded_sha != computed_sha:
            mismatches.append(
                f"event[{idx}]: event_sha256 tampered (recorded={recorded_sha}, "
                f"computed={computed_sha})"
            )
        prev_hash = str(recorded_sha or "")

        proposer = str(ev.get("proposer_id", "")).strip()
        acceptor = str(ev.get("acceptor", "")).strip()
        if not proposer or not acceptor or proposer == acceptor:
            mismatches.append(
                f"event[{idx}]: §7 authority separation violation "
                f"(proposer_id={proposer!r}, acceptor={acceptor!r})"
            )

        node_id = str(ev.get("registry_node", ""))
        from_s = str(ev.get("from_status", ""))
        to_s = str(ev.get("to_status", ""))
        if node_id not in nodes:
            mismatches.append(f"event[{idx}]: unknown registry_node {node_id!r}")
        else:
            if node_id in last_status_by_node and last_status_by_node[node_id] != from_s:
                mismatches.append(
                    f"event[{idx}]: non-contiguous transition for {node_id} "
                    f"(prev={last_status_by_node[node_id]!r} != from={from_s!r})"
                )
            try:
                validate_state_transition(from_s, to_s)
            except ValueError as exc:
                mismatches.append(f"event[{idx}]: {exc}")
            last_status_by_node[node_id] = to_s

    for node_id, expected_status in last_status_by_node.items():
        actual_status = nodes[node_id].get("status")
        if actual_status != expected_status:
            mismatches.append(
                f"node {node_id}: current status {actual_status!r} != "
                f"last event {expected_status!r}"
            )

    return {
        "verified": len(mismatches) == 0,
        "node_count": len(nodes),
        "event_count": len(events),
        "chain_tip_sha256": prev_hash,
        "mismatches": mismatches,
    }


def review_gi_v04_confirmatory_candidate(
    *,
    registry_data: Mapping[str, Any],
    node_id: str,
    plan_config: Mapping[str, Any],
    plan_sha256: str,
    evaluation: Mapping[str, Any],
    candidate_result_hash: str,
    run_summary: Mapping[str, Any] | None,
    acceptor_id: str,
    review_commit_or_record: str,
    min_s8_valid_contract_rate: float = 0.95,
    acceptance_timestamp: str | None = None,
) -> dict[str, Any]:
    """Independently review a GI-v0.4 confirmatory candidate and produce a §7 event."""

    reg_ver = verify_registry_integrity(registry_data)
    if not reg_ver["verified"]:
        raise ValueError(f"Registry integrity failed prior to review: {reg_ver['mismatches']}")
    if node_id not in registry_data["nodes"]:
        raise KeyError(f"Registry node not found: {node_id!r}")

    node = registry_data["nodes"][node_id]
    from_status = str(node["status"])
    proposer_id = str(
        evaluation.get("authority_separation", {}).get(
            "proposer_id",
            plan_config.get("authority_separation", {}).get("proposer_id", ""),
        )
    )
    if not acceptor_id or acceptor_id.strip() == proposer_id.strip():
        raise ValueError(
            f"§7 authority separation violation: acceptor_id ({acceptor_id!r}) "
            f"must differ from proposer_id ({proposer_id!r})"
        )

    audit_failures: list[str] = []

    # 1. Plan binding check
    node_prereg_sha = str(node.get("preregistration_plan_sha256", ""))
    if node_prereg_sha and node_prereg_sha != plan_sha256:
        audit_failures.append(
            f"plan_sha256 mismatch vs registry node ({plan_sha256} != {node_prereg_sha})"
        )
    if evaluation.get("plan_id") != plan_config.get("plan_id"):
        audit_failures.append(
            f"evaluation plan_id mismatch ({evaluation.get('plan_id')} != "
            f"{plan_config.get('plan_id')})"
        )
    if run_summary is not None and run_summary.get("plan_sha256") != plan_sha256:
        audit_failures.append("run_summary plan_sha256 does not match frozen plan_sha256")

    # 2. §8 Sampling Characterization check for every registered model
    model_fams = [str(m["family"]) for m in plan_config.get("models", [])]
    s8_map = evaluation.get("model_sampling_characterization_s8", {})
    for fam in model_fams:
        s8_entry = s8_map.get(fam)
        if not isinstance(s8_entry, Mapping):
            audit_failures.append(f"missing §8 characterization for model {fam}")
            continue
        metrics = s8_entry.get("sampling_metrics_s8", {})
        missing_m = [k for k in REQUIRED_S8_METRICS if k not in metrics]
        if missing_m:
            audit_failures.append(f"model {fam} missing §8 metrics: {missing_m}")
        elif float(metrics["valid_contract_rate"]) < min_s8_valid_contract_rate:
            audit_failures.append(
                f"model {fam} §8 valid_contract_rate {metrics['valid_contract_rate']} "
                f"< {min_s8_valid_contract_rate}"
            )

    # 3. Custody manifest verification & clean-room restore verification
    cust_map = evaluation.get("custody_verifications", {})
    for fam in model_fams:
        fam_cust = cust_map.get(fam, {})
        for track_key in (
            "track_a_normal",
            "track_a_inverted",
            "track_b_normal",
            "track_b_inverted",
        ):
            ver = fam_cust.get(track_key)
            if not isinstance(ver, Mapping) or not ver.get("verified"):
                audit_failures.append(f"custody verification failed/missing: {fam}/{track_key}")
            elif int(ver.get("legacy_telemetry_events", 0)) != 0:
                audit_failures.append(f"legacy telemetry events detected: {fam}/{track_key}")

    if run_summary is not None:
        anchors = run_summary.get("custody_anchors", [])
        if not anchors:
            audit_failures.append("run_summary contains zero custody_anchors")
        for anchor in anchors:
            cr = anchor.get("clean_room_restore", {})
            if not cr.get("verified"):
                audit_failures.append(
                    f"clean-room python -B restore not verified: {anchor.get('bundle_name')}"
                )

    # 4. Mandatory §2 result-record schema completeness
    hyps = evaluation.get("hypotheses", {})
    for hyp_key in (
        "H1_transfer_g2_primary",
        "H2_m5_ablation",
        "H3_hybrid_efficiency",
        "H4_adaptation_safety",
    ):
        hyp_models = hyps.get(hyp_key, {})
        for fam in model_fams:
            rec = hyp_models.get(fam)
            if not isinstance(rec, Mapping):
                audit_failures.append(f"missing §2 result record: {hyp_key}/{fam}")
                continue
            missing_f = [f for f in REQUIRED_S2_RESULT_FIELDS if f not in rec]
            if missing_f:
                audit_failures.append(f"{hyp_key}/{fam} missing §2 fields: {missing_f}")

    # 5. Determine lawful promotion status & boundaries (preserving §1 non-erasure)
    decisions = evaluation.get("decisions_by_model", {})
    h1_pass_models = [
        fam for fam in model_fams if bool(decisions.get(fam, {}).get("H1_transfer_g2_primary"))
    ]
    failed_boundaries: list[str] = []
    for fam in model_fams:
        d = decisions.get(fam, {})
        for gate_name in (
            "H1_transfer_g2_primary",
            "H1_g1_non_degradation",
            "H2_m5_ablation",
            "H3_hybrid_efficiency",
            "H4_adaptation_safety",
        ):
            if not bool(d.get(gate_name)):
                failed_boundaries.append(f"{fam}:{gate_name}")

    if audit_failures:
        to_status = from_status
        verdict = "rejected"
        highest_scope = "audit_blocked"
    elif len(h1_pass_models) == len(model_fams) and len(model_fams) >= 2:
        to_status = "model_generalized"
        verdict = "promoted"
        highest_scope = "G1_non_degradation+G2_cross_schema+G4_two_model_families"
    elif len(h1_pass_models) == 1:
        to_status = "discovery_supported"
        verdict = "promoted"
        highest_scope = f"G1_non_degradation+G2_cross_schema ({h1_pass_models[0]} single-model)"
    else:
        to_status = from_status
        verdict = "rejected"
        highest_scope = "below_H1_confirmation_threshold"

    prev_tip = reg_ver["chain_tip_sha256"]
    event = build_promotion_event(
        registry_node=node_id,
        from_status=from_status,
        to_status=to_status,
        proposer_id=proposer_id,
        acceptor=acceptor_id,
        preregistration_hash_or_issue=plan_sha256,
        candidate_result_hash=candidate_result_hash,
        review_commit_or_record=review_commit_or_record,
        verdict=verdict,
        highest_supported_scope=highest_scope,
        failed_boundaries=failed_boundaries,
        audit_checks={
            "passed": len(audit_failures) == 0,
            "failures": audit_failures,
            "h1_passing_models": h1_pass_models,
        },
        prev_event_sha256=prev_tip,
        acceptance_timestamp=acceptance_timestamp,
    )

    updated = copy.deepcopy(dict(registry_data))
    updated["nodes"][node_id]["status"] = to_status
    updated["nodes"][node_id]["highest_supported_scope"] = highest_scope
    updated["nodes"][node_id]["failed_boundaries"] = failed_boundaries
    updated["events"].append(event)

    post_ver = verify_registry_integrity(updated)
    if not post_ver["verified"]:
        raise RuntimeError(f"Post-review registry integrity failed: {post_ver['mismatches']}")

    return {
        "audit_passed": len(audit_failures) == 0,
        "audit_failures": audit_failures,
        "verdict": verdict,
        "from_status": from_status,
        "to_status": to_status,
        "highest_supported_scope": highest_scope,
        "failed_boundaries": failed_boundaries,
        "event": event,
        "updated_registry": updated,
        "post_registry_verification": post_ver,
    }


def apply_review_to_registry_file(
    *,
    registry_path: Path,
    node_id: str,
    plan_path: Path,
    evaluation_path: Path,
    acceptor_id: str,
    review_commit_or_record: str,
    run_summary_path: Path | None = None,
    expected_plan_sha256: str | None = None,
    apply: bool = False,
) -> dict[str, Any]:
    """Load artifacts from disk, run independent §7 review, and optionally persist."""

    plan_sha = _file_sha256(plan_path)
    if expected_plan_sha256 and plan_sha != expected_plan_sha256.strip().lower():
        raise ValueError(
            f"plan SHA-256 mismatch: actual={plan_sha} != expected={expected_plan_sha256}"
        )
    registry_data = json.loads(registry_path.read_text(encoding="utf-8"))
    plan_config = json.loads(plan_path.read_text(encoding="utf-8"))
    evaluation = json.loads(evaluation_path.read_text(encoding="utf-8"))
    candidate_hash = _file_sha256(evaluation_path)
    run_summary = (
        json.loads(run_summary_path.read_text(encoding="utf-8"))
        if run_summary_path is not None and run_summary_path.is_file()
        else None
    )

    review = review_gi_v04_confirmatory_candidate(
        registry_data=registry_data,
        node_id=node_id,
        plan_config=plan_config,
        plan_sha256=plan_sha,
        evaluation=evaluation,
        candidate_result_hash=candidate_hash,
        run_summary=run_summary,
        acceptor_id=acceptor_id,
        review_commit_or_record=review_commit_or_record,
    )
    if apply:
        registry_path.write_text(
            json.dumps(review["updated_registry"], indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    return review


__all__ = [
    "EVENT_SCHEMA",
    "PROSPECTIVE_LADDER",
    "REGISTRY_SCHEMA",
    "REQUIRED_S2_RESULT_FIELDS",
    "REQUIRED_S8_METRICS",
    "VALID_REGISTRY_STATES",
    "apply_review_to_registry_file",
    "build_promotion_event",
    "review_gi_v04_confirmatory_candidate",
    "validate_state_transition",
    "verify_registry_integrity",
]
