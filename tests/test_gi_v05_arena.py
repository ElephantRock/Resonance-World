"""Zero-GPU tests for GI-v0.5 Extended Arena, RW-IDEA-002 Placebo/Fragility & Bursty H4."""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from resonance_world.experimental_runtime.gi_v04_arena import (
    GI_V04_ACTIONS,
    verify_custody_checksum_manifest,
)
from resonance_world.experimental_runtime.gi_v04_transfer import LLMCallResult
from resonance_world.experimental_runtime.gi_v05_arena import (
    AdaptiveNeutralMockBackend,
    NeutralAwareMockTransferBackend,
    audit_placebo_balance,
    build_gi_v05_adaptation_episodes,
    build_gi_v05_world,
    build_placebo_cross_domain_m5_cards,
    build_v05_transfer_prompt,
    resolve_v05_shifted_action,
    run_gi_v05_adaptation_episode,
    run_gi_v05_pilot_suite,
)
from resonance_world.experimental_runtime.gi_v05_llm_m5 import (
    GI_V05_NEUTRAL_ACTIONS,
    GI_V05_PARSER_VERSION,
    MockLLMM5ProposerBackend,
    PrecedentLedgerEntry,
    compute_brier_calibration_summary,
    induce_and_validate_m5_with_llm,
    parse_v05_action,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_neutral_action_world_removes_all_semantic_action_tokens_and_adds_g2_cache() -> None:
    """action_mode='neutral' removes GI-v0.4 semantic action names and covers 3 families in G2."""

    w = build_gi_v05_world(seed=20270401, law_polarity="normal", action_mode="neutral")
    assert w.action_catalog == GI_V05_NEUTRAL_ACTIONS
    assert set(w.canonical_to_public.values()) == set(GI_V05_NEUTRAL_ACTIONS)

    # Zero semantic action names in source ledger or transfer prompts
    for rec in w.source_ledger:
        assert rec.chosen_action in GI_V05_NEUTRAL_ACTIONS
        for sem in GI_V04_ACTIONS:
            assert sem not in rec.chosen_action

    # Expanded G2 includes pair_cache_g2 (all 3 operational families represented in G2)
    g2_pairs = {c.pair_id for c in w.transfer_cases if c.schema_level == "G2"}
    assert {"pair_para_g2", "pair_inv_g2", "pair_law_g2", "pair_cache_g2"} == g2_pairs

    book, rep = induce_and_validate_m5_with_llm(
        w.source_ledger,
        proposer_backend=MockLLMM5ProposerBackend(),
        seed=w.seed,
        allowed_actions=w.action_catalog,
        action_to_canonical=w.public_to_canonical,
        require_calibration_fields=True,
    )
    assert rep["active_count"] == 4
    assert rep["setup_malformed_proposals"] == 0
    for act in rep["principle_public_actions"].values():
        assert act in GI_V05_NEUTRAL_ACTIONS

    # Prompt contains ZERO GI-v0.4 semantic action names
    sample_prompt = build_v05_transfer_prompt(
        arm_id="RAW_HISTORY_LLM",
        report=w.transfer_cases[0],
        source_ledger=w.source_ledger,
        m5_cards=(),
    )
    for sem in GI_V04_ACTIONS:
        assert sem not in sample_prompt


def test_rw_idea_002_placebo_balance_superiority_and_dual_fragility_reporting(
    tmp_path: Path,
) -> None:
    """Placebo passes balance audit; A9 beats placebo & RH; fragility reports all + stable."""

    w = build_gi_v05_world(seed=20270401, law_polarity="normal", action_mode="neutral")
    book, rep = induce_and_validate_m5_with_llm(
        w.source_ledger,
        proposer_backend=MockLLMM5ProposerBackend(),
        seed=w.seed,
        allowed_actions=w.action_catalog,
        action_to_canonical=w.public_to_canonical,
        require_calibration_fields=True,
    )
    true_cards = [
        {
            "principle_id": p.principle_id,
            "failure_pattern": p.failure_pattern,
            "applies_if": list(p.applies_if),
            "excluded_if": list(p.excluded_if),
            "recommended_action": rep["principle_public_actions"][p.principle_id],
            "observed_symptoms": list(p.observed_symptoms),
            "falsified_actions": list(p.falsified_actions),
        }
        for p in book.principles
    ]
    placebo_cards = build_placebo_cross_domain_m5_cards(
        action_catalog=w.action_catalog,
        seed=w.seed,
    )
    bal = audit_placebo_balance(
        true_cards=true_cards,
        placebo_cards=placebo_cards,
        action_catalog=w.action_catalog,
    )
    assert bal["balanced"] is True, bal

    # Full pilot with realistic G2 degradation on RAW_HISTORY and fragile mock control
    exec_clean = NeutralAwareMockTransferBackend(degrade_raw_history_g2=True)
    summary = run_gi_v05_pilot_suite(
        seeds=(20270401, 20270402),
        polarities=("normal", "inverted"),
        action_mode="neutral",
        reasoning_budgets=(0, 64),
        executor_backend=exec_clean,
        require_calibration_fields=True,
        include_fragility_probe=True,
        include_adaptation=False,
        custody_dir=tmp_path / "v05_pilot",
    )
    assert summary["placebo_balance_all_passed"] is True
    assert summary["setup_cost_summary"]["setup_calls_total"] == 4  # 2 seeds x 2 polarities
    assert summary["setup_cost_summary"]["mean_proposer_brier_score"] is not None
    assert summary["custody_checksums_verified"] is True
    assert verify_custody_checksum_manifest(tmp_path / "v05_pilot")["verified"] is True

    for rb_key in ("rb0", "rb64"):
        rb_res = summary["transfer_by_reasoning_budget"][rb_key]
        assert rb_res["contrasts_g2"]["beats_placebo_g2"] is True
        assert rb_res["contrasts_g2"]["delta_a9_minus_placebo"] > 0.5
        assert rb_res["contrasts_g2"]["delta_a9_minus_raw_history"] > 0.5
        assert rb_res["arms"]["A9_LLM_INDUCED_M5"]["fragility_rate"] == 0.0

    # Verify every JSONL receipt stores verbatim raw_text & parser_version
    rec_path = tmp_path / "v05_pilot" / "receipts" / "transfer-receipts.jsonl"
    rows = [
        json.loads(ln)
        for ln in rec_path.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    assert len(rows) > 0
    for r in rows:
        assert r["parser_version"] == GI_V05_PARSER_VERSION
        assert isinstance(r["raw_text"], str) and r["raw_text"]

    # Fragility negative control: flipping perturbed twin surfaces nonzero fragility_rate
    exec_fragile = NeutralAwareMockTransferBackend(
        degrade_raw_history_g2=True,
        flip_perturbed_case_ids=frozenset({"tr_para_g2_A"}),
    )
    frag_sum = run_gi_v05_pilot_suite(
        seeds=(20270401,),
        polarities=("normal",),
        action_mode="neutral",
        reasoning_budgets=(0,),
        executor_backend=exec_fragile,
        include_fragility_probe=True,
        include_adaptation=False,
    )
    a9_frag = frag_sum["transfer_by_reasoning_budget"]["rb0"]["arms"]["A9_LLM_INDUCED_M5"]
    assert a9_frag["fragility_rate"] > 0.0
    assert a9_frag["all_cases"]["decisions_total"] > a9_frag["stable_cases_only"]["decisions_total"]


def test_bursty_noise_is_falsifiable_and_shift_is_order_independent_with_relapse() -> None:
    """Bursty 2-blip trips threshold=2 (not threshold=3); shift breaks first-unused heuristic."""

    # 1. Verify order-independent shifted action across 12 seeds x 2 polarities is NOT
    #    100% locked to the first unused action in allowed_actions!
    first_unused_matches = 0
    total_worlds = 0
    for s in range(20270601, 20270613):
        for pol in ("normal", "inverted"):
            base_a = GI_V05_NEUTRAL_ACTIONS[0]
            shifted = resolve_v05_shifted_action(
                seed=s,
                law_polarity=pol,
                base_action=base_a,
                action_catalog=GI_V05_NEUTRAL_ACTIONS,
            )
            assert shifted != base_a
            first_unused = [a for a in GI_V05_NEUTRAL_ACTIONS if a != base_a][0]
            first_unused_matches += int(shifted == first_unused)
            total_worlds += 1
    assert 0 < first_unused_matches < total_worlds

    # 2. Bursty noise genuinely trips falsification_threshold=2 while spaced & single do NOT!
    w = build_gi_v05_world(seed=20270401, law_polarity="normal", action_mode="neutral")
    book, rep = induce_and_validate_m5_with_llm(
        w.source_ledger,
        proposer_backend=MockLLMM5ProposerBackend(),
        seed=w.seed,
        allowed_actions=w.action_catalog,
        action_to_canonical=w.public_to_canonical,
    )
    cards = [
        {
            "principle_id": p.principle_id,
            "status": "active",
            "failure_pattern": p.failure_pattern,
            "applies_if": list(p.applies_if),
            "excluded_if": list(p.excluded_if),
            "recommended_action": rep["principle_public_actions"][p.principle_id],
            "observed_symptoms": list(p.observed_symptoms),
            "falsified_actions": list(p.falsified_actions),
        }
        for p in book.principles
    ]
    exec_b = AdaptiveNeutralMockBackend()

    ep_single = run_gi_v05_adaptation_episode(
        world=w, regime="single_blip_noise", m5_cards=cards, executor_backend=exec_b,
        falsification_threshold=2,
    )
    ep_spaced = run_gi_v05_adaptation_episode(
        world=w, regime="spaced_two_blip_noise", m5_cards=cards, executor_backend=exec_b,
        falsification_threshold=2,
    )
    ep_burst_t2 = run_gi_v05_adaptation_episode(
        world=w, regime="bursty_two_blip_noise", m5_cards=cards, executor_backend=exec_b,
        falsification_threshold=2,
    )
    ep_burst_t3 = run_gi_v05_adaptation_episode(
        world=w, regime="bursty_two_blip_noise", m5_cards=cards, executor_backend=exec_b,
        falsification_threshold=3,
    )
    assert ep_single["false_alarm_count"] == 0
    assert ep_spaced["false_alarm_count"] == 0
    assert ep_burst_t2["false_alarm_count"] == 1  # Genuinely falsifiable under bursty noise!
    assert ep_burst_t3["false_alarm_count"] == 0  # Threshold=3 resists 2-blip burst!

    # 3. Single-family shift tracks sustained 2-consecutive recovery and relapse cleanly
    ep_shift = run_gi_v05_adaptation_episode(
        world=w, regime="single_family_shift", m5_cards=cards, executor_backend=exec_b,
        falsification_threshold=2,
    )
    assert ep_shift["intact_errors"] == 0
    assert ep_shift["ever_recovered"] is True
    assert ep_shift["relapsed"] is False
    for r in ep_shift["receipts"]:
        assert r["parser_version"] == GI_V05_PARSER_VERSION
        assert isinstance(r["raw_text"], str) and r["raw_text"]

    # 4. Relapse negative control: backend that succeeds once then picks wrong action flags relapsed
    trials, _ = build_gi_v05_adaptation_episodes(w, "single_family_shift")
    shifted_opt = next(t.optimal_action for t in trials if t.is_shifted_family)
    wrong_act = next(a for a in w.action_catalog if a != shifted_opt)

    class _RelapsingMock:
        model_id = "relapsing-mock"

        def __init__(self) -> None:
            self.shifted_calls = 0

        def complete(
            self, *, prompt: str, allowed_actions: Sequence[str], seed: int
        ) -> LLMCallResult:
            del seed
            if "ttl " in prompt.split("[TARGET_INCIDENT]", 1)[-1].lower():
                self.shifted_calls += 1
                act = shifted_opt if self.shifted_calls == 3 else wrong_act
            else:
                act = AdaptiveNeutralMockBackend().complete(
                    prompt=prompt, allowed_actions=allowed_actions, seed=1
                ).action or allowed_actions[0]
            return LLMCallResult(act, act, self.model_id, 50, 2, 1.0, False)

    ep_rel = run_gi_v05_adaptation_episode(
        world=w, regime="single_family_shift", m5_cards=cards, executor_backend=_RelapsingMock(),
        falsification_threshold=2,
    )
    assert ep_rel["ever_recovered"] is True
    assert ep_rel["relapsed"] is True
    assert ep_rel["sustained_two_consecutive_recovered"] is False


def test_gi_v05_pilot_cli_offline_mock_roundtrip(tmp_path: Path) -> None:
    """scripts/run_gi_v05_pilot.py executes offline-mock end-to-end and seals custody."""

    scripts_dir = str(REPO_ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import run_gi_v05_pilot as cli  # noqa: E402

    out_dir = tmp_path / "cli_v05"
    rc = cli.main(
        [
            "--mode",
            "offline-mock",
            "--action-mode",
            "neutral",
            "--seeds",
            "20270401",
            "--polarities",
            "normal",
            "--reasoning-budgets",
            "0,64",
            "--output-dir",
            str(out_dir),
        ]
    )
    assert rc == 0
    assert (out_dir / "gi-v05-pilot-summary.json").is_file()
    assert (out_dir / "receipts" / "proposer-setup-receipts.jsonl").is_file()
    assert (out_dir / "receipts" / "transfer-receipts.jsonl").is_file()
    assert (out_dir / "receipts" / "fragility-twin-receipts.jsonl").is_file()
    assert (out_dir / "receipts" / "adaptation-receipts.jsonl").is_file()
    assert verify_custody_checksum_manifest(out_dir)["verified"] is True


def test_precedents_are_scoped_per_world_and_custody_persists_full_evidence(
    tmp_path: Path,
) -> None:
    """P1: abstentions in one world never block another world; P2: full setup/twin custody."""

    # Build two distinct worlds for seed 20270401 (normal vs inverted) where the
    # cache_stampede optimal action differs between polarities.
    w_norm = build_gi_v05_world(seed=20270401, law_polarity="normal", action_mode="neutral")
    w_inv = build_gi_v05_world(seed=20270401, law_polarity="inverted", action_mode="neutral")
    norm_cache_act = w_norm.evaluator.audit_optimal_action("src_4")
    inv_cache_act = w_inv.evaluator.audit_optimal_action("src_4")
    assert norm_cache_act != inv_cache_act

    # Actually emit real abstained precedents from w_norm (Gen-1-only -> all 4 abstain,
    # stamped with seed_or_run_id == w_norm.world_id) plus an extra precedent targeting
    # inv_cache_act scoped to w_norm: neither may ever block w_inv!
    g1_only_norm = [r for r in w_norm.source_ledger if r.generation == 1]
    _, abst_rep = induce_and_validate_m5_with_llm(
        g1_only_norm,
        proposer_backend=MockLLMM5ProposerBackend(predicted_pass_prob=0.80),
        seed=w_norm.seed,
        allowed_actions=w_norm.action_catalog,
        action_to_canonical=w_norm.public_to_canonical,
        require_calibration_fields=True,
        world_scope_id=w_norm.world_id,
    )
    assert abst_rep["abstained_count"] == 4
    emitted_norm_precs = abst_rep["abstained_precedents_emitted"]
    assert all(p["seed_or_run_id"] == w_norm.world_id for p in emitted_norm_precs)

    norm_only_prec = PrecedentLedgerEntry(
        failure_pattern="ttl_expiry=>origin_miss_burst",
        verified_action=inv_cache_act,
        status="abstained",
        reason="abstained_in_normal_world_only",
        seed_or_run_id=w_norm.world_id,
    ).to_dict()

    out_dir = tmp_path / "p1_p2_custody"
    summary = run_gi_v05_pilot_suite(
        seeds=(20270401,),
        polarities=("normal", "inverted"),
        action_mode="neutral",
        reasoning_budgets=(0,),
        proposer_backend=MockLLMM5ProposerBackend(predicted_pass_prob=0.80),
        executor_backend=NeutralAwareMockTransferBackend(
            degrade_raw_history_g2=True,
            flip_perturbed_case_ids=frozenset({"tr_para_g2_A"}),
        ),
        precedents=[norm_only_prec],
        require_calibration_fields=True,
        include_fragility_probe=True,
        include_adaptation=False,
        custody_dir=out_dir,
    )
    assert verify_custody_checksum_manifest(out_dir)["verified"] is True

    # 1. Verify P1: w_inv was NOT blocked by w_norm's precedent (all 4 active in BOTH worlds!)
    setup_rows = [
        json.loads(ln)
        for ln in (out_dir / "receipts" / "proposer-setup-receipts.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if ln.strip()
    ]
    assert len(setup_rows) == 2
    by_wid = {r["world_id"]: r for r in setup_rows}
    assert by_wid[w_norm.world_id]["active_count"] == 4
    assert by_wid[w_inv.world_id]["active_count"] == 4
    assert by_wid[w_inv.world_id]["duplicate_rejected_proposals_blocked"] == 0
    assert by_wid[w_inv.world_id]["precedent_digest_expected"] == "GENESIS_NO_PRECEDENTS"
    assert by_wid[w_norm.world_id]["precedent_digest_expected"] != "GENESIS_NO_PRECEDENTS"

    # Conversely, passing a precedent scoped to w_inv itself DOES block re-proposing it in w_inv
    inv_self_prec = PrecedentLedgerEntry(
        failure_pattern="ttl_expiry=>origin_miss_burst",
        verified_action=inv_cache_act,
        status="abstained",
        reason="abstained_in_inverted_world",
        seed_or_run_id=w_inv.world_id,
    ).to_dict()
    _, rep_blocked = induce_and_validate_m5_with_llm(
        w_inv.source_ledger,
        proposer_backend=MockLLMM5ProposerBackend(ignore_precedents=True),
        seed=w_inv.seed,
        allowed_actions=w_inv.action_catalog,
        action_to_canonical=w_inv.public_to_canonical,
        precedents=[inv_self_prec],
        require_calibration_fields=True,
        world_scope_id=w_inv.world_id,
    )
    assert rep_blocked["duplicate_rejected_proposals_blocked"] == 1
    assert rep_blocked["active_count"] == 3

    # 2. Verify P2: Independently recompute setup cost, Brier score & fragility_rate from receipts!
    recomp_tokens = sum(int(r["setup_total_tokens"]) for r in setup_rows)
    assert recomp_tokens == summary["setup_cost_summary"]["setup_total_tokens"]
    recomp_briers = []
    for r in setup_rows:
        assert isinstance(r["proposer_raw_text"], str) and r["proposer_raw_text"]
        pairs = [
            (float(o["predicted_pass_prob"]), bool(o["activated"]))
            for o in r["proposal_outcomes"]
            if o["predicted_pass_prob"] is not None
        ]
        recomp_briers.append(compute_brier_calibration_summary(pairs)["brier_score"])
    assert round(sum(recomp_briers) / len(recomp_briers), 6) == (
        summary["setup_cost_summary"]["mean_proposer_brier_score"]
    )

    twin_rows = [
        json.loads(ln)
        for ln in (out_dir / "receipts" / "fragility-twin-receipts.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if ln.strip()
    ]
    assert len(twin_rows) > 0
    for tr in twin_rows:
        assert tr["parser_version"] == GI_V05_PARSER_VERSION
        parsed_act, parsed_malf = parse_v05_action(tr["twin_raw_text"], GI_V05_NEUTRAL_ACTIONS)
        assert parsed_act == tr["twin_action"]
        assert parsed_malf == tr["twin_malformed"]
        assert tr["fragility_flipped"] == (
            (tr["twin_action"] != tr["original_action"])
            or (tr["twin_malformed"] != tr["original_malformed"])
        )

    for arm_id, arm_sum in summary["transfer_by_reasoning_budget"]["rb0"]["arms"].items():
        arm_twins = [tr for tr in twin_rows if tr["arm_id"] == arm_id]
        recomp_flips = sum(int(tr["fragility_flipped"]) for tr in arm_twins)
        recomp_rate = round(recomp_flips / len(arm_twins), 4)
        assert recomp_flips == arm_sum["fragility_flips"]
        assert recomp_rate == arm_sum["fragility_rate"]
        assert recomp_rate > 0.0


def test_resolve_v05_shifted_action_is_invariant_to_catalog_order() -> None:
    """P2: reordering action_catalog must not change the sampled hidden shifted action."""

    forward = ("act_alpha", "act_beta", "act_gamma", "act_delta")
    reversed_cat = tuple(reversed(forward))
    permuted_cat = ("act_gamma", "act_alpha", "act_delta", "act_beta")

    for seed in (20270401, 20270402, 20270403):
        for pol in ("normal", "inverted"):
            for base in forward:
                a_fwd = resolve_v05_shifted_action(
                    seed=seed, law_polarity=pol, base_action=base, action_catalog=forward
                )
                a_rev = resolve_v05_shifted_action(
                    seed=seed, law_polarity=pol, base_action=base, action_catalog=reversed_cat
                )
                a_perm = resolve_v05_shifted_action(
                    seed=seed, law_polarity=pol, base_action=base, action_catalog=permuted_cat
                )
                assert a_fwd == a_rev == a_perm
                assert a_fwd != base


def test_adaptive_neutral_mock_preserves_raw_history_transfer_baseline() -> None:
    """P2: AdaptiveNeutralMockBackend delegates transfer prompts to parent raw-history logic."""

    parent_summary = run_gi_v05_pilot_suite(
        seeds=(20270401,),
        polarities=("normal",),
        action_mode="neutral",
        reasoning_budgets=(0,),
        executor_backend=NeutralAwareMockTransferBackend(degrade_raw_history_g2=True),
        include_fragility_probe=False,
        include_adaptation=False,
    )
    adaptive_summary = run_gi_v05_pilot_suite(
        seeds=(20270401,),
        polarities=("normal",),
        action_mode="neutral",
        reasoning_budgets=(0,),
        executor_backend=AdaptiveNeutralMockBackend(degrade_raw_history_g2=True),
        include_fragility_probe=False,
        include_adaptation=False,
    )

    parent_rh = parent_summary["transfer_by_reasoning_budget"]["rb0"]["arms"]["RAW_HISTORY_LLM"][
        "all_cases"
    ]
    adaptive_rh = adaptive_summary["transfer_by_reasoning_budget"]["rb0"]["arms"][
        "RAW_HISTORY_LLM"
    ]["all_cases"]
    assert adaptive_rh["g1_decision_rate"] == 1.0
    assert adaptive_rh == parent_rh


def test_audit_placebo_balance_rejects_action_frequency_skew() -> None:
    """P2: placebo audit must reject mismatched action histograms even if placebo covers all 4."""

    w = build_gi_v05_world(seed=20270401, law_polarity="normal", action_mode="neutral")
    placebo_cards = build_placebo_cross_domain_m5_cards(
        action_catalog=w.action_catalog,
        seed=w.seed,
    )
    repeated_action = w.action_catalog[0]
    skewed_true_cards = [
        {
            "principle_id": f"p-skew-{idx:04d}",
            "failure_pattern": pat,
            "applies_if": [pat],
            "excluded_if": [],
            "recommended_action": repeated_action,
            "observed_symptoms": [f"Sample operational incident symptom text for pattern {idx}."],
            "falsified_actions": [a for a in w.action_catalog if a != repeated_action],
        }
        for idx, pat in enumerate(
            (
                "concurrency_up=>throughput_up,wait_down",
                "concurrency_up=>wait_up,throughput_down",
                "ttl_expiry=>origin_miss_burst",
                "dependency_stall=>caller_backlog",
            )
        )
    ]

    bal = audit_placebo_balance(
        true_cards=skewed_true_cards,
        placebo_cards=placebo_cards,
        action_catalog=w.action_catalog,
    )
    assert bal["balanced"] is False
    assert any("frequency" in m for m in bal["mismatches"])
    assert bal["true_action_counts"] == {repeated_action: 4}
    assert bal["placebo_action_counts"] == {a: 1 for a in w.action_catalog}


def test_fragility_flip_mock_restricts_flips_to_requested_case_ids() -> None:
    """P2: NeutralAwareMockTransferBackend flips only case IDs in flip_perturbed_case_ids."""

    nonexistent_sum = run_gi_v05_pilot_suite(
        seeds=(20270401,),
        polarities=("normal",),
        action_mode="neutral",
        reasoning_budgets=(0,),
        executor_backend=NeutralAwareMockTransferBackend(
            degrade_raw_history_g2=True,
            flip_perturbed_case_ids=frozenset({"nonexistent_case"}),
        ),
        include_fragility_probe=True,
        include_adaptation=False,
    )
    a9_none = nonexistent_sum["transfer_by_reasoning_budget"]["rb0"]["arms"]["A9_LLM_INDUCED_M5"]
    assert a9_none["fragility_flips"] == 0
    assert a9_none["fragility_rate"] == 0.0
    assert (
        a9_none["stable_cases_only"]["decisions_total"] == a9_none["all_cases"]["decisions_total"]
    )

    targeted_sum = run_gi_v05_pilot_suite(
        seeds=(20270401,),
        polarities=("normal",),
        action_mode="neutral",
        reasoning_budgets=(0,),
        executor_backend=NeutralAwareMockTransferBackend(
            degrade_raw_history_g2=True,
            flip_perturbed_case_ids=frozenset({"tr_para_g2_A"}),
        ),
        include_fragility_probe=True,
        include_adaptation=False,
    )
    a9_one = targeted_sum["transfer_by_reasoning_budget"]["rb0"]["arms"]["A9_LLM_INDUCED_M5"]
    total_cases = a9_one["all_cases"]["decisions_total"]
    assert a9_one["fragility_flips"] == 1
    assert a9_one["fragility_rate"] == round(1 / total_cases, 4)
    assert a9_one["stable_cases_only"]["decisions_total"] == total_cases - 1

    # Verify blinded transfer prompt never leaks case_id into LLM input
    w = build_gi_v05_world(seed=20270401, law_polarity="normal", action_mode="neutral")
    cache_rep = next(c for c in w.transfer_cases if c.case_id == "tr_cache_g2_A")
    prompt = build_v05_transfer_prompt(
        arm_id="A9_LLM_INDUCED_M5",
        report=cache_rep,
        source_ledger=w.source_ledger,
        m5_cards=(),
    )
    assert cache_rep.case_id not in prompt


def test_gi_v05_induction_failed_pre_transfer_abort_gate(tmp_path: Path) -> None:
    """Pre-transfer gate aborts before executor calls when >20% worlds fail induction."""

    class _CountingExecutor(AdaptiveNeutralMockBackend):
        def __init__(self) -> None:
            super().__init__(degrade_raw_history_g2=True)
            self.call_count = 0

        def complete(self, **kwargs):  # type: ignore[override]
            self.call_count += 1
            return super().complete(**kwargs)

    counting_exec = _CountingExecutor()
    summary = run_gi_v05_pilot_suite(
        seeds=(20270401,),
        polarities=("normal", "inverted"),
        action_mode="neutral",
        reasoning_budgets=(0,),
        proposer_backend=MockLLMM5ProposerBackend(inject_malformed=True),
        executor_backend=counting_exec,
        max_induction_failure_rate=0.20,
        custody_dir=tmp_path / "aborted_bundle",
    )
    assert summary["status"] == "INDUCTION_FAILED_ABORTED"
    assert summary["induction_gate_aborted"] is True
    assert counting_exec.call_count == 0
    assert summary["transfer_by_reasoning_budget"] == {}
    assert summary["adaptation_v05_summary"] == {}
    sc = summary["setup_cost_summary"]
    assert sc["worlds_total"] == 2
    assert sc["worlds_with_zero_active"] == 2
    assert sc["induction_failure_rate"] == 1.0
    assert sc["setup_malformed_reasons"] == {"unclosed_thinking_tag": 2}
    assert summary["custody_checksums_verified"] is True

    setup_lines = (
        (tmp_path / "aborted_bundle" / "receipts" / "proposer-setup-receipts.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    )
    assert len(setup_lines) == 2
    assert all(json.loads(ln)["induction_status"] == "INDUCTION_FAILED" for ln in setup_lines)


def test_gi_v05_induction_failed_partial_world_exclusion() -> None:
    """When <=20% worlds fail induction, gate passes and excludes failed worlds from contrasts."""

    class _FailOneWorldProposer(MockLLMM5ProposerBackend):
        def __init__(self) -> None:
            super().__init__()
            self._calls = 0

        def propose(self, *, prompt: str, seed: int):  # type: ignore[override]
            self._calls += 1
            if self._calls == 1:
                bad = MockLLMM5ProposerBackend(inject_malformed=True)
                return bad.propose(prompt=prompt, seed=seed)
            return super().propose(prompt=prompt, seed=seed)

    summary = run_gi_v05_pilot_suite(
        seeds=(20270401, 20270402, 20270403),
        polarities=("normal", "inverted"),
        action_mode="neutral",
        reasoning_budgets=(0,),
        proposer_backend=_FailOneWorldProposer(),
        executor_backend=AdaptiveNeutralMockBackend(degrade_raw_history_g2=True),
        include_fragility_probe=False,
        include_adaptation=False,
        max_induction_failure_rate=0.20,
    )
    assert summary["status"] == "OK"
    assert summary["induction_gate_aborted"] is False
    sc = summary["setup_cost_summary"]
    assert sc["worlds_total"] == 6
    assert sc["worlds_with_zero_active"] == 1
    assert sc["induction_failure_rate"] == pytest.approx(1 / 6, abs=1e-5)
    assert len(sc["induction_failed_world_ids"]) == 1
    contrasts = summary["transfer_by_reasoning_budget"]["rb0"]["contrasts_g2"]
    assert contrasts["excluded_induction_failed_worlds"] == sc["induction_failed_world_ids"]
    assert contrasts["beats_placebo_g2"] is True

    # Verify clean denominator consistency (clean_tokens_per_decision vs all_cases)
    rb0 = summary["transfer_by_reasoning_budget"]["rb0"]
    a9 = rb0["arms"]["A9_LLM_INDUCED_M5"]
    rh = rb0["arms"]["RAW_HISTORY_LLM"]
    be = rb0["breakeven_tokens_c_over_s_vs_raw_history"]
    assert a9["clean_tokens_per_decision"] > a9["tokens_per_decision"]
    assert be["marginal_cost"] == a9["clean_tokens_per_decision"]
    assert be["baseline_marginal_cost"] == rh["clean_tokens_per_decision"]
    assert be["setup_cost_C"] == float(sc["setup_total_tokens"])
    assert be["setup_cost_includes_excluded_worlds"] is True


def test_breakeven_rejects_degenerate_collapsed_arms_and_counts_truncated_thinking() -> None:
    """Breakeven guard must refuse positive_savings when arms collapse with truncated thinking."""

    class _TruncatedThinkingExecutor:
        model_id = "collapsed-think-mock"

        def complete(
            self,
            *,
            prompt: str,
            allowed_actions: Sequence[str],
            seed: int,
        ) -> LLMCallResult:
            del allowed_actions, seed
            return LLMCallResult(
                action=None,
                raw_text="<think>ran out of tokens mid thought",
                model_id=self.model_id,
                input_tokens=max(1, len(prompt) // 4),
                output_tokens=160,
                latency_ms=5.0,
                malformed=True,
            )

    summary = run_gi_v05_pilot_suite(
        seeds=(20270401,),
        polarities=("normal",),
        action_mode="neutral",
        reasoning_budgets=(128,),
        executor_backend=_TruncatedThinkingExecutor(),
        include_fragility_probe=False,
        include_adaptation=False,
    )
    rb128 = summary["transfer_by_reasoning_budget"]["rb128"]
    assert rb128["truncated_thinking_count"] == 4 * 14
    assert rb128["arms"]["A9_LLM_INDUCED_M5"]["malformed_rate"] == 1.0
    assert rb128["arms"]["RAW_HISTORY_LLM"]["malformed_rate"] == 1.0
    be = rb128["breakeven_tokens_c_over_s_vs_raw_history"]
    assert be["status"] == "invalid_degenerate_arm"
    assert be["break_even_decisions"] is None
    assert "a9_malformed_rate_exceeded" in be["invalidation_reasons"]
    assert "raw_history_malformed_rate_exceeded" in be["invalidation_reasons"]
    assert "a9_g2_pair_rate_zero" in be["invalidation_reasons"]
    assert "a9_failed_to_beat_placebo_g2" in be["invalidation_reasons"]


def test_placebo_balance_audits_world_metadata_and_mismatch_category() -> None:
    """placebo_balance_audits carries world_id and distinguishes partial induction from bugs."""

    full_sum = run_gi_v05_pilot_suite(
        seeds=(20270401,),
        polarities=("normal", "inverted"),
        action_mode="neutral",
        reasoning_budgets=(0,),
        include_fragility_probe=False,
        include_adaptation=False,
    )
    assert full_sum["placebo_balance_all_passed"] is True
    for audit in full_sum["placebo_balance_audits"]:
        assert audit["balanced"] is True
        assert audit["mismatch_category"] == "none"
        assert audit["world_id"].startswith("w05-20270401-")
        assert audit["seed"] == 20270401
        assert audit["law_polarity"] in ("normal", "inverted")

    w = build_gi_v05_world(seed=20270401, law_polarity="normal", action_mode="neutral")
    plac = build_placebo_cross_domain_m5_cards(action_catalog=w.action_catalog, seed=w.seed)
    partial_true = [
        {
            "principle_id": f"p-part-{i}",
            "failure_pattern": pat,
            "applies_if": [pat],
            "excluded_if": [],
            "recommended_action": w.action_catalog[i],
            "observed_symptoms": ["Sample symptom"],
            "falsified_actions": [],
        }
        for i, pat in enumerate(
            (
                "concurrency_up=>throughput_up,wait_down",
                "ttl_expiry=>origin_miss_burst",
                "dependency_stall=>caller_backlog",
            )
        )
    ]
    partial_audit = audit_placebo_balance(
        true_cards=partial_true,
        placebo_cards=plac,
        action_catalog=w.action_catalog,
        world_id=w.world_id,
        seed=w.seed,
        law_polarity="normal",
    )
    assert partial_audit["balanced"] is False
    assert partial_audit["mismatch_category"] == "partial_induction_card_count"
    assert partial_audit["world_id"] == w.world_id

    broken_plac = plac[:2]
    broken_audit = audit_placebo_balance(
        true_cards=partial_true,
        placebo_cards=broken_plac,
        action_catalog=w.action_catalog,
    )
    assert broken_audit["balanced"] is False
    assert broken_audit["mismatch_category"] == "placebo_construction_error"


def test_seal_custody_removes_stale_receipts_on_reused_custody_dir(tmp_path: Path) -> None:
    """Reusing custody_dir for an aborted run must purge stale receipts from prior runs."""

    bundle_dir = tmp_path / "reused_bundle"
    full_summary = run_gi_v05_pilot_suite(
        seeds=(20270401,),
        polarities=("normal",),
        action_mode="neutral",
        reasoning_budgets=(0,),
        include_fragility_probe=True,
        include_adaptation=True,
        custody_dir=bundle_dir,
    )
    assert full_summary["status"] == "OK"
    rec_dir = bundle_dir / "receipts"
    stale_names = (
        "transfer-receipts.jsonl",
        "fragility-twin-receipts.jsonl",
        "adaptation-receipts.jsonl",
    )
    for name in stale_names:
        assert (rec_dir / name).exists()

    aborted_summary = run_gi_v05_pilot_suite(
        seeds=(20270401,),
        polarities=("normal",),
        action_mode="neutral",
        reasoning_budgets=(0,),
        proposer_backend=MockLLMM5ProposerBackend(inject_malformed=True),
        max_induction_failure_rate=0.20,
        custody_dir=bundle_dir,
    )
    assert aborted_summary["status"] == "INDUCTION_FAILED_ABORTED"
    for name in stale_names:
        assert not (rec_dir / name).exists()

    chk = verify_custody_checksum_manifest(bundle_dir)
    assert chk["verified"] is True
    manifest = json.loads((bundle_dir / "CUSTODY_SHA256SUMS.json").read_text(encoding="utf-8"))
    manifest_files = set(manifest["files"].keys())
    assert manifest_files == {
        "gi-v05-pilot-summary.json",
        "receipts/proposer-setup-receipts.jsonl",
    }


def test_placebo_id_blinding_and_executor_effective_payload_digest(tmp_path: Path) -> None:
    """Placebo cards never leak 'placebo' into prompts; transfer receipts seal payload digests."""

    w = build_gi_v05_world(seed=20270401, law_polarity="normal", action_mode="neutral")
    plac = build_placebo_cross_domain_m5_cards(action_catalog=w.action_catalog, seed=w.seed)
    assert all(str(c["principle_id"]).startswith("p-v05-") for c in plac)
    assert all(c["is_placebo_cross_domain"] is True for c in plac)
    rep = w.transfer_cases[0]
    plac_prompt = build_v05_transfer_prompt(
        arm_id="PLACEBO_CROSS_DOMAIN_M5",
        report=rep,
        source_ledger=w.source_ledger,
        m5_cards=plac,
    )
    assert "placebo" not in plac_prompt.lower()

    bundle_dir = tmp_path / "rb_digest_bundle"
    summary = run_gi_v05_pilot_suite(
        seeds=(20270401,),
        polarities=("normal",),
        action_mode="neutral",
        reasoning_budgets=(0, 128),
        include_fragility_probe=False,
        include_adaptation=False,
        custody_dir=bundle_dir,
    )
    assert summary["status"] == "OK"
    assert summary["blind_order_and_refs"] is True
    rows = [
        json.loads(line)
        for line in (bundle_dir / "receipts" / "transfer-receipts.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    rb0_rows = [r for r in rows if r["reasoning_budget_tokens"] == 0]
    rb128_rows = [r for r in rows if r["reasoning_budget_tokens"] == 128]
    assert len(rb0_rows) == len(rb128_rows) > 0
    for r0, r128 in zip(rb0_rows, rb128_rows, strict=True):
        assert r0["effective_payload_digest"]
        assert r128["effective_payload_digest"]
        assert r128["effective_payload_digest"] != r128["prompt_digest"]
        assert r128["effective_payload_digest"] != r0["effective_payload_digest"]


def test_deterministic_ceiling_arm_c_and_frozen_m5_books_fail_closed_swap(
    tmp_path: Path,
) -> None:
    """Arm C exports sealed frozen-m5-books.json; cross-book import validates fail-closed."""

    from resonance_world.experimental_runtime.gi_v05_llm_m5 import (
        DeterministicCeilingM5ProposerBackend,
    )

    arm_c_dir = tmp_path / "arm_c_bundle"
    arm_c_sum = run_gi_v05_pilot_suite(
        seeds=(20270401,),
        polarities=("normal", "inverted"),
        action_mode="neutral",
        reasoning_budgets=(0,),
        proposer_backend=DeterministicCeilingM5ProposerBackend(),
        include_fragility_probe=False,
        include_adaptation=False,
        custody_dir=arm_c_dir,
    )
    assert arm_c_sum["status"] == "OK"
    assert arm_c_sum["setup_cost_summary"]["setup_total_tokens"] == 0
    assert arm_c_sum["m5_book_source"] == "deterministic_ceiling"
    frozen_path = arm_c_dir / "frozen-m5-books.json"
    assert frozen_path.exists()
    assert json.loads(frozen_path.read_text(encoding="utf-8"))["m5_book_source"] == (
        "deterministic_ceiling"
    )
    assert verify_custody_checksum_manifest(arm_c_dir)["verified"] is True

    # Round-trip load into a separate run (zero proposer calls, inherited setup cost)
    swap_dir = tmp_path / "swap_bundle"
    swap_sum = run_gi_v05_pilot_suite(
        seeds=(20270401,),
        polarities=("normal", "inverted"),
        action_mode="neutral",
        reasoning_budgets=(0,),
        frozen_m5_books_path=frozen_path,
        include_fragility_probe=False,
        include_adaptation=False,
        custody_dir=swap_dir,
    )
    assert swap_sum["status"] == "OK"
    assert swap_sum["m5_book_source"] == "loaded_frozen_books"
    assert swap_sum["setup_cost_summary"]["setup_calls_total"] == 0
    assert swap_sum["setup_cost_inherited_from_book"] == 0
    assert swap_sum["loaded_books_sha256"] is not None
    assert swap_sum["transfer_by_reasoning_budget"]["rb0"]["contrasts_g2"]["beats_placebo_g2"]

    # Fail-closed tamper checks: must raise ValueError BEFORE any executor call
    base_doc = json.loads(frozen_path.read_text(encoding="utf-8"))
    for tamper_field, bad_val in (
        ("source_ledger_sha256", "0" * 64),
        ("canonical_to_public", {"scale_up": "act_delta"}),
        ("card_template_version", "gi-v05-card-template-v999"),
    ):
        tampered = json.loads(json.dumps(base_doc))
        tampered["books"]["20270401:normal"][tamper_field] = bad_val
        t_path = tmp_path / f"tampered_{tamper_field}.json"
        t_path.write_text(json.dumps(tampered), encoding="utf-8")
        with pytest.raises(ValueError, match=tamper_field):
            run_gi_v05_pilot_suite(
                seeds=(20270401,),
                polarities=("normal", "inverted"),
                action_mode="neutral",
                reasoning_budgets=(0,),
                frozen_m5_books_path=t_path,
                include_fragility_probe=False,
                include_adaptation=False,
            )

    # Codex P2 regression: unblinded frozen book must fail-closed under default blinded load,
    # and succeed only when blind_order_and_refs=False is explicitly requested.
    unblind_dir = tmp_path / "unblind_arm_c"
    unblind_sum = run_gi_v05_pilot_suite(
        seeds=(20270401,),
        polarities=("normal", "inverted"),
        action_mode="neutral",
        reasoning_budgets=(0,),
        proposer_backend=DeterministicCeilingM5ProposerBackend(),
        blind_order_and_refs=False,
        include_fragility_probe=False,
        include_adaptation=False,
        custody_dir=unblind_dir,
    )
    assert unblind_sum["blind_order_and_refs"] is False
    unblind_frozen = unblind_dir / "frozen-m5-books.json"

    with pytest.raises(ValueError, match="blind_order_and_refs"):
        run_gi_v05_pilot_suite(
            seeds=(20270401,),
            polarities=("normal", "inverted"),
            action_mode="neutral",
            reasoning_budgets=(0,),
            frozen_m5_books_path=unblind_frozen,
            include_fragility_probe=False,
            include_adaptation=False,
        )

    missing_blind_doc = json.loads(unblind_frozen.read_text(encoding="utf-8"))
    missing_blind_doc.pop("blind_order_and_refs", None)
    missing_blind_path = tmp_path / "missing_blind.json"
    missing_blind_path.write_text(json.dumps(missing_blind_doc), encoding="utf-8")
    with pytest.raises(ValueError, match="blind_order_and_refs"):
        run_gi_v05_pilot_suite(
            seeds=(20270401,),
            polarities=("normal", "inverted"),
            action_mode="neutral",
            reasoning_budgets=(0,),
            frozen_m5_books_path=missing_blind_path,
            include_fragility_probe=False,
            include_adaptation=False,
        )

    unblind_swap_dir = tmp_path / "unblind_swap"
    unblind_swap_sum = run_gi_v05_pilot_suite(
        seeds=(20270401,),
        polarities=("normal", "inverted"),
        action_mode="neutral",
        reasoning_budgets=(0,),
        blind_order_and_refs=False,
        frozen_m5_books_path=unblind_frozen,
        include_fragility_probe=False,
        include_adaptation=False,
        custody_dir=unblind_swap_dir,
    )
    assert unblind_swap_sum["status"] == "OK"
    assert unblind_swap_sum["blind_order_and_refs"] is False
    reexported = json.loads((unblind_swap_dir / "frozen-m5-books.json").read_text(encoding="utf-8"))
    assert reexported["blind_order_and_refs"] is False


def test_arm_c_template_parity_with_live_llm_cards_and_book_source_tag(tmp_path: Path) -> None:
    """Arm C default cards match live A/B excluded_if=[] template with 100% prompt_digest parity."""

    import hashlib

    from resonance_world.experimental_runtime.gi_v05_llm_m5 import (
        DeterministicCeilingM5ProposerBackend,
        LLMProposalCallResult,
        induce_and_validate_m5_with_llm,
    )

    arm_c_dir = tmp_path / "arm_c_all6"
    arm_c_sum = run_gi_v05_pilot_suite(
        seeds=(20270401, 20270402, 20270403),
        polarities=("normal", "inverted"),
        action_mode="neutral",
        reasoning_budgets=(0,),
        proposer_backend=DeterministicCeilingM5ProposerBackend(),
        include_fragility_probe=False,
        include_adaptation=False,
        custody_dir=arm_c_dir,
    )
    assert arm_c_sum["status"] == "OK"
    assert arm_c_sum["m5_book_source"] == "deterministic_ceiling"
    frozen_c = json.loads((arm_c_dir / "frozen-m5-books.json").read_text(encoding="utf-8"))
    assert frozen_c["m5_book_source"] == "deterministic_ceiling"

    total_cards = 0
    for wp_key, book_entry in frozen_c["books"].items():
        cards = book_entry["cards"]
        assert len(cards) == 4, f"Expected 4 cards for {wp_key}"
        total_cards += len(cards)
        for card in cards:
            assert card["excluded_if"] == []
    assert total_cards == 24

    # 100% A9 prompt_digest parity against a live-style LLM proposer emitting excluded_if=[]
    # in the same displayed pattern order
    class _LiveTemplateParityProposer(DeterministicCeilingM5ProposerBackend):
        def __init__(self) -> None:
            super().__init__(model_id="live-template-parity-mock", normalize_excluded_if=True)

        def propose(self, *, prompt: str, seed: int) -> LLMProposalCallResult:
            base = super().propose(prompt=prompt, seed=seed)
            return LLMProposalCallResult(
                raw_text=base.raw_text,
                model_id=self.model_id,
                input_tokens=150,
                output_tokens=120,
                latency_ms=10.0,
            )

    w = build_gi_v05_world(seed=20270401, law_polarity="normal", action_mode="neutral")
    book_c, rep_c = induce_and_validate_m5_with_llm(
        w.source_ledger,
        proposer_backend=DeterministicCeilingM5ProposerBackend(),
        seed=20270401,
        allowed_actions=w.action_catalog,
        action_to_canonical=w.public_to_canonical,
        world_scope_id=w.world_id,
        blind_order_and_refs=True,
    )
    book_live, rep_live = induce_and_validate_m5_with_llm(
        w.source_ledger,
        proposer_backend=_LiveTemplateParityProposer(),
        seed=20270401,
        allowed_actions=w.action_catalog,
        action_to_canonical=w.public_to_canonical,
        world_scope_id=w.world_id,
        blind_order_and_refs=True,
    )
    # Verify deterministic proposal ordering matches displayed_pattern_order
    assert [p.failure_pattern for p in book_c.principles] == rep_c["displayed_pattern_order"]
    cards_c = [
        {
            "principle_id": p.principle_id,
            "status": p.status,
            "failure_pattern": p.failure_pattern,
            "applies_if": list(p.applies_if),
            "excluded_if": list(p.excluded_if),
            "recommended_action": rep_c["principle_public_actions"][p.principle_id],
            "observed_symptoms": list(p.observed_symptoms),
            "falsified_actions": list(p.falsified_actions),
        }
        for p in book_c.principles
    ]
    cards_live = [
        {
            "principle_id": p.principle_id,
            "status": p.status,
            "failure_pattern": p.failure_pattern,
            "applies_if": list(p.applies_if),
            "excluded_if": list(p.excluded_if),
            "recommended_action": rep_live["principle_public_actions"][p.principle_id],
            "observed_symptoms": list(p.observed_symptoms),
            "falsified_actions": list(p.falsified_actions),
        }
        for p in book_live.principles
    ]
    for case in w.transfer_cases:
        p_c = build_v05_transfer_prompt(
            arm_id="A9_LLM_INDUCED_M5",
            report=case,
            source_ledger=w.source_ledger,
            m5_cards=cards_c,
        )
        p_live = build_v05_transfer_prompt(
            arm_id="A9_LLM_INDUCED_M5",
            report=case,
            source_ledger=w.source_ledger,
            m5_cards=cards_live,
        )
        assert (
            hashlib.sha256(p_c.encode("utf-8")).hexdigest()
            == hashlib.sha256(p_live.encode("utf-8")).hexdigest()
        )

    # Diagnostic mode normalize_excluded_if=False still injects _OPPOSITE_CUES
    book_diag, _ = induce_and_validate_m5_with_llm(
        w.source_ledger,
        proposer_backend=DeterministicCeilingM5ProposerBackend(normalize_excluded_if=False),
        seed=20270401,
        allowed_actions=w.action_catalog,
        action_to_canonical=w.public_to_canonical,
        world_scope_id=w.world_id,
        blind_order_and_refs=True,
    )
    assert any(len(p.excluded_if) > 0 for p in book_diag.principles)

    # MockLLMM5ProposerBackend keeps m5_book_source == "induced_this_run"
    mock_sum = run_gi_v05_pilot_suite(
        seeds=(20270401,),
        polarities=("normal",),
        action_mode="neutral",
        reasoning_budgets=(0,),
        proposer_backend=MockLLMM5ProposerBackend(),
        include_fragility_probe=False,
        include_adaptation=False,
    )
    assert mock_sum["m5_book_source"] == "induced_this_run"


def test_canonicalize_cards_guarantees_84_of_84_prompt_parity_across_permutations(
    tmp_path: Path,
) -> None:
    """Proposer output permutations yield 84/84 prompt_digest parity and keep original IDs."""

    from resonance_world.experimental_runtime.gi_v05_arena import (
        canonicalize_v05_cards_for_display,
    )
    from resonance_world.experimental_runtime.gi_v05_llm_m5 import (
        DeterministicCeilingM5ProposerBackend,
        LLMProposalCallResult,
    )

    class _ReversedOrderProposer(DeterministicCeilingM5ProposerBackend):
        def __init__(self) -> None:
            super().__init__(model_id="reversed-order-mock", normalize_excluded_if=True)

        def propose(self, *, prompt: str, seed: int) -> LLMProposalCallResult:
            base = super().propose(prompt=prompt, seed=seed)
            items = list(reversed(json.loads(base.raw_text)))
            return LLMProposalCallResult(
                raw_text=json.dumps(items),
                model_id=self.model_id,
                input_tokens=120,
                output_tokens=100,
                latency_ms=10.0,
            )

    dir_c = tmp_path / "run_c"
    dir_rev = tmp_path / "run_rev"
    run_gi_v05_pilot_suite(
        seeds=(20270401, 20270402, 20270403),
        polarities=("normal", "inverted"),
        action_mode="neutral",
        reasoning_budgets=(0,),
        proposer_backend=DeterministicCeilingM5ProposerBackend(),
        include_fragility_probe=False,
        include_adaptation=False,
        custody_dir=dir_c,
    )
    run_gi_v05_pilot_suite(
        seeds=(20270401, 20270402, 20270403),
        polarities=("normal", "inverted"),
        action_mode="neutral",
        reasoning_budgets=(0,),
        proposer_backend=_ReversedOrderProposer(),
        include_fragility_probe=False,
        include_adaptation=False,
        custody_dir=dir_rev,
    )

    rec_c_path = dir_c / "receipts/transfer-receipts.jsonl"
    rec_c = [
        json.loads(line)
        for line in rec_c_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    rec_rev_path = dir_rev / "receipts/transfer-receipts.jsonl"
    rec_rev = [
        json.loads(line)
        for line in rec_rev_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    for arm_id in ("A9_LLM_INDUCED_M5", "A9_NO_EXEMPLARS_LLM_M5"):
        map_c = {
            (r["world_id"], r["case_id"]): r["prompt_digest"]
            for r in rec_c
            if r["arm_id"] == arm_id
        }
        map_rev = {
            (r["world_id"], r["case_id"]): r["prompt_digest"]
            for r in rec_rev
            if r["arm_id"] == arm_id
        }
        assert len(map_c) == 84
        assert map_c == map_rev

    # Verify original_principle_id is preserved while display principle_id is canonicalized
    frozen_rev = json.loads((dir_rev / "frozen-m5-books.json").read_text(encoding="utf-8"))
    sample_cards = frozen_rev["books"]["20270401:normal"]["cards"]
    assert [c["principle_id"] for c in sample_cards] == [
        "p-v05-0000",
        "p-v05-0001",
        "p-v05-0002",
        "p-v05-0003",
    ]
    assert [c["original_principle_id"] for c in sample_cards] == [
        "p-v05-0003",
        "p-v05-0002",
        "p-v05-0001",
        "p-v05-0000",
    ]
    # Direct helper check across re-canonicalization preserves historical original_principle_id
    re_canon = canonicalize_v05_cards_for_display(list(reversed(sample_cards)))
    assert all(c["original_principle_id"] != "" for c in re_canon)


def test_frozen_books_cryptographic_anchor_rejects_card_and_cost_tampering(tmp_path: Path) -> None:
    """Tampering with recommended_action or setup_total_tokens fails closed via anchor SHA-256."""

    src_dir = tmp_path / "src_bundle"
    src_sum = run_gi_v05_pilot_suite(
        seeds=(20270401,),
        polarities=("normal", "inverted"),
        action_mode="neutral",
        reasoning_budgets=(0,),
        proposer_backend=MockLLMM5ProposerBackend(),
        include_fragility_probe=False,
        include_adaptation=False,
        custody_dir=src_dir,
    )
    frozen_path = src_dir / "frozen-m5-books.json"
    custody_manifest = json.loads((src_dir / "CUSTODY_SHA256SUMS.json").read_text(encoding="utf-8"))
    true_sha = custody_manifest["files"]["frozen-m5-books.json"]

    # Untampered load with explicit expected_books_sha256 succeeds and inherits latency
    ok_sum = run_gi_v05_pilot_suite(
        seeds=(20270401,),
        polarities=("normal", "inverted"),
        action_mode="neutral",
        reasoning_budgets=(0,),
        frozen_m5_books_path=frozen_path,
        expected_books_sha256=true_sha,
        include_fragility_probe=False,
        include_adaptation=False,
    )
    assert ok_sum["books_sha256_verified_against_anchor"] is True
    assert ok_sum["setup_cost_summary"]["books_sha256_verified_against_anchor"] is True
    assert ok_sum["setup_cost_summary"]["setup_latency_ms"] == pytest.approx(
        src_sum["setup_cost_summary"]["setup_latency_ms"], abs=1e-3
    )

    # 1. Wrong expected_books_sha256 fails closed immediately
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        run_gi_v05_pilot_suite(
            seeds=(20270401,),
            polarities=("normal", "inverted"),
            action_mode="neutral",
            reasoning_budgets=(0,),
            frozen_m5_books_path=frozen_path,
            expected_books_sha256="0" * 64,
            include_fragility_probe=False,
            include_adaptation=False,
        )

    # 2. Tampering recommended_action caught by sibling CUSTODY_SHA256SUMS.json
    tamper_dir_1 = tmp_path / "tamper_action"
    tamper_dir_1.mkdir()
    (tamper_dir_1 / "CUSTODY_SHA256SUMS.json").write_text(
        (src_dir / "CUSTODY_SHA256SUMS.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    doc_1 = json.loads(frozen_path.read_text(encoding="utf-8"))
    orig_act = doc_1["books"]["20270401:normal"]["cards"][0]["recommended_action"]
    doc_1["books"]["20270401:normal"]["cards"][0]["recommended_action"] = (
        "act_delta" if orig_act != "act_delta" else "act_alpha"
    )
    t_path_1 = tamper_dir_1 / "frozen-m5-books.json"
    t_path_1.write_text(json.dumps(doc_1, indent=2, sort_keys=True), encoding="utf-8")
    with pytest.raises(ValueError, match="tamper detected"):
        run_gi_v05_pilot_suite(
            seeds=(20270401,),
            polarities=("normal", "inverted"),
            action_mode="neutral",
            reasoning_budgets=(0,),
            frozen_m5_books_path=t_path_1,
            include_fragility_probe=False,
            include_adaptation=False,
        )

    # 3. Tampering setup_total_tokens caught by sibling CUSTODY_SHA256SUMS.json
    tamper_dir_2 = tmp_path / "tamper_tokens"
    tamper_dir_2.mkdir()
    (tamper_dir_2 / "CUSTODY_SHA256SUMS.json").write_text(
        (src_dir / "CUSTODY_SHA256SUMS.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    doc_2 = json.loads(frozen_path.read_text(encoding="utf-8"))
    doc_2["books"]["20270401:normal"]["setup_total_tokens"] = 0
    t_path_2 = tamper_dir_2 / "frozen-m5-books.json"
    t_path_2.write_text(json.dumps(doc_2, indent=2, sort_keys=True), encoding="utf-8")
    with pytest.raises(ValueError, match="tamper detected"):
        run_gi_v05_pilot_suite(
            seeds=(20270401,),
            polarities=("normal", "inverted"),
            action_mode="neutral",
            reasoning_budgets=(0,),
            frozen_m5_books_path=t_path_2,
            include_fragility_probe=False,
            include_adaptation=False,
        )

    # 4. Codex P2 regression: incomplete sibling CUSTODY_SHA256SUMS.json fails closed
    for idx, bad_manifest in enumerate(
        (
            {},
            {"files": {"other-file.json": "a" * 64}},
            {"files": {"frozen-m5-books.json": ""}},
        )
    ):
        inc_dir = tmp_path / f"incomplete_manifest_{idx}"
        inc_dir.mkdir()
        (inc_dir / "CUSTODY_SHA256SUMS.json").write_text(
            json.dumps(bad_manifest), encoding="utf-8"
        )
        inc_book = inc_dir / "frozen-m5-books.json"
        inc_book.write_text(frozen_path.read_text(encoding="utf-8"), encoding="utf-8")
        with pytest.raises(ValueError, match="Sibling custody manifest"):
            run_gi_v05_pilot_suite(
                seeds=(20270401,),
                polarities=("normal", "inverted"),
                action_mode="neutral",
                reasoning_budgets=(0,),
                frozen_m5_books_path=inc_book,
                include_fragility_probe=False,
                include_adaptation=False,
            )


def test_latency_breakeven_and_g2_by_axis_summary() -> None:
    """Transfer summary reports latency break-even and explicit 4-axis G2 breakdown."""

    summary = run_gi_v05_pilot_suite(
        seeds=(20270401,),
        polarities=("normal", "inverted"),
        action_mode="neutral",
        reasoning_budgets=(0,),
        proposer_backend=MockLLMM5ProposerBackend(),
        executor_backend=AdaptiveNeutralMockBackend(degrade_raw_history_g2=True),
        include_fragility_probe=False,
        include_adaptation=False,
    )
    rb0 = summary["transfer_by_reasoning_budget"]["rb0"]
    for arm_id in ("A9_LLM_INDUCED_M5", "RAW_HISTORY_LLM"):
        arm = rb0["arms"][arm_id]
        assert "latency_ms_per_decision" in arm
        assert "clean_latency_ms_per_decision" in arm
        axes = arm["all_cases"]["g2_by_axis"]
        assert set(axes.keys()) >= {"pair_cache_g2", "pair_inv_g2", "pair_law_g2", "pair_para_g2"}
        for axis_key in ("pair_cache_g2", "pair_inv_g2", "pair_law_g2", "pair_para_g2"):
            assert axes[axis_key]["total"] == 2
            assert 0.0 <= axes[axis_key]["rate"] <= 1.0
        assert rb0["g2_by_axis"][arm_id] == axes

    be_lat = rb0["breakeven_latency_ms_c_over_s_vs_raw_history"]
    assert "setup_latency_ms" in be_lat
    assert "marginal_latency_savings_ms" in be_lat
    assert "break_even_decisions_latency" in be_lat
    assert be_lat["setup_latency_ms"] == pytest.approx(
        summary["setup_cost_summary"]["setup_latency_ms"], abs=1e-3
    )
    assert be_lat["status"] in {"positive_savings", "no_marginal_savings"}


def test_verify_transfer_determinism_fail_closed_and_same_payload_diffs() -> None:
    """verify_transfer_determinism rejects 0 decisions/mismatches and tracks same-payload diffs."""

    from resonance_world.experimental_runtime.gi_v05_arena import verify_transfer_determinism

    # 1. Zero decisions raises ValueError
    with pytest.raises(ValueError, match="Zero transfer decisions"):
        verify_transfer_determinism([], [], arm_id="RAW_HISTORY_LLM", reasoning_budget_tokens=0)

    row_a1 = {
        "arm_id": "RAW_HISTORY_LLM",
        "reasoning_budget_tokens": 0,
        "world_id": "w1",
        "case_id": "c1",
        "action": "act_alpha",
        "model_credited_succeeded": True,
        "effective_payload_digest": "dig-1",
        "prompt_digest": "p-1",
    }
    row_a2 = {
        "arm_id": "RAW_HISTORY_LLM",
        "reasoning_budget_tokens": 0,
        "world_id": "w1",
        "case_id": "c2",
        "action": "act_beta",
        "model_credited_succeeded": False,
        "effective_payload_digest": "dig-2",
        "prompt_digest": "p-2",
    }

    # 2. Mismatched (world_id, case_id) sets raise ValueError
    with pytest.raises(ValueError, match="Mismatched"):
        verify_transfer_determinism([row_a1, row_a2], [row_a1], arm_id="RAW_HISTORY_LLM")

    # 3. Exact match
    exact = verify_transfer_determinism(
        [row_a1, row_a2], [row_a1, row_a2], arm_id="RAW_HISTORY_LLM"
    )
    assert exact["exact_match"] is True
    assert exact["n_decisions"] == 2
    assert exact["action_matches"] == 2
    assert exact["action_diffs"] == 0
    assert exact["same_payload_action_diffs"] == 0

    # 4. One same-payload action diff + one different-payload action diff
    row_b1 = dict(row_a1, action="act_gamma", model_credited_succeeded=False)  # same payload!
    row_b2 = dict(row_a2, action="act_delta", effective_payload_digest="dig-2-other")
    diff_res = verify_transfer_determinism(
        [row_a1, row_a2], [row_b1, row_b2], arm_id="RAW_HISTORY_LLM"
    )
    assert diff_res["exact_match"] is False
    assert diff_res["n_decisions"] == 2
    assert diff_res["action_matches"] == 0
    assert diff_res["action_diffs"] == 2
    assert diff_res["same_payload_action_diffs"] == 1
    assert len(diff_res["diff_cases"]) == 2

    # 5. Codex P2 regression: receipts missing or with empty/non-string 'action' fail closed
    no_action_row = {
        "arm_id": "RAW_HISTORY_LLM",
        "reasoning_budget_tokens": 0,
        "world_id": "w1",
        "case_id": "c1",
    }
    with pytest.raises(ValueError, match="missing usable 'action'"):
        verify_transfer_determinism([no_action_row], [no_action_row], arm_id="RAW_HISTORY_LLM")

    empty_action_row = dict(no_action_row, action="   ")
    with pytest.raises(ValueError, match="missing usable 'action'"):
        verify_transfer_determinism([row_a1], [empty_action_row], arm_id="RAW_HISTORY_LLM")


def test_legacy_frozen_book_without_setup_latency_suppresses_latency_breakeven(
    tmp_path: Path,
) -> None:
    """Codex P2 regression: legacy frozen books without setup_latency_ms do not fabricate 0ms."""

    src_dir = tmp_path / "src_for_legacy"
    run_gi_v05_pilot_suite(
        seeds=(20270401,),
        polarities=("normal", "inverted"),
        action_mode="neutral",
        reasoning_budgets=(0,),
        proposer_backend=MockLLMM5ProposerBackend(),
        include_fragility_probe=False,
        include_adaptation=False,
        custody_dir=src_dir,
    )
    legacy_doc = json.loads((src_dir / "frozen-m5-books.json").read_text(encoding="utf-8"))
    for entry in legacy_doc["books"].values():
        entry.pop("setup_latency_ms", None)
    legacy_path = tmp_path / "legacy-frozen-m5-books.json"
    legacy_path.write_text(json.dumps(legacy_doc, indent=2, sort_keys=True), encoding="utf-8")

    out_dir = tmp_path / "legacy_swap_out"
    swap_sum = run_gi_v05_pilot_suite(
        seeds=(20270401,),
        polarities=("normal", "inverted"),
        action_mode="neutral",
        reasoning_budgets=(0,),
        frozen_m5_books_path=legacy_path,
        executor_backend=AdaptiveNeutralMockBackend(degrade_raw_history_g2=True),
        include_fragility_probe=False,
        include_adaptation=False,
        custody_dir=out_dir,
    )
    assert swap_sum["status"] == "OK"
    assert swap_sum["setup_cost_summary"]["setup_latency_ms"] is None
    be_lat = swap_sum["transfer_by_reasoning_budget"]["rb0"][
        "breakeven_latency_ms_c_over_s_vs_raw_history"
    ]
    assert be_lat["status"] == "unavailable_missing_setup_latency"
    assert be_lat["setup_latency_ms"] is None
    assert be_lat["break_even_decisions"] is None
    assert be_lat["break_even_decisions_latency"] is None
    assert "missing_inherited_setup_latency_ms" in be_lat["invalidation_reasons"]

    reexported = json.loads((out_dir / "frozen-m5-books.json").read_text(encoding="utf-8"))
    assert all(entry["setup_latency_ms"] is None for entry in reexported["books"].values())
