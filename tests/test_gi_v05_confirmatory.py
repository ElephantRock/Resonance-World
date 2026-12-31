"""Zero-GPU known-answer, fail-closed, tamper & resume tests for GI-v0.5 confirmatory runner."""

from __future__ import annotations

import copy
import json
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

from resonance_world.experimental_runtime.gi_v04_arena import write_custody_checksum_manifest
from resonance_world.experimental_runtime.gi_v04_transfer import LLMCallResult
from resonance_world.experimental_runtime.gi_v05_arena import AdaptiveNeutralMockBackend
from resonance_world.experimental_runtime.gi_v05_confirmatory import (
    evaluate_gi_v05_confirmatory_bundle,
    run_gi_v05_confirmatory_campaign,
    validate_confirmatory_plan_for_live,
)
from resonance_world.experimental_runtime.gi_v05_llm_m5 import (
    DeterministicCeilingM5ProposerBackend,
    LLMProposalCallResult,
    MockLLMM5ProposerBackend,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
PLAN_PATH = REPO_ROOT / "configs" / "gi-v05-confirmatory-plan.json"
SCRIPTS_DIR = str(REPO_ROOT / "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)


def _load_repo_plan() -> dict[str, Any]:
    return json.loads(PLAN_PATH.read_text(encoding="utf-8"))


def _load_plan() -> dict[str, Any]:
    """Return an offline-scoped copy of the plan for 4-seed synthetic Zero-GPU tests."""

    plan = _load_repo_plan()
    plan["status"] = "draft_offline_only"
    return plan


def _four_balanced_seeds() -> list[int]:
    return [20270401, 20270402, 20270403, 20270404]


class _CountingExecutor(AdaptiveNeutralMockBackend):
    """Counts every executor call to verify shared controls are never repeated."""

    def __init__(self, *, model_id: str, degrade_raw_history_g2: bool = True) -> None:
        super().__init__(model_id=model_id, degrade_raw_history_g2=degrade_raw_history_g2)
        self.call_count = 0

    def complete(
        self,
        *,
        prompt: str,
        allowed_actions: tuple[str, ...],
        seed: int,
    ) -> LLMCallResult:
        self.call_count += 1
        return super().complete(prompt=prompt, allowed_actions=allowed_actions, seed=seed)


class _SelectiveFailingProposer(MockLLMM5ProposerBackend):
    """Injects malformed JSON on specific 1-based call indices (e.g. normal polarity = 1)."""

    def __init__(self, *, fail_calls: set[int], model_id: str = "selective-fail") -> None:
        super().__init__(model_id=model_id)
        self._fail_calls = set(fail_calls)
        self.call_count = 0

    def propose(self, *, prompt: str, seed: int) -> LLMProposalCallResult:
        self.call_count += 1
        if self.call_count in self._fail_calls:
            return LLMProposalCallResult(
                raw_text="NOT VALID JSON {{{",
                model_id=self.model_id,
                input_tokens=400,
                output_tokens=100,
                latency_ms=15.0,
            )
        return super().propose(prompt=prompt, seed=seed)


class _CountingProposer(MockLLMM5ProposerBackend):
    def __init__(self, *, model_id: str, inject_malformed: bool = False) -> None:
        super().__init__(model_id=model_id, inject_malformed=inject_malformed)
        self.call_count = 0

    def propose(self, *, prompt: str, seed: int) -> LLMProposalCallResult:
        self.call_count += 1
        return super().propose(prompt=prompt, seed=seed)


def _reseal_bundle(bundle_dir: Path) -> None:
    """Recompute manifest frozen_books_sha256 and CUSTODY_SHA256SUMS after synthetic mutation."""

    from resonance_world.experimental_runtime.gi_v05_confirmatory import sha256_file

    m_path = bundle_dir / "gi-v05-confirmatory-manifest.json"
    m_doc = json.loads(m_path.read_text(encoding="utf-8"))
    m_doc["frozen_books_sha256"] = sha256_file(bundle_dir / "frozen-m5-books.json")
    m_path.write_text(json.dumps(m_doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    write_custody_checksum_manifest(bundle_dir)


# ---------------------------------------------------------------------------
# 1. End-to-End Offline-Mock + Shared Controls Once + Archive Rescore
# ---------------------------------------------------------------------------


def test_end_to_end_offline_mock_shared_controls_once_and_archive_rescore(tmp_path: Path) -> None:
    """4-seed E2E offline-mock matches archive rescore 100% and runs Dq/Eq/Dg/Eg once."""

    plan = _load_plan()
    seeds = [20270901, 20270902, 20270903, 20270904]
    out_dir = tmp_path / "bundle_e2e"
    arch1 = tmp_path / "archives_primary"
    arch2 = tmp_path / "archives_secondary"

    exec_q = _CountingExecutor(model_id="mock-exec-q", degrade_raw_history_g2=True)
    exec_g = _CountingExecutor(model_id="mock-exec-g", degrade_raw_history_g2=True)

    res = run_gi_v05_confirmatory_campaign(
        plan=plan,
        seeds=seeds,
        custody_dir=out_dir,
        proposer_q_fast=MockLLMM5ProposerBackend(model_id="mock-q-fast", inject_malformed=True),
        proposer_q_think=MockLLMM5ProposerBackend(model_id="mock-q-think"),
        proposer_c_ceiling=DeterministicCeilingM5ProposerBackend(normalize_excluded_if=True),
        proposer_g_fast=MockLLMM5ProposerBackend(model_id="mock-g-fast"),
        executor_q=exec_q,
        executor_g=exec_g,
        include_fragility=True,
        include_secondary_2x2=True,
        include_s8=True,
        proposer_id="runner-alpha",
        acceptor_id="acceptor-beta",
        archive_dir=arch1,
        secondary_archive_dir=arch2,
    )
    assert res["status"] == "SEALED"
    assert res["custody_checksums_verified"] is True
    assert "primary" in res["archives"] and "secondary" in res["archives"]

    # Verify exact shared-control call counts (NO 4x repetition):
    # Per seed (28 cases):
    #   Q: Dq(28) + Eq(28) + A(28) + B(28) + C(28) + B_frag(28) + X_G_ON_Q(28) = 196
    #   G: Dg(28) + Eg(28) + Y(28) + Y_noex(28) + Y_frag(28) + G_on_G(28) = 168
    # Plus S8: 12 prompts * 5 repeats = 60 calls per executor
    assert exec_q.call_count == 4 * 196 + 60
    assert exec_g.call_count == 4 * 168 + 60
    for ctrl in ("Dq", "Eq", "Dg", "Eg"):
        assert res["arm_decision_counts"][ctrl] == 4 * 28

    # Independent rescore from secondary .tar.gz archive must match inline evaluation 100%
    sec_archive = Path(res["archives"]["secondary"]["path"])
    rescored = evaluate_gi_v05_confirmatory_bundle(sec_archive, acceptor_id="acceptor-beta")
    assert rescored == res["evaluation"]
    assert rescored["audit_passed"] is True
    assert rescored["diagnostic_ceiling"]["consumes_primary_alpha"] is False
    assert "B_roles-C_roles" in rescored["diagnostic_ceiling"]["comparisons"]
    assert "B-C" in rescored["diagnostic_ceiling"]["comparisons"]
    assert "C-A" in rescored["diagnostic_ceiling"]["comparisons"]
    assert rescored["secondary_analyses"]["fragility_twins"]["B"]["probes_total"] == 4 * 28
    assert rescored["secondary_analyses"]["fragility_twins"]["Y"]["probes_total"] == 4 * 28
    assert "secondary_2x2" in rescored["secondary_analyses"]
    assert rescored["secondary_analyses"]["s8_characterization"]["models"]["Q"]["all_exact_match"]

    # Anti-self-ratification: acceptor_id == proposer_id must fail closed
    with pytest.raises(ValueError, match="Anti-self-ratification"):
        evaluate_gi_v05_confirmatory_bundle(out_dir, acceptor_id="runner-alpha")


# ---------------------------------------------------------------------------
# 2. Fail-Closed --mode live Pre-Freeze Lock (Exit Code 2)
# ---------------------------------------------------------------------------


def test_live_mode_fail_closed_before_freeze(tmp_path: Path) -> None:
    """CLI --mode live exits with code 2 on draft, empty seeds, excluded range, or imbalance."""

    from run_gi_v05_confirmatory import main as cli_main

    # 0. Real repository plan is officially frozen and passes live validation
    repo_plan = _load_repo_plan()
    assert repo_plan["status"] == "frozen_preregistered"
    validate_confirmatory_plan_for_live(repo_plan)

    # 1. Synthetic draft plan (status=draft_offline_only, seeds=[]) -> exit code 2
    base = _load_plan()
    p_draft = copy.deepcopy(base)
    p_draft["status"] = "draft_offline_only"
    p_draft["holdout"]["seeds"] = []
    draft_plan_path = tmp_path / "draft_plan.json"
    draft_plan_path.write_text(json.dumps(p_draft), encoding="utf-8")
    rc = cli_main(
        [
            "--mode",
            "live",
            "--plan",
            str(draft_plan_path),
            "--output-dir",
            str(tmp_path / "live_draft"),
            "--endpoint",
            "http://127.0.0.1:1234/v1/chat/completions",
        ]
    )
    assert rc == 2

    # 2. Frozen status but seeds=[] -> fails closed
    p_empty = copy.deepcopy(base)
    p_empty["status"] = "frozen_preregistered"
    p_empty["holdout"]["seeds"] = []
    with pytest.raises(ValueError, match="holdout.seeds"):
        validate_confirmatory_plan_for_live(p_empty)

    # 3. Excluded seed ranges (20270401, 20270501, 20270605) -> each fails closed
    valid_40 = list(range(20270801, 20270841))  # 40 consecutive seeds => 10 per law index!
    for bad_seed in (20270401, 20270501, 20270605):
        p_excl = copy.deepcopy(base)
        p_excl["status"] = "frozen_preregistered"
        p_excl["holdout"]["seeds"] = [bad_seed] + valid_40[1:]
        with pytest.raises(ValueError, match="excluded range"):
            validate_confirmatory_plan_for_live(p_excl)

    # 4. Unbalanced law indices (40 seeds stepping by 2 => only 2 law indices) -> fails closed
    p_unbal = copy.deepcopy(base)
    p_unbal["status"] = "frozen_preregistered"
    p_unbal["holdout"]["seeds"] = [20270801 + 2 * i for i in range(40)]
    p_unbal_path = tmp_path / "unbalanced_plan.json"
    p_unbal_path.write_text(json.dumps(p_unbal), encoding="utf-8")
    rc_unbal = cli_main(
        [
            "--mode",
            "live",
            "--plan",
            str(p_unbal_path),
            "--output-dir",
            str(tmp_path / "live_unbal"),
            "--endpoint",
            "http://127.0.0.1:1234/v1/chat/completions",
        ]
    )
    assert rc_unbal == 2

    # 5. S8 seed overlapping excluded ranges or holdout.seeds -> fails closed
    p_s8_excl = copy.deepcopy(repo_plan)
    p_s8_excl["holdout"]["s8_seed"] = 20270605
    with pytest.raises(ValueError, match="s8_seed.*excluded range"):
        validate_confirmatory_plan_for_live(p_s8_excl)

    p_s8_overlap = copy.deepcopy(repo_plan)
    p_s8_overlap["holdout"]["s8_seed"] = valid_40[0]
    with pytest.raises(ValueError, match="s8_seed.*overlaps"):
        validate_confirmatory_plan_for_live(p_s8_overlap)

    # 6. Valid frozen balanced 40-seed plan passes validate_confirmatory_plan_for_live
    p_ok = copy.deepcopy(base)
    p_ok["status"] = "frozen_preregistered"
    p_ok["holdout"]["seeds"] = valid_40
    validate_confirmatory_plan_for_live(p_ok)


# ---------------------------------------------------------------------------
# 3. Failed-Book Zeroing Policy (Including local_law_shift Side B Swap)
# ---------------------------------------------------------------------------


def test_failed_book_zeroing_includes_local_law_shift_side_b_swap(tmp_path: Path) -> None:
    """Failed normal book on Arm A zeros normal pairs AND inverted local_law_shift side B."""

    plan = _load_plan()
    out_dir = tmp_path / "bundle_fail_book"
    seed = 20270901

    # Fail ONLY the normal world of Arm A; inverted world of Arm A succeeds (4/4 roles)
    res = run_gi_v05_confirmatory_campaign(
        plan=plan,
        seeds=[seed],
        custody_dir=out_dir,
        proposer_q_fast=_SelectiveFailingProposer(fail_calls={1}),
        proposer_q_think=MockLLMM5ProposerBackend(model_id="mock-q-think"),
        executor_q=AdaptiveNeutralMockBackend(model_id="mock-exec-q", degrade_raw_history_g2=True),
        executor_g=AdaptiveNeutralMockBackend(model_id="mock-exec-g", degrade_raw_history_g2=True),
        proposer_id="runner-a",
        acceptor_id="acceptor-b",
    )
    ev = res["evaluation"]

    # Arm A has 0/4 roles on normal + 4/4 roles on inverted => 4/8 = 0.5 (full denominator!)
    assert ev["arm_mean_roles"]["A"] == pytest.approx(0.5)

    # On Arm A G2 (8 pairs total):
    # - All 4 normal pairs depend on the failed normal book (side A) => 0/4
    # - On inverted, pair_law_g2 side B uses the opposite (normal!) failed book => 0!
    # - Remaining 3 inverted pairs (cache, inv, para) use intact inverted book => at most 3/8
    assert ev["arm_mean_g2"]["A"] <= 3.0 / 8.0 + 1e-9

    # Verify explicitly that even if all raw Arm A receipts had succeeded=True,
    # the evaluator still zeros all 4 normal pairs + inverted pair_law_g2 => exactly 3/8 = 0.375!
    trans_path = out_dir / "receipts" / "transfer-receipts.jsonl"
    rows = [json.loads(ln) for ln in trans_path.read_text(encoding="utf-8").splitlines() if ln]
    for r in rows:
        if r["arm_id"] in ("A", "Dq", "Eq"):
            r["succeeded"] = True
            r["malformed"] = False
            r["used_layer"] = "llm:mock-exec-q"
    trans_path.write_text(
        "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8"
    )
    _reseal_bundle(out_dir)

    ev2 = evaluate_gi_v05_confirmatory_bundle(out_dir, acceptor_id="acceptor-b")
    assert ev2["arm_mean_g2"]["A"] == pytest.approx(3.0 / 8.0)
    # Dq and Eq are independent of failed books and retain full 8/8 = 1.0 denominators
    assert ev2["arm_mean_g2"]["Dq"] == pytest.approx(1.0)
    assert ev2["arm_mean_g2"]["Eq"] == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# 4. Tamper, Operational Guard, Raw Brier Coverage & Economic Horizon Rejection
# ---------------------------------------------------------------------------


def test_tamper_and_operational_and_economic_rejections(tmp_path: Path) -> None:
    """Tampering, operational breaches, missing raw_brier, or negative 14-use net block pass."""

    from run_gi_v05_confirmatory import main as cli_main

    plan = _load_plan()
    seeds = [20270901, 20270902, 20270903, 20270904]
    base_dir = tmp_path / "base_bundle"
    run_gi_v05_confirmatory_campaign(
        plan=plan,
        seeds=seeds,
        custody_dir=base_dir,
        proposer_q_fast=MockLLMM5ProposerBackend(model_id="mock-q-fast", inject_malformed=True),
        proposer_q_think=MockLLMM5ProposerBackend(model_id="mock-q-think"),
        executor_q=AdaptiveNeutralMockBackend(model_id="mock-exec-q", degrade_raw_history_g2=True),
        executor_g=AdaptiveNeutralMockBackend(model_id="mock-exec-g", degrade_raw_history_g2=True),
        proposer_id="runner-a",
        acceptor_id=None,
    )

    def _clone(name: str) -> Path:
        import shutil

        dst = tmp_path / name
        shutil.copytree(base_dir, dst)
        return dst

    # (a) Tampering with transfer-receipts.jsonl without resealing -> ValueError & CLI exit 2
    t1 = _clone("tamper_receipt")
    tp = t1 / "receipts" / "transfer-receipts.jsonl"
    tp.write_text(tp.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Custody checksum verification failed"):
        evaluate_gi_v05_confirmatory_bundle(t1, acceptor_id="acceptor-b")
    assert cli_main(["--evaluate-only", str(t1), "--acceptor-id", "acceptor-b"]) == 2

    # (b) Tampering with frozen-m5-books.json -> fails closed immediately
    t2 = _clone("tamper_books")
    bp = t2 / "frozen-m5-books.json"
    bdoc = json.loads(bp.read_text(encoding="utf-8"))
    bdoc["action_mode"] = "semantic"
    bp.write_text(json.dumps(bdoc, indent=2, sort_keys=True), encoding="utf-8")
    with pytest.raises(ValueError, match="Custody checksum verification failed"):
        evaluate_gi_v05_confirmatory_bundle(t2, acceptor_id="acceptor-b")

    # (c) Executor malformed > 5% blocks operational_guards_passed
    t_malf = _clone("bad_malformed")
    tr_p = t_malf / "receipts" / "transfer-receipts.jsonl"
    rows = [json.loads(ln) for ln in tr_p.read_text(encoding="utf-8").splitlines() if ln]
    marked = 0
    for r in rows:
        if r["arm_id"] == "Dq" and marked < 10:
            r["malformed"] = True
            marked += 1
    tr_p.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
    _reseal_bundle(t_malf)
    ev_malf = evaluate_gi_v05_confirmatory_bundle(t_malf, acceptor_id="acceptor-b")
    assert ev_malf["operational_guards"]["checks"]["executor_malformed_rate_ok"] is False
    assert ev_malf["overall_passed"] is False

    # (d) B non-stop > 5% blocks b_stop_rate_ok
    t_stop = _clone("bad_stop")
    pr_p = t_stop / "receipts" / "proposer-setup-receipts.jsonl"
    prows = [json.loads(ln) for ln in pr_p.read_text(encoding="utf-8").splitlines() if ln]
    for r in prows:
        if r["book_arm"] == "B":
            r["finish_reason"] = "length"
            break
    pr_p.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in prows), encoding="utf-8")
    _reseal_bundle(t_stop)
    ev_stop = evaluate_gi_v05_confirmatory_bundle(t_stop, acceptor_id="acceptor-b")
    assert ev_stop["operational_guards"]["checks"]["b_stop_rate_ok"] is False
    assert ev_stop["overall_passed"] is False

    # (e) B empty books > 5% blocks b_empty_book_rate_ok
    t_empty = _clone("bad_empty")
    pr_p = t_empty / "receipts" / "proposer-setup-receipts.jsonl"
    prows = [json.loads(ln) for ln in pr_p.read_text(encoding="utf-8").splitlines() if ln]
    for r in prows:
        if r["book_arm"] == "B":
            r["active_count"] = 0
            break
    pr_p.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in prows), encoding="utf-8")
    _reseal_bundle(t_empty)
    ev_empty = evaluate_gi_v05_confirmatory_bundle(t_empty, acceptor_id="acceptor-b")
    assert ev_empty["operational_guards"]["checks"]["b_empty_book_rate_ok"] is False
    assert ev_empty["overall_passed"] is False

    # (f) Y_noex < 0.85 blocks portable gate & operational_guards
    t_noex = _clone("bad_noex")
    tr_p = t_noex / "receipts" / "transfer-receipts.jsonl"
    rows = [json.loads(ln) for ln in tr_p.read_text(encoding="utf-8").splitlines() if ln]
    for r in rows:
        if r["arm_id"] == "Y_noex":
            r["succeeded"] = False
    tr_p.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
    _reseal_bundle(t_noex)
    ev_noex = evaluate_gi_v05_confirmatory_bundle(t_noex, acceptor_id="acceptor-b")
    assert ev_noex["operational_guards"]["checks"]["y_noex_observed_ok"] is False
    assert ev_noex["primary_gates"]["portable"]["passed"] is False

    # (g) Missing raw_brier for a world blocks raw_brier & induce gate
    t_brier = _clone("bad_brier")
    pr_p = t_brier / "receipts" / "proposer-setup-receipts.jsonl"
    prows = [json.loads(ln) for ln in pr_p.read_text(encoding="utf-8").splitlines() if ln]
    for r in prows:
        if r["book_arm"] == "B":
            r["raw_to_activation_calibration"]["brier_score"] = None
            break
    pr_p.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in prows), encoding="utf-8")
    _reseal_bundle(t_brier)
    ev_brier = evaluate_gi_v05_confirmatory_bundle(t_brier, acceptor_id="acceptor-b")
    assert ev_brier["raw_brier"]["complete_coverage"] is False
    assert ev_brier["raw_brier"]["passed"] is False
    assert ev_brier["primary_gates"]["induce"]["passed"] is False

    # (h) Negative per-book net tokens at 14-decision horizon blocks value & portable gates
    t_econ = _clone("bad_econ")
    pr_p = t_econ / "receipts" / "proposer-setup-receipts.jsonl"
    prows = [json.loads(ln) for ln in pr_p.read_text(encoding="utf-8").splitlines() if ln]
    for r in prows:
        if r["book_arm"] == "B":
            r["setup_total_tokens"] = 999999
    pr_p.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in prows), encoding="utf-8")
    _reseal_bundle(t_econ)
    ev_econ = evaluate_gi_v05_confirmatory_bundle(t_econ, acceptor_id="acceptor-b")
    assert ev_econ["economic_gates"]["B_vs_Dq"]["mean_net_tokens_per_book"] < 0
    assert ev_econ["economic_gates"]["B_vs_Dq"]["passed"] is False
    assert ev_econ["economic_gates"]["Y_vs_Dg"]["passed"] is False
    assert ev_econ["primary_gates"]["value"]["passed"] is False
    assert ev_econ["primary_gates"]["portable"]["passed"] is False


