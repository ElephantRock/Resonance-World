"""Offline zero-GPU tests for GI-v0.4.2 frozen transfer pilot & pre-call prompt audit."""

from __future__ import annotations

import json
from pathlib import Path

from resonance_world.experimental_runtime.gi_v04_arena import (
    ArmMemoryState,
    FrozenExperimentPlan,
    PublicIncidentReport,
    build_gi_v04_world,
    build_neutral_source_ledger,
    run_two_world_leakage_gate,
    verify_gi_v04_manifest,
)
from resonance_world.experimental_runtime.gi_v04_m5 import (
    ACTION_CLASS_MAP,
    extract_order_features,
)
from resonance_world.experimental_runtime.gi_v04_transfer import (
    GI_V04_2_ARMS,
    GI_V04_2_EXPECTED_PAIRS,
    GI_V04_CONFIRMATORY_ARMS,
    MockTransferLLMBackend,
    OpenAICompatTransferBackend,
    audit_transfer_prompts_before_call,
    build_transfer_prompt,
    parse_v04_action,
    prepare_arm_memories,
    run_gi_v04_2_transfer_pilot,
    strip_v04_thinking_tags,
)


def test_pre_call_prompt_audit_passes_clean_and_catches_violations() -> None:
    """Pre-call audit passes clean 6-arm memories and catches leakage/truncation/abstained M5."""

    world = build_gi_v04_world(seed=20270401, law_polarity="normal")
    ledger = build_neutral_source_ledger(world)
    memories, setup_meta = prepare_arm_memories(source_ledger=ledger, arms=GI_V04_2_ARMS)
    assert setup_meta["m5_active_count"] == 4
    assert setup_meta["m5_abstained_count"] == 0

    # Verify M5 renders factual verified_action/failed_actions/observed_examples/excluded_if,
    # never leaks semantic normal-world action_class labels, and keeps allowed_actions in suffix.
    sample_prompt = build_transfer_prompt(
        arm_id="A9_ABSTRACT_PRINCIPLES",
        report=world.transfer_cases[0],
        memory=memories["A9_ABSTRACT_PRINCIPLES"],
    )
    assert "verified_action=" in sample_prompt
    assert "failed_actions=[" in sample_prompt
    assert "observed_examples=[" in sample_prompt
    assert "excluded_if=['concurrency_up=>wait_up,throughput_down']" in sample_prompt
    assert "excluded_if=['concurrency_up=>throughput_up,wait_down']" in sample_prompt
    for cls_label in ACTION_CLASS_MAP:
        assert cls_label not in sample_prompt
    prefix, suffix = sample_prompt.split("[TARGET_INCIDENT]", 1)
    assert "src-" not in prefix
    assert "allowed_actions=" not in prefix
    assert "allowed_actions=" in suffix
    # Entire M5 memory prefix shares zero order features with held-out G2 target reports
    prefix_feats = extract_order_features(prefix)
    for case in world.transfer_cases:
        if case.schema_level == "G2":
            assert prefix_feats.isdisjoint(extract_order_features(case.report_text))
    # Changing incident allowed_actions must leave prefix before [TARGET_INCIDENT] byte-identical
    alt_case = PublicIncidentReport(
        case_id=world.transfer_cases[0].case_id,
        service_alias=world.transfer_cases[0].service_alias,
        schema_level=world.transfer_cases[0].schema_level,
        axis=world.transfer_cases[0].axis,
        pair_id=world.transfer_cases[0].pair_id,
        pair_side=world.transfer_cases[0].pair_side,
        report_text=world.transfer_cases[0].report_text,
        allowed_actions=("scale_pool", "trip_circuit_breaker"),
    )
    alt_prompt = build_transfer_prompt(
        arm_id="A9_ABSTRACT_PRINCIPLES",
        report=alt_case,
        memory=memories["A9_ABSTRACT_PRINCIPLES"],
    )
    assert alt_prompt.split("[TARGET_INCIDENT]", 1)[0] == prefix

    clean = audit_transfer_prompts_before_call(
        world=world, source_ledger=ledger, memories=memories
    )
    assert clean["passed"] is True, clean
    assert clean["full_ledger_fit"] is True
    # A8 and A9_MINUS_M5 are now intentionally distinct arms (distinct prompt headers/slots)
    assert clean["a8_minus_m5_equivalent"] is False

    # Violation 1: truncate RAW_HISTORY_LLM source ledger -> must fail full-fit audit
    bad_hist = dict(memories)
    trunc_mem = ArmMemoryState.from_dict(memories["RAW_HISTORY_LLM"].to_dict())
    trunc_mem.public_ledger = trunc_mem.public_ledger[:4]
    bad_hist["RAW_HISTORY_LLM"] = trunc_mem
    res_trunc = audit_transfer_prompts_before_call(
        world=world, source_ledger=ledger, memories=bad_hist
    )
    assert res_trunc["passed"] is False
    assert res_trunc["full_ledger_fit"] is False

    # Violation 2: leak an abstained M5 principle into A9 -> must fail audit
    bad_m5 = dict(memories)
    leaked_m5 = ArmMemoryState.from_dict(memories["A9_ABSTRACT_PRINCIPLES"].to_dict())
    leaked_m5.m5_principles.append(
        {"principle_id": "p-bad", "status": "abstained", "action_class": "expand_capacity"}
    )
    bad_m5["A9_ABSTRACT_PRINCIPLES"] = leaked_m5
    res_m5 = audit_transfer_prompts_before_call(
        world=world, source_ledger=ledger, memories=bad_m5
    )
    assert res_m5["passed"] is False
    assert any("non-active M5" in v for v in res_m5["violations"])

    # Violation 3: leak a semantic normal-world action_class label into A9 -> must fail audit
    bad_cls = dict(memories)
    poisoned_m5 = ArmMemoryState.from_dict(memories["A9_ABSTRACT_PRINCIPLES"].to_dict())
    poisoned_m5.m5_principles[0]["predicted_effect"] = "isolate_failing_dependency works"
    bad_cls["A9_ABSTRACT_PRINCIPLES"] = poisoned_m5
    res_cls = audit_transfer_prompts_before_call(
        world=world, source_ledger=ledger, memories=bad_cls
    )
    assert res_cls["passed"] is False
    assert any("semantic action_class label" in v for v in res_cls["violations"])


