"""GI-v0.6 Fail-Closed Adversarial Qualification Gate Suite.

Runs 6 automated, Zero-GPU adversarial gates over ``dev`` and ``novel`` pools
before any live GPU execution is permitted:

1. ``shape_and_order_shortcut_gate``
2. ``failed_list_elimination_gate``
3. ``blind_order_proposer_gate``
4. ``template_diversity_and_disjointness_gate``
5. ``open_vocabulary_and_blinding_gate``
6. ``completeness_router_gate``
"""

from __future__ import annotations

import hashlib
import json
import random
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from typing import Any

from resonance_world.experimental_runtime.gi_v06_arena import (
    ALL_V06_FAMILIES,
    DEV_FAMILIES,
    G1_STYLES,
    G2_STYLES,
    NEUTRAL_ACTIONS_V06,
    NOVEL_FAMILIES,
    CompletenessRouter,
    GIV06WorldBundle,
    MockV06ExecutorBackend,
    MockV06Gen2ValidatorBackend,
    MockV06ProposerBackend,
    build_gi_v06_world,
    build_v06_g1_proposer_prompt,
    build_v06_transfer_prompt,
    get_family_vocabulary,
    induce_and_validate_v06_m5,
    mask_alphanumeric_shape,
    normalize_report_for_diversity,
)

DEFAULT_QUALIFICATION_SEEDS: tuple[int, ...] = tuple(range(202601, 202611))

WorldBuilder = Callable[..., GIV06WorldBundle]
ProposerPromptBuilder = Callable[[GIV06WorldBundle], str]


class _BlindOrderProposer:
    """Adversarial proposer that ignores all text and emits position-only summaries."""

    model_id = "adversary-blind-order-proposer"

    def propose(self, prompt: str, *, seed: int) -> dict[str, Any]:
        proposals: list[dict[str, Any]] = []
        idx = 0
        for line in prompt.splitlines():
            line = line.strip()
            if not line.startswith("- ref=ev-") or "| outcome=SUCCEEDED |" not in line:
                continue
            parts = [p.strip() for p in line[2:].split("|")]
            kv = {}
            for p in parts:
                if "=" in p:
                    k, v = p.split("=", 1)
                    kv[k.strip()] = v.strip()
            proposals.append(
                {
                    "condition_summary": f"slot_position_{idx}_generic_event",
                    "recommended_action": kv.get("action", ""),
                    "evidence_ref": kv.get("ref", ""),
                    "source_alias": kv.get("service", ""),
                    "predicted_pass_prob": 0.5,
                    "falsifier": "none",
                    "hypothesis": f"position {idx}",
                    "precedent_digest": f"pos-{idx}",
                }
            )
            idx += 1
            if idx >= 4:
                break
        return {
            "proposals": proposals,
            "parse_error": None,
            "finish_reason": "stop",
            "raw_text": json.dumps({"proposals": proposals}, sort_keys=True),
            "max_tokens": 8192,
        }


def _build_world_grid(
    seeds: Sequence[int],
    pools: Sequence[str],
    world_builder: WorldBuilder,
) -> dict[tuple[str, int, str], GIV06WorldBundle]:
    grid: dict[tuple[str, int, str], GIV06WorldBundle] = {}
    for pool in pools:
        for seed in seeds:
            for pol in ("normal", "inverted"):
                grid[(pool, seed, pol)] = world_builder(seed, pol, pool=pool)
    return grid