# ---------------------------------------------------------------------------
# 5. Checkpoint / Resume + Zero-Peeking
# ---------------------------------------------------------------------------


def test_checkpoint_resume_zero_peeking_matches_continuous_run(tmp_path: Path) -> None:
    """Stopping after 2/4 seeds emits zero p-values; resuming matches continuous run 100%."""

    plan = _load_plan()
    seeds = [20270901, 20270902, 20270903, 20270904]

    # Continuous 4-seed baseline
    cont_dir = tmp_path / "continuous"
    cont_res = run_gi_v05_confirmatory_campaign(
        plan=plan,
        seeds=seeds,
        custody_dir=cont_dir,
        proposer_q_fast=MockLLMM5ProposerBackend(model_id="mock-q-fast", inject_malformed=True),
        proposer_q_think=MockLLMM5ProposerBackend(model_id="mock-q-think"),
        executor_q=AdaptiveNeutralMockBackend(model_id="mock-exec-q", degrade_raw_history_g2=True),
        executor_g=AdaptiveNeutralMockBackend(model_id="mock-exec-g", degrade_raw_history_g2=True),
        proposer_id="runner-ckpt",
        acceptor_id="acceptor-ckpt",
    )

    # Chunk 1: stop after 2 seeds (Zero-Peeking)
    res_dir = tmp_path / "resumed"
    prop_b_1 = _CountingProposer(model_id="mock-q-think")
    exec_q_1 = _CountingExecutor(model_id="mock-exec-q", degrade_raw_history_g2=True)
    part1 = run_gi_v05_confirmatory_campaign(
        plan=plan,
        seeds=seeds,
        custody_dir=res_dir,
        proposer_q_fast=MockLLMM5ProposerBackend(model_id="mock-q-fast", inject_malformed=True),
        proposer_q_think=prop_b_1,
        executor_q=exec_q_1,
        executor_g=AdaptiveNeutralMockBackend(model_id="mock-exec-g", degrade_raw_history_g2=True),
        proposer_id="runner-ckpt",
        acceptor_id="acceptor-ckpt",
        resume=True,
        max_seeds_this_run=2,
    )
    assert part1["status"] == "CHECKPOINT_IN_PROGRESS"
    assert part1["zero_peeking_enforced"] is True
    assert part1["completed_seeds"] == seeds[:2]
    assert part1["remaining_seeds"] == seeds[2:]
    assert "evaluation" not in part1
    assert "primary_gates" not in part1
    assert not (res_dir / "CUSTODY_SHA256SUMS.json").exists()
    assert prop_b_1.call_count == 4  # 2 seeds * 2 polarities
    assert exec_q_1.call_count == 2 * 5 * 28  # 2 seeds * (Dq, Eq, A, B, C) * 28

    # Chunk 2: resume remaining 2 seeds — must NOT re-run seeds[:2]
    prop_b_2 = _CountingProposer(model_id="mock-q-think")
    exec_q_2 = _CountingExecutor(model_id="mock-exec-q", degrade_raw_history_g2=True)
    part2 = run_gi_v05_confirmatory_campaign(
        plan=plan,
        seeds=seeds,
        custody_dir=res_dir,
        proposer_q_fast=MockLLMM5ProposerBackend(model_id="mock-q-fast", inject_malformed=True),
        proposer_q_think=prop_b_2,
        executor_q=exec_q_2,
        executor_g=AdaptiveNeutralMockBackend(model_id="mock-exec-g", degrade_raw_history_g2=True),
        proposer_id="runner-ckpt",
        acceptor_id="acceptor-ckpt",
        resume=True,
    )
    assert part2["status"] == "SEALED"
    assert prop_b_2.call_count == 4  # ONLY the remaining 2 seeds!
    assert exec_q_2.call_count == 2 * 5 * 28
    assert not (res_dir / "_checkpoints").exists()

    # Final evaluation and bundle_sha256 must match continuous run identically!
    assert part2["bundle_sha256"] == cont_res["bundle_sha256"]
    assert part2["evaluation"] == cont_res["evaluation"]


