"""Zero-GPU tests for the Resonance Immune Mesh prototype (Vaccines, Red-Team, 3-Curve)."""

from __future__ import annotations

from pathlib import Path

import pytest

from resonance_world.experimental_runtime.gi_v04_arena import (
    build_gi_v04_world,
    build_neutral_source_ledger,
)
from resonance_world.experimental_runtime.gi_v04_m5 import (
    AbstractPrincipleBook,
    M5Principle,
    extract_m5_from_public_ledger,
)
from resonance_world.experimental_runtime.immune_mesh_prototype import (
    ShadowCourtImporter,
    export_m5_vaccine_pack,
    render_three_curve_svg_html,
    run_adversarial_m5_audit,
    run_self_amortizing_mesh_simulation,
    verify_vaccine_pack_integrity,
)


def test_m5_vaccine_export_zero_leakage_and_shadow_court_compatible_vs_counter_law() -> None:
    """Vaccine export blocks private leaks; Shadow Court promotes compatible & rejects opposite."""

    world_a = build_gi_v04_world(seed=20270401, law_polarity="normal")
    ledger_a = build_neutral_source_ledger(world_a)
    book_a = extract_m5_from_public_ledger(ledger_a)
    active_p = next(p for p in book_a.principles if p.status == "active")

    pack = export_m5_vaccine_pack(
        active_p,
        source_org_id="org-alpha",
        source_registry_event_sha256="a" * 64,
        model_families_verified=("gemma4", "qwen3"),
    )
    assert verify_vaccine_pack_integrity(pack)["verified"] is True

    # Injecting an unstripped alias or private token into a principle must block export
    leaked_p = M5Principle.from_dict(active_p.to_dict())
    leaked_p.predicted_effect = "leaked hidden_root detail"
    with pytest.raises(RuntimeError, match="private token leaked"):
        export_m5_vaccine_pack(
            leaked_p, source_org_id="org-alpha", source_registry_event_sha256="a" * 64
        )

    # Org B (law-compatible): starts strictly in 'proposed', promotes ONLY after Org B validation
    book_b_compat = AbstractPrincipleBook(min_independent_support=2)
    court_compat = ShadowCourtImporter(
        target_org_id="org-beta",
        target_book=book_b_compat,
        validator_id="org-beta-independent-validator",
    )
    staged = court_compat.import_vaccine(pack)
    assert staged.status == "proposed"  # Never auto-activated!

    promoted = court_compat.shadow_validate(
        pack_id=pack.pack_id, org_b_service_alias="beta-svc-1", succeeded=True
    )
    assert promoted.status == "active"

    # Org C (counter-law): shadow validation fails -> abstained with 0% collateral to intact rules
    book_c_counter = AbstractPrincipleBook(min_independent_support=2)
    intact_c = book_c_counter.propose(
        principle_id="org-c-intact-0",
        scope="org_c",
        failure_pattern="ttl_expiry=>origin_miss_burst",
        applies_if=("ttl_expiry=>origin_miss_burst",),
        excluded_if=(),
        action_class="absorb_miss_burst",
        predicted_effect="ok",
        falsifier="fail",
        proposer_id="org-c-g1",
        evidence_ref="c:0",
        service_alias="c-svc-0",
        generation=1,
    )
    book_c_counter.validate(
        intact_c.principle_id,
        validator_id="org-c-g2",
        evidence_ref="c:1",
        service_alias="c-svc-1",
        succeeded=True,
        generation=2,
    )
    assert intact_c.status == "active"

    court_counter = ShadowCourtImporter(
        target_org_id="org-gamma",
        target_book=book_c_counter,
        validator_id="org-gamma-validator",
    )
    court_counter.import_vaccine(pack)
    rejected = court_counter.shadow_validate(
        pack_id=pack.pack_id, org_b_service_alias="gamma-svc-1", succeeded=False
    )
    assert rejected.status == "abstained"
    assert intact_c.status == "active"  # Zero collateral damage!


def test_adversarial_falsifier_detects_missing_excluded_if_and_emits_child() -> None:
    """Adversarial audit catches missing excluded_if and emits governed posthoc_motivated child."""

    world = build_gi_v04_world(seed=20270401, law_polarity="normal")
    book = extract_m5_from_public_ledger(build_neutral_source_ledger(world))

    # Clean GI-v0.4.5 principles already carry excluded_if -> 1.0 immunity score, 0 child patches
    clean_audit = run_adversarial_m5_audit(book.principles)
    assert clean_audit["audited_principles"] == 4
    assert clean_audit["mean_immunity_score"] == 1.0
    assert clean_audit["governed_child_candidates"] == []

    # Strip excluded_if from concurrency principle -> caught by red-team audit!
    weakened = [M5Principle.from_dict(p.to_dict()) for p in book.principles]
    conc_p = next(
        p for p in weakened if p.failure_pattern == "concurrency_up=>throughput_up,wait_down"
    )
    conc_p.excluded_if = ()

    weak_audit = run_adversarial_m5_audit(weakened)
    assert weak_audit["mean_immunity_score"] < 1.0
    assert len(weak_audit["governed_child_candidates"]) == 1
    child = weak_audit["governed_child_candidates"][0]
    assert child["registry_initial_status"] == "posthoc_motivated"
    assert child["auto_activated"] is False
    assert "concurrency_up=>wait_up,throughput_down" in child["patch_excluded_if"]


def test_three_curve_self_amortizing_simulation_and_svg_dashboard(tmp_path: Path) -> None:
    """Resonance Immune Mesh cuts cloud spend sharply while matching cloud accuracy."""

    # Seed 20270602 uses a non-canonical law variant so static local prior cannot cheat
    rep = run_self_amortizing_mesh_simulation(seed=20270602, n_waves=8, shift_wave=6)
    s = rep["summary"]

    assert s["immune_mesh_final_accuracy"] >= 0.90
    assert s["immune_mesh_final_accuracy"] > s["all_local_static_final_accuracy"] + 0.50
    assert s["spend_reduction_vs_all_cloud_pct"] >= 60.0
    assert s["token_reduction_factor_vs_all_cloud"] >= 2.0
    assert s["breakeven_wave_vs_all_cloud"] is not None
    assert s["m5_inductions_c_gt_0"] >= 3
    assert s["m5_surgical_suspensions"] == 1
    assert s["symptom_drift_traps_caught"] == "7/8" or s["symptom_drift_traps_caught"] == "8/8"
    assert s["mesh_tier_counts"]["system1_deterministic"] > 0
    assert s["mesh_tier_counts"]["local_llm"] > 0

    # Pre-vaccinated org skips initial cloud discovery cost completely on vaccinated patterns
    vax_rep = run_self_amortizing_mesh_simulation(
        seed=20270602,
        n_waves=8,
        shift_wave=6,
        vaccinated_patterns={
            "dependency_stall=>caller_backlog": "stale_while_revalidate",
            "concurrency_up=>throughput_up,wait_down": "throttle_concurrency",
        },
    )
    assert (
        vax_rep["summary"]["immune_mesh_total_spend_usd"]
        < rep["summary"]["immune_mesh_total_spend_usd"]
    )

    html = render_three_curve_svg_html(rep)
    out = tmp_path / "immune_mesh.html"
    out.write_text(html, encoding="utf-8")
    assert "<svg" in html and "Resonance Immune Mesh" in html