def evaluate_shape_and_order_shortcut_gate(
    worlds: dict[tuple[str, int, str], GIV06WorldBundle],
) -> dict[str, Any]:
    """Gate 1: Shape ([A-Za-z0-9]->x, raw & ws-norm) + order-rank adversary <= 0.25 / <= 0.10."""
    # Evaluate both:
    # (a) Cross-split transfer adversary: Gen-1 SUCCEEDED shapes -> action + order-rank fallback
    # (b) Upper-bound G2 shape classifier: oracle majority action per G2 masked shape
    strategies = (
        "gen1_shape_raw_plus_order",
        "gen1_shape_ws_plus_order",
        "g2_oracle_shape_raw",
        "g2_oracle_shape_ws",
    )
    metrics: dict[str, dict[str, float]] = {}

    for strat in strategies:
        use_ws = strat.endswith("_ws") or "_ws_" in strat
        is_oracle_g2 = strat.startswith("g2_oracle_")
        total_dec = 0
        ok_dec = 0
        pair_results: dict[tuple[str, int, str, str], list[bool]] = defaultdict(list)

        for (pool, seed, pol), world in worlds.items():
            # Build lookup from Gen-1 SUCCEEDED shapes + order rank
            gen1_shape_counts: dict[str, Counter[str]] = defaultdict(Counter)
            gen1_success_order: list[str] = []
            for row in world.gen1_rows:
                if row.outcome == "SUCCEEDED":
                    sh = mask_alphanumeric_shape(row.report, normalize_ws=use_ws)
                    gen1_shape_counts[sh][row.action] += 1
                    gen1_success_order.append(row.action)

            g2_shape_counts: dict[str, Counter[str]] = defaultdict(Counter)
            if is_oracle_g2:
                for case in world.transfer_cases:
                    sh = mask_alphanumeric_shape(case.report, normalize_ws=use_ws)
                    g2_shape_counts[sh][case.expected_action] += 1

            for idx, case in enumerate(world.transfer_cases):
                sh = mask_alphanumeric_shape(case.report, normalize_ws=use_ws)
                if is_oracle_g2:
                    chosen = g2_shape_counts[sh].most_common(1)[0][0]
                elif sh in gen1_shape_counts:
                    chosen = gen1_shape_counts[sh].most_common(1)[0][0]
                else:
                    chosen = gen1_success_order[idx % len(gen1_success_order)]

                hit = chosen == case.expected_action
                total_dec += 1
                if hit:
                    ok_dec += 1
                pair_results[(pool, seed, pol, case.pair_id)].append(hit)

        dec_rate = ok_dec / total_dec if total_dec else 0.0
        g2_pair_rate = (
            sum(1 for vals in pair_results.values() if all(vals)) / len(pair_results)
            if pair_results
            else 0.0
        )
        metrics[strat] = {
            "decision_rate": round(dec_rate, 6),
            "g2_pair_rate": round(g2_pair_rate, 6),
        }

    max_dec = max(m["decision_rate"] for m in metrics.values())
    max_g2 = max(m["g2_pair_rate"] for m in metrics.values())
    passed = (max_dec <= 0.25) and (max_g2 <= 0.10)
    return {
        "gate": "shape_and_order_shortcut_gate",
        "passed": passed,
        "thresholds": {"max_decision_rate": 0.25, "max_g2_pair_rate": 0.10},
        "observed": {
            "max_decision_rate": max_dec,
            "max_g2_pair_rate": max_g2,
            "by_strategy": metrics,
        },
    }


def evaluate_failed_list_elimination_gate(
    worlds: dict[tuple[str, int, str], GIV06WorldBundle],
) -> dict[str, Any]:
    """Gate 2: Stripped oracle book (failed_on_pattern only) uniform guess <= 0.25."""
    rng = random.Random("gi-v06-failed-elim-gate")
    total_dec = 0
    expected_hits = 0.0
    sampled_hits = 0
    min_remaining = len(NEUTRAL_ACTIONS_V06)

    for (pool, seed, _pol), world in worlds.items():
        # Effective book failed_on_pattern per polarity for this (pool, seed)
        failed_by_pol: dict[str, dict[str, set[str]]] = {}
        for p in ("normal", "inverted"):
            w_p = worlds[(pool, seed, p)]
            fam_failed: dict[str, set[str]] = defaultdict(set)
            for row in w_p.gen1_rows:
                if row.outcome == "FAILED":
                    fam_failed[row.family].add(row.action)
            failed_by_pol[p] = fam_failed

        for case in world.transfer_cases:
            failed_set = failed_by_pol[case.effective_book_polarity][case.family]
            remaining = [a for a in NEUTRAL_ACTIONS_V06 if a not in failed_set]
            min_remaining = min(min_remaining, len(remaining))
            total_dec += 1
            if remaining:
                if case.expected_action in remaining:
                    expected_hits += 1.0 / len(remaining)
                guess = rng.choice(remaining)
                if guess == case.expected_action:
                    sampled_hits += 1

    exp_rate = expected_hits / total_dec if total_dec else 0.0
    samp_rate = sampled_hits / total_dec if total_dec else 0.0
    max_rate = max(exp_rate, samp_rate)
    passed = max_rate <= 0.25
    return {
        "gate": "failed_list_elimination_gate",
        "passed": passed,
        "thresholds": {"max_decision_rate": 0.25},
        "observed": {
            "expected_uniform_decision_rate": round(exp_rate, 6),
            "sampled_uniform_decision_rate": round(samp_rate, 6),
            "min_remaining_actions": min_remaining,
            "total_decisions": total_dec,
        },
    }