def test_sealed_campaign_cannot_be_rerun_or_overwritten(tmp_path: Path) -> None:
    """Codex P1 regression: resuming an already sealed custody_dir fails closed with 0 calls."""

    plan = _load_plan()
    seeds = _four_balanced_seeds()
    custody_dir = tmp_path / "already_sealed"
    first = run_gi_v05_confirmatory_campaign(
        plan=plan,
        seeds=seeds,
        custody_dir=custody_dir,
        proposer_q_fast=MockLLMM5ProposerBackend(model_id="mock-q-fast", inject_malformed=True),
        proposer_q_think=MockLLMM5ProposerBackend(model_id="mock-q-think"),
        executor_q=AdaptiveNeutralMockBackend(model_id="mock-exec-q", degrade_raw_history_g2=True),
        executor_g=AdaptiveNeutralMockBackend(model_id="mock-exec-g", degrade_raw_history_g2=True),
        proposer_id="runner-sealed",
    )
    assert first["status"] == "SEALED"
    manifest_before = (custody_dir / "gi-v05-confirmatory-manifest.json").read_bytes()

    prop_b = _CountingProposer(model_id="mock-q-think")
    exec_q = _CountingExecutor(model_id="mock-exec-q", degrade_raw_history_g2=True)
    with pytest.raises(FileExistsError, match="already sealed"):
        run_gi_v05_confirmatory_campaign(
            plan=plan,
            seeds=seeds,
            custody_dir=custody_dir,
            proposer_q_fast=MockLLMM5ProposerBackend(
                model_id="mock-q-fast", inject_malformed=True
            ),
            proposer_q_think=prop_b,
            executor_q=exec_q,
            executor_g=AdaptiveNeutralMockBackend(
                model_id="mock-exec-g", degrade_raw_history_g2=True
            ),
            proposer_id="runner-sealed",
            resume=True,
        )
    assert prop_b.call_count == 0
    assert exec_q.call_count == 0
    assert (custody_dir / "gi-v05-confirmatory-manifest.json").read_bytes() == manifest_before


