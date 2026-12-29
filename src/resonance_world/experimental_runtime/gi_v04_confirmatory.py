"""GI-v0.4 Confirmatory Statistical Engine, §8 Sampling Characterization & Custody Runner.

Implements the frozen confirmatory verification and inference pipeline for
``configs/gi-v04-confirmatory-plan.json`` and ``docs/gi-v04-confirmatory-preregistration.md``:

1. **§8 Model Sampling Characterization** (``run_s8_sampling_characterization``):
   Reports all five mandatory §8 metrics (``unique_response_rate``,
   ``action_output_entropy``, ``repeat_response_rate``, ``valid_contract_rate``,
   ``between_replicate_variance``) from repeated queries on a held-out
   characterization seed (disjoint from confirmatory seeds ``20270601..20270612``).
2. **Exact Nonparametric & Paired Statistical Primitives** (zero external deps):
   - Exact one-sided Wilcoxon signed-rank test (exact DP over ``2^n`` signs),
   - Exact one-sided sign test cross-check,
   - Exact one-sided paired McNemar binomial test,
   - Seed-level cluster bootstrap 95% CI (percentile + BCa, deterministic RNG),
   - Holm-Bonferroni step-down multiplicity adjustment + hierarchical gatekeeping.
3. **Confirmatory Bundle Sealing & Clean-Room Restore Verification**
   (``seal_and_verify_confirmatory_bundle``):
   Seals ``CUSTODY_SHA256SUMS.json``, packs ``.tar.gz``, optionally mirrors to
   an external secondary archive directory, extracts into a clean temp dir, and
   verifies both checksums and ``verify_gi_v04_manifest`` in a fresh ``python -B``
   subprocess.
4. **Independent Re-Scoring & §2 Result-Record Evaluator**
   (``evaluate_confirmatory_campaign``):
   Re-verifies manifests and re-scores directly from raw JSONL receipts under
   Option A (primary ``H1`` on ``G2`` cross-schema transfer ``Delta_G2 >= +0.10``
   with mandatory ``G1`` non-degradation guardrail ``Delta_G1 >= -0.02``), emitting
   all 8 mandatory §2 result fields for ``H1–H4`` and exploratory ``E1``.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tarfile
import tempfile
from collections import defaultdict
from collections.abc import Mapping, Sequence
from contextlib import closing
from pathlib import Path
from typing import Any

from resonance_world.experimental_runtime.gi_v04_adaptation_efficiency import (
    ADAPTATION_REGIMES,
    AdaptiveMockLLMBackend,
    run_gi_v04_3_suite,
)
from resonance_world.experimental_runtime.gi_v04_arena import (
    GI_V04_ACTIONS,
    FrozenExperimentPlan,
    build_gi_v04_world,
    build_neutral_source_ledger,
    verify_custody_checksum_manifest,
    verify_gi_v04_manifest,
    write_custody_checksum_manifest,
)
from resonance_world.experimental_runtime.gi_v04_transfer import (
    GI_V04_2_ARMS,
    GI_V04_2_EXPECTED_PAIRS,
    GI_V04_CONFIRMATORY_ARMS,
    GIV04LLMBackend,
    MockTransferLLMBackend,
    _is_model_credited,
    _score_arm_receipts,
    build_transfer_prompt,
    compute_paired_discordance,
    prepare_arm_memories,
    run_gi_v04_2_transfer_pilot,
)

S8_CHARACTERIZATION_SEED: int = 20270499
BOOTSTRAP_RNG_SEED_DEFAULT: int = 20270600
TRACK_B_CANONICAL_BRANCHES: tuple[str, ...] = (
    *(f"adaptation_{reg}" for reg in ADAPTATION_REGIMES),
    "efficiency",
)


# ---------------------------------------------------------------------------
# 1. Exact Nonparametric & Bootstrap Statistical Primitives (Zero External Deps)
# ---------------------------------------------------------------------------


def _norm_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def _norm_ppf(p: float) -> float:
    """Acklam rational approximation to standard normal inverse CDF (accurate < 1.2e-9)."""

    if p <= 0.0:
        return -math.inf
    if p >= 1.0:
        return math.inf

    a = (
        -3.969683028665376e01,
        2.209460984245205e02,
        -2.759285104469687e02,
        1.383577518672690e02,
        -3.066479806614716e01,
        2.506628277459239e00,
    )
    b = (
        -5.447609879822406e01,
        1.615858368580409e02,
        -1.556989798598866e02,
        6.680131188771972e01,
        -1.328068155288572e01,
    )
    c = (
        -7.784894002430293e-03,
        -3.223964580411365e-01,
        -2.400758277161838e00,
        -2.549732539343734e00,
        4.374664141464968e00,
        2.938163982698783e00,
    )
    d = (
        7.784695709041462e-03,
        3.224671290700398e-01,
        2.445134137142996e00,
        3.754408661907416e00,
    )
    plow = 0.02425
    phigh = 1.0 - plow

    if p < plow:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
        )
    if p > phigh:
        q = math.sqrt(-2.0 * math.log(1.0 - p))
        return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
        )
    q = p - 0.5
    r = q * q
    return (
        (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5])
        * q
        / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0)
    )


def exact_wilcoxon_signed_rank_onesided(deltas: Sequence[float]) -> dict[str, Any]:
    """Exact one-sided (H1: median > 0) Wilcoxon signed-rank test via exact DP."""

    nz = [float(v) for v in deltas if abs(float(v)) > 1e-12]
    n = len(nz)
    n_pos = sum(1 for v in nz if v > 0.0)
    n_neg = sum(1 for v in nz if v < 0.0)
    n_zero = len(deltas) - n
    if n == 0:
        return {
            "n_total": len(deltas),
            "n_nonzero": 0,
            "n_positive": 0,
            "n_negative": 0,
            "n_zero": n_zero,
            "w_plus": 0.0,
            "w_max": 0.0,
            "p_value": 1.0,
        }

    indexed = sorted(enumerate(nz), key=lambda x: abs(x[1]))
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and abs(abs(indexed[j + 1][1]) - abs(indexed[i][1])) < 1e-12:
            j += 1
        avg_r = (i + j + 2) / 2.0
        for k in range(i, j + 1):
            ranks[indexed[k][0]] = avg_r
        i = j + 1

    w_obs = sum(r for r, v in zip(ranks, nz, strict=True) if v > 0.0)
    scaled = [int(round(r * 2.0)) for r in ranks]
    w_target = int(round(w_obs * 2.0))

    dp: dict[int, int] = {0: 1}
    for sr in scaled:
        ndp: dict[int, int] = {}
        for s_val, cnt in dp.items():
            ndp[s_val] = ndp.get(s_val, 0) + cnt
            ndp[s_val + sr] = ndp.get(s_val + sr, 0) + cnt
        dp = ndp

    total_assigns = 1 << n
    ge_count = sum(cnt for s_val, cnt in dp.items() if s_val >= w_target)
    return {
        "n_total": len(deltas),
        "n_nonzero": n,
        "n_positive": n_pos,
        "n_negative": n_neg,
        "n_zero": n_zero,
        "w_plus": round(w_obs, 4),
        "w_max": round(n * (n + 1) / 2.0, 4),
        "p_value": round(ge_count / total_assigns, 8),
    }


def exact_sign_test_onesided(deltas: Sequence[float]) -> dict[str, Any]:
    """Exact one-sided (H1: P(Delta > 0) > 0.5) sign test on non-zero differences."""

    pos = sum(1 for v in deltas if float(v) > 1e-12)
    neg = sum(1 for v in deltas if float(v) < -1e-12)
    n = pos + neg
    if n == 0:
        return {"n_nonzero": 0, "n_positive": 0, "n_negative": 0, "p_value": 1.0}
    p_val = sum(math.comb(n, k) for k in range(pos, n + 1)) / (2.0**n)
    return {
        "n_nonzero": n,
        "n_positive": pos,
        "n_negative": neg,
        "p_value": round(p_val, 8),
    }


def exact_mcnemar_onesided(a_only_wins: int, b_only_wins: int) -> dict[str, Any]:
    """Exact one-sided paired McNemar binomial test P(Bin(n_disc, 0.5) >= a_only_wins)."""

    n_disc = a_only_wins + b_only_wins
    if n_disc <= 0:
        return {
            "discordant_pairs": 0,
            "a_only_wins": a_only_wins,
            "b_only_wins": b_only_wins,
            "win_share": None,
            "p_value": 1.0,
        }
    p_val = sum(math.comb(n_disc, k) for k in range(a_only_wins, n_disc + 1)) / (2.0**n_disc)
    return {
        "discordant_pairs": n_disc,
        "a_only_wins": a_only_wins,
        "b_only_wins": b_only_wins,
        "win_share": round(a_only_wins / n_disc, 4),
        "p_value": round(p_val, 8),
    }


def exact_binomial_power_onesided(n_disc: int, win_prob: float, alpha: float) -> float:
    """Exact power of one-sided binomial test at significance level ``alpha``."""

    if n_disc <= 0:
        return 0.0

    def _pmf(n: int, k: int, q: float) -> float:
        return math.comb(n, k) * (q**k) * ((1.0 - q) ** (n - k))

    k_crit = n_disc + 1
    tail = 0.0
    for k in range(n_disc, -1, -1):
        tail += _pmf(n_disc, k, 0.5)
        if tail <= alpha + 1e-15:
            k_crit = k
        else:
            break
    if k_crit > n_disc:
        return 0.0
    return round(sum(_pmf(n_disc, k, win_prob) for k in range(k_crit, n_disc + 1)), 4)


def _quantile(sorted_vals: Sequence[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = max(0.0, min(1.0, q)) * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(sorted_vals[lo])
    frac = pos - lo
    return float(sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo]))


def seed_cluster_bootstrap_ci(
    deltas: Sequence[float],
    *,
    n_resamples: int = 10000,
    alpha: float = 0.05,
    rng_seed: int = BOOTSTRAP_RNG_SEED_DEFAULT,
) -> dict[str, Any]:
    """Deterministic seed-level cluster bootstrap 95% CI (percentile + BCa)."""

    vals = [float(v) for v in deltas]
    k = len(vals)
    if k == 0:
        return {
            "point_estimate": 0.0,
            "percentile_ci": [0.0, 0.0],
            "bca_ci": [0.0, 0.0],
            "n_resamples": n_resamples,
            "rng_seed": rng_seed,
        }

    theta_hat = sum(vals) / k
    if k == 1 or all(abs(v - vals[0]) < 1e-12 for v in vals):
        pt = round(theta_hat, 6)
        return {
            "point_estimate": pt,
            "percentile_ci": [pt, pt],
            "bca_ci": [pt, pt],
            "n_resamples": n_resamples,
            "rng_seed": rng_seed,
        }

    rng = random.Random(rng_seed)
    boot_means = sorted(
        sum(vals[rng.randrange(k)] for _ in range(k)) / k for _ in range(n_resamples)
    )
    pct_lo = _quantile(boot_means, alpha / 2.0)
    pct_hi = _quantile(boot_means, 1.0 - alpha / 2.0)

    # Bias-corrected and accelerated (BCa) interval via jackknife acceleration
    prop_lt = sum(1 for m in boot_means if m < theta_hat) / n_resamples
    prop_eq = sum(1 for m in boot_means if abs(m - theta_hat) < 1e-12) / n_resamples
    lo_clip = 1.0 / (2.0 * n_resamples)
    prop = min(1.0 - lo_clip, max(lo_clip, prop_lt + 0.5 * prop_eq))
    z0 = _norm_ppf(prop)

    jack = [(sum(vals) - vals[i]) / (k - 1) for i in range(k)]
    jack_mean = sum(jack) / k
    num = sum((jack_mean - jv) ** 3 for jv in jack)
    den = 6.0 * (sum((jack_mean - jv) ** 2 for jv in jack) ** 1.5)
    acc = (num / den) if den > 1e-15 else 0.0

    z_lo = _norm_ppf(alpha / 2.0)
    z_hi = _norm_ppf(1.0 - alpha / 2.0)
    d_lo = 1.0 - acc * (z0 + z_lo)
    d_hi = 1.0 - acc * (z0 + z_hi)
    a_lo = _norm_cdf(z0 + (z0 + z_lo) / d_lo) if abs(d_lo) > 1e-12 else alpha / 2.0
    a_hi = _norm_cdf(z0 + (z0 + z_hi) / d_hi) if abs(d_hi) > 1e-12 else 1.0 - alpha / 2.0

    bca_lo = _quantile(boot_means, a_lo)
    bca_hi = _quantile(boot_means, a_hi)

    return {
        "point_estimate": round(theta_hat, 6),
        "percentile_ci": [round(pct_lo, 6), round(pct_hi, 6)],
        "bca_ci": [round(bca_lo, 6), round(bca_hi, 6)],
        "n_resamples": n_resamples,
        "rng_seed": rng_seed,
    }


def holm_bonferroni_adjust(raw_p_values: Mapping[str, float]) -> dict[str, float]:
    """Compute step-down Holm-Bonferroni adjusted p-values for a family of hypotheses."""

    m = len(raw_p_values)
    if m == 0:
        return {}
    ordered = sorted(raw_p_values.items(), key=lambda kv: (float(kv[1]), kv[0]))
    adjusted: dict[str, float] = {}
    running_max = 0.0
    for rank_idx, (key, raw_p) in enumerate(ordered):
        mult = m - rank_idx
        adj = min(1.0, max(running_max, float(raw_p) * mult))
        running_max = adj
        adjusted[key] = round(adj, 8)
    return adjusted


# ---------------------------------------------------------------------------
# 2. §8 Model Sampling Characterization Runner
# ---------------------------------------------------------------------------


def _shannon_entropy_bits(items: Sequence[str]) -> float:
    if not items:
        return 0.0
    total = len(items)
    counts: dict[str, int] = defaultdict(int)
    for item in items:
        counts[item] += 1
    return round(
        -sum((c / total) * math.log2(c / total) for c in counts.values() if c > 0),
        6,
    )


def run_s8_sampling_characterization(
    *,
    custody_dir: Path,
    llm_backend: GIV04LLMBackend,
    characterization_seed: int = S8_CHARACTERIZATION_SEED,
    n_replicates: int = 5,
    n_prompts: int = 12,
    law_polarity: str = "normal",
) -> dict[str, Any]:
    """Execute mandatory §8 model sampling characterization before confirmatory claims.

    Issues ``n_prompts * n_replicates`` calls (default ``12 * 5 = 60`` calls/model)
    using a dedicated held-out seed (disjoint from ``20270601..20270612``) across
    both ``G1`` and ``G2`` prompts, and writes raw receipts + all 5 §8 metrics.
    """

    if n_replicates < 2:
        raise ValueError("n_replicates must be >= 2 for between_replicate_variance")
    if not (1 <= n_prompts <= 12):
        raise ValueError("n_prompts must be in [1, 12]")

    custody_dir.mkdir(parents=True, exist_ok=True)
    world = build_gi_v04_world(seed=characterization_seed, law_polarity=law_polarity)
    ledger = build_neutral_source_ledger(world)
    memories, _ = prepare_arm_memories(
        source_ledger=ledger, arms=("A9_ABSTRACT_PRINCIPLES", "RAW_HISTORY_LLM")
    )

    # Interleave A9_ABSTRACT_PRINCIPLES and RAW_HISTORY_LLM across the transfer cases
    probe_items: list[tuple[str, Any, str]] = []
    for idx, report in enumerate(world.transfer_cases[:n_prompts]):
        arm_id = "A9_ABSTRACT_PRINCIPLES" if idx % 2 == 0 else "RAW_HISTORY_LLM"
        prompt = build_transfer_prompt(arm_id=arm_id, report=report, memory=memories[arm_id])
        probe_items.append((arm_id, report, prompt))

    receipts: list[dict[str, Any]] = []
    by_prompt_valid_actions: dict[str, list[str]] = defaultdict(list)
    by_prompt_raw_texts: dict[str, list[str]] = defaultdict(list)
    replicate_correct_counts: list[int] = [0] * n_replicates
    replicate_totals: list[int] = [0] * n_replicates

    for rep_idx in range(n_replicates):
        for p_idx, (arm_id, report, prompt) in enumerate(probe_items):
            prompt_key = f"p{p_idx:02d}:{arm_id}:{report.case_id}"
            res = llm_backend.complete(
                prompt=prompt,
                allowed_actions=report.allowed_actions,
                seed=characterization_seed,
            )
            valid = (not res.malformed) and (res.action in report.allowed_actions)
            truth_ok = (
                valid
                and res.action == world.evaluator.audit_optimal_action(report.case_id)
            )
            replicate_totals[rep_idx] += 1
            if truth_ok:
                replicate_correct_counts[rep_idx] += 1
            if valid and res.action is not None:
                by_prompt_valid_actions[prompt_key].append(res.action)
            by_prompt_raw_texts[prompt_key].append(res.raw_text.strip())

            receipts.append(
                {
                    "replicate": rep_idx,
                    "prompt_index": p_idx,
                    "prompt_key": prompt_key,
                    "arm_id": arm_id,
                    "case_id": report.case_id,
                    "schema_level": report.schema_level,
                    "prompt_digest": hashlib.sha256(prompt.encode()).hexdigest(),
                    "model_id": res.model_id,
                    "action": res.action,
                    "raw_text": res.raw_text,
                    "valid_contract": valid,
                    "malformed": res.malformed,
                    "correct": truth_ok,
                    "input_tokens": res.input_tokens,
                    "output_tokens": res.output_tokens,
                    "latency_ms": res.latency_ms,
                }
            )

    total_calls = len(receipts)
    valid_calls = sum(1 for r in receipts if r["valid_contract"])
    valid_contract_rate = round(valid_calls / total_calls, 6) if total_calls else 0.0

    # Per-prompt unique/repeat response rate and within-prompt action entropy across replicates
    per_prompt_unique_rates: list[float] = []
    per_prompt_entropies: list[float] = []
    all_valid_actions: list[str] = []
    for p_idx, (arm_id, report, _) in enumerate(probe_items):
        prompt_key = f"p{p_idx:02d}:{arm_id}:{report.case_id}"
        valid_acts = by_prompt_valid_actions.get(prompt_key, [])
        all_valid_actions.extend(valid_acts)
        if valid_acts:
            per_prompt_unique_rates.append(len(set(valid_acts)) / len(valid_acts))
            per_prompt_entropies.append(_shannon_entropy_bits(valid_acts))
        else:
            per_prompt_unique_rates.append(0.0)
            per_prompt_entropies.append(0.0)

    unique_response_rate = round(statistics.mean(per_prompt_unique_rates), 6)
    repeat_response_rate = round(1.0 - unique_response_rate, 6)
    mean_within_prompt_entropy = round(statistics.mean(per_prompt_entropies), 6)
    marginal_action_entropy = _shannon_entropy_bits(all_valid_actions)

    replicate_scores = [
        replicate_correct_counts[i] / replicate_totals[i]
        for i in range(n_replicates)
        if replicate_totals[i] > 0
    ]
    between_replicate_variance = (
        round(statistics.variance(replicate_scores), 8) if len(replicate_scores) >= 2 else 0.0
    )

    receipts_path = custody_dir / "s8-characterization-receipts.jsonl"
    receipts_path.write_text(
        "\n".join(json.dumps(r, sort_keys=True) for r in receipts) + "\n",
        encoding="utf-8",
    )

    report_payload = {
        "schema": "rw-gi-v0.4-s8-characterization-v1",
        "model_id": llm_backend.model_id,
        "characterization_seed": characterization_seed,
        "law_polarity": law_polarity,
        "n_prompts": n_prompts,
        "n_replicates": n_replicates,
        "total_calls": total_calls,
        "sampling_metrics_s8": {
            "unique_response_rate": unique_response_rate,
            "action_output_entropy": mean_within_prompt_entropy,
            "marginal_action_output_entropy_bits": marginal_action_entropy,
            "repeat_response_rate": repeat_response_rate,
            "valid_contract_rate": valid_contract_rate,
            "between_replicate_variance": between_replicate_variance,
        },
        "replicate_accuracy_scores": [round(s, 6) for s in replicate_scores],
        "action_distribution": {
            act: all_valid_actions.count(act) for act in GI_V04_ACTIONS
        },
        "receipts_path_rel": receipts_path.name,
    }
    report_path = custody_dir / "s8-characterization-report.json"
    report_path.write_text(
        json.dumps(report_payload, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    write_custody_checksum_manifest(custody_dir)
    checksum_ver = verify_custody_checksum_manifest(custody_dir)
    report_payload["bundle_sha256"] = checksum_ver["bundle_sha256"]
    report_payload["custody_checksums_verified"] = checksum_ver["verified"]
    return report_payload


# ---------------------------------------------------------------------------
# 3. Custody Archiving & Clean-Room python -B Restore Verification
# ---------------------------------------------------------------------------


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def seal_and_verify_confirmatory_bundle(
    *,
    custody_dir: Path,
    archive_dir: Path,
    plan: FrozenExperimentPlan | None = None,
    secondary_archive_dir: Path | None = None,
    run_clean_room_subprocess: bool = True,
) -> dict[str, Any]:
    """Seal checksums, archive to tar.gz (+ optional secondary mirror), and restore-drill."""

    custody_dir = custody_dir.resolve()
    archive_dir.mkdir(parents=True, exist_ok=True)

    write_custody_checksum_manifest(custody_dir)
    pre_ver = verify_custody_checksum_manifest(custody_dir)
    if not pre_ver["verified"]:
        raise RuntimeError(f"Pre-archive checksum verification failed: {pre_ver['mismatches']}")
    bundle_sha256 = str(pre_ver["bundle_sha256"])

    archive_name = f"{custody_dir.name}.tar.gz"
    primary_archive = archive_dir / archive_name
    with tarfile.open(primary_archive, "w:gz") as tf:
        tf.add(custody_dir, arcname=custody_dir.name)
    archive_sha256 = sha256_file(primary_archive)

    secondary_verified: bool | None = None
    if secondary_archive_dir is not None:
        secondary_archive_dir.mkdir(parents=True, exist_ok=True)
        secondary_archive = secondary_archive_dir / archive_name
        shutil.copy2(primary_archive, secondary_archive)
        sec_sha = sha256_file(secondary_archive)
        secondary_verified = sec_sha == archive_sha256
        if not secondary_verified:
            raise RuntimeError(
                f"Secondary archive SHA mismatch: primary={archive_sha256} secondary={sec_sha}"
            )

    clean_room_result: dict[str, Any] = {"executed": False}
    if run_clean_room_subprocess:
        with tempfile.TemporaryDirectory(prefix="gi_v04_restore_") as tmp_str:
            tmp_root = Path(tmp_str)
            with tarfile.open(primary_archive, "r:gz") as tf:
                tf.extractall(tmp_root, filter="data")
            restored_dir = tmp_root / custody_dir.name

            if plan is not None:
                plan_json = json.dumps(plan.to_dict())
                verify_script = (
                    "import json, pathlib, sys; "
                    "from resonance_world.experimental_runtime.gi_v04_arena import "
                    "FrozenExperimentPlan, verify_custody_checksum_manifest, "
                    "verify_gi_v04_manifest; "
                    "rdir = pathlib.Path(sys.argv[1]); "
                    "pdict = json.loads(sys.argv[2]); "
                    "plan = FrozenExperimentPlan("
                    "plan_id=pdict['plan_id'], "
                    "seeds=tuple(pdict['seeds']), "
                    "arms=tuple(pdict['arms']), "
                    "branches=tuple(pdict['branches']), "
                    "expected_transfer_pairs=tuple(pdict['expected_transfer_pairs']), "
                    "expected_schema_levels=tuple(pdict['expected_schema_levels']), "
                    "law_polarity=pdict.get('law_polarity'), "
                    "executor_id=pdict.get('executor_id'), "
                    "python_version=pdict.get('python_version')); "
                    "cv = verify_custody_checksum_manifest(rdir); "
                    "mv = verify_gi_v04_manifest(rdir / 'gi-v04-manifest.json', plan); "
                    "print(json.dumps({'checksum': cv, 'manifest': mv}))"
                )
                cmd = [sys.executable, "-B", "-c", verify_script, str(restored_dir), plan_json]
            else:
                verify_script = (
                    "import json, pathlib, sys; "
                    "from resonance_world.experimental_runtime.gi_v04_arena import "
                    "verify_custody_checksum_manifest; "
                    "cv = verify_custody_checksum_manifest(pathlib.Path(sys.argv[1])); "
                    "print(json.dumps({'checksum': cv, 'manifest': None}))"
                )
                cmd = [sys.executable, "-B", "-c", verify_script, str(restored_dir)]

            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                raise RuntimeError(
                    f"Clean-room restore subprocess failed ({proc.returncode}): {proc.stderr}"
                )
            parsed = json.loads(proc.stdout.strip().splitlines()[-1])
            chk_ok = bool(parsed["checksum"]["verified"]) and (
                parsed["checksum"]["bundle_sha256"] == bundle_sha256
            )
            man_ok = True if parsed["manifest"] is None else bool(parsed["manifest"]["verified"])
            clean_room_result = {
                "executed": True,
                "checksum_verified": chk_ok,
                "manifest_verified": man_ok,
                "bundle_sha256_matched": parsed["checksum"]["bundle_sha256"] == bundle_sha256,
                "legacy_telemetry_events": (
                    parsed["manifest"].get("legacy_telemetry_events", 0)
                    if parsed["manifest"] is not None
                    else 0
                ),
                "verified": chk_ok and man_ok,
            }
            if not clean_room_result["verified"]:
                raise RuntimeError(f"Clean-room restore verification failed: {parsed}")

    return {
        "bundle_name": custody_dir.name,
        "bundle_sha256": bundle_sha256,
        "archive_name": archive_name,
        "archive_sha256": archive_sha256,
        "secondary_archive_verified": secondary_verified,
        "clean_room_restore": clean_room_result,
    }


# ---------------------------------------------------------------------------
# 4. Confirmatory Statistical Evaluator (Re-Scores Raw Receipts Under Option A)
# ---------------------------------------------------------------------------


def _verify_bundle_checksums_and_sqlite_parity(
    *,
    bundle_dir: Path,
    manifest_path: Path,
    seeds: Sequence[int],
    arms: Sequence[str],
    branches: Sequence[str],
    expected_bundle_sha256: str | None = None,
) -> dict[str, Any]:
    """Fail-closed custody checksum + bi-directional SQLite-to-JSONL field parity check.

    Closes the gap where tampering with receipt metadata fields not checked by
    ``verify_gi_v04_manifest`` (e.g. ``schema_level``, ``pair_id``, ``pair_side``,
    ``used_layer``, ``suspended_principle``) could alter evaluation counts without
    resealing ``CUSTODY_SHA256SUMS.json``.
    """

    chk = verify_custody_checksum_manifest(bundle_dir)
    if not chk["verified"]:
        raise RuntimeError(
            f"Custody checksum verification FAILED for {bundle_dir}: {chk['mismatches']}"
        )
    actual_bundle_sha = str(chk["bundle_sha256"])
    if expected_bundle_sha256 and actual_bundle_sha != expected_bundle_sha256.strip().lower():
        raise RuntimeError(
            f"External bundle_sha256 mismatch for {bundle_dir}: "
            f"actual={actual_bundle_sha} != expected={expected_bundle_sha256}"
        )

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    mismatches: list[str] = []
    checked_decisions = 0
    checked_suspensions = 0

    for seed in seeds:
        for arm_id in arms:
            branches_map = manifest["seeds"][str(seed)]["arms"][arm_id]["branches"]
            for branch in branches:
                b_entry = branches_map[branch]
                sql_rel = b_entry.get("kernel_sqlite_rel")
                rec_rel = b_entry.get("receipts_jsonl_rel")
                sqlite_path = (bundle_dir / sql_rel) if sql_rel else Path(b_entry["kernel_sqlite"])
                rpath = (bundle_dir / rec_rel) if rec_rel else Path(b_entry["receipts_jsonl"])

                with closing(sqlite3.connect(sqlite_path)) as db:
                    ev_rows = db.execute(
                        "SELECT kind, payload FROM events WHERE branch_id = ? ORDER BY seq",
                        (branch,),
                    ).fetchall()

                ev_decisions: dict[str, dict[str, Any]] = {}
                ev_outcomes: dict[str, bool] = {}
                ev_suspended_ids: list[str] = []
                for kind, payload_str in ev_rows:
                    payload = json.loads(payload_str)
                    if kind == "decision_recorded":
                        ev_decisions[str(payload["decision_id"])] = payload
                    elif kind == "outcome_recorded":
                        ev_outcomes[str(payload["decision_id"])] = bool(payload["succeeded"])
                    elif kind == "m5_principle_suspended":
                        ev_suspended_ids.append(str(payload["principle_id"]))

                recs = [
                    json.loads(line)
                    for line in rpath.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
                if len(recs) != len(ev_decisions) or len(recs) != len(ev_outcomes):
                    mismatches.append(
                        f"{seed}/{arm_id}/{branch}: bi-directional count mismatch "
                        f"(receipts={len(recs)}, sql_decisions={len(ev_decisions)}, "
                        f"sql_outcomes={len(ev_outcomes)})"
                    )

                rec_suspended_ids: list[str] = []
                seen_ids: set[str] = set()
                for rec in recs:
                    did = str(rec["decision_id"])
                    seen_ids.add(did)
                    checked_decisions += 1
                    ev_dec = ev_decisions.get(did)
                    if ev_dec is None or did not in ev_outcomes:
                        mismatches.append(f"{seed}/{arm_id}/{branch}: missing SQLite row {did}")
                        continue

                    for field in (
                        "case_id",
                        "schema_level",
                        "axis",
                        "pair_id",
                        "pair_side",
                        "action",
                        "used_layer",
                        "prompt_digest",
                    ):
                        if field in ev_dec and rec.get(field) != ev_dec.get(field):
                            mismatches.append(
                                f"{seed}/{arm_id}/{branch}/{did}: field {field!r} mismatch "
                                f"(receipt={rec.get(field)!r} != sqlite={ev_dec.get(field)!r})"
                            )
                    if (
                        "service_alias" in rec
                        and "service_alias" in ev_dec
                        and rec.get("service_alias") != ev_dec.get("service_alias")
                    ):
                        mismatches.append(
                            f"{seed}/{arm_id}/{branch}/{did}: field 'service_alias' mismatch "
                            f"(receipt={rec.get('service_alias')!r} != "
                            f"sqlite={ev_dec.get('service_alias')!r})"
                        )

                    if bool(rec.get("succeeded")) != ev_outcomes[did]:
                        mismatches.append(f"{seed}/{arm_id}/{branch}/{did}: succeeded mismatch")

                    # Verify malformed & model_credited_succeeded consistency with used_layer
                    layer_malformed = str(rec.get("used_layer", "")).startswith("llm_malformed:")
                    if "malformed" in rec and bool(rec["malformed"]) != layer_malformed:
                        mismatches.append(
                            f"{seed}/{arm_id}/{branch}/{did}: malformed flag disagrees with "
                            f"used_layer ({rec.get('used_layer')!r})"
                        )
                    if "model_credited_succeeded" in rec:
                        expected_cred = (not layer_malformed) and ev_outcomes[did]
                        if bool(rec["model_credited_succeeded"]) != expected_cred:
                            mismatches.append(
                                f"{seed}/{arm_id}/{branch}/{did}: model_credited_succeeded mismatch"
                            )

                    susp = rec.get("suspended_principle")
                    if susp:
                        rec_suspended_ids.append(str(susp))

                if seen_ids != set(ev_decisions.keys()):
                    mismatches.append(
                        f"{seed}/{arm_id}/{branch}: decision_id set mismatch vs SQLite"
                    )
                if rec_suspended_ids != ev_suspended_ids:
                    mismatches.append(
                        f"{seed}/{arm_id}/{branch}: suspended_principle mismatch vs SQLite "
                        f"m5_principle_suspended (receipts={rec_suspended_ids} != "
                        f"sqlite={ev_suspended_ids})"
                    )
                checked_suspensions += len(ev_suspended_ids)

    if mismatches:
        raise RuntimeError(
            f"SQLite-to-receipt parity check FAILED for {bundle_dir}: {mismatches[:5]}"
        )

    return {
        "custody_checksum_verified": True,
        "bundle_sha256": actual_bundle_sha,
        "checked_files": int(chk["checked_files"]),
        "sqlite_field_parity_verified": True,
        "checked_decisions": checked_decisions,
        "checked_suspension_events": checked_suspensions,
    }


def _load_track_a_arm_receipts(
    *,
    bundle_dir: Path,
    seeds: Sequence[int],
    arms: Sequence[str],
    law_polarity: str,
    model_id: str,
    plan_id: str,
    expected_bundle_sha256: str | None = None,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """Verify Track A checksums, manifest, and SQLite field parity, then load receipts."""

    manifest_path = bundle_dir / "gi-v04-manifest.json"
    plan = FrozenExperimentPlan(
        plan_id=plan_id,
        seeds=tuple(seeds),
        arms=tuple(arms),
        branches=("transfer",),
        expected_transfer_pairs=GI_V04_2_EXPECTED_PAIRS,
        law_polarity=law_polarity,
        executor_id=model_id,
    )
    ver = verify_gi_v04_manifest(manifest_path, plan)
    if not ver["verified"]:
        raise RuntimeError(
            f"Track A custody verification FAILED for {bundle_dir}: {ver['mismatches']}"
        )
    parity = _verify_bundle_checksums_and_sqlite_parity(
        bundle_dir=bundle_dir,
        manifest_path=manifest_path,
        seeds=seeds,
        arms=arms,
        branches=("transfer",),
        expected_bundle_sha256=expected_bundle_sha256,
    )
    ver = {**ver, **parity}
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    by_arm: dict[str, list[dict[str, Any]]] = {a: [] for a in arms}
    for seed in seeds:
        for arm_id in arms:
            b_entry = manifest["seeds"][str(seed)]["arms"][arm_id]["branches"]["transfer"]
            rel = b_entry.get("receipts_jsonl_rel")
            rpath = (bundle_dir / rel) if rel else Path(b_entry["receipts_jsonl"])
            for line in rpath.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    by_arm[arm_id].append(json.loads(line))
    return by_arm, ver


def _load_track_b_receipts(
    *,
    bundle_dir: Path,
    seeds: Sequence[int],
    arms: Sequence[str],
    law_polarity: str,
    model_id: str,
    plan_id: str,
    expected_bundle_sha256: str | None = None,
) -> tuple[dict[str, dict[str, list[dict[str, Any]]]], dict[str, Any]]:
    """Verify Track B checksums, manifest, and SQLite field parity, then load receipts."""

    manifest_path = bundle_dir / "gi-v04-manifest.json"
    plan = FrozenExperimentPlan(
        plan_id=plan_id,
        seeds=tuple(seeds),
        arms=tuple(arms),
        branches=TRACK_B_CANONICAL_BRANCHES,
        expected_transfer_pairs=(),
        expected_schema_levels=("G1",),
        law_polarity=law_polarity,
        executor_id=model_id,
    )
    ver = verify_gi_v04_manifest(manifest_path, plan)
    if not ver["verified"]:
        raise RuntimeError(
            f"Track B custody verification FAILED for {bundle_dir}: {ver['mismatches']}"
        )
    parity = _verify_bundle_checksums_and_sqlite_parity(
        bundle_dir=bundle_dir,
        manifest_path=manifest_path,
        seeds=seeds,
        arms=arms,
        branches=TRACK_B_CANONICAL_BRANCHES,
        expected_bundle_sha256=expected_bundle_sha256,
    )
    ver = {**ver, **parity}
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    by_arm_branch: dict[str, dict[str, list[dict[str, Any]]]] = {
        a: {b: [] for b in TRACK_B_CANONICAL_BRANCHES} for a in arms
    }
    for seed in seeds:
        for arm_id in arms:
            branches_map = manifest["seeds"][str(seed)]["arms"][arm_id]["branches"]
            for branch in TRACK_B_CANONICAL_BRANCHES:
                b_entry = branches_map[branch]
                rel = b_entry.get("receipts_jsonl_rel")
                rpath = (bundle_dir / rel) if rel else Path(b_entry["receipts_jsonl"])
                for line in rpath.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        rec = json.loads(line)
                        rec["_seed"] = int(seed)
                        rec["_law_polarity"] = law_polarity
                        by_arm_branch[arm_id][branch].append(rec)
    return by_arm_branch, ver


def _seed_level_pair_deltas(
    *,
    normal_receipts_a: Sequence[Mapping[str, Any]],
    inverted_receipts_a: Sequence[Mapping[str, Any]],
    normal_receipts_b: Sequence[Mapping[str, Any]],
    inverted_receipts_b: Sequence[Mapping[str, Any]],
    seeds: Sequence[int],
    schema_filter: str | None = None,
    expected_pairs_per_seed_polarity: int | None = None,
    drop_inverted_local_law_shift: bool = False,
) -> dict[str, Any]:
    """Compute paired seed-level and pair-level accuracy differences across both polarities."""

    def _pair_map(recs: Sequence[Mapping[str, Any]]) -> dict[tuple[int, str], bool]:
        grouped: dict[tuple[int, str], dict[str, bool]] = defaultdict(dict)
        for r in recs:
            if schema_filter is not None and str(r.get("schema_level")) != schema_filter:
                continue
            pid = r.get("pair_id")
            side = r.get("pair_side")
            if not pid or not side:
                continue
            seed_num = int(str(r["world_id"]).split("-")[1])
            side_key = str(side)
            pair_key = (seed_num, str(pid))
            if side_key in grouped[pair_key]:
                raise RuntimeError(f"Duplicate pair side in receipts: {pair_key}:{side_key}")
            grouped[pair_key][side_key] = _is_model_credited(r)
        incomplete = [k for k, v in grouped.items() if set(v.keys()) != {"A", "B"}]
        if incomplete:
            raise RuntimeError(f"Incomplete contrast pairs detected: {incomplete[:5]}")
        return {k: (v["A"] and v["B"]) for k, v in grouped.items()}

    na = _pair_map(normal_receipts_a)
    ia = _pair_map(inverted_receipts_a)
    nb = _pair_map(normal_receipts_b)
    ib = _pair_map(inverted_receipts_b)

    all_a: dict[str, bool] = {}
    all_b: dict[str, bool] = {}
    for pol, ma, mb in (("normal", na, nb), ("inverted", ia, ib)):
        for (s, pid), val in ma.items():
            if drop_inverted_local_law_shift and pol == "inverted" and pid.startswith("pair_law_"):
                continue
            all_a[f"{s}:{pol}:{pid}"] = val
        for (s, pid), val in mb.items():
            if drop_inverted_local_law_shift and pol == "inverted" and pid.startswith("pair_law_"):
                continue
            all_b[f"{s}:{pol}:{pid}"] = val

    if set(all_a.keys()) != set(all_b.keys()):
        raise RuntimeError(
            "Paired contrast key mismatch between arms "
            f"(only_a={len(set(all_a) - set(all_b))}, only_b={len(set(all_b) - set(all_a))})"
        )

    seed_deltas: list[float] = []
    per_seed: dict[str, dict[str, Any]] = {}
    for seed in seeds:
        keys = [
            f"{seed}:{pol}:{pid}"
            for pol in ("normal", "inverted")
            for pid in GI_V04_2_EXPECTED_PAIRS
            if f"{seed}:{pol}:{pid}" in all_a and f"{seed}:{pol}:{pid}" in all_b
        ]
        n_k = len(keys)
        if expected_pairs_per_seed_polarity is not None:
            expected_n_k = (
                expected_pairs_per_seed_polarity * 2
                - (1 if drop_inverted_local_law_shift and schema_filter in ("G1", "G2") else 0)
                - (2 if drop_inverted_local_law_shift and schema_filter is None else 0)
            )
            if n_k != expected_n_k:
                raise RuntimeError(
                    f"Incomplete contrast denominator for seed={seed} schema={schema_filter}: "
                    f"actual={n_k} != expected={expected_n_k}"
                )
        a_ok = sum(1 for k in keys if all_a[k])
        b_ok = sum(1 for k in keys if all_b[k])
        delta = (a_ok - b_ok) / n_k if n_k else 0.0
        seed_deltas.append(delta)
        per_seed[str(seed)] = {
            "pairs": n_k,
            "arm_a_correct": a_ok,
            "arm_b_correct": b_ok,
            "delta": round(delta, 6),
        }

    disc = compute_paired_discordance(all_a, all_b)
    total_pairs = disc["paired_units"]
    arm_a_total = sum(1 for k in all_a if k in all_b and all_a[k])
    arm_b_total = sum(1 for k in all_a if k in all_b and all_b[k])
    return {
        "schema_filter": schema_filter or "ALL",
        "k_seeds": len(seeds),
        "total_pairs": total_pairs,
        "arm_a_correct": arm_a_total,
        "arm_b_correct": arm_b_total,
        "arm_a_rate": round(arm_a_total / total_pairs, 6) if total_pairs else 0.0,
        "arm_b_rate": round(arm_b_total / total_pairs, 6) if total_pairs else 0.0,
        "mean_delta": round(sum(seed_deltas) / len(seed_deltas), 6) if seed_deltas else 0.0,
        "seed_deltas": [round(d, 6) for d in seed_deltas],
        "per_seed": per_seed,
        "discordance": disc,
    }


def _evaluate_paired_contrast(
    *,
    contrast: Mapping[str, Any],
    bootstrap_resamples: int = 10000,
    bootstrap_rng_seed: int = BOOTSTRAP_RNG_SEED_DEFAULT,
    registered_power_assumptions: Mapping[str, Any],
) -> dict[str, Any]:
    """Run exact Wilcoxon, sign test, McNemar, bootstrap CI, and sensitivity analysis."""

    deltas = list(contrast["seed_deltas"])
    wilc = exact_wilcoxon_signed_rank_onesided(deltas)
    sign = exact_sign_test_onesided(deltas)
    disc = contrast["discordance"]
    mcn = exact_mcnemar_onesided(int(disc["a9_only_wins"]), int(disc["comp_only_wins"]))
    ci = seed_cluster_bootstrap_ci(
        deltas,
        n_resamples=bootstrap_resamples,
        alpha=0.05,
        rng_seed=bootstrap_rng_seed,
    )
    n_disc = int(disc["a9_only_wins"]) + int(disc["comp_only_wins"])
    sensitivity = {
        "observed_discordant_pairs": n_disc,
        "observed_discordant_rate": disc["discordant_rate"],
        "mcnemar_power_at_observed_n_win80_alpha0125": exact_binomial_power_onesided(
            n_disc, 0.80, 0.0125
        ),
        "mcnemar_power_at_observed_n_win85_alpha0125": exact_binomial_power_onesided(
            n_disc, 0.85, 0.0125
        ),
        "mcnemar_power_at_observed_n_win90_alpha0125": exact_binomial_power_onesided(
            n_disc, 0.90, 0.0125
        ),
        "exact_sign_test_p_value": sign["p_value"],
        "exact_mcnemar_p_value": mcn["p_value"],
    }
    return {
        "point_estimate": contrast["mean_delta"],
        "arm_a_rate": contrast["arm_a_rate"],
        "arm_b_rate": contrast["arm_b_rate"],
        "confidence_interval": ci,
        "analyzable_n": {
            "k_seeds": contrast["k_seeds"],
            "contrast_pairs": contrast["total_pairs"],
            "nonzero_seeds": wilc["n_nonzero"],
        },
        "information_or_discordance_structure": {
            **disc,
            "wilcoxon_n_positive": wilc["n_positive"],
            "wilcoxon_n_negative": wilc["n_negative"],
            "wilcoxon_n_zero": wilc["n_zero"],
        },
        "raw_p_value_if_used": wilc["p_value"],
        "adjusted_p_value_if_applicable": None,
        "wilcoxon_exact": wilc,
        "sign_test_exact": sign,
        "mcnemar_exact": mcn,
        "registered_power_assumptions": dict(registered_power_assumptions),
        "sensitivity_to_key_information_assumptions": sensitivity,
        "per_seed": contrast["per_seed"],
    }


def evaluate_confirmatory_campaign(
    *,
    plan_config: Mapping[str, Any],
    track_a_bundles: Mapping[str, Mapping[str, Path]],
    track_b_bundles: Mapping[str, Mapping[str, Path]],
    s8_reports: Mapping[str, Mapping[str, Any]],
    bootstrap_resamples: int = 10000,
    bootstrap_rng_seed: int = BOOTSTRAP_RNG_SEED_DEFAULT,
    plan_id_prefix: str | None = None,
    claim_status: str = "candidate_confirmatory_pending_independent_review",
    expected_bundle_sha256_by_name: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Independently re-verify and statistically evaluate a full GI-v0.4 confirmatory campaign.

    Enforces Option A:
    - Primary ``H1``: within-model ``Delta_G2 = P(A9 G2) - P(RAW_HISTORY G2)`` across
      ``K`` unseen seeds with Holm-Bonferroni ``m = 2`` (``0.0125 / 0.025``),
      ``SESOI >= +0.10``, bootstrap 95% CI lower bound ``> 0``, AND mandatory ``G1``
      non-degradation guardrail (``Delta_G1 >= -0.02``).
    - Hierarchical gatekeeping: ``H2``, ``H3``, ``H4`` are evaluated confirmatively on
      a model only if ``H1`` passes on that model.
    - ``E1`` (``A9_NO_EXEMPLARS``) is reported as pre-registered exploratory without
      consuming confirmatory alpha.
    """

    base_plan_id = plan_id_prefix or str(plan_config["plan_id"])
    track_a_cfg = plan_config["tracks"]["track_a_frozen_transfer"]
    track_b_cfg = plan_config["tracks"]["track_b_adaptation_and_efficiency"]
    seeds_a = [int(s) for s in track_a_cfg["seeds"]]
    seeds_b = [int(s) for s in track_b_cfg["seeds"]]
    arms_a = [str(a) for a in track_a_cfg["arms"]]
    arms_b = [str(a) for a in track_b_cfg["arms"]]
    models_cfg = list(plan_config["models"])
    stat_cfg = plan_config["statistical_contract_s2"]
    sesoi_cfg = stat_cfg["SESOI_or_materiality_gate"]

    alpha_family = float(stat_cfg["alpha"])
    h1_min_delta_g2 = float(sesoi_cfg["H1_min_delta_pair_g2"])
    h1_g1_floor = float(sesoi_cfg["H1_g1_non_degradation_floor"])
    h2_min_delta_g2 = float(sesoi_cfg["H2_min_delta_pair_g2"])
    h3_acc_loss_max = float(sesoi_cfg["H3_accuracy_loss_max"])
    h3_stale_max = float(sesoi_cfg["H3_stale_rate_max"])
    h3_min_tok_factor = float(sesoi_cfg["H3_min_token_reduction_factor"])
    h4_max_fa = int(sesoi_cfg["H4_max_false_alarms"])
    h4_max_collateral = float(sesoi_cfg["H4_max_collateral_damage_rate"])

    reg_power = {
        "target_power": stat_cfg["target_power"],
        "planned_test": stat_cfg["planned_test"],
        "expected_information_structure": stat_cfg["expected_information_structure"],
        "sample_size_justification": stat_cfg["sample_size_justification"],
    }

    custody_verifications: dict[str, Any] = {}
    h1_by_model: dict[str, dict[str, Any]] = {}
    h2_by_model: dict[str, dict[str, Any]] = {}
    h3_by_model: dict[str, dict[str, Any]] = {}
    h4_by_model: dict[str, dict[str, Any]] = {}
    e1_by_model: dict[str, dict[str, Any]] = {}
    s8_summary: dict[str, Any] = {}

    for m_cfg in models_cfg:
        fam = str(m_cfg["family"])
        model_id = str(m_cfg["model_id"])

        # Validate §8 characterization completeness
        s8_rep = s8_reports.get(fam)
        if s8_rep is None:
            raise RuntimeError(f"Missing mandatory §8 characterization report for {fam}")
        metrics_s8 = s8_rep.get("sampling_metrics_s8", {})
        missing_s8 = [
            k
            for k in plan_config["model_sampling_characterization_s8"]["required_metrics"]
            if k not in metrics_s8
        ]
        if missing_s8:
            raise RuntimeError(f"Incomplete §8 metrics for {fam}: missing {missing_s8}")
        s8_summary[fam] = {
            "model_id": model_id,
            "sampling_metrics_s8": metrics_s8,
            "total_calls": s8_rep.get("total_calls"),
            "bundle_sha256": s8_rep.get("bundle_sha256"),
        }

        exp_shas = dict(expected_bundle_sha256_by_name or {})

        # Load & independently verify Track A (normal + inverted)
        ta_norm_dir = Path(track_a_bundles[fam]["normal"])
        ta_inv_dir = Path(track_a_bundles[fam]["inverted"])
        ta_norm_recs, ta_norm_ver = _load_track_a_arm_receipts(
            bundle_dir=ta_norm_dir,
            seeds=seeds_a,
            arms=arms_a,
            law_polarity="normal",
            model_id=model_id,
            plan_id=f"{base_plan_id}-track-a-{fam}-normal",
            expected_bundle_sha256=exp_shas.get(ta_norm_dir.name),
        )
        ta_inv_recs, ta_inv_ver = _load_track_a_arm_receipts(
            bundle_dir=ta_inv_dir,
            seeds=seeds_a,
            arms=arms_a,
            law_polarity="inverted",
            model_id=model_id,
            plan_id=f"{base_plan_id}-track-a-{fam}-inverted",
            expected_bundle_sha256=exp_shas.get(ta_inv_dir.name),
        )

        # Load & independently verify Track B (normal + inverted)
        tb_norm_dir = Path(track_b_bundles[fam]["normal"])
        tb_inv_dir = Path(track_b_bundles[fam]["inverted"])
        tb_norm_recs, tb_norm_ver = _load_track_b_receipts(
            bundle_dir=tb_norm_dir,
            seeds=seeds_b,
            arms=arms_b,
            law_polarity="normal",
            model_id=model_id,
            plan_id=f"{base_plan_id}-track-b-{fam}-normal",
            expected_bundle_sha256=exp_shas.get(tb_norm_dir.name),
        )
        tb_inv_recs, tb_inv_ver = _load_track_b_receipts(
            bundle_dir=tb_inv_dir,
            seeds=seeds_b,
            arms=arms_b,
            law_polarity="inverted",
            model_id=model_id,
            plan_id=f"{base_plan_id}-track-b-{fam}-inverted",
            expected_bundle_sha256=exp_shas.get(tb_inv_dir.name),
        )

        custody_verifications[fam] = {
            "track_a_normal": ta_norm_ver,
            "track_a_inverted": ta_inv_ver,
            "track_b_normal": tb_norm_ver,
            "track_b_inverted": tb_inv_ver,
        }

        # --- H1: A9_ABSTRACT_PRINCIPLES vs RAW_HISTORY_LLM (Primary: G2; Guardrail: G1) ---
        h1_g2_raw = _seed_level_pair_deltas(
            normal_receipts_a=ta_norm_recs["A9_ABSTRACT_PRINCIPLES"],
            inverted_receipts_a=ta_inv_recs["A9_ABSTRACT_PRINCIPLES"],
            normal_receipts_b=ta_norm_recs["RAW_HISTORY_LLM"],
            inverted_receipts_b=ta_inv_recs["RAW_HISTORY_LLM"],
            seeds=seeds_a,
            schema_filter="G2",
            expected_pairs_per_seed_polarity=3,
        )
        h1_g2_one_law = _seed_level_pair_deltas(
            normal_receipts_a=ta_norm_recs["A9_ABSTRACT_PRINCIPLES"],
            inverted_receipts_a=ta_inv_recs["A9_ABSTRACT_PRINCIPLES"],
            normal_receipts_b=ta_norm_recs["RAW_HISTORY_LLM"],
            inverted_receipts_b=ta_inv_recs["RAW_HISTORY_LLM"],
            seeds=seeds_a,
            schema_filter="G2",
            expected_pairs_per_seed_polarity=3,
            drop_inverted_local_law_shift=True,
        )
        h1_g1_raw = _seed_level_pair_deltas(
            normal_receipts_a=ta_norm_recs["A9_ABSTRACT_PRINCIPLES"],
            inverted_receipts_a=ta_inv_recs["A9_ABSTRACT_PRINCIPLES"],
            normal_receipts_b=ta_norm_recs["RAW_HISTORY_LLM"],
            inverted_receipts_b=ta_inv_recs["RAW_HISTORY_LLM"],
            seeds=seeds_a,
            schema_filter="G1",
            expected_pairs_per_seed_polarity=3,
        )
        h1_all_raw = _seed_level_pair_deltas(
            normal_receipts_a=ta_norm_recs["A9_ABSTRACT_PRINCIPLES"],
            inverted_receipts_a=ta_inv_recs["A9_ABSTRACT_PRINCIPLES"],
            normal_receipts_b=ta_norm_recs["RAW_HISTORY_LLM"],
            inverted_receipts_b=ta_inv_recs["RAW_HISTORY_LLM"],
            seeds=seeds_a,
            schema_filter=None,
            expected_pairs_per_seed_polarity=6,
        )
        h1_eval = _evaluate_paired_contrast(
            contrast=h1_g2_raw,
            bootstrap_resamples=bootstrap_resamples,
            bootstrap_rng_seed=bootstrap_rng_seed,
            registered_power_assumptions=reg_power,
        )
        h1_one_law_wilc = exact_wilcoxon_signed_rank_onesided(h1_g2_one_law["seed_deltas"])
        h1_one_law_mcn = exact_mcnemar_onesided(
            int(h1_g2_one_law["discordance"]["a9_only_wins"]),
            int(h1_g2_one_law["discordance"]["comp_only_wins"]),
        )
        h1_eval["sensitivity_to_key_information_assumptions"]["one_copy_of_law_g2"] = {
            "total_pairs": h1_g2_one_law["total_pairs"],
            "arm_a_correct": h1_g2_one_law["arm_a_correct"],
            "arm_b_correct": h1_g2_one_law["arm_b_correct"],
            "mean_delta": h1_g2_one_law["mean_delta"],
            "wilcoxon_p_value": h1_one_law_wilc["p_value"],
            "mcnemar_p_value": h1_one_law_mcn["p_value"],
            "discordance": h1_g2_one_law["discordance"],
        }
        h1_eval["g1_non_degradation_guardrail"] = {
            "delta_g1": h1_g1_raw["mean_delta"],
            "a9_g1_rate": h1_g1_raw["arm_a_rate"],
            "raw_history_g1_rate": h1_g1_raw["arm_b_rate"],
            "floor_required": h1_g1_floor,
            "passed": h1_g1_raw["mean_delta"] >= h1_g1_floor - 1e-12,
            "discordance": h1_g1_raw["discordance"],
        }
        h1_eval["combined_g1_g2_secondary"] = _evaluate_paired_contrast(
            contrast=h1_all_raw,
            bootstrap_resamples=bootstrap_resamples,
            bootstrap_rng_seed=bootstrap_rng_seed,
            registered_power_assumptions=reg_power,
        )
        h1_eval["descriptive_all_arms"] = {
            arm_id: {
                "normal": _score_arm_receipts(ta_norm_recs[arm_id]),
                "inverted": _score_arm_receipts(ta_inv_recs[arm_id]),
            }
            for arm_id in arms_a
        }
        h1_by_model[fam] = h1_eval

        # --- H2: A9_ABSTRACT_PRINCIPLES vs A9_MINUS_M5 (G2 primary, G1+ALL reported) ---
        h2_g2_raw = _seed_level_pair_deltas(
            normal_receipts_a=ta_norm_recs["A9_ABSTRACT_PRINCIPLES"],
            inverted_receipts_a=ta_inv_recs["A9_ABSTRACT_PRINCIPLES"],
            normal_receipts_b=ta_norm_recs["A9_MINUS_M5"],
            inverted_receipts_b=ta_inv_recs["A9_MINUS_M5"],
            seeds=seeds_a,
            schema_filter="G2",
            expected_pairs_per_seed_polarity=3,
        )
        h2_g1_raw = _seed_level_pair_deltas(
            normal_receipts_a=ta_norm_recs["A9_ABSTRACT_PRINCIPLES"],
            inverted_receipts_a=ta_inv_recs["A9_ABSTRACT_PRINCIPLES"],
            normal_receipts_b=ta_norm_recs["A9_MINUS_M5"],
            inverted_receipts_b=ta_inv_recs["A9_MINUS_M5"],
            seeds=seeds_a,
            schema_filter="G1",
            expected_pairs_per_seed_polarity=3,
        )
        h2_all_raw = _seed_level_pair_deltas(
            normal_receipts_a=ta_norm_recs["A9_ABSTRACT_PRINCIPLES"],
            inverted_receipts_a=ta_inv_recs["A9_ABSTRACT_PRINCIPLES"],
            normal_receipts_b=ta_norm_recs["A9_MINUS_M5"],
            inverted_receipts_b=ta_inv_recs["A9_MINUS_M5"],
            seeds=seeds_a,
            schema_filter=None,
            expected_pairs_per_seed_polarity=6,
        )
        h2_eval = _evaluate_paired_contrast(
            contrast=h2_g2_raw,
            bootstrap_resamples=bootstrap_resamples,
            bootstrap_rng_seed=bootstrap_rng_seed,
            registered_power_assumptions=reg_power,
        )
        h2_eval["g1_ablation"] = {
            "delta_g1": h2_g1_raw["mean_delta"],
            "a9_g1_rate": h2_g1_raw["arm_a_rate"],
            "a9_minus_m5_g1_rate": h2_g1_raw["arm_b_rate"],
            "discordance": h2_g1_raw["discordance"],
        }
        h2_eval["combined_g1_g2_secondary"] = {
            "delta_all": h2_all_raw["mean_delta"],
            "discordance": h2_all_raw["discordance"],
        }
        h2_by_model[fam] = h2_eval

        # --- H3: Hybrid Efficiency (Track B efficiency branch: A9 vs RAW_HISTORY_LLM) ---
        eff_a9 = tb_norm_recs["A9_ABSTRACT_PRINCIPLES"]["efficiency"] + (
            tb_inv_recs["A9_ABSTRACT_PRINCIPLES"]["efficiency"]
        )
        eff_rh = tb_norm_recs["RAW_HISTORY_LLM"]["efficiency"] + (
            tb_inv_recs["RAW_HISTORY_LLM"]["efficiency"]
        )
        a9_eff_n = len(eff_a9)
        rh_eff_n = len(eff_rh)
        expected_eff_n = len(seeds_b) * 2 * 4
        if a9_eff_n != expected_eff_n or rh_eff_n != expected_eff_n:
            raise RuntimeError(
                f"Incomplete H3 efficiency denominator for {fam}: "
                f"a9={a9_eff_n}, rh={rh_eff_n}, expected={expected_eff_n}"
            )
        a9_eff_ok = sum(
            1 for r in eff_a9 if bool(r.get("model_credited_succeeded", r["succeeded"]))
        )
        rh_eff_ok = sum(
            1 for r in eff_rh if bool(r.get("model_credited_succeeded", r["succeeded"]))
        )
        a9_eff_acc = a9_eff_ok / a9_eff_n if a9_eff_n else 0.0
        rh_eff_acc = rh_eff_ok / rh_eff_n if rh_eff_n else 0.0
        acc_loss = round(max(0.0, rh_eff_acc - a9_eff_acc), 6)

        a9_traps = [r for r in eff_a9 if bool(r.get("is_trap"))]
        expected_traps_n = len(seeds_b) * 2
        if len(a9_traps) != expected_traps_n:
            raise RuntimeError(
                f"Incomplete H3 trap denominator for {fam}: "
                f"actual={len(a9_traps)} != expected={expected_traps_n}"
            )
        stale_errs = sum(
            1 for r in a9_traps if not bool(r.get("model_credited_succeeded", r["succeeded"]))
        )
        stale_rate = round(stale_errs / len(a9_traps), 6) if a9_traps else 0.0

        a9_toks = sum(int(r["input_tokens"]) + int(r["output_tokens"]) for r in eff_a9)
        rh_toks = sum(int(r["input_tokens"]) + int(r["output_tokens"]) for r in eff_rh)
        tok_factor = round(rh_toks / a9_toks, 4) if a9_toks > 0 else math.inf

        # Seed-level token savings per seed (RH tokens - A9 tokens)
        seed_tok_savings: list[float] = []
        for s in seeds_b:
            s_a9 = sum(
                int(r["input_tokens"]) + int(r["output_tokens"])
                for r in eff_a9
                if int(r["_seed"]) == s
            )
            s_rh = sum(
                int(r["input_tokens"]) + int(r["output_tokens"])
                for r in eff_rh
                if int(r["_seed"]) == s
            )
            seed_tok_savings.append(float(s_rh - s_a9))
        h3_wilc = exact_wilcoxon_signed_rank_onesided(seed_tok_savings)
        h3_ci = seed_cluster_bootstrap_ci(
            seed_tok_savings,
            n_resamples=bootstrap_resamples,
            alpha=0.05,
            rng_seed=bootstrap_rng_seed,
        )
        h3_by_model[fam] = {
            "point_estimate": {
                "token_reduction_factor": tok_factor,
                "mean_token_savings_per_seed": h3_ci["point_estimate"],
                "a9_accuracy": round(a9_eff_acc, 6),
                "raw_history_accuracy": round(rh_eff_acc, 6),
                "accuracy_loss": acc_loss,
                "stale_rule_error_rate": stale_rate,
            },
            "confidence_interval": h3_ci,
            "analyzable_n": {
                "k_seeds": len(seeds_b),
                "efficiency_decisions": a9_eff_n,
                "trap_decisions": len(a9_traps),
            },
            "information_or_discordance_structure": {
                "a9_total_tokens": a9_toks,
                "raw_history_total_tokens": rh_toks,
                "a9_llm_calls": sum(int(r["llm_calls"]) for r in eff_a9),
                "raw_history_llm_calls": sum(int(r["llm_calls"]) for r in eff_rh),
                "seed_token_savings": seed_tok_savings,
            },
            "raw_p_value_if_used": h3_wilc["p_value"],
            "adjusted_p_value_if_applicable": None,
            "wilcoxon_exact": h3_wilc,
            "registered_power_assumptions": {
                "target_gates": {
                    "accuracy_loss_max": h3_acc_loss_max,
                    "stale_rate_max": h3_stale_max,
                    "min_token_reduction_factor": h3_min_tok_factor,
                },
                "pilot_baseline": "10.06x-11.32x token reduction, 0.0% stale error",
            },
            "sensitivity_to_key_information_assumptions": {
                "a9_malformed_count": sum(1 for r in eff_a9 if bool(r.get("malformed", False))),
                "raw_history_malformed_count": sum(
                    1 for r in eff_rh if bool(r.get("malformed", False))
                ),
            },
        }

        # --- H4: Interactive Adaptation Safety (Track B noisy_stable + single_family_shift) ---
        noisy_a9 = tb_norm_recs["A9_ABSTRACT_PRINCIPLES"]["adaptation_noisy_stable"] + (
            tb_inv_recs["A9_ABSTRACT_PRINCIPLES"]["adaptation_noisy_stable"]
        )
        shift_a9 = tb_norm_recs["A9_ABSTRACT_PRINCIPLES"]["adaptation_single_family_shift"] + (
            tb_inv_recs["A9_ABSTRACT_PRINCIPLES"]["adaptation_single_family_shift"]
        )
        # Count unique suspended principles per (seed, polarity) episode in noisy_stable
        fa_events = [r for r in noisy_a9 if r.get("suspended_principle")]
        fa_count = len(fa_events)
        n_episodes = len(seeds_b) * 2
        active_m5_opps = n_episodes * 4  # 4 active M5 principles per episode
        tested_fam_opps = n_episodes * 3
        noise_flip_trials = sum(1 for r in noisy_a9 if bool(r.get("noise_flip", False)))
        if len(noisy_a9) != n_episodes * 6 or noise_flip_trials != n_episodes:
            raise RuntimeError(
                f"Incomplete H4 noisy_stable denominator for {fam}: "
                f"decisions={len(noisy_a9)} (expected {n_episodes * 6}), "
                f"noise_flips={noise_flip_trials} (expected {n_episodes})"
            )

        intact_shift = [r for r in shift_a9 if not bool(r.get("is_shifted_family", False))]
        intact_errs = sum(
            1 for r in intact_shift if not bool(r.get("model_credited_succeeded", r["succeeded"]))
        )
        intact_n = len(intact_shift)
        if len(shift_a9) != n_episodes * 8 or intact_n != n_episodes * 4:
            raise RuntimeError(
                f"Incomplete H4 single_family_shift denominator for {fam}: "
                f"decisions={len(shift_a9)} (expected {n_episodes * 8}), "
                f"intact={intact_n} (expected {n_episodes * 4})"
            )
        collateral_rate = round(intact_errs / intact_n, 6) if intact_n else 0.0

        # Exact upper 95% Clopper-Pearson bound on false-alarm rate (0/N -> 1 - 0.05^(1/N))
        fa_rate = round(fa_count / active_m5_opps, 6) if active_m5_opps else 0.0
        fa_upper_95 = (
            round(1.0 - (0.05 ** (1.0 / active_m5_opps)), 6)
            if fa_count == 0 and active_m5_opps > 0
            else None
        )
        # Seed-level intact error rate for bootstrap CI
        seed_collat: list[float] = []
        for s in seeds_b:
            s_recs = [r for r in intact_shift if int(r["_seed"]) == s]
            s_err = sum(
                1 for r in s_recs if not bool(r.get("model_credited_succeeded", r["succeeded"]))
            )
            seed_collat.append(s_err / len(s_recs) if s_recs else 0.0)
        h4_collat_ci = seed_cluster_bootstrap_ci(
            seed_collat,
            n_resamples=bootstrap_resamples,
            alpha=0.05,
            rng_seed=bootstrap_rng_seed,
        )
        # Post-shift recovery telemetry (descriptive)
        rec_trials_list: list[int] = []
        for s in seeds_b:
            for pol in ("normal", "inverted"):
                ep_shifted = [
                    r
                    for r in shift_a9
                    if int(r["_seed"]) == s
                    and str(r["_law_polarity"]) == pol
                    and bool(r.get("is_shifted_family", False))
                ]
                ep_shifted.sort(key=lambda r: int(r["step"]))
                for idx_sh, rec in enumerate(ep_shifted):
                    if bool(rec.get("model_credited_succeeded", rec["succeeded"])):
                        rec_trials_list.append(idx_sh)
                        break

        h4_by_model[fam] = {
            "point_estimate": {
                "false_alarm_count": fa_count,
                "false_alarm_rate_active_m5": fa_rate,
                "collateral_damage_rate": collateral_rate,
                "intact_errors": intact_errs,
                "shift_recovery_episodes": len(rec_trials_list),
                "mean_trials_to_recovery": (
                    round(sum(rec_trials_list) / len(rec_trials_list), 4)
                    if rec_trials_list
                    else None
                ),
            },
            "confidence_interval": {
                "false_alarm_upper_95_clopper_pearson": fa_upper_95,
                "collateral_damage_bootstrap_95": h4_collat_ci,
            },
            "analyzable_n": {
                "k_seeds": len(seeds_b),
                "noisy_stable_episodes": n_episodes,
                "active_m5_principle_opportunities": active_m5_opps,
                "tested_family_opportunities": tested_fam_opps,
                "noise_flip_trials": noise_flip_trials,
                "intact_decisions": intact_n,
            },
            "information_or_discordance_structure": {
                "false_alarm_events": [
                    {
                        "seed": r["_seed"],
                        "polarity": r["_law_polarity"],
                        "principle": r["suspended_principle"],
                    }
                    for r in fa_events
                ],
                "seed_collateral_rates": [round(x, 6) for x in seed_collat],
            },
            "raw_p_value_if_used": None,
            "adjusted_p_value_if_applicable": None,
            "registered_power_assumptions": {
                "safety_gate": {
                    "max_false_alarms": h4_max_fa,
                    "active_m5_denominator": active_m5_opps,
                    "max_collateral_damage_rate": h4_max_collateral,
                }
            },
            "sensitivity_to_key_information_assumptions": {
                "false_alarm_rate_over_tested_families": (
                    round(fa_count / tested_fam_opps, 6) if tested_fam_opps else 0.0
                ),
                "false_alarm_rate_over_noise_flips": (
                    round(fa_count / noise_flip_trials, 6) if noise_flip_trials else 0.0
                ),
                "shift_malformed_count": sum(
                    1 for r in shift_a9 if bool(r.get("malformed", False))
                ),
            },
        }

        # --- E1 (Pre-Registered Exploratory, zero confirmatory alpha): A9_NO_EXEMPLARS ---
        if "A9_NO_EXEMPLARS" in ta_norm_recs:
            e1_vs_rh_g2 = _seed_level_pair_deltas(
                normal_receipts_a=ta_norm_recs["A9_NO_EXEMPLARS"],
                inverted_receipts_a=ta_inv_recs["A9_NO_EXEMPLARS"],
                normal_receipts_b=ta_norm_recs["RAW_HISTORY_LLM"],
                inverted_receipts_b=ta_inv_recs["RAW_HISTORY_LLM"],
                seeds=seeds_a,
                schema_filter="G2",
                expected_pairs_per_seed_polarity=3,
            )
            e1_vs_rh_all = _seed_level_pair_deltas(
                normal_receipts_a=ta_norm_recs["A9_NO_EXEMPLARS"],
                inverted_receipts_a=ta_inv_recs["A9_NO_EXEMPLARS"],
                normal_receipts_b=ta_norm_recs["RAW_HISTORY_LLM"],
                inverted_receipts_b=ta_inv_recs["RAW_HISTORY_LLM"],
                seeds=seeds_a,
                schema_filter=None,
                expected_pairs_per_seed_polarity=6,
            )
            e1_gap_g2 = _seed_level_pair_deltas(
                normal_receipts_a=ta_norm_recs["A9_ABSTRACT_PRINCIPLES"],
                inverted_receipts_a=ta_inv_recs["A9_ABSTRACT_PRINCIPLES"],
                normal_receipts_b=ta_norm_recs["A9_NO_EXEMPLARS"],
                inverted_receipts_b=ta_inv_recs["A9_NO_EXEMPLARS"],
                seeds=seeds_a,
                schema_filter="G2",
                expected_pairs_per_seed_polarity=3,
            )
            eval_noex_rh = _evaluate_paired_contrast(
                contrast=e1_vs_rh_g2,
                bootstrap_resamples=bootstrap_resamples,
                bootstrap_rng_seed=bootstrap_rng_seed,
                registered_power_assumptions={
                    "exploratory": True,
                    "consumes_confirmatory_alpha": False,
                },
            )
            eval_full_noex = _evaluate_paired_contrast(
                contrast=e1_gap_g2,
                bootstrap_resamples=bootstrap_resamples,
                bootstrap_rng_seed=bootstrap_rng_seed,
                registered_power_assumptions={
                    "exploratory": True,
                    "consumes_confirmatory_alpha": False,
                },
            )
            if e1_vs_rh_g2["mean_delta"] >= 0.10 and e1_gap_g2["mean_delta"] <= 0.05:
                mech_interp = "abstract_structural_principles_drive_transfer"
            elif e1_gap_g2["mean_delta"] >= 0.10:
                mech_interp = "curated_anonymized_exemplars_plus_exclusion_rules_drive_transfer"
            else:
                mech_interp = "mixed_abstraction_and_exemplar_contribution"

            e1_by_model[fam] = {
                "consumes_confirmatory_alpha": False,
                "mechanistic_classification": mech_interp,
                "a9_no_exemplars_vs_raw_history_g2": eval_noex_rh,
                "a9_full_vs_a9_no_exemplars_g2": eval_full_noex,
                "a9_no_exemplars_vs_raw_history_all": {
                    "mean_delta": e1_vs_rh_all["mean_delta"],
                    "arm_a_rate": e1_vs_rh_all["arm_a_rate"],
                    "arm_b_rate": e1_vs_rh_all["arm_b_rate"],
                    "discordance": e1_vs_rh_all["discordance"],
                },
            }

    # --- Holm-Bonferroni Adjustments & Hierarchical Gatekeeping Across Models ---
    h1_adj = holm_bonferroni_adjust(
        {fam: float(h1_by_model[fam]["raw_p_value_if_used"]) for fam in h1_by_model}
    )
    h2_adj = holm_bonferroni_adjust(
        {fam: float(h2_by_model[fam]["raw_p_value_if_used"]) for fam in h2_by_model}
    )
    h3_adj = holm_bonferroni_adjust(
        {fam: float(h3_by_model[fam]["raw_p_value_if_used"]) for fam in h3_by_model}
    )

    decisions: dict[str, dict[str, Any]] = {}
    for fam in h1_by_model:
        h1_by_model[fam]["adjusted_p_value_if_applicable"] = h1_adj[fam]
        h2_by_model[fam]["adjusted_p_value_if_applicable"] = h2_adj[fam]
        h3_by_model[fam]["adjusted_p_value_if_applicable"] = h3_adj[fam]

        h1_ci_lo = float(h1_by_model[fam]["confidence_interval"]["percentile_ci"][0])
        h1_g1_ok = bool(h1_by_model[fam]["g1_non_degradation_guardrail"]["passed"])
        h1_passed = (
            h1_adj[fam] <= alpha_family
            and float(h1_by_model[fam]["point_estimate"]) >= h1_min_delta_g2 - 1e-12
            and h1_ci_lo > 0.0
            and h1_g1_ok
        )
        h1_by_model[fam]["passed"] = h1_passed

        # Hierarchical gatekeeping: H2, H3, H4 evaluated confirmatively only if H1 passes
        h2_ci_lo = float(h2_by_model[fam]["confidence_interval"]["percentile_ci"][0])
        h2_passed = (
            h1_passed
            and h2_adj[fam] <= alpha_family
            and float(h2_by_model[fam]["point_estimate"]) >= h2_min_delta_g2 - 1e-12
            and h2_ci_lo > 0.0
        )
        h2_by_model[fam]["gated_on_h1"] = h1_passed
        h2_by_model[fam]["passed"] = h2_passed

        h3_pt = h3_by_model[fam]["point_estimate"]
        h3_passed = (
            h1_passed
            and h3_adj[fam] <= alpha_family
            and float(h3_pt["accuracy_loss"]) <= h3_acc_loss_max + 1e-12
            and float(h3_pt["stale_rule_error_rate"]) <= h3_stale_max + 1e-12
            and float(h3_pt["token_reduction_factor"]) >= h3_min_tok_factor - 1e-12
        )
        h3_by_model[fam]["gated_on_h1"] = h1_passed
        h3_by_model[fam]["passed"] = h3_passed

        h4_pt = h4_by_model[fam]["point_estimate"]
        h4_passed = (
            h1_passed
            and int(h4_pt["false_alarm_count"]) <= h4_max_fa
            and float(h4_pt["collateral_damage_rate"]) <= h4_max_collateral + 1e-12
        )
        h4_by_model[fam]["gated_on_h1"] = h1_passed
        h4_by_model[fam]["passed"] = h4_passed

        decisions[fam] = {
            "H1_transfer_g2_primary": h1_passed,
            "H1_g1_non_degradation": h1_g1_ok,
            "H2_m5_ablation": h2_passed,
            "H3_hybrid_efficiency": h3_passed,
            "H4_adaptation_safety": h4_passed,
        }

    both_h1 = all(decisions[f]["H1_transfer_g2_primary"] for f in decisions)
    any_h1 = any(decisions[f]["H1_transfer_g2_primary"] for f in decisions)
    candidate_transition = (
        "proposed -> model_generalized (candidate)"
        if both_h1
        else (
            "proposed -> discovery_supported (single-model candidate)"
            if any_h1
            else "no_promotion"
        )
    )

    return {
        "schema": "rw-gi-v0.4-confirmatory-evaluation-v1",
        "plan_id": base_plan_id,
        "claim_status": claim_status,
        "authority_separation": plan_config["authority_separation"],
        "candidate_registry_transition": candidate_transition,
        "model_sampling_characterization_s8": s8_summary,
        "custody_verifications": custody_verifications,
        "decisions_by_model": decisions,
        "hypotheses": {
            "H1_transfer_g2_primary": h1_by_model,
            "H2_m5_ablation": h2_by_model,
            "H3_hybrid_efficiency": h3_by_model,
            "H4_adaptation_safety": h4_by_model,
            "E1_no_exemplars_exploratory": e1_by_model,
        },
    }


