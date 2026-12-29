"""Tests for GI-v0.4 confirmatory statistics, §8 characterization, and campaign runner."""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from pathlib import Path

import pytest

from resonance_world.experimental_runtime.gi_v04_adaptation_efficiency import AdaptiveMockLLMBackend
from resonance_world.experimental_runtime.gi_v04_arena import write_custody_checksum_manifest
from resonance_world.experimental_runtime.gi_v04_confirmatory import (
    exact_binomial_power_onesided,
    exact_mcnemar_onesided,
    exact_sign_test_onesided,
    exact_wilcoxon_signed_rank_onesided,
    holm_bonferroni_adjust,
    make_offline_mock_backend_factory,
    run_confirmatory_campaign,
    run_s8_sampling_characterization,
    seed_cluster_bootstrap_ci,
    sha256_file,
)
from resonance_world.experimental_runtime.gi_v04_transfer import (
    GI_V04_2_ARMS,
    GI_V04_CONFIRMATORY_ARMS,
    LLMCallResult,
    MockTransferLLMBackend,
)
from resonance_world.experimental_runtime.independent_confirmatory_audit import (
    run_independent_confirmatory_archive_audit,
)


def test_exact_nonparametric_primitives_and_holm_adjustment() -> None:
    """Verify exact Wilcoxon, sign test, McNemar, bootstrap CI, and Holm-Bonferroni."""

    # 8/8 positive seeds -> exact one-sided Wilcoxon p = 1/256 = 0.00390625
    w8 = exact_wilcoxon_signed_rank_onesided([0.2, 0.3, 0.1, 0.4, 0.2, 0.5, 0.1, 0.3])
    assert w8["n_nonzero"] == 8
    assert w8["n_positive"] == 8
    assert abs(w8["p_value"] - (1.0 / 256.0)) < 1e-8

    # 6/6 positive seeds -> exact p = 1/64 = 0.015625 (cannot clear Holm alpha_1 = 0.0125)
    w6 = exact_wilcoxon_signed_rank_onesided([0.2] * 6)
    assert abs(w6["p_value"] - (1.0 / 64.0)) < 1e-8

    # All zeros -> p = 1.0
    w0 = exact_wilcoxon_signed_rank_onesided([0.0, 0.0, 0.0])
    assert w0["p_value"] == 1.0

    # Sign test cross-check: 10 positive, 1 zero, 1 negative -> n=11, P(Bin(11,0.5)>=10) = 12/2048
    st = exact_sign_test_onesided([0.1] * 10 + [0.0, -0.1])
    assert st["n_nonzero"] == 11
    assert abs(st["p_value"] - (12.0 / 2048.0)) < 1e-8

    # Exact McNemar: 10-0 -> 1/1024
    mc = exact_mcnemar_onesided(10, 0)
    assert mc["discordant_pairs"] == 10
    assert abs(mc["p_value"] - (1.0 / 1024.0)) < 1e-8

    # Exact binomial power matches closed-form reference (n=36, win=0.80, alpha=0.0125 -> 0.9113)
    pwr = exact_binomial_power_onesided(36, 0.80, 0.0125)
    assert abs(pwr - 0.9113) < 0.001

    # Seed cluster bootstrap CI is deterministic and brackets the mean
    deltas = [1 / 6, 3 / 6, 1 / 6, 0.0, 4 / 6, 1 / 6, 2 / 6, 3 / 6]
    ci1 = seed_cluster_bootstrap_ci(deltas, n_resamples=2000, rng_seed=20270600)
    ci2 = seed_cluster_bootstrap_ci(deltas, n_resamples=2000, rng_seed=20270600)
    assert ci1 == ci2
    assert ci1["percentile_ci"][0] < ci1["point_estimate"] < ci1["percentile_ci"][1]
    assert ci1["bca_ci"][0] < ci1["point_estimate"] < ci1["bca_ci"][1]

    # Holm-Bonferroni step-down across m=2 models
    adj = holm_bonferroni_adjust({"gemma4": 0.014, "qwen3": 0.002})
    assert math.isclose(adj["qwen3"], 0.004, rel_tol=1e-6)
    assert math.isclose(adj["gemma4"], 0.014, rel_tol=1e-6)


