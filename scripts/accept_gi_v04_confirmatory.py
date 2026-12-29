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

REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC_DIR = str(REPO_ROOT / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from resonance_world.experimental_runtime.independent_confirmatory_audit import (  # noqa: E402
    run_independent_confirmatory_archive_audit,
)
from resonance_world.experimental_runtime.mechanism_registry import (  # noqa: E402
    apply_review_to_registry_file,
    review_gi_v04_confirmatory_candidate,
    verify_registry_integrity,
)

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
    parser.add_argument(
        "--archives-dir",
        type=Path,
        default=None,
        help="Primary .tar.gz archive directory for end-to-end independent archive audit.",
    )
    parser.add_argument(
        "--secondary-archive-dir",
        type=Path,
        default=None,
        help="Off-workspace secondary .tar.gz archive directory for dual-copy SHA parity.",
    )
    parser.add_argument(
        "--write-independent-report",
        type=Path,
        default=None,
        help="Optional output path to persist independent archive audit JSON.",
    )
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

    if not args.review_record.strip():
        print("ERROR: --review-record (PR/commit/memo reference) is required", file=sys.stderr)
        return 2

    if args.archives_dir is not None:
        reg_data = json.loads(args.registry.read_text(encoding="utf-8"))
        plan_cfg = json.loads(args.plan.read_text(encoding="utf-8"))
        pinned_s8 = (
            reg_data.get("nodes", {})
            .get(args.node_id, {})
            .get("s8_characterization_record", {})
            .get("bundles", {})
        )
        exp_arch_shas: dict[str, str] = {}
        exp_bund_shas: dict[str, str] = {}
        for fam, entry in pinned_s8.items():
            if entry.get("archive_sha256"):
                exp_arch_shas[f"s8_characterization_{fam}.tar.gz"] = str(entry["archive_sha256"])
            if entry.get("bundle_sha256"):
                exp_bund_shas[f"s8_characterization_{fam}"] = str(entry["bundle_sha256"])

        audit = run_independent_confirmatory_archive_audit(
            plan_path=args.plan,
            primary_archive_dir=args.archives_dir,
            secondary_archive_dir=args.secondary_archive_dir,
            expected_plan_sha256=args.expected_plan_sha256 or None,
            expected_archive_sha256=exp_arch_shas,
            expected_bundle_sha256=exp_bund_shas,
        )
        review = review_gi_v04_confirmatory_candidate(
            registry_data=reg_data,
            node_id=args.node_id,
            plan_config=plan_cfg,
            plan_sha256=audit["plan_sha256"],
            evaluation=audit["evaluation"],
            candidate_result_hash=audit["evaluation_sha256"],
            run_summary=audit["combined_run_summary"],
            acceptor_id=args.acceptor_id,
            review_commit_or_record=args.review_record.strip(),
            require_secondary_archive=args.secondary_archive_dir is not None,
        )
        if args.write_independent_report is not None:
            args.write_independent_report.parent.mkdir(parents=True, exist_ok=True)
            args.write_independent_report.write_text(
                json.dumps(
                    {
                        "audit": audit,
                        "s7_review": {
                            k: v for k, v in review.items() if k != "updated_registry"
                        },
                    },
                    indent=2,
                    sort_keys=True,
                )
                + "\n",
                encoding="utf-8",
            )
        if args.apply:
            args.registry.write_text(
                json.dumps(review["updated_registry"], indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
    else:
        if args.evaluation is None or not args.evaluation.is_file():
            print(
                "ERROR: --evaluation or --archives-dir is required when not using --verify-only",
                file=sys.stderr,
            )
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
        "gated_by_h1_boundaries": review.get("gated_by_h1_boundaries", []),
        "event_sha256": review["event"]["event_sha256"],
        "registry_verified": review["post_registry_verification"]["verified"],
    }
    print(json.dumps(compact, indent=2, sort_keys=True))
    return 0 if review["audit_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
