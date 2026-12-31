"""Size GI-v0.5 Track A from paired synthetic seed profiles. No arena or provider."""

import json
import math
import random
from collections import Counter
from pathlib import Path

PLAN = Path(__file__).resolve().parents[1] / "configs" / "gi-v05-confirmatory-plan.json"


def bounded_test(deltas, null, stake, alpha):
    """One-sided p and marginal lower bound. Each (delta, count) represents count seeds."""
    if not (0 < stake < 1 and -1 <= null <= 1 and 0 < alpha < 1):
        raise ValueError("Invalid test parameters")
    n = 0
    score = 0.0
    for delta, count in deltas:
        if not -1 <= delta <= 1 or type(count) is not int or count < 0:
            raise ValueError("Invalid seed difference or count")
        n += count
        score += count * math.log1p(stake * delta)
    if not n:
        raise ValueError("At least one seed required")
    # Under the null E[prod(1 + stake * D)] <= (1 + stake * null)**n by
    # independence and AM-GM, including heterogeneous laws and exact ties.
    p = math.exp(min(0.0, n * math.log1p(stake * null) - score))
    lower = math.expm1((score + math.log(alpha)) / n) / stake
    return p, max(-1.0, lower)


def book_cost(setup, saving, horizon):
    """Return uses to recover setup and net token savings at a fixed reuse horizon."""
    if not (math.isfinite(setup) and setup > 0 and math.isfinite(saving) and horizon > 0):
        raise ValueError("Invalid book cost")
    return (math.ceil(setup / saving) if saving > 0 else None, horizon * saving - setup)


def assess(plan, counts):
    """Apply the primary gates to one simulated campaign, preserving within-seed dependence."""
    contract = plan["statistical_contract"]
    alpha = contract["alpha"]
    profiles = plan["sizing"]["profiles"]
    rows = [(profiles[key], count) for key, count in counts.items() if count]
    n = sum(counts.values())
    if n <= 0 or any(len(row["books"]) != 2 for row, _ in rows):
        raise ValueError("Expected both books of every seed")

    controls = plan["controls"]
    empty = sum(r["empty_books"] * k for r, k in rows)
    stopped = 2 * n - sum(r.get("non_stop", 0) * k for r, k in rows)
    malformed = Counter()
    for row, k in rows:
        for arm, failures in row.get("malformed", {}).items():
            malformed[arm] += k * failures
    if (
        empty / (2 * n) > controls["max_B_empty_book_rate"]
        or stopped / (2 * n) < controls["min_B_stop_rate"]
        or max(malformed.values(), default=0) / (28 * n)
        > controls["max_executor_malformed_rate_each"]
    ):
        return dict.fromkeys(plan["gates"], False)

    p_values = {}
    passed = {}
    for gate, comparisons in plan["gates"].items():
        p_values[gate] = 0.0
        passed[gate] = True
        for contrast, spec in comparisons.items():
            left, right = contrast.split("-")
            deltas = [((row[left] - row[right]) / 8, k) for row, k in rows]
            p, _ = bounded_test(deltas, spec["null"], contract["stake"], alpha)
            p_values[gate] = max(p_values[gate], p)
            mean = sum(delta * k for delta, k in deltas) / n
            passed[gate] &= mean >= spec.get("minimum", -1)

    # Holm step-down on the primary conjunctions. Keep full precision at the boundary.
    rejected = True
    for i, gate in enumerate(sorted(p_values, key=p_values.get)):
        rejected &= p_values[gate] <= alpha / (len(p_values) - i)
        passed[gate] &= rejected

    passed["induce"] &= sum(r["brier_delta"] * k for r, k in rows) > 0
    passed["portable"] &= (
        sum(r["Y_noex"] * k for r, k in rows) >= 8 * n * controls["min_Y_noex_observed"]
    )
    for gate, arm, raw, column in (("value", "B", "Dq", 1), ("portable", "Y", "Dg", 2)):
        net = sum(
            k * book_cost(book[0], book[column], plan["decisions_per_book"])[1]
            for row, k in rows
            for book in row["books"]
        )
        passed[gate] &= net > 0 and sum((r[arm] - r[raw]) * k for r, k in rows) >= 0
    return passed


def simulate(plan):
    """Reuse prefixes within a replicate. Select only on the designated design scenario."""
    sizing = plan["sizing"]
    grid = sizing["grid"]
    if not grid or grid != sorted(set(grid)) or any(n <= 0 or n % 4 for n in grid):
        raise ValueError("Use strictly increasing, balanced seed counts")
    reps = sizing["replicates"]
    rng = random.Random(sizing["rng_seed"])
    joint = {}
    for scenario, weights in sizing["scenarios"].items():
        names = list(weights)
        hits = [0] * len(grid)
        # A draw represents one entire seed, with both books and all arms together.
        for _ in range(reps):
            draws = rng.choices(names, weights=list(weights.values()), k=grid[-1])
            counts = Counter()
            start = 0
            for i, size in enumerate(grid):
                counts.update(draws[start:size])
                start = size
                hits[i] += all(assess(plan, counts).values())
        joint[scenario] = hits

    # One-sided Hoeffding bound, union over all sizes searched under design.
    error = math.sqrt(math.log(len(grid) / sizing["mc_error_probability"]) / (2 * reps))
    target = plan["statistical_contract"]["target_power"]
    lower = [max(0, hits / reps - error) for hits in joint["design"]]
    candidate = next((n for n, lb in zip(grid, lower, strict=True) if lb >= target), None)
    return {
        "simulation_only": True,
        "grid": grid,
        "replicates": reps,
        "joint_passes": joint,
        "design_power_lower": [round(lb, 6) for lb in lower],
        "candidate_n": candidate,
        "planned_seed_count": plan.get("planned_seed_count"),
    }


if __name__ == "__main__":
    print(json.dumps(simulate(json.loads(PLAN.read_text(encoding="utf-8"))), indent=2))