def test_s8_sampling_characterization_reports_all_five_metrics_and_seals_custody(
    tmp_path: Path,
) -> None:
    """§8 characterization produces all 5 required metrics and passes checksum custody."""

    cdir = tmp_path / "s8_mock"
    rep = run_s8_sampling_characterization(
        custody_dir=cdir,
        llm_backend=MockTransferLLMBackend(model_id="mock-gemma4"),
        n_replicates=3,
        n_prompts=6,
    )
    assert rep["total_calls"] == 18
    assert rep["custody_checksums_verified"] is True
    m = rep["sampling_metrics_s8"]
    for key in (
        "unique_response_rate",
        "action_output_entropy",
        "repeat_response_rate",
        "valid_contract_rate",
        "between_replicate_variance",
    ):
        assert key in m
    # Deterministic mock produces 1 unique response across 3 replicates -> 1/3 unique, 2/3 repeat
    assert math.isclose(m["unique_response_rate"], 1.0 / 3.0, abs_tol=1e-5)
    assert math.isclose(m["repeat_response_rate"], 2.0 / 3.0, abs_tol=1e-5)
    assert m["action_output_entropy"] == 0.0
    assert m["valid_contract_rate"] == 1.0
    assert m["between_replicate_variance"] == 0.0
    assert (cdir / "CUSTODY_SHA256SUMS.json").is_file()


