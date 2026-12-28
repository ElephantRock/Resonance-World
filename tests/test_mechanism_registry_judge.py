"""Zero-GPU tests for Independent §7 ERL Judge and Append-Only Mechanism Registry."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from resonance_world.experimental_runtime.mechanism_registry import (
    REQUIRED_S2_RESULT_FIELDS,
    REQUIRED_S8_METRICS,
    apply_review_to_registry_file,
    build_promotion_event,
    review_gi_v04_confirmatory_candidate,
    validate_state_transition,
    verify_registry_integrity,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_sample_s2_record() -> dict[str, Any]:
    return {k: f"val_{k}" for k in REQUIRED_S2_RESULT_FIELDS}


def _make_sample_evaluation(
    *,
    plan_id: str = "gi-v04-confirmatory-campaign-202706",
    gemma_h1: bool = True,
    qwen_h1: bool = True,
    gemma_h4: bool = True,
    qwen_h4: bool = True,
    s8_valid_rate: float = 1.0,
    custody_ok: bool = True,
    proposer_id: str = "gi_v04_confirmatory_executor",
) -> dict[str, Any]:
    def _s8() -> dict[str, Any]:
        m = {k: 0.0 for k in REQUIRED_S8_METRICS}
        m["valid_contract_rate"] = s8_valid_rate
        return {"model_id": "m", "sampling_metrics_s8": m, "total_calls": 60}

    def _cust() -> dict[str, Any]:
        return {
            "track_a_normal": {"verified": custody_ok, "legacy_telemetry_events": 0},
            "track_a_inverted": {"verified": custody_ok, "legacy_telemetry_events": 0},
            "track_b_normal": {"verified": custody_ok, "legacy_telemetry_events": 0},
            "track_b_inverted": {"verified": custody_ok, "legacy_telemetry_events": 0},
        }

    return {
        "schema": "rw-gi-v0.4-confirmatory-evaluation-v1",
        "plan_id": plan_id,
        "claim_status": "candidate_confirmatory_pending_independent_review",
        "authority_separation": {
            "proposer_id": proposer_id,
            "acceptor_id": "independent_erl_judge",
            "invariant": "proposer_id != acceptor_id",
        },
        "model_sampling_characterization_s8": {"gemma4": _s8(), "qwen3": _s8()},
        "custody_verifications": {"gemma4": _cust(), "qwen3": _cust()},
        "decisions_by_model": {
            "gemma4": {
                "H1_transfer_g2_primary": gemma_h1,
                "H1_g1_non_degradation": gemma_h1,
                "H2_m5_ablation": gemma_h1,
                "H3_hybrid_efficiency": gemma_h1,
                "H4_adaptation_safety": gemma_h1 and gemma_h4,
            },
            "qwen3": {
                "H1_transfer_g2_primary": qwen_h1,
                "H1_g1_non_degradation": qwen_h1,
                "H2_m5_ablation": qwen_h1,
                "H3_hybrid_efficiency": qwen_h1,
                "H4_adaptation_safety": qwen_h1 and qwen_h4,
            },
        },
        "hypotheses": {
            "H1_transfer_g2_primary": {
                "gemma4": _make_sample_s2_record(),
                "qwen3": _make_sample_s2_record(),
            },
            "H2_m5_ablation": {
                "gemma4": _make_sample_s2_record(),
                "qwen3": _make_sample_s2_record(),
            },
            "H3_hybrid_efficiency": {
                "gemma4": _make_sample_s2_record(),
                "qwen3": _make_sample_s2_record(),
            },
            "H4_adaptation_safety": {
                "gemma4": _make_sample_s2_record(),
                "qwen3": _make_sample_s2_record(),
            },
        },
    }


def _make_sample_run_summary(plan_sha: str, clean_room_ok: bool = True) -> dict[str, Any]:
    return {
        "plan_sha256": plan_sha,
        "custody_anchors": [
            {
                "bundle_name": "track_a_gemma4_normal",
                "clean_room_restore": {"verified": clean_room_ok},
            }
        ],
    }


def test_checked_in_mechanism_registry_integrity_and_plan_binding() -> None:
    """Checked-in configs/mechanism-registry-v0.1.json verifies cleanly and matches plan SHA."""

    import hashlib

    reg_path = REPO_ROOT / "configs" / "mechanism-registry-v0.1.json"
    plan_path = REPO_ROOT / "configs" / "gi-v04-confirmatory-plan.json"
    reg = json.loads(reg_path.read_text(encoding="utf-8"))
    ver = verify_registry_integrity(reg)
    assert ver["verified"] is True, ver
    assert ver["node_count"] == 1
    assert ver["event_count"] == 0

    node = reg["nodes"]["gi_v04_m5_abstract_principles"]
    assert node["status"] == "proposed"
    actual_plan_sha = hashlib.sha256(plan_path.read_bytes()).hexdigest()
    assert node["preregistration_plan_sha256"] == actual_plan_sha
    assert node["s8_characterization_record"]["completed"] is True


def test_state_ladder_and_authority_separation_invariants() -> None:
    """§1/§4 block posthoc_motivated->discovery_supported; §7 blocks proposer == acceptor."""

    validate_state_transition("posthoc_motivated", "proposed")
    validate_state_transition("proposed", "model_generalized")

    with pytest.raises(ValueError, match="posthoc_motivated may ONLY transition to 'proposed'"):
        validate_state_transition("posthoc_motivated", "discovery_supported")

    with pytest.raises(ValueError, match="cannot downgrade"):
        validate_state_transition("model_generalized", "proposed")

    with pytest.raises(ValueError, match="authority separation violation"):
        build_promotion_event(
            registry_node="gi_v04_m5_abstract_principles",
            from_status="proposed",
            to_status="discovery_supported",
            proposer_id="same_agent",
            acceptor="same_agent",
            preregistration_hash_or_issue="abc",
            candidate_result_hash="def",
            review_commit_or_record="pr-999",
            verdict="promoted",
            highest_supported_scope="G2",
        )


def test_independent_judge_promotion_single_model_rejection_and_h4_non_erasure() -> None:
    """Judge promotes 2-model/1-model cleanly, rejects failures, and preserves H1-H3 if H4 fails."""

    reg = json.loads((REPO_ROOT / "configs" / "mechanism-registry-v0.1.json").read_text("utf-8"))
    plan = json.loads((REPO_ROOT / "configs" / "gi-v04-confirmatory-plan.json").read_text("utf-8"))
    plan_sha = reg["nodes"]["gi_v04_m5_abstract_principles"]["preregistration_plan_sha256"]

    # 1. Both models pass H1 (with H4 failure on qwen3 -> recorded in failed_boundaries, not erased)
    ev_both = _make_sample_evaluation(gemma_h1=True, qwen_h1=True, qwen_h4=False)
    res_both = review_gi_v04_confirmatory_candidate(
        registry_data=reg,
        node_id="gi_v04_m5_abstract_principles",
        plan_config=plan,
        plan_sha256=plan_sha,
        evaluation=ev_both,
        candidate_result_hash="a" * 64,
        run_summary=_make_sample_run_summary(plan_sha),
        acceptor_id="independent_erl_judge",
        review_commit_or_record="review-memo-001",
    )
    assert res_both["audit_passed"] is True
    assert res_both["verdict"] == "promoted"
    assert res_both["to_status"] == "model_generalized"
    assert "qwen3:H4_adaptation_safety" in res_both["failed_boundaries"]
    assert res_both["post_registry_verification"]["verified"] is True

    # Tampering with event chain must fail verify_registry_integrity
    tampered = copy.deepcopy(res_both["updated_registry"])
    tampered["events"][0]["verdict"] = "rejected"
    bad_ver = verify_registry_integrity(tampered)
    assert bad_ver["verified"] is False
    assert any("event_sha256 tampered" in m for m in bad_ver["mismatches"])

    # 2. Single model passes H1 -> discovery_supported (cannot promote to model_generalized)
    ev_one = _make_sample_evaluation(gemma_h1=True, qwen_h1=False)
    res_one = review_gi_v04_confirmatory_candidate(
        registry_data=reg,
        node_id="gi_v04_m5_abstract_principles",
        plan_config=plan,
        plan_sha256=plan_sha,
        evaluation=ev_one,
        candidate_result_hash="b" * 64,
        run_summary=_make_sample_run_summary(plan_sha),
        acceptor_id="independent_erl_judge",
        review_commit_or_record="review-memo-002",
    )
    assert res_one["verdict"] == "promoted"
    assert res_one["to_status"] == "discovery_supported"

    # 3. Failed clean-room restore or degraded §8 blocks promotion (audit_passed=False)
    ev_bad_s8 = _make_sample_evaluation(s8_valid_rate=0.50)
    res_blocked = review_gi_v04_confirmatory_candidate(
        registry_data=reg,
        node_id="gi_v04_m5_abstract_principles",
        plan_config=plan,
        plan_sha256=plan_sha,
        evaluation=ev_bad_s8,
        candidate_result_hash="c" * 64,
        run_summary=_make_sample_run_summary(plan_sha, clean_room_ok=False),
        acceptor_id="independent_erl_judge",
        review_commit_or_record="review-memo-003",
    )
    assert res_blocked["audit_passed"] is False
    assert res_blocked["verdict"] == "rejected"
    assert res_blocked["to_status"] == "proposed"
    assert any("valid_contract_rate" in f for f in res_blocked["audit_failures"])
    assert any("clean-room" in f for f in res_blocked["audit_failures"])

    # 4. Self-acceptance (acceptor_id == proposer_id) raises ValueError
    with pytest.raises(ValueError, match="authority separation violation"):
        review_gi_v04_confirmatory_candidate(
            registry_data=reg,
            node_id="gi_v04_m5_abstract_principles",
            plan_config=plan,
            plan_sha256=plan_sha,
            evaluation=ev_both,
            candidate_result_hash="d" * 64,
            run_summary=_make_sample_run_summary(plan_sha),
            acceptor_id="gi_v04_confirmatory_executor",
            review_commit_or_record="self-sign",
        )


def test_accept_cli_verify_only_and_apply_roundtrip(tmp_path: Path) -> None:
    """CLI verifies checked-in registry and applies an independent promotion cleanly."""

    scripts_dir = str(REPO_ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import accept_gi_v04_confirmatory as accept_cli  # noqa: E402

    # 1. --verify-only on real checked-in registry succeeds
    assert accept_cli.main(["--verify-only"]) == 0

    # 2. Full disk apply roundtrip on copied registry
    reg_copy = tmp_path / "registry.json"
    reg_copy.write_text(
        (REPO_ROOT / "configs" / "mechanism-registry-v0.1.json").read_text("utf-8"),
        encoding="utf-8",
    )
    plan_path = REPO_ROOT / "configs" / "gi-v04-confirmatory-plan.json"
    reg_data = json.loads(reg_copy.read_text("utf-8"))
    plan_sha = reg_data["nodes"]["gi_v04_m5_abstract_principles"]["preregistration_plan_sha256"]

    eval_path = tmp_path / "eval.json"
    eval_path.write_text(json.dumps(_make_sample_evaluation()), encoding="utf-8")
    summary_path = tmp_path / "summary.json"
    summary_path.write_text(json.dumps(_make_sample_run_summary(plan_sha)), encoding="utf-8")

    review = apply_review_to_registry_file(
        registry_path=reg_copy,
        node_id="gi_v04_m5_abstract_principles",
        plan_path=plan_path,
        evaluation_path=eval_path,
        run_summary_path=summary_path,
        expected_plan_sha256=plan_sha,
        acceptor_id="independent_erl_judge",
        review_commit_or_record="pr-confirmatory-closeout",
        apply=True,
    )
    assert review["verdict"] == "promoted"
    assert review["to_status"] == "model_generalized"
    assert accept_cli.main(["--registry", str(reg_copy), "--verify-only"]) == 0
