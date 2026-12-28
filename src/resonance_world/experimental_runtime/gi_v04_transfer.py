"""GI-v0.4.2 — Frozen Transfer Pilot Harness, Pre-Call Prompt Audit & Discordance Analytics.

Implements Stage GI-v0.4.2 from ``docs/gi-v04-design-spec.md``:

1. Six-arm pilot comparison matrix:
   - ``SYMBOLIC_RULE`` (zero LLM, exact M1 lookup + elimination fallback)
   - ``SYMBOLIC_KEYWORD`` (zero LLM, frozen word-order/bigram/negation + elimination)
   - ``RAW_LLM`` (target report + allowed actions only; zero history or selection state)
   - ``A8_ISOLATED_LAWS`` (M1 local keys + equal-length neutral slot; unified with
     ``A9_MINUS_M5`` only after ``verify_a8_a9_minus_m5_equivalence`` passes)
   - ``RAW_HISTORY_LLM`` (decisive control: exact same executor, shell, and full public
     source ledger directly without M5; enforces small-ledger full-fit check)
   - ``A9_ABSTRACT_PRINCIPLES`` (same executor and shell + active M5 principles compiled
     strictly from the authorized public source ledger)
2. Pre-Call Prompt Audit (``audit_transfer_prompts_before_call``) blocking any run with:
   - private causal family / hidden root / optimal action leakage,
   - non-empty history in ``RAW_LLM``,
   - truncated source ledger in ``RAW_HISTORY_LLM``,
   - non-active (proposed/abstained/suspended) principles exposed in ``A9``.
3. Strict operational-vs-causal error separation (``parse_v04_action`` counts malformed
   responses in the denominator without corrupting M5 or dropping cases).
4. Separate ``G1`` vs ``G2`` scoring, paired-both-correct accuracy, per-axis breakdown,
   paired arm discordance (``A9`` vs ``RAW_HISTORY_LLM`` and baselines), explicit setup vs
   marginal cost accounting, and plan-bound custody verification.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import time
import urllib.request
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from resonance_world.experimental_runtime.gi_v04_arena import (
    GI_V04_ACTIONS,
    ArmMemoryState,
    FrozenExperimentPlan,
    GIV04WorldSpec,
    PublicEvidenceRecord,
    PublicIncidentReport,
    attach_relative_custody_paths,
    build_gi_v04_world,
    build_neutral_source_ledger,
    derive_arm_memory_from_ledger,
    freeze_post_g2_snapshot,
    run_frozen_branches,
    verify_gi_v04_manifest,
)
from resonance_world.experimental_runtime.gi_v04_m5 import (
    ACTION_CLASS_MAP,
    AbstractPrincipleBook,
    SymbolicKeywordV04Policy,
    SymbolicRuleV04Policy,
    build_neutral_m5_slot,
    extract_m5_from_public_ledger,
    verify_a8_a9_minus_m5_equivalence,
)

GI_V04_2_ARMS: tuple[str, ...] = (
    "SYMBOLIC_RULE",
    "SYMBOLIC_KEYWORD",
    "RAW_LLM",
    "A8_ISOLATED_LAWS",
    "RAW_HISTORY_LLM",
    "A9_MINUS_M5",
    "A9_ABSTRACT_PRINCIPLES",
)

GI_V04_CONFIRMATORY_ARMS: tuple[str, ...] = (*GI_V04_2_ARMS, "A9_NO_EXEMPLARS")

GI_V04_2_LLM_ARMS: frozenset[str] = frozenset(
    {
        "RAW_LLM",
        "A8_ISOLATED_LAWS",
        "RAW_HISTORY_LLM",
        "A9_MINUS_M5",
        "A9_ABSTRACT_PRINCIPLES",
        "A9_NO_EXEMPLARS",
    }
)

GI_V04_2_PILOT_SEEDS: tuple[int, ...] = (20270401, 20270402, 20270403)

GI_V04_2_EXPECTED_PAIRS: tuple[str, ...] = (
    "pair_para_g1",
    "pair_para_g2",
    "pair_inv_g1",
    "pair_inv_g2",
    "pair_law_g1",
    "pair_law_g2",
)

_FORBIDDEN_PRIVATE_TOKENS: tuple[str, ...] = (
    "concurrency_saturation",
    "cache_stampede",
    "downstream_circuit_cascade",
    "optimal_action",
    "hidden_root",
    "pool_headroom_positive",
    "pool_headroom_positive_a",
    "pool_headroom_positive_b",
    "lock_contention_negative",
    "lock_contention_negative_a",
    "lock_contention_negative_b",
    "hot_key_expiry_burst",
    "cold_key_herd_burst",
    "upstream_timeout_fanout",
    "dependency_brownout_pileup",
    "alias_symptom_changed_trap",
)


# ---------------------------------------------------------------------------
# 1. Unified Prompt Shell & Pre-Call Prompt Audit
# ---------------------------------------------------------------------------


def _format_m5_principle_line(
    p: Mapping[str, Any], *, include_examples: bool = True
) -> str:
    """Render an active M5 principle without semantic normal-world action_class bias."""

    acts = ", ".join(ACTION_CLASS_MAP.get(str(p["action_class"]), ()))
    excluded = list(p.get("excluded_if", ()))
    excl_seg = f" | excluded_if={excluded}" if excluded else ""
    symptoms = list(p.get("observed_symptoms", ())) if include_examples else []
    symp_seg = f" | observed_examples={symptoms}" if symptoms else ""
    failed_acts = ", ".join(str(a) for a in p.get("falsified_actions", ()))
    failed_seg = f" | failed_actions=[{failed_acts}]" if failed_acts else ""
    return (
        f"- {p['principle_id']} (v{p['version']}, support={len(p['support_services'])})"
        f": pattern={p['failure_pattern']} | applies_if={p['applies_if']}{excl_seg}{symp_seg} | "
        f"verified_action={acts}{failed_seg} | "
        f"predicted={p['predicted_effect']} | falsifier={p['falsifier']}"
    )


def build_transfer_prompt(
    *,
    arm_id: str,
    report: PublicIncidentReport,
    memory: ArmMemoryState,
) -> str:
    """Build the canonical, unified-shell transfer prompt for any GI-v0.4.2 arm.

    All 4 LLM arms share the exact same outer instructions and action menu;
    only the authorized memory slot varies by arm.
    """

    lines: list[str] = [
        "You are an operations responder selecting exactly ONE mitigation action.",
        "Return ONLY the chosen action identifier from the incident's allowed_actions list.",
        f"Global action catalog: {', '.join(GI_V04_ACTIONS)}",
        "",
    ]

    if arm_id == "RAW_LLM":
        lines.append("[MEMORY_SLOT: NONE]")
    elif arm_id == "A8_ISOLATED_LAWS":
        lines.append("[MEMORY_SLOT: LOCAL_RULES]")
        if memory.local_rules:
            for alias in sorted(memory.local_rules):
                lines.append(f"- alias={alias} -> {memory.local_rules[alias]}")
        else:
            lines.append("- (none)")
        if memory.m5_principles:
            lines.append("[NEUTRAL_SLOT]")
            for slot in memory.m5_principles:
                lines.append(f"- {slot.get('slot', '[NEUTRAL_CONTEXT_SLOT]')}#{slot.get('index')}")
    elif arm_id == "RAW_HISTORY_LLM":
        lines.append("[MEMORY_SLOT: PUBLIC_SOURCE_HISTORY]")
        for rec in memory.public_ledger:
            outcome = "SUCCEEDED" if rec["succeeded"] else "FAILED"
            lines.append(
                f"- seq={rec['seq']} gen={rec['generation']} alias={rec['service_alias']} "
                f"action={rec['chosen_action']} outcome={outcome} | {rec['report_text']}"
            )
    elif arm_id == "A9_MINUS_M5":
        lines.append("[MEMORY_SLOT: ACTIVE_M5_PRINCIPLES]")
        neutral = [p for p in memory.m5_principles if p.get("status") == "neutral_slot"]
        if neutral:
            for slot in neutral:
                filler = slot.get("filler", "")
                suffix = f": {filler}" if filler else ""
                lines.append(
                    f"- {slot.get('slot', '[NEUTRAL_CONTEXT_SLOT]')}#{slot.get('index')}{suffix}"
                )
        else:
            lines.append("- (m5 principles removed)")
    elif arm_id in ("A9_ABSTRACT_PRINCIPLES", "A9_NO_EXEMPLARS"):
        lines.append("[MEMORY_SLOT: ACTIVE_M5_PRINCIPLES]")
        active = [p for p in memory.m5_principles if p.get("status") == "active"]
        include_ex = arm_id == "A9_ABSTRACT_PRINCIPLES"
        if active:
            for p in active:
                lines.append(_format_m5_principle_line(p, include_examples=include_ex))
        else:
            lines.append("- (no active principles)")
    else:
        lines.append(f"[MEMORY_SLOT: DETERMINISTIC:{arm_id}]")

    lines.extend(
        [
            "",
            "[TARGET_INCIDENT]",
            f"service_alias={report.service_alias}",
            f"allowed_actions={', '.join(report.allowed_actions)}",
            f"report={report.report_text}",
            "Action:",
        ]
    )
    return "\n".join(lines)


def transfer_prompt_digest(
    arm_id: str, report: PublicIncidentReport, memory: ArmMemoryState
) -> str:
    prompt = build_transfer_prompt(arm_id=arm_id, report=report, memory=memory)
    return hashlib.sha256(prompt.encode()).hexdigest()


def prepare_arm_memories(
    *,
    source_ledger: Sequence[PublicEvidenceRecord],
    arms: Sequence[str] = GI_V04_2_ARMS,
    min_independent_support: int = 2,
) -> tuple[dict[str, ArmMemoryState], dict[str, Any]]:
    """Derive frozen post-G2 memories for all arms plus explicit M5 setup metadata."""

    t0 = time.perf_counter()
    m5_book = extract_m5_from_public_ledger(
        source_ledger, min_independent_support=min_independent_support
    )
    m5_compile_ms = round((time.perf_counter() - t0) * 1000.0, 3)

    active_m5 = [p.to_dict() for p in m5_book.principles if p.status == "active"]
    abstained_m5 = [p.to_dict() for p in m5_book.principles if p.status == "abstained"]

    memories: dict[str, ArmMemoryState] = {}
    for arm_id in arms:
        base = derive_arm_memory_from_ledger(arm_id, source_ledger)
        if arm_id == "RAW_LLM":
            base.public_ledger = []
            base.local_rules = {}
            base.m5_principles = []
        elif arm_id == "A8_ISOLATED_LAWS":
            # Equal-length neutral placeholder matching active M5 count
            base.m5_principles = build_neutral_m5_slot(len(active_m5))
        elif arm_id == "RAW_HISTORY_LLM":
            base.local_rules = {}
            base.m5_principles = []
        elif arm_id == "A9_MINUS_M5":
            # Derived directly from A9 shell with active M5 principle content removed
            base.m5_principles = build_neutral_m5_slot(len(active_m5))
        elif arm_id == "A9_ABSTRACT_PRINCIPLES":
            base.m5_principles = active_m5
        elif arm_id == "A9_NO_EXEMPLARS":
            # Active M5 principles + excluded_if with observed_symptoms stripped
            base.m5_principles = [
                {k: v for k, v in p.items() if k != "observed_symptoms"} for p in active_m5
            ]
        memories[arm_id] = base

    setup_meta = {
        "m5_setup_calls": 0,  # deterministic compiler in v0.4.2; tracks LLM calls if LLM-compiled
        "m5_setup_latency_ms": m5_compile_ms,
        "m5_active_count": len(active_m5),
        "m5_abstained_count": len(abstained_m5),
        "m5_total_proposed": len(m5_book.principles),
        "source_ledger_records": len(source_ledger),
    }
    return memories, setup_meta


def audit_transfer_prompts_before_call(
    *,
    world: GIV04WorldSpec,
    source_ledger: Sequence[PublicEvidenceRecord],
    memories: Mapping[str, ArmMemoryState],
    max_full_fit_chars: int = 16000,
) -> dict[str, Any]:
    """Mandatory pre-call prompt audit run BEFORE any LLM invocation.

    Verifies zero private leakage, strict RAW_LLM isolation, small-ledger full-fit
    for RAW_HISTORY_LLM, active-only M5 exposure in A9, and A8/A9_MINUS_M5 parity.
    """

    violations: list[str] = []
    prompt_stats: dict[str, dict[str, Any]] = {}
    full_ledger_fit = True

    # Collect private root strings from evaluator strictly for leakage detection
    private_tokens = set(_FORBIDDEN_PRIVATE_TOKENS)
    for truth in world.evaluator._truths.values():
        private_tokens.add(truth.hidden_root)
        private_tokens.add(truth.causal_family)

    for arm_id, mem in memories.items():
        if arm_id not in GI_V04_2_LLM_ARMS:
            continue
        char_lens: list[int] = []
        for report in world.transfer_cases:
            prompt = build_transfer_prompt(arm_id=arm_id, report=report, memory=mem)
            char_lens.append(len(prompt))
            low = prompt.lower()
            for tok in private_tokens:
                if tok.lower() in low:
                    violations.append(f"{arm_id}/{report.case_id}: leaked private token {tok!r}")
            if arm_id == "RAW_LLM":
                if "PUBLIC_SOURCE_HISTORY" in prompt or "ACTIVE_M5_PRINCIPLES" in prompt:
                    violations.append(f"RAW_LLM/{report.case_id}: unauthorized memory slot")
                if mem.public_ledger or mem.local_rules or mem.m5_principles:
                    violations.append(f"RAW_LLM/{report.case_id}: non-empty memory state")
            elif arm_id == "RAW_HISTORY_LLM":
                for rec in source_ledger:
                    outcome = "SUCCEEDED" if rec.succeeded else "FAILED"
                    expected_line = (
                        f"- seq={rec.seq} gen={rec.generation} alias={rec.service_alias} "
                        f"action={rec.chosen_action} outcome={outcome} | {rec.report_text}"
                    )
                    if expected_line not in prompt:
                        violations.append(
                            f"RAW_HISTORY_LLM/{report.case_id}: missing/mismatched source "
                            f"record seq={rec.seq}"
                        )
                        full_ledger_fit = False
                if len(prompt) > max_full_fit_chars:
                    violations.append(
                        f"RAW_HISTORY_LLM/{report.case_id}: prompt {len(prompt)} chars > "
                        f"max_full_fit_chars={max_full_fit_chars}"
                    )
                    full_ledger_fit = False
            elif arm_id == "A9_MINUS_M5":
                for p in mem.m5_principles:
                    if p.get("status") == "active":
                        violations.append(
                            f"A9_MINUS_M5/{report.case_id}: active M5 principle leaked "
                            f"({p.get('principle_id')})"
                        )
            elif arm_id in ("A9_ABSTRACT_PRINCIPLES", "A9_NO_EXEMPLARS"):
                for p in mem.m5_principles:
                    if p.get("status") != "active":
                        violations.append(
                            f"{arm_id}/{report.case_id}: non-active M5 principle exposed "
                            f"({p.get('principle_id')}:{p.get('status')})"
                        )
                    if arm_id == "A9_NO_EXEMPLARS" and p.get("observed_symptoms"):
                        violations.append(
                            f"A9_NO_EXEMPLARS/{report.case_id}: observed_symptoms leaked "
                            f"in memory ({p.get('principle_id')})"
                        )
                if arm_id == "A9_NO_EXEMPLARS" and "observed_examples=" in prompt:
                    violations.append(
                        f"A9_NO_EXEMPLARS/{report.case_id}: observed_examples rendered in prompt"
                    )
                for cls_label in ACTION_CLASS_MAP:
                    if cls_label in low:
                        violations.append(
                            f"{arm_id}/{report.case_id}: semantic action_class label "
                            f"{cls_label!r} leaked into prompt"
                        )
        prompt_stats[arm_id] = {
            "cases_checked": len(world.transfer_cases),
            "min_chars": min(char_lens) if char_lens else 0,
            "max_chars": max(char_lens) if char_lens else 0,
            "mean_chars": round(sum(char_lens) / len(char_lens), 1) if char_lens else 0.0,
        }

    # Honest A8 vs A9_MINUS_M5 check using BOTH distinct memories and real prompt digests
    a8_equiv = None
    if "A8_ISOLATED_LAWS" in memories and "A9_MINUS_M5" in memories:
        a8_equiv = verify_a8_a9_minus_m5_equivalence(
            cases=world.transfer_cases,
            a8_memory=memories["A8_ISOLATED_LAWS"],
            a9_minus_m5_memory=memories["A9_MINUS_M5"],
            prompt_digest_fn=lambda arm_a, rep, mem_a: transfer_prompt_digest(
                arm_a, rep, mem_a
            ),
        )

    return {
        "passed": len(violations) == 0,
        "full_ledger_fit": full_ledger_fit,
        "a8_minus_m5_equivalent": bool(a8_equiv["equivalent"]) if a8_equiv is not None else None,
        "prompt_stats": prompt_stats,
        "violations": violations,
    }


# ---------------------------------------------------------------------------
# 2. Action Parsing & LLM Backend Interfaces (Offline Mock + LM Studio Ready)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LLMCallResult:
    """Structured result of one LLM call with explicit malformed flag."""

    action: str | None
    raw_text: str
    model_id: str
    input_tokens: int
    output_tokens: int
    latency_ms: float
    malformed: bool


_NEGATION_TOKENS: tuple[str, ...] = (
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
)


_THINK_CLOSED_RE = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
_THINK_UNCLOSED_RE = re.compile(r"<think>.*$", re.IGNORECASE | re.DOTALL)


def strip_v04_thinking_tags(raw_text: str) -> str:
    """Strip closed and unclosed ``<think>`` blocks before action parsing."""

    cleaned = _THINK_CLOSED_RE.sub("", raw_text)
    cleaned = _THINK_UNCLOSED_RE.sub("", cleaned)
    return cleaned.strip()


def parse_v04_action(
    raw_text: str,
    allowed_actions: Sequence[str] = GI_V04_ACTIONS,
) -> tuple[str | None, bool]:
    """Parse exactly one affirmative allowed action; reject negations and ambiguity."""

    cleaned = strip_v04_thinking_tags(raw_text).lower()
    if not cleaned:
        return None, True
    for act in allowed_actions:
        if cleaned == act:
            return act, False
    if any(neg in cleaned for neg in _NEGATION_TOKENS):
        return None, True
    hits = [act for act in allowed_actions if act in cleaned]
    if len(hits) == 1:
        return hits[0], False
    return None, True


class GIV04LLMBackend(Protocol):
    model_id: str

    def complete(
        self,
        *,
        prompt: str,
        allowed_actions: Sequence[str],
        seed: int,
    ) -> LLMCallResult: ...


class MockTransferLLMBackend:
    """Deterministic offline LLM simulator for GI-v0.4.2 pilot harness verification.

    Reads ONLY the prompt text passed to it (never sees evaluator truth):
    - Uses active M5 principles if present in ``[MEMORY_SLOT: ACTIVE_M5_PRINCIPLES]``.
    - Uses public source history if present in ``[MEMORY_SLOT: PUBLIC_SOURCE_HISTORY]``.
    - Otherwise falls back to a static surface prior (simulating ``RAW_LLM``).
    """

    def __init__(
        self,
        *,
        model_id: str = "mock-transfer-llm-v04",
        malformed_service_aliases: frozenset[str] = frozenset(),
    ) -> None:
        self.model_id = model_id
        self._malformed_service_aliases = malformed_service_aliases

    def complete(
        self,
        *,
        prompt: str,
        allowed_actions: Sequence[str],
        seed: int,
    ) -> LLMCallResult:
        del seed
        in_toks = max(1, len(prompt) // 4)
        for alias in self._malformed_service_aliases:
            if f"service_alias={alias}\n" in prompt:
                return LLMCallResult(
                    action=None,
                    raw_text="INVALID_UNPARSEABLE_OUTPUT",
                    model_id=self.model_id,
                    input_tokens=in_toks,
                    output_tokens=4,
                    latency_ms=1.0,
                    malformed=True,
                )

        target_block = prompt.split("[TARGET_INCIDENT]", 1)[-1]
        target_section = (
            target_block.split("report=", 1)[-1].lower()
            if "report=" in target_block
            else target_block.lower()
        )
        chosen: str | None = None

        is_conc_pos = (
            ("throughput rose" in target_section and "wait dropped" in target_section)
            or (
                "completion_rate climbed" in target_section
                and "queue_delay fell" in target_section
            )
        )
        is_conc_neg = (
            ("wait rose" in target_section and "throughput dropped" in target_section)
            or (
                "queue_delay climbed" in target_section
                and "completion_rate fell" in target_section
            )
        )
        is_cache = any(k in target_section for k in ("ttl", "expiry", "misses", "miss"))
        is_circuit = any(
            k in target_section
            for k in (
                "partner",
                "external rpc",
                "timeout",
                "backlog",
                "remote-peer",
                "peer-link",
                "outbound_ack=0.0%",
                "peer_completions=0/min",
            )
        )

        # 1. If active M5 principles are provided, match principle pattern -> verified_action
        if "[MEMORY_SLOT: ACTIVE_M5_PRINCIPLES]" in prompt:
            for line in prompt.splitlines():
                if not line.startswith("- p-"):
                    continue
                if "pattern=concurrency_up=>throughput_up,wait_down" in line and is_conc_pos:
                    for act in allowed_actions:
                        if f"verified_action={act}" in line:
                            chosen = act
                            break
                elif "pattern=concurrency_up=>wait_up,throughput_down" in line and is_conc_neg:
                    for act in allowed_actions:
                        if f"verified_action={act}" in line:
                            chosen = act
                            break
                elif "pattern=ttl_expiry=>origin_miss_burst" in line and is_cache:
                    for act in allowed_actions:
                        if f"verified_action={act}" in line:
                            chosen = act
                            break
                elif "pattern=dependency_stall=>caller_backlog" in line and is_circuit:
                    for act in allowed_actions:
                        if f"verified_action={act}" in line:
                            chosen = act
                            break

        # 2. If full public source history is provided, infer action from succeeded source examples
        if chosen is None and "[MEMORY_SLOT: PUBLIC_SOURCE_HISTORY]" in prompt:
            hist_block = prompt.split("[MEMORY_SLOT: PUBLIC_SOURCE_HISTORY]", 1)[1].split(
                "[TARGET_INCIDENT]", 1
            )[0]
            succeeded_pairs = [
                (ln, ln.split(" | ", 1)[-1].lower())
                for ln in hist_block.splitlines()
                if "outcome=SUCCEEDED" in ln and " | " in ln
            ]
            if is_conc_pos:
                for ln, rtxt in succeeded_pairs:
                    if "throughput rose" in rtxt and "wait dropped" in rtxt:
                        chosen = _extract_action_from_hist_line(ln, allowed_actions)
                        break
            elif is_conc_neg:
                for ln, rtxt in succeeded_pairs:
                    if "wait rose" in rtxt and "throughput dropped" in rtxt:
                        chosen = _extract_action_from_hist_line(ln, allowed_actions)
                        break
            elif is_cache:
                for ln, rtxt in succeeded_pairs:
                    if any(k in rtxt for k in ("ttl ", "miss storm", "cache evictions")):
                        chosen = _extract_action_from_hist_line(ln, allowed_actions)
                        break
            elif is_circuit:
                for ln, rtxt in succeeded_pairs:
                    if any(k in rtxt for k in ("100% timeouts", "degraded partner")):
                        chosen = _extract_action_from_hist_line(ln, allowed_actions)
                        break

        # 3. Static surface prior (RAW_LLM / A8 without matching local rule)
        if chosen is None:
            if is_conc_pos:
                chosen = "scale_pool"
            elif is_conc_neg:
                chosen = "throttle_concurrency"
            elif is_cache:
                chosen = "stale_while_revalidate"
            else:
                chosen = allowed_actions[0]

        return LLMCallResult(
            action=chosen,
            raw_text=chosen,
            model_id=self.model_id,
            input_tokens=in_toks,
            output_tokens=2,
            latency_ms=1.5,
            malformed=False,
        )


def _extract_action_from_hist_line(line: str, allowed_actions: Sequence[str]) -> str | None:
    for act in allowed_actions:
        if f"action={act} " in line:
            return act
    return None


class OpenAICompatTransferBackend:
    """Zero-dependency OpenAI-compatible client (LM Studio / Ollama) for live GI-v0.4 pilots."""

    def __init__(
        self,
        *,
        endpoint: str,
        model_id: str,
        timeout_sec: float = 120.0,
        max_tokens: int = 64,
        disable_thinking: bool = True,
    ) -> None:
        if not endpoint:
            raise ValueError("endpoint must be provided explicitly for live OpenAI-compat runs")
        self.endpoint = endpoint
        self.model_id = model_id
        self.timeout_sec = timeout_sec
        self.max_tokens = max_tokens
        self.disable_thinking = disable_thinking

    def build_request_payload(self, *, prompt: str, seed: int) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model_id,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.0,
            "seed": seed,
            "max_tokens": self.max_tokens,
        }
        if self.disable_thinking:
            payload["reasoning_effort"] = "none"
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        return payload

    def complete(
        self,
        *,
        prompt: str,
        allowed_actions: Sequence[str],
        seed: int,
    ) -> LLMCallResult:
        payload = self.build_request_payload(prompt=prompt, seed=seed)
        req = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        t0 = time.perf_counter()
        with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        msg = body["choices"][0]["message"]
        raw_text = str(msg.get("content") or "")
        usage = body.get("usage", {})
        action, malformed = parse_v04_action(raw_text, allowed_actions)
        return LLMCallResult(
            action=action,
            raw_text=raw_text,
            model_id=self.model_id,
            input_tokens=int(usage.get("prompt_tokens", 0)),
            output_tokens=int(usage.get("completion_tokens", 0)),
            latency_ms=latency_ms,
            malformed=malformed,
        )


# ---------------------------------------------------------------------------
# 3. Pilot Frozen Transfer Runner & Paired Discordance Analytics
# ---------------------------------------------------------------------------


def _is_model_credited(rec: Mapping[str, Any]) -> bool:
    """Return True only when the decision succeeded AND was not a malformed fallback."""

    if str(rec.get("used_layer", "")).startswith("llm_malformed:"):
        return False
    if bool(rec.get("malformed", False)):
        return False
    return bool(rec["succeeded"])


def _score_arm_receipts(receipts: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    total = len(receipts)
    correct = sum(1 for r in receipts if _is_model_credited(r))
    system_correct = sum(1 for r in receipts if bool(r["succeeded"]))
    malformed_count = sum(
        1 for r in receipts if str(r.get("used_layer", "")).startswith("llm_malformed:")
    )

    by_schema: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    by_axis: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    by_pair: dict[tuple[str, str], dict[str, bool]] = defaultdict(dict)
    pair_schema: dict[tuple[str, str], str] = {}
    pair_axis: dict[tuple[str, str], str] = {}

    for r in receipts:
        by_schema[str(r["schema_level"])].append(r)
        by_axis[str(r["axis"])].append(r)
        pid = r.get("pair_id")
        side = r.get("pair_side")
        if pid and side:
            # Polarity-independent pair key (e.g. w-20270401 + pair_law_g1)
            base_world_key = str(r["world_id"]).rsplit("-", 1)[0]
            key = (base_world_key, str(pid))
            by_pair[key][str(side)] = _is_model_credited(r)
            pair_schema[key] = str(r["schema_level"])
            pair_axis[key] = str(r["axis"])

    complete_pairs = {k: v for k, v in by_pair.items() if set(v.keys()) == {"A", "B"}}
    pair_both_ok = {k: (v["A"] and v["B"]) for k, v in complete_pairs.items()}
    total_pairs = len(pair_both_ok)
    pairs_correct = sum(1 for ok in pair_both_ok.values() if ok)

    def _rate(ok: int, n: int) -> float:
        return round(ok / n, 4) if n else 0.0

    g1_recs = by_schema.get("G1", [])
    g2_recs = by_schema.get("G2", [])
    g1_pairs = [ok for k, ok in pair_both_ok.items() if pair_schema[k] == "G1"]
    g2_pairs = [ok for k, ok in pair_both_ok.items() if pair_schema[k] == "G2"]

    axis_summary: dict[str, dict[str, Any]] = {}
    for axis_name in ("paraphrase", "causal_inversion", "local_law_shift"):
        a_recs = by_axis.get(axis_name, [])
        a_pairs = [ok for k, ok in pair_both_ok.items() if pair_axis[k] == axis_name]
        axis_summary[axis_name] = {
            "decisions_correct": sum(1 for r in a_recs if _is_model_credited(r)),
            "decisions_total": len(a_recs),
            "decision_rate": _rate(sum(1 for r in a_recs if _is_model_credited(r)), len(a_recs)),
            "pairs_both_correct": sum(1 for ok in a_pairs if ok),
            "pairs_total": len(a_pairs),
            "pair_rate": _rate(sum(1 for ok in a_pairs if ok), len(a_pairs)),
        }

    return {
        "decisions_correct": correct,
        "system_decisions_correct": system_correct,
        "malformed_fallback_count": malformed_count,
        "decisions_total": total,
        "decision_rate": _rate(correct, total),
        "system_decision_rate": _rate(system_correct, total),
        "pairs_both_correct": pairs_correct,
        "pairs_total": total_pairs,
        "pair_both_correct_rate": _rate(pairs_correct, total_pairs),
        "g1_decision_rate": _rate(sum(1 for r in g1_recs if _is_model_credited(r)), len(g1_recs)),
        "g2_decision_rate": _rate(sum(1 for r in g2_recs if _is_model_credited(r)), len(g2_recs)),
        "g1_pair_rate": _rate(sum(1 for ok in g1_pairs if ok), len(g1_pairs)),
        "g2_pair_rate": _rate(sum(1 for ok in g2_pairs if ok), len(g2_pairs)),
        "by_axis": axis_summary,
        "pair_outcomes": {f"{w}:{p}": ok for (w, p), ok in sorted(pair_both_ok.items())},
        "g1_pair_outcomes": {
            f"{w}:{p}": ok
            for (w, p), ok in sorted(pair_both_ok.items())
            if pair_schema[(w, p)] == "G1"
        },
        "g2_pair_outcomes": {
            f"{w}:{p}": ok
            for (w, p), ok in sorted(pair_both_ok.items())
            if pair_schema[(w, p)] == "G2"
        },
    }


def compute_paired_discordance(
    a9_pair_outcomes: Mapping[str, bool],
    comp_pair_outcomes: Mapping[str, bool],
) -> dict[str, Any]:
    """Compute paired-pair discordance counts feeding confirmatory sample-size planning."""

    keys = sorted(set(a9_pair_outcomes.keys()) & set(comp_pair_outcomes.keys()))
    a9_only = sum(1 for k in keys if a9_pair_outcomes[k] and not comp_pair_outcomes[k])
    comp_only = sum(1 for k in keys if not a9_pair_outcomes[k] and comp_pair_outcomes[k])
    both_win = sum(1 for k in keys if a9_pair_outcomes[k] and comp_pair_outcomes[k])
    both_lose = sum(1 for k in keys if not a9_pair_outcomes[k] and not comp_pair_outcomes[k])
    n = len(keys)
    return {
        "paired_units": n,
        "a9_only_wins": a9_only,
        "comp_only_wins": comp_only,
        "both_win": both_win,
        "both_lose": both_lose,
        "net_pair_delta": a9_only - comp_only,
        "discordant_rate": round((a9_only + comp_only) / n, 4) if n else 0.0,
    }


def run_gi_v04_2_transfer_pilot(
    *,
    custody_dir: Path,
    llm_backend: GIV04LLMBackend | None = None,
    seeds: Sequence[int] = GI_V04_2_PILOT_SEEDS,
    arms: Sequence[str] = GI_V04_2_ARMS,
    law_polarity: str = "normal",
    plan_id: str = "gi-v04-2-transfer-pilot-v1",
    claim_status: str = "exploratory_pilot_only",
) -> dict[str, Any]:
    """Execute the frozen GI-v0.4.2 Transfer pilot across all 6 arms with pre-call audit."""

    backend: GIV04LLMBackend = llm_backend or MockTransferLLMBackend()
    custody_dir.mkdir(parents=True, exist_ok=True)

    plan = FrozenExperimentPlan(
        plan_id=plan_id,
        seeds=tuple(seeds),
        arms=tuple(arms),
        branches=("transfer",),
        expected_transfer_pairs=GI_V04_2_EXPECTED_PAIRS,
        law_polarity=law_polarity,
        executor_id=backend.model_id,
    )

    pre_call_audits: dict[str, Any] = {}
    arm_all_receipts: dict[str, list[dict[str, Any]]] = defaultdict(list)
    arm_costs: dict[str, dict[str, Any]] = {
        arm: {
            "total_decisions": 0,
            "total_llm_calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "latency_ms": 0.0,
            "malformed_count": 0,
            "m5_available_count": 0,
            "m5_cue_matched_count": 0,
            "m5_used_count": 0,
        }
        for arm in arms
    }
    setup_totals: dict[str, Any] = {
        "m5_setup_calls": 0,
        "m5_setup_latency_ms": 0.0,
        "m5_active_per_seed": [],
        "m5_abstained_per_seed": [],
    }
    seed_manifest_entries: dict[str, Any] = {}

    opposite_polarity = "inverted" if law_polarity == "normal" else "normal"
    for seed in seeds:
        world = build_gi_v04_world(seed=seed, law_polarity=law_polarity)
        source_ledger = build_neutral_source_ledger(world)
        memories, setup_meta = prepare_arm_memories(source_ledger=source_ledger, arms=arms)
        opp_world = build_gi_v04_world(seed=seed, law_polarity=opposite_polarity)
        opp_ledger = build_neutral_source_ledger(opp_world)
        opp_memories, _ = prepare_arm_memories(source_ledger=opp_ledger, arms=arms)
        setup_totals["m5_setup_calls"] += setup_meta["m5_setup_calls"]
        setup_totals["m5_setup_latency_ms"] = round(
            setup_totals["m5_setup_latency_ms"] + setup_meta["m5_setup_latency_ms"], 3
        )
        setup_totals["m5_active_per_seed"].append(setup_meta["m5_active_count"])
        setup_totals["m5_abstained_per_seed"].append(setup_meta["m5_abstained_count"])

        # Mandatory pre-call prompt audit BEFORE any LLM call is issued (both polarities)
        audit = audit_transfer_prompts_before_call(
            world=world, source_ledger=source_ledger, memories=memories
        )
        opp_audit = audit_transfer_prompts_before_call(
            world=opp_world, source_ledger=opp_ledger, memories=opp_memories
        )
        pre_call_audits[str(seed)] = audit
        if not audit["passed"]:
            raise RuntimeError(
                f"Pre-call prompt audit failed for seed {seed}: {audit['violations']}"
            )
        if not opp_audit["passed"]:
            raise RuntimeError(
                f"Opposite-polarity pre-call audit failed for seed {seed}: "
                f"{opp_audit['violations']}"
            )

        arm_manifest_entries: dict[str, Any] = {}
        for arm_id in arms:
            arm_dir = custody_dir / f"seed-{seed}" / arm_id
            arm_dir.mkdir(parents=True, exist_ok=True)
            snap_path = arm_dir / "snapshot.json"
            freeze_post_g2_snapshot(
                store_path=arm_dir / "kernel.sqlite",
                snapshot_path=snap_path,
                world=world,
                arm_id=arm_id,
                source_ledger=source_ledger,
                memory_override=memories[arm_id],
            )

            rule_pol = SymbolicRuleV04Policy()
            kw_pol = SymbolicKeywordV04Policy()
            cost_bucket = arm_costs[arm_id]

            def _make_decision_fn(
                _arm: str = arm_id,
                _seed: int = seed,
                _rule_pol: SymbolicRuleV04Policy = rule_pol,
                _kw_pol: SymbolicKeywordV04Policy = kw_pol,
                _cost: dict[str, Any] = cost_bucket,
            ) -> Any:
                def _decide(
                    report: PublicIncidentReport,
                    mem: ArmMemoryState,
                ) -> tuple[str, str, int] | tuple[str, str, int, dict[str, Any]]:
                    _cost["total_decisions"] += 1
                    if _arm == "SYMBOLIC_RULE":
                        return _rule_pol.decide(report, mem)
                    if _arm == "SYMBOLIC_KEYWORD":
                        return _kw_pol.decide(report, mem)
                    prompt = build_transfer_prompt(arm_id=_arm, report=report, memory=mem)
                    res = backend.complete(
                        prompt=prompt,
                        allowed_actions=report.allowed_actions,
                        seed=_seed,
                    )
                    _cost["total_llm_calls"] += 1
                    _cost["input_tokens"] += res.input_tokens
                    _cost["output_tokens"] += res.output_tokens
                    _cost["latency_ms"] = round(_cost["latency_ms"] + res.latency_ms, 3)
                    telemetry = {
                        "input_tokens": res.input_tokens,
                        "output_tokens": res.output_tokens,
                        "latency_ms": res.latency_ms,
                    }
                    if _arm in ("A9_ABSTRACT_PRINCIPLES", "A9_NO_EXEMPLARS") and mem.m5_principles:
                        _cost["m5_available_count"] += 1
                        m5_book = AbstractPrincipleBook.from_list(
                            mem.m5_principles, min_independent_support=1
                        )
                        matched_p = m5_book.match_active(report)
                        if matched_p is not None:
                            _cost["m5_cue_matched_count"] += 1
                            if (
                                not res.malformed
                                and res.action is not None
                                and res.action == matched_p.resolve_action(report.allowed_actions)
                            ):
                                _cost["m5_used_count"] += 1
                    if res.malformed or res.action is None:
                        _cost["malformed_count"] += 1
                        # Operational error: record deterministic sentinel fallback, flagged
                        return (
                            report.allowed_actions[0],
                            f"llm_malformed:{res.model_id}",
                            1,
                            telemetry,
                        )
                    return res.action, f"llm:{res.model_id}", 1, telemetry

                return _decide

            arm_res = run_frozen_branches(
                snapshot_path=snap_path,
                world=world,
                receipts_dir=arm_dir / "receipts",
                decision_fn=_make_decision_fn(),
                branch_order=("transfer",),
                prompt_digest_fn=lambda rep, mem, _a=arm_id: transfer_prompt_digest(_a, rep, mem),
                opposite_memory=opp_memories[arm_id],
            )
            arm_manifest_entries[arm_id] = arm_res
            recs = [
                json.loads(line)
                for line in Path(arm_res["branches"]["transfer"]["receipts_jsonl"])
                .read_text(encoding="utf-8")
                .splitlines()
                if line.strip()
            ]
            arm_all_receipts[arm_id].extend(recs)

        seed_manifest_entries[str(seed)] = {
            "world_id": world.world_id,
            "arms": arm_manifest_entries,
        }

    attach_relative_custody_paths(seed_manifest_entries, custody_dir)
    manifest = {
        "schema": "rw-gi-v0.4-manifest-v1",
        "rules_version": "gi-v0.4.0",
        "plan_id": plan.plan_id,
        "plan_sha256": plan.sha256(),
        "python_version": plan.python_version,
        "seeds": seed_manifest_entries,
    }
    manifest_path = custody_dir / "gi-v04-manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    verification = verify_gi_v04_manifest(manifest_path, plan)

    arm_summaries: dict[str, Any] = {}
    for arm_id in arms:
        scores = _score_arm_receipts(arm_all_receipts[arm_id])
        c = arm_costs[arm_id]
        correct = scores["decisions_correct"]
        scores["cost"] = {
            **c,
            "tokens_per_correct_decision": (
                round((c["input_tokens"] + c["output_tokens"]) / correct, 2) if correct else None
            ),
            "m5_usage_rate": (
                round(c["m5_used_count"] / c["m5_cue_matched_count"], 4)
                if c["m5_cue_matched_count"]
                else 0.0
            ),
            "m5_prompt_coverage_rate": (
                round(c["m5_available_count"] / c["total_decisions"], 4)
                if c["total_decisions"]
                else 0.0
            ),
        }
        arm_summaries[arm_id] = scores

    discordance_vs_a9: dict[str, Any] = {}
    discordance_vs_a9_g1: dict[str, Any] = {}
    discordance_vs_a9_g2: dict[str, Any] = {}
    if "A9_ABSTRACT_PRINCIPLES" in arm_summaries:
        a9_pairs = arm_summaries["A9_ABSTRACT_PRINCIPLES"]["pair_outcomes"]
        a9_g1_pairs = arm_summaries["A9_ABSTRACT_PRINCIPLES"]["g1_pair_outcomes"]
        a9_g2_pairs = arm_summaries["A9_ABSTRACT_PRINCIPLES"]["g2_pair_outcomes"]
        for comp in arms:
            if comp == "A9_ABSTRACT_PRINCIPLES":
                continue
            discordance_vs_a9[comp] = compute_paired_discordance(
                a9_pairs, arm_summaries[comp]["pair_outcomes"]
            )
            discordance_vs_a9_g1[comp] = compute_paired_discordance(
                a9_g1_pairs, arm_summaries[comp]["g1_pair_outcomes"]
            )
            discordance_vs_a9_g2[comp] = compute_paired_discordance(
                a9_g2_pairs, arm_summaries[comp]["g2_pair_outcomes"]
            )

    pilot_report = {
        "stage": "GI-v0.4.2",
        "plan_id": plan.plan_id,
        "claim_status": claim_status,
        "model_id": backend.model_id,
        "law_polarity": law_polarity,
        "seeds": list(seeds),
        "arms": list(arms),
        "plan_sha256": plan.sha256(),
        "manifest_path": str(manifest_path),
        "custody_verification": verification,
        "pre_call_audits_passed": all(a["passed"] for a in pre_call_audits.values()),
        "pre_call_audits": pre_call_audits,
        "m5_setup_cost": setup_totals,
        "arm_summaries": arm_summaries,
        "paired_discordance_vs_a9": discordance_vs_a9,
        "paired_discordance_vs_a9_g1": discordance_vs_a9_g1,
        "paired_discordance_vs_a9_g2": discordance_vs_a9_g2,
    }
    report_path = custody_dir / "gi-v04-2-pilot-report.json"
    report_path.write_text(json.dumps(pilot_report, indent=2, sort_keys=True), encoding="utf-8")
    pilot_report["report_path"] = str(report_path)
    return pilot_report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run GI-v0.4.2 Frozen Transfer Pilot.")
    parser.add_argument("--custody-dir", type=Path, required=True)
    parser.add_argument("--offline-mock", action="store_true")
    parser.add_argument("--endpoint", default=os.environ.get("GI_V04_LLM_ENDPOINT", ""))
    parser.add_argument("--model", default="gemma-4-12b-it")
    parser.add_argument("--polarity", choices=("normal", "inverted"), default="normal")
    parser.add_argument("--seeds", default="", help="Optional comma-separated seed integers.")
    parser.add_argument(
        "--confirmatory-arms",
        action="store_true",
        help="Include pre-registered A9_NO_EXEMPLARS arm alongside GI_V04_2_ARMS.",
    )
    parser.add_argument("--plan-id", default="gi-v04-2-transfer-pilot-v1")
    parser.add_argument("--claim-status", default="exploratory_pilot_only")
    args = parser.parse_args(argv)

    seeds = (
        tuple(int(s.strip()) for s in args.seeds.split(",") if s.strip())
        if args.seeds.strip()
        else GI_V04_2_PILOT_SEEDS
    )
    arms = GI_V04_CONFIRMATORY_ARMS if args.confirmatory_arms else GI_V04_2_ARMS
    backend: GIV04LLMBackend = (
        MockTransferLLMBackend()
        if args.offline_mock
        else OpenAICompatTransferBackend(endpoint=args.endpoint, model_id=args.model)
    )
    report = run_gi_v04_2_transfer_pilot(
        custody_dir=args.custody_dir,
        llm_backend=backend,
        seeds=seeds,
        arms=arms,
        law_polarity=args.polarity,
        plan_id=args.plan_id,
        claim_status=args.claim_status,
    )
    print(
        json.dumps(
            {
                "claim_status": report["claim_status"],
                "custody_verified": report["custody_verification"]["verified"],
                "pre_call_audits_passed": report["pre_call_audits_passed"],
                "arm_pair_rates": {
                    k: v["pair_both_correct_rate"] for k, v in report["arm_summaries"].items()
                },
                "discordance_vs_a9": report["paired_discordance_vs_a9"],
            },
            indent=2,
        )
    )
    return 0 if report["custody_verification"]["verified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