def test_resume_rejects_incompatible_campaign_configuration(tmp_path: Path) -> None:
    """Codex P1 regression: mismatched options/backends on resume fail closed with 0 calls."""

    plan = _load_plan()
    seeds = _four_balanced_seeds()
    custody_dir = tmp_path / "incompatible_resume"

    part1 = run_gi_v05_confirmatory_campaign(
        plan=plan,
        seeds=seeds,
        custody_dir=custody_dir,
        proposer_q_fast=MockLLMM5ProposerBackend(model_id="mock-q-fast", inject_malformed=True),
        proposer_q_think=MockLLMM5ProposerBackend(model_id="mock-q-think"),
        executor_q=AdaptiveNeutralMockBackend(model_id="mock-exec-q", degrade_raw_history_g2=True),
        executor_g=AdaptiveNeutralMockBackend(model_id="mock-exec-g", degrade_raw_history_g2=True),
        include_secondary_2x2=False,
        proposer_id="runner-cfg",
        resume=True,
        max_seeds_this_run=2,
    )
    assert part1["status"] == "CHECKPOINT_IN_PROGRESS"

    prop_b = _CountingProposer(model_id="mock-q-think")
    exec_q = _CountingExecutor(model_id="mock-exec-q", degrade_raw_history_g2=True)
    with pytest.raises(ValueError, match="Incompatible checkpoint resume"):
        run_gi_v05_confirmatory_campaign(
            plan=plan,
            seeds=seeds,
            custody_dir=custody_dir,
            proposer_q_fast=MockLLMM5ProposerBackend(
                model_id="mock-q-fast", inject_malformed=True
            ),
            proposer_q_think=prop_b,
            proposer_g_fast=MockLLMM5ProposerBackend(model_id="mock-g-fast"),
            executor_q=exec_q,
            executor_g=AdaptiveNeutralMockBackend(
                model_id="mock-exec-g", degrade_raw_history_g2=True
            ),
            include_secondary_2x2=True,
            proposer_id="runner-cfg",
            resume=True,
        )
    assert prop_b.call_count == 0
    assert exec_q.call_count == 0

    # Also reject backend model_id drift on resume
    prop_b_drift = _CountingProposer(model_id="mock-q-think-v2")
    with pytest.raises(ValueError, match="Incompatible checkpoint resume"):
        run_gi_v05_confirmatory_campaign(
            plan=plan,
            seeds=seeds,
            custody_dir=custody_dir,
            proposer_q_fast=MockLLMM5ProposerBackend(
                model_id="mock-q-fast", inject_malformed=True
            ),
            proposer_q_think=prop_b_drift,
            executor_q=exec_q,
            executor_g=AdaptiveNeutralMockBackend(
                model_id="mock-exec-g", degrade_raw_history_g2=True
            ),
            include_secondary_2x2=False,
            proposer_id="runner-cfg",
            resume=True,
        )
    assert prop_b_drift.call_count == 0


