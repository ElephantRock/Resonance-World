"""CLI for the GI-v0.5 Selective Confirmatory Runner & Independent Evaluator.

Supports three modes:
1. ``--mode offline-mock``: Full zero-GPU synthetic dry-run (extraction -> transfer ->
   custody sealing -> optional archiving -> independent evaluation).
2. ``--mode live``: Fail-closed lock (exit code 2) until ``plan["status"] ==
   "frozen_preregistered"``, ``len(holdout.seeds) == planned_seed_count``, no seed falls
   in ``excluded_ranges_inclusive``, and seeds are balanced across the 4 law indices.
3. ``--evaluate-only <bundle_or_archive>``: Independent tamper-proof rescore from raw
   receipts enforcing ``acceptor_id != proposer_id``.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC_DIR = str(REPO_ROOT / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from resonance_world.experimental_runtime.gi_v04_transfer import (  # noqa: E402
    OpenAICompatTransferBackend,
)
from resonance_world.experimental_runtime.gi_v05_arena import (  # noqa: E402
    AdaptiveNeutralMockBackend,
)
from resonance_world.experimental_runtime.gi_v05_confirmatory import (  # noqa: E402
    evaluate_gi_v05_confirmatory_bundle,
    run_gi_v05_confirmatory_campaign,
    sha256_file,
    validate_confirmatory_plan_for_live,
)
from resonance_world.experimental_runtime.gi_v05_llm_m5 import (  # noqa: E402
    DeterministicCeilingM5ProposerBackend,
    MockLLMM5ProposerBackend,
    OpenAICompatM5ProposerBackend,
)

DEFAULT_PLAN_PATH = REPO_ROOT / "configs" / "gi-v05-confirmatory-plan.json"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run or independently evaluate the GI-v0.5 Track A Confirmatory Campaign."
    )
    parser.add_argument(
        "--mode",
        choices=("offline-mock", "live"),
        default=None,
        help="Execution mode (required unless --evaluate-only is specified).",
    )
    parser.add_argument(
        "--evaluate-only",
        type=Path,
        default=None,
        help="Path to a sealed custody directory or .tar.gz archive to rescore independently.",
    )
    parser.add_argument("--plan", type=Path, default=DEFAULT_PLAN_PATH)
    parser.add_argument("--expected-plan-sha256", default="")
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--archive-dir", type=Path, default=None)
    parser.add_argument("--secondary-archive-dir", type=Path, default=None)
    parser.add_argument(
        "--seeds",
        default="",
        help="Comma-separated synthetic seeds for --mode offline-mock (default: 4 balanced seeds).",
    )
    parser.add_argument("--include-fragility", action="store_true")
    parser.add_argument("--include-secondary-2x2", action="store_true")
    parser.add_argument("--include-s8", action="store_true")
    parser.add_argument("--no-resume", action="store_true")
    parser.add_argument("--max-seeds-this-run", type=int, default=None)
    parser.add_argument("--proposer-id", default="gi-v05-confirmatory-runner")
    parser.add_argument("--acceptor-id", default="gi-v05-independent-acceptor")
    parser.add_argument("--endpoint", default=os.environ.get("GI_V05_LLM_ENDPOINT", ""))
    parser.add_argument("--timeout-sec", type=float, default=300.0)
    args = parser.parse_args(argv)

    # Mode 3: --evaluate-only
    if args.evaluate_only is not None:
        plan_override = None
        if args.plan is not None and args.plan.is_file() and args.expected_plan_sha256:
            actual_sha = sha256_file(args.plan)
            if actual_sha != args.expected_plan_sha256.strip().lower():
                print(
                    f"ERROR: plan SHA-256 mismatch: actual={actual_sha} "
                    f"expected={args.expected_plan_sha256}",
                    file=sys.stderr,
                )
                return 2
            plan_override = json.loads(args.plan.read_text(encoding="utf-8"))
        try:
            eval_res = evaluate_gi_v05_confirmatory_bundle(
                args.evaluate_only,
                acceptor_id=args.acceptor_id,
                plan=plan_override,
            )
        except ValueError as exc:
            print(json.dumps({"audit_passed": False, "error": str(exc)}, indent=2))
            return 2
        print(json.dumps(eval_res, indent=2, sort_keys=True))
        return 0

    if args.mode is None:
        print(
            "ERROR: either --mode {offline-mock,live} or --evaluate-only is required.",
            file=sys.stderr,
        )
        return 2
    if args.output_dir is None:
        print("ERROR: --output-dir is required for campaign execution.", file=sys.stderr)
        return 2
    if not args.plan.is_file():
        print(f"ERROR: plan file not found: {args.plan}", file=sys.stderr)
        return 2

    actual_plan_sha = sha256_file(args.plan)
    if args.expected_plan_sha256 and actual_plan_sha != args.expected_plan_sha256.strip().lower():
        print(
            f"ERROR: plan SHA-256 mismatch: actual={actual_plan_sha} "
            f"expected={args.expected_plan_sha256}",
            file=sys.stderr,
        )
        return 2

    plan_doc = json.loads(args.plan.read_text(encoding="utf-8"))

    if args.mode == "live":
        try:
            validate_confirmatory_plan_for_live(plan_doc)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        if not args.endpoint:
            print(
                "ERROR: --endpoint (or GI_V05_LLM_ENDPOINT) is required for --mode live.",
                file=sys.stderr,
            )
            return 2
        seeds = [int(s) for s in plan_doc["holdout"]["seeds"]]
        exec_cfg = plan_doc["executor"]
        ctrl_cfg = plan_doc["controls"]
        q_model = str(exec_cfg["Q"])
        g_model = str(exec_cfg["G"])
        prop_max_tokens = int(ctrl_cfg.get("proposer_max_tokens", 4096))
        exec_max_tokens = int(exec_cfg.get("max_tokens", 64))

        proposer_q_fast = OpenAICompatM5ProposerBackend(
            endpoint=args.endpoint,
            model_id=q_model,
            timeout_sec=args.timeout_sec,
            max_tokens=prop_max_tokens,
            disable_thinking=True,
        )
        proposer_q_think = OpenAICompatM5ProposerBackend(
            endpoint=args.endpoint,
            model_id=q_model,
            timeout_sec=args.timeout_sec,
            max_tokens=prop_max_tokens,
            disable_thinking=False,
        )
        proposer_g_fast = (
            OpenAICompatM5ProposerBackend(
                endpoint=args.endpoint,
                model_id=g_model,
                timeout_sec=args.timeout_sec,
                max_tokens=prop_max_tokens,
                disable_thinking=True,
            )
            if args.include_secondary_2x2
            else None
        )
        executor_q = OpenAICompatTransferBackend(
            endpoint=args.endpoint,
            model_id=q_model,
            timeout_sec=args.timeout_sec,
            max_tokens=exec_max_tokens,
            disable_thinking=True,
        )
        executor_g = OpenAICompatTransferBackend(
            endpoint=args.endpoint,
            model_id=g_model,
            timeout_sec=args.timeout_sec,
            max_tokens=exec_max_tokens,
            disable_thinking=True,
        )
        claim_status = "gi_v05_confirmatory_live_preregistered"
    else:
        if args.seeds.strip():
            seeds = [int(s.strip()) for s in args.seeds.split(",") if s.strip()]
        else:
            seeds = [20270901, 20270902, 20270903, 20270904]
        proposer_q_fast = MockLLMM5ProposerBackend(
            model_id="mock-q-fast",
            inject_malformed=True,
        )
        proposer_q_think = MockLLMM5ProposerBackend(model_id="mock-q-think")
        proposer_g_fast = (
            MockLLMM5ProposerBackend(model_id="mock-g-fast")
            if args.include_secondary_2x2
            else None
        )
        executor_q = AdaptiveNeutralMockBackend(
            model_id="mock-exec-q",
            degrade_raw_history_g2=True,
        )
        executor_g = AdaptiveNeutralMockBackend(
            model_id="mock-exec-g",
            degrade_raw_history_g2=True,
        )
        claim_status = "gi_v05_confirmatory_offline_mock_only"
        plan_doc = {**plan_doc, "status": "offline_mock_dry_run"}

    res = run_gi_v05_confirmatory_campaign(
        plan=plan_doc,
        seeds=seeds,
        custody_dir=args.output_dir,
        proposer_q_fast=proposer_q_fast,
        proposer_q_think=proposer_q_think,
        proposer_c_ceiling=DeterministicCeilingM5ProposerBackend(normalize_excluded_if=True),
        proposer_g_fast=proposer_g_fast,
        executor_q=executor_q,
        executor_g=executor_g,
        include_fragility=args.include_fragility,
        include_secondary_2x2=args.include_secondary_2x2,
        include_s8=args.include_s8,
        proposer_id=args.proposer_id,
        acceptor_id=args.acceptor_id if args.max_seeds_this_run is None else None,
        archive_dir=args.archive_dir,
        secondary_archive_dir=args.secondary_archive_dir,
        claim_status=claim_status,
        resume=not args.no_resume,
        max_seeds_this_run=args.max_seeds_this_run,
    )
    print(json.dumps(res, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
