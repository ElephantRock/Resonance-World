"""GI-v0.5 Selective Confirmatory Runner, Custody Archiver & Independent Evaluator.

Implements the GI-v0.5 Track A confirmatory contract (Option A, planned N=40 seeds)
from ``docs/gi-v05-design-spec.md`` §8 without mutating any frozen ``GI-v0.4`` module
or historical pilot output:

- **Selective shared-control execution:** Runs ``Dq``/``Eq`` ONCE on executor ``Q`` and
  ``Dg``/``Eg`` ONCE on executor ``G`` per ``(seed, polarity, case)``.
- **Atomic per-seed Checkpoint / Resume with Zero-Peeking:** Saves each completed seed
  atomically under ``_checkpoints/seed_<seed>.json`` and strictly forbids computing any
  p-values or gate verdicts until all ``N`` seeds finish.
- **Anchored frozen-book transfer (``Y`` & ``Y_noex``):** Verifies SHA-256 of ``B``'s
  canonicalized frozen books against its anchor before running ``G``.
- **Independent tamper-proof rescoring (``evaluate_gi_v05_confirmatory_bundle``):**
  Verifies ``CUSTODY_SHA256SUMS.json``, enforces ``acceptor_id != proposer_id``,
  recomputes all primary gates (``induce``, ``value``, ``portable``) under
  ``bounded_test(stake=0.9)`` + ``max(p_i)`` + Holm step-down at ``FWER <= 0.05``,
  enforces failed-book zeroing (including ``local_law_shift`` side ``B`` polarity swap),
  unconditional ``raw_brier`` with full world coverage, per-book 14-decision economic
  gates, mandatory ``diagnostic_ceiling`` (``B`` vs ``C``), and all operational guards.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import shutil
import tarfile
import tempfile
from collections import Counter
from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from resonance_world.experimental_runtime.gi_v04_arena import (
    verify_custody_checksum_manifest,
    write_custody_checksum_manifest,
)
from resonance_world.experimental_runtime.gi_v04_transfer import GIV04LLMBackend
from resonance_world.experimental_runtime.gi_v05_arena import (
    _G2_CANONICAL_PAIR_IDS,
    AdaptiveNeutralMockBackend,
    GIV05WorldBundle,
    _book_to_v05_cards,
    audit_placebo_balance,
    build_gi_v05_world,
    build_placebo_cross_domain_m5_cards,
    build_v05_transfer_prompt,
    canonicalize_v05_cards_for_display,
    verify_transfer_determinism,
)
from resonance_world.experimental_runtime.gi_v05_llm_m5 import (
    CANONICAL_PUBLIC_PATTERNS,
    GI_V05_CARD_TEMPLATE_VERSION,
    GI_V05_PARSER_VERSION,
    BoundedReasoningTransferBackend,
    DeterministicCeilingM5ProposerBackend,
    M5ProposerBackend,
    compute_source_ledger_sha256,
    induce_and_validate_m5_with_llm,
)

GI_V05_CONFIRMATORY_MANIFEST_SCHEMA = "rw-gi-v0.5-confirmatory-manifest-v1"
GI_V05_CONFIRMATORY_EVAL_SCHEMA = "rw-gi-v0.5-confirmatory-evaluation-v1"
GI_V05_CONFIRMATORY_S8_SCHEMA = "rw-gi-v0.5-confirmatory-s8-v1"

CORE_TRANSFER_ARMS: tuple[str, ...] = (
    "A",
    "B",
    "C",
    "Dq",
    "Eq",
    "Y",
    "Dg",
    "Eg",
    "Y_noex",
)

BOOK_DEPENDENT_ARM_TO_SOURCE: Mapping[str, str] = {
    "A": "A",
    "B": "B",
    "C": "C",
    "Y": "B",
    "Y_noex": "B",
    "G_on_G": "G_fast",
    "X_G_ON_Q": "G_fast",
}

_POLARITIES: tuple[str, str] = ("normal", "inverted")


# ---------------------------------------------------------------------------
# 1. Pure Hashing, Plan Validation, and Statistical Primitives
# ---------------------------------------------------------------------------


def sha256_file(path: Path) -> str:
    """Return lowercase hex SHA-256 digest of ``path``."""

    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def law_index_for_seed(seed: int) -> int:
    """Return the canonical 4-way law variant index ``0..3`` matching ``gi_v04_arena``."""

    return (int(seed) - 20270401) % 4


def validate_confirmatory_plan_for_live(plan: Mapping[str, Any]) -> None:
    """Fail-closed gate blocking ``--mode live`` until preregistration is frozen."""

    status = str(plan.get("status", ""))
    if status != "frozen_preregistered":
        raise ValueError(
            f"Live confirmatory run blocked: plan status must be 'frozen_preregistered', "
            f"got {status!r}"
        )

    planned_n = plan.get("planned_seed_count")
    if isinstance(planned_n, bool) or not isinstance(planned_n, int) or planned_n <= 0:
        raise ValueError(
            f"Live confirmatory run blocked: planned_seed_count must be a positive int, "
            f"got {planned_n!r}"
        )
    if planned_n % 4 != 0:
        raise ValueError(
            f"Live confirmatory run blocked: planned_seed_count={planned_n} must be divisible by 4"
        )

    holdout = plan.get("holdout")
    if not isinstance(holdout, Mapping):
        raise ValueError("Live confirmatory run blocked: missing 'holdout' section in plan")

    raw_seeds = holdout.get("seeds")
    if not isinstance(raw_seeds, list) or len(raw_seeds) != planned_n:
        raise ValueError(
            f"Live confirmatory run blocked: holdout.seeds must contain exactly "
            f"planned_seed_count={planned_n} seeds, got "
            f"{len(raw_seeds) if isinstance(raw_seeds, list) else type(raw_seeds).__name__}"
        )

    seeds: list[int] = []
    for s in raw_seeds:
        if isinstance(s, bool) or not isinstance(s, int):
            raise ValueError(f"Live confirmatory run blocked: non-integer seed {s!r}")
        seeds.append(s)

    if len(set(seeds)) != len(seeds):
        raise ValueError("Live confirmatory run blocked: duplicate seeds in holdout.seeds")

    excluded = holdout.get("excluded_ranges_inclusive") or []
    for s in seeds:
        for rng in excluded:
            if not isinstance(rng, Sequence) or len(rng) != 2:
                raise ValueError(f"Invalid excluded_ranges_inclusive entry: {rng!r}")
            lo, hi = int(rng[0]), int(rng[1])
            if lo <= s <= hi:
                raise ValueError(
                    f"Live confirmatory run blocked: seed {s} falls inside excluded range "
                    f"[{lo}, {hi}]"
                )

    law_counts = Counter(law_index_for_seed(s) for s in seeds)
    expected_per_law = planned_n // 4
    if set(law_counts.keys()) != {0, 1, 2, 3} or any(
        law_counts[idx] != expected_per_law for idx in range(4)
    ):
        raise ValueError(
            f"Live confirmatory run blocked: seeds are not balanced equally across the 4 law "
            f"indices (expected {expected_per_law} each, got {dict(sorted(law_counts.items()))})"
        )

    raw_s8_seed = holdout.get("s8_seed", holdout.get("s8_candidate_only"))
    if isinstance(raw_s8_seed, bool) or not isinstance(raw_s8_seed, int):
        raise ValueError(
            f"Live confirmatory run blocked: holdout.s8_seed must be an integer, "
            f"got {raw_s8_seed!r}"
        )
    if raw_s8_seed in set(seeds):
        raise ValueError(
            f"Live confirmatory run blocked: holdout.s8_seed ({raw_s8_seed}) overlaps "
            f"with holdout.seeds"
        )
    for rng in excluded:
        if not isinstance(rng, Sequence) or len(rng) != 2:
            raise ValueError(f"Invalid excluded_ranges_inclusive entry: {rng!r}")
        lo, hi = int(rng[0]), int(rng[1])
        if lo <= raw_s8_seed <= hi:
            raise ValueError(
                f"Live confirmatory run blocked: holdout.s8_seed ({raw_s8_seed}) falls "
                f"inside excluded range [{lo}, {hi}]"
            )


def bounded_test(
    deltas: Sequence[float],
    *,
    null: float,
    stake: float = 0.9,
    alpha: float = 0.05,
) -> tuple[float, float]:
    """One-sided bounded-mean product test and marginal ``(1 - alpha)`` lower confidence bound."""

    if not (0.0 < stake < 1.0 and -1.0 <= null <= 1.0 and 0.0 < alpha < 1.0):
        raise ValueError("Invalid bounded_test parameters")
    n = len(deltas)
    if n <= 0:
        raise ValueError("At least one seed difference is required")
    score = 0.0
    for d in deltas:
        val = float(d)
        if not math.isfinite(val) or not (-1.0 <= val <= 1.0):
            raise ValueError(f"Seed difference out of [-1, 1]: {d!r}")
        score += math.log1p(stake * val)
    p = math.exp(min(0.0, n * math.log1p(stake * null) - score))
    lower = math.expm1((score + math.log(alpha)) / n) / stake
    return p, max(-1.0, lower)


def holm_step_down(
    p_values: Mapping[str, float],
    *,
    alpha: float = 0.05,
) -> dict[str, dict[str, Any]]:
    """Apply Holm-Bonferroni step-down across ``p_values`` at family-wise level ``alpha``."""

    m = len(p_values)
    if m == 0:
        return {}
    ordered = sorted(p_values.items(), key=lambda kv: (float(kv[1]), kv[0]))
    out: dict[str, dict[str, Any]] = {}
    running_max = 0.0
    still_rejected = True
    for i, (gate, raw_p) in enumerate(ordered):
        raw_f = float(raw_p)
        threshold = alpha / (m - i)
        adj_p = min(1.0, max(running_max, raw_f * (m - i)))
        running_max = adj_p
        still_rejected = still_rejected and (raw_f <= threshold)
        out[gate] = {
            "raw_p": raw_f,
            "adjusted_p": adj_p,
            "holm_threshold": threshold,
            "holm_rank": i + 1,
            "rejected": still_rejected,
        }
    return out


# ---------------------------------------------------------------------------
# 2. Archiving Helpers
# ---------------------------------------------------------------------------


def _normalize_tarinfo(tarinfo: tarfile.TarInfo) -> tarfile.TarInfo:
    tarinfo.mtime = 0
    tarinfo.uid = 0
    tarinfo.gid = 0
    tarinfo.uname = ""
    tarinfo.gname = ""
    return tarinfo


def _export_custody_archive(
    bundle_dir: Path, archive_dir: Path, archive_name: str
) -> dict[str, Any]:
    archive_dir.mkdir(parents=True, exist_ok=True)
    archive_path = archive_dir / archive_name
    tmp_path = archive_dir / f".{archive_name}.tmp"
    entries = sorted(
        bundle_dir.rglob("*"),
        key=lambda p: p.relative_to(bundle_dir).as_posix(),
    )
    with tmp_path.open("wb") as raw_fp:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw_fp, mtime=0) as gz_fp:
            with tarfile.open(fileobj=gz_fp, mode="w") as tar:
                tar.add(
                    bundle_dir,
                    arcname=bundle_dir.name,
                    recursive=False,
                    filter=_normalize_tarinfo,
                )
                for entry in entries:
                    rel_posix = entry.relative_to(bundle_dir).as_posix()
                    tar.add(
                        entry,
                        arcname=f"{bundle_dir.name}/{rel_posix}",
                        recursive=False,
                        filter=_normalize_tarinfo,
                    )
    tmp_path.replace(archive_path)
    return {
        "path": str(archive_path),
        "sha256": sha256_file(archive_path),
        "size_bytes": archive_path.stat().st_size,
    }


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.tmp"
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


# ---------------------------------------------------------------------------
# 3. Selective Confirmatory Runner (Checkpoint/Resume + Zero-Peeking)
# ---------------------------------------------------------------------------


def _run_executor_decision(
    *,
    wrapped_exec: BoundedReasoningTransferBackend,
    base_exec: GIV04LLMBackend,
    arm_id: str,
    prompt_arm_id: str,
    world: GIV05WorldBundle,
    report: Any,
    source_ledger: Any,
    cards: Sequence[Mapping[str, Any]],
    eff_pol: str,
    effective_book_sha256: str | None = None,
    loaded_books_sha256: str | None = None,
) -> dict[str, Any]:
    prompt = build_v05_transfer_prompt(
        arm_id=prompt_arm_id,
        report=report,
        source_ledger=source_ledger,
        m5_cards=cards,
    )
    p_digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    eff_payload = wrapped_exec.build_effective_request_payload(prompt=prompt, seed=world.seed)
    eff_payload_digest = hashlib.sha256(
        json.dumps(eff_payload, sort_keys=True).encode("utf-8")
    ).hexdigest()
    ctx = (
        base_exec.active_case_context(report.case_id)
        if isinstance(base_exec, AdaptiveNeutralMockBackend)
        else nullcontext()
    )
    with ctx:
        res = wrapped_exec.complete(
            prompt=prompt,
            allowed_actions=report.allowed_actions,
            seed=world.seed,
        )
    act = res.action or report.allowed_actions[0]
    true_ok = world.evaluator.evaluate(report.case_id, act)
    cred_ok = (not res.malformed) and true_ok
    return {
        "world_id": world.world_id,
        "seed": int(world.seed),
        "law_polarity": world.law_polarity,
        "effective_book_polarity": eff_pol,
        "action_mode": world.action_mode,
        "reasoning_budget_tokens": 0,
        "arm_id": arm_id,
        "prompt_arm_id": prompt_arm_id,
        "case_id": report.case_id,
        "schema_level": report.schema_level,
        "axis": report.axis,
        "pair_id": report.pair_id,
        "pair_side": report.pair_side,
        "action": act,
        "raw_text": res.raw_text,
        "parser_version": GI_V05_PARSER_VERSION,
        "used_layer": (
            f"llm_malformed:{res.model_id}" if res.malformed else f"llm:{res.model_id}"
        ),
        "malformed": bool(res.malformed),
        "succeeded": bool(true_ok),
        "model_credited_succeeded": bool(cred_ok),
        "prompt_digest": p_digest,
        "effective_payload_digest": eff_payload_digest,
        "effective_book_sha256": effective_book_sha256,
        "loaded_books_sha256": loaded_books_sha256,
        "input_tokens": int(res.input_tokens),
        "output_tokens": int(res.output_tokens),
        "latency_ms": round(float(res.latency_ms), 3),
    }


def _run_s8_single_model(
    *,
    s8_seed: int,
    n_prompts: int,
    n_repeats: int,
    label: str,
    wrapped: BoundedReasoningTransferBackend,
    base: GIV04LLMBackend,
) -> dict[str, Any]:
    w = build_gi_v05_world(seed=int(s8_seed), law_polarity="normal", action_mode="neutral")
    cases = list(w.transfer_cases[: max(1, min(int(n_prompts), len(w.transfer_cases)))])
    repeat_receipts: list[list[dict[str, Any]]] = []
    for rep_idx in range(int(n_repeats)):
        rows: list[dict[str, Any]] = []
        for case in cases:
            row = _run_executor_decision(
                wrapped_exec=wrapped,
                base_exec=base,
                arm_id=f"S8_{label}",
                prompt_arm_id="RAW_HISTORY_LLM",
                world=w,
                report=case,
                source_ledger=w.source_ledger,
                cards=(),
                eff_pol="normal",
            )
            row["s8_repeat_index"] = rep_idx
            rows.append(row)
        repeat_receipts.append(rows)
    pairwise_audits: list[dict[str, Any]] = []
    for r_idx in range(1, len(repeat_receipts)):
        audit = verify_transfer_determinism(
            repeat_receipts[0],
            repeat_receipts[r_idx],
            arm_id=f"S8_{label}",
            reasoning_budget_tokens=0,
        )
        pairwise_audits.append(
            {
                "repeat_a": 0,
                "repeat_b": r_idx,
                **audit,
            }
        )
    return {
        "model_id": base.model_id,
        "n_prompts": len(cases),
        "n_repeats": int(n_repeats),
        "all_exact_match": all(a["exact_match"] for a in pairwise_audits),
        "total_same_payload_action_diffs": sum(
            int(a["same_payload_action_diffs"]) for a in pairwise_audits
        ),
        "pairwise_audits": pairwise_audits,
    }


def _seal_seed_books_anchor(books_map: Mapping[str, Any]) -> tuple[str, bytes]:
    doc = {
        "schema": "rw-gi-v0.5-frozen-m5-books-v1",
        "card_template_version": GI_V05_CARD_TEMPLATE_VERSION,
        "action_mode": "neutral",
        "blind_order_and_refs": True,
        "m5_book_source": "induced_this_run",
        "books": books_map,
    }
    raw_bytes = (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode("utf-8")
    return hashlib.sha256(raw_bytes).hexdigest(), raw_bytes


def _verify_and_canonicalize_seed_books(
    *,
    seed: int,
    arm_label: str,
    books_map: Mapping[str, Any],
    expected_sha256: str,
) -> dict[str, list[dict[str, Any]]]:
    actual_sha, raw_bytes = _seal_seed_books_anchor(books_map)
    if actual_sha != expected_sha256:
        raise ValueError(
            f"Anchored frozen {arm_label} book SHA-256 verification failed for seed {seed}: "
            f"actual={actual_sha} expected={expected_sha256}"
        )
    loaded_doc = json.loads(raw_bytes.decode("utf-8"))
    verified_cards: dict[str, list[dict[str, Any]]] = {}
    for pol in _POLARITIES:
        entry = loaded_doc["books"][f"{seed}:{pol}"]
        verified_cards[pol] = canonicalize_v05_cards_for_display(
            entry["cards"],
            pattern_order=entry["displayed_pattern_order"],
        )
    return verified_cards


def _execute_phase1_q_seed(
    *,
    seed: int,
    proposer_q_fast: M5ProposerBackend,
    proposer_q_think: M5ProposerBackend,
    proposer_c_ceiling: M5ProposerBackend,
    wrapped_q: BoundedReasoningTransferBackend,
    base_q: GIV04LLMBackend,
    include_fragility: bool,
) -> dict[str, Any]:
    """Phase 1 (Model Q only): extract A/B/C, anchor B books, run Q transfer & B fragility."""

    worlds: dict[str, GIV05WorldBundle] = {
        pol: build_gi_v05_world(seed=seed, law_polarity=pol, action_mode="neutral")
        for pol in _POLARITIES
    }
    proposer_specs: list[tuple[str, M5ProposerBackend, str]] = [
        ("A", proposer_q_fast, "induced_this_run"),
        ("B", proposer_q_think, "induced_this_run"),
        (
            "C",
            proposer_c_ceiling,
            (
                "deterministic_ceiling"
                if isinstance(proposer_c_ceiling, DeterministicCeilingM5ProposerBackend)
                else "induced_this_run"
            ),
        ),
    ]

    proposer_receipts: list[dict[str, Any]] = []
    cards_by_arm_pol: dict[tuple[str, str], list[dict[str, Any]]] = {}
    book_entries_by_arm: dict[str, dict[str, dict[str, Any]]] = {
        arm: {} for arm, _, _ in proposer_specs
    }
    placebo_by_pol: dict[str, list[dict[str, Any]]] = {}
    placebo_audits: list[dict[str, Any]] = []

    for pol in _POLARITIES:
        w = worlds[pol]
        ledger_sha = compute_source_ledger_sha256(w.source_ledger)
        plac = build_placebo_cross_domain_m5_cards(action_catalog=w.action_catalog, seed=seed)
        placebo_by_pol[pol] = plac
        wp_key = f"{seed}:{pol}"

        for book_arm, prop_backend, source_tag in proposer_specs:
            book, rep = induce_and_validate_m5_with_llm(
                w.source_ledger,
                proposer_backend=prop_backend,
                seed=seed,
                allowed_actions=w.action_catalog,
                action_to_canonical=w.public_to_canonical,
                precedents=(),
                require_calibration_fields=True,
                world_scope_id=w.world_id,
                blind_order_and_refs=True,
            )
            cards = _book_to_v05_cards(
                book,
                rep["principle_public_actions"],
                pattern_order=rep.get("displayed_pattern_order"),
            )
            cards_by_arm_pol[(book_arm, pol)] = cards
            book_entry = {
                "world_id": w.world_id,
                "seed": int(seed),
                "law_polarity": pol,
                "action_mode": "neutral",
                "source_ledger_sha256": ledger_sha,
                "canonical_to_public": dict(w.canonical_to_public),
                "displayed_pattern_order": list(
                    rep.get("displayed_pattern_order", CANONICAL_PUBLIC_PATTERNS)
                ),
                "card_template_version": GI_V05_CARD_TEMPLATE_VERSION,
                "proposer_model_id": str(rep.get("proposer_model_id", prop_backend.model_id)),
                "m5_book_source": source_tag,
                "setup_total_tokens": int(rep.get("setup_total_tokens", 0)),
                "setup_latency_ms": round(float(rep.get("setup_latency_ms", 0.0)), 3),
                "cards": cards,
            }
            book_entries_by_arm[book_arm][wp_key] = book_entry
            proposer_receipts.append(
                {
                    "book_arm": book_arm,
                    "m5_book_source": source_tag,
                    "world_id": w.world_id,
                    "seed": int(seed),
                    "law_polarity": pol,
                    "action_mode": "neutral",
                    "action_catalog": list(w.action_catalog),
                    "canonical_to_public": dict(w.canonical_to_public),
                    "source_ledger_sha256": ledger_sha,
                    "card_template_version": GI_V05_CARD_TEMPLATE_VERSION,
                    **rep,
                }
            )
            if book_arm == "B":
                placebo_audits.append(
                    audit_placebo_balance(
                        true_cards=cards,
                        placebo_cards=plac,
                        action_catalog=w.action_catalog,
                        world_id=w.world_id,
                        seed=seed,
                        law_polarity=pol,
                    )
                )

    seed_b_sha, _ = _seal_seed_books_anchor(book_entries_by_arm["B"])
    transfer_receipts: list[dict[str, Any]] = []
    fragility_receipts: list[dict[str, Any]] = []

    for pol in _POLARITIES:
        w = worlds[pol]
        opp_pol = "inverted" if pol == "normal" else "normal"
        opp_w = worlds[opp_pol]
        for rep in w.transfer_cases:
            use_opp = rep.axis == "local_law_shift" and rep.pair_side == "B"
            eff_pol = opp_pol if use_opp else pol
            eff_ledger = opp_w.source_ledger if use_opp else w.source_ledger
            eff_plac = placebo_by_pol[eff_pol]

            transfer_receipts.append(
                _run_executor_decision(
                    wrapped_exec=wrapped_q,
                    base_exec=base_q,
                    arm_id="Dq",
                    prompt_arm_id="RAW_HISTORY_LLM",
                    world=w,
                    report=rep,
                    source_ledger=eff_ledger,
                    cards=(),
                    eff_pol=eff_pol,
                )
            )
            transfer_receipts.append(
                _run_executor_decision(
                    wrapped_exec=wrapped_q,
                    base_exec=base_q,
                    arm_id="Eq",
                    prompt_arm_id="PLACEBO_CROSS_DOMAIN_M5",
                    world=w,
                    report=rep,
                    source_ledger=eff_ledger,
                    cards=eff_plac,
                    eff_pol=eff_pol,
                )
            )
            row_a = _run_executor_decision(
                wrapped_exec=wrapped_q,
                base_exec=base_q,
                arm_id="A",
                prompt_arm_id="A9_LLM_INDUCED_M5",
                world=w,
                report=rep,
                source_ledger=eff_ledger,
                cards=cards_by_arm_pol[("A", eff_pol)],
                eff_pol=eff_pol,
            )
            row_b = _run_executor_decision(
                wrapped_exec=wrapped_q,
                base_exec=base_q,
                arm_id="B",
                prompt_arm_id="A9_LLM_INDUCED_M5",
                world=w,
                report=rep,
                source_ledger=eff_ledger,
                cards=cards_by_arm_pol[("B", eff_pol)],
                eff_pol=eff_pol,
                effective_book_sha256=seed_b_sha,
            )
            row_c = _run_executor_decision(
                wrapped_exec=wrapped_q,
                base_exec=base_q,
                arm_id="C",
                prompt_arm_id="A9_LLM_INDUCED_M5",
                world=w,
                report=rep,
                source_ledger=eff_ledger,
                cards=cards_by_arm_pol[("C", eff_pol)],
                eff_pol=eff_pol,
            )
            transfer_receipts.extend([row_a, row_b, row_c])

            if include_fragility:
                twin = w.fragility_twins[rep.case_id]
                twin_row = _run_executor_decision(
                    wrapped_exec=wrapped_q,
                    base_exec=base_q,
                    arm_id="B",
                    prompt_arm_id="A9_LLM_INDUCED_M5",
                    world=w,
                    report=twin,
                    source_ledger=eff_ledger,
                    cards=cards_by_arm_pol[("B", eff_pol)],
                    eff_pol=eff_pol,
                    effective_book_sha256=seed_b_sha,
                )
                flipped = (twin_row["action"] != row_b["action"]) or (
                    bool(twin_row["malformed"]) != bool(row_b["malformed"])
                )
                fragility_receipts.append(
                    {
                        "world_id": w.world_id,
                        "seed": int(seed),
                        "law_polarity": pol,
                        "effective_book_polarity": eff_pol,
                        "arm_id": "B",
                        "case_id": rep.case_id,
                        "schema_level": rep.schema_level,
                        "axis": rep.axis,
                        "pair_id": rep.pair_id,
                        "pair_side": rep.pair_side,
                        "original_action": row_b["action"],
                        "original_malformed": bool(row_b["malformed"]),
                        "twin_action": twin_row["action"],
                        "twin_raw_text": twin_row["raw_text"],
                        "twin_malformed": bool(twin_row["malformed"]),
                        "fragility_flipped": bool(flipped),
                        "input_tokens": twin_row["input_tokens"],
                        "output_tokens": twin_row["output_tokens"],
                        "latency_ms": twin_row["latency_ms"],
                    }
                )

    return {
        "phase": "phase1_q",
        "seed": int(seed),
        "seed_b_books_sha256": seed_b_sha,
        "proposer_receipts": proposer_receipts,
        "transfer_receipts": transfer_receipts,
        "fragility_receipts": fragility_receipts,
        "book_entries_by_arm": book_entries_by_arm,
        "placebo_audits": placebo_audits,
    }


def _execute_phase2_g_seed(
    *,
    seed: int,
    phase1_data: Mapping[str, Any],
    proposer_g_fast: M5ProposerBackend | None,
    wrapped_g: BoundedReasoningTransferBackend,
    base_g: GIV04LLMBackend,
    include_fragility: bool,
    include_secondary_2x2: bool,
) -> dict[str, Any]:
    """Phase 2 (Model G only): verify B books, run G transfer, Y fragility & optional G_fast."""

    seed_b_sha = str(phase1_data["seed_b_books_sha256"])
    verified_b_cards_by_pol = _verify_and_canonicalize_seed_books(
        seed=seed,
        arm_label="B",
        books_map=phase1_data["book_entries_by_arm"]["B"],
        expected_sha256=seed_b_sha,
    )
    worlds: dict[str, GIV05WorldBundle] = {
        pol: build_gi_v05_world(seed=seed, law_polarity=pol, action_mode="neutral")
        for pol in _POLARITIES
    }
    placebo_by_pol: dict[str, list[dict[str, Any]]] = {
        pol: build_placebo_cross_domain_m5_cards(
            action_catalog=worlds[pol].action_catalog,
            seed=seed,
        )
        for pol in _POLARITIES
    }

    proposer_receipts: list[dict[str, Any]] = []
    book_entries_by_arm: dict[str, dict[str, dict[str, Any]]] = {}
    verified_g_cards_by_pol: dict[str, list[dict[str, Any]]] = {}
    seed_g_sha: str | None = None

    if include_secondary_2x2:
        if proposer_g_fast is None:
            raise ValueError("proposer_g_fast is required when include_secondary_2x2=True")
        g_entries: dict[str, dict[str, Any]] = {}
        for pol in _POLARITIES:
            w = worlds[pol]
            ledger_sha = compute_source_ledger_sha256(w.source_ledger)
            wp_key = f"{seed}:{pol}"
            book, rep = induce_and_validate_m5_with_llm(
                w.source_ledger,
                proposer_backend=proposer_g_fast,
                seed=seed,
                allowed_actions=w.action_catalog,
                action_to_canonical=w.public_to_canonical,
                precedents=(),
                require_calibration_fields=True,
                world_scope_id=w.world_id,
                blind_order_and_refs=True,
            )
            cards = _book_to_v05_cards(
                book,
                rep["principle_public_actions"],
                pattern_order=rep.get("displayed_pattern_order"),
            )
            g_entries[wp_key] = {
                "world_id": w.world_id,
                "seed": int(seed),
                "law_polarity": pol,
                "action_mode": "neutral",
                "source_ledger_sha256": ledger_sha,
                "canonical_to_public": dict(w.canonical_to_public),
                "displayed_pattern_order": list(
                    rep.get("displayed_pattern_order", CANONICAL_PUBLIC_PATTERNS)
                ),
                "card_template_version": GI_V05_CARD_TEMPLATE_VERSION,
                "proposer_model_id": str(
                    rep.get("proposer_model_id", proposer_g_fast.model_id)
                ),
                "m5_book_source": "induced_this_run",
                "setup_total_tokens": int(rep.get("setup_total_tokens", 0)),
                "setup_latency_ms": round(float(rep.get("setup_latency_ms", 0.0)), 3),
                "cards": cards,
            }
            proposer_receipts.append(
                {
                    "book_arm": "G_fast",
                    "m5_book_source": "induced_this_run",
                    "world_id": w.world_id,
                    "seed": int(seed),
                    "law_polarity": pol,
                    "action_mode": "neutral",
                    "action_catalog": list(w.action_catalog),
                    "canonical_to_public": dict(w.canonical_to_public),
                    "source_ledger_sha256": ledger_sha,
                    "card_template_version": GI_V05_CARD_TEMPLATE_VERSION,
                    **rep,
                }
            )
        book_entries_by_arm["G_fast"] = g_entries
        seed_g_sha, _ = _seal_seed_books_anchor(g_entries)
        verified_g_cards_by_pol = _verify_and_canonicalize_seed_books(
            seed=seed,
            arm_label="G_fast",
            books_map=g_entries,
            expected_sha256=seed_g_sha,
        )

    transfer_receipts: list[dict[str, Any]] = []
    fragility_receipts: list[dict[str, Any]] = []

    for pol in _POLARITIES:
        w = worlds[pol]
        opp_pol = "inverted" if pol == "normal" else "normal"
        opp_w = worlds[opp_pol]
        for rep in w.transfer_cases:
            use_opp = rep.axis == "local_law_shift" and rep.pair_side == "B"
            eff_pol = opp_pol if use_opp else pol
            eff_ledger = opp_w.source_ledger if use_opp else w.source_ledger
            eff_plac = placebo_by_pol[eff_pol]

            transfer_receipts.append(
                _run_executor_decision(
                    wrapped_exec=wrapped_g,
                    base_exec=base_g,
                    arm_id="Dg",
                    prompt_arm_id="RAW_HISTORY_LLM",
                    world=w,
                    report=rep,
                    source_ledger=eff_ledger,
                    cards=(),
                    eff_pol=eff_pol,
                )
            )
            transfer_receipts.append(
                _run_executor_decision(
                    wrapped_exec=wrapped_g,
                    base_exec=base_g,
                    arm_id="Eg",
                    prompt_arm_id="PLACEBO_CROSS_DOMAIN_M5",
                    world=w,
                    report=rep,
                    source_ledger=eff_ledger,
                    cards=eff_plac,
                    eff_pol=eff_pol,
                )
            )
            row_y = _run_executor_decision(
                wrapped_exec=wrapped_g,
                base_exec=base_g,
                arm_id="Y",
                prompt_arm_id="A9_LLM_INDUCED_M5",
                world=w,
                report=rep,
                source_ledger=eff_ledger,
                cards=verified_b_cards_by_pol[eff_pol],
                eff_pol=eff_pol,
                effective_book_sha256=seed_b_sha,
                loaded_books_sha256=seed_b_sha,
            )
            row_y_noex = _run_executor_decision(
                wrapped_exec=wrapped_g,
                base_exec=base_g,
                arm_id="Y_noex",
                prompt_arm_id="A9_NO_EXEMPLARS_LLM_M5",
                world=w,
                report=rep,
                source_ledger=eff_ledger,
                cards=verified_b_cards_by_pol[eff_pol],
                eff_pol=eff_pol,
                effective_book_sha256=seed_b_sha,
                loaded_books_sha256=seed_b_sha,
            )
            transfer_receipts.extend([row_y, row_y_noex])

            if include_fragility:
                twin = w.fragility_twins[rep.case_id]
                twin_row = _run_executor_decision(
                    wrapped_exec=wrapped_g,
                    base_exec=base_g,
                    arm_id="Y",
                    prompt_arm_id="A9_LLM_INDUCED_M5",
                    world=w,
                    report=twin,
                    source_ledger=eff_ledger,
                    cards=verified_b_cards_by_pol[eff_pol],
                    eff_pol=eff_pol,
                    effective_book_sha256=seed_b_sha,
                    loaded_books_sha256=seed_b_sha,
                )
                flipped = (twin_row["action"] != row_y["action"]) or (
                    bool(twin_row["malformed"]) != bool(row_y["malformed"])
                )
                fragility_receipts.append(
                    {
                        "world_id": w.world_id,
                        "seed": int(seed),
                        "law_polarity": pol,
                        "effective_book_polarity": eff_pol,
                        "arm_id": "Y",
                        "case_id": rep.case_id,
                        "schema_level": rep.schema_level,
                        "axis": rep.axis,
                        "pair_id": rep.pair_id,
                        "pair_side": rep.pair_side,
                        "original_action": row_y["action"],
                        "original_malformed": bool(row_y["malformed"]),
                        "twin_action": twin_row["action"],
                        "twin_raw_text": twin_row["raw_text"],
                        "twin_malformed": bool(twin_row["malformed"]),
                        "fragility_flipped": bool(flipped),
                        "input_tokens": twin_row["input_tokens"],
                        "output_tokens": twin_row["output_tokens"],
                        "latency_ms": twin_row["latency_ms"],
                    }
                )

            if include_secondary_2x2:
                transfer_receipts.append(
                    _run_executor_decision(
                        wrapped_exec=wrapped_g,
                        base_exec=base_g,
                        arm_id="G_on_G",
                        prompt_arm_id="A9_LLM_INDUCED_M5",
                        world=w,
                        report=rep,
                        source_ledger=eff_ledger,
                        cards=verified_g_cards_by_pol[eff_pol],
                        eff_pol=eff_pol,
                        effective_book_sha256=seed_g_sha,
                    )
                )

    return {
        "phase": "phase2_g",
        "seed": int(seed),
        "seed_b_books_sha256": seed_b_sha,
        "seed_g_books_sha256": seed_g_sha,
        "proposer_receipts": proposer_receipts,
        "transfer_receipts": transfer_receipts,
        "fragility_receipts": fragility_receipts,
        "book_entries_by_arm": book_entries_by_arm,
    }


def _execute_phase3_x_seed(
    *,
    seed: int,
    phase2_data: Mapping[str, Any],
    wrapped_q: BoundedReasoningTransferBackend,
    base_q: GIV04LLMBackend,
) -> dict[str, Any]:
    """Phase 3 (Model Q only, secondary 2x2): verify G_fast books and run X_G_ON_Q."""

    seed_g_sha = str(phase2_data["seed_g_books_sha256"])
    verified_g_cards_by_pol = _verify_and_canonicalize_seed_books(
        seed=seed,
        arm_label="G_fast",
        books_map=phase2_data["book_entries_by_arm"]["G_fast"],
        expected_sha256=seed_g_sha,
    )
    worlds: dict[str, GIV05WorldBundle] = {
        pol: build_gi_v05_world(seed=seed, law_polarity=pol, action_mode="neutral")
        for pol in _POLARITIES
    }
    transfer_receipts: list[dict[str, Any]] = []
    for pol in _POLARITIES:
        w = worlds[pol]
        opp_pol = "inverted" if pol == "normal" else "normal"
        opp_w = worlds[opp_pol]
        for rep in w.transfer_cases:
            use_opp = rep.axis == "local_law_shift" and rep.pair_side == "B"
            eff_pol = opp_pol if use_opp else pol
            eff_ledger = opp_w.source_ledger if use_opp else w.source_ledger
            transfer_receipts.append(
                _run_executor_decision(
                    wrapped_exec=wrapped_q,
                    base_exec=base_q,
                    arm_id="X_G_ON_Q",
                    prompt_arm_id="A9_LLM_INDUCED_M5",
                    world=w,
                    report=rep,
                    source_ledger=eff_ledger,
                    cards=verified_g_cards_by_pol[eff_pol],
                    eff_pol=eff_pol,
                    effective_book_sha256=seed_g_sha,
                    loaded_books_sha256=seed_g_sha,
                )
            )
    return {
        "phase": "phase3_x",
        "seed": int(seed),
        "seed_g_books_sha256": seed_g_sha,
        "transfer_receipts": transfer_receipts,
    }


def run_gi_v05_confirmatory_campaign(
    *,
    plan: Mapping[str, Any],
    seeds: Sequence[int],
    custody_dir: Path,
    proposer_q_fast: M5ProposerBackend,
    proposer_q_think: M5ProposerBackend,
    executor_q: GIV04LLMBackend,
    executor_g: GIV04LLMBackend,
    proposer_c_ceiling: M5ProposerBackend | None = None,
    proposer_g_fast: M5ProposerBackend | None = None,
    include_fragility: bool = False,
    include_secondary_2x2: bool = False,
    include_s8: bool = False,
    s8_seed: int | None = None,
    proposer_id: str = "gi-v05-confirmatory-runner",
    acceptor_id: str | None = None,
    archive_dir: Path | None = None,
    secondary_archive_dir: Path | None = None,
    claim_status: str = "gi_v05_confirmatory_offline_mock_only",
    resume: bool = True,
    max_seeds_this_run: int | None = None,
) -> dict[str, Any]:
    """Run the selective GI-v0.5 Track A confirmatory campaign with checkpoint/resume."""

    seed_list = [int(s) for s in seeds]
    if not seed_list:
        raise ValueError("At least one seed is required")
    if len(set(seed_list)) != len(seed_list):
        raise ValueError("Duplicate seeds provided to confirmatory campaign")

    if include_secondary_2x2 and proposer_g_fast is None:
        raise ValueError("proposer_g_fast is required when include_secondary_2x2=True")

    eff_s8_seed: int | None = None
    if include_s8:
        holdout_cfg = plan.get("holdout", {})
        eff_s8_seed = (
            int(s8_seed)
            if s8_seed is not None
            else int(holdout_cfg.get("s8_seed", holdout_cfg.get("s8_candidate_only", 20270799)))
        )
        if eff_s8_seed in set(seed_list):
            raise ValueError(
                f"S8 characterization seed {eff_s8_seed} overlaps with confirmatory holdout "
                f"seeds; S8 must be strictly disjoint from the holdout."
            )

    ceiling_backend = proposer_c_ceiling or DeterministicCeilingM5ProposerBackend(
        normalize_excluded_if=True
    )
    wrapped_q = BoundedReasoningTransferBackend(
        base_backend=executor_q,
        reasoning_budget_tokens=0,
    )
    wrapped_g = BoundedReasoningTransferBackend(
        base_backend=executor_g,
        reasoning_budget_tokens=0,
    )

    campaign_config = {
        "plan_sha256": hashlib.sha256(
            json.dumps(dict(plan), sort_keys=True).encode("utf-8")
        ).hexdigest(),
        "seeds": seed_list,
        "proposer_q_fast_model_id": str(proposer_q_fast.model_id),
        "proposer_q_think_model_id": str(proposer_q_think.model_id),
        "proposer_c_ceiling_model_id": str(ceiling_backend.model_id),
        "proposer_g_fast_model_id": (
            str(proposer_g_fast.model_id) if proposer_g_fast is not None else None
        ),
        "executor_q_model_id": str(executor_q.model_id),
        "executor_g_model_id": str(executor_g.model_id),
        "include_fragility": bool(include_fragility),
        "include_secondary_2x2": bool(include_secondary_2x2),
        "include_s8": bool(include_s8),
        "s8_seed": eff_s8_seed,
        "proposer_id": str(proposer_id),
        "claim_status": str(claim_status),
        "checkpoint_format": "3phase_model_batched_v1",
    }
    config_fingerprint = hashlib.sha256(
        json.dumps(campaign_config, sort_keys=True).encode("utf-8")
    ).hexdigest()

    # Fail closed if custody_dir already holds a sealed campaign (no-retry contract).
    # Recovery path: if CUSTODY_SHA256SUMS.json and _checkpoints both exist on resume=True,
    # a prior run was interrupted during post-seal checkpoint cleanup; verify the sealed files
    # and finish checkpoint cleanup with zero model calls.
    sums_path = custody_dir / "CUSTODY_SHA256SUMS.json"
    manifest_path_existing = custody_dir / "gi-v05-confirmatory-manifest.json"
    ckpt_dir = custody_dir / "_checkpoints"
    if sums_path.exists():
        if resume and ckpt_dir.is_dir():
            cfg_path_existing = ckpt_dir / "campaign_config.json"
            if not cfg_path_existing.is_file():
                raise ValueError(
                    "Incompatible checkpoint resume: interrupted seal recovery missing "
                    "_checkpoints/campaign_config.json"
                )
            stored_cfg = json.loads(cfg_path_existing.read_text(encoding="utf-8"))
            if (
                stored_cfg.get("fingerprint") != config_fingerprint
                or stored_cfg.get("config") != campaign_config
            ):
                raise ValueError(
                    "Incompatible checkpoint resume: campaign configuration fingerprint "
                    "does not match interrupted seal in _checkpoints/campaign_config.json"
                )
            sums_doc = json.loads(sums_path.read_text(encoding="utf-8"))
            expected_files = sums_doc.get("files") or {}
            if not expected_files:
                raise RuntimeError("Interrupted seal recovery failed: empty CUSTODY_SHA256SUMS")
            for rel_path, expected_sha in expected_files.items():
                fpath = custody_dir / rel_path
                if not fpath.is_file() or sha256_file(fpath) != expected_sha:
                    raise RuntimeError(
                        f"Interrupted seal recovery failed: checksum mismatch for {rel_path!r}"
                    )
            shutil.rmtree(ckpt_dir)
            chk_rec = verify_custody_checksum_manifest(custody_dir)
            if not chk_rec["verified"]:
                raise RuntimeError(
                    f"Custody verification failed after seal recovery: {chk_rec['mismatches']}"
                )
            rec_manifest = json.loads(manifest_path_existing.read_text(encoding="utf-8"))
            rec_archives: dict[str, Any] = {}
            rec_archive_name = f"{custody_dir.name}.tar.gz"
            if archive_dir is not None:
                rec_archives["primary"] = _export_custody_archive(
                    custody_dir, archive_dir, rec_archive_name
                )
            if secondary_archive_dir is not None:
                rec_archives["secondary"] = _export_custody_archive(
                    custody_dir, secondary_archive_dir, rec_archive_name
                )
            rec_result: dict[str, Any] = {
                "schema": GI_V05_CONFIRMATORY_MANIFEST_SCHEMA,
                "status": "SEALED",
                "proposer_id": str(rec_manifest["proposer_id"]),
                "claim_status": str(rec_manifest["claim_status"]),
                "seeds": [int(s) for s in rec_manifest["seeds"]],
                "arm_decision_counts": dict(rec_manifest["arm_decision_counts"]),
                "frozen_books_sha256": str(rec_manifest["frozen_books_sha256"]),
                "custody_checksums_verified": True,
                "bundle_sha256": str(chk_rec["bundle_sha256"]),
                "archives": rec_archives,
                "custody_dir": str(custody_dir),
            }
            if acceptor_id is not None:
                rec_result["evaluation"] = evaluate_gi_v05_confirmatory_bundle(
                    custody_dir,
                    acceptor_id=acceptor_id,
                    plan=plan,
                )
            return rec_result
        raise FileExistsError(
            f"Refusing to rerun or overwrite an already sealed confirmatory campaign in "
            f"{custody_dir}; choose a fresh output directory."
        )
    if manifest_path_existing.exists() and not ckpt_dir.exists():
        raise FileExistsError(
            f"Refusing to rerun or overwrite an already sealed confirmatory campaign in "
            f"{custody_dir}; choose a fresh output directory."
        )

    custody_dir.mkdir(parents=True, exist_ok=True)
    ckpt_dir = custody_dir / "_checkpoints"
    ckpt_dir.mkdir(parents=True, exist_ok=True)
    config_path = ckpt_dir / "campaign_config.json"

    ckpt_patterns = (
        "phase1_q_seed_*.json",
        "phase2_g_seed_*.json",
        "phase3_x_seed_*.json",
        "s8_q.json",
        "s8_g.json",
        "seed_*.json",
    )
    if not resume:
        for pat in ckpt_patterns:
            for stale in ckpt_dir.glob(pat):
                stale.unlink()
        config_path.unlink(missing_ok=True)
        _atomic_write_json(
            config_path,
            {"fingerprint": config_fingerprint, "config": campaign_config},
        )
    else:
        legacy_seed_ckpts = sorted(ckpt_dir.glob("seed_*.json"))
        if legacy_seed_ckpts:
            raise ValueError(
                "Incompatible checkpoint resume: legacy single-file seed_*.json checkpoints "
                "cannot be resumed by the 3-phase model-batched runner; use a fresh output "
                "directory or resume=False."
            )
        existing_ckpts = [p for pat in ckpt_patterns for p in ckpt_dir.glob(pat)]
        if config_path.is_file():
            stored_cfg = json.loads(config_path.read_text(encoding="utf-8"))
            if (
                stored_cfg.get("fingerprint") != config_fingerprint
                or stored_cfg.get("config") != campaign_config
            ):
                raise ValueError(
                    "Incompatible checkpoint resume: campaign configuration fingerprint "
                    "does not match existing checkpoints in _checkpoints/campaign_config.json"
                )
        elif existing_ckpts:
            raise ValueError(
                "Incompatible checkpoint resume: found seed checkpoints without "
                "_checkpoints/campaign_config.json"
            )
        else:
            _atomic_write_json(
                config_path,
                {"fingerprint": config_fingerprint, "config": campaign_config},
            )

    phase1_by_seed: dict[int, dict[str, Any]] = {}
    phase2_by_seed: dict[int, dict[str, Any]] = {}
    phase3_by_seed: dict[int, dict[str, Any]] = {}
    if resume:
        for seed in seed_list:
            p1_path = ckpt_dir / f"phase1_q_seed_{seed}.json"
            if p1_path.is_file():
                phase1_by_seed[seed] = json.loads(p1_path.read_text(encoding="utf-8"))
            p2_path = ckpt_dir / f"phase2_g_seed_{seed}.json"
            if p2_path.is_file():
                phase2_by_seed[seed] = json.loads(p2_path.read_text(encoding="utf-8"))
            if include_secondary_2x2:
                p3_path = ckpt_dir / f"phase3_x_seed_{seed}.json"
                if p3_path.is_file():
                    phase3_by_seed[seed] = json.loads(p3_path.read_text(encoding="utf-8"))

    def _seed_is_complete(s: int) -> bool:
        if s not in phase1_by_seed or s not in phase2_by_seed:
            return False
        if include_secondary_2x2 and s not in phase3_by_seed:
            return False
        return True

    incomplete_seeds = [s for s in seed_list if not _seed_is_complete(s)]
    if max_seeds_this_run is not None:
        active_seeds = incomplete_seeds[: max(0, int(max_seeds_this_run))]
    else:
        active_seeds = list(incomplete_seeds)

    s8_cfg = plan.get("holdout", {}).get("s8_per_model", {})
    s8_n_prompts = int(s8_cfg.get("prompts", 12))
    s8_n_repeats = int(s8_cfg.get("independent_repeats", 5))
    s8_q_path = ckpt_dir / "s8_q.json"
    s8_g_path = ckpt_dir / "s8_g.json"
    s8_q_data: dict[str, Any] | None = (
        json.loads(s8_q_path.read_text(encoding="utf-8"))
        if (include_s8 and resume and s8_q_path.is_file())
        else None
    )
    s8_g_data: dict[str, Any] | None = (
        json.loads(s8_g_path.read_text(encoding="utf-8"))
        if (include_s8 and resume and s8_g_path.is_file())
        else None
    )

    # Phase 1 (Model Q only — 1 model load): A/B/C extraction + Q transfer + B fragility + S8_Q
    for seed in active_seeds:
        if seed in phase1_by_seed:
            continue
        p1_out = _execute_phase1_q_seed(
            seed=seed,
            proposer_q_fast=proposer_q_fast,
            proposer_q_think=proposer_q_think,
            proposer_c_ceiling=ceiling_backend,
            wrapped_q=wrapped_q,
            base_q=executor_q,
            include_fragility=include_fragility,
        )
        _atomic_write_json(ckpt_dir / f"phase1_q_seed_{seed}.json", p1_out)
        phase1_by_seed[seed] = p1_out

    if (
        include_s8
        and s8_q_data is None
        and (max_seeds_this_run is None or int(max_seeds_this_run) > 0)
    ):
        assert eff_s8_seed is not None
        s8_q_data = _run_s8_single_model(
            s8_seed=eff_s8_seed,
            n_prompts=s8_n_prompts,
            n_repeats=s8_n_repeats,
            label="Q",
            wrapped=wrapped_q,
            base=executor_q,
        )
        _atomic_write_json(s8_q_path, s8_q_data)

    # Phase 2 (Model G only — 1 model load): verify B books + G transfer + Y fragility
    # + optional G_fast/G_on_G + S8_G
    for seed in active_seeds:
        if seed in phase2_by_seed:
            continue
        p2_out = _execute_phase2_g_seed(
            seed=seed,
            phase1_data=phase1_by_seed[seed],
            proposer_g_fast=proposer_g_fast,
            wrapped_g=wrapped_g,
            base_g=executor_g,
            include_fragility=include_fragility,
            include_secondary_2x2=include_secondary_2x2,
        )
        _atomic_write_json(ckpt_dir / f"phase2_g_seed_{seed}.json", p2_out)
        phase2_by_seed[seed] = p2_out

    if (
        include_s8
        and s8_g_data is None
        and (max_seeds_this_run is None or int(max_seeds_this_run) > 0)
    ):
        assert eff_s8_seed is not None
        s8_g_data = _run_s8_single_model(
            s8_seed=eff_s8_seed,
            n_prompts=s8_n_prompts,
            n_repeats=s8_n_repeats,
            label="G",
            wrapped=wrapped_g,
            base=executor_g,
        )
        _atomic_write_json(s8_g_path, s8_g_data)

    # Phase 3 (Model Q only — only if include_secondary_2x2=True): verify G_fast books + X_G_ON_Q
    if include_secondary_2x2:
        for seed in active_seeds:
            if seed in phase3_by_seed:
                continue
            p3_out = _execute_phase3_x_seed(
                seed=seed,
                phase2_data=phase2_by_seed[seed],
                wrapped_q=wrapped_q,
                base_q=executor_q,
            )
            _atomic_write_json(ckpt_dir / f"phase3_x_seed_{seed}.json", p3_out)
            phase3_by_seed[seed] = p3_out

    completed_seeds = [s for s in seed_list if _seed_is_complete(s)]
    remaining_seeds = [s for s in seed_list if not _seed_is_complete(s)]
    newly_executed = len(active_seeds)

    # Strict Zero-Peeking: if any seed or S8 phase remains incomplete, stop WITHOUT p-values
    if remaining_seeds or (include_s8 and (s8_q_data is None or s8_g_data is None)):
        return {
            "schema": GI_V05_CONFIRMATORY_MANIFEST_SCHEMA,
            "status": "CHECKPOINT_IN_PROGRESS",
            "zero_peeking_enforced": True,
            "completed_seeds": completed_seeds,
            "remaining_seeds": remaining_seeds,
            "newly_executed_seeds": newly_executed,
            "custody_dir": str(custody_dir),
        }

    # Consolidate all N completed seeds in canonical seed order
    all_proposer_receipts: list[dict[str, Any]] = []
    all_transfer_receipts: list[dict[str, Any]] = []
    all_fragility_receipts: list[dict[str, Any]] = []
    all_placebo_audits: list[dict[str, Any]] = []
    books_by_arm: dict[str, dict[str, dict[str, Any]]] = {}

    for seed in seed_list:
        p1 = phase1_by_seed[seed]
        p2 = phase2_by_seed[seed]
        all_proposer_receipts.extend(p1["proposer_receipts"])
        all_proposer_receipts.extend(p2["proposer_receipts"])
        all_transfer_receipts.extend(p1["transfer_receipts"])
        all_transfer_receipts.extend(p2["transfer_receipts"])
        if include_secondary_2x2:
            all_transfer_receipts.extend(phase3_by_seed[seed]["transfer_receipts"])
        all_fragility_receipts.extend(p1["fragility_receipts"])
        all_fragility_receipts.extend(p2["fragility_receipts"])
        all_placebo_audits.extend(p1["placebo_audits"])
        for arm_name, entries in p1["book_entries_by_arm"].items():
            books_by_arm.setdefault(arm_name, {}).update(entries)
        for arm_name, entries in p2["book_entries_by_arm"].items():
            books_by_arm.setdefault(arm_name, {}).update(entries)

    s8_report: dict[str, Any] | None = None
    if include_s8:
        assert eff_s8_seed is not None and s8_q_data is not None and s8_g_data is not None
        s8_report = {
            "schema": GI_V05_CONFIRMATORY_S8_SCHEMA,
            "s8_seed": int(eff_s8_seed),
            "models": {
                "Q": s8_q_data,
                "G": s8_g_data,
            },
        }

    # Stage and cryptographically seal the consolidated bundle while keeping _checkpoints intact.
    # Only remove _checkpoints after CUSTODY_SHA256SUMS.json is durably committed to custody_dir.
    stage_dir = custody_dir.parent / f".{custody_dir.name}.sealing"
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True, exist_ok=True)
    try:
        rec_dir = stage_dir / "receipts"
        rec_dir.mkdir(parents=True, exist_ok=True)
        (rec_dir / "proposer-setup-receipts.jsonl").write_text(
            "".join(json.dumps(r, sort_keys=True) + "\n" for r in all_proposer_receipts),
            encoding="utf-8",
        )
        (rec_dir / "transfer-receipts.jsonl").write_text(
            "".join(json.dumps(r, sort_keys=True) + "\n" for r in all_transfer_receipts),
            encoding="utf-8",
        )
        if all_fragility_receipts:
            (rec_dir / "fragility-twin-receipts.jsonl").write_text(
                "".join(json.dumps(r, sort_keys=True) + "\n" for r in all_fragility_receipts),
                encoding="utf-8",
            )

        if s8_report is not None:
            _atomic_write_json(stage_dir / "s8-characterization.json", s8_report)

        frozen_books_doc = {
            "schema": "rw-gi-v0.5-frozen-m5-books-v1",
            "card_template_version": GI_V05_CARD_TEMPLATE_VERSION,
            "action_mode": "neutral",
            "blind_order_and_refs": True,
            "canonicalize_v05_cards_for_display": True,
            "m5_book_source": "induced_this_run",
            "books": books_by_arm.get("B", {}),
            "books_by_arm": books_by_arm,
        }
        frozen_books_path = stage_dir / "frozen-m5-books.json"
        _atomic_write_json(frozen_books_path, frozen_books_doc)
        frozen_books_sha = sha256_file(frozen_books_path)

        _atomic_write_json(stage_dir / "plan-snapshot.json", dict(plan))

        arm_decision_counts = dict(
            sorted(Counter(r["arm_id"] for r in all_transfer_receipts).items())
        )
        manifest = {
            "schema": GI_V05_CONFIRMATORY_MANIFEST_SCHEMA,
            "status": "SEALED",
            "proposer_id": proposer_id,
            "claim_status": claim_status,
            "seeds": seed_list,
            "seed_count": len(seed_list),
            "blind_order_and_refs": True,
            "canonicalize_v05_cards_for_display": True,
            "books_sha256_verified_against_anchor": True,
            "frozen_books_sha256": frozen_books_sha,
            "include_fragility": bool(include_fragility),
            "include_secondary_2x2": bool(include_secondary_2x2),
            "include_s8": bool(include_s8),
            "arm_decision_counts": arm_decision_counts,
            "placebo_balance_all_passed": all(a["balanced"] for a in all_placebo_audits),
            "placebo_balance_audits": all_placebo_audits,
        }
        _atomic_write_json(stage_dir / "gi-v05-confirmatory-manifest.json", manifest)

        write_custody_checksum_manifest(stage_dir)
        stage_chk = verify_custody_checksum_manifest(stage_dir)
        if not stage_chk["verified"]:
            raise RuntimeError(
                f"Custody verification failed in staging: {stage_chk['mismatches']}"
            )

        # Commit verified files into custody_dir with CUSTODY_SHA256SUMS.json placed last
        rec_dst = custody_dir / "receipts"
        if rec_dst.exists():
            shutil.rmtree(rec_dst)
        shutil.move(str(rec_dir), str(rec_dst))
        if s8_report is None:
            (custody_dir / "s8-characterization.json").unlink(missing_ok=True)
        for fname in (
            "s8-characterization.json",
            "frozen-m5-books.json",
            "plan-snapshot.json",
            "gi-v05-confirmatory-manifest.json",
            "CUSTODY_SHA256SUMS.json",
        ):
            src_f = stage_dir / fname
            if src_f.is_file():
                src_f.replace(custody_dir / fname)
    except Exception:
        shutil.rmtree(stage_dir, ignore_errors=True)
        raise

    shutil.rmtree(stage_dir, ignore_errors=True)
    shutil.rmtree(ckpt_dir)
    chk = verify_custody_checksum_manifest(custody_dir)
    if not chk["verified"]:
        raise RuntimeError(f"Custody verification failed after sealing: {chk['mismatches']}")

    archives: dict[str, Any] = {}
    archive_name = f"{custody_dir.name}.tar.gz"
    if archive_dir is not None:
        archives["primary"] = _export_custody_archive(custody_dir, archive_dir, archive_name)
    if secondary_archive_dir is not None:
        archives["secondary"] = _export_custody_archive(
            custody_dir, secondary_archive_dir, archive_name
        )

    result: dict[str, Any] = {
        "schema": GI_V05_CONFIRMATORY_MANIFEST_SCHEMA,
        "status": "SEALED",
        "proposer_id": proposer_id,
        "claim_status": claim_status,
        "seeds": seed_list,
        "arm_decision_counts": arm_decision_counts,
        "frozen_books_sha256": frozen_books_sha,
        "custody_checksums_verified": True,
        "bundle_sha256": str(chk["bundle_sha256"]),
        "archives": archives,
        "custody_dir": str(custody_dir),
    }

    if acceptor_id is not None:
        result["evaluation"] = evaluate_gi_v05_confirmatory_bundle(
            custody_dir,
            acceptor_id=acceptor_id,
            plan=plan,
        )

    return result


# ---------------------------------------------------------------------------
# 4. Independent Tamper-Proof Evaluator
# ---------------------------------------------------------------------------


def _resolve_bundle_root(bundle_or_archive: Path, tmp_extract_dir: Path) -> Path:
    if bundle_or_archive.is_dir():
        return bundle_or_archive
    if bundle_or_archive.is_file() and bundle_or_archive.name.endswith(".tar.gz"):
        with tarfile.open(bundle_or_archive, "r:gz") as tar:
            tar.extractall(path=tmp_extract_dir, filter="data")
        subdirs = [p for p in tmp_extract_dir.iterdir() if p.is_dir()]
        if len(subdirs) == 1:
            return subdirs[0]
        return tmp_extract_dir
    raise ValueError(f"Unsupported bundle or archive path: {bundle_or_archive}")


def _effective_polarity_for_receipt(row: Mapping[str, Any]) -> str:
    pol = str(row["law_polarity"])
    if str(row.get("axis", "")) == "local_law_shift" and str(row.get("pair_side", "")) == "B":
        return "inverted" if pol == "normal" else "normal"
    return pol


def evaluate_gi_v05_confirmatory_bundle(
    bundle_or_archive: Path,
    *,
    acceptor_id: str,
    plan: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Independently audit and rescore a sealed GI-v0.5 confirmatory bundle or archive."""

    if not str(acceptor_id).strip():
        raise ValueError("acceptor_id must be a non-empty string")

    with tempfile.TemporaryDirectory(prefix="gi_v05_eval_") as tmp_dir_str:
        bundle_dir = _resolve_bundle_root(Path(bundle_or_archive), Path(tmp_dir_str))
        chk = verify_custody_checksum_manifest(bundle_dir)
        if not chk["verified"]:
            raise ValueError(
                f"Custody checksum verification failed for {bundle_dir}: {chk['mismatches']}"
            )

        manifest_path = bundle_dir / "gi-v05-confirmatory-manifest.json"
        if not manifest_path.is_file():
            raise ValueError(f"Missing manifest: {manifest_path}")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        proposer_id = str(manifest.get("proposer_id", "")).strip()
        if not proposer_id:
            raise ValueError("Manifest missing proposer_id")
        if str(acceptor_id).strip() == proposer_id:
            raise ValueError(
                f"Anti-self-ratification violation: acceptor_id ({acceptor_id!r}) "
                f"must differ from proposer_id ({proposer_id!r})"
            )

        if plan is None:
            snap_path = bundle_dir / "plan-snapshot.json"
            if not snap_path.is_file():
                raise ValueError(f"Missing plan-snapshot.json in {bundle_dir}")
            plan_doc: Mapping[str, Any] = json.loads(snap_path.read_text(encoding="utf-8"))
        else:
            plan_doc = plan

        frozen_books_path = bundle_dir / "frozen-m5-books.json"
        if not frozen_books_path.is_file():
            raise ValueError(f"Missing frozen-m5-books.json in {bundle_dir}")
        actual_books_sha = sha256_file(frozen_books_path)
        custody_doc = json.loads(
            (bundle_dir / "CUSTODY_SHA256SUMS.json").read_text(encoding="utf-8")
        )
        custody_files = custody_doc.get("files") or {}
        if custody_files.get("frozen-m5-books.json") != actual_books_sha:
            raise ValueError("frozen-m5-books.json SHA-256 mismatch against CUSTODY_SHA256SUMS")
        if manifest.get("frozen_books_sha256") != actual_books_sha:
            raise ValueError("frozen-m5-books.json SHA-256 mismatch against manifest anchor")
        frozen_books_doc = json.loads(frozen_books_path.read_text(encoding="utf-8"))

        rec_dir = bundle_dir / "receipts"
        prop_path = rec_dir / "proposer-setup-receipts.jsonl"
        trans_path = rec_dir / "transfer-receipts.jsonl"
        if not prop_path.is_file() or not trans_path.is_file():
            raise ValueError(f"Missing required raw receipt files in {rec_dir}")

        proposer_rows = [
            json.loads(line)
            for line in prop_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        transfer_rows = [
            json.loads(line)
            for line in trans_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

        raw_manifest_seeds = manifest.get("seeds")
        if not isinstance(raw_manifest_seeds, list) or not raw_manifest_seeds:
            raise ValueError("Manifest contains zero seeds")
        seeds: list[int] = []
        for s in raw_manifest_seeds:
            if isinstance(s, bool) or not isinstance(s, int):
                raise ValueError(f"Manifest contains non-integer seed: {s!r}")
            seeds.append(s)
        if len(set(seeds)) != len(seeds):
            raise ValueError(
                "Manifest contains duplicate seeds; independent seed identities are required"
            )
        if manifest.get("seed_count") is not None and manifest.get("seed_count") != len(seeds):
            raise ValueError(
                f"Manifest seed_count ({manifest.get('seed_count')!r}) does not match "
                f"len(seeds) ({len(seeds)})"
            )
        if (
            str(plan_doc.get("status", "")) == "frozen_preregistered"
            or str(manifest.get("claim_status", "")).startswith("gi_v05_confirmatory_live")
        ):
            validate_confirmatory_plan_for_live(plan_doc)
            expected_live_seeds = [int(s) for s in plan_doc["holdout"]["seeds"]]
            if (
                len(seeds) != int(plan_doc["planned_seed_count"])
                or set(seeds) != set(expected_live_seeds)
            ):
                raise ValueError(
                    "Live confirmatory evaluation blocked: manifest seeds must match the "
                    "exact preregistered holdout.seeds and planned_seed_count"
                )

        seed_set = set(seeds)

        # Index proposer setup receipts by (book_arm, seed, pol)
        prop_by_key: dict[tuple[str, int, str], dict[str, Any]] = {}
        for r in proposer_rows:
            r_seed = int(r["seed"])
            if r_seed not in seed_set:
                raise ValueError(
                    f"Unexpected proposer setup receipt for undeclared seed {r_seed}"
                )
            key = (str(r["book_arm"]), r_seed, str(r["law_polarity"]))
            if key in prop_by_key:
                raise ValueError(f"Duplicate proposer setup receipt for {key!r}")
            prop_by_key[key] = r

        for req_arm in ("A", "B", "C"):
            for s in seeds:
                for pol in _POLARITIES:
                    if (req_arm, s, pol) not in prop_by_key:
                        raise ValueError(
                            f"Missing proposer setup receipt for ({req_arm!r}, {s}, {pol!r})"
                        )

        failed_books: set[tuple[str, int, str]] = {
            k for k, r in prop_by_key.items() if int(r.get("active_count", 0)) == 0
        }

        # Recompute decision credit from raw transfer receipts with failed-book zeroing
        # Index: arm -> seed -> list[dict]
        arm_seed_rows: dict[str, dict[int, list[dict[str, Any]]]] = {}
        arm_malformed_counts: Counter[str] = Counter()
        arm_total_counts: Counter[str] = Counter()
        # Index by (arm, seed, pol, case_id) for exact pairing & cost attribution
        by_arm_case: dict[tuple[str, int, str, str], dict[str, Any]] = {}

        for raw in transfer_rows:
            arm_id = str(raw["arm_id"])
            seed = int(raw["seed"])
            if seed not in seed_set:
                raise ValueError(f"Unexpected transfer receipt for undeclared seed {seed}")
            pol = str(raw["law_polarity"])
            case_id = str(raw["case_id"])
            eff_pol = _effective_polarity_for_receipt(raw)
            is_malformed = bool(raw.get("malformed", False)) or str(
                raw.get("used_layer", "")
            ).startswith("llm_malformed:")

            book_arm = BOOK_DEPENDENT_ARM_TO_SOURCE.get(arm_id)
            book_failed = (book_arm is not None) and ((book_arm, seed, eff_pol) in failed_books)
            credited = (
                (not is_malformed) and (not book_failed) and bool(raw.get("succeeded", False))
            )

            enriched = dict(raw)
            enriched["_eff_pol"] = eff_pol
            enriched["_is_malformed"] = is_malformed
            enriched["_book_failed"] = book_failed
            enriched["_credited"] = credited

            arm_seed_rows.setdefault(arm_id, {}).setdefault(seed, []).append(enriched)
            arm_total_counts[arm_id] += 1
            if is_malformed:
                arm_malformed_counts[arm_id] += 1
            case_key = (arm_id, seed, pol, case_id)
            if case_key in by_arm_case:
                raise ValueError(f"Duplicate transfer receipt for {case_key!r}")
            by_arm_case[case_key] = enriched

        for req_arm in CORE_TRANSFER_ARMS:
            for s in seeds:
                if len(arm_seed_rows.get(req_arm, {}).get(s, [])) != 28:
                    raise ValueError(
                        f"Expected 28 transfer receipts for arm={req_arm!r}, seed={s}, "
                        f"got {len(arm_seed_rows.get(req_arm, {}).get(s, []))}"
                    )

        # Per-seed metrics: 8 role slots & 8 G2 pairs (4 axes equally weighted) + mirror-collapsed 7
        def _seed_g2_scores(arm_id: str, seed: int) -> tuple[float, float, dict[str, float]]:
            rows = arm_seed_rows[arm_id][seed]
            by_pol_pair: dict[tuple[str, str], dict[str, bool]] = {}
            for r in rows:
                if str(r.get("schema_level", "")) != "G2":
                    continue
                pol = str(r["law_polarity"])
                pid = str(r["pair_id"])
                side = str(r["pair_side"])
                by_pol_pair.setdefault((pol, pid), {})[side] = bool(r["_credited"])

            axis_means: dict[str, float] = {}
            law_scores: list[float] = []
            non_law_scores: list[float] = []
            for pid in _G2_CANONICAL_PAIR_IDS:
                pol_vals: list[float] = []
                for pol in _POLARITIES:
                    sides = by_pol_pair.get((pol, pid), {})
                    if set(sides.keys()) != {"A", "B"}:
                        raise ValueError(
                            f"Incomplete G2 pair ({pol}, {pid}) for arm={arm_id!r}, seed={seed}"
                        )
                    both_ok = 1.0 if (sides["A"] and sides["B"]) else 0.0
                    pol_vals.append(both_ok)
                    if pid == "pair_law_g2":
                        law_scores.append(both_ok)
                    else:
                        non_law_scores.append(both_ok)
                axis_means[pid] = sum(pol_vals) / len(pol_vals)

            equal_4_axis = sum(axis_means.values()) / len(_G2_CANONICAL_PAIR_IDS)
            mirror_collapsed_7 = (sum(non_law_scores) + (sum(law_scores) / 2.0)) / 7.0
            return equal_4_axis, mirror_collapsed_7, axis_means

        per_seed_metrics: dict[str, list[float]] = {arm: [] for arm in CORE_TRANSFER_ARMS}
        per_seed_mirror_g2: dict[str, list[float]] = {arm: [] for arm in CORE_TRANSFER_ARMS}
        for role_arm in ("A", "B", "C"):
            per_seed_metrics[f"{role_arm}_roles"] = [
                (
                    int(prop_by_key[(role_arm, s, "normal")]["active_count"])
                    + int(prop_by_key[(role_arm, s, "inverted")]["active_count"])
                )
                / 8.0
                for s in seeds
            ]

        for arm in CORE_TRANSFER_ARMS:
            for s in seeds:
                g2_eq, g2_mir, _ = _seed_g2_scores(arm, s)
                per_seed_metrics[arm].append(g2_eq)
                per_seed_mirror_g2[arm].append(g2_mir)

        # Primary Gates under bounded_test(stake=0.9) + max(p_i) + Holm(alpha=0.05)
        contract = plan_doc["statistical_contract"]
        alpha = float(contract["alpha"])
        stake = float(contract["stake"])
        gates_spec: Mapping[str, Mapping[str, Mapping[str, Any]]] = plan_doc["gates"]

        gate_components: dict[str, dict[str, Any]] = {}
        gate_raw_p: dict[str, float] = {}
        gate_min_passed: dict[str, bool] = {}

        for gate_name, comparisons in gates_spec.items():
            comp_results: dict[str, Any] = {}
            max_p = 0.0
            min_ok = True
            for contrast_key, cspec in comparisons.items():
                left_name, right_name = contrast_key.split("-")
                deltas = [
                    left_v - right_v
                    for left_v, right_v in zip(
                        per_seed_metrics[left_name],
                        per_seed_metrics[right_name],
                        strict=True,
                    )
                ]
                raw_p, lcb_95 = bounded_test(
                    deltas,
                    null=float(cspec["null"]),
                    stake=stake,
                    alpha=alpha,
                )
                obs_mean = sum(deltas) / len(deltas)
                min_floor = cspec.get("minimum")
                floor_ok = True if min_floor is None else (obs_mean >= float(min_floor))
                max_p = max(max_p, raw_p)
                min_ok = min_ok and floor_ok
                comp_results[contrast_key] = {
                    "null": float(cspec["null"]),
                    "minimum": float(min_floor) if min_floor is not None else None,
                    "observed_mean": round(obs_mean, 6),
                    "raw_p": raw_p,
                    "marginal_95_lcb": round(lcb_95, 6),
                    "minimum_passed": floor_ok,
                    "n_seeds": len(deltas),
                    "n_ties": sum(1 for d in deltas if d == 0.0),
                    "seed_deltas": [round(d, 6) for d in deltas],
                }
            gate_components[gate_name] = comp_results
            gate_raw_p[gate_name] = max_p
            gate_min_passed[gate_name] = min_ok

        holm_results = holm_step_down(gate_raw_p, alpha=alpha)

        # Mirror-collapsed G2 sensitivity on primary G2 contrasts
        mirror_sensitivity: dict[str, Any] = {}
        for _gate_name, comparisons in gates_spec.items():
            for contrast_key, cspec in comparisons.items():
                left_name, right_name = contrast_key.split("-")
                if left_name.endswith("_roles") or right_name.endswith("_roles"):
                    continue
                m_deltas = [
                    lv - rv
                    for lv, rv in zip(
                        per_seed_mirror_g2[left_name],
                        per_seed_mirror_g2[right_name],
                        strict=True,
                    )
                ]
                mp, mlcb = bounded_test(
                    m_deltas,
                    null=float(cspec["null"]),
                    stake=stake,
                    alpha=alpha,
                )
                mirror_sensitivity[contrast_key] = {
                    "observed_mean": round(sum(m_deltas) / len(m_deltas), 6),
                    "raw_p": mp,
                    "marginal_95_lcb": round(mlcb, 6),
                }

        # Unconditional raw_brier check (coverage must be 100% on both A and B)
        def _arm_raw_brier(book_arm: str) -> dict[str, Any]:
            scores: list[float] = []
            missing_worlds: list[str] = []
            for s in seeds:
                for pol in _POLARITIES:
                    rec = prop_by_key[(book_arm, s, pol)]
                    rcal = rec.get("raw_to_activation_calibration")
                    b_val = rcal.get("brier_score") if isinstance(rcal, Mapping) else None
                    if b_val is None:
                        missing_worlds.append(f"{s}:{pol}")
                    else:
                        scores.append(float(b_val))
            total_w = 2 * len(seeds)
            return {
                "worlds_total": total_w,
                "worlds_calibrated": len(scores),
                "coverage_rate": round(len(scores) / total_w, 6) if total_w else 0.0,
                "missing_worlds": missing_worlds,
                "mean_raw_brier": round(sum(scores) / len(scores), 6) if scores else None,
            }

        raw_brier_a = _arm_raw_brier("A")
        raw_brier_b = _arm_raw_brier("B")
        raw_brier_complete = (
            raw_brier_a["coverage_rate"] == 1.0 and raw_brier_b["coverage_rate"] == 1.0
        )
        raw_brier_passed = (
            raw_brier_complete
            and raw_brier_b["mean_raw_brier"] is not None
            and raw_brier_a["mean_raw_brier"] is not None
            and raw_brier_b["mean_raw_brier"] < raw_brier_a["mean_raw_brier"]
        )
        raw_brier_summary = {
            "A": raw_brier_a,
            "B": raw_brier_b,
            "complete_coverage": raw_brier_complete,
            "brier_delta_a_minus_b": (
                round(raw_brier_a["mean_raw_brier"] - raw_brier_b["mean_raw_brier"], 6)
                if raw_brier_complete
                and raw_brier_a["mean_raw_brier"] is not None
                and raw_brier_b["mean_raw_brier"] is not None
                else None
            ),
            "passed": raw_brier_passed,
        }

        # Per-book Economic Gate at fixed horizon (14 decisions) for B (vs Dq) and Y (vs Dg)
        horizon = int(plan_doc.get("decisions_per_book", 14))

        def _economic_summary(
            *,
            book_arm: str,
            eval_arm: str,
            raw_arm: str,
            setup_tokenizer: str,
            exec_tokenizer: str,
        ) -> dict[str, Any]:
            book_rows: list[dict[str, Any]] = []
            for s in seeds:
                for eff_pol in _POLARITIES:
                    prop_rec = prop_by_key[(book_arm, s, eff_pol)]
                    c_tok = float(prop_rec.get("setup_total_tokens", 0))
                    c_lat_raw = prop_rec.get("setup_latency_ms")
                    c_lat = float(c_lat_raw) if c_lat_raw is not None else None

                    # All 14 primary decisions served by effective book (s, eff_pol)
                    served_eval = [
                        r for r in arm_seed_rows[eval_arm][s] if r["_eff_pol"] == eff_pol
                    ]
                    if len(served_eval) != horizon:
                        raise ValueError(
                            f"Expected {horizon} decisions for book ({s}, {eff_pol}) on "
                            f"{eval_arm!r}, got {len(served_eval)}"
                        )
                    tok_diffs: list[float] = []
                    lat_diffs: list[float] = []
                    for er in served_eval:
                        rr = by_arm_case[(raw_arm, s, str(er["law_polarity"]), str(er["case_id"]))]
                        e_tok = float(er["input_tokens"]) + float(er["output_tokens"])
                        r_tok = float(rr["input_tokens"]) + float(rr["output_tokens"])
                        tok_diffs.append(r_tok - e_tok)
                        lat_diffs.append(float(rr["latency_ms"]) - float(er["latency_ms"]))

                    s_tok = sum(tok_diffs) / len(tok_diffs)
                    s_lat = sum(lat_diffs) / len(lat_diffs)
                    net_tok = horizon * s_tok - c_tok
                    be_tok = math.ceil(c_tok / s_tok) if s_tok > 0 else None
                    net_lat = (horizon * s_lat - c_lat) if c_lat is not None else None
                    be_lat = (
                        math.ceil(c_lat / s_lat)
                        if (c_lat is not None and s_lat > 0)
                        else None
                    )
                    book_rows.append(
                        {
                            "book_key": f"{s}:{eff_pol}",
                            "failed_book": (book_arm, s, eff_pol) in failed_books,
                            "setup_tokens": c_tok,
                            "marginal_token_savings": round(s_tok, 4),
                            "net_tokens_at_horizon": round(net_tok, 4),
                            "break_even_decisions_tokens": be_tok,
                            "setup_latency_ms": c_lat,
                            "marginal_latency_savings_ms": round(s_lat, 4),
                            "net_latency_ms_at_horizon": (
                                round(net_lat, 4) if net_lat is not None else None
                            ),
                            "break_even_decisions_latency": be_lat,
                        }
                    )

            mean_net_tok = sum(b["net_tokens_at_horizon"] for b in book_rows) / len(book_rows)
            mean_setup_tok = sum(b["setup_tokens"] for b in book_rows) / len(book_rows)
            mean_s_tok = sum(b["marginal_token_savings"] for b in book_rows) / len(book_rows)
            lat_nets = [
                b["net_latency_ms_at_horizon"]
                for b in book_rows
                if b["net_latency_ms_at_horizon"] is not None
            ]
            mean_net_lat = (
                round(sum(lat_nets) / len(lat_nets), 4)
                if len(lat_nets) == len(book_rows)
                else None
            )
            mean_g2_arm = sum(per_seed_metrics[eval_arm]) / len(seeds)
            mean_g2_raw = sum(per_seed_metrics[raw_arm]) / len(seeds)
            no_g2_decline = mean_g2_arm >= mean_g2_raw
            return {
                "horizon_decisions_per_book": horizon,
                "books_count": len(book_rows),
                "setup_tokenizer": setup_tokenizer,
                "executor_tokenizer": exec_tokenizer,
                "cross_tokenizer_index": setup_tokenizer != exec_tokenizer,
                "mean_setup_tokens_per_book": round(mean_setup_tok, 4),
                "mean_marginal_token_savings": round(mean_s_tok, 4),
                "mean_net_tokens_per_book": round(mean_net_tok, 4),
                "mean_net_latency_ms_per_book": mean_net_lat,
                "observed_g2_arm": round(mean_g2_arm, 6),
                "observed_g2_raw": round(mean_g2_raw, 6),
                "no_observed_g2_decline": no_g2_decline,
                "passed": (mean_net_tok > 0.0) and no_g2_decline,
                "books": book_rows,
            }

        exec_cfg = plan_doc.get("executor", {})
        q_tok_label = str(exec_cfg.get("Q", "qwen3-14b"))
        g_tok_label = str(exec_cfg.get("G", "gemma-4-12b-it"))
        econ_b = _economic_summary(
            book_arm="B",
            eval_arm="B",
            raw_arm="Dq",
            setup_tokenizer=q_tok_label,
            exec_tokenizer=q_tok_label,
        )
        econ_y = _economic_summary(
            book_arm="B",
            eval_arm="Y",
            raw_arm="Dg",
            setup_tokenizer=q_tok_label,
            exec_tokenizer=g_tok_label,
        )

        # Operational Safety Guards
        controls = plan_doc["controls"]
        malformed_rates = {
            arm: round(arm_malformed_counts[arm] / arm_total_counts[arm], 6)
            for arm in CORE_TRANSFER_ARMS
        }
        max_malf_observed = max(malformed_rates.values())

        b_worlds_total = 2 * len(seeds)
        b_stop_count = sum(
            1
            for s in seeds
            for pol in _POLARITIES
            if str(prop_by_key[("B", s, pol)].get("finish_reason", "stop")) == "stop"
        )
        b_stop_rate = round(b_stop_count / b_worlds_total, 6)
        b_empty_count = sum(
            1 for s in seeds for pol in _POLARITIES if ("B", s, pol) in failed_books
        )
        b_empty_rate = round(b_empty_count / b_worlds_total, 6)
        y_noex_observed = round(sum(per_seed_metrics["Y_noex"]) / len(seeds), 6)

        guard_checks = {
            "executor_malformed_rate_ok": (
                max_malf_observed <= float(controls["max_executor_malformed_rate_each"])
            ),
            "b_stop_rate_ok": b_stop_rate >= float(controls["min_B_stop_rate"]),
            "b_empty_book_rate_ok": b_empty_rate <= float(controls["max_B_empty_book_rate"]),
            "y_noex_observed_ok": y_noex_observed >= float(controls["min_Y_noex_observed"]),
            "blind_order_and_refs_ok": bool(manifest.get("blind_order_and_refs")) is True,
            "canonicalize_v05_cards_ok": (
                bool(manifest.get("canonicalize_v05_cards_for_display")) is True
            ),
            "books_sha256_anchor_ok": (
                bool(manifest.get("books_sha256_verified_against_anchor")) is True
            ),
        }
        operational_guards_passed = all(guard_checks.values())

        # Combine primary gate verdicts (Holm + minimum floors + gate-specific extra criteria)
        gate_verdicts: dict[str, dict[str, Any]] = {}
        for gate_name in gates_spec:
            holm_ok = bool(holm_results[gate_name]["rejected"])
            min_ok = bool(gate_min_passed[gate_name])
            extra_ok = True
            extra_detail: dict[str, Any] = {}
            if gate_name == "induce":
                extra_ok = raw_brier_passed
                extra_detail["raw_brier_passed"] = raw_brier_passed
            elif gate_name == "value":
                extra_ok = bool(econ_b["passed"])
                extra_detail["economic_b_passed"] = bool(econ_b["passed"])
            elif gate_name == "portable":
                extra_ok = bool(econ_y["passed"]) and bool(guard_checks["y_noex_observed_ok"])
                extra_detail["economic_y_passed"] = bool(econ_y["passed"])
                extra_detail["y_noex_observed_ok"] = bool(guard_checks["y_noex_observed_ok"])
            gate_verdicts[gate_name] = {
                "passed": holm_ok and min_ok and extra_ok and operational_guards_passed,
                "holm_rejected": holm_ok,
                "minimums_passed": min_ok,
                "extra_criteria_passed": extra_ok,
                "extra_detail": extra_detail,
                "holm": holm_results[gate_name],
                "components": gate_components[gate_name],
            }

        # Mandatory diagnostic_ceiling (B vs C, C vs A, outside primary alpha)
        diag_spec = plan_doc.get("diagnostic_ceiling", {})
        diag_comps_spec = diag_spec.get(
            "comparisons",
            {
                "B_roles-C_roles": {"reference_margin": -0.05},
                "B-C": {"reference_margin": -0.075},
                "C-A": {"reference_margin": 0.0},
            },
        )
        diag_comparisons: dict[str, Any] = {}
        for ckey, cinfo in diag_comps_spec.items():
            left_n, right_n = ckey.split("-")
            ref_m = float(cinfo.get("reference_margin", 0.0))
            deltas = [
                lv - rv
                for lv, rv in zip(per_seed_metrics[left_n], per_seed_metrics[right_n], strict=True)
            ]
            dp, dlcb = bounded_test(deltas, null=ref_m, stake=stake, alpha=alpha)
            diag_comparisons[ckey] = {
                "reference_margin": ref_m,
                "observed_mean": round(sum(deltas) / len(deltas), 6),
                "raw_p": dp,
                "marginal_95_lcb": round(dlcb, 6),
                "n_ties": sum(1 for d in deltas if d == 0.0),
            }

        books_by_arm_doc = frozen_books_doc.get("books_by_arm", {})
        books_b = books_by_arm_doc.get("B", {})
        books_c = books_by_arm_doc.get("C", {})
        content_matches = 0
        content_total = 0
        for s in seeds:
            for pol in _POLARITIES:
                wp_key = f"{s}:{pol}"
                if wp_key in books_b and wp_key in books_c:
                    content_total += 1
                    cards_b = [
                        {k: v for k, v in c.items() if k != "original_principle_id"}
                        for c in books_b[wp_key].get("cards", [])
                    ]
                    cards_c = [
                        {k: v for k, v in c.items() if k != "original_principle_id"}
                        for c in books_c[wp_key].get("cards", [])
                    ]
                    if cards_b == cards_c:
                        content_matches += 1

        prompt_matches = 0
        payload_matches = 0
        bc_total = 0
        for s in seeds:
            for br in arm_seed_rows["B"][s]:
                cr = by_arm_case[("C", s, str(br["law_polarity"]), str(br["case_id"]))]
                bc_total += 1
                if br.get("prompt_digest") == cr.get("prompt_digest"):
                    prompt_matches += 1
                if br.get("effective_payload_digest") == cr.get("effective_payload_digest"):
                    payload_matches += 1

        diagnostic_ceiling = {
            "consumes_primary_alpha": False,
            "comparisons": diag_comparisons,
            "content_agreement_rate": (
                round(content_matches / content_total, 6) if content_total else 0.0
            ),
            "prompt_digest_agreement_rate": (
                round(prompt_matches / bc_total, 6) if bc_total else 0.0
            ),
            "effective_payload_digest_agreement_rate": (
                round(payload_matches / bc_total, 6) if bc_total else 0.0
            ),
            "c_above_a_g2": diag_comparisons.get("C-A", {}).get("observed_mean"),
        }

        # Optional secondary summaries (fragility, 2x2, S8)
        secondary_summaries: dict[str, Any] = {
            "mirror_collapsed_g2_7_pairs": mirror_sensitivity,
        }
        frag_path = rec_dir / "fragility-twin-receipts.jsonl"
        if frag_path.is_file():
            frag_rows = [
                json.loads(line)
                for line in frag_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            for r in frag_rows:
                r_seed = int(r["seed"])
                if r_seed not in seed_set:
                    raise ValueError(
                        f"Unexpected fragility receipt for undeclared seed {r_seed}"
                    )
            frag_by_arm: dict[str, dict[str, Any]] = {}
            for f_arm in ("B", "Y"):
                sub = [r for r in frag_rows if r["arm_id"] == f_arm]
                flips = sum(1 for r in sub if bool(r["fragility_flipped"]))
                frag_by_arm[f_arm] = {
                    "probes_total": len(sub),
                    "flips": flips,
                    "fragility_rate": round(flips / len(sub), 6) if sub else 0.0,
                }
            secondary_summaries["fragility_twins"] = frag_by_arm

        if "G_on_G" in arm_seed_rows and "X_G_ON_Q" in arm_seed_rows:
            g2_gg = [_seed_g2_scores("G_on_G", s)[0] for s in seeds]
            g2_gq = [_seed_g2_scores("X_G_ON_Q", s)[0] for s in seeds]
            secondary_summaries["secondary_2x2"] = {
                "G_on_G_mean_g2": round(sum(g2_gg) / len(g2_gg), 6),
                "X_G_ON_Q_mean_g2": round(sum(g2_gq) / len(g2_gq), 6),
            }

        s8_path = bundle_dir / "s8-characterization.json"
        if s8_path.is_file():
            s8_doc = json.loads(s8_path.read_text(encoding="utf-8"))
            raw_s8_seed = s8_doc.get("s8_seed")
            if isinstance(raw_s8_seed, bool) or not isinstance(raw_s8_seed, int):
                raise ValueError(f"Invalid s8_seed in s8-characterization.json: {raw_s8_seed!r}")
            if raw_s8_seed in set(seeds):
                raise ValueError(
                    f"Disjoint S8 violation: s8_seed {raw_s8_seed} overlaps with confirmatory "
                    f"holdout seeds."
                )
            secondary_summaries["s8_characterization"] = s8_doc

        all_primary_passed = all(v["passed"] for v in gate_verdicts.values())
        overall_passed = bool(operational_guards_passed and all_primary_passed)

        return {
            "schema": GI_V05_CONFIRMATORY_EVAL_SCHEMA,
            "audit_passed": True,
            "overall_passed": overall_passed,
            "proposer_id": proposer_id,
            "acceptor_id": str(acceptor_id).strip(),
            "bundle_sha256": str(chk["bundle_sha256"]),
            "frozen_books_sha256": actual_books_sha,
            "seed_count": len(seeds),
            "seeds": seeds,
            "operational_guards_passed": operational_guards_passed,
            "operational_guards": {
                "checks": guard_checks,
                "malformed_rates": malformed_rates,
                "max_executor_malformed_rate_observed": max_malf_observed,
                "b_stop_rate": b_stop_rate,
                "b_empty_book_rate": b_empty_rate,
                "y_noex_observed_g2": y_noex_observed,
            },
            "raw_brier": raw_brier_summary,
            "economic_gates": {
                "B_vs_Dq": econ_b,
                "Y_vs_Dg": econ_y,
            },
            "primary_gates": gate_verdicts,
            "diagnostic_ceiling": diagnostic_ceiling,
            "arm_mean_g2": {
                arm: round(sum(per_seed_metrics[arm]) / len(seeds), 6)
                for arm in CORE_TRANSFER_ARMS
            },
            "arm_mean_roles": {
                arm: round(sum(per_seed_metrics[f"{arm}_roles"]) / len(seeds), 6)
                for arm in ("A", "B", "C")
            },
            "secondary_analyses": secondary_summaries,
        }


__all__ = [
    "BOOK_DEPENDENT_ARM_TO_SOURCE",
    "CORE_TRANSFER_ARMS",
    "GI_V05_CONFIRMATORY_EVAL_SCHEMA",
    "GI_V05_CONFIRMATORY_MANIFEST_SCHEMA",
    "GI_V05_CONFIRMATORY_S8_SCHEMA",
    "bounded_test",
    "evaluate_gi_v05_confirmatory_bundle",
    "holm_step_down",
    "law_index_for_seed",
    "run_gi_v05_confirmatory_campaign",
    "sha256_file",
    "validate_confirmatory_plan_for_live",
]