def test_evaluator_rejects_duplicate_seeds_and_mismatched_frozen_live_holdout(
    tmp_path: Path,
) -> None:
    """Codex P1 regression: reject duplicated manifest seeds and live holdout mismatches."""

    plan = _load_plan()
    seeds = _four_balanced_seeds()
    custody_dir = tmp_path / "dup_seeds_bundle"
    run_gi_v05_confirmatory_campaign(
        plan=plan,
        seeds=seeds,
        custody_dir=custody_dir,
        proposer_q_fast=MockLLMM5ProposerBackend(model_id="mock-q-fast", inject_malformed=True),
        proposer_q_think=MockLLMM5ProposerBackend(model_id="mock-q-think"),
        executor_q=AdaptiveNeutralMockBackend(model_id="mock-exec-q", degrade_raw_history_g2=True),
        executor_g=AdaptiveNeutralMockBackend(model_id="mock-exec-g", degrade_raw_history_g2=True),
        proposer_id="runner-dup",
    )

    # 1. Duplicate the 4 seeds x10 to inflate N=40 and reseal custody checksums
    dup_dir = tmp_path / "dup_seeds_resealed"
    shutil.copytree(custody_dir, dup_dir)
    manifest_path = dup_dir / "gi-v05-confirmatory-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["seeds"] = seeds * 10
    manifest["seed_count"] = 40
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    write_custody_checksum_manifest(dup_dir)
    with pytest.raises(ValueError, match="duplicate seeds"):
        evaluate_gi_v05_confirmatory_bundle(dup_dir, acceptor_id="acceptor-dup", plan=plan)

    # 2. Frozen live plan requires exact preregistered holdout.seeds and planned_seed_count
    frozen_plan = copy.deepcopy(plan)
    frozen_plan["status"] = "frozen_preregistered"
    frozen_plan["planned_seed_count"] = 40
    frozen_plan["holdout"]["seeds"] = list(range(20270801, 20270841))
    with pytest.raises(ValueError, match="Live confirmatory evaluation blocked"):
        evaluate_gi_v05_confirmatory_bundle(
            custody_dir,
            acceptor_id="acceptor-live-check",
            plan=frozen_plan,
        )


