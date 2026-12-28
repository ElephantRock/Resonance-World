"""Zero-GPU CLI demo for the Resonance Immune Mesh prototype (3-Curve Simulation + SVG)."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

from resonance_world.experimental_runtime.immune_mesh_prototype import (
    render_three_curve_svg_html,
    run_self_amortizing_mesh_simulation,
)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the offline Resonance Immune Mesh three-curve simulation."
    )
    parser.add_argument("--seed", type=int, default=20270601)
    parser.add_argument("--waves", type=int, default=8)
    parser.add_argument("--shift-wave", type=int, default=6)
    parser.add_argument("--html-out", type=Path, default=None)
    args = parser.parse_args(argv)

    report = run_self_amortizing_mesh_simulation(
        seed=args.seed,
        n_waves=args.waves,
        shift_wave=args.shift_wave,
    )
    if args.html_out is not None:
        args.html_out.parent.mkdir(parents=True, exist_ok=True)
        args.html_out.write_text(render_three_curve_svg_html(report), encoding="utf-8")
    print(json.dumps(report["summary"], indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