def test_gi_v04_2_offline_mock_pilot_3_seeds_6_arms_and_custody(tmp_path: Path) -> None:
    """Full 3-seed, 6-arm offline pilot verifies G1/G2 split, discordance, cost, and custody."""

    report = run_gi_v04_2_transfer_pilot(
        custody_dir=tmp_path / "pilot",
        llm_backend=MockTransferLLMBackend(),
    )
    assert report["claim_status"] == "exploratory_pilot_only"
    assert report["pre_call_audits_passed"] is True
    assert report["custody_verification"]["verified"] is True, report["custody_verification"]
    # 3 seeds * 7 arms * 12 transfer decisions = 252 total decisions
    assert report["custody_verification"]["total_decisions"] == 252
    # 2 deterministic arms (72 decisions, 0 LLM calls) + 5 LLM arms (180 LLM calls)
    assert report["custody_verification"]["total_llm_calls"] == 180

    for arm in GI_V04_2_ARMS:
        s = report["arm_summaries"][arm]
        assert s["decisions_total"] == 36
        assert s["pairs_total"] == 18
        assert set(s["by_axis"].keys()) == {"paraphrase", "causal_inversion", "local_law_shift"}
        for axis_metrics in s["by_axis"].values():
            assert axis_metrics["pairs_total"] == 6
        assert 0.0 <= s["g1_pair_rate"] <= 1.0
        assert 0.0 <= s["g2_pair_rate"] <= 1.0

    # Paired discordance against A9 is computed for all 6 competitors
    assert set(report["paired_discordance_vs_a9"].keys()) == set(GI_V04_2_ARMS) - {
        "A9_ABSTRACT_PRINCIPLES"
    }
    for disc in report["paired_discordance_vs_a9"].values():
        assert disc["paired_units"] == 18
        assert (
            disc["a9_only_wins"] + disc["comp_only_wins"] + disc["both_win"] + disc["both_lose"]
            == 18
        )

    # Both RAW_HISTORY_LLM and A9_ABSTRACT_PRINCIPLES achieve 100% on mock pilot across all 3 axes
    assert report["arm_summaries"]["RAW_HISTORY_LLM"]["pair_both_correct_rate"] == 1.0
    a9_sum = report["arm_summaries"]["A9_ABSTRACT_PRINCIPLES"]
    assert a9_sum["pair_both_correct_rate"] == 1.0
    assert a9_sum["by_axis"]["causal_inversion"]["pair_rate"] == 1.0
    assert a9_sum["cost"]["m5_available_count"] == 36
    assert a9_sum["cost"]["m5_cue_matched_count"] == 18
    assert a9_sum["cost"]["m5_used_count"] == 18
    assert a9_sum["cost"]["m5_usage_rate"] == 1.0
    assert a9_sum["cost"]["m5_prompt_coverage_rate"] == 1.0
    # SYMBOLIC_KEYWORD can no longer solve held-out G2 via surface bigrams
    assert report["arm_summaries"]["SYMBOLIC_KEYWORD"]["g2_pair_rate"] <= 0.25