def test_checkpoints_preserved_when_consolidation_write_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex P1 regression: OSError during consolidation preserves checkpoints for 0-call resume."""

    plan = _load_plan()
    seeds = _four_balanced_seeds()
    custody_dir = tmp_path / "crash_during_seal"

    orig_write_text = Path.write_text

    def _flaky_write_text(self: Path, data: str, *args: Any, **kwargs: Any) -> int:
        if self.name == "proposer-setup-receipts.jsonl":
            raise OSError("Simulated disk failure during receipt consolidation")
        return orig_write_text(self, data, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", _flaky_write_text)
    with pytest.raises(OSError, match="Simulated disk failure"):
        run_gi_v05_confirmatory_campaign(
            plan=plan,
            seeds=seeds,
            custody_dir=custody_dir,
            proposer_q_fast=MockLLMM5ProposerBackend(
                model_id="mock-q-fast", inject_malformed=True
            ),
            proposer_q_think=MockLLMM5ProposerBackend(model_id="mock-q-think"),
            executor_q=AdaptiveNeutralMockBackend(
                model_id="mock-exec-q", degrade_raw_history_g2=True
            ),
            executor_g=AdaptiveNeutralMockBackend(
                model_id="mock-exec-g", degrade_raw_history_g2=True
            ),
            proposer_id="runner-crash",
            resume=True,
        )

    # All 4 seed checkpoints + config must still exist, and bundle is not sealed yet
    ckpt_dir = custody_dir / "_checkpoints"
    assert ckpt_dir.is_dir()
    assert (ckpt_dir / "campaign_config.json").is_file()
    for s in seeds:
        assert (ckpt_dir / f"phase1_q_seed_{s}.json").is_file()
        assert (ckpt_dir / f"phase2_g_seed_{s}.json").is_file()
    assert not (custody_dir / "CUSTODY_SHA256SUMS.json").exists()

    # Restore write_text and resume: must seal with ZERO proposer or executor calls!
    monkeypatch.setattr(Path, "write_text", orig_write_text)
    prop_b = _CountingProposer(model_id="mock-q-think")
    exec_q = _CountingExecutor(model_id="mock-exec-q", degrade_raw_history_g2=True)
    resumed = run_gi_v05_confirmatory_campaign(
        plan=plan,
        seeds=seeds,
        custody_dir=custody_dir,
        proposer_q_fast=MockLLMM5ProposerBackend(model_id="mock-q-fast", inject_malformed=True),
        proposer_q_think=prop_b,
        executor_q=exec_q,
        executor_g=AdaptiveNeutralMockBackend(model_id="mock-exec-g", degrade_raw_history_g2=True),
        proposer_id="runner-crash",
        acceptor_id="acceptor-crash",
        resume=True,
    )
    assert resumed["status"] == "SEALED"
    assert resumed["custody_checksums_verified"] is True
    assert prop_b.call_count == 0
    assert exec_q.call_count == 0
    assert not ckpt_dir.exists()
    assert resumed["evaluation"]["audit_passed"] is True


def test_interrupted_checkpoint_cleanup_recovers_seal_with_zero_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex P2 regression: interrupted _checkpoints cleanup recovers cleanly with 0 calls."""

    plan = _load_plan()
    seeds = _four_balanced_seeds()
    custody_dir = tmp_path / "interrupted_cleanup"
    ckpt_dir = custody_dir / "_checkpoints"

    orig_rmtree = shutil.rmtree

    def _fail_ckpt_rmtree(path: Any, *args: Any, **kwargs: Any) -> None:
        if Path(path) == ckpt_dir:
            raise PermissionError("Simulated locked _checkpoints directory")
        orig_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", _fail_ckpt_rmtree)
    with pytest.raises(PermissionError, match="Simulated locked _checkpoints"):
        run_gi_v05_confirmatory_campaign(
            plan=plan,
            seeds=seeds,
            custody_dir=custody_dir,
            proposer_q_fast=MockLLMM5ProposerBackend(
                model_id="mock-q-fast", inject_malformed=True
            ),
            proposer_q_think=MockLLMM5ProposerBackend(model_id="mock-q-think"),
            executor_q=AdaptiveNeutralMockBackend(
                model_id="mock-exec-q", degrade_raw_history_g2=True
            ),
            executor_g=AdaptiveNeutralMockBackend(
                model_id="mock-exec-g", degrade_raw_history_g2=True
            ),
            proposer_id="runner-cleanup",
            resume=True,
        )

    assert (custody_dir / "CUSTODY_SHA256SUMS.json").is_file()
    assert ckpt_dir.is_dir()

    # Restore shutil.rmtree and resume: recovers seal and cleans _checkpoints with 0 calls
    monkeypatch.setattr(shutil, "rmtree", orig_rmtree)
    prop_b = _CountingProposer(model_id="mock-q-think")
    exec_q = _CountingExecutor(model_id="mock-exec-q", degrade_raw_history_g2=True)
    recovered = run_gi_v05_confirmatory_campaign(
        plan=plan,
        seeds=seeds,
        custody_dir=custody_dir,
        proposer_q_fast=MockLLMM5ProposerBackend(model_id="mock-q-fast", inject_malformed=True),
        proposer_q_think=prop_b,
        executor_q=exec_q,
        executor_g=AdaptiveNeutralMockBackend(model_id="mock-exec-g", degrade_raw_history_g2=True),
        proposer_id="runner-cleanup",
        acceptor_id="acceptor-cleanup",
        resume=True,
    )
    assert recovered["status"] == "SEALED"
    assert recovered["custody_checksums_verified"] is True
    assert prop_b.call_count == 0
    assert exec_q.call_count == 0
    assert not ckpt_dir.exists()
    assert recovered["evaluation"]["audit_passed"] is True


