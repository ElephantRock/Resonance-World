"""Zero-GPU CLI runner for the GI-v0.6 6-gate adversarial qualification suite.

Exits with code 0 iff ``all_passed == True``; otherwise exits with code 2.
"""

from __future__ import annotations

import argparse
import json
import sys

from resonance_world.experimental_runtime.gi_v06_qualification import (
    DEFAULT_QUALIFICATION_SEEDS,
    run_gi_v06_generator_qualification,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the 6-gate GI-v0.6 adversarial generator qualification suite (Zero-GPU)."
    )
    parser.add_argument(
        "--seeds",
        type=int,
        nargs="+",
        default=list(DEFAULT_QUALIFICATION_SEEDS),
        help="List of integer seeds to qualify across dev and novel pools (default: 10 seeds).",
    )
    args = parser.parse_args(argv)
    report = run_gi_v06_generator_qualification(seeds=args.seeds)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["all_passed"] else 2


if __name__ == "__main__":
    sys.exit(main())
