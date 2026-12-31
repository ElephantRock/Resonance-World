"""Known-answer checks for the GI-v0.5 Option A design (N=40). No providers or arena seeds."""

import json
import math
from pathlib import Path

import pytest

PLAN = Path(__file__).resolve().parents[1] / "configs" / "gi-v05-confirmatory-plan.json"


@pytest.fixture
def plan():
    return json.loads(PLAN.read_text(encoding="utf-8"))


def test_pre_execution_scope():
    from resonance_world.experimental_runtime.gi_v05_confirmatory import (
        law_index_for_seed,
        validate_confirmatory_plan_for_live,
    )

    assert PLAN.is_file()
    spec = json.loads(PLAN.read_text(encoding="utf-8"))
    assert spec["status"] == "frozen_preregistered"
    assert spec["planned_seed_count"] == 40
    seeds = spec["holdout"]["seeds"]
    assert seeds == list(range(20270801, 20270841))
    assert len(seeds) == 40
    law_counts = {idx: sum(1 for s in seeds if law_index_for_seed(s) == idx) for idx in range(4)}
    assert law_counts == {0: 10, 1: 10, 2: 10, 3: 10}
    assert spec["holdout"]["s8_seed"] == 20270799
    assert spec["holdout"]["s8_seed"] not in seeds
    assert spec["pre_execution_confirmation"]
    assert spec["code_provenance"]["base_main_pr"] == 329
    validate_confirmatory_plan_for_live(spec)
    assert spec["adaptation"] == "deferred"
    assert spec["executor"]["reasoning_budget_tokens"] == 0
    assert spec["decisions_per_book"] == 14
    assert set(spec["gates"]) == {"induce", "value", "portable"}
    diag = spec["diagnostic_ceiling"]
    assert diag["consumes_primary_alpha"] is False
    assert diag["mandatory_report"] is True
    assert set(diag["comparisons"]) == {"B_roles-C_roles", "B-C", "C-A"}
    assert "partial_20" in spec["sizing"]["scenarios"]


def test_ties_and_clustered_losses():
    from plan_gi_v05_confirmatory import bounded_test

    p, low = bounded_test([(0, 20)], -0.05, 0.9, 0.05)
    assert p == pytest.approx((1 - 0.9 * 0.05) ** 20)
    assert low < -0.05
    # D is -2/8 with probability .2 and 0 otherwise. True mean = -.05.
    risk = 0.0
    for k in range(21):
        p, low = bounded_test([(-0.25, k), (0, 20 - k)], -0.05, 0.9, 0.0125)
        assert (p <= 0.0125) == (low >= -0.05)
        if p <= 0.0125:
            risk += math.comb(20, k) * 0.2**k * 0.8 ** (20 - k)
    assert risk <= 0.0125
    assert bounded_test([(0, 100)], -0.05, 0.9, 0.05)[0] < 0.05


def test_book_horizon_and_no_savings():
    from plan_gi_v05_confirmatory import book_cost

    assert book_cost(4562, 1346, 14) == (4, 14282)
    assert book_cost(3500, 0, 14) == (None, -3500)
    assert book_cost(3500, -1, 14) == (None, -3514)


def test_known_joint_verdict_and_failure_modes(plan):
    from plan_gi_v05_confirmatory import assess

    profile = plan["sizing"]["profiles"]["proxy1"]
    assert all(assess(plan, {"proxy1": 40}).values())
    # Repeating equal seed profiles cannot change net savings per book.
    profile["books"] = [[15000, 1000, 1400]] * 2
    for n in (40, 200):
        gates = assess(plan, {"proxy1": n})
        assert not gates["value"] and gates["portable"]
    profile["B"] = profile["A"]
    profile["B_roles"] = profile["A_roles"]
    assert not assess(plan, {"proxy1": 40})["induce"]


def test_joint_power_requires_simultaneous_pass_and_can_decline_to_select(plan):
    from plan_gi_v05_confirmatory import simulate

    design = plan["sizing"]
    design.update(grid=[8, 40], replicates=400, scenarios={"design": {"proxy1": 1}})
    report = simulate(plan)
    assert report["candidate_n"] == 40
    assert report["joint_passes"]["design"] == [0, 400]
    assert simulate(plan) == report
    design["profiles"]["proxy1"]["Y_noex"] = 0
    assert simulate(plan)["candidate_n"] is None


@pytest.mark.parametrize(
    "change",
    [
        {"non_stop": 1},
        {"malformed": {"Dq": 2}},
        {"empty_books": 1},
        {"brier_delta": 0},
    ],
)
def test_operational_failures_block_an_otherwise_successful_campaign(plan, change):
    from plan_gi_v05_confirmatory import assess

    plan["sizing"]["profiles"]["proxy1"].update(change)
    assert not all(assess(plan, {"proxy1": 40}).values())


def test_no_advantage_cannot_pass_superiority(plan):
    from plan_gi_v05_confirmatory import assess

    profile = plan["sizing"]["profiles"]["proxy1"]
    for metric in (*plan["arms"], "A_roles", "B_roles", "C_roles"):
        profile[metric] = 8
    assert assess(plan, {"proxy1": 40}) == {
        "value": False,
        "portable": False,
        "induce": False,
    }


def test_option_a_n40_passes_y_dg_noninferiority_boundary(plan):
    from plan_gi_v05_confirmatory import assess

    # At N=40, proxy1 (+1/8 on Y-Dg) passes all 3 primary gates; forcing Y=Dg=7
    # at N=40 still has 0.955^40 = 0.1586 > 0.05 (so zero margin on Y-Dg fails).
    assert all(assess(plan, {"proxy1": 40}).values())
    plan["sizing"]["profiles"]["proxy1"]["Y"] = 7
    plan["sizing"]["profiles"]["proxy1"]["Dg"] = 7
    assert not assess(plan, {"proxy1": 40})["portable"]
