"""CLI runner for the GI-v0.5 Exploratory Pilot (C > 0, RB >= 0, Placebo, Bursty H4).

Supports ``--mode offline-mock`` (zero GPU) and ``--mode live`` (OpenAI-compatible
local/remote endpoint) with neutral or semantic action spaces, RW-IDEA-001 proposer
calibration & precedent gating, RW-IDEA-002 balanced cross-domain placebo & dual-reported
sample fragility, bursty-noise H4 adaptation, and full ``raw_text`` custody sealing.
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
    run_gi_v05_pilot_suite,
)
from resonance_world.experimental_runtime.gi_v05_llm_m5 import (  # noqa: E402
    DeterministicCeilingM5ProposerBackend,
    M5ProposerBackend,
    MockLLMM5ProposerBackend,
    OpenAICompatM5ProposerBackend,
)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run GI-v0.5 Pilot (C > 0 M5 induction, Placebo, Fragility, RB & Bursty H4)."
    )
    parser.add_argument("--mode", choices=("offline-mock", "live"), required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--action-mode", choices=("neutral", "semantic"), default="neutral")
    parser.add_argument("--seeds", default="20270401,20270402,20270403")
    parser.add_argument("--polarities", default="normal,inverted")
    parser.add_argument("--reasoning-budgets", default="0")
    parser.add_argument("--falsification-threshold", type=int, default=2)
    parser.add_argument("--max-induction-failure-rate", type=float, default=0.20)
    parser.add_argument("--max-breakeven-malformed-rate", type=float, default=0.10)
    parser.add_argument("--no-calibration-gate", action="store_true")
    parser.add_argument("--no-blind-order-and-refs", action="store_true")
    parser.add_argument(
        "--proposer-mode",
        choices=("llm", "deterministic-ceiling", "load-frozen-books"),
        default="llm",
    )
    parser.add_argument("--load-m5-books-from", type=Path, default=None)
    parser.add_argument("--expected-books-sha256", default=None)
    parser.add_argument("--proposer-enable-thinking", action="store_true")
    parser.add_argument("--proposer-max-tokens", type=int, default=4096)
    parser.add_argument("--skip-fragility", action="store_true")
    parser.add_argument("--skip-adaptation", action="store_true")
    parser.add_argument("--endpoint", default=os.environ.get("GI_V05_LLM_ENDPOINT", ""))
    parser.add_argument("--model-id", default="gemma-4-12b-it")
    parser.add_argument("--proposer-model-id", default="")
    parser.add_argument("--timeout-sec", type=float, default=240.0)
    args = parser.parse_args(argv)

    if args.proposer_mode == "load-frozen-books" and args.load_m5_books_from is None:
        print(
            "ERROR: --load-m5-books-from is required when --proposer-mode load-frozen-books.",
            file=sys.stderr,
        )
        return 2

    seeds = tuple(int(s.strip()) for s in args.seeds.split(",") if s.strip())
    polarities = tuple(p.strip() for p in args.polarities.split(",") if p.strip())
    rbs = tuple(int(r.strip()) for r in args.reasoning_budgets.split(",") if r.strip())

    proposer: M5ProposerBackend
    if args.mode == "offline-mock":
        if args.proposer_mode == "deterministic-ceiling":
            proposer = DeterministicCeilingM5ProposerBackend()
        else:
            proposer = MockLLMM5ProposerBackend(model_id="mock-proposer-v05")
        executor = AdaptiveNeutralMockBackend(
            model_id="mock-executor-v05",
            degrade_raw_history_g2=True,
        )
        claim_status = "gi_v05_offline_mock_only"
    else:
        if not args.endpoint:
            print(
                "ERROR: --endpoint (or GI_V05_LLM_ENDPOINT) is required for --mode live.",
                file=sys.stderr,
            )
            return 2
        if args.proposer_mode == "deterministic-ceiling":
            proposer = DeterministicCeilingM5ProposerBackend()
        else:
            prop_mid = args.proposer_model_id.strip() or args.model_id
            proposer = OpenAICompatM5ProposerBackend(
                endpoint=args.endpoint,
                model_id=prop_mid,
                timeout_sec=args.timeout_sec,
                max_tokens=int(args.proposer_max_tokens),
                disable_thinking=not args.proposer_enable_thinking,
            )
        executor = OpenAICompatTransferBackend(
            endpoint=args.endpoint,
            model_id=args.model_id,
            timeout_sec=args.timeout_sec,
            max_tokens=64,
            disable_thinking=True,
        )
        claim_status = "gi_v05_exploratory_live_pilot_only"

    summary = run_gi_v05_pilot_suite(
        seeds=seeds,
        polarities=polarities,
        action_mode=args.action_mode,
        reasoning_budgets=rbs,
        proposer_backend=proposer,
        executor_backend=executor,
        require_calibration_fields=not args.no_calibration_gate,
        blind_order_and_refs=not args.no_blind_order_and_refs,
        frozen_m5_books_path=args.load_m5_books_from,
        expected_books_sha256=args.expected_books_sha256,
        include_fragility_probe=not args.skip_fragility,
        include_adaptation=not args.skip_adaptation,
        falsification_threshold=args.falsification_threshold,
        max_induction_failure_rate=args.max_induction_failure_rate,
        max_breakeven_malformed_rate=args.max_breakeven_malformed_rate,
        custody_dir=args.output_dir,
        claim_status=claim_status,
    )
    compact = {
        "schema": summary["schema"],
        "status": summary["status"],
        "induction_gate_aborted": summary["induction_gate_aborted"],
        "claim_status": summary["claim_status"],
        "action_mode": summary["action_mode"],
        "parser_version": summary["parser_version"],
        "blind_order_and_refs": summary.get("blind_order_and_refs"),
        "m5_book_source": summary.get("m5_book_source"),
        "loaded_books_sha256": summary.get("loaded_books_sha256"),
        "books_sha256_verified_against_anchor": summary.get("books_sha256_verified_against_anchor"),
        "placebo_balance_all_passed": summary["placebo_balance_all_passed"],
        "setup_cost_summary": summary["setup_cost_summary"],
        "contrasts_by_rb": {
            k: v["contrasts_g2"] for k, v in summary["transfer_by_reasoning_budget"].items()
        },
        "adaptation_v05_summary": summary["adaptation_v05_summary"],
        "custody_checksums_verified": summary.get("custody_checksums_verified"),
        "bundle_sha256": summary.get("bundle_sha256"),
    }
    print(json.dumps(compact, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