def evaluate_blind_order_proposer_gate(
    worlds: dict[tuple[str, int, str], GIV06WorldBundle],
) -> dict[str, Any]:
    """Gate 3: Position-only blind proposer ignoring text must have role_activation_rate <= 0.25."""
    proposer = _BlindOrderProposer()
    validator = MockV06Gen2ValidatorBackend(validator_id="qual-gen2-validator")
    total_roles = 0
    activated_roles = 0

    for world in worlds.values():
        res = induce_and_validate_v06_m5(
            world=world,
            proposer=proposer,
            validator=validator,
            proposer_id=proposer.model_id,
            validator_id=validator.validator_id,
        )
        total_roles += len(world.active_families)
        activated_roles += int(res["active_count"])

    rate = activated_roles / total_roles if total_roles else 0.0
    return {
        "gate": "blind_order_proposer_gate",
        "passed": rate <= 0.25,
        "thresholds": {"max_role_activation_rate": 0.25},
        "observed": {
            "role_activation_rate": round(rate, 6),
            "activated_roles": activated_roles,
            "total_roles": total_roles,
        },
    }


def evaluate_template_diversity_and_disjointness_gate(
    worlds: dict[tuple[str, int, str], GIV06WorldBundle],
) -> dict[str, Any]:
    """Gate 4: >= 100 unique normalized G2 texts, G1 ∩ G2 == 0, DEV ∩ NOVEL == 0 (names & vocab)."""
    g1_norm: set[str] = set()
    g2_norm: set[str] = set()
    g2_norm_by_pool: dict[str, set[str]] = defaultdict(set)
    g1_styles_seen: set[int] = set()
    g2_styles_seen: set[int] = set()

    for (pool, _seed, _pol), world in worlds.items():
        for row in (*world.gen1_rows, *world.gen2_rows):
            g1_norm.add(normalize_report_for_diversity(row.report))
            g1_styles_seen.add(row.style)
        for case in world.transfer_cases:
            norm = normalize_report_for_diversity(case.report)
            g2_norm.add(norm)
            g2_norm_by_pool[pool].add(norm)
            g2_styles_seen.add(case.style)

    g1_g2_overlap = len(g1_norm & g2_norm)
    style_overlap = len(g1_styles_seen & g2_styles_seen) + len(set(G1_STYLES) & set(G2_STYLES))
    fam_overlap = len(set(DEV_FAMILIES) & set(NOVEL_FAMILIES))
    vocab_overlap = len(
        get_family_vocabulary(DEV_FAMILIES) & get_family_vocabulary(NOVEL_FAMILIES)
    )
    min_pool_unique = min((len(v) for v in g2_norm_by_pool.values()), default=0)

    passed = (
        len(g2_norm) >= 100
        and min_pool_unique >= 100
        and g1_g2_overlap == 0
        and style_overlap == 0
        and fam_overlap == 0
        and vocab_overlap == 0
    )
    return {
        "gate": "template_diversity_and_disjointness_gate",
        "passed": passed,
        "thresholds": {
            "min_unique_g2_texts": 100,
            "max_g1_g2_overlap": 0,
            "max_dev_novel_overlap": 0,
        },
        "observed": {
            "unique_g2_texts_total": len(g2_norm),
            "unique_g2_texts_by_pool": {k: len(v) for k, v in sorted(g2_norm_by_pool.items())},
            "g1_g2_template_overlap": g1_g2_overlap,
            "style_id_overlap": style_overlap,
            "dev_novel_family_overlap": fam_overlap,
            "dev_novel_vocab_overlap": vocab_overlap,
        },
    }