def test_gi_v04_2_malformed_response_counted_separately_and_inverted_polarity(
    tmp_path: Path,
) -> None:
    """Malformed LLM outputs are flagged in denominator; inverted polarity flips RAW_HISTORY/A9."""

    act, bad = parse_v04_action("scale_pool")
    assert act == "scale_pool" and bad is False
    act2, bad2 = parse_v04_action("scale_pool or throttle_concurrency")
    assert act2 is None and bad2 is True

    world = build_gi_v04_world(seed=20270401, law_polarity="normal")
    target_alias = world.transfer_cases[0].service_alias
    malformed_report = run_gi_v04_2_transfer_pilot(
        custody_dir=tmp_path / "malformed",
        llm_backend=MockTransferLLMBackend(malformed_service_aliases=frozenset({target_alias})),
        seeds=(20270401,),
        arms=("RAW_LLM", "RAW_HISTORY_LLM", "A9_ABSTRACT_PRINCIPLES"),
        plan_id="gi-v04-2-malformed-test",
    )
    assert malformed_report["custody_verification"]["verified"] is True
    for arm in ("RAW_LLM", "RAW_HISTORY_LLM", "A9_ABSTRACT_PRINCIPLES"):
        assert malformed_report["arm_summaries"][arm]["cost"]["malformed_count"] == 1

    # Inverted world polarity: RAW_HISTORY_LLM adapts to inverted world law while RAW_LLM fails it
    inv_report = run_gi_v04_2_transfer_pilot(
        custody_dir=tmp_path / "inverted",
        llm_backend=MockTransferLLMBackend(),
        seeds=(20270401,),
        arms=("RAW_LLM", "RAW_HISTORY_LLM", "A9_ABSTRACT_PRINCIPLES"),
        law_polarity="inverted",
        plan_id="gi-v04-2-inverted-test",
    )
    assert inv_report["custody_verification"]["verified"] is True
    assert (
        inv_report["arm_summaries"]["RAW_HISTORY_LLM"]["pair_both_correct_rate"]
        > inv_report["arm_summaries"]["RAW_LLM"]["pair_both_correct_rate"]
    )
    assert (
        inv_report["arm_summaries"]["A9_ABSTRACT_PRINCIPLES"]["pair_both_correct_rate"]
        > inv_report["arm_summaries"]["RAW_LLM"]["pair_both_correct_rate"]
    )


def test_gi_v04_2_prompt_paths_pass_two_world_zero_leakage_gate(tmp_path: Path) -> None:
    """Re-verify Two-World Zero-Leakage Gate on real arm memories (including active M5)."""

    backend = MockTransferLLMBackend()
    for arm_id in ("RAW_HISTORY_LLM", "A9_ABSTRACT_PRINCIPLES"):
        rendered_prompts: list[str] = []

        def _llm_policy(
            report: PublicIncidentReport,
            mem: ArmMemoryState,
            _arm: str = arm_id,
            _seen: list[str] = rendered_prompts,
        ) -> tuple[str, str, int]:
            prompt = build_transfer_prompt(arm_id=_arm, report=report, memory=mem)
            _seen.append(prompt)
            res = backend.complete(prompt=prompt, allowed_actions=report.allowed_actions, seed=1)
            return res.action or report.allowed_actions[0], f"llm:{res.model_id}", 1

        def _mem_builder(led: tuple, _arm: str = arm_id) -> ArmMemoryState:
            return prepare_arm_memories(source_ledger=led, arms=(_arm,))[0][_arm]

        clean = run_two_world_leakage_gate(
            work_dir=tmp_path / f"v042-clean-{arm_id}",
            seed=20270401,
            decision_fn=_llm_policy,
            arm_id=arm_id,
            memory_builder=_mem_builder,
        )
        assert clean["passed"] is True, (arm_id, clean)
        assert clean["arm_id"] == arm_id
        assert len(rendered_prompts) > 0
        if arm_id == "A9_ABSTRACT_PRINCIPLES":
            assert all("- p-" in p and "pattern=" in p for p in rendered_prompts)
            assert all("- (no active principles)" not in p for p in rendered_prompts)
        elif arm_id == "RAW_HISTORY_LLM":
            assert all("- seq=" in p and "outcome=" in p for p in rendered_prompts)

        leaked = run_two_world_leakage_gate(
            work_dir=tmp_path / f"v042-leak-{arm_id}",
            seed=20270401,
            decision_fn=_llm_policy,
            inject_leak_field="hidden_root",
            arm_id=arm_id,
            memory_builder=_mem_builder,
        )
        assert leaked["passed"] is False, (arm_id, leaked)


