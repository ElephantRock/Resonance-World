"""Permanent qualification, negative-control, and regression tests for GI-v0.6 Phase 1."""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from resonance_world.experimental_runtime.gi_v06_arena import (
    DEV_FAMILIES,
    NEUTRAL_ACTIONS_V06,
    NOVEL_FAMILIES,
    CompletenessRouter,
    MockV06Gen2ValidatorBackend,
    MockV06ProposerBackend,
    OpenAICompatV06ProposerBackend,
    build_gi_v06_world,
    build_v06_g1_proposer_prompt,
    export_deterministic_v06_archive,
    get_family_vocabulary,
    induce_and_validate_v06_m5,
    mask_alphanumeric_shape,
    parse_v06_proposer_response,
    run_gi_v06_smoke_suite,
)
from resonance_world.experimental_runtime.gi_v06_qualification import (
    DEFAULT_QUALIFICATION_SEEDS,
    run_gi_v06_generator_qualification,
)


def test_gi_v06_all_six_qualification_gates_pass() -> None:
    report = run_gi_v06_generator_qualification(seeds=DEFAULT_QUALIFICATION_SEEDS)
    assert report["all_passed"] is True
    expected_gates = {
        "shape_and_order_shortcut_gate",
        "failed_list_elimination_gate",
        "blind_order_proposer_gate",
        "template_diversity_and_disjointness_gate",
        "open_vocabulary_and_blinding_gate",
        "completeness_router_gate",
    }
    assert set(report["gates"].keys()) == expected_gates
    for name, gate in report["gates"].items():
        assert gate["passed"] is True, f"Gate {name} failed: {gate}"


def test_negative_control_shape_leak_fails_qualification() -> None:
    """Injecting a family-specific shape leak must fail shape_and_order_shortcut_gate."""

    def leaky_world_builder(seed: int, law_polarity: str = "normal", **kwargs):
        w = build_gi_v06_world(seed, law_polarity, **kwargs)
        fam_idx = {fam: i + 1 for i, fam in enumerate(w.active_families)}
        leaky_cases = tuple(
            dataclasses.replace(c, report=c.report + ("!" * fam_idx[c.family]))
            for c in w.transfer_cases
        )
        return dataclasses.replace(w, transfer_cases=leaky_cases)

    report = run_gi_v06_generator_qualification(
        seeds=DEFAULT_QUALIFICATION_SEEDS[:4],
        world_builder=leaky_world_builder,
    )
    assert report["all_passed"] is False
    assert report["gates"]["shape_and_order_shortcut_gate"]["passed"] is False
    assert (
        report["gates"]["shape_and_order_shortcut_gate"]["observed"]["max_decision_rate"] > 0.25
    )


def test_negative_control_n_minus_1_failed_actions_fails_qualification() -> None:
    """Setting N-1 failed actions per family must immediately fail failed_list_elimination_gate."""

    def elim_leaky_world_builder(seed: int, law_polarity: str = "normal", **kwargs):
        kwargs["failed_per_family_override"] = len(NEUTRAL_ACTIONS_V06) - 1
        return build_gi_v06_world(seed, law_polarity, **kwargs)

    report = run_gi_v06_generator_qualification(
        seeds=DEFAULT_QUALIFICATION_SEEDS[:4],
        world_builder=elim_leaky_world_builder,
    )
    assert report["all_passed"] is False
    assert report["gates"]["failed_list_elimination_gate"]["passed"] is False
    assert (
        report["gates"]["failed_list_elimination_gate"]["observed"][
            "expected_uniform_decision_rate"
        ]
        > 0.99
    )


def test_negative_control_private_leakage_fails_qualification() -> None:
    """Leaking private_salt into the proposer prompt must immediately fail blinding gate."""

    def leaky_prompt_builder(world):
        return build_v06_g1_proposer_prompt(world) + f"\n# debug={world.private_salt}\n"

    report = run_gi_v06_generator_qualification(
        seeds=DEFAULT_QUALIFICATION_SEEDS[:3],
        proposer_prompt_builder=leaky_prompt_builder,
    )
    assert report["all_passed"] is False
    assert report["gates"]["open_vocabulary_and_blinding_gate"]["passed"] is False
    obs = report["gates"]["open_vocabulary_and_blinding_gate"]["observed"]
    assert obs["two_world_mismatches"] > 0
    assert obs["private_salt_leaks"] > 0