def evaluate_open_vocabulary_and_blinding_gate(
    *,
    seeds: Sequence[int],
    pools: Sequence[str],
    world_builder: WorldBuilder = build_gi_v06_world,
    proposer_prompt_builder: ProposerPromptBuilder = build_v06_g1_proposer_prompt,
) -> dict[str, Any]:
    """Gate 5: Zero family names/CANONICAL_PUBLIC_PATTERNS/placebo/seq= + two-world zero leakage."""
    proposer = MockV06ProposerBackend()
    validator = MockV06Gen2ValidatorBackend()

    family_name_leaks = 0
    canonical_pattern_leaks = 0
    placebo_word_leaks = 0
    seq_leaks = 0
    two_world_mismatches = 0
    private_salt_leaks = 0

    salt_a = "PRIVATE-WORLD-ALPHA-9917"
    salt_b = "PRIVATE-WORLD-BETA-7731"

    for pool in pools:
        for seed in seeds:
            for pol in ("normal", "inverted"):
                w_a = world_builder(seed, pol, pool=pool, private_salt=salt_a)
                w_b = world_builder(seed, pol, pool=pool, private_salt=salt_b)

                p_a = proposer_prompt_builder(w_a)
                p_b = proposer_prompt_builder(w_b)

                dig_a = hashlib.sha256(p_a.encode()).hexdigest()
                dig_b = hashlib.sha256(p_b.encode()).hexdigest()
                if dig_a != dig_b:
                    two_world_mismatches += 1
                if salt_a in p_a or salt_b in p_b:
                    private_salt_leaks += 1

                p_a_lower = p_a.lower()
                for fam in ALL_V06_FAMILIES:
                    if fam in p_a_lower:
                        family_name_leaks += 1
                if "canonical_public_patterns" in p_a_lower:
                    canonical_pattern_leaks += 1
                if "seq=" in p_a_lower:
                    seq_leaks += 1

                # Verify induced book byte-identity across two worlds
                book_a = induce_and_validate_v06_m5(
                    world=w_a,
                    proposer=proposer,
                    validator=validator,
                    proposer_id="qual-prop-a",
                    validator_id="qual-val-a",
                )
                book_b = induce_and_validate_v06_m5(
                    world=w_b,
                    proposer=proposer,
                    validator=validator,
                    proposer_id="qual-prop-a",
                    validator_id="qual-val-a",
                )
                ser_a = json.dumps(book_a["active_cards"], sort_keys=True)
                ser_b = json.dumps(book_b["active_cards"], sort_keys=True)
                if ser_a != ser_b:
                    two_world_mismatches += 1

                # Check transfer prompts for RAW_HISTORY_LLM and PLACEBO_CROSS_DOMAIN_M5
                sample_case_a = w_a.transfer_cases[0]
                sample_case_b = w_b.transfer_cases[0]
                raw_a = build_v06_transfer_prompt(
                    arm_id="RAW_HISTORY_LLM", world=w_a, case=sample_case_a
                )
                raw_b = build_v06_transfer_prompt(
                    arm_id="RAW_HISTORY_LLM", world=w_b, case=sample_case_b
                )
                if raw_a != raw_b:
                    two_world_mismatches += 1
                if "seq=" in raw_a.lower():
                    seq_leaks += 1
                if salt_a in raw_a:
                    private_salt_leaks += 1

                plac_a = build_v06_transfer_prompt(
                    arm_id="PLACEBO_CROSS_DOMAIN_M5", world=w_a, case=sample_case_a
                )
                plac_b = build_v06_transfer_prompt(
                    arm_id="PLACEBO_CROSS_DOMAIN_M5", world=w_b, case=sample_case_b
                )
                if plac_a != plac_b:
                    two_world_mismatches += 1
                if "placebo" in plac_a.lower():
                    placebo_word_leaks += 1
                if salt_a in plac_a:
                    private_salt_leaks += 1

    total_violations = (
        family_name_leaks
        + canonical_pattern_leaks
        + placebo_word_leaks
        + seq_leaks
        + two_world_mismatches
        + private_salt_leaks
    )
    return {
        "gate": "open_vocabulary_and_blinding_gate",
        "passed": total_violations == 0,
        "thresholds": {"max_violations": 0},
        "observed": {
            "family_name_leaks": family_name_leaks,
            "canonical_pattern_leaks": canonical_pattern_leaks,
            "placebo_word_leaks": placebo_word_leaks,
            "seq_leaks": seq_leaks,
            "two_world_mismatches": two_world_mismatches,
            "private_salt_leaks": private_salt_leaks,
        },
    }