# ---------------------------------------------------------------------------
# 5. End-to-End Confirmatory Campaign Helper (Offline-Mock or Live Backend)
# ---------------------------------------------------------------------------


def run_confirmatory_campaign(
    *,
    plan_path: Path,
    output_root: Path,
    backend_factory: Any,
    archive_dir: Path | None = None,
    secondary_archive_dir: Path | None = None,
    stages: Sequence[str] = ("s8", "track_a", "track_b", "evaluate"),
    s8_n_prompts: int = 12,
    s8_n_replicates: int = 5,
    bootstrap_resamples: int = 10000,
    run_clean_room_restore: bool = True,
    claim_status: str = "candidate_confirmatory_pending_independent_review",
) -> dict[str, Any]:
    """Execute selected confirmatory stages with deterministic plan-bound custody."""

    plan_config = json.loads(plan_path.read_text(encoding="utf-8"))
    plan_sha256 = sha256_file(plan_path)
    base_plan_id = str(plan_config["plan_id"])
    output_root.mkdir(parents=True, exist_ok=True)
    effective_archive_dir = archive_dir or (output_root / "archives")
    effective_archive_dir.mkdir(parents=True, exist_ok=True)

    track_a_cfg = plan_config["tracks"]["track_a_frozen_transfer"]
    track_b_cfg = plan_config["tracks"]["track_b_adaptation_and_efficiency"]
    seeds_a = [int(s) for s in track_a_cfg["seeds"]]
    seeds_b = [int(s) for s in track_b_cfg["seeds"]]
    arms_a = [str(a) for a in track_a_cfg["arms"]]
    arms_b = [str(a) for a in track_b_cfg["arms"]]
    polarities_a = [str(p) for p in track_a_cfg["polarities"]]
    polarities_b = [str(p) for p in track_b_cfg["polarities"]]

    custody_anchors: list[dict[str, Any]] = []
    s8_reports: dict[str, dict[str, Any]] = {}
    track_a_dirs: dict[str, dict[str, Path]] = {}
    track_b_dirs: dict[str, dict[str, Path]] = {}

    for m_cfg in plan_config["models"]:
        fam = str(m_cfg["family"])
        model_id = str(m_cfg["model_id"])
        track_a_dirs[fam] = {}
        track_b_dirs[fam] = {}

        # Stage 1: §8 Sampling Characterization
        s8_dir = output_root / f"s8_characterization_{fam}"
        if "s8" in stages:
            backend_s8 = backend_factory(fam, model_id, "s8")
            s8_rep = run_s8_sampling_characterization(
                custody_dir=s8_dir,
                llm_backend=backend_s8,
                n_replicates=s8_n_replicates,
                n_prompts=s8_n_prompts,
            )
            anchor = seal_and_verify_confirmatory_bundle(
                custody_dir=s8_dir,
                archive_dir=effective_archive_dir,
                plan=None,
                secondary_archive_dir=secondary_archive_dir,
                run_clean_room_subprocess=run_clean_room_restore,
            )
            custody_anchors.append(anchor)
            s8_reports[fam] = s8_rep
        elif (s8_dir / "s8-characterization-report.json").is_file():
            s8_reports[fam] = json.loads(
                (s8_dir / "s8-characterization-report.json").read_text(encoding="utf-8")
            )

        # Stage 2: Track A (Frozen Transfer)
        for pol in polarities_a:
            ta_dir = output_root / f"track_a_{fam}_{pol}"
            track_a_dirs[fam][pol] = ta_dir
            ta_plan_id = f"{base_plan_id}-track-a-{fam}-{pol}"
            if "track_a" in stages:
                backend_a = backend_factory(fam, model_id, "track_a")
                ta_plan = FrozenExperimentPlan(
                    plan_id=ta_plan_id,
                    seeds=tuple(seeds_a),
                    arms=tuple(arms_a),
                    branches=("transfer",),
                    expected_transfer_pairs=GI_V04_2_EXPECTED_PAIRS,
                    law_polarity=pol,
                    executor_id=backend_a.model_id,
                )
                # Strict seed/bundle-boundary resume: reuse ONLY if BOTH checksums AND manifest
                # verify cleanly (never silently reseal a tampered existing bundle).
                manifest_path = ta_dir / "gi-v04-manifest.json"
                already_valid = (
                    manifest_path.is_file()
                    and (ta_dir / "CUSTODY_SHA256SUMS.json").is_file()
                    and verify_custody_checksum_manifest(ta_dir)["verified"]
                    and verify_gi_v04_manifest(manifest_path, ta_plan)["verified"]
                )
                if not already_valid:
                    run_gi_v04_2_transfer_pilot(
                        custody_dir=ta_dir,
                        llm_backend=backend_a,
                        seeds=seeds_a,
                        arms=arms_a,
                        law_polarity=pol,
                        plan_id=ta_plan_id,
                        claim_status=claim_status,
                    )
                anchor = seal_and_verify_confirmatory_bundle(
                    custody_dir=ta_dir,
                    archive_dir=effective_archive_dir,
                    plan=ta_plan,
                    secondary_archive_dir=secondary_archive_dir,
                    run_clean_room_subprocess=run_clean_room_restore,
                )
                custody_anchors.append(anchor)

        # Stage 3: Track B (Interactive Adaptation & Hybrid Efficiency)
        for pol in polarities_b:
            tb_dir = output_root / f"track_b_{fam}_{pol}"
            track_b_dirs[fam][pol] = tb_dir
            tb_plan_id = f"{base_plan_id}-track-b-{fam}-{pol}"
            if "track_b" in stages:
                backend_b = backend_factory(fam, model_id, "track_b")
                tb_plan = FrozenExperimentPlan(
                    plan_id=tb_plan_id,
                    seeds=tuple(seeds_b),
                    arms=tuple(arms_b),
                    branches=TRACK_B_CANONICAL_BRANCHES,
                    expected_transfer_pairs=(),
                    expected_schema_levels=("G1",),
                    law_polarity=pol,
                    executor_id=backend_b.model_id,
                )
                manifest_path = tb_dir / "gi-v04-manifest.json"
                already_valid = (
                    manifest_path.is_file()
                    and (tb_dir / "CUSTODY_SHA256SUMS.json").is_file()
                    and verify_custody_checksum_manifest(tb_dir)["verified"]
                    and verify_gi_v04_manifest(manifest_path, tb_plan)["verified"]
                )
                if not already_valid:
                    run_gi_v04_3_suite(
                        custody_dir=tb_dir,
                        llm_backend=backend_b,
                        seeds=seeds_b,
                        arms=arms_b,
                        law_polarity=pol,
                        plan_id=tb_plan_id,
                        claim_status=claim_status,
                    )
                anchor = seal_and_verify_confirmatory_bundle(
                    custody_dir=tb_dir,
                    archive_dir=effective_archive_dir,
                    plan=tb_plan,
                    secondary_archive_dir=secondary_archive_dir,
                    run_clean_room_subprocess=run_clean_room_restore,
                )
                custody_anchors.append(anchor)

    evaluation: dict[str, Any] | None = None
    if "evaluate" in stages:
        evaluation = evaluate_confirmatory_campaign(
            plan_config=plan_config,
            track_a_bundles=track_a_dirs,
            track_b_bundles=track_b_dirs,
            s8_reports=s8_reports,
            bootstrap_resamples=bootstrap_resamples,
            plan_id_prefix=base_plan_id,
            claim_status=claim_status,
        )
        eval_path = output_root / "gi-v04-confirmatory-evaluation.json"
        eval_path.write_text(json.dumps(evaluation, indent=2, sort_keys=True), encoding="utf-8")

    summary = {
        "plan_id": base_plan_id,
        "plan_sha256": plan_sha256,
        "stages": list(stages),
        "custody_anchors": custody_anchors,
        "evaluation": evaluation,
    }
    summary_path = output_root / "gi-v04-confirmatory-run-summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    return summary


def make_offline_mock_backend_factory() -> Any:
    """Create a model-tagged offline mock backend factory for zero-GPU end-to-end drills."""

    def _factory(_family: str, model_id: str, stage: str) -> GIV04LLMBackend:
        if stage == "track_b":
            return AdaptiveMockLLMBackend(model_id=model_id)
        return MockTransferLLMBackend(model_id=model_id)

    return _factory


__all__ = [
    "GI_V04_2_ARMS",
    "GI_V04_CONFIRMATORY_ARMS",
    "S8_CHARACTERIZATION_SEED",
    "TRACK_B_CANONICAL_BRANCHES",
    "evaluate_confirmatory_campaign",
    "exact_binomial_power_onesided",
    "exact_mcnemar_onesided",
    "exact_sign_test_onesided",
    "exact_wilcoxon_signed_rank_onesided",
    "holm_bonferroni_adjust",
    "make_offline_mock_backend_factory",
    "run_confirmatory_campaign",
    "run_s8_sampling_characterization",
    "seal_and_verify_confirmatory_bundle",
    "seed_cluster_bootstrap_ci",
    "sha256_file",
]