def test_shape_lock_exact_invariance_within_each_style() -> None:
    """Every family & polarity within the same style has the exact same masked shape."""
    for pool in ("dev", "novel"):
        w_n = build_gi_v06_world(202601, "normal", pool=pool)
        w_i = build_gi_v06_world(202601, "inverted", pool=pool)
        shapes_by_style: dict[int, set[str]] = {}
        for w in (w_n, w_i):
            for r in (*w.gen1_rows, *w.gen2_rows):
                shapes_by_style.setdefault(r.style, set()).add(
                    mask_alphanumeric_shape(r.report)
                )
            for c in w.transfer_cases:
                shapes_by_style.setdefault(c.style, set()).add(
                    mask_alphanumeric_shape(c.report)
                )
        for style, shapes in shapes_by_style.items():
            assert len(shapes) == 1, f"Style {style} leaked multiple shapes: {shapes}"


def test_disjoint_dev_and_novel_pools_and_open_vocab_proposer_defaults() -> None:
    assert set(DEV_FAMILIES).isdisjoint(set(NOVEL_FAMILIES))
    assert get_family_vocabulary(DEV_FAMILIES).isdisjoint(get_family_vocabulary(NOVEL_FAMILIES))

    backend = OpenAICompatV06ProposerBackend(
        endpoint="http://127.0.0.1:1234/v1/chat/completions",
        model_id="test-model",
    )
    assert backend.max_tokens == 8192

    # Unclosed <think> tag must be rejected fail-closed
    props, err = parse_v06_proposer_response("<think>reasoning never finished...")
    assert props == []
    assert err == "unclosed_thinking_tag"

    # Separation enforcement: validator_id == proposer_id must raise ValueError
    world = build_gi_v06_world(202601, "normal", pool="dev")
    with pytest.raises(ValueError, match="Separation violation"):
        induce_and_validate_v06_m5(
            world=world,
            proposer=MockV06ProposerBackend(),
            validator=MockV06Gen2ValidatorBackend(),
            proposer_id="same-id",
            validator_id="same-id",
        )


def test_completeness_router_and_smoke_suite_with_deterministic_archive(tmp_path: Path) -> None:
    router = CompletenessRouter(expected_active_families=4)
    assert router.route([{"card_id": f"c{i}"} for i in range(4)]).route_mode == "BOOK_FAST"
    for k in range(4):
        assert router.route([{"card_id": f"c{i}"} for i in range(k)]).route_mode == "RAW_FALLBACK"

    custody_dir = tmp_path / "gi_v06_smoke_bundle"
    arch1 = tmp_path / "arch_primary"
    arch2 = tmp_path / "arch_secondary"
    result = run_gi_v06_smoke_suite(
        seeds=[202601, 202602],
        pool="novel",
        custody_dir=custody_dir,
        archive_dir=arch1,
        secondary_archive_dir=arch2,
    )
    assert result["status"] == "SEALED"
    assert result["custody_verified"] is True
    assert result["decision_accuracy"] >= 0.90
    assert result["g2_pair_accuracy"] >= 0.85
    assert result["archives"]["primary"]["sha256"] == result["archives"]["secondary"]["sha256"]

    # Mutate file mtimes and re-export: deterministic .tar.gz SHA-256 must remain byte-identical
    for p in custody_dir.rglob("*"):
        if p.is_file():
            os.utime(p, (1_700_000_000, 1_700_000_000))
    arch3 = export_deterministic_v06_archive(
        custody_dir, tmp_path / "arch_third", f"{custody_dir.name}.tar.gz"
    )
    assert arch3["sha256"] == result["archives"]["primary"]["sha256"]


def test_qualification_cli_exits_zero_and_outputs_valid_json() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    script = repo_root / "scripts" / "run_gi_v06_qualification.py"
    proc = subprocess.run(
        [sys.executable, "-B", str(script)],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["all_passed"] is True
    assert len(payload["gates"]) == 6