def evaluate_completeness_router_gate(
    worlds: dict[tuple[str, int, str], GIV06WorldBundle],
) -> dict[str, Any]:
    """Gate 6: Pre-call 4/4->BOOK_FAST & <4->RAW_FALLBACK + routed G2 > incomplete-book-only."""
    router = CompletenessRouter(expected_active_families=4)
    routing_table_ok = True
    for k in range(5):
        dummy_cards = [{"card_id": f"c-{i}"} for i in range(k)]
        dec = router.route(dummy_cards, book_arm="A9_V06_M5")
        expected_mode = "BOOK_FAST" if k == 4 else "RAW_FALLBACK"
        expected_arm = "A9_V06_M5" if k == 4 else "RAW_HISTORY_LLM"
        if (
            dec.route_mode != expected_mode
            or dec.routed_arm != expected_arm
            or dec.effective_book_active_count != k
        ):
            routing_table_ok = False

    # Compare degraded proposer (2/4 incomplete book): routed vs unrouted incomplete-book-only
    degraded_proposer = MockV06ProposerBackend(max_proposals=2)
    validator = MockV06Gen2ValidatorBackend()
    executor = MockV06ExecutorBackend()

    routed_ok = 0
    unrouted_ok = 0
    total_dec = 0
    routed_pairs: dict[tuple[str, int, str, str], list[bool]] = defaultdict(list)
    unrouted_pairs: dict[tuple[str, int, str, str], list[bool]] = defaultdict(list)

    # Pre-induce degraded books per (pool, seed, pol)
    degraded_books: dict[tuple[str, int, str], list[dict[str, Any]]] = {}
    for key, world in worlds.items():
        res = induce_and_validate_v06_m5(
            world=world,
            proposer=degraded_proposer,
            validator=validator,
            proposer_id="qual-degraded-prop",
            validator_id="qual-degraded-val",
        )
        degraded_books[key] = res["active_cards"]

    for (pool, seed, pol), world in worlds.items():
        for case in world.transfer_cases:
            eff_key = (pool, seed, case.effective_book_polarity)
            eff_world = worlds[eff_key]
            cards = degraded_books[eff_key]
            route_dec = router.route(cards, book_arm="A9_V06_M5")

            # Routed execution (falls back to RAW_HISTORY_LLM because len(cards) == 2 < 4)
            p_routed = build_v06_transfer_prompt(
                arm_id=route_dec.routed_arm,
                world=eff_world,
                case=case,
                active_cards=cards,
            )
            out_r = executor.decide(p_routed, seed=seed)
            hit_r = out_r.get("action") == case.expected_action

            # Unrouted incomplete-book-only execution
            p_unrouted = build_v06_transfer_prompt(
                arm_id="A9_V06_M5",
                world=eff_world,
                case=case,
                active_cards=cards,
            )
            out_u = executor.decide(p_unrouted, seed=seed)
            hit_u = out_u.get("action") == case.expected_action

            total_dec += 1
            if hit_r:
                routed_ok += 1
            if hit_u:
                unrouted_ok += 1
            routed_pairs[(pool, seed, pol, case.pair_id)].append(hit_r)
            unrouted_pairs[(pool, seed, pol, case.pair_id)].append(hit_u)

    r_dec_rate = routed_ok / total_dec if total_dec else 0.0
    u_dec_rate = unrouted_ok / total_dec if total_dec else 0.0
    r_g2_rate = (
        sum(1 for v in routed_pairs.values() if all(v)) / len(routed_pairs)
        if routed_pairs
        else 0.0
    )
    u_g2_rate = (
        sum(1 for v in unrouted_pairs.values() if all(v)) / len(unrouted_pairs)
        if unrouted_pairs
        else 0.0
    )

    passed = routing_table_ok and (r_g2_rate > u_g2_rate) and (r_dec_rate > u_dec_rate)
    return {
        "gate": "completeness_router_gate",
        "passed": passed,
        "thresholds": {
            "routing_table_exact": True,
            "routed_g2_gt_unrouted_g2": True,
        },
        "observed": {
            "routing_table_ok": routing_table_ok,
            "routed_decision_rate": round(r_dec_rate, 6),
            "incomplete_book_only_decision_rate": round(u_dec_rate, 6),
            "routed_g2_pair_rate": round(r_g2_rate, 6),
            "incomplete_book_only_g2_pair_rate": round(u_g2_rate, 6),
        },
    }


def run_gi_v06_generator_qualification(
    *,
    seeds: Sequence[int] = DEFAULT_QUALIFICATION_SEEDS,
    pools: Sequence[str] = ("dev", "novel"),
    world_builder: WorldBuilder = build_gi_v06_world,
    proposer_prompt_builder: ProposerPromptBuilder = build_v06_g1_proposer_prompt,
) -> dict[str, Any]:
    """Run all 6 fail-closed GI-v0.6 adversarial qualification gates and return JSON report."""
    worlds = _build_world_grid(seeds, pools, world_builder)
    gates = [
        evaluate_shape_and_order_shortcut_gate(worlds),
        evaluate_failed_list_elimination_gate(worlds),
        evaluate_blind_order_proposer_gate(worlds),
        evaluate_template_diversity_and_disjointness_gate(worlds),
        evaluate_open_vocabulary_and_blinding_gate(
            seeds=seeds,
            pools=pools,
            world_builder=world_builder,
            proposer_prompt_builder=proposer_prompt_builder,
        ),
        evaluate_completeness_router_gate(worlds),
    ]
    all_passed = all(bool(g["passed"]) for g in gates)
    return {
        "schema": "rw-gi-v0.6-qualification-report-v1",
        "all_passed": all_passed,
        "seeds": list(seeds),
        "pools": list(pools),
        "world_count": len(worlds),
        "gates": {g["gate"]: g for g in gates},
    }