def test_s8_overlap_rejected_before_run_and_in_evaluator(tmp_path: Path) -> None:
    """Codex P2 regression: overlapping S8 seed is rejected pre-run and during evaluation."""

    plan = _load_plan()
    seeds = _four_balanced_seeds()

    # 1. Pre-run rejection with 0 model calls
    prop_b = _CountingProposer(model_id="mock-q-think")
    exec_q = _CountingExecutor(model_id="mock-exec-q", degrade_raw_history_g2=True)
    with pytest.raises(ValueError, match="overlaps with confirmatory holdout"):
        run_gi_v05_confirmatory_campaign(
            plan=plan,
            seeds=seeds,
            custody_dir=tmp_path / "s8_overlap_prerun",
            proposer_q_fast=MockLLMM5ProposerBackend(
                model_id="mock-q-fast", inject_malformed=True
            ),
            proposer_q_think=prop_b,
            executor_q=exec_q,
            executor_g=AdaptiveNeutralMockBackend(
                model_id="mock-exec-g", degrade_raw_history_g2=True
            ),
            include_s8=True,
            s8_seed=seeds[0],
            proposer_id="runner-s8",
        )
    assert prop_b.call_count == 0
    assert exec_q.call_count == 0

    # 2. Evaluator rejection when s8-characterization.json overlaps holdout seeds
    valid_dir = tmp_path / "s8_valid_then_tampered"
    run_gi_v05_confirmatory_campaign(
        plan=plan,
        seeds=seeds,
        custody_dir=valid_dir,
        proposer_q_fast=MockLLMM5ProposerBackend(model_id="mock-q-fast", inject_malformed=True),
        proposer_q_think=MockLLMM5ProposerBackend(model_id="mock-q-think"),
        executor_q=AdaptiveNeutralMockBackend(model_id="mock-exec-q", degrade_raw_history_g2=True),
        executor_g=AdaptiveNeutralMockBackend(model_id="mock-exec-g", degrade_raw_history_g2=True),
        include_s8=True,
        s8_seed=20270799,
        proposer_id="runner-s8-ok",
    )
    s8_path = valid_dir / "s8-characterization.json"
    s8_doc = json.loads(s8_path.read_text(encoding="utf-8"))
    s8_doc["s8_seed"] = seeds[0]
    s8_path.write_text(json.dumps(s8_doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    write_custody_checksum_manifest(valid_dir)
    with pytest.raises(ValueError, match="Disjoint S8 violation"):
        evaluate_gi_v05_confirmatory_bundle(valid_dir, acceptor_id="acceptor-s8", plan=plan)


def test_evaluator_rejects_receipts_from_undeclared_seeds(tmp_path: Path) -> None:
    """Codex P2 regression: out-of-holdout receipts cannot dilute malformed denominators."""

    plan = _load_plan()
    seeds = _four_balanced_seeds()
    custody_dir = tmp_path / "undeclared_seed_receipts"
    run_gi_v05_confirmatory_campaign(
        plan=plan,
        seeds=seeds,
        custody_dir=custody_dir,
        proposer_q_fast=MockLLMM5ProposerBackend(model_id="mock-q-fast", inject_malformed=True),
        proposer_q_think=MockLLMM5ProposerBackend(model_id="mock-q-think"),
        executor_q=AdaptiveNeutralMockBackend(model_id="mock-exec-q", degrade_raw_history_g2=True),
        executor_g=AdaptiveNeutralMockBackend(model_id="mock-exec-g", degrade_raw_history_g2=True),
        proposer_id="runner-undec",
    )

    trans_path = custody_dir / "receipts" / "transfer-receipts.jsonl"
    rows = [
        json.loads(line)
        for line in trans_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    extra = copy.deepcopy(next(r for r in rows if r["arm_id"] == "Dq"))
    extra["seed"] = 20270499  # Not in manifest.seeds
    rows.append(extra)
    trans_path.write_text(
        "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows),
        encoding="utf-8",
    )
    write_custody_checksum_manifest(custody_dir)

    with pytest.raises(ValueError, match="undeclared seed"):
        evaluate_gi_v05_confirmatory_bundle(custody_dir, acceptor_id="acceptor-undec", plan=plan)


# ---------------------------------------------------------------------------
# 7. PR #330: 3-Phase Model Batching Swap Count & claim_status Prefix Lock
# ---------------------------------------------------------------------------


class _TrackingProposer(MockLLMM5ProposerBackend):
    """Records model_id on every proposer call into a shared sequence log."""

    def __init__(
        self,
        *,
        model_id: str,
        call_log: list[str],
        inject_malformed: bool = False,
    ) -> None:
        super().__init__(model_id=model_id, inject_malformed=inject_malformed)
        self._call_log = call_log

    def propose(self, *, prompt: str, seed: int) -> LLMProposalCallResult:
        self._call_log.append(self.model_id)
        return super().propose(prompt=prompt, seed=seed)


class _TrackingExecutor(AdaptiveNeutralMockBackend):
    """Records model_id on every executor call into a shared sequence log."""

    def __init__(
        self,
        *,
        model_id: str,
        call_log: list[str],
        degrade_raw_history_g2: bool = True,
    ) -> None:
        super().__init__(model_id=model_id, degrade_raw_history_g2=degrade_raw_history_g2)
        self._call_log = call_log

    def complete(
        self,
        *,
        prompt: str,
        allowed_actions: tuple[str, ...],
        seed: int,
    ) -> LLMCallResult:
        self._call_log.append(self.model_id)
        return super().complete(prompt=prompt, allowed_actions=allowed_actions, seed=seed)


def _count_model_transitions(seq: list[str]) -> tuple[int, list[str]]:
    """Return (transition_count, collapsed_run_order) for a sequence of model_ids."""

    collapsed: list[str] = []
    for m in seq:
        if not collapsed or collapsed[-1] != m:
            collapsed.append(m)
    return max(0, len(collapsed) - 1), collapsed


def test_three_phase_model_batching_minimizes_model_swaps(tmp_path: Path) -> None:
    """3-phase batching executes exactly 1 swap (core) and 2 swaps (with 2x2) incl. S8+fragility."""

    plan = _load_plan()
    seeds = _four_balanced_seeds()

    # Case 1: Core + fragility + S8 (no 2x2) -> EXACTLY 1 model transition (Q -> G)
    log_core: list[str] = []
    res_core = run_gi_v05_confirmatory_campaign(
        plan=plan,
        seeds=seeds,
        custody_dir=tmp_path / "batch_core",
        proposer_q_fast=_TrackingProposer(model_id="Q", call_log=log_core, inject_malformed=True),
        proposer_q_think=_TrackingProposer(model_id="Q", call_log=log_core),
        executor_q=_TrackingExecutor(model_id="Q", call_log=log_core),
        executor_g=_TrackingExecutor(model_id="G", call_log=log_core),
        include_fragility=True,
        include_secondary_2x2=False,
        include_s8=True,
        s8_seed=20270799,
        proposer_id="runner-batch-core",
        acceptor_id="acceptor-batch-core",
    )
    assert res_core["status"] == "SEALED"
    assert res_core["evaluation"]["audit_passed"] is True
    swaps_core, runs_core = _count_model_transitions(log_core)
    assert swaps_core == 1
    assert runs_core == ["Q", "G"]

    # Case 2: Core + fragility + S8 + secondary 2x2 -> EXACTLY 2 transitions (Q -> G -> Q)
    log_2x2: list[str] = []
    res_2x2 = run_gi_v05_confirmatory_campaign(
        plan=plan,
        seeds=seeds,
        custody_dir=tmp_path / "batch_2x2",
        proposer_q_fast=_TrackingProposer(model_id="Q", call_log=log_2x2, inject_malformed=True),
        proposer_q_think=_TrackingProposer(model_id="Q", call_log=log_2x2),
        proposer_g_fast=_TrackingProposer(model_id="G", call_log=log_2x2),
        executor_q=_TrackingExecutor(model_id="Q", call_log=log_2x2),
        executor_g=_TrackingExecutor(model_id="G", call_log=log_2x2),
        include_fragility=True,
        include_secondary_2x2=True,
        include_s8=True,
        s8_seed=20270799,
        proposer_id="runner-batch-2x2",
        acceptor_id="acceptor-batch-2x2",
    )
    assert res_2x2["status"] == "SEALED"
    assert res_2x2["evaluation"]["audit_passed"] is True
    swaps_2x2, runs_2x2 = _count_model_transitions(log_2x2)
    assert swaps_2x2 == 2
    assert runs_2x2 == ["Q", "G", "Q"]


def test_evaluator_claim_status_preregistered_prefix_enforces_live_lock(tmp_path: Path) -> None:
    """Evaluator enforces live lock for claim_status='gi_v05_confirmatory_live_preregistered'."""

    draft_plan = _load_plan()
    seeds = _four_balanced_seeds()
    custody_dir = tmp_path / "live_prefix_lock"
    run_gi_v05_confirmatory_campaign(
        plan=draft_plan,
        seeds=seeds,
        custody_dir=custody_dir,
        proposer_q_fast=MockLLMM5ProposerBackend(model_id="mock-q-fast", inject_malformed=True),
        proposer_q_think=MockLLMM5ProposerBackend(model_id="mock-q-think"),
        executor_q=AdaptiveNeutralMockBackend(model_id="mock-exec-q", degrade_raw_history_g2=True),
        executor_g=AdaptiveNeutralMockBackend(model_id="mock-exec-g", degrade_raw_history_g2=True),
        proposer_id="runner-prefix",
    )

    # Mutate claim_status to the live CLI prefix and reseal custody checksums
    m_path = custody_dir / "gi-v05-confirmatory-manifest.json"
    manifest = json.loads(m_path.read_text(encoding="utf-8"))
    manifest["claim_status"] = "gi_v05_confirmatory_live_preregistered"
    m_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    write_custody_checksum_manifest(custody_dir)

    # Against draft plan -> blocked because plan is not frozen_preregistered
    with pytest.raises(ValueError, match="Live confirmatory run blocked"):
        evaluate_gi_v05_confirmatory_bundle(
            custody_dir,
            acceptor_id="acceptor-prefix-draft",
            plan=draft_plan,
        )

    # Against real frozen 40-seed plan -> blocked because 4 seeds != 40 holdout.seeds
    with pytest.raises(ValueError, match="Live confirmatory evaluation blocked"):
        evaluate_gi_v05_confirmatory_bundle(
            custody_dir,
            acceptor_id="acceptor-prefix-frozen",
            plan=_load_repo_plan(),
        )


def test_legacy_seed_checkpoints_rejected_on_resume_with_zero_calls(tmp_path: Path) -> None:
    """Codex P2 regression: legacy seed_*.json checkpoints fail closed on resume with 0 calls."""

    plan = _load_plan()
    seeds = _four_balanced_seeds()
    custody_dir = tmp_path / "legacy_ckpt_dir"
    ckpt_dir = custody_dir / "_checkpoints"
    ckpt_dir.mkdir(parents=True, exist_ok=True)
    # Seed a legacy single-file checkpoint as produced by the pre-batching runner
    (ckpt_dir / f"seed_{seeds[0]}.json").write_text(
        json.dumps({"seed": seeds[0]}),
        encoding="utf-8",
    )

    prop_b = _CountingProposer(model_id="mock-q-think")
    exec_q = _CountingExecutor(model_id="mock-exec-q", degrade_raw_history_g2=True)
    with pytest.raises(ValueError, match="legacy single-file"):
        run_gi_v05_confirmatory_campaign(
            plan=plan,
            seeds=seeds,
            custody_dir=custody_dir,
            proposer_q_fast=MockLLMM5ProposerBackend(
                model_id="mock-q-fast", inject_malformed=True
            ),
            proposer_q_think=prop_b,
            executor_q=exec_q,
            executor_g=AdaptiveNeutralMockBackend(
                model_id="mock-exec-g", degrade_raw_history_g2=True
            ),
            proposer_id="runner-legacy",
            resume=True,
        )
    assert prop_b.call_count == 0
    assert exec_q.call_count == 0


def test_interrupted_s8_g_resumes_with_positive_max_seeds_this_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex P2 regression: interrupted S8_G resumes cleanly with max_seeds_this_run=1."""

    import resonance_world.experimental_runtime.gi_v05_confirmatory as conf_mod

    plan = _load_plan()
    seeds = _four_balanced_seeds()
    custody_dir = tmp_path / "interrupted_s8_g"

    orig_run_s8 = conf_mod._run_s8_single_model

    def _fail_s8_g(*, label: str, **kwargs: Any) -> dict[str, Any]:
        if label == "G":
            raise RuntimeError("Simulated interruption during S8_G")
        return orig_run_s8(label=label, **kwargs)

    monkeypatch.setattr(conf_mod, "_run_s8_single_model", _fail_s8_g)
    with pytest.raises(RuntimeError, match="Simulated interruption during S8_G"):
        run_gi_v05_confirmatory_campaign(
            plan=plan,
            seeds=seeds,
            custody_dir=custody_dir,
            proposer_q_fast=MockLLMM5ProposerBackend(
                model_id="mock-q-fast", inject_malformed=True
            ),
            proposer_q_think=MockLLMM5ProposerBackend(model_id="mock-q-think"),
            executor_q=AdaptiveNeutralMockBackend(
                model_id="mock-exec-q", degrade_raw_history_g2=True
            ),
            executor_g=AdaptiveNeutralMockBackend(
                model_id="mock-exec-g", degrade_raw_history_g2=True
            ),
            include_s8=True,
            s8_seed=20270799,
            proposer_id="runner-s8-resume",
            resume=True,
        )

    ckpt_dir = custody_dir / "_checkpoints"
    assert (ckpt_dir / "s8_q.json").is_file()
    assert not (ckpt_dir / "s8_g.json").exists()
    for s in seeds:
        assert (ckpt_dir / f"phase1_q_seed_{s}.json").is_file()
        assert (ckpt_dir / f"phase2_g_seed_{s}.json").is_file()

    # Restore S8 and resume with max_seeds_this_run=1: must complete S8_G & seal with 0 seed reruns
    monkeypatch.setattr(conf_mod, "_run_s8_single_model", orig_run_s8)
    prop_b = _CountingProposer(model_id="mock-q-think")
    exec_q = _CountingExecutor(model_id="mock-exec-q", degrade_raw_history_g2=True)
    resumed = run_gi_v05_confirmatory_campaign(
        plan=plan,
        seeds=seeds,
        custody_dir=custody_dir,
        proposer_q_fast=MockLLMM5ProposerBackend(model_id="mock-q-fast", inject_malformed=True),
        proposer_q_think=prop_b,
        executor_q=exec_q,
        executor_g=AdaptiveNeutralMockBackend(model_id="mock-exec-g", degrade_raw_history_g2=True),
        include_s8=True,
        s8_seed=20270799,
        proposer_id="runner-s8-resume",
        acceptor_id="acceptor-s8-resume",
        resume=True,
        max_seeds_this_run=1,
    )
    assert resumed["status"] == "SEALED"
    assert resumed["custody_checksums_verified"] is True
    assert prop_b.call_count == 0
    assert exec_q.call_count == 0
    assert (custody_dir / "s8-characterization.json").is_file()
    assert resumed["evaluation"]["audit_passed"] is True


def test_deterministic_custody_archive_sha256_matches_and_evaluates(tmp_path: Path) -> None:
    """PR #331 regression: primary & secondary .tar.gz archives are byte-identical and evaluable."""

    import os

    from resonance_world.experimental_runtime.gi_v05_confirmatory import _export_custody_archive

    plan = _load_plan()
    seeds = _four_balanced_seeds()
    custody_dir = tmp_path / "det_gzip_bundle"
    primary_archive_dir = tmp_path / "primary_archives"
    secondary_archive_dir = tmp_path / "secondary_archives"

    result = run_gi_v05_confirmatory_campaign(
        plan=plan,
        seeds=seeds,
        custody_dir=custody_dir,
        archive_dir=primary_archive_dir,
        secondary_archive_dir=secondary_archive_dir,
        proposer_q_fast=MockLLMM5ProposerBackend(model_id="mock-q-fast", inject_malformed=True),
        proposer_q_think=MockLLMM5ProposerBackend(model_id="mock-q-think"),
        executor_q=AdaptiveNeutralMockBackend(model_id="mock-exec-q", degrade_raw_history_g2=True),
        executor_g=AdaptiveNeutralMockBackend(model_id="mock-exec-g", degrade_raw_history_g2=True),
        proposer_id="runner-det-gzip",
        acceptor_id="acceptor-det-gzip-live",
    )

    assert result["status"] == "SEALED"
    primary_info = result["archives"]["primary"]
    secondary_info = result["archives"]["secondary"]
    assert primary_info["sha256"] == secondary_info["sha256"]
    assert primary_info["size_bytes"] == secondary_info["size_bytes"]

    # Mutate file mtimes and re-export directly: archive SHA-256 must remain byte-identical
    for item in custody_dir.rglob("*"):
        if item.is_file():
            os.utime(item, (1700000000, 1700000123))
    third_info = _export_custody_archive(
        custody_dir, tmp_path / "third_archives", f"{custody_dir.name}.tar.gz"
    )
    assert third_info["sha256"] == primary_info["sha256"]
    assert Path(third_info["path"]).read_bytes()[4:8] == b"\x00\x00\x00\x00"

    # Independent cleanroom evaluation directly from the deterministic secondary archive
    cleanroom_eval = evaluate_gi_v05_confirmatory_bundle(
        Path(secondary_info["path"]),
        acceptor_id="acceptor-det-gzip-cleanroom",
        plan=plan,
    )
    assert cleanroom_eval["audit_passed"] is True
    assert cleanroom_eval["bundle_sha256"] == result["bundle_sha256"]



