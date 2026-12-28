"""CLI runner for the GI-v0.4 Confirmatory Campaign (§8 + Track A + Track B + Evaluation).

Reads the frozen preregistration plan (``configs/gi-v04-confirmatory-plan.json``),
optionally checks its SHA-256 against ``--expected-plan-sha256``, runs the requested
stages sequentially, seals custody bundles with clean-room ``python -B`` restore
verification, and computes exact confirmatory statistics under Option A.

Zero private paths or credentials are hardcoded; supply ``--endpoint`` and optional
``--secondary-archive-dir`` via CLI flags or environment variables.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from resonance_world.experimental_runtime.gi_v04_confirmatory import (
    make_offline_mock_backend_factory,
    run_confirmatory_campaign,
    sha256_file,
)
from resonance_world.experimental_runtime.gi_v04_transfer import (
    GIV04LLMBackend,
    OpenAICompatTransferBackend,
)

DEFAULT_PLAN_PATH = (
    Path(__file__).resolve().parents[1] / "configs" / "gi-v04-confirmatory-plan.json"
)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run or verify the GI-v0.4 Confirmatory Campaign."
    )
    parser.add_argument(
        "--mode",
        choices=("offline-mock", "live"),
        required=True,
        help="Use offline-mock for zero-GPU dry-run or live for OpenAI-compatible server.",
    )
    parser.add_argument(
        "--plan",
        type=Path,
        default=DEFAULT_PLAN_PATH,
        help="Path to frozen configs/gi-v04-confirmatory-plan.json.",
    )
    parser.add_argument(
        "--expected-plan-sha256",
        default="",
        help="Optional frozen SHA-256 of the plan JSON; fails closed on mismatch.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="Root custody directory for confirmatory bundles and evaluation output.",
    )
    parser.add_argument(
        "--archive-dir",
        type=Path,
        default=None,
        help="Primary tar.gz archive directory (defaults to <output-dir>/archives).",
    )
    parser.add_argument(
        "--secondary-archive-dir",
        type=Path,
        default=(
            Path(os.environ["GI_V04_SECONDARY_ARCHIVE_DIR"])
            if os.environ.get("GI_V04_SECONDARY_ARCHIVE_DIR")
            else None
        ),
        help="Optional external secondary archive directory (or set GI_V04_SECONDARY_ARCHIVE_DIR).",
    )
    parser.add_argument(
        "--stages",
        default="s8,track_a,track_b,evaluate",
        help="Comma-separated stages from: s8, track_a, track_b, evaluate.",
    )
    parser.add_argument(
        "--endpoint",
        default=os.environ.get("GI_V04_LLM_ENDPOINT", ""),
        help="OpenAI-compatible chat completions URL for --mode live.",
    )
    parser.add_argument("--timeout-sec", type=float, default=240.0)
    parser.add_argument("--max-tokens", type=int, default=64)
    parser.add_argument("--bootstrap-resamples", type=int, default=10000)
    parser.add_argument("--skip-clean-room-restore", action="store_true")
    args = parser.parse_args(argv)

    if not args.plan.is_file():
        print(f"ERROR: plan file not found: {args.plan}", file=sys.stderr)
        return 2

    actual_sha = sha256_file(args.plan)
    if args.expected_plan_sha256 and actual_sha != args.expected_plan_sha256.strip().lower():
        print(
            f"ERROR: plan SHA-256 mismatch: actual={actual_sha} "
            f"expected={args.expected_plan_sha256}",
            file=sys.stderr,
        )
        return 2

    stages = tuple(s.strip() for s in args.stages.split(",") if s.strip())
    valid_stages = {"s8", "track_a", "track_b", "evaluate"}
    invalid = [s for s in stages if s not in valid_stages]
    if invalid:
        print(f"ERROR: unsupported stages: {invalid}", file=sys.stderr)
        return 2

    if args.mode == "offline-mock":
        backend_factory = make_offline_mock_backend_factory()
        claim_status = "offline_mock_dry_run_only"
    else:
        if not args.endpoint and any(s in stages for s in ("s8", "track_a", "track_b")):
            print(
                "ERROR: --endpoint (or GI_V04_LLM_ENDPOINT) is required for live execution.",
                file=sys.stderr,
            )
            return 2

        def _live_factory(_family: str, model_id: str, _stage: str) -> GIV04LLMBackend:
            return OpenAICompatTransferBackend(
                endpoint=args.endpoint,
                model_id=model_id,
                timeout_sec=args.timeout_sec,
                max_tokens=args.max_tokens,
                disable_thinking=True,
            )

        backend_factory = _live_factory
        claim_status = "candidate_confirmatory_pending_independent_review"

    summary = run_confirmatory_campaign(
        plan_path=args.plan,
        output_root=args.output_dir,
        backend_factory=backend_factory,
        archive_dir=args.archive_dir,
        secondary_archive_dir=args.secondary_archive_dir,
        stages=stages,
        bootstrap_resamples=args.bootstrap_resamples,
        run_clean_room_restore=not args.skip_clean_room_restore,
        claim_status=claim_status,
    )

    compact: dict[str, object] = {
        "plan_id": summary["plan_id"],
        "plan_sha256": summary["plan_sha256"],
        "stages": summary["stages"],
        "anchors_verified": len(summary["custody_anchors"]),
    }
    if summary["evaluation"] is not None:
        compact["claim_status"] = summary["evaluation"]["claim_status"]
        compact["candidate_registry_transition"] = summary["evaluation"][
            "candidate_registry_transition"
        ]
        compact["decisions_by_model"] = summary["evaluation"]["decisions_by_model"]
    print(json.dumps(compact, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
