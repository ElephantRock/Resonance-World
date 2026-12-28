"""Independent §7 ERL Judge CLI for GI-v0.4 confirmatory promotion & registry verification.

Verifies append-only hash-chain integrity of ``configs/mechanism-registry-v0.1.json``
(``--verify-only``) or executes an independent authority-separated review
(``proposer_id != acceptor_id``) of a sealed ``gi-v04-confirmatory-evaluation.json``
artifact before appending a promotion or rejection event (``--apply``).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from resonance_world.experimental_runtime.mechanism_registry import (
    apply_review_to_registry_file,
    verify_registry_integrity,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REGISTRY = REPO_ROOT / "configs" / "mechanism-registry-v0.1.json"
DEFAULT_PLAN = REPO_ROOT / "configs" / "gi-v04-confirmatory-plan.json"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Independent §7 ERL Judge & Mechanism Registry Verifier."
    )
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--node-id", default="gi_v04_m5_abstract_principles")
    parser.add_argument("--plan", type=Path, default=DEFAULT_PLAN)
    parser.add_argument("--expected-plan-sha256", default="")
    parser.add_argument("--evaluation", type=Path, default=None)
    parser.add_argument("--run-summary", type=Path, default=None)
    parser.add_argument("--acceptor-id", default="independent_erl_judge")
    parser.add_argument("--review-record", default="")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Append the signed hash-chained review event to --registry.",
    )
    args = parser.parse_args(argv)

    if not args.registry.is_file():
        print(f"ERROR: registry file not found: {args.registry}", file=sys.stderr)
        return 2

    if args.verify_only:
        data = json.loads(args.registry.read_text(encoding="utf-8"))
        ver = verify_registry_integrity(data)
        print(json.dumps(ver, indent=2, sort_keys=True))
        return 0 if ver["verified"] else 1

    if args.evaluation is None or not args.evaluation.is_file():
        print("ERROR: --evaluation path is required when not using --verify-only", file=sys.stderr)
        return 2
    if not args.review_record.strip():
        print("ERROR: --review-record (PR/commit/memo reference) is required", file=sys.stderr)
        return 2

    review = apply_review_to_registry_file(
        registry_path=args.registry,
        node_id=args.node_id,
        plan_path=args.plan,
        evaluation_path=args.evaluation,
        run_summary_path=args.run_summary,
        acceptor_id=args.acceptor_id,
        review_commit_or_record=args.review_record.strip(),
        expected_plan_sha256=args.expected_plan_sha256 or None,
        apply=args.apply,
    )
    compact = {
        "applied": bool(args.apply),
        "audit_passed": review["audit_passed"],
        "audit_failures": review["audit_failures"],
        "verdict": review["verdict"],
        "from_status": review["from_status"],
        "to_status": review["to_status"],
        "highest_supported_scope": review["highest_supported_scope"],
        "failed_boundaries": review["failed_boundaries"],
        "event_sha256": review["event"]["event_sha256"],
        "registry_verified": review["post_registry_verification"]["verified"],
    }
    print(json.dumps(compact, indent=2, sort_keys=True))
    return 0 if review["audit_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