def test_parse_v04_action_rejects_negations_and_malformed_never_credited(tmp_path: Path) -> None:
    """Negated outputs are rejected as malformed; malformed fallbacks earn 0 model credit."""

    for bad_text in (
        "Do not use scale_pool",
        "never trip_circuit_breaker",
        "avoid throttle_concurrency",
        "instead of stale_while_revalidate",
        "",
    ):
        act, malformed = parse_v04_action(bad_text)
        assert act is None and malformed is True, (bad_text, act, malformed)

    world = build_gi_v04_world(seed=20270401, law_polarity="normal")
    all_aliases = frozenset(c.service_alias for c in world.transfer_cases)
    bad_backend = MockTransferLLMBackend(malformed_service_aliases=all_aliases)

    plan_hashes: dict[str, str] = {}
    for polarity in ("normal", "inverted"):
        rep = run_gi_v04_2_transfer_pilot(
            custody_dir=tmp_path / f"all-malformed-{polarity}",
            llm_backend=bad_backend,
            seeds=(20270401,),
            arms=("RAW_LLM",),
            law_polarity=polarity,
            plan_id="gi-v04-2-all-malformed-test",
        )
        assert rep["custody_verification"]["verified"] is True
        summary = rep["arm_summaries"]["RAW_LLM"]
        assert summary["decisions_total"] == 12
        assert summary["malformed_fallback_count"] == 12
        assert summary["decisions_correct"] == 0
        assert summary["pairs_both_correct"] == 0
        # Fallback action still ran operationally and succeeded on some cases, tracked separately
        assert summary["system_decisions_correct"] > 0
        plan_hashes[polarity] = rep["plan_sha256"]

    assert plan_hashes["normal"] != plan_hashes["inverted"]


