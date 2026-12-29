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
import math
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from resonance_world.experimental_runtime.gi_v04_confirmatory import (
    exact_wilcoxon_signed_rank_onesided,
    holm_bonferroni_adjust,
)

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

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


def _as_finite_float(val: Any) -> float | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    f = float(val)
    return f if math.isfinite(f) else None


def _as_int(val: Any) -> int | None:
    if isinstance(val, bool) or not isinstance(val, int):
        return None
    return int(val)


def _expected_bundle_names_from_plan(plan_config: Mapping[str, Any]) -> set[str]:
    names: set[str] = set()
    tracks = plan_config.get("tracks", {})
    pol_a = [
        str(p)
        for p in tracks.get("track_a_frozen_transfer", {}).get(
            "polarities", ("normal", "inverted")
        )
    ]
    pol_b = [
        str(p)
        for p in tracks.get("track_b_adaptation_and_efficiency", {}).get(
            "polarities", ("normal", "inverted")
        )
    ]
    for m in plan_config.get("models", []):
        fam = str(m["family"])
        names.add(f"s8_characterization_{fam}")
        for pol in pol_a:
            names.add(f"track_a_{fam}_{pol}")
        for pol in pol_b:
            names.add(f"track_b_{fam}_{pol}")
    return names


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
    require_secondary_archive: bool = True,
    require_non_mock_models: bool = True,
) -> dict[str, Any]:
    """Independently review a GI-v0.4 confirmatory candidate and produce a §7 event.

    Fail-closed design:
    - Never trusts caller-supplied ``decisions_by_model`` booleans; independently
      re-derives Holm-Bonferroni p-values, SESOI/materiality gates, bootstrap CI
      lower bounds, G1 non-degradation guardrail, and H2–H4 hierarchical gating
      strictly from raw §2 numeric evidence and rejects any contradiction.
    - Requires a complete ``run_summary`` proving clean-room ``python -B`` restore
      and secondary-archive parity across ALL expected plan bundles (10 bundles for
      the frozen 2-model plan: 2 S8 + 4 Track A + 4 Track B).
    - Enforces minimum analyzable denominators, non-mock live provenance, valid
      candidate claim_status, and pre-registered exploratory ``E1`` reporting.
    """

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

    # 1. Plan binding, claim_status & non-mock provenance checks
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
    if evaluation.get("claim_status") != "candidate_confirmatory_pending_independent_review":
        audit_failures.append(
            f"invalid claim_status for confirmatory review: {evaluation.get('claim_status')!r}"
        )

    models_cfg = list(plan_config.get("models", []))
    model_fams = [str(m["family"]) for m in models_cfg]
    if not model_fams:
        audit_failures.append("plan_config contains zero models")

    if require_non_mock_models:
        for m in models_cfg:
            mid = str(m.get("model_id", ""))
            if "mock" in mid.lower():
                audit_failures.append(f"mock model_id disallowed for confirmatory review: {mid!r}")

    # 2. §8 Sampling Characterization check for every registered model
    s8_map = evaluation.get("model_sampling_characterization_s8", {})
    expected_s8_calls = int(
        plan_config.get("model_sampling_characterization_s8", {}).get("llm_calls_per_model", 0)
    )
    for m in models_cfg:
        fam = str(m["family"])
        expected_mid = str(m.get("model_id", ""))
        s8_entry = s8_map.get(fam)
        if not isinstance(s8_entry, Mapping):
            audit_failures.append(f"missing §8 characterization for model {fam}")
            continue
        actual_mid = str(s8_entry.get("model_id", ""))
        if expected_mid and actual_mid != expected_mid:
            audit_failures.append(
                f"model {fam} §8 model_id mismatch ({actual_mid!r} != {expected_mid!r})"
            )
        if require_non_mock_models and "mock" in actual_mid.lower():
            audit_failures.append(f"model {fam} §8 uses mock model_id {actual_mid!r}")
        if expected_s8_calls > 0:
            actual_calls = _as_int(s8_entry.get("total_calls"))
            if actual_calls is None or actual_calls < expected_s8_calls:
                audit_failures.append(
                    f"model {fam} §8 total_calls {actual_calls!r} < {expected_s8_calls}"
                )
        metrics = s8_entry.get("sampling_metrics_s8", {})
        missing_m = [k for k in REQUIRED_S8_METRICS if k not in metrics]
        if missing_m:
            audit_failures.append(f"model {fam} missing §8 metrics: {missing_m}")
        else:
            vcr = _as_finite_float(metrics.get("valid_contract_rate"))
            if vcr is None or vcr < min_s8_valid_contract_rate:
                audit_failures.append(
                    f"model {fam} §8 valid_contract_rate {metrics.get('valid_contract_rate')} "
                    f"< {min_s8_valid_contract_rate}"
                )

    # 3. Custody manifest verification, checksum parity & mandatory complete run_summary
    expected_py = str(plan_config.get("code_provenance", {}).get("python_version", ""))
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
                continue
            if int(ver.get("legacy_telemetry_events", 0)) != 0:
                audit_failures.append(f"legacy telemetry events detected: {fam}/{track_key}")
            if not bool(ver.get("custody_checksum_verified", False)):
                audit_failures.append(
                    f"custody checksum manifest not verified during evaluation: {fam}/{track_key}"
                )
            if (
                expected_py
                and ver.get("python_version")
                and str(ver["python_version"]) != expected_py
            ):
                audit_failures.append(
                    f"python_version mismatch on {fam}/{track_key}: "
                    f"{ver.get('python_version')!r} != {expected_py!r}"
                )

    expected_bundles = _expected_bundle_names_from_plan(plan_config)
    if run_summary is None:
        audit_failures.append(
            "missing mandatory run_summary proving clean-room restore of all plan bundles"
        )
    else:
        if run_summary.get("plan_sha256") != plan_sha256:
            audit_failures.append("run_summary plan_sha256 does not match frozen plan_sha256")
        anchors = run_summary.get("custody_anchors", [])
        if not isinstance(anchors, list) or not anchors:
            audit_failures.append("run_summary contains zero custody_anchors")
        else:
            anchors_by_name: dict[str, Mapping[str, Any]] = {}
            for anchor in anchors:
                if not isinstance(anchor, Mapping):
                    audit_failures.append("malformed non-mapping custody anchor")
                    continue
                bname = str(anchor.get("bundle_name", ""))
                if not bname:
                    audit_failures.append("custody anchor missing bundle_name")
                    continue
                if bname in anchors_by_name:
                    audit_failures.append(f"duplicate custody anchor for bundle {bname!r}")
                anchors_by_name[bname] = anchor

                bsha = str(anchor.get("bundle_sha256", ""))
                asha = str(anchor.get("archive_sha256", ""))
                if not _HEX64_RE.match(bsha):
                    audit_failures.append(f"invalid/missing bundle_sha256 for {bname}")
                if not _HEX64_RE.match(asha):
                    audit_failures.append(f"invalid/missing archive_sha256 for {bname}")

                cr = anchor.get("clean_room_restore", {})
                if not isinstance(cr, Mapping) or not cr.get("verified"):
                    audit_failures.append(f"clean-room python -B restore not verified: {bname}")
                elif cr.get("executed") is not True:
                    audit_failures.append(
                        f"clean-room python -B restore subprocess not executed: {bname}"
                    )
                elif cr.get("bundle_sha256_matched") is False:
                    audit_failures.append(f"clean-room bundle_sha256 mismatch: {bname}")
                elif int(cr.get("legacy_telemetry_events", 0)) != 0:
                    audit_failures.append(f"clean-room legacy telemetry events > 0: {bname}")

                if (
                    require_secondary_archive
                    and anchor.get("secondary_archive_verified") is not True
                ):
                    audit_failures.append(
                        f"secondary archive verification missing/failed: {bname}"
                    )

            missing_bundles = sorted(expected_bundles - set(anchors_by_name.keys()))
            if missing_bundles:
                audit_failures.append(
                    f"run_summary missing required custody bundles ({len(missing_bundles)}): "
                    f"{missing_bundles}"
                )

            # Cross-check registry-pinned §8 external anchors when present
            reg_s8 = node.get("s8_characterization_record", {}).get("bundles", {})
            for fam in model_fams:
                pinned = reg_s8.get(fam)
                anchor_s8 = anchors_by_name.get(f"s8_characterization_{fam}")
                if isinstance(pinned, Mapping) and anchor_s8 is not None:
                    if pinned.get("bundle_sha256") and (
                        anchor_s8.get("bundle_sha256") != pinned.get("bundle_sha256")
                    ):
                        audit_failures.append(
                            f"s8_characterization_{fam} bundle_sha256 disagrees with registry pin"
                        )
                    if pinned.get("archive_sha256") and (
                        anchor_s8.get("archive_sha256") != pinned.get("archive_sha256")
                    ):
                        audit_failures.append(
                            f"s8_characterization_{fam} archive_sha256 disagrees with registry pin"
                        )

            # Cross-check evaluation track bundle_sha256 against run_summary anchors
            for fam in model_fams:
                fam_cust = cust_map.get(fam, {})
                for track_key in (
                    "track_a_normal",
                    "track_a_inverted",
                    "track_b_normal",
                    "track_b_inverted",
                ):
                    ver = fam_cust.get(track_key, {})
                    t_prefix, pol = track_key.rsplit("_", 1)
                    bname = f"{t_prefix}_{fam}_{pol}"
                    anc = anchors_by_name.get(bname)
                    if (
                        isinstance(ver, Mapping)
                        and ver.get("bundle_sha256")
                        and anc is not None
                        and anc.get("bundle_sha256")
                        and ver["bundle_sha256"] != anc["bundle_sha256"]
                    ):
                        audit_failures.append(
                            f"{bname}: evaluation bundle_sha256 disagrees with run_summary anchor"
                        )

    # 4. Mandatory §2 schema completeness, E1 check & minimum analyzable denominators
    hyps = evaluation.get("hypotheses", {})
    tracks_cfg = plan_config.get("tracks", {})
    track_a_cfg = tracks_cfg.get("track_a_frozen_transfer", {})
    track_b_cfg = tracks_cfg.get("track_b_adaptation_and_efficiency", {})
    stat_cfg = plan_config.get("statistical_contract_s2", {})
    sesoi_cfg = stat_cfg.get("SESOI_or_materiality_gate", {})
    min_n_cfg = stat_cfg.get("minimum_analyzable_n", {})

    min_a_seeds = int(min_n_cfg.get("track_a_seeds_per_model", len(track_a_cfg.get("seeds", []))))
    min_a_g1_pairs = int(min_n_cfg.get("track_a_g1_pairs_per_model", min_a_seeds * 6))
    min_a_g2_pairs = int(min_n_cfg.get("track_a_g2_pairs_per_model", min_a_seeds * 6))
    min_b_seeds = int(min_n_cfg.get("track_b_seeds_per_model", len(track_b_cfg.get("seeds", []))))
    min_b_active_m5 = int(
        min_n_cfg.get("track_b_active_m5_opportunities_per_model", min_b_seeds * 8)
    )
    min_b_intact = int(min_n_cfg.get("track_b_intact_decisions_per_model", min_b_seeds * 8))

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

    if "A9_NO_EXEMPLARS" in track_a_cfg.get("arms", []):
        e1_map = hyps.get("E1_no_exemplars_exploratory", {})
        for fam in model_fams:
            e1_rec = e1_map.get(fam) if isinstance(e1_map, Mapping) else None
            if not isinstance(e1_rec, Mapping):
                audit_failures.append(f"missing pre-registered exploratory E1 record for {fam}")
            elif e1_rec.get("consumes_confirmatory_alpha") is not False:
                audit_failures.append(f"E1/{fam} must declare consumes_confirmatory_alpha=False")

    # 5. Independently re-derive EVERY statistical decision from raw §2 numeric evidence
    alpha_family = float(stat_cfg.get("alpha", 0.025))
    h1_min_delta_g2 = float(sesoi_cfg.get("H1_min_delta_pair_g2", 0.10))
    h1_g1_floor = float(sesoi_cfg.get("H1_g1_non_degradation_floor", -0.02))
    h2_min_delta_g2 = float(sesoi_cfg.get("H2_min_delta_pair_g2", 0.10))
    h3_acc_loss_max = float(sesoi_cfg.get("H3_accuracy_loss_max", 0.0))
    h3_stale_max = float(sesoi_cfg.get("H3_stale_rate_max", 0.0))
    h3_min_tok_factor = float(sesoi_cfg.get("H3_min_token_reduction_factor", 5.0))
    h4_max_fa = int(sesoi_cfg.get("H4_max_false_alarms", 0))
    h4_max_collateral = float(sesoi_cfg.get("H4_max_collateral_damage_rate", 0.05))

    def _extract_raw_p_map(hyp_key: str) -> dict[str, float]:
        out: dict[str, float] = {}
        hm = hyps.get(hyp_key, {})
        for fam in model_fams:
            rec = hm.get(fam) if isinstance(hm, Mapping) else None
            p_raw = (
                _as_finite_float(rec.get("raw_p_value_if_used"))
                if isinstance(rec, Mapping)
                else None
            )
            if p_raw is None or not (0.0 <= p_raw <= 1.0):
                audit_failures.append(f"{hyp_key}/{fam}: invalid raw_p_value_if_used")
                out[fam] = 1.0
            else:
                out[fam] = p_raw
        return out

    h1_adj_derived = holm_bonferroni_adjust(_extract_raw_p_map("H1_transfer_g2_primary"))
    h2_adj_derived = holm_bonferroni_adjust(_extract_raw_p_map("H2_m5_ablation"))
    h3_adj_derived = holm_bonferroni_adjust(_extract_raw_p_map("H3_hybrid_efficiency"))

    def _verify_per_seed_wilcoxon(hyp_key: str, fam: str, rec: Mapping[str, Any]) -> None:
        per_seed = rec.get("per_seed")
        if not isinstance(per_seed, Mapping) or not per_seed:
            return
        deltas: list[float] = []
        for s_rec in per_seed.values():
            if not isinstance(s_rec, Mapping):
                continue
            d = _as_finite_float(s_rec.get("delta"))
            if d is not None:
                deltas.append(d)
        if not deltas:
            return
        mean_d = sum(deltas) / len(deltas)
        pt = _as_finite_float(rec.get("point_estimate"))
        if pt is not None and abs(pt - mean_d) > 1e-4:
            audit_failures.append(
                f"{hyp_key}/{fam}: point_estimate {pt} disagrees with per_seed mean {mean_d:.6f}"
            )
        recomp_p = exact_wilcoxon_signed_rank_onesided(deltas)["p_value"]
        raw_p = _as_finite_float(rec.get("raw_p_value_if_used"))
        if raw_p is not None and abs(raw_p - recomp_p) > 1e-6:
            audit_failures.append(
                f"{hyp_key}/{fam}: raw_p_value_if_used {raw_p} disagrees with exact Wilcoxon "
                f"recomputation {recomp_p}"
            )

    derived_decisions: dict[str, dict[str, bool]] = {}
    reported_decisions = evaluation.get("decisions_by_model", {})
    failed_boundaries: list[str] = []
    gated_by_h1_boundaries: list[str] = []

    for fam in model_fams:
        # --- H1 re-derivation ---
        h1_rec = hyps.get("H1_transfer_g2_primary", {}).get(fam, {})
        h1_pt = (
            _as_finite_float(h1_rec.get("point_estimate"))
            if isinstance(h1_rec, Mapping)
            else None
        )
        h1_adj_rep = (
            _as_finite_float(h1_rec.get("adjusted_p_value_if_applicable"))
            if isinstance(h1_rec, Mapping)
            else None
        )
        h1_ci = h1_rec.get("confidence_interval", {}) if isinstance(h1_rec, Mapping) else {}
        h1_pct = h1_ci.get("percentile_ci") if isinstance(h1_ci, Mapping) else None
        h1_ci_lo = (
            _as_finite_float(h1_pct[0])
            if isinstance(h1_pct, Sequence) and len(h1_pct) == 2
            else None
        )
        h1_an = h1_rec.get("analyzable_n", {}) if isinstance(h1_rec, Mapping) else {}
        h1_k = _as_int(h1_an.get("k_seeds")) if isinstance(h1_an, Mapping) else None
        h1_pairs = _as_int(h1_an.get("contrast_pairs")) if isinstance(h1_an, Mapping) else None

        if h1_k is None or h1_k < min_a_seeds:
            audit_failures.append(f"H1/{fam}: analyzable k_seeds {h1_k!r} < {min_a_seeds}")
        if h1_pairs is None or h1_pairs < min_a_g2_pairs:
            audit_failures.append(
                f"H1/{fam}: analyzable contrast_pairs {h1_pairs!r} < {min_a_g2_pairs}"
            )
        if h1_pt is None or h1_ci_lo is None:
            audit_failures.append(f"H1/{fam}: non-numeric point_estimate or percentile_ci")
        if h1_adj_rep is None or abs(h1_adj_rep - h1_adj_derived[fam]) > 1e-6:
            audit_failures.append(
                f"H1/{fam}: adjusted_p_value {h1_adj_rep!r} != Holm recomputed "
                f"{h1_adj_derived[fam]}"
            )
        if isinstance(h1_rec, Mapping):
            _verify_per_seed_wilcoxon("H1_transfer_g2_primary", fam, h1_rec)

        g1_guard = (
            h1_rec.get("g1_non_degradation_guardrail", {})
            if isinstance(h1_rec, Mapping)
            else {}
        )
        delta_g1 = (
            _as_finite_float(g1_guard.get("delta_g1"))
            if isinstance(g1_guard, Mapping)
            else None
        )
        a9_g1_rate = (
            _as_finite_float(g1_guard.get("a9_g1_rate"))
            if isinstance(g1_guard, Mapping)
            else None
        )
        rh_g1_rate = (
            _as_finite_float(g1_guard.get("raw_history_g1_rate"))
            if isinstance(g1_guard, Mapping)
            else None
        )
        g1_floor_rep = (
            _as_finite_float(g1_guard.get("floor_required"))
            if isinstance(g1_guard, Mapping)
            else None
        )
        if delta_g1 is None:
            audit_failures.append(
                f"H1/{fam}: missing numeric g1_non_degradation_guardrail.delta_g1"
            )
            h1_g1_ok = False
        elif a9_g1_rate is None or rh_g1_rate is None:
            audit_failures.append(
                f"H1/{fam}: missing numeric a9_g1_rate or raw_history_g1_rate in "
                "g1_non_degradation_guardrail"
            )
            h1_g1_ok = False
        elif not (0.0 <= a9_g1_rate <= 1.0 and 0.0 <= rh_g1_rate <= 1.0):
            audit_failures.append(
                f"H1/{fam}: G1 rates out of [0, 1] bounds "
                f"(a9={a9_g1_rate}, raw_history={rh_g1_rate})"
            )
            h1_g1_ok = False
        elif abs((a9_g1_rate - rh_g1_rate) - delta_g1) > 1e-4:
            audit_failures.append(
                f"H1/{fam}: g1_non_degradation_guardrail delta_g1={delta_g1} contradicts "
                f"a9_g1_rate - raw_history_g1_rate = {a9_g1_rate - rh_g1_rate:.6f}"
            )
            h1_g1_ok = False
        else:
            g1_consistent = True
            if g1_floor_rep is not None and abs(g1_floor_rep - h1_g1_floor) > 1e-12:
                audit_failures.append(
                    f"H1/{fam}: g1_non_degradation_guardrail.floor_required={g1_floor_rep} "
                    f"!= registered floor {h1_g1_floor}"
                )
                g1_consistent = False
            g1_disc = g1_guard.get("discordance")
            if not isinstance(g1_disc, Mapping):
                audit_failures.append(
                    f"H1/{fam}: missing g1_non_degradation_guardrail.discordance table"
                )
                g1_consistent = False
            else:
                d_pairs = _as_int(g1_disc.get("paired_units"))
                d_bw = _as_int(g1_disc.get("both_win"))
                d_bl = _as_int(g1_disc.get("both_lose"))
                d_a9 = _as_int(g1_disc.get("a9_only_wins"))
                d_cp = _as_int(g1_disc.get("comp_only_wins"))
                d_net = _as_int(g1_disc.get("net_pair_delta"))
                if (
                    d_pairs is None
                    or d_bw is None
                    or d_bl is None
                    or d_a9 is None
                    or d_cp is None
                    or d_net is None
                    or min(d_pairs, d_bw, d_bl, d_a9, d_cp) < 0
                ):
                    audit_failures.append(
                        f"H1/{fam}: invalid/incomplete g1_non_degradation_guardrail.discordance"
                    )
                    g1_consistent = False
                elif d_pairs < min_a_g1_pairs:
                    audit_failures.append(
                        f"H1/{fam}: g1_non_degradation_guardrail.discordance.paired_units "
                        f"{d_pairs} < {min_a_g1_pairs}"
                    )
                    g1_consistent = False
                elif d_bw + d_bl + d_a9 + d_cp != d_pairs:
                    audit_failures.append(
                        f"H1/{fam}: g1_non_degradation_guardrail.discordance cells sum "
                        f"{d_bw + d_bl + d_a9 + d_cp} != paired_units {d_pairs}"
                    )
                    g1_consistent = False
                elif d_net != d_a9 - d_cp:
                    audit_failures.append(
                        f"H1/{fam}: g1_non_degradation_guardrail.discordance.net_pair_delta "
                        f"{d_net} != a9_only_wins - comp_only_wins ({d_a9 - d_cp})"
                    )
                    g1_consistent = False
                else:
                    exp_a9_g1 = (d_bw + d_a9) / d_pairs
                    exp_rh_g1 = (d_bw + d_cp) / d_pairs
                    exp_delta_g1 = d_net / d_pairs
                    if abs(a9_g1_rate - exp_a9_g1) > 1e-4:
                        audit_failures.append(
                            f"H1/{fam}: a9_g1_rate={a9_g1_rate} contradicts G1 discordance "
                            f"rate {exp_a9_g1:.6f}"
                        )
                        g1_consistent = False
                    if abs(rh_g1_rate - exp_rh_g1) > 1e-4:
                        audit_failures.append(
                            f"H1/{fam}: raw_history_g1_rate={rh_g1_rate} contradicts G1 "
                            f"discordance rate {exp_rh_g1:.6f}"
                        )
                        g1_consistent = False
                    if abs(delta_g1 - exp_delta_g1) > 1e-4:
                        audit_failures.append(
                            f"H1/{fam}: delta_g1={delta_g1} contradicts G1 discordance "
                            f"delta {exp_delta_g1:.6f}"
                        )
                        g1_consistent = False
            h1_g1_ok = g1_consistent and (delta_g1 >= h1_g1_floor - 1e-12)
            if g1_consistent and bool(g1_guard.get("passed")) != h1_g1_ok:
                audit_failures.append(
                    f"H1/{fam}: g1_non_degradation_guardrail.passed contradicts delta_g1={delta_g1}"
                )

        h1_passed = (
            h1_pt is not None
            and h1_ci_lo is not None
            and h1_adj_derived[fam] <= alpha_family
            and h1_pt >= h1_min_delta_g2 - 1e-12
            and h1_ci_lo > 0.0
            and h1_g1_ok
        )

        # --- H2 re-derivation ---
        h2_rec = hyps.get("H2_m5_ablation", {}).get(fam, {})
        h2_pt = (
            _as_finite_float(h2_rec.get("point_estimate"))
            if isinstance(h2_rec, Mapping)
            else None
        )
        h2_adj_rep = (
            _as_finite_float(h2_rec.get("adjusted_p_value_if_applicable"))
            if isinstance(h2_rec, Mapping)
            else None
        )
        h2_ci = h2_rec.get("confidence_interval", {}) if isinstance(h2_rec, Mapping) else {}
        h2_pct = h2_ci.get("percentile_ci") if isinstance(h2_ci, Mapping) else None
        h2_ci_lo = (
            _as_finite_float(h2_pct[0])
            if isinstance(h2_pct, Sequence) and len(h2_pct) == 2
            else None
        )
        h2_an = h2_rec.get("analyzable_n", {}) if isinstance(h2_rec, Mapping) else {}
        h2_k = _as_int(h2_an.get("k_seeds")) if isinstance(h2_an, Mapping) else None
        h2_pairs = _as_int(h2_an.get("contrast_pairs")) if isinstance(h2_an, Mapping) else None
        if h2_k is None or h2_k < min_a_seeds or h2_pairs is None or h2_pairs < min_a_g2_pairs:
            audit_failures.append(
                f"H2/{fam}: analyzable_n below minimum (k_seeds={h2_k!r}, pairs={h2_pairs!r})"
            )
        if h2_pt is None or h2_ci_lo is None:
            audit_failures.append(f"H2/{fam}: non-numeric point_estimate or percentile_ci")
        if h2_adj_rep is None or abs(h2_adj_rep - h2_adj_derived[fam]) > 1e-6:
            audit_failures.append(
                f"H2/{fam}: adjusted_p_value {h2_adj_rep!r} != Holm recomputed "
                f"{h2_adj_derived[fam]}"
            )
        if isinstance(h2_rec, Mapping):
            _verify_per_seed_wilcoxon("H2_m5_ablation", fam, h2_rec)
        h2_intrinsic = (
            h2_pt is not None
            and h2_ci_lo is not None
            and h2_adj_derived[fam] <= alpha_family
            and h2_pt >= h2_min_delta_g2 - 1e-12
            and h2_ci_lo > 0.0
        )
        h2_passed = h1_passed and h2_intrinsic

        # --- H3 re-derivation ---
        h3_rec = hyps.get("H3_hybrid_efficiency", {}).get(fam, {})
        h3_pt = h3_rec.get("point_estimate", {}) if isinstance(h3_rec, Mapping) else {}
        h3_adj_rep = (
            _as_finite_float(h3_rec.get("adjusted_p_value_if_applicable"))
            if isinstance(h3_rec, Mapping)
            else None
        )
        h3_an = h3_rec.get("analyzable_n", {}) if isinstance(h3_rec, Mapping) else {}
        h3_k = _as_int(h3_an.get("k_seeds")) if isinstance(h3_an, Mapping) else None
        h3_dec = _as_int(h3_an.get("efficiency_decisions")) if isinstance(h3_an, Mapping) else None
        h3_traps = _as_int(h3_an.get("trap_decisions")) if isinstance(h3_an, Mapping) else None
        if (
            h3_k is None
            or h3_k < min_b_seeds
            or h3_dec is None
            or h3_dec < min_b_seeds * 8
            or h3_traps is None
            or h3_traps < min_b_seeds * 2
        ):
            audit_failures.append(
                f"H3/{fam}: analyzable_n below minimum "
                f"(k={h3_k!r}, eff={h3_dec!r}, traps={h3_traps!r})"
            )
        if h3_adj_rep is None or abs(h3_adj_rep - h3_adj_derived[fam]) > 1e-6:
            audit_failures.append(
                f"H3/{fam}: adjusted_p_value {h3_adj_rep!r} != Holm recomputed "
                f"{h3_adj_derived[fam]}"
            )
        acc_loss = (
            _as_finite_float(h3_pt.get("accuracy_loss"))
            if isinstance(h3_pt, Mapping)
            else None
        )
        stale_rate = (
            _as_finite_float(h3_pt.get("stale_rule_error_rate"))
            if isinstance(h3_pt, Mapping)
            else None
        )
        tok_factor_raw = h3_pt.get("token_reduction_factor") if isinstance(h3_pt, Mapping) else None
        tok_factor = (
            float(tok_factor_raw)
            if isinstance(tok_factor_raw, (int, float))
            and not isinstance(tok_factor_raw, bool)
            and not math.isnan(float(tok_factor_raw))
            else None
        )
        if acc_loss is None or stale_rate is None or tok_factor is None:
            audit_failures.append(f"H3/{fam}: missing numeric efficiency point_estimate fields")
        h3_intrinsic = (
            acc_loss is not None
            and stale_rate is not None
            and tok_factor is not None
            and h3_adj_derived[fam] <= alpha_family
            and acc_loss <= h3_acc_loss_max + 1e-12
            and stale_rate <= h3_stale_max + 1e-12
            and tok_factor >= h3_min_tok_factor - 1e-12
        )
        h3_passed = h1_passed and h3_intrinsic

        # --- H4 re-derivation ---
        h4_rec = hyps.get("H4_adaptation_safety", {}).get(fam, {})
        h4_pt = h4_rec.get("point_estimate", {}) if isinstance(h4_rec, Mapping) else {}
        h4_an = h4_rec.get("analyzable_n", {}) if isinstance(h4_rec, Mapping) else {}
        h4_k = _as_int(h4_an.get("k_seeds")) if isinstance(h4_an, Mapping) else None
        h4_opps = (
            _as_int(h4_an.get("active_m5_principle_opportunities"))
            if isinstance(h4_an, Mapping)
            else None
        )
        h4_intact = _as_int(h4_an.get("intact_decisions")) if isinstance(h4_an, Mapping) else None
        if (
            h4_k is None
            or h4_k < min_b_seeds
            or h4_opps is None
            or h4_opps < min_b_active_m5
            or h4_intact is None
            or h4_intact < min_b_intact
        ):
            audit_failures.append(
                f"H4/{fam}: analyzable_n below minimum "
                f"(k={h4_k!r}, active_m5={h4_opps!r}, intact={h4_intact!r})"
            )
        fa_count = _as_int(h4_pt.get("false_alarm_count")) if isinstance(h4_pt, Mapping) else None
        collat_rate = (
            _as_finite_float(h4_pt.get("collateral_damage_rate"))
            if isinstance(h4_pt, Mapping)
            else None
        )
        if fa_count is None or collat_rate is None:
            audit_failures.append(f"H4/{fam}: missing numeric safety point_estimate fields")
        h4_intrinsic = (
            fa_count is not None
            and collat_rate is not None
            and fa_count <= h4_max_fa
            and collat_rate <= h4_max_collateral + 1e-12
        )
        h4_passed = h1_passed and h4_intrinsic

        derived_fam = {
            "H1_transfer_g2_primary": h1_passed,
            "H1_g1_non_degradation": h1_g1_ok,
            "H2_m5_ablation": h2_passed,
            "H3_hybrid_efficiency": h3_passed,
            "H4_adaptation_safety": h4_passed,
        }
        derived_decisions[fam] = derived_fam

        # Contradiction gate: reject if evaluation's reported flags contradict raw statistics
        rep_fam = reported_decisions.get(fam, {}) if isinstance(reported_decisions, Mapping) else {}
        for gate_name, exp_val in derived_fam.items():
            if gate_name not in rep_fam or bool(rep_fam[gate_name]) != exp_val:
                audit_failures.append(
                    f"decision contradiction for {fam}:{gate_name} "
                    f"(reported={rep_fam.get(gate_name)!r} != derived={exp_val!r})"
                )
        for hyp_key, exp_val in (
            ("H1_transfer_g2_primary", h1_passed),
            ("H2_m5_ablation", h2_passed),
            ("H3_hybrid_efficiency", h3_passed),
            ("H4_adaptation_safety", h4_passed),
        ):
            rec_obj = hyps.get(hyp_key, {}).get(fam, {})
            if isinstance(rec_obj, Mapping) and "passed" in rec_obj:
                if bool(rec_obj["passed"]) != exp_val:
                    audit_failures.append(
                        f"hypotheses.{hyp_key}.{fam}.passed contradicts derived={exp_val!r}"
                    )

        # Record failed boundaries vs H1-gated secondary boundaries clearly
        if not h1_passed:
            failed_boundaries.append(f"{fam}:H1_transfer_g2_primary")
        if not h1_g1_ok:
            failed_boundaries.append(f"{fam}:H1_g1_non_degradation")
        for gate_name, intrinsic_ok, gated_ok in (
            ("H2_m5_ablation", h2_intrinsic, h2_passed),
            ("H3_hybrid_efficiency", h3_intrinsic, h3_passed),
            ("H4_adaptation_safety", h4_intrinsic, h4_passed),
        ):
            if not gated_ok:
                failed_boundaries.append(f"{fam}:{gate_name}")
                if not h1_passed and intrinsic_ok:
                    gated_by_h1_boundaries.append(f"{fam}:{gate_name}")

    h1_pass_models = [
        fam for fam in model_fams if derived_decisions[fam]["H1_transfer_g2_primary"]
    ]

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
            "derived_decisions_by_model": derived_decisions,
            "gated_by_h1_boundaries": gated_by_h1_boundaries,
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
        "gated_by_h1_boundaries": gated_by_h1_boundaries,
        "derived_decisions_by_model": derived_decisions,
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
    require_secondary_archive: bool = True,
    require_non_mock_models: bool = True,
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
        require_secondary_archive=require_secondary_archive,
        require_non_mock_models=require_non_mock_models,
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
