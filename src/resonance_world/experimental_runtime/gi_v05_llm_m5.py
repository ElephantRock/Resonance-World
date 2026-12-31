"""GI-v0.5 Core — LLM-Proposed M5 Induction (C > 0), Independent Gen-2 Validation & RB > 0.

Builds strictly on top of frozen GI-v0.4 public contracts without mutating any
``gi_v04_*`` module:

1. **LLM-Proposed M5 Induction** (``induce_and_validate_m5_with_llm``):
   - Feeds ONLY authorized ``Gen-1`` public records into an LLM proposer after a
     fail-closed pre-call privacy audit.
   - Enforces ``validator_id != proposer_id`` (anti-self-ratification).
   - Validates every proposed candidate independently on disjoint ``Gen-2``
     public services (``min_independent_support >= 2``; no single-shot activation).
   - Tracks real non-zero induction cost ``C > 0`` (calls, input/output tokens,
     latency, malformed proposals) for honest break-even ``ceil(C / S)``.
2. **Bounded Reasoning Budget Wrapper** (``BoundedReasoningTransferBackend``):
   - Parameterizes ``reasoning_budget_tokens`` (``0`` vs ``> 0``) with strict
     ``<think>`` stripping and unclosed-truncation malformation accounting.
3. **Offline Comparison & Mandatory Two-World Zero-Leakage Gate**
   (``run_gi_v05_offline_comparison``, ``run_gi_v05_two_world_zero_leakage_gate``).
"""

from __future__ import annotations

import hashlib
import inspect
import json
import math
import random
import re
import time
import urllib.request
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from resonance_world.experimental_runtime.gi_v04_adaptation_efficiency import (
    compute_economic_breakeven,
)
from resonance_world.experimental_runtime.gi_v04_arena import (
    GI_V04_ACTIONS,
    ArmMemoryState,
    PublicEvidenceRecord,
    build_gi_v04_world,
    build_neutral_source_ledger,
    derive_arm_memory_from_ledger,
)
from resonance_world.experimental_runtime.gi_v04_m5 import (
    _OPPOSITE_CUES,
    ACTION_CLASS_MAP,
    ACTION_TO_CLASS,
    AbstractPrincipleBook,
    _extract_direction_signature,
    anonymize_source_symptom,
)
from resonance_world.experimental_runtime.gi_v04_transfer import (
    _FORBIDDEN_PRIVATE_TOKENS,
    GIV04LLMBackend,
    LLMCallResult,
    MockTransferLLMBackend,
    OpenAICompatTransferBackend,
    _score_arm_receipts,
    build_transfer_prompt,
    strip_v04_thinking_tags,
)

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)

CANONICAL_PUBLIC_PATTERNS: tuple[str, ...] = (
    "concurrency_up=>throughput_up,wait_down",
    "concurrency_up=>wait_up,throughput_down",
    "ttl_expiry=>origin_miss_burst",
    "dependency_stall=>caller_backlog",
)

GI_V05_PARSER_VERSION: str = "parse_v05_action-v1"
GI_V05_CARD_TEMPLATE_VERSION: str = "gi-v05-card-template-v1"
GI_V05_NEUTRAL_ACTIONS: tuple[str, ...] = (
    "act_alpha",
    "act_beta",
    "act_gamma",
    "act_delta",
)


@dataclass(frozen=True)
class PrecedentLedgerEntry:
    """Previously rejected or abstained proposal record for RW-IDEA-001 precedent gating."""

    failure_pattern: str
    verified_action: str
    status: str = "abstained"
    reason: str = "failed_gen2_validation"
    seed_or_run_id: str = "prior"

    def to_dict(self) -> dict[str, str]:
        return {
            "failure_pattern": self.failure_pattern,
            "verified_action": self.verified_action,
            "status": self.status,
            "reason": self.reason,
            "seed_or_run_id": self.seed_or_run_id,
        }