def test_a9_minus_m5_neutral_slot_and_telemetry_receipt_verification(tmp_path: Path) -> None:
    """A9_MINUS_M5 renders length-matched neutral slots; token/latency tampering fails verify."""

    world = build_gi_v04_world(seed=20270401, law_polarity="normal")
    ledger = build_neutral_source_ledger(world)
    memories, _ = prepare_arm_memories(
        source_ledger=ledger, arms=("A9_ABSTRACT_PRINCIPLES", "A9_MINUS_M5")
    )
    case = world.transfer_cases[0]
    p_a9 = build_transfer_prompt(
        arm_id="A9_ABSTRACT_PRINCIPLES",
        report=case,
        memory=memories["A9_ABSTRACT_PRINCIPLES"],
    )
    p_minus = build_transfer_prompt(
        arm_id="A9_MINUS_M5", report=case, memory=memories["A9_MINUS_M5"]
    )
    assert "[NEUTRAL_CONTEXT_SLOT]#0" in p_minus
    assert "- (m5 principles removed)" not in p_minus
    # Neutral slot length must stay comparable to active M5 prompt length
    ratio = len(p_minus) / len(p_a9)
    assert 0.75 <= ratio <= 1.25, (len(p_minus), len(p_a9), ratio)

    custody_dir = tmp_path / "telemetry-verify"
    rep = run_gi_v04_2_transfer_pilot(
        custody_dir=custody_dir,
        llm_backend=MockTransferLLMBackend(),
        seeds=(20270401,),
        arms=("A9_ABSTRACT_PRINCIPLES", "A9_MINUS_M5"),
        law_polarity="normal",
        plan_id="gi-v04-2-telemetry-test",
    )
    assert rep["custody_verification"]["verified"] is True

    manifest_path = custody_dir / "gi-v04-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    a9_seed = manifest["seeds"]["20270401"]["arms"]["A9_ABSTRACT_PRINCIPLES"]
    b_entry = a9_seed["branches"]["transfer"]
    a9_cost = rep["arm_summaries"]["A9_ABSTRACT_PRINCIPLES"]["cost"]
    assert b_entry["input_tokens"] == a9_cost["input_tokens"]
    assert b_entry["output_tokens"] == a9_cost["output_tokens"]
    assert abs(b_entry["latency_ms"] - a9_cost["latency_ms"]) < 1e-3

    plan = FrozenExperimentPlan(
        plan_id="gi-v04-2-telemetry-test",
        seeds=(20270401,),
        arms=("A9_ABSTRACT_PRINCIPLES", "A9_MINUS_M5"),
        branches=("transfer",),
        expected_transfer_pairs=GI_V04_2_EXPECTED_PAIRS,
        law_polarity="normal",
        executor_id="mock-transfer-llm-v04",
    )
    receipts_path = Path(b_entry["receipts_jsonl"])
    orig_text = receipts_path.read_text(encoding="utf-8")
    lines = orig_text.splitlines()

    # Tamper input_tokens -> must fail manifest verification
    rec0 = json.loads(lines[0])
    rec0["input_tokens"] = int(rec0["input_tokens"]) + 99
    tampered_tok = "\n".join([json.dumps(rec0, sort_keys=True), *lines[1:]]) + "\n"
    receipts_path.write_text(tampered_tok, encoding="utf-8")
    bad_tok = verify_gi_v04_manifest(manifest_path, plan)
    assert bad_tok["verified"] is False
    assert any("input_tokens" in m for m in bad_tok["mismatches"]), bad_tok

    # Tamper latency_ms -> must fail manifest verification
    rec0 = json.loads(lines[0])
    rec0["latency_ms"] = float(rec0["latency_ms"]) + 42.5
    tampered_lat = "\n".join([json.dumps(rec0, sort_keys=True), *lines[1:]]) + "\n"
    receipts_path.write_text(tampered_lat, encoding="utf-8")
    bad_lat = verify_gi_v04_manifest(manifest_path, plan)
    assert bad_lat["verified"] is False
    assert any("latency_ms" in m for m in bad_lat["mismatches"]), bad_lat

    # Restore original -> passes again with python_version pinned and 0 legacy telemetry events
    receipts_path.write_text(orig_text, encoding="utf-8")
    ok_ver = verify_gi_v04_manifest(manifest_path, plan)
    assert ok_ver["verified"] is True
    assert ok_ver["legacy_telemetry_events"] == 0
    assert ok_ver["python_version"] == plan.python_version

    # Different pinned python_version in plan -> must fail manifest verification
    other_py_plan = FrozenExperimentPlan(
        plan_id="gi-v04-2-telemetry-test",
        seeds=(20270401,),
        arms=("A9_ABSTRACT_PRINCIPLES", "A9_MINUS_M5"),
        branches=("transfer",),
        expected_transfer_pairs=GI_V04_2_EXPECTED_PAIRS,
        law_polarity="normal",
        executor_id="mock-transfer-llm-v04",
        python_version="3.9.0-mismatch",
    )
    bad_py = verify_gi_v04_manifest(manifest_path, other_py_plan)
    assert bad_py["verified"] is False
    assert any("python_version" in m for m in bad_py["mismatches"]), bad_py


def test_openai_compat_backend_disable_thinking_and_strip_tags() -> None:
    """OpenAI-compat backend disables thinking by default and strips closed/unclosed think tags."""

    backend = OpenAICompatTransferBackend(
        endpoint="http://127.0.0.1:1234/v1/chat/completions",
        model_id="gemma-4-12b-it",
    )
    assert backend.max_tokens == 64
    payload = backend.build_request_payload(prompt="Action:", seed=42)
    assert payload["reasoning_effort"] == "none"
    assert payload["chat_template_kwargs"] == {"enable_thinking": False}
    assert payload["max_tokens"] == 64

    raw_backend = OpenAICompatTransferBackend(
        endpoint="http://127.0.0.1:1234/v1/chat/completions",
        model_id="gemma-4-12b-it",
        disable_thinking=False,
    )
    raw_payload = raw_backend.build_request_payload(prompt="Action:", seed=42)
    assert "reasoning_effort" not in raw_payload
    assert "chat_template_kwargs" not in raw_payload

    assert strip_v04_thinking_tags("<think>ignore throttle_concurrency</think>\nscale_pool") == (
        "scale_pool"
    )
    act, bad = parse_v04_action("<think>maybe throttle_concurrency</think>\nscale_pool")
    assert act == "scale_pool" and bad is False

    # Unclosed <think> truncation must be stripped and flagged malformed (never leak inner text)
    assert strip_v04_thinking_tags("<think>I should pick scale_pool because") == ""
    act_unclosed, bad_unclosed = parse_v04_action("<think>I should pick scale_pool because")
    assert act_unclosed is None and bad_unclosed is True