class _G2SuperiorityMockBackend(MockTransferLLMBackend):
    """Simulates realistic live separation: RAW_HISTORY fails G2 while A9 succeeds on G1 & G2."""

    def complete(
        self,
        *,
        prompt: str,
        allowed_actions: Sequence[str],
        seed: int,
    ) -> LLMCallResult:
        is_g2 = "[TELEMETRY-GRID]" in prompt
        is_raw_history = "[MEMORY_SLOT: PUBLIC_SOURCE_HISTORY]" in prompt
        if is_g2 and is_raw_history:
            in_toks = max(1, len(prompt) // 4)
            # Static prior on G2 misses inverted/deranged world laws
            return LLMCallResult(
                action=allowed_actions[0],
                raw_text=allowed_actions[0],
                model_id=self.model_id,
                input_tokens=in_toks,
                output_tokens=2,
                latency_ms=1.5,
                malformed=False,
            )
        return super().complete(prompt=prompt, allowed_actions=allowed_actions, seed=seed)


def _write_mini_plan(
    path: Path,
    seeds_a: list[int],
    seeds_b: list[int],
    arms_a: Sequence[str] = GI_V04_CONFIRMATORY_ARMS,
    arms_b: Sequence[str] = GI_V04_2_ARMS,
    models: Sequence[dict[str, str]] = (
        {"model_id": "mock-gemma4", "family": "gemma4"},
        {"model_id": "mock-qwen3", "family": "qwen3"},
    ),
) -> dict[str, object]:
    plan = {
        "schema": "rw-gi-v0.4-confirmatory-plan-v1",
        "plan_id": "gi-v04-confirmatory-mini-test",
        "status": "frozen_preregistered",
        "authority_separation": {
            "proposer_id": "gi_v04_confirmatory_executor",
            "acceptor_id": "independent_erl_judge",
            "invariant": "proposer_id != acceptor_id",
        },
        "models": list(models),
        "model_sampling_characterization_s8": {
            "required_before_confirmatory_claim": True,
            "required_metrics": [
                "unique_response_rate",
                "action_output_entropy",
                "repeat_response_rate",
                "valid_contract_rate",
                "between_replicate_variance",
            ],
        },
        "tracks": {
            "track_a_frozen_transfer": {
                "seeds": seeds_a,
                "polarities": ["normal", "inverted"],
                "arms": list(arms_a),
            },
            "track_b_adaptation_and_efficiency": {
                "seeds": seeds_b,
                "polarities": ["normal", "inverted"],
                "arms": list(arms_b),
            },
        },
        "statistical_contract_s2": {
            "alpha": 0.025,
            "target_power": 0.90,
            "planned_test": "exact_wilcoxon_g2_primary",
            "expected_information_structure": {"H1_g2_discordant_rate_range": [0.25, 0.31]},
            "sample_size_justification": "test_mini_plan",
            "SESOI_or_materiality_gate": {
                "H1_min_delta_pair_g2": 0.10,
                "H1_g1_non_degradation_floor": -0.02,
                "H2_min_delta_pair_g2": 0.10,
                "H3_accuracy_loss_max": 0.0,
                "H3_stale_rate_max": 0.0,
                "H3_min_token_reduction_factor": 5.0,
                "H4_max_false_alarms": 0,
                "H4_max_collateral_damage_rate": 0.05,
            },
        },
    }
    path.write_text(json.dumps(plan, indent=2, sort_keys=True), encoding="utf-8")
    return plan


def test_end_to_end_confirmatory_campaign_option_a_and_clean_room_restore(tmp_path: Path) -> None:
    """Full end-to-end campaign with 8 seeds passes H1(G2)+G1 guardrail, H2, H3, H4 & restore."""

    plan_path = tmp_path / "mini_plan.json"
    seeds_8 = [20270601 + i for i in range(8)]
    _write_mini_plan(
        plan_path,
        seeds_a=seeds_8,
        seeds_b=seeds_8,
        arms_a=("RAW_HISTORY_LLM", "A9_MINUS_M5", "A9_ABSTRACT_PRINCIPLES", "A9_NO_EXEMPLARS"),
        arms_b=("RAW_HISTORY_LLM", "A9_ABSTRACT_PRINCIPLES"),
    )

    def _factory(_fam: str, model_id: str, stage: str):
        if stage == "track_b":
            return AdaptiveMockLLMBackend(model_id=model_id)
        return _G2SuperiorityMockBackend(model_id=model_id)

    sec_dir = tmp_path / "secondary_mirror"
    summary = run_confirmatory_campaign(
        plan_path=plan_path,
        output_root=tmp_path / "out",
        backend_factory=_factory,
        secondary_archive_dir=sec_dir,
        s8_n_prompts=4,
        s8_n_replicates=2,
        bootstrap_resamples=500,
        run_clean_room_restore=True,
    )

    # 2 models x (1 s8 + 2 track_a + 2 track_b) = 10 sealed & clean-room verified bundles
    assert len(summary["custody_anchors"]) == 10
    for anchor in summary["custody_anchors"]:
        assert anchor["secondary_archive_verified"] is True
        assert anchor["clean_room_restore"]["verified"] is True
        assert anchor["clean_room_restore"]["legacy_telemetry_events"] == 0

    ev = summary["evaluation"]
    assert ev is not None
    assert ev["claim_status"] == "candidate_confirmatory_pending_independent_review"
    assert ev["candidate_registry_transition"] == "proposed -> model_generalized (candidate)"

    required_s2_fields = {
        "point_estimate",
        "confidence_interval",
        "analyzable_n",
        "information_or_discordance_structure",
        "raw_p_value_if_used",
        "adjusted_p_value_if_applicable",
        "registered_power_assumptions",
        "sensitivity_to_key_information_assumptions",
    }
    for fam in ("gemma4", "qwen3"):
        dec = ev["decisions_by_model"][fam]
        assert dec["H1_transfer_g2_primary"] is True
        assert dec["H1_g1_non_degradation"] is True
        assert dec["H2_m5_ablation"] is True
        assert dec["H3_hybrid_efficiency"] is True
        assert dec["H4_adaptation_safety"] is True

        for hyp in (
            "H1_transfer_g2_primary",
            "H2_m5_ablation",
            "H3_hybrid_efficiency",
            "H4_adaptation_safety",
        ):
            rec = ev["hypotheses"][hyp][fam]
            assert required_s2_fields.issubset(rec.keys())

        h4_n = ev["hypotheses"]["H4_adaptation_safety"][fam]["analyzable_n"]
        assert h4_n["active_m5_principle_opportunities"] == 8 * 2 * 4
        assert h4_n["intact_decisions"] == 8 * 2 * 4
        assert ev["hypotheses"]["E1_no_exemplars_exploratory"][fam][
            "consumes_confirmatory_alpha"
        ] is False


def test_confirmatory_cli_offline_mock_and_plan_sha_fail_closed(tmp_path: Path) -> None:
    """CLI runner fails closed on plan SHA mismatch and succeeds on valid offline-mock run."""

    import sys

    scripts_dir = str(Path(__file__).resolve().parents[1] / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import run_gi_v04_confirmatory as cli  # noqa: E402

    plan_path = tmp_path / "cli_plan.json"
    _write_mini_plan(plan_path, seeds_a=[20270601], seeds_b=[20270601])
    good_sha = sha256_file(plan_path)

    # Bad SHA fails closed before executing anything
    rc_bad = cli.main(
        [
            "--mode",
            "offline-mock",
            "--plan",
            str(plan_path),
            "--expected-plan-sha256",
            "0" * 64,
            "--output-dir",
            str(tmp_path / "should_not_run"),
        ]
    )
    assert rc_bad == 2
    assert not (tmp_path / "should_not_run").exists()

    # Valid SHA executes end-to-end offline-mock cleanly
    rc_ok = cli.main(
        [
            "--mode",
            "offline-mock",
            "--plan",
            str(plan_path),
            "--expected-plan-sha256",
            good_sha,
            "--output-dir",
            str(tmp_path / "cli_ok"),
            "--bootstrap-resamples",
            "200",
            "--skip-clean-room-restore",
        ]
    )
    assert rc_ok == 0
    assert (tmp_path / "cli_ok" / "gi-v04-confirmatory-evaluation.json").is_file()
    # Offline mock has Delta=0 (A9 == RAW_HISTORY), so H1 correctly stays False (no false pass)
    ev = json.loads(
        (tmp_path / "cli_ok" / "gi-v04-confirmatory-evaluation.json").read_text(encoding="utf-8")
    )
    assert ev["claim_status"] == "offline_mock_dry_run_only"
    for fam in ("gemma4", "qwen3"):
        assert ev["decisions_by_model"][fam]["H1_transfer_g2_primary"] is False
        assert ev["decisions_by_model"][fam]["H2_m5_ablation"] is False  # gated on H1


def test_g1_non_degradation_guardrail_blocks_h1_if_g1_degrades(tmp_path: Path) -> None:
    """Option A guardrail: H1 MUST fail if G1 degrades below floor even when G2 passes."""

    class _DegradeG1OnA9Backend(_G2SuperiorityMockBackend):
        def complete(
            self,
            *,
            prompt: str,
            allowed_actions: Sequence[str],
            seed: int,
        ) -> LLMCallResult:
            is_g2 = "[TELEMETRY-GRID]" in prompt
            is_a9 = (
                "[MEMORY_SLOT: ACTIVE_M5_PRINCIPLES]" in prompt
                and "observed_examples=" in prompt
            )
            if (not is_g2) and is_a9:
                # Deliberately pick wrong action on G1 for A9
                res = super().complete(prompt=prompt, allowed_actions=allowed_actions, seed=seed)
                wrong = next(a for a in allowed_actions if a != res.action)
                return LLMCallResult(
                    action=wrong,
                    raw_text=wrong,
                    model_id=self.model_id,
                    input_tokens=res.input_tokens,
                    output_tokens=2,
                    latency_ms=1.5,
                    malformed=False,
                )
            return super().complete(prompt=prompt, allowed_actions=allowed_actions, seed=seed)

    plan_path = tmp_path / "g1_guard_plan.json"
    seeds_7 = [20270601 + i for i in range(7)]
    _write_mini_plan(
        plan_path,
        seeds_a=seeds_7,
        seeds_b=seeds_7[:1],
        arms_a=("RAW_HISTORY_LLM", "A9_MINUS_M5", "A9_ABSTRACT_PRINCIPLES"),
        arms_b=("RAW_HISTORY_LLM", "A9_ABSTRACT_PRINCIPLES"),
        models=({"model_id": "mock-gemma4", "family": "gemma4"},),
    )

    def _factory(_fam: str, model_id: str, stage: str):
        if stage == "track_b":
            return AdaptiveMockLLMBackend(model_id=model_id)
        return _DegradeG1OnA9Backend(model_id=model_id)

    summary = run_confirmatory_campaign(
        plan_path=plan_path,
        output_root=tmp_path / "g1_guard_out",
        backend_factory=_factory,
        s8_n_prompts=4,
        s8_n_replicates=2,
        bootstrap_resamples=300,
        run_clean_room_restore=False,
    )
    ev = summary["evaluation"]
    assert ev is not None
    h1 = ev["hypotheses"]["H1_transfer_g2_primary"]["gemma4"]
    assert h1["point_estimate"] >= 0.10  # G2 passed easily
    assert h1["adjusted_p_value_if_applicable"] <= 0.025
    assert h1["g1_non_degradation_guardrail"]["passed"] is False  # G1 degraded!
    assert h1["passed"] is False  # Guardrail blocks H1!
    assert ev["decisions_by_model"]["gemma4"]["H2_m5_ablation"] is False  # Gated on H1!


def test_offline_mock_factory_produces_matching_model_ids() -> None:
    """Offline mock factory stamps exact model_id onto transfer and adaptive backends."""

    factory = make_offline_mock_backend_factory()
    assert factory("gemma4", "gemma-4-12b-it", "s8").model_id == "gemma-4-12b-it"
    assert factory("qwen3", "qwen3-14b", "track_b").model_id == "qwen3-14b"


def test_evaluator_blocks_tampered_receipt_fields_even_if_resealed(tmp_path: Path) -> None:
    """Adversarial tamper test: altering schema_level or suspended_principle MUST fail closed."""

    plan_path = tmp_path / "tamper_plan.json"
    _write_mini_plan(
        plan_path,
        seeds_a=[20270401],
        seeds_b=[20270401],
        arms_a=("A9_ABSTRACT_PRINCIPLES", "RAW_HISTORY_LLM", "A9_MINUS_M5", "A9_NO_EXEMPLARS"),
        arms_b=("A9_ABSTRACT_PRINCIPLES", "RAW_HISTORY_LLM"),
        models=({"model_id": "mock-local", "family": "local"},),
    )
    out = tmp_path / "out"
    kwargs = {
        "plan_path": plan_path,
        "output_root": out,
        "backend_factory": make_offline_mock_backend_factory(),
        "s8_n_prompts": 4,
        "s8_n_replicates": 2,
        "bootstrap_resamples": 100,
        "run_clean_room_restore": False,
        "claim_status": "offline_mock_dry_run_only",
    }
    res = run_confirmatory_campaign(**kwargs)
    assert res["evaluation"]["claim_status"] == "offline_mock_dry_run_only"

    # 1. Tamper Track A schema_level (G2 -> G1) and Track B suspended_principle without resealing
    a_dir = out / "track_a_local_normal"
    b_dir = out / "track_b_local_normal"
    f_a = next(a_dir.rglob("A9_ABSTRACT_PRINCIPLES-transfer-receipts.jsonl"))
    f_b = next(b_dir.rglob("A9_ABSTRACT_PRINCIPLES-adaptation_noisy_stable-receipts.jsonl"))

    rows_a = [json.loads(ln) for ln in f_a.read_text(encoding="utf-8").splitlines() if ln.strip()]
    for r in rows_a:
        if r["pair_id"] == "pair_inv_g2":
            r["schema_level"] = "G1"
    f_a.write_text(
        "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows_a),
        encoding="utf-8",
    )

    rows_b = [json.loads(ln) for ln in f_b.read_text(encoding="utf-8").splitlines() if ln.strip()]
    rows_b[0]["suspended_principle"] = "synthetic_test_field"
    f_b.write_text(
        "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows_b),
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError, match="Custody checksum verification FAILED"):
        run_confirmatory_campaign(stages=("evaluate",), **kwargs)

    # 2. Even if an attacker reseals CUSTODY_SHA256SUMS.json, SQLite parity STILL blocks it!
    write_custody_checksum_manifest(a_dir)
    write_custody_checksum_manifest(b_dir)
    with pytest.raises(RuntimeError, match="SQLite-to-receipt parity check FAILED"):
        run_confirmatory_campaign(stages=("evaluate",), **kwargs)


def test_independent_archive_audit_restores_and_verifies_full_campaign(tmp_path: Path) -> None:
    """Independent archive audit restores dual-archived .tar.gz and cross-checks world."""

    plan_path = tmp_path / "indep_plan.json"
    _write_mini_plan(
        plan_path,
        seeds_a=[20270401],
        seeds_b=[20270401],
        arms_a=("A9_ABSTRACT_PRINCIPLES", "RAW_HISTORY_LLM", "A9_MINUS_M5", "A9_NO_EXEMPLARS"),
        arms_b=("A9_ABSTRACT_PRINCIPLES", "RAW_HISTORY_LLM"),
        models=({"model_id": "mock-local", "family": "local"},),
    )
    # Match §8 defaults cleanly
    p_data = json.loads(plan_path.read_text(encoding="utf-8"))
    p_data["model_sampling_characterization_s8"]["n_prompts"] = 4
    p_data["model_sampling_characterization_s8"]["n_replicates"] = 2
    plan_path.write_text(json.dumps(p_data, indent=2, sort_keys=True), encoding="utf-8")

    prim_arch = tmp_path / "primary_archives"
    sec_arch = tmp_path / "secondary_archives"
    run_confirmatory_campaign(
        plan_path=plan_path,
        output_root=tmp_path / "out",
        archive_dir=prim_arch,
        secondary_archive_dir=sec_arch,
        backend_factory=make_offline_mock_backend_factory(),
        s8_n_prompts=4,
        s8_n_replicates=2,
        bootstrap_resamples=100,
        run_clean_room_restore=False,
        claim_status="offline_mock_dry_run_only",
    )

    audit = run_independent_confirmatory_archive_audit(
        plan_path=plan_path,
        primary_archive_dir=prim_arch,
        secondary_archive_dir=sec_arch,
        expected_plan_sha256=sha256_file(plan_path),
        bootstrap_resamples=100,
        claim_status="offline_mock_dry_run_only",
        run_clean_room_subprocess=True,
    )
    assert audit["archives_verified_count"] == 5
    assert audit["secondary_archive_checked"] is True
    assert audit["world_generator_audits"]["local"]["s8"]["total_calls"] == 8
    assert audit["world_generator_audits"]["local"]["track_a"]["checked_decisions"] == 96
    assert audit["world_generator_audits"]["local"]["track_b"]["checked_decisions"] == 96
    h1_sens = audit["evaluation"]["hypotheses"]["H1_transfer_g2_primary"]["local"][
        "sensitivity_to_key_information_assumptions"
    ]
    assert h1_sens["one_copy_of_law_g2"]["total_pairs"] == 5

    # 1. Track A/B archive_sha256 mismatch against external pin MUST fail closed
    good_arch_pins = {
        a["archive_name"]: a["archive_sha256"]
        for a in audit["combined_run_summary"]["custody_anchors"]
    }
    good_bund_pins = {
        a["bundle_name"]: a["bundle_sha256"]
        for a in audit["combined_run_summary"]["custody_anchors"]
    }
    bad_arch_pins = dict(good_arch_pins)
    bad_arch_pins["track_a_local_normal.tar.gz"] = "0" * 64
    with pytest.raises(RuntimeError, match="Primary archive SHA mismatch"):
        run_independent_confirmatory_archive_audit(
            plan_path=plan_path,
            primary_archive_dir=prim_arch,
            secondary_archive_dir=sec_arch,
            expected_plan_sha256=sha256_file(plan_path),
            expected_archive_sha256=bad_arch_pins,
            expected_bundle_sha256=good_bund_pins,
            require_all_expected_pins=True,
            bootstrap_resamples=50,
            claim_status="offline_mock_dry_run_only",
            run_clean_room_subprocess=False,
        )

    # 2. Track A/B bundle_sha256 mismatch against external pin MUST fail closed
    bad_bund_pins = dict(good_bund_pins)
    bad_bund_pins["track_b_local_inverted"] = "f" * 64
    with pytest.raises(RuntimeError, match="Bundle SHA mismatch"):
        run_independent_confirmatory_archive_audit(
            plan_path=plan_path,
            primary_archive_dir=prim_arch,
            secondary_archive_dir=sec_arch,
            expected_plan_sha256=sha256_file(plan_path),
            expected_archive_sha256=good_arch_pins,
            expected_bundle_sha256=bad_bund_pins,
            require_all_expected_pins=True,
            bootstrap_resamples=50,
            claim_status="offline_mock_dry_run_only",
            run_clean_room_subprocess=False,
        )

    # 3. Tampered S8 aggregate metric in resealed report JSON MUST fail closed
    import tarfile

    from resonance_world.experimental_runtime.gi_v04_arena import (
        write_custody_checksum_manifest,
    )

    tampered_prim = tmp_path / "tampered_prim"
    tampered_sec = tmp_path / "tampered_sec"
    tampered_prim.mkdir()
    tampered_sec.mkdir()
    for arch in prim_arch.glob("*.tar.gz"):
        (tampered_prim / arch.name).write_bytes(arch.read_bytes())
        (tampered_sec / arch.name).write_bytes(arch.read_bytes())

    s8_unpack = tmp_path / "s8_tamper_unpack"
    s8_unpack.mkdir()
    with tarfile.open(tampered_prim / "s8_characterization_local.tar.gz", "r:gz") as tf:
        tf.extractall(s8_unpack, filter="data")
    s8_dir = s8_unpack / "s8_characterization_local"
    s8_rep_path = s8_dir / "s8-characterization-report.json"
    s8_rep = json.loads(s8_rep_path.read_text(encoding="utf-8"))
    s8_rep["sampling_metrics_s8"]["valid_contract_rate"] = 0.25
    s8_rep_path.write_text(json.dumps(s8_rep, indent=2, sort_keys=True), encoding="utf-8")
    write_custody_checksum_manifest(s8_dir)

    tampered_s8_tar = tampered_prim / "s8_characterization_local.tar.gz"
    with tarfile.open(tampered_s8_tar, "w:gz") as tf:
        tf.add(s8_dir, arcname="s8_characterization_local")
    (tampered_sec / "s8_characterization_local.tar.gz").write_bytes(tampered_s8_tar.read_bytes())

    with pytest.raises(RuntimeError, match="S8 metric mismatch"):
        run_independent_confirmatory_archive_audit(
            plan_path=plan_path,
            primary_archive_dir=tampered_prim,
            secondary_archive_dir=tampered_sec,
            expected_plan_sha256=sha256_file(plan_path),
            bootstrap_resamples=50,
            claim_status="offline_mock_dry_run_only",
            run_clean_room_subprocess=False,
        )