def compute_precedent_digest(precedents: Sequence[Mapping[str, Any]]) -> str:
    """Return canonical SHA-256 digest of rejected/abstained precedents (RW-IDEA-001)."""

    if not precedents:
        return "GENESIS_NO_PRECEDENTS"
    normalized = sorted(
        (
            {
                "failure_pattern": str(p.get("failure_pattern", "")).strip(),
                "verified_action": str(p.get("verified_action", "")).strip(),
                "status": str(p.get("status", "abstained")).strip(),
                "reason": str(p.get("reason", "")).strip(),
            }
            for p in precedents
        ),
        key=lambda d: (d["failure_pattern"], d["verified_action"], d["status"], d["reason"]),
    )
    raw = json.dumps(normalized, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def compute_brier_calibration_summary(
    outcomes: Sequence[tuple[float, bool]],
    *,
    historical_baseline_rate: float = 0.5,
) -> dict[str, Any]:
    """Compute Brier calibration score vs historical base rate (RW-IDEA-001)."""

    n = len(outcomes)
    if n == 0:
        return {
            "n_evaluated": 0,
            "brier_score": None,
            "baseline_brier": None,
            "brier_skill_score": None,
            "historical_baseline_rate": round(float(historical_baseline_rate), 6),
            "mean_predicted_prob": None,
            "empirical_pass_rate": None,
            "beats_historical_baseline": False,
        }
    base = min(1.0, max(0.0, float(historical_baseline_rate)))
    brier = sum((float(p) - (1.0 if y else 0.0)) ** 2 for p, y in outcomes) / n
    base_brier = sum((base - (1.0 if y else 0.0)) ** 2 for _, y in outcomes) / n
    bss = (1.0 - (brier / base_brier)) if base_brier > 1e-12 else None
    mean_p = sum(float(p) for p, _ in outcomes) / n
    emp_y = sum(1.0 for _, y in outcomes if y) / n
    return {
        "n_evaluated": n,
        "brier_score": round(brier, 6),
        "baseline_brier": round(base_brier, 6),
        "brier_skill_score": round(bss, 6) if bss is not None else None,
        "historical_baseline_rate": round(base, 6),
        "mean_predicted_prob": round(mean_p, 6),
        "empirical_pass_rate": round(emp_y, 6),
        "beats_historical_baseline": brier < base_brier - 1e-12,
    }


# ---------------------------------------------------------------------------
# 1. LLM M5 Proposer Protocol, Prompt Builder & Strict Parser
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LLMProposalCallResult:
    """Raw output and real compute telemetry of one LLM M5 induction call."""

    raw_text: str
    model_id: str
    input_tokens: int
    output_tokens: int
    latency_ms: float
    finish_reason: str | None = None
    reasoning_text: str | None = None
    effective_payload_digest: str | None = None
    disable_thinking: bool | None = None
    max_tokens: int | None = None


class M5ProposerBackend(Protocol):
    """Protocol for an LLM backend proposing candidate M5 principles from Gen-1 logs."""

    model_id: str

    def propose(self, *, prompt: str, seed: int) -> LLMProposalCallResult: ...


def compute_source_ledger_sha256(source_ledger: Sequence[PublicEvidenceRecord]) -> str:
    """Compute canonical SHA-256 digest of a public Gen-1/Gen-2 source ledger."""

    rows = [
        {
            "seq": int(r.seq),
            "generation": int(r.generation),
            "case_id": str(r.case_id),
            "service_alias": str(r.service_alias),
            "schema_level": str(r.schema_level),
            "report_text": str(r.report_text),
            "chosen_action": str(r.chosen_action),
            "succeeded": bool(r.succeeded),
        }
        for r in source_ledger
    ]
    raw = json.dumps(rows, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _build_opaque_g1_refs(
    g1_records: Sequence[PublicEvidenceRecord],
    *,
    seed: int,
    scope_tag: str,
) -> tuple[dict[int, str], dict[str, int]]:
    """Generate deterministic collision-free opaque ``ev-<8hex>`` IDs for Gen-1 records."""

    seq_to_ref: dict[int, str] = {}
    ref_to_seq: dict[str, int] = {}
    for rec in g1_records:
        salt = 0
        while True:
            token = (
                f"gi-v05-evref:{seed}:{scope_tag}:{rec.seq}"
                if salt == 0
                else f"gi-v05-evref:{seed}:{scope_tag}:{rec.seq}:{salt}"
            )
            cand = f"ev-{hashlib.sha256(token.encode('utf-8')).hexdigest()[:8]}"
            if cand not in ref_to_seq:
                seq_to_ref[rec.seq] = cand
                ref_to_seq[cand] = rec.seq
                break
            salt += 1
    return seq_to_ref, ref_to_seq


def build_g1_proposer_prompt(
    g1_records: Sequence[PublicEvidenceRecord],
    *,
    allowed_actions: Sequence[str] = GI_V04_ACTIONS,
    precedents: Sequence[Mapping[str, Any]] = (),
    require_calibration_fields: bool = False,
    blind_order_and_refs: bool = False,
    seed: int = 20270401,
    scope_tag: str = "default",
    blinding_meta_out: dict[str, Any] | None = None,
) -> str:
    """Build a strictly public Gen-1 prompt requesting structured JSON M5 proposals.

    When ``blind_order_and_refs=True``, deterministically shuffles both
    ``g1_records`` and ``CANONICAL_PUBLIC_PATTERNS`` under independent PRNGs and
    replaces integer ``seq`` indices with opaque ``ev-<8hex>`` references so a
    positional/order-only heuristic cannot pass induction.
    """

    prec_digest = compute_precedent_digest(precedents)
    displayed_records = list(g1_records)
    displayed_patterns = list(CANONICAL_PUBLIC_PATTERNS)
    seq_to_ref: dict[int, str] = {}
    ref_to_seq: dict[str, int] = {}
    if blind_order_and_refs:
        random.Random(f"gi-v05-g1-order:{seed}:{scope_tag}").shuffle(displayed_records)
        random.Random(f"gi-v05-pat-order:{seed}:{scope_tag}").shuffle(displayed_patterns)
        seq_to_ref, ref_to_seq = _build_opaque_g1_refs(
            g1_records,
            seed=seed,
            scope_tag=scope_tag,
        )
    if blinding_meta_out is not None:
        blinding_meta_out["blind_order_and_refs"] = bool(blind_order_and_refs)
        blinding_meta_out["displayed_pattern_order"] = list(displayed_patterns)
        blinding_meta_out["opaque_ref_to_seq"] = dict(ref_to_seq)

    ev_field_spec = (
        '"evidence_ref" (single opaque string like "ev-xxxxxxxx", NOT a list or integer)'
        if blind_order_and_refs
        else '"evidence_seq" (single integer, NOT a list)'
    )
    required_keys = (
        '"failure_pattern", "applies_if" (non-empty list of strings), '
        '"excluded_if" (list of strings), "verified_action", "source_alias", '
        f'{ev_field_spec}, "predicted_effect" (string), "falsifier" (non-empty string)'
    )
    if require_calibration_fields:
        required_keys += (
            ', "hypothesis" (non-empty string), "expected_effect" (non-empty string), '
            '"abort_if" (non-empty string), "predicted_pass_prob" (float in [0, 1]), '
            '"precedent_digest" (exact string copied verbatim from [REJECTED_PRECEDENTS])'
        )

    example_obj: dict[str, Any] = {
        "failure_pattern": "<one exact line from Allowed canonical failure_pattern values>",
        "applies_if": ["<one exact canonical failure_pattern>"],
        "excluded_if": [],
        "verified_action": "<one value from Allowed verified_action values>",
        "source_alias": "<service alias from matching SUCCEEDED ledger row>",
        **(
            {"evidence_ref": "ev-xxxxxxxx"}
            if blind_order_and_refs
            else {"evidence_seq": 1}
        ),
        "predicted_effect": "<concise expected outcome string>",
        "falsifier": "<concise falsification condition string>",
    }
    if require_calibration_fields:
        example_obj.update(
            {
                "hypothesis": "<concise causal hypothesis string>",
                "expected_effect": "<concise expected Gen-2 effect string>",
                "abort_if": "<concise abort condition string>",
                "predicted_pass_prob": 0.85,
                "precedent_digest": prec_digest,
            }
        )

    lines: list[str] = [
        "You are an operations analyst inducing reusable abstract operational principles (M5).",
        "Analyze ONLY the Gen-1 public incident records below (service_alias, action, outcome).",
        "Return ONLY a JSON array of candidate principles for SUCCEEDED patterns.",
        "Emit at most ONE JSON object per distinct canonical failure_pattern that SUCCEEDED "
        "(<= 4 objects total; no duplicate (failure_pattern, verified_action) pairs).",
        f"Each JSON object MUST contain keys: {required_keys}.",
        "Allowed canonical failure_pattern values (copy ONE string verbatim; "
        "do NOT split on commas):",
        *[f'- "{pat}"' for pat in displayed_patterns],
        f"Allowed verified_action values: {', '.join(allowed_actions)}",
        "",
        "[OUTPUT_JSON_SCHEMA_EXAMPLE]",
        json.dumps([example_obj], indent=2),
    ]
    if require_calibration_fields or precedents:
        lines.extend(
            [
                "",
                "[REJECTED_PRECEDENTS]",
                f"precedent_digest={prec_digest}",
            ]
        )
        if precedents:
            for item in precedents:
                lines.append(
                    f"- status={item.get('status', 'abstained')} "
                    f"pattern={item.get('failure_pattern', '')} "
                    f"action={item.get('verified_action', '')} "
                    f"reason={item.get('reason', '')}"
                )
            lines.append(
                "Do NOT re-propose any (failure_pattern, verified_action) listed in "
                "[REJECTED_PRECEDENTS]."
            )
        else:
            lines.append("- (none)")
        ref_hint = (
            "(never a ledger ref like ev-xxxxxxxx)."
            if blind_order_and_refs
            else "(never a ledger seq like seq=1)."
        )
        lines.append(
            f'Set "precedent_digest" in EVERY proposal object verbatim to "{prec_digest}" '
            f"{ref_hint}"
        )

    lines.extend(["", "[GEN_1_PUBLIC_LEDGER]"])
    for rec in displayed_records:
        out = "SUCCEEDED" if rec.succeeded else "FAILED"
        if blind_order_and_refs:
            lines.append(
                f"- ev_ref={seq_to_ref[rec.seq]} gen={rec.generation} alias={rec.service_alias} "
                f"action={rec.chosen_action} outcome={out} | {rec.report_text}"
            )
        else:
            lines.append(
                f"- seq={rec.seq} gen={rec.generation} alias={rec.service_alias} "
                f"action={rec.chosen_action} outcome={out} | {rec.report_text}"
            )
    lines.append("")
    lines.append("JSON Proposals:")
    return "\n".join(lines)


def _normalize_evidence_seq(raw_val: Any) -> int | None:
    """Accept an int or a 1-element list ``[int]`` (syntactic tolerance only)."""

    if isinstance(raw_val, bool):
        return None
    if isinstance(raw_val, int):
        return raw_val
    if isinstance(raw_val, list) and len(raw_val) == 1:
        elem = raw_val[0]
        if not isinstance(elem, bool) and isinstance(elem, int):
            return elem
    return None


def _normalize_evidence_ref(raw_val: Any) -> str | None:
    """Accept an opaque ``ev-...`` string or a 1-element list ``["ev-..."]``; reject ints."""

    if isinstance(raw_val, bool) or isinstance(raw_val, int):
        return None
    if isinstance(raw_val, list) and len(raw_val) == 1:
        raw_val = raw_val[0]
    if isinstance(raw_val, str):
        cleaned = raw_val.strip()
        if cleaned.startswith("ev-") and len(cleaned) >= 5:
            return cleaned
    return None


def _normalize_nonempty_str(raw_val: Any) -> str:
    """Normalize a string field while treating ``None`` and empty lists ``[]`` as empty."""

    if raw_val is None:
        return ""
    if isinstance(raw_val, str):
        return raw_val.strip()
    if isinstance(raw_val, list):
        parts = [str(x).strip() for x in raw_val if x is not None and str(x).strip()]
        return "; ".join(parts) if parts else ""
    return str(raw_val).strip()


def parse_llm_m5_proposals(
    raw_text: str,
    *,
    allowed_actions: Sequence[str] = GI_V04_ACTIONS,
    require_calibration_fields: bool = False,
    expected_precedent_digest: str | None = None,
    opaque_ref_mode: bool = False,
    max_proposals: int | None = len(CANONICAL_PUBLIC_PATTERNS),
    malformed_reasons_out: dict[str, int] | None = None,
    raw_proposals_with_prob_out: list[tuple[int, float]] | None = None,
    valid_raw_indices_out: list[int] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Parse structured JSON proposals strictly after checking/stripping <think> tags.

    Returns ``(valid_proposals, malformed_count)``. Never raises on malformed LLM
    text so operational errors stay cleanly accounted in setup cost telemetry.

    Scientific gates stay strictly enforced (unclosed ``<think>`` rejection,
    ``max_proposals`` anti-brute-force cap, single-action-per-pattern check,
    canonical ``failure_pattern``, allowed ``verified_action``, opaque
    ``evidence_ref`` when blinded, exact ``precedent_digest``, finite
    ``predicted_pass_prob`` in ``[0, 1]``).
    """

    def _bump(reason: str) -> None:
        if malformed_reasons_out is not None:
            malformed_reasons_out[reason] = malformed_reasons_out.get(reason, 0) + 1

    if has_unclosed_thinking_tag(raw_text):
        _bump("unclosed_thinking_tag")
        return [], 1

    stripped = strip_v04_thinking_tags(raw_text).strip()
    if not stripped:
        _bump("bad_json")
        return [], 1

    fence_match = _JSON_FENCE_RE.search(stripped)
    candidate_json = fence_match.group(1).strip() if fence_match else stripped

    try:
        parsed = json.loads(candidate_json)
    except json.JSONDecodeError:
        _bump("bad_json")
        return [], 1

    if isinstance(parsed, dict) and isinstance(parsed.get("proposals"), list):
        raw_items = parsed["proposals"]
    elif isinstance(parsed, list):
        raw_items = parsed
    else:
        _bump("bad_json")
        return [], 1

    allowed_set = set(allowed_actions)
    canonical_patterns = set(CANONICAL_PUBLIC_PATTERNS)
    valid: list[dict[str, Any]] = []
    seen_exact: set[tuple[str, str, int | str, str]] = set()
    seen_pattern_action: dict[str, str] = {}
    malformed = 0

    for idx, item in enumerate(raw_items):
        if isinstance(item, dict) and raw_proposals_with_prob_out is not None:
            raw_p = item.get("predicted_pass_prob")
            if (
                not isinstance(raw_p, bool)
                and isinstance(raw_p, (int, float))
                and math.isfinite(float(raw_p))
                and 0.0 <= float(raw_p) <= 1.0
            ):
                raw_proposals_with_prob_out.append((idx, round(float(raw_p), 6)))

        if max_proposals is not None and idx >= max_proposals:
            malformed += 1
            _bump("too_many_proposals")
            continue

        if not isinstance(item, dict):
            malformed += 1
            _bump("bad_item_type")
            continue

        pat = _normalize_nonempty_str(item.get("failure_pattern"))
        if not pat or pat not in canonical_patterns:
            malformed += 1
            _bump("bad_pattern")
            continue

        act = _normalize_nonempty_str(item.get("verified_action"))
        if act not in allowed_set:
            malformed += 1
            _bump("bad_action")
            continue

        prior_act = seen_pattern_action.get(pat)
        if prior_act is not None and prior_act != act:
            malformed += 1
            _bump("duplicate_pattern_proposal")
            continue

        ev_ref: str | None = None
        ev_seq: int | None = None
        if opaque_ref_mode:
            raw_ev = item.get("evidence_ref")
            if raw_ev is None and isinstance(item.get("evidence_seq"), str):
                raw_ev = item.get("evidence_seq")
            ev_ref = _normalize_evidence_ref(raw_ev)
            if ev_ref is None:
                malformed += 1
                _bump("bad_evidence_ref")
                continue
        else:
            ev_seq = _normalize_evidence_seq(item.get("evidence_seq"))
            if ev_seq is None:
                malformed += 1
                _bump("bad_evidence_seq")
                continue

        applies_raw = item.get("applies_if")
        if applies_raw is None:
            applies_raw = []
        excluded_raw = item.get("excluded_if", [])
        if excluded_raw is None:
            excluded_raw = []
        pred = _normalize_nonempty_str(item.get("predicted_effect"))
        src_alias = _normalize_nonempty_str(item.get("source_alias"))

        if (
            not isinstance(applies_raw, list)
            or not isinstance(excluded_raw, list)
            or not pred
            or not src_alias
        ):
            malformed += 1
            _bump("empty_required_field")
            continue

        filled_by_harness: list[str] = []
        applies_clean = [str(x).strip() for x in applies_raw if x is not None and str(x).strip()]
        if not applies_clean:
            applies_clean = [pat]
            filled_by_harness.append("applies_if")

        excluded_clean = [str(x).strip() for x in excluded_raw if x is not None and str(x).strip()]

        fals = _normalize_nonempty_str(item.get("falsifier"))
        if not fals:
            fals = f"outcome_failed_when_{act}_applied_to_{pat}"
            filled_by_harness.append("falsifier")

        entry: dict[str, Any] = {
            "failure_pattern": pat,
            "applies_if": applies_clean,
            "excluded_if": excluded_clean,
            "verified_action": act,
            "source_alias": src_alias,
            "predicted_effect": pred,
            "falsifier": fals,
        }
        if opaque_ref_mode:
            assert ev_ref is not None
            entry["evidence_ref"] = ev_ref
        else:
            assert ev_seq is not None
            entry["evidence_seq"] = ev_seq

        if require_calibration_fields:
            hyp = _normalize_nonempty_str(item.get("hypothesis"))
            exp_eff = _normalize_nonempty_str(item.get("expected_effect"))
            abort_if = _normalize_nonempty_str(item.get("abort_if"))
            if not abort_if:
                abort_if = f"gen2_outcome_failed_on_{pat}"
                filled_by_harness.append("abort_if")
            p_raw = item.get("predicted_pass_prob")
            p_dig = _normalize_nonempty_str(item.get("precedent_digest"))
            if not hyp or not exp_eff:
                malformed += 1
                _bump("empty_required_field")
                continue
            if (
                isinstance(p_raw, bool)
                or not isinstance(p_raw, (int, float))
                or not math.isfinite(float(p_raw))
                or not (0.0 <= float(p_raw) <= 1.0)
            ):
                malformed += 1
                _bump("bad_predicted_pass_prob")
                continue
            if not p_dig or (expected_precedent_digest and p_dig != expected_precedent_digest):
                malformed += 1
                _bump("bad_precedent_digest")
                continue
            entry.update(
                {
                    "hypothesis": hyp,
                    "expected_effect": exp_eff,
                    "abort_if": abort_if,
                    "predicted_pass_prob": round(float(p_raw), 6),
                    "precedent_digest": p_dig,
                }
            )
        elif "predicted_pass_prob" in item and not isinstance(
            item.get("predicted_pass_prob"), bool
        ):
            p_opt = item.get("predicted_pass_prob")
            if (
                isinstance(p_opt, (int, float))
                and math.isfinite(float(p_opt))
                and 0.0 <= float(p_opt) <= 1.0
            ):
                entry["predicted_pass_prob"] = round(float(p_opt), 6)

        entry["filled_by_harness"] = filled_by_harness
        ev_key: int | str = ev_ref if opaque_ref_mode else ev_seq  # type: ignore[assignment]
        exact_key = (pat, act, ev_key, src_alias)
        if exact_key in seen_exact:
            continue
        seen_exact.add(exact_key)
        seen_pattern_action.setdefault(pat, act)
        valid.append(entry)
        if valid_raw_indices_out is not None:
            valid_raw_indices_out.append(idx)

    return valid, malformed


class MockLLMM5ProposerBackend:
    """Offline zero-GPU proposer reading strictly the blinded Gen-1 prompt text.

    Reports realistic non-zero ``input_tokens``, ``output_tokens``, and
    ``latency_ms`` so ``C > 0`` break-even amortization is genuinely exercised.
    Supports ``RW-IDEA-001`` precedent gating and calibrated pass probability output.
    """

    def __init__(
        self,
        *,
        model_id: str = "mock-llm-m5-proposer-v05",
        inject_malformed: bool = False,
        inject_hallucinated_action: bool = False,
        ignore_precedents: bool = False,
        predicted_pass_prob: float = 0.85,
        override_precedent_digest: str | None = None,
    ) -> None:
        self.model_id = model_id
        self._inject_malformed = inject_malformed
        self._inject_hallucinated_action = inject_hallucinated_action
        self._ignore_precedents = ignore_precedents
        self._predicted_pass_prob = float(predicted_pass_prob)
        self._override_precedent_digest = override_precedent_digest

    def propose(self, *, prompt: str, seed: int) -> LLMProposalCallResult:
        del seed
        in_toks = max(1, len(prompt) // 4)
        if self._inject_malformed:
            raw = "<think>unclosed reasoning truncation without json"
            return LLMProposalCallResult(
                raw_text=raw,
                model_id=self.model_id,
                input_tokens=in_toks,
                output_tokens=max(1, len(raw) // 4),
                latency_ms=12.0,
            )

        precedent_digest = "GENESIS_NO_PRECEDENTS"
        blocked_pairs: set[tuple[str, str]] = set()
        if "[REJECTED_PRECEDENTS]" in prompt:
            pblock = prompt.split("[REJECTED_PRECEDENTS]", 1)[1].split(
                "[GEN_1_PUBLIC_LEDGER]", 1
            )[0]
            for pline in pblock.splitlines():
                if pline.startswith("precedent_digest="):
                    precedent_digest = pline.split("=", 1)[1].strip()
                elif pline.startswith("- status="):
                    pm = re.search(r"pattern=(\S+)", pline)
                    am = re.search(r"action=(\S+)", pline)
                    if pm and am:
                        blocked_pairs.add((pm.group(1), am.group(1)))

        emit_calibration = '"predicted_pass_prob"' in prompt
        out_digest = (
            self._override_precedent_digest
            if self._override_precedent_digest is not None
            else precedent_digest
        )

        proposals: list[dict[str, Any]] = []
        seen_pat_act: set[tuple[str, str]] = set()
        opaque_mode = False
        if "[GEN_1_PUBLIC_LEDGER]" in prompt:
            block = prompt.split("[GEN_1_PUBLIC_LEDGER]", 1)[1]
            for line in block.splitlines():
                if (
                    not (line.startswith("- seq=") or line.startswith("- ev_ref="))
                    or "outcome=SUCCEEDED" not in line
                ):
                    continue
                if " | " not in line:
                    continue
                meta, rtxt = line.split(" | ", 1)
                ev_ref_m = re.search(r"ev_ref=(\S+)", meta)
                seq_m = re.search(r"seq=(\d+)", meta)
                alias_m = re.search(r"alias=(\S+)", meta)
                act_m = re.search(r"action=(\S+)", meta)
                if not ((ev_ref_m or seq_m) and alias_m and act_m):
                    continue
                alias = alias_m.group(1)
                act = act_m.group(1)
                cues = _extract_direction_signature(rtxt)
                if not cues:
                    continue
                pat = cues[0]
                if (pat, act) in seen_pat_act:
                    continue
                if (not self._ignore_precedents) and (pat, act) in blocked_pairs:
                    continue
                seen_pat_act.add((pat, act))
                prop: dict[str, Any] = {
                    "failure_pattern": pat,
                    "applies_if": [pat],
                    "excluded_if": list(_OPPOSITE_CUES.get(pat, ())),
                    "verified_action": act,
                    "source_alias": alias,
                    "predicted_effect": f"stabilize_incident_via_{act}",
                    "falsifier": f"outcome_failed_when_{act}_applied_to_{pat}",
                }
                if ev_ref_m:
                    opaque_mode = True
                    prop["evidence_ref"] = ev_ref_m.group(1)
                else:
                    assert seq_m is not None
                    prop["evidence_seq"] = int(seq_m.group(1))
                if emit_calibration:
                    prop.update(
                        {
                            "hypothesis": f"{pat} resolves reliably via {act}",
                            "expected_effect": f"gen2_independent_support_for_{act}",
                            "abort_if": f"gen2_outcome_failed_on_{pat}",
                            "predicted_pass_prob": self._predicted_pass_prob,
                            "precedent_digest": out_digest,
                        }
                    )
                proposals.append(prop)

        if self._inject_hallucinated_action:
            bad_prop: dict[str, Any] = {
                "failure_pattern": "ttl_expiry=>origin_miss_burst",
                "applies_if": ["ttl_expiry=>origin_miss_burst"],
                "excluded_if": [],
                "verified_action": "reboot_datacenter_hallucinated",
                "source_alias": "src-fake",
                "predicted_effect": "none",
                "falsifier": "none",
            }
            if opaque_mode or '"evidence_ref"' in prompt:
                bad_prop["evidence_ref"] = "ev-99999999"
            else:
                bad_prop["evidence_seq"] = 999
            if emit_calibration:
                bad_prop.update(
                    {
                        "hypothesis": "hallucinated",
                        "expected_effect": "none",
                        "abort_if": "none",
                        "predicted_pass_prob": 0.99,
                        "precedent_digest": out_digest,
                    }
                )
            proposals.append(bad_prop)

        raw = json.dumps(proposals, sort_keys=True)
        out_toks = max(1, len(raw) // 4)
        return LLMProposalCallResult(
            raw_text=raw,
            model_id=self.model_id,
            input_tokens=in_toks,
            output_tokens=out_toks,
            latency_ms=round(8.0 + 0.05 * out_toks, 3),
        )


class DeterministicCeilingM5ProposerBackend:
    """Deterministic zero-token Arm-C ceiling proposer reading strictly the public Gen-1 ledger."""

    def __init__(
        self,
        *,
        model_id: str = "deterministic-ceiling-m5-v05",
        normalize_excluded_if: bool = True,
    ) -> None:
        self.model_id = model_id
        self.normalize_excluded_if = normalize_excluded_if

    def propose(self, *, prompt: str, seed: int) -> LLMProposalCallResult:
        del seed
        precedent_digest = "GENESIS_NO_PRECEDENTS"
        blocked_pairs: set[tuple[str, str]] = set()
        if "[REJECTED_PRECEDENTS]" in prompt:
            pblock = prompt.split("[REJECTED_PRECEDENTS]", 1)[1].split(
                "[GEN_1_PUBLIC_LEDGER]", 1
            )[0]
            for pline in pblock.splitlines():
                if pline.startswith("precedent_digest="):
                    precedent_digest = pline.split("=", 1)[1].strip()
                elif pline.startswith("- status="):
                    pm = re.search(r"pattern=(\S+)", pline)
                    am = re.search(r"action=(\S+)", pline)
                    if pm and am:
                        blocked_pairs.add((pm.group(1), am.group(1)))

        emit_calibration = '"predicted_pass_prob"' in prompt
        canonical_set = set(CANONICAL_PUBLIC_PATTERNS)
        displayed_order: list[str] = []
        for line in prompt.splitlines():
            m_pat = re.match(r'^-\s+"([^"]+)"\s*$', line.strip())
            if m_pat:
                cand_pat = m_pat.group(1)
                if cand_pat in canonical_set and cand_pat not in displayed_order:
                    displayed_order.append(cand_pat)
        pattern_order = displayed_order if displayed_order else list(CANONICAL_PUBLIC_PATTERNS)
        pattern_rank = {p: idx for idx, p in enumerate(pattern_order)}

        proposals: list[dict[str, Any]] = []
        seen_patterns: set[str] = set()
        if "[GEN_1_PUBLIC_LEDGER]" in prompt:
            block = prompt.split("[GEN_1_PUBLIC_LEDGER]", 1)[1]
            for line in block.splitlines():
                if (
                    not (line.startswith("- seq=") or line.startswith("- ev_ref="))
                    or "outcome=SUCCEEDED" not in line
                ):
                    continue
                if " | " not in line:
                    continue
                meta, rtxt = line.split(" | ", 1)
                ev_ref_m = re.search(r"ev_ref=(\S+)", meta)
                seq_m = re.search(r"seq=(\d+)", meta)
                alias_m = re.search(r"alias=(\S+)", meta)
                act_m = re.search(r"action=(\S+)", meta)
                if not ((ev_ref_m or seq_m) and alias_m and act_m):
                    continue
                cues = _extract_direction_signature(rtxt)
                if not cues:
                    continue
                pat = cues[0]
                act = act_m.group(1)
                if pat in seen_patterns or (pat, act) in blocked_pairs:
                    continue
                seen_patterns.add(pat)
                prop: dict[str, Any] = {
                    "failure_pattern": pat,
                    "applies_if": [pat],
                    "excluded_if": (
                        [] if self.normalize_excluded_if else list(_OPPOSITE_CUES.get(pat, ()))
                    ),
                    "verified_action": act,
                    "source_alias": alias_m.group(1),
                    "predicted_effect": f"stabilize_incident_via_{act}",
                    "falsifier": f"outcome_failed_when_{act}_applied_to_{pat}",
                }
                if ev_ref_m:
                    prop["evidence_ref"] = ev_ref_m.group(1)
                else:
                    assert seq_m is not None
                    prop["evidence_seq"] = int(seq_m.group(1))
                if emit_calibration:
                    prop.update(
                        {
                            "hypothesis": f"{pat} resolves deterministically via {act}",
                            "expected_effect": f"gen2_independent_support_for_{act}",
                            "abort_if": f"gen2_outcome_failed_on_{pat}",
                            "predicted_pass_prob": 0.95,
                            "precedent_digest": precedent_digest,
                        }
                    )
                proposals.append(prop)

        proposals.sort(
            key=lambda item: pattern_rank.get(str(item["failure_pattern"]), len(pattern_rank))
        )
        raw = json.dumps(proposals, sort_keys=True)
        return LLMProposalCallResult(
            raw_text=raw,
            model_id=self.model_id,
            input_tokens=0,
            output_tokens=0,
            latency_ms=0.0,
            finish_reason="deterministic_ceiling",
            disable_thinking=True,
            max_tokens=0,
        )


class OpenAICompatM5ProposerBackend:
    """Zero-dependency OpenAI-compatible client for future live GI-v0.5 M5 induction."""

    def __init__(
        self,
        *,
        endpoint: str,
        model_id: str,
        timeout_sec: float = 240.0,
        max_tokens: int = 4096,
        disable_thinking: bool = True,
    ) -> None:
        if not endpoint:
            raise ValueError("endpoint must be provided explicitly for live induction runs")
        self.endpoint = endpoint
        self.model_id = model_id
        self.timeout_sec = timeout_sec
        self.max_tokens = max_tokens
        self.disable_thinking = disable_thinking

    def build_request_payload(self, *, prompt: str, seed: int) -> dict[str, Any]:
        """Build the exact OpenAI-compatible request payload with explicit thinking toggle."""

        payload: dict[str, Any] = {
            "model": self.model_id,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.0,
            "seed": seed,
            "max_tokens": self.max_tokens,
            "chat_template_kwargs": {"enable_thinking": not self.disable_thinking},
        }
        if self.disable_thinking:
            payload["reasoning_effort"] = "none"
        return payload

    def propose(self, *, prompt: str, seed: int) -> LLMProposalCallResult:
        payload = self.build_request_payload(prompt=prompt, seed=seed)
        payload_bytes = json.dumps(payload, sort_keys=True).encode("utf-8")
        effective_payload_digest = hashlib.sha256(payload_bytes).hexdigest()
        req = urllib.request.Request(
            self.endpoint,
            data=payload_bytes,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        t0 = time.perf_counter()
        with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        choice = body["choices"][0]
        msg = choice["message"]
        finish_reason = choice.get("finish_reason")
        content = str(msg.get("content") or "")
        reasoning = str(msg.get("reasoning_content") or msg.get("reasoning") or "")
        raw_text = content if content.strip() else assemble_openai_compat_raw_text(msg)
        usage = body.get("usage", {})
        return LLMProposalCallResult(
            raw_text=raw_text,
            model_id=self.model_id,
            input_tokens=int(usage.get("prompt_tokens", 0)),
            output_tokens=int(usage.get("completion_tokens", 0)),
            latency_ms=latency_ms,
            finish_reason=str(finish_reason) if finish_reason is not None else None,
            reasoning_text=reasoning if reasoning.strip() else None,
            effective_payload_digest=effective_payload_digest,
            disable_thinking=self.disable_thinking,
            max_tokens=self.max_tokens,
        )


# ---------------------------------------------------------------------------
# 2. LLM Induction + Independent Gen-2 Validator (proposer_id != validator_id)
# ---------------------------------------------------------------------------


def induce_and_validate_m5_with_llm(
    source_ledger: Sequence[PublicEvidenceRecord],
    *,
    proposer_backend: M5ProposerBackend,
    seed: int = 20270401,
    min_independent_support: int = 2,
    proposer_id: str = "gi-v05-llm-proposer-g1",
    validator_id: str = "gi-v05-independent-validator-g2",
    audit_private_tokens: set[str] | None = None,
    allowed_actions: Sequence[str] = GI_V04_ACTIONS,
    action_to_canonical: Mapping[str, str] | None = None,
    precedents: Sequence[Mapping[str, Any]] = (),
    require_calibration_fields: bool = False,
    historical_baseline_rate: float = 0.5,
    world_scope_id: str | None = None,
    blind_order_and_refs: bool = False,
) -> tuple[AbstractPrincipleBook, dict[str, Any]]:
    """Induce candidate M5 principles from Gen-1 via LLM and validate on Gen-2.

    Enforces:
    - ``validator_id != proposer_id`` before any LLM call.
    - Fail-closed pre-call privacy audit on the Gen-1 proposer prompt.
    - Strict Gen-1 / Gen-2 separation: proposer sees ONLY ``generation == 1``;
      validator tests candidates strictly on ``generation == 2`` records.
    - Optional order & opaque evidence-ref blinding (``blind_order_and_refs``).
    - Strict ``g1_pattern_mismatch`` verification against the referenced Gen-1 record.
    - Real non-zero setup cost ``C`` accounting (tokens, calls, latency, malformed).
    - Optional ``RW-IDEA-001`` precedent gating & Brier calibration tracking.
    - Supports both semantic ``GI_V04_ACTIONS`` and neutral opaque action catalogs.
    """

    if not proposer_id.strip() or not validator_id.strip():
        raise ValueError("proposer_id and validator_id must be non-empty")
    if proposer_id.strip() == validator_id.strip():
        raise ValueError(
            f"anti-self-ratification violation: proposer_id == validator_id ({proposer_id!r})"
        )

    g1_records = [r for r in source_ledger if r.generation == 1]
    g2_records = [r for r in source_ledger if r.generation == 2]
    scope_tag = world_scope_id or f"seed-{seed}"
    # Scope precedents strictly to matching world_scope_id when provided so
    # rejections from one world/seed/polarity never poison independent worlds.
    if world_scope_id is not None:
        applicable_precedents = [
            p
            for p in precedents
            if str(p.get("world_id", p.get("seed_or_run_id", ""))).strip()
            in (world_scope_id, "*")
        ]
    else:
        applicable_precedents = list(precedents)
    expected_prec_digest = compute_precedent_digest(applicable_precedents)
    precedent_blocked: set[tuple[str, str]] = {
        (str(p.get("failure_pattern", "")).strip(), str(p.get("verified_action", "")).strip())
        for p in applicable_precedents
    }

    blinding_meta: dict[str, Any] = {}
    prompt = build_g1_proposer_prompt(
        g1_records,
        allowed_actions=allowed_actions,
        precedents=applicable_precedents,
        require_calibration_fields=require_calibration_fields,
        blind_order_and_refs=blind_order_and_refs,
        seed=seed,
        scope_tag=scope_tag,
        blinding_meta_out=blinding_meta,
    )
    forbidden = set(_FORBIDDEN_PRIVATE_TOKENS)
    if audit_private_tokens:
        forbidden.update(audit_private_tokens)
    low_p = prompt.lower()
    violations = [tok for tok in sorted(forbidden) if tok.lower() in low_p]
    if violations:
        raise RuntimeError(f"Pre-call privacy audit failed in GI-v0.5 proposer: {violations}")
    prompt_digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()

    call_res = proposer_backend.propose(prompt=prompt, seed=seed)
    malformed_reasons: dict[str, int] = {}
    raw_proposals_with_prob: list[tuple[int, float]] = []
    valid_raw_indices: list[int] = []
    parsed_proposals, malformed_count = parse_llm_m5_proposals(
        call_res.raw_text,
        allowed_actions=allowed_actions,
        require_calibration_fields=require_calibration_fields,
        expected_precedent_digest=(expected_prec_digest if require_calibration_fields else None),
        opaque_ref_mode=blind_order_and_refs,
        malformed_reasons_out=malformed_reasons,
        raw_proposals_with_prob_out=raw_proposals_with_prob,
        valid_raw_indices_out=valid_raw_indices,
    )

    opaque_ref_to_seq: dict[str, int] = dict(blinding_meta.get("opaque_ref_to_seq", {}))

    # Index Gen-1 records by seq so proposer cannot fabricate nonexistent evidence_refs
    g1_by_seq = {r.seq: r for r in g1_records}
    book = AbstractPrincipleBook(min_independent_support=min_independent_support)
    proposed_ids: list[str] = []
    pid_to_public_action: dict[str, str] = {}
    pid_to_predicted_prob: dict[str, float] = {}
    pid_to_filled_by_harness: dict[str, list[str]] = {}
    pid_to_raw_idx: dict[str, int] = {}
    duplicate_rejected_blocked = 0
    accepted_pairs: set[tuple[str, str]] = set()

    for cand_idx, cand in enumerate(parsed_proposals):
        pat = str(cand["failure_pattern"])
        act = str(cand["verified_action"])
        if (pat, act) in precedent_blocked:
            duplicate_rejected_blocked += 1
            continue
        if blind_order_and_refs:
            ev_ref = str(cand.get("evidence_ref", ""))
            if ev_ref not in opaque_ref_to_seq:
                malformed_count += 1
                malformed_reasons["bad_evidence_ref"] = (
                    malformed_reasons.get("bad_evidence_ref", 0) + 1
                )
                continue
            ev_seq = int(opaque_ref_to_seq[ev_ref])
        else:
            ev_seq = int(cand["evidence_seq"])
        src_rec = g1_by_seq.get(ev_seq)
        if (
            src_rec is None
            or not src_rec.succeeded
            or src_rec.service_alias != cand["source_alias"]
            or src_rec.chosen_action != act
        ):
            malformed_count += 1
            malformed_reasons["g1_grounding_mismatch"] = (
                malformed_reasons.get("g1_grounding_mismatch", 0) + 1
            )
            continue
        src_cues = _extract_direction_signature(src_rec.report_text)
        if pat not in src_cues:
            malformed_count += 1
            malformed_reasons["g1_pattern_mismatch"] = (
                malformed_reasons.get("g1_pattern_mismatch", 0) + 1
            )
            continue
        if (pat, act) in accepted_pairs:
            continue
        accepted_pairs.add((pat, act))
        canon_act = action_to_canonical.get(act, act) if action_to_canonical else act
        act_cls = ACTION_TO_CLASS.get(canon_act, f"neutral_action:{act}")
        pid = f"p-v05-{len(proposed_ids):04d}"
        book.propose(
            principle_id=pid,
            scope="cross_service_abstract_v05_llm",
            failure_pattern=pat,
            applies_if=tuple(cand["applies_if"]),
            excluded_if=tuple(cand["excluded_if"]),
            action_class=act_cls,
            predicted_effect=str(cand["predicted_effect"]),
            falsifier=str(cand["falsifier"]),
            proposer_id=proposer_id,
            evidence_ref=f"public_ledger:seq={src_rec.seq}",
            service_alias=src_rec.service_alias,
            generation=1,
        )
        proposed_ids.append(pid)
        pid_to_public_action[pid] = act
        pid_to_filled_by_harness[pid] = list(cand.get("filled_by_harness", ()))
        if cand_idx < len(valid_raw_indices):
            pid_to_raw_idx[pid] = valid_raw_indices[cand_idx]
        if "predicted_pass_prob" in cand:
            pid_to_predicted_prob[pid] = float(cand["predicted_pass_prob"])

    # Collect public anonymized symptoms & failed actions strictly per pattern across G1-G2
    pattern_symptoms: dict[str, list[str]] = defaultdict(list)
    pattern_failed_actions: dict[str, set[str]] = defaultdict(set)
    for rec in source_ledger:
        cues = _extract_direction_signature(rec.report_text)
        if not cues:
            continue
        pat = cues[0]
        anon = anonymize_source_symptom(rec.report_text)
        if anon and anon not in pattern_symptoms[pat]:
            pattern_symptoms[pat].append(anon)
        if not rec.succeeded:
            pattern_failed_actions[pat].add(rec.chosen_action)

    # Independent Gen-2 Validation (validator_id != proposer_id)
    calibration_pairs: list[tuple[float, bool]] = []
    proposal_outcomes: list[dict[str, Any]] = []
    abstained_precedents_emitted: list[dict[str, str]] = []
    for pid in proposed_ids:
        p = next(x for x in book.principles if x.principle_id == pid)
        target_act = pid_to_public_action.get(pid) or ACTION_CLASS_MAP[p.action_class][0]

        # Also check any contradicting Gen-1 failure for the same pattern & action
        for g1r in g1_records:
            cues = _extract_direction_signature(g1r.report_text)
            if cues and cues[0] == p.failure_pattern and g1r.chosen_action == target_act:
                if not g1r.succeeded:
                    book.validate(
                        pid,
                        validator_id=validator_id,
                        evidence_ref=f"public_ledger:seq={g1r.seq}",
                        service_alias=g1r.service_alias,
                        succeeded=False,
                        generation=1,
                    )

        # Validate on independent Gen-2 records matching this principle's pattern & action
        for g2r in g2_records:
            cues = _extract_direction_signature(g2r.report_text)
            if cues and cues[0] == p.failure_pattern and g2r.chosen_action == target_act:
                book.validate(
                    pid,
                    validator_id=validator_id,
                    evidence_ref=f"public_ledger:seq={g2r.seq}",
                    service_alias=g2r.service_alias,
                    succeeded=g2r.succeeded,
                    generation=2,
                )

        book.finalize_insufficient_evidence(pid)
        p.observed_symptoms = tuple(pattern_symptoms.get(p.failure_pattern, ())[:2])
        p.falsified_actions = tuple(sorted(pattern_failed_actions.get(p.failure_pattern, set())))
        activated = p.status == "active"
        pred_prob = pid_to_predicted_prob.get(pid)
        proposal_outcomes.append(
            {
                "principle_id": pid,
                "failure_pattern": p.failure_pattern,
                "verified_action": target_act,
                "status": p.status,
                "activated": activated,
                "predicted_pass_prob": pred_prob,
                "filled_by_harness": pid_to_filled_by_harness.get(pid, []),
            }
        )
        if pred_prob is not None:
            calibration_pairs.append((pred_prob, activated))
        if p.status == "abstained":
            abstained_precedents_emitted.append(
                PrecedentLedgerEntry(
                    failure_pattern=p.failure_pattern,
                    verified_action=target_act,
                    status="abstained",
                    reason="insufficient_or_contradicted_gen2_evidence",
                    seed_or_run_id=scope_tag,
                ).to_dict()
            )

    active_n = sum(1 for p in book.principles if p.status == "active")
    abstained_n = sum(1 for p in book.principles if p.status == "abstained")
    required_roles_total = len(CANONICAL_PUBLIC_PATTERNS)
    role_activation_rate = (
        round(active_n / required_roles_total, 6) if required_roles_total else 0.0
    )
    total_tokens = int(call_res.input_tokens) + int(call_res.output_tokens)
    calibration_summary = compute_brier_calibration_summary(
        calibration_pairs,
        historical_baseline_rate=historical_baseline_rate,
    )
    active_raw_indices = {
        pid_to_raw_idx[p.principle_id]
        for p in book.principles
        if p.status == "active" and p.principle_id in pid_to_raw_idx
    }
    raw_outcomes = [
        (prob, raw_idx in active_raw_indices) for raw_idx, prob in raw_proposals_with_prob
    ]
    raw_cal = compute_brier_calibration_summary(
        raw_outcomes,
        historical_baseline_rate=historical_baseline_rate,
    )
    raw_to_activation_calibration = {
        "n_raw_proposals": raw_cal["n_evaluated"],
        "brier_score": raw_cal["brier_score"],
        "baseline_brier": raw_cal["baseline_brier"],
        "brier_skill_score": raw_cal["brier_skill_score"],
        "mean_predicted_prob": raw_cal["mean_predicted_prob"],
        "empirical_activation_rate": raw_cal["empirical_pass_rate"],
        "beats_historical_baseline": raw_cal["beats_historical_baseline"],
    }
    cost_report = {
        "world_scope_id": scope_tag,
        "induction_status": "OK" if active_n > 0 else "INDUCTION_FAILED",
        "proposer_model_id": call_res.model_id,
        "proposer_id": proposer_id,
        "validator_id": validator_id,
        "prompt_digest": prompt_digest,
        "effective_payload_digest": call_res.effective_payload_digest,
        "disable_thinking": call_res.disable_thinking,
        "max_tokens": call_res.max_tokens,
        "finish_reason": call_res.finish_reason,
        "reasoning_text": call_res.reasoning_text,
        "proposer_raw_text": call_res.raw_text,
        "blind_order_and_refs": bool(blind_order_and_refs),
        "displayed_pattern_order": list(
            blinding_meta.get("displayed_pattern_order", CANONICAL_PUBLIC_PATTERNS)
        ),
        "opaque_ref_to_seq": opaque_ref_to_seq,
        "setup_calls": 1,
        "setup_input_tokens": int(call_res.input_tokens),
        "setup_output_tokens": int(call_res.output_tokens),
        "setup_total_tokens": total_tokens,
        "setup_latency_ms": round(float(call_res.latency_ms), 3),
        "setup_malformed_proposals": malformed_count,
        "setup_malformed_reasons": dict(sorted(malformed_reasons.items())),
        "duplicate_rejected_proposals_blocked": duplicate_rejected_blocked,
        "precedent_digest_expected": expected_prec_digest,
        "require_calibration_fields": require_calibration_fields,
        "proposal_outcomes": proposal_outcomes,
        "calibration_summary": calibration_summary,
        "raw_to_activation_calibration": raw_to_activation_calibration,
        "abstained_precedents_emitted": abstained_precedents_emitted,
        "proposed_count": len(proposed_ids),
        "active_count": active_n,
        "abstained_count": abstained_n,
        "required_roles_total": required_roles_total,
        "role_activation_rate": role_activation_rate,
        "principle_public_actions": pid_to_public_action,
    }
    return book, cost_report


# ---------------------------------------------------------------------------
# 3. Strict GI-v0.5 Action Parser & Bounded Reasoning Budget (RB > 0) Wrapper
# ---------------------------------------------------------------------------

_V05_THINK_CLOSED_RE = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
_V05_NEGATION_TOKENS: tuple[str, ...] = (
    "do not",
    "don't",
    "never",
    "avoid",
    "not ",
    "without ",
    "reject ",
    "skip ",
    "exclude ",
    "instead of ",
    "no ",
    "forbidden",
    "disabled",
    "prohibited",
    "blocked",
    "disallow",
    "cannot",
    "can't",
    "must not",
    "should not",
    "shouldn't",
)


def has_unclosed_thinking_tag(raw_text: str) -> bool:
    """Return True when ``raw_text`` contains an unclosed ``<think>`` tag."""

    without_closed = _V05_THINK_CLOSED_RE.sub("", raw_text)
    return "<think>" in without_closed.lower()


def assemble_openai_compat_raw_text(msg: Mapping[str, Any]) -> str:
    """Reconstruct ``raw_text`` preserving ``reasoning_content`` / ``reasoning`` fields.

    OpenAI-compatible local servers (e.g. LM Studio with Qwen3) often separate
    chain-of-thought into ``message.reasoning_content`` and leave ``content``
    empty when ``max_tokens`` is exhausted mid-thought. Preserving reasoning
    inside ``<think>...</think>`` (or unclosed ``<think>...`` on truncation)
    keeps full custody telemetry and ensures ``parse_v05_action`` flags
    truncated thinking strictly as ``malformed=True``.
    """

    content = str(msg.get("content") or "")
    reasoning = str(msg.get("reasoning_content") or msg.get("reasoning") or "")
    if reasoning.strip():
        if content.strip():
            return f"<think>{reasoning}</think>\n{content}"
        return f"<think>{reasoning}"
    return content


def parse_v05_action(
    raw_text: str,
    allowed_actions: Sequence[str] = GI_V04_ACTIONS,
) -> tuple[str | None, bool]:
    """Strict GI-v0.5 action parser with boundary matching and unclosed-think rejection.

    - Any unclosed ``<think>`` tag anywhere in ``raw_text`` is flagged ``malformed=True``
      even if an action token preceded it (e.g. ``scale_pool<think>unfinished``).
    - Uses identifier boundaries so compound tokens like ``scale_pool_disabled`` are
      rejected instead of substring-matched.
    - Rejects explicit negations and prohibitions (e.g. ``scale_pool is forbidden``).
    """

    without_closed = _V05_THINK_CLOSED_RE.sub("", raw_text)
    if "<think>" in without_closed.lower():
        return None, True
    cleaned = without_closed.strip().lower()
    if not cleaned:
        return None, True
    for act in allowed_actions:
        if cleaned == act:
            return act, False
    if any(neg in cleaned for neg in _V05_NEGATION_TOKENS):
        return None, True
    hits = [
        act
        for act in allowed_actions
        if re.search(rf"(?<![a-z0-9_]){re.escape(act)}(?![a-z0-9_])", cleaned)
    ]
    if len(hits) == 1:
        return hits[0], False
    return None, True


class BoundedReasoningTransferBackend:
    """Executor wrapper supporting explicit reasoning budgets (RB = 0 vs RB > 0).

    - Actually propagates ``build_budget_request_options()`` (``max_tokens``,
      ``reasoning_effort``, ``chat_template_kwargs``) to ``OpenAICompatTransferBackend``
      and to any custom backend accepting ``complete_with_budget_options`` or a
      ``request_options`` parameter.
    - Reconstructs ``reasoning_content`` / ``reasoning`` fields from OpenAI-compat
      responses into ``<think>`` tags so thinking traces and mid-thought truncations
      are preserved verbatim in custody receipts.
    - Parses responses via strict ``parse_v05_action`` (rejecting unclosed ``<think>``
      blocks, prohibitions, and partial identifier matches).
    - Tracks ``reasoning_budget_tokens`` and ``last_request_options`` cleanly.
    """

    def __init__(
        self,
        *,
        base_backend: GIV04LLMBackend,
        reasoning_budget_tokens: int = 0,
        reasoning_headroom_tokens: int = 32,
        simulate_reasoning_tokens: bool = False,
    ) -> None:
        if reasoning_budget_tokens < 0:
            raise ValueError("reasoning_budget_tokens must be >= 0")
        if reasoning_headroom_tokens < 0:
            raise ValueError("reasoning_headroom_tokens must be >= 0")
        self._base = base_backend
        self.reasoning_budget_tokens = reasoning_budget_tokens
        self.reasoning_headroom_tokens = reasoning_headroom_tokens
        self._simulate_reasoning_tokens = simulate_reasoning_tokens
        self.model_id = f"{base_backend.model_id}:rb{reasoning_budget_tokens}"
        self.last_request_options: dict[str, Any] = self.build_budget_request_options()

    def build_budget_request_options(self) -> dict[str, Any]:
        """Return OpenAI-compatible payload knobs for this reasoning budget."""

        if self.reasoning_budget_tokens == 0:
            return {
                "max_tokens": 64,
                "reasoning_effort": "none",
                "chat_template_kwargs": {"enable_thinking": False},
            }
        return {
            "max_tokens": self.reasoning_budget_tokens + self.reasoning_headroom_tokens,
            "chat_template_kwargs": {"enable_thinking": True},
        }

    def build_effective_request_payload(self, *, prompt: str, seed: int) -> dict[str, Any]:
        """Build the exact OpenAI-compatible JSON payload that will be dispatched."""

        opts = self.build_budget_request_options()
        if isinstance(self._base, OpenAICompatTransferBackend):
            payload = dict(self._base.build_request_payload(prompt=prompt, seed=seed))
        else:
            payload = {
                "model": self._base.model_id,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.0,
                "seed": seed,
            }
        if self.reasoning_budget_tokens > 0 and isinstance(payload.get("messages"), list):
            msgs = [dict(m) for m in payload["messages"]]
            if msgs and isinstance(msgs[-1].get("content"), str):
                msgs[-1]["content"] = (
                    f"{msgs[-1]['content']}\n\n"
                    f"[Keep internal thinking concise (<= {self.reasoning_budget_tokens} tokens) "
                    "and end with a single allowed action name.]"
                )
            payload["messages"] = msgs
        payload.pop("reasoning_effort", None)
        payload.update(opts)
        return payload

    def complete(
        self,
        *,
        prompt: str,
        allowed_actions: Sequence[str],
        seed: int,
    ) -> LLMCallResult:
        opts = self.build_budget_request_options()
        self.last_request_options = dict(opts)

        if isinstance(self._base, OpenAICompatTransferBackend):
            payload = self.build_effective_request_payload(prompt=prompt, seed=seed)
            req = urllib.request.Request(
                self._base.endpoint,
                data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            t0 = time.perf_counter()
            with urllib.request.urlopen(req, timeout=self._base.timeout_sec) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            msg = body["choices"][0]["message"]
            raw_text = assemble_openai_compat_raw_text(msg)
            usage = body.get("usage", {})
            action, malformed = parse_v05_action(raw_text, allowed_actions)
            return LLMCallResult(
                action=action,
                raw_text=raw_text,
                model_id=self.model_id,
                input_tokens=int(usage.get("prompt_tokens", 0)),
                output_tokens=int(usage.get("completion_tokens", 0)),
                latency_ms=latency_ms,
                malformed=malformed,
            )

        if hasattr(self._base, "complete_with_budget_options"):
            res = self._base.complete_with_budget_options(
                prompt=prompt,
                allowed_actions=allowed_actions,
                seed=seed,
                request_options=opts,
            )
        else:
            params = inspect.signature(self._base.complete).parameters
            if "request_options" in params:
                res = self._base.complete(  # type: ignore[call-arg]
                    prompt=prompt,
                    allowed_actions=allowed_actions,
                    seed=seed,
                    request_options=opts,
                )
            else:
                res = self._base.complete(
                    prompt=prompt,
                    allowed_actions=allowed_actions,
                    seed=seed,
                )

        action, malformed = parse_v05_action(res.raw_text, allowed_actions)
        extra_think_toks = (
            min(self.reasoning_budget_tokens, 24)
            if (
                self._simulate_reasoning_tokens
                and self.reasoning_budget_tokens > 0
                and not malformed
            )
            else 0
        )
        return LLMCallResult(
            action=action,
            raw_text=res.raw_text,
            model_id=self.model_id,
            input_tokens=res.input_tokens,
            output_tokens=res.output_tokens + extra_think_toks,
            latency_ms=res.latency_ms,
            malformed=malformed or res.malformed,
        )


# ---------------------------------------------------------------------------
# 4. Offline Comparison (C > 0 Break-Even) & Mandatory Two-World Zero-Leakage Gate
# ---------------------------------------------------------------------------


def run_gi_v05_offline_comparison(
    *,
    seeds: Sequence[int] = (20270401, 20270402, 20270403),
    law_polarity: str = "normal",
    proposer_backend: M5ProposerBackend | None = None,
    executor_backend: GIV04LLMBackend | None = None,
    custody_dir: Path | None = None,
) -> dict[str, Any]:
    """Compare RAW_HISTORY_LLM vs A9_LLM_INDUCED_M5 (C > 0) offline with break-even."""

    proposer: M5ProposerBackend = proposer_backend or MockLLMM5ProposerBackend()
    executor: GIV04LLMBackend = executor_backend or MockTransferLLMBackend()
    opp_polarity = "inverted" if law_polarity == "normal" else "normal"

    arm_receipts: dict[str, list[dict[str, Any]]] = {
        "RAW_HISTORY_LLM": [],
        "A9_LLM_INDUCED_M5": [],
    }
    arm_tokens: dict[str, int] = {"RAW_HISTORY_LLM": 0, "A9_LLM_INDUCED_M5": 0}
    arm_out_tokens: dict[str, int] = {"RAW_HISTORY_LLM": 0, "A9_LLM_INDUCED_M5": 0}
    arm_latency: dict[str, float] = {"RAW_HISTORY_LLM": 0.0, "A9_LLM_INDUCED_M5": 0.0}
    setup_reports: list[dict[str, Any]] = []
    primary_setup_reports: list[dict[str, Any]] = []
    opposite_setup_reports: list[dict[str, Any]] = []

    for seed in seeds:
        world = build_gi_v04_world(seed=seed, law_polarity=law_polarity)
        ledger = build_neutral_source_ledger(world)
        opp_world = build_gi_v04_world(seed=seed, law_polarity=opp_polarity)
        opp_ledger = build_neutral_source_ledger(opp_world)

        book, setup_rep = induce_and_validate_m5_with_llm(
            ledger, proposer_backend=proposer, seed=seed
        )
        opp_book, opp_setup_rep = induce_and_validate_m5_with_llm(
            opp_ledger, proposer_backend=proposer, seed=seed
        )
        primary_setup_reports.append(setup_rep)
        opposite_setup_reports.append(opp_setup_rep)
        setup_reports.extend((setup_rep, opp_setup_rep))

        mem_rh = derive_arm_memory_from_ledger("RAW_HISTORY_LLM", ledger)
        mem_rh.local_rules = {}
        opp_mem_rh = derive_arm_memory_from_ledger("RAW_HISTORY_LLM", opp_ledger)
        opp_mem_rh.local_rules = {}

        mem_a9 = ArmMemoryState(
            arm_id="A9_ABSTRACT_PRINCIPLES",
            public_ledger=[r.to_dict() for r in ledger],
            local_rules={},
            m5_principles=[p.to_dict() for p in book.principles if p.status == "active"],
        )
        opp_mem_a9 = ArmMemoryState(
            arm_id="A9_ABSTRACT_PRINCIPLES",
            public_ledger=[r.to_dict() for r in opp_ledger],
            local_rules={},
            m5_principles=[p.to_dict() for p in opp_book.principles if p.status == "active"],
        )

        for report in world.transfer_cases:
            use_opp = report.axis == "local_law_shift" and report.pair_side == "B"
            for arm_key, prompt_arm, mem_main, mem_alt in (
                ("RAW_HISTORY_LLM", "RAW_HISTORY_LLM", mem_rh, opp_mem_rh),
                ("A9_LLM_INDUCED_M5", "A9_ABSTRACT_PRINCIPLES", mem_a9, opp_mem_a9),
            ):
                active_mem = mem_alt if use_opp else mem_main
                prompt = build_transfer_prompt(
                    arm_id=prompt_arm, report=report, memory=active_mem
                )
                res = executor.complete(
                    prompt=prompt, allowed_actions=report.allowed_actions, seed=seed
                )
                act = res.action or report.allowed_actions[0]
                ok = (not res.malformed) and (
                    act == world.evaluator.audit_optimal_action(report.case_id)
                )
                arm_tokens[arm_key] += int(res.input_tokens) + int(res.output_tokens)
                arm_out_tokens[arm_key] += int(res.output_tokens)
                arm_latency[arm_key] = round(arm_latency[arm_key] + float(res.latency_ms), 3)
                arm_receipts[arm_key].append(
                    {
                        "world_id": world.world_id,
                        "case_id": report.case_id,
                        "schema_level": report.schema_level,
                        "axis": report.axis,
                        "pair_id": report.pair_id,
                        "pair_side": report.pair_side,
                        "used_layer": (
                            f"llm_malformed:{res.model_id}"
                            if res.malformed
                            else f"llm:{res.model_id}"
                        ),
                        "malformed": res.malformed,
                        "succeeded": ok,
                    }
                )

    scores_rh = _score_arm_receipts(arm_receipts["RAW_HISTORY_LLM"])
    scores_a9 = _score_arm_receipts(arm_receipts["A9_LLM_INDUCED_M5"])
    n_dec = scores_a9["decisions_total"]
    c_tokens_total = sum(int(r["setup_total_tokens"]) for r in setup_reports)
    c_latency_total = round(sum(float(r["setup_latency_ms"]) for r in setup_reports), 3)

    rh_tok_per_dec = arm_tokens["RAW_HISTORY_LLM"] / n_dec if n_dec else 0.0
    a9_tok_per_dec = arm_tokens["A9_LLM_INDUCED_M5"] / n_dec if n_dec else 0.0
    breakeven_tokens = compute_economic_breakeven(
        setup_cost_c=float(c_tokens_total),
        arm_marginal_cost=a9_tok_per_dec,
        baseline_marginal_cost=rh_tok_per_dec,
        arm_accuracy=scores_a9["decision_rate"],
        baseline_accuracy=scores_rh["decision_rate"],
    )

    summary = {
        "stage": "GI-v0.5-offline-prototype",
        "claim_status": "offline_prototype_only",
        "seeds": list(seeds),
        "law_polarity": law_polarity,
        "setup_cost_summary": {
            "setup_calls_total": sum(int(r["setup_calls"]) for r in setup_reports),
            "primary_polarity_setup_calls": sum(
                int(r["setup_calls"]) for r in primary_setup_reports
            ),
            "opposite_polarity_setup_calls": sum(
                int(r["setup_calls"]) for r in opposite_setup_reports
            ),
            "setup_total_tokens": c_tokens_total,
            "setup_latency_ms": c_latency_total,
            "setup_malformed_proposals": sum(
                int(r["setup_malformed_proposals"]) for r in setup_reports
            ),
            "active_m5_per_seed": [int(r["active_count"]) for r in primary_setup_reports],
            "opposite_active_m5_per_seed": [
                int(r["active_count"]) for r in opposite_setup_reports
            ],
            "accounting_policy": (
                "Full setup cost C includes both primary and opposite-polarity M5 "
                "inductions executed for local_law_shift evaluation (no unbilled calls)."
            ),
        },
        "arm_summaries": {
            "RAW_HISTORY_LLM": {
                **scores_rh,
                "total_tokens": arm_tokens["RAW_HISTORY_LLM"],
                "tokens_per_decision": round(rh_tok_per_dec, 4),
                "successes_per_1k_output_tokens": (
                    round(
                        1000.0
                        * scores_rh["decisions_correct"]
                        / arm_out_tokens["RAW_HISTORY_LLM"],
                        2,
                    )
                    if arm_out_tokens["RAW_HISTORY_LLM"]
                    else 0.0
                ),
            },
            "A9_LLM_INDUCED_M5": {
                **scores_a9,
                "total_tokens": arm_tokens["A9_LLM_INDUCED_M5"],
                "tokens_per_decision": round(a9_tok_per_dec, 4),
                "successes_per_1k_output_tokens": (
                    round(
                        1000.0
                        * scores_a9["decisions_correct"]
                        / arm_out_tokens["A9_LLM_INDUCED_M5"],
                        2,
                    )
                    if arm_out_tokens["A9_LLM_INDUCED_M5"]
                    else 0.0
                ),
            },
        },
        "breakeven_tokens_c_over_s": breakeven_tokens,
    }
    if custody_dir is not None:
        custody_dir.mkdir(parents=True, exist_ok=True)
        (custody_dir / "gi_v05_offline_comparison.json").write_text(
            json.dumps(summary, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    return summary


def run_gi_v05_two_world_zero_leakage_gate(
    *,
    seed: int = 20270401,
    inject_leak: bool = False,
) -> dict[str, Any]:
    """Verify byte-identical LLM M5 induction across paired private-only perturbations."""

    w_a = build_gi_v04_world(seed=seed, law_polarity="normal")
    overrides = {
        c.case_id: {
            "hidden_root": f"mutated_v05_root_{c.case_id}",
            "causal_family": f"mutated_v05_family_{c.case_id}",
        }
        for c in w_a.source_cases
    }
    w_b = build_gi_v04_world(seed=seed, law_polarity="normal", private_overrides=overrides)
    led_a = build_neutral_source_ledger(w_a)
    led_b = build_neutral_source_ledger(w_b)

    if inject_leak:
        # Deliberate negative-control leak: inject mutated private metadata into World B text
        leaked = list(led_b)
        r0 = leaked[0]
        leaked[0] = PublicEvidenceRecord(
            seq=r0.seq,
            generation=r0.generation,
            case_id=r0.case_id,
            service_alias=r0.service_alias,
            schema_level=r0.schema_level,
            report_text=f"{r0.report_text} [LEAK:mutated_v05_root_src_0]",
            chosen_action=r0.chosen_action,
            succeeded=r0.succeeded,
        )
        led_b = tuple(leaked)

    proposer = MockLLMM5ProposerBackend()
    book_a, cost_a = induce_and_validate_m5_with_llm(led_a, proposer_backend=proposer, seed=seed)
    book_b, cost_b = induce_and_validate_m5_with_llm(led_b, proposer_backend=proposer, seed=seed)

    mismatches: list[str] = []
    if cost_a["prompt_digest"] != cost_b["prompt_digest"]:
        mismatches.append("proposer prompt_digest diverged across private-only perturbation")
    if book_a.to_list() != book_b.to_list():
        mismatches.append("induced M5 principle book diverged across private-only perturbation")

    return {
        "passed": len(mismatches) == 0,
        "inject_leak": inject_leak,
        "mismatches": mismatches,
    }


__all__ = [
    "BoundedReasoningTransferBackend",
    "CANONICAL_PUBLIC_PATTERNS",
    "DeterministicCeilingM5ProposerBackend",
    "GI_V05_CARD_TEMPLATE_VERSION",
    "GI_V05_NEUTRAL_ACTIONS",
    "GI_V05_PARSER_VERSION",
    "LLMProposalCallResult",
    "M5ProposerBackend",
    "MockLLMM5ProposerBackend",
    "OpenAICompatM5ProposerBackend",
    "PrecedentLedgerEntry",
    "build_g1_proposer_prompt",
    "compute_brier_calibration_summary",
    "compute_precedent_digest",
    "compute_source_ledger_sha256",
    "induce_and_validate_m5_with_llm",
    "parse_llm_m5_proposals",
    "parse_v05_action",
    "run_gi_v05_offline_comparison",
    "run_gi_v05_two_world_zero_leakage_gate",
]