def test_a9_no_exemplars_strips_observed_examples_and_passes_audit_and_custody(
    tmp_path: Path,
) -> None:
    """A9_NO_EXEMPLARS keeps M5 principles + excluded_if and strips observed_examples."""

    assert "A9_NO_EXEMPLARS" in GI_V04_CONFIRMATORY_ARMS
    assert len(GI_V04_CONFIRMATORY_ARMS) == len(GI_V04_2_ARMS) + 1

    world = build_gi_v04_world(seed=20270401, law_polarity="normal")
    ledger = build_neutral_source_ledger(world)
    memories, _ = prepare_arm_memories(source_ledger=ledger, arms=GI_V04_CONFIRMATORY_ARMS)

    no_ex_mem = memories["A9_NO_EXEMPLARS"]
    assert len(no_ex_mem.m5_principles) == 4
    for p in no_ex_mem.m5_principles:
        assert p["status"] == "active"
        assert "observed_symptoms" not in p

    prompt_full = build_transfer_prompt(
        arm_id="A9_ABSTRACT_PRINCIPLES",
        report=world.transfer_cases[0],
        memory=memories["A9_ABSTRACT_PRINCIPLES"],
    )
    prompt_no_ex = build_transfer_prompt(
        arm_id="A9_NO_EXEMPLARS",
        report=world.transfer_cases[0],
        memory=no_ex_mem,
    )
    assert "observed_examples=" in prompt_full
    assert "observed_examples=" not in prompt_no_ex
    assert "excluded_if=['concurrency_up=>wait_up,throughput_down']" in prompt_no_ex
    assert "excluded_if=['concurrency_up=>throughput_up,wait_down']" in prompt_no_ex
    assert "verified_action=" in prompt_no_ex
    assert "failed_actions=[" in prompt_no_ex
    assert len(prompt_no_ex) < len(prompt_full)
    for cls_label in ACTION_CLASS_MAP:
        assert cls_label not in prompt_no_ex

    clean = audit_transfer_prompts_before_call(
        world=world, source_ledger=ledger, memories=memories
    )
    assert clean["passed"] is True, clean

    # Injecting observed_symptoms back into A9_NO_EXEMPLARS must fail pre-call audit
    poisoned = dict(memories)
    bad_mem = ArmMemoryState.from_dict(no_ex_mem.to_dict())
    bad_mem.m5_principles[0]["observed_symptoms"] = ["leaked exemplar"]
    poisoned["A9_NO_EXEMPLARS"] = bad_mem
    audit_bad = audit_transfer_prompts_before_call(
        world=world, source_ledger=ledger, memories=poisoned
    )
    assert audit_bad["passed"] is False
    assert any("observed_symptoms leaked" in v for v in audit_bad["violations"])

    # End-to-end 8-arm confirmatory mock run with custody verification
    report = run_gi_v04_2_transfer_pilot(
        custody_dir=tmp_path / "confirmatory-mock",
        llm_backend=MockTransferLLMBackend(),
        seeds=(20270401,),
        arms=GI_V04_CONFIRMATORY_ARMS,
        plan_id="gi-v04-confirmatory-no-exemplars-test",
        claim_status="candidate_confirmatory_pending_independent_review",
    )
    assert report["plan_id"] == "gi-v04-confirmatory-no-exemplars-test"
    assert report["claim_status"] == "candidate_confirmatory_pending_independent_review"
    assert report["pre_call_audits_passed"] is True
    assert report["custody_verification"]["verified"] is True, report["custody_verification"]
    assert "A9_NO_EXEMPLARS" in report["paired_discordance_vs_a9"]
    assert "RAW_HISTORY_LLM" in report["paired_discordance_vs_a9_g1"]
    assert "RAW_HISTORY_LLM" in report["paired_discordance_vs_a9_g2"]
    assert report["paired_discordance_vs_a9_g2"]["RAW_HISTORY_LLM"]["paired_units"] == 3
    no_ex_sum = report["arm_summaries"]["A9_NO_EXEMPLARS"]
    assert no_ex_sum["pair_both_correct_rate"] == 1.0
    assert no_ex_sum["cost"]["m5_usage_rate"] == 1.0
    assert no_ex_sum["cost"]["m5_prompt_coverage_rate"] == 1.0
