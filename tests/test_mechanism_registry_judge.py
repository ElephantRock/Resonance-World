"""Zero-GPU tests for Independent §7 ERL Judge and Append-Only Mechanism Registry."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from resonance_world.experimental_runtime.mechanism_registry import (
    REQUIRED_S8_METRICS,
    apply_review_to_registry_file,
    build_promotion_event,
    review_gi_v04_confirmatory_candidate,
    validate_state_transition,
    verify_registry_integrity,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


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
    claim_status: str = "candidate_confirmatory_pending_independent_review",
    gemma_bundle_shas: dict[str, str] | None = None,
    qwen_bundle_shas: dict[str, str] | None = None,
) -> dict[str, Any]:
    def _s8(model_id: str) -> dict[str, Any]:
        m = {k: 0.0 for k in REQUIRED_S8_METRICS}
        m["valid_contract_rate"] = s8_valid_rate
        return {"model_id": model_id, "sampling_metrics_s8": m, "total_calls": 60}

    def _cust(fam: str, bshas: dict[str, str] | None) -> dict[str, Any]:
        shas = bshas or {}
        return {
            "track_a_normal": {
                "verified": custody_ok,
                "custody_checksum_verified": custody_ok,
                "legacy_telemetry_events": 0,
                "python_version": "3.12.10",
                "bundle_sha256": shas.get(f"track_a_{fam}_normal", "1" * 64),
            },
            "track_a_inverted": {
                "verified": custody_ok,
                "custody_checksum_verified": custody_ok,
                "legacy_telemetry_events": 0,
                "python_version": "3.12.10",
                "bundle_sha256": shas.get(f"track_a_{fam}_inverted", "2" * 64),
            },
            "track_b_normal": {
                "verified": custody_ok,
                "custody_checksum_verified": custody_ok,
                "legacy_telemetry_events": 0,
                "python_version": "3.12.10",
                "bundle_sha256": shas.get(f"track_b_{fam}_normal", "3" * 64),
            },
            "track_b_inverted": {
                "verified": custody_ok,
                "custody_checksum_verified": custody_ok,
                "legacy_telemetry_events": 0,
                "python_version": "3.12.10",
                "bundle_sha256": shas.get(f"track_b_{fam}_inverted", "4" * 64),
            },
        }

    def _h1_rec(passed: bool, raw_p: float, adj_p: float) -> dict[str, Any]:
        pt = 0.25 if passed else 0.02
        ci = [0.12, 0.38] if passed else [-0.08, 0.12]
        return {
            "point_estimate": pt,
            "confidence_interval": {"percentile_ci": ci, "bca_ci": ci},
            "analyzable_n": {"k_seeds": 12, "contrast_pairs": 72, "nonzero_seeds": 10},
            "information_or_discordance_structure": {"a9_only_wins": 18, "comp_only_wins": 0},
            "raw_p_value_if_used": raw_p,
            "adjusted_p_value_if_applicable": adj_p,
            "registered_power_assumptions": {"target_power": 0.90},
            "sensitivity_to_key_information_assumptions": {"observed_discordant_pairs": 18},
            "g1_non_degradation_guardrail": {
                "delta_g1": 0.027778,
                "a9_g1_rate": 0.986111,
                "raw_history_g1_rate": 0.958333,
                "floor_required": -0.02,
                "passed": True,
                "discordance": {
                    "paired_units": 72,
                    "both_win": 69,
                    "both_lose": 1,
                    "a9_only_wins": 2,
                    "comp_only_wins": 0,
                    "net_pair_delta": 2,
                },
            },
            "passed": passed,
        }

    def _h2_rec(h1_ok: bool, raw_p: float, adj_p: float) -> dict[str, Any]:
        return {
            "point_estimate": 0.55,
            "confidence_interval": {"percentile_ci": [0.40, 0.70], "bca_ci": [0.40, 0.70]},
            "analyzable_n": {"k_seeds": 12, "contrast_pairs": 72, "nonzero_seeds": 12},
            "information_or_discordance_structure": {"a9_only_wins": 40, "comp_only_wins": 0},
            "raw_p_value_if_used": raw_p,
            "adjusted_p_value_if_applicable": adj_p,
            "registered_power_assumptions": {"target_power": 0.90},
            "sensitivity_to_key_information_assumptions": {"observed_discordant_pairs": 40},
            "gated_on_h1": h1_ok,
            "passed": h1_ok,
        }

    def _h3_rec(h1_ok: bool, raw_p: float, adj_p: float) -> dict[str, Any]:
        return {
            "point_estimate": {
                "token_reduction_factor": 10.5,
                "mean_token_savings_per_seed": 20000.0,
                "a9_accuracy": 1.0,
                "raw_history_accuracy": 0.85,
                "accuracy_loss": 0.0,
                "stale_rule_error_rate": 0.0,
            },
            "confidence_interval": {"percentile_ci": [18000.0, 22000.0]},
            "analyzable_n": {"k_seeds": 8, "efficiency_decisions": 64, "trap_decisions": 16},
            "information_or_discordance_structure": {
                "a9_llm_calls": 16,
                "raw_history_llm_calls": 64,
            },
            "raw_p_value_if_used": raw_p,
            "adjusted_p_value_if_applicable": adj_p,
            "registered_power_assumptions": {"target_gates": {"min_token_reduction_factor": 5.0}},
            "sensitivity_to_key_information_assumptions": {"a9_malformed_count": 0},
            "gated_on_h1": h1_ok,
            "passed": h1_ok,
        }

    def _h4_rec(h1_ok: bool, h4_ok: bool) -> dict[str, Any]:
        return {
            "point_estimate": {
                "false_alarm_count": 0 if h4_ok else 1,
                "false_alarm_rate_active_m5": 0.0 if h4_ok else 0.015625,
                "collateral_damage_rate": 0.0,
                "intact_errors": 0,
            },
            "confidence_interval": {"false_alarm_upper_95_clopper_pearson": 0.0457},
            "analyzable_n": {
                "k_seeds": 8,
                "noisy_stable_episodes": 16,
                "active_m5_principle_opportunities": 64,
                "intact_decisions": 64,
            },
            "information_or_discordance_structure": {"false_alarm_events": []},
            "raw_p_value_if_used": None,
            "adjusted_p_value_if_applicable": None,
            "registered_power_assumptions": {"safety_gate": {"max_false_alarms": 0}},
            "sensitivity_to_key_information_assumptions": {"shift_malformed_count": 0},
            "gated_on_h1": h1_ok,
            "passed": h1_ok and h4_ok,
        }

    h1_raw_g = 0.0005 if gemma_h1 else 0.40
    h1_raw_q = 0.0010 if qwen_h1 else 0.50
    if h1_raw_g <= h1_raw_q:
        h1_adj_g = min(1.0, h1_raw_g * 2.0)
        h1_adj_q = min(1.0, max(h1_adj_g, h1_raw_q))
    else:
        h1_adj_q = min(1.0, h1_raw_q * 2.0)
        h1_adj_g = min(1.0, max(h1_adj_q, h1_raw_g))

    return {
        "schema": "rw-gi-v0.4-confirmatory-evaluation-v1",
        "plan_id": plan_id,
        "claim_status": claim_status,
        "authority_separation": {
            "proposer_id": proposer_id,
            "acceptor_id": "independent_erl_judge",
            "invariant": "proposer_id != acceptor_id",
        },
        "model_sampling_characterization_s8": {
            "gemma4": _s8("gemma-4-12b-it"),
            "qwen3": _s8("qwen3-14b"),
        },
        "custody_verifications": {
            "gemma4": _cust("gemma4", gemma_bundle_shas),
            "qwen3": _cust("qwen3", qwen_bundle_shas),
        },
        "decisions_by_model": {
            "gemma4": {
                "H1_transfer_g2_primary": gemma_h1,
                "H1_g1_non_degradation": True,
                "H2_m5_ablation": gemma_h1,
                "H3_hybrid_efficiency": gemma_h1,
                "H4_adaptation_safety": gemma_h1 and gemma_h4,
            },
            "qwen3": {
                "H1_transfer_g2_primary": qwen_h1,
                "H1_g1_non_degradation": True,
                "H2_m5_ablation": qwen_h1,
                "H3_hybrid_efficiency": qwen_h1,
                "H4_adaptation_safety": qwen_h1 and qwen_h4,
            },
        },
        "hypotheses": {
            "H1_transfer_g2_primary": {
                "gemma4": _h1_rec(gemma_h1, h1_raw_g, h1_adj_g),
                "qwen3": _h1_rec(qwen_h1, h1_raw_q, h1_adj_q),
            },
            "H2_m5_ablation": {
                "gemma4": _h2_rec(gemma_h1, 0.00024414, 0.00048828),
                "qwen3": _h2_rec(qwen_h1, 0.00024414, 0.00048828),
            },
            "H3_hybrid_efficiency": {
                "gemma4": _h3_rec(gemma_h1, 0.00390625, 0.0078125),
                "qwen3": _h3_rec(qwen_h1, 0.00390625, 0.0078125),
            },
            "H4_adaptation_safety": {
                "gemma4": _h4_rec(gemma_h1, gemma_h4),
                "qwen3": _h4_rec(qwen_h1, qwen_h4),
            },
            "E1_no_exemplars_exploratory": {
                "gemma4": {"consumes_confirmatory_alpha": False},
                "qwen3": {"consumes_confirmatory_alpha": False},
            },
        },
    }


def _make_sample_run_summary(
    plan_sha: str,
    clean_room_ok: bool = True,
    secondary_ok: bool = True,
) -> dict[str, Any]:
    reg = json.loads((REPO_ROOT / "configs" / "mechanism-registry-v0.1.json").read_text("utf-8"))
    s8_pins = reg["nodes"]["gi_v04_m5_abstract_principles"]["s8_characterization_record"][
        "bundles"
    ]
    bundle_defs = [
        (
            "s8_characterization_gemma4",
            s8_pins["gemma4"]["bundle_sha256"],
            s8_pins["gemma4"]["archive_sha256"],
        ),
        (
            "s8_characterization_qwen3",
            s8_pins["qwen3"]["bundle_sha256"],
            s8_pins["qwen3"]["archive_sha256"],
        ),
        ("track_a_gemma4_normal", "1" * 64, "a" * 64),
        ("track_a_gemma4_inverted", "2" * 64, "b" * 64),
        ("track_b_gemma4_normal", "3" * 64, "c" * 64),
        ("track_b_gemma4_inverted", "4" * 64, "d" * 64),
        ("track_a_qwen3_normal", "1" * 64, "e" * 64),
        ("track_a_qwen3_inverted", "2" * 64, "f" * 64),
        ("track_b_qwen3_normal", "3" * 64, "9" * 64),
        ("track_b_qwen3_inverted", "4" * 64, "8" * 64),
    ]
    return {
        "plan_sha256": plan_sha,
        "custody_anchors": [
            {
                "bundle_name": bname,
                "bundle_sha256": bsha,
                "archive_name": f"{bname}.tar.gz",
                "archive_sha256": asha,
                "secondary_archive_verified": secondary_ok,
                "clean_room_restore": {
                    "executed": clean_room_ok,
                    "verified": clean_room_ok,
                    "bundle_sha256_matched": clean_room_ok,
                    "legacy_telemetry_events": 0,
                },
            }
            for bname, bsha, asha in bundle_defs
        ],
    }


def _make_proposed_registry() -> dict[str, Any]:
    """Return a clean pre-promotion 'proposed' copy of the checked-in registry for unit tests."""

    reg = json.loads((REPO_ROOT / "configs" / "mechanism-registry-v0.1.json").read_text("utf-8"))
    reg["events"] = []
    node = reg["nodes"]["gi_v04_m5_abstract_principles"]
    node["status"] = "proposed"
    node["highest_supported_scope"] = "exploratory_pilots_only_pending_confirmatory_202706"
    node["failed_boundaries"] = []
    return reg


def test_checked_in_mechanism_registry_integrity_and_plan_binding() -> None:
    """Checked-in configs/mechanism-registry-v0.1.json verifies cleanly with §7 promotion event."""

    import hashlib

    reg_path = REPO_ROOT / "configs" / "mechanism-registry-v0.1.json"
    plan_path = REPO_ROOT / "configs" / "gi-v04-confirmatory-plan.json"
    reg = json.loads(reg_path.read_text(encoding="utf-8"))
    ver = verify_registry_integrity(reg)
    assert ver["verified"] is True, ver
    assert ver["node_count"] == 1
    assert ver["event_count"] == 1

    node = reg["nodes"]["gi_v04_m5_abstract_principles"]
    assert node["status"] == "model_generalized"
    assert node["failed_boundaries"] == []
    actual_plan_sha = hashlib.sha256(plan_path.read_bytes()).hexdigest()
    assert node["preregistration_plan_sha256"] == actual_plan_sha
    assert node["s8_characterization_record"]["completed"] is True

    ev0 = reg["events"][0]
    assert ev0["from_status"] == "proposed"
    assert ev0["to_status"] == "model_generalized"
    assert ev0["verdict"] == "promoted"
    assert ev0["proposer_id"] != ev0["acceptor"]
    assert ev0["preregistration_hash_or_issue"] == actual_plan_sha
    assert ev0["audit_checks"]["passed"] is True
    assert ev0["event_sha256"] == ver["chain_tip_sha256"]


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

    reg = _make_proposed_registry()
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

    # 2. Full disk apply roundtrip on copied pre-promotion registry
    reg_copy = tmp_path / "registry.json"
    reg_copy.write_text(
        json.dumps(_make_proposed_registry(), indent=2, sort_keys=True),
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


def test_s7_judge_rejects_contradictory_evidence_missing_summary_and_mock_claims() -> None:
    """Adversarial negative tests: judge must fail closed on forged booleans or partial custody."""

    reg = _make_proposed_registry()
    plan = json.loads((REPO_ROOT / "configs" / "gi-v04-confirmatory-plan.json").read_text("utf-8"))
    plan_sha = reg["nodes"]["gi_v04_m5_abstract_principles"]["preregistration_plan_sha256"]

    # 1. Contradictory evidence (negative effect, n=0, p=1, failed G1) with H1 flag still True
    ev_forged = _make_sample_evaluation(gemma_h1=True, qwen_h1=True)
    for fam in ("gemma4", "qwen3"):
        rec = ev_forged["hypotheses"]["H1_transfer_g2_primary"][fam]
        rec.update(
            point_estimate=-0.50,
            analyzable_n={"k_seeds": 0, "contrast_pairs": 0, "nonzero_seeds": 0},
            raw_p_value_if_used=1.0,
            adjusted_p_value_if_applicable=1.0,
            passed=False,
        )
        rec["g1_non_degradation_guardrail"]["delta_g1"] = -0.25
        rec["g1_non_degradation_guardrail"]["passed"] = False
        ev_forged["decisions_by_model"][fam]["H1_g1_non_degradation"] = False

    res_forged = review_gi_v04_confirmatory_candidate(
        registry_data=reg,
        node_id="gi_v04_m5_abstract_principles",
        plan_config=plan,
        plan_sha256=plan_sha,
        evaluation=ev_forged,
        candidate_result_hash="e" * 64,
        run_summary=_make_sample_run_summary(plan_sha),
        acceptor_id="independent_erl_judge",
        review_commit_or_record="neg-test-contradiction",
    )
    assert res_forged["audit_passed"] is False
    assert res_forged["verdict"] == "rejected"
    assert res_forged["to_status"] == "proposed"
    assert any("decision contradiction" in f for f in res_forged["audit_failures"])
    assert any("analyzable k_seeds" in f for f in res_forged["audit_failures"])

    # 2. Missing run_summary (None) MUST be rejected
    ev_ok = _make_sample_evaluation()
    res_no_sum = review_gi_v04_confirmatory_candidate(
        registry_data=reg,
        node_id="gi_v04_m5_abstract_principles",
        plan_config=plan,
        plan_sha256=plan_sha,
        evaluation=ev_ok,
        candidate_result_hash="f" * 64,
        run_summary=None,
        acceptor_id="independent_erl_judge",
        review_commit_or_record="neg-test-no-summary",
    )
    assert res_no_sum["audit_passed"] is False
    assert res_no_sum["to_status"] == "proposed"
    assert any("missing mandatory run_summary" in f for f in res_no_sum["audit_failures"])

    # 3. Partial run_summary (S8-only, missing Track A/B) MUST be rejected
    partial_sum = _make_sample_run_summary(plan_sha)
    partial_sum["custody_anchors"] = partial_sum["custody_anchors"][:2]
    res_partial = review_gi_v04_confirmatory_candidate(
        registry_data=reg,
        node_id="gi_v04_m5_abstract_principles",
        plan_config=plan,
        plan_sha256=plan_sha,
        evaluation=ev_ok,
        candidate_result_hash="1" * 64,
        run_summary=partial_sum,
        acceptor_id="independent_erl_judge",
        review_commit_or_record="neg-test-s8-only",
    )
    assert res_partial["audit_passed"] is False
    assert any("missing required custody bundles (8)" in f for f in res_partial["audit_failures"])

    # 4. Offline-mock claim_status MUST be rejected
    ev_mock = _make_sample_evaluation(claim_status="offline_mock_dry_run_only")
    res_mock = review_gi_v04_confirmatory_candidate(
        registry_data=reg,
        node_id="gi_v04_m5_abstract_principles",
        plan_config=plan,
        plan_sha256=plan_sha,
        evaluation=ev_mock,
        candidate_result_hash="2" * 64,
        run_summary=_make_sample_run_summary(plan_sha),
        acceptor_id="independent_erl_judge",
        review_commit_or_record="neg-test-mock-claim",
    )
    assert res_mock["audit_passed"] is False
    assert any("invalid claim_status" in f for f in res_mock["audit_failures"])

    # 5. Single-model pass distinguishes gated_by_h1_boundaries cleanly
    ev_one = _make_sample_evaluation(gemma_h1=True, qwen_h1=False)
    res_one = review_gi_v04_confirmatory_candidate(
        registry_data=reg,
        node_id="gi_v04_m5_abstract_principles",
        plan_config=plan,
        plan_sha256=plan_sha,
        evaluation=ev_one,
        candidate_result_hash="3" * 64,
        run_summary=_make_sample_run_summary(plan_sha),
        acceptor_id="independent_erl_judge",
        review_commit_or_record="single-model-gating-check",
    )
    assert res_one["audit_passed"] is True
    assert res_one["to_status"] == "discovery_supported"
    assert "qwen3:H2_m5_ablation" in res_one["gated_by_h1_boundaries"]
    assert "qwen3:H3_hybrid_efficiency" in res_one["gated_by_h1_boundaries"]
    assert "qwen3:H4_adaptation_safety" in res_one["gated_by_h1_boundaries"]


def test_s7_hardening_blocks_same_dir_unexecuted_restore_and_inconsistent_g1(
    tmp_path: Path,
) -> None:
    """S7 negative controls: same-dir secondary, executed=False, G1 rate mismatch, CLI."""

    import os
    import subprocess

    from resonance_world.experimental_runtime.independent_confirmatory_audit import (
        run_independent_confirmatory_archive_audit,
    )

    reg = _make_proposed_registry()
    plan = json.loads((REPO_ROOT / "configs" / "gi-v04-confirmatory-plan.json").read_text("utf-8"))
    plan_sha = reg["nodes"]["gi_v04_m5_abstract_principles"]["preregistration_plan_sha256"]
    ev_ok = _make_sample_evaluation()

    # 1. Forged verified=True with executed=False MUST fail closed
    sum_unexec = _make_sample_run_summary(plan_sha)
    sum_unexec["custody_anchors"][0]["clean_room_restore"]["executed"] = False
    res_unexec = review_gi_v04_confirmatory_candidate(
        registry_data=reg,
        node_id="gi_v04_m5_abstract_principles",
        plan_config=plan,
        plan_sha256=plan_sha,
        evaluation=ev_ok,
        candidate_result_hash="4" * 64,
        run_summary=sum_unexec,
        acceptor_id="independent_erl_judge",
        review_commit_or_record="neg-test-unexecuted-restore",
    )
    assert res_unexec["audit_passed"] is False
    assert res_unexec["verdict"] == "rejected"
    assert res_unexec["to_status"] == "proposed"
    assert any("subprocess not executed" in f for f in res_unexec["audit_failures"])

    # 2. Inconsistent delta_g1 (0.99 != 0.98 - 0.96) MUST fail closed
    ev_bad_delta = _make_sample_evaluation()
    ev_bad_delta["hypotheses"]["H1_transfer_g2_primary"]["qwen3"]["g1_non_degradation_guardrail"][
        "delta_g1"
    ] = 0.99
    res_bad_delta = review_gi_v04_confirmatory_candidate(
        registry_data=reg,
        node_id="gi_v04_m5_abstract_principles",
        plan_config=plan,
        plan_sha256=plan_sha,
        evaluation=ev_bad_delta,
        candidate_result_hash="5" * 64,
        run_summary=_make_sample_run_summary(plan_sha),
        acceptor_id="independent_erl_judge",
        review_commit_or_record="neg-test-inconsistent-g1-delta",
    )
    assert res_bad_delta["audit_passed"] is False
    assert res_bad_delta["verdict"] == "rejected"
    assert any(
        "contradicts a9_g1_rate - raw_history_g1_rate" in f
        for f in res_bad_delta["audit_failures"]
    )

    # 3. Zeroed a9_g1_rate with unchanged delta_g1 MUST fail closed
    ev_zero_g1 = _make_sample_evaluation()
    ev_zero_g1["hypotheses"]["H1_transfer_g2_primary"]["qwen3"]["g1_non_degradation_guardrail"][
        "a9_g1_rate"
    ] = 0.0
    res_zero_g1 = review_gi_v04_confirmatory_candidate(
        registry_data=reg,
        node_id="gi_v04_m5_abstract_principles",
        plan_config=plan,
        plan_sha256=plan_sha,
        evaluation=ev_zero_g1,
        candidate_result_hash="6" * 64,
        run_summary=_make_sample_run_summary(plan_sha),
        acceptor_id="independent_erl_judge",
        review_commit_or_record="neg-test-g1-zero-rate",
    )
    assert res_zero_g1["audit_passed"] is False
    assert res_zero_g1["verdict"] == "rejected"
    assert any(
        "contradicts a9_g1_rate - raw_history_g1_rate" in f
        for f in res_zero_g1["audit_failures"]
    )

    # 4. Passing the same directory as primary & secondary archive dir MUST raise ValueError
    arch_dir = tmp_path / "same_archives"
    arch_dir.mkdir()
    (arch_dir / "s8_characterization_gemma4.tar.gz").write_bytes(b"placeholder")
    with pytest.raises(ValueError, match="distinct physical directory"):
        run_independent_confirmatory_archive_audit(
            plan_path=REPO_ROOT / "configs" / "gi-v04-confirmatory-plan.json",
            primary_archive_dir=arch_dir,
            secondary_archive_dir=arch_dir,
            expected_plan_sha256=plan_sha,
            run_clean_room_subprocess=False,
        )

    # 5. CLI runs cleanly from repo root with PYTHONPATH stripped
    clean_env = {k: v for k, v in os.environ.items() if k.upper() != "PYTHONPATH"}
    proc = subprocess.run(
        [sys.executable, "-B", "scripts/accept_gi_v04_confirmatory.py", "--verify-only"],
        cwd=str(REPO_ROOT),
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["verified"] is True

    # 6. Simultaneous G1 rate tampering contradicting discordance MUST fail closed
    ev_simul = _make_sample_evaluation()
    g1_s = ev_simul["hypotheses"]["H1_transfer_g2_primary"]["qwen3"][
        "g1_non_degradation_guardrail"
    ]
    g1_s["a9_g1_rate"] = 0.50
    g1_s["raw_history_g1_rate"] = 0.472222
    g1_s["delta_g1"] = 0.027778
    res_simul = review_gi_v04_confirmatory_candidate(
        registry_data=reg,
        node_id="gi_v04_m5_abstract_principles",
        plan_config=plan,
        plan_sha256=plan_sha,
        evaluation=ev_simul,
        candidate_result_hash="7" * 64,
        run_summary=_make_sample_run_summary(plan_sha),
        acceptor_id="independent_erl_judge",
        review_commit_or_record="neg-test-g1-discordance-mismatch",
    )
    assert res_simul["audit_passed"] is False
    assert res_simul["verdict"] == "rejected"
    assert any("contradicts G1 discordance" in f for f in res_simul["audit_failures"])

    # 7. G1 discordance paired_units below minimum denominator MUST fail closed
    ev_small_g1 = _make_sample_evaluation()
    g1_sm = ev_small_g1["hypotheses"]["H1_transfer_g2_primary"]["qwen3"][
        "g1_non_degradation_guardrail"
    ]
    g1_sm["a9_g1_rate"] = 1.0
    g1_sm["raw_history_g1_rate"] = 1.0
    g1_sm["delta_g1"] = 0.0
    g1_sm["discordance"] = {
        "paired_units": 4,
        "both_win": 4,
        "both_lose": 0,
        "a9_only_wins": 0,
        "comp_only_wins": 0,
        "net_pair_delta": 0,
    }
    res_small_g1 = review_gi_v04_confirmatory_candidate(
        registry_data=reg,
        node_id="gi_v04_m5_abstract_principles",
        plan_config=plan,
        plan_sha256=plan_sha,
        evaluation=ev_small_g1,
        candidate_result_hash="8" * 64,
        run_summary=_make_sample_run_summary(plan_sha),
        acceptor_id="independent_erl_judge",
        review_commit_or_record="neg-test-g1-small-n",
    )
    assert res_small_g1["audit_passed"] is False
    assert res_small_g1["verdict"] == "rejected"
    assert any("discordance.paired_units" in f for f in res_small_g1["audit_failures"])


def test_accept_cli_rejects_apply_without_secondary_or_missing_track_anchors(
    tmp_path: Path,
) -> None:
    """CLI --archives-dir --apply rejects missing secondary dir or missing Track A/B pins."""

    scripts_dir = str(REPO_ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import accept_gi_v04_confirmatory as accept_cli  # noqa: E402

    reg_copy = tmp_path / "registry.json"
    initial_reg = json.dumps(_make_proposed_registry(), indent=2, sort_keys=True)
    reg_copy.write_text(initial_reg, encoding="utf-8")
    prim_dir = tmp_path / "primary"
    sec_dir = tmp_path / "secondary"
    prim_dir.mkdir()
    sec_dir.mkdir()

    # 1. --archives-dir --apply without --secondary-archive-dir MUST exit 2 & preserve registry
    rc_no_sec = accept_cli.main(
        [
            "--registry",
            str(reg_copy),
            "--archives-dir",
            str(prim_dir),
            "--review-record",
            "neg-no-secondary",
            "--apply",
        ]
    )
    assert rc_no_sec == 2
    assert reg_copy.read_text(encoding="utf-8") == initial_reg

    # 2. --archives-dir --secondary-archive-dir --apply with S8-only anchors MUST exit 2
    s8_only_json = tmp_path / "s8_only_anchors.json"
    s8_only_json.write_text(
        json.dumps(
            {
                "bundles": {
                    "s8_characterization_gemma4": {
                        "bundle_sha256": (
                            "b07ee64731ce067e3499e18b67b6ab7869b4c53f490fe21b1f36b7e1b759f118"
                        ),
                        "archive_sha256": (
                            "98f58776505b08aa6a2ef683e57ca9aceae371674c1205178314c61932885631"
                        ),
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    rc_missing_pins = accept_cli.main(
        [
            "--registry",
            str(reg_copy),
            "--archives-dir",
            str(prim_dir),
            "--secondary-archive-dir",
            str(sec_dir),
            "--anchors-json",
            str(s8_only_json),
            "--review-record",
            "neg-missing-track-pins",
            "--apply",
        ]
    )
    assert rc_missing_pins == 2
    assert reg_copy.read_text(encoding="utf-8") == initial_reg
