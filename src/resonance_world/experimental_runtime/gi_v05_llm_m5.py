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
import re
import time
import urllib.request
from collections import defaultdict
from collections.abc import Sequence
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


class M5ProposerBackend(Protocol):
    """Protocol for an LLM backend proposing candidate M5 principles from Gen-1 logs."""

    model_id: str

    def propose(self, *, prompt: str, seed: int) -> LLMProposalCallResult: ...


def build_g1_proposer_prompt(
    g1_records: Sequence[PublicEvidenceRecord],
    *,
    allowed_actions: Sequence[str] = GI_V04_ACTIONS,
) -> str:
    """Build a strictly public Gen-1 prompt requesting structured JSON M5 proposals."""

    lines: list[str] = [
        "You are an operations analyst inducing reusable abstract operational principles (M5).",
        "Analyze ONLY the Gen-1 public incident records below (service_alias, action, outcome).",
        "Return ONLY a JSON array of candidate principles for SUCCEEDED patterns.",
        "Each JSON object MUST contain keys: "
        '"failure_pattern", "applies_if" (list), "excluded_if" (list), '
        '"verified_action", "source_alias", "evidence_seq", "predicted_effect", "falsifier".',
        f"Allowed canonical failure_pattern values: {', '.join(CANONICAL_PUBLIC_PATTERNS)}",
        f"Allowed verified_action values: {', '.join(allowed_actions)}",
        "",
        "[GEN_1_PUBLIC_LEDGER]",
    ]
    for rec in g1_records:
        out = "SUCCEEDED" if rec.succeeded else "FAILED"
        lines.append(
            f"- seq={rec.seq} gen={rec.generation} alias={rec.service_alias} "
            f"action={rec.chosen_action} outcome={out} | {rec.report_text}"
        )
    lines.append("")
    lines.append("JSON Proposals:")
    return "\n".join(lines)


def parse_llm_m5_proposals(
    raw_text: str,
    *,
    allowed_actions: Sequence[str] = GI_V04_ACTIONS,
) -> tuple[list[dict[str, Any]], int]:
    """Parse structured JSON proposals strictly after stripping <think> tags.

    Returns ``(valid_proposals, malformed_count)``. Never raises on malformed LLM
    text so operational errors stay cleanly accounted in setup cost telemetry.
    """

    stripped = strip_v04_thinking_tags(raw_text).strip()
    if not stripped:
        return [], 1

    fence_match = _JSON_FENCE_RE.search(stripped)
    candidate_json = fence_match.group(1).strip() if fence_match else stripped

    try:
        parsed = json.loads(candidate_json)
    except json.JSONDecodeError:
        return [], 1

    if isinstance(parsed, dict) and isinstance(parsed.get("proposals"), list):
        raw_items = parsed["proposals"]
    elif isinstance(parsed, list):
        raw_items = parsed
    else:
        return [], 1

    allowed_set = set(allowed_actions)
    valid: list[dict[str, Any]] = []
    malformed = 0

    for item in raw_items:
        if not isinstance(item, dict):
            malformed += 1
            continue
        pat = str(item.get("failure_pattern", "")).strip()
        act = str(item.get("verified_action", "")).strip()
        applies = item.get("applies_if")
        excluded = item.get("excluded_if", [])
        pred = str(item.get("predicted_effect", "")).strip()
        fals = str(item.get("falsifier", "")).strip()
        src_alias = str(item.get("source_alias", "")).strip()
        ev_seq = item.get("evidence_seq")

        if (
            not pat
            or act not in allowed_set
            or not isinstance(applies, list)
            or not applies
            or not isinstance(excluded, list)
            or not pred
            or not fals
            or not src_alias
            or not isinstance(ev_seq, int)
        ):
            malformed += 1
            continue

        valid.append(
            {
                "failure_pattern": pat,
                "applies_if": [str(x).strip() for x in applies if str(x).strip()],
                "excluded_if": [str(x).strip() for x in excluded if str(x).strip()],
                "verified_action": act,
                "source_alias": src_alias,
                "evidence_seq": ev_seq,
                "predicted_effect": pred,
                "falsifier": fals,
            }
        )

    return valid, malformed


class MockLLMM5ProposerBackend:
    """Offline zero-GPU proposer reading strictly the blinded Gen-1 prompt text.

    Reports realistic non-zero ``input_tokens``, ``output_tokens``, and
    ``latency_ms`` so ``C > 0`` break-even amortization is genuinely exercised.
    """

    def __init__(
        self,
        *,
        model_id: str = "mock-llm-m5-proposer-v05",
        inject_malformed: bool = False,
        inject_hallucinated_action: bool = False,
    ) -> None:
        self.model_id = model_id
        self._inject_malformed = inject_malformed
        self._inject_hallucinated_action = inject_hallucinated_action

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

        proposals: list[dict[str, Any]] = []
        seen_pat_act: set[tuple[str, str]] = set()
        if "[GEN_1_PUBLIC_LEDGER]" in prompt:
            block = prompt.split("[GEN_1_PUBLIC_LEDGER]", 1)[1]
            for line in block.splitlines():
                if not line.startswith("- seq=") or "outcome=SUCCEEDED" not in line:
                    continue
                if " | " not in line:
                    continue
                meta, rtxt = line.split(" | ", 1)
                seq_m = re.search(r"seq=(\d+)", meta)
                alias_m = re.search(r"alias=(\S+)", meta)
                act_m = re.search(r"action=(\S+)", meta)
                if not (seq_m and alias_m and act_m):
                    continue
                seq = int(seq_m.group(1))
                alias = alias_m.group(1)
                act = act_m.group(1)
                cues = _extract_direction_signature(rtxt)
                if not cues:
                    continue
                pat = cues[0]
                if (pat, act) in seen_pat_act:
                    continue
                seen_pat_act.add((pat, act))
                proposals.append(
                    {
                        "failure_pattern": pat,
                        "applies_if": [pat],
                        "excluded_if": list(_OPPOSITE_CUES.get(pat, ())),
                        "verified_action": act,
                        "source_alias": alias,
                        "evidence_seq": seq,
                        "predicted_effect": f"stabilize_incident_via_{act}",
                        "falsifier": f"outcome_failed_when_{act}_applied_to_{pat}",
                    }
                )

        if self._inject_hallucinated_action:
            proposals.append(
                {
                    "failure_pattern": "ttl_expiry=>origin_miss_burst",
                    "applies_if": ["ttl_expiry=>origin_miss_burst"],
                    "excluded_if": [],
                    "verified_action": "reboot_datacenter_hallucinated",
                    "source_alias": "src-fake",
                    "evidence_seq": 999,
                    "predicted_effect": "none",
                    "falsifier": "none",
                }
            )

        raw = json.dumps(proposals, sort_keys=True)
        out_toks = max(1, len(raw) // 4)
        return LLMProposalCallResult(
            raw_text=raw,
            model_id=self.model_id,
            input_tokens=in_toks,
            output_tokens=out_toks,
            latency_ms=round(8.0 + 0.05 * out_toks, 3),
        )


class OpenAICompatM5ProposerBackend:
    """Zero-dependency OpenAI-compatible client for future live GI-v0.5 M5 induction."""

    def __init__(
        self,
        *,
        endpoint: str,
        model_id: str,
        timeout_sec: float = 240.0,
        max_tokens: int = 1024,
        disable_thinking: bool = True,
    ) -> None:
        if not endpoint:
            raise ValueError("endpoint must be provided explicitly for live induction runs")
        self.endpoint = endpoint
        self.model_id = model_id
        self.timeout_sec = timeout_sec
        self.max_tokens = max_tokens
        self.disable_thinking = disable_thinking

    def propose(self, *, prompt: str, seed: int) -> LLMProposalCallResult:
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
        req = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        t0 = time.perf_counter()
        with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        msg = body["choices"][0]["message"]
        usage = body.get("usage", {})
        return LLMProposalCallResult(
            raw_text=str(msg.get("content") or ""),
            model_id=self.model_id,
            input_tokens=int(usage.get("prompt_tokens", 0)),
            output_tokens=int(usage.get("completion_tokens", 0)),
            latency_ms=latency_ms,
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
) -> tuple[AbstractPrincipleBook, dict[str, Any]]:
    """Induce candidate M5 principles from Gen-1 via LLM and validate on Gen-2.

    Enforces:
    - ``validator_id != proposer_id`` before any LLM call.
    - Fail-closed pre-call privacy audit on the Gen-1 proposer prompt.
    - Strict Gen-1 / Gen-2 separation: proposer sees ONLY ``generation == 1``;
      validator tests candidates strictly on ``generation == 2`` records.
    - Real non-zero setup cost ``C`` accounting (tokens, calls, latency, malformed).
    """

    if not proposer_id.strip() or not validator_id.strip():
        raise ValueError("proposer_id and validator_id must be non-empty")
    if proposer_id.strip() == validator_id.strip():
        raise ValueError(
            f"anti-self-ratification violation: proposer_id == validator_id ({proposer_id!r})"
        )

    g1_records = [r for r in source_ledger if r.generation == 1]
    g2_records = [r for r in source_ledger if r.generation == 2]

    prompt = build_g1_proposer_prompt(g1_records)
    forbidden = set(_FORBIDDEN_PRIVATE_TOKENS)
    if audit_private_tokens:
        forbidden.update(audit_private_tokens)
    low_p = prompt.lower()
    violations = [tok for tok in sorted(forbidden) if tok.lower() in low_p]
    if violations:
        raise RuntimeError(f"Pre-call privacy audit failed in GI-v0.5 proposer: {violations}")
    prompt_digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()

    call_res = proposer_backend.propose(prompt=prompt, seed=seed)
    parsed_proposals, malformed_count = parse_llm_m5_proposals(call_res.raw_text)

    # Index Gen-1 records by seq so proposer cannot fabricate nonexistent evidence_refs
    g1_by_seq = {r.seq: r for r in g1_records}
    book = AbstractPrincipleBook(min_independent_support=min_independent_support)
    proposed_ids: list[str] = []

    for cand in parsed_proposals:
        ev_seq = int(cand["evidence_seq"])
        src_rec = g1_by_seq.get(ev_seq)
        if (
            src_rec is None
            or not src_rec.succeeded
            or src_rec.service_alias != cand["source_alias"]
            or src_rec.chosen_action != cand["verified_action"]
        ):
            malformed_count += 1
            continue
        act = str(cand["verified_action"])
        act_cls = ACTION_TO_CLASS[act]
        pid = f"p-v05-{len(proposed_ids):04d}"
        book.propose(
            principle_id=pid,
            scope="cross_service_abstract_v05_llm",
            failure_pattern=str(cand["failure_pattern"]),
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
    for pid in proposed_ids:
        p = next(x for x in book.principles if x.principle_id == pid)
        target_act = ACTION_CLASS_MAP[p.action_class][0]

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

    active_n = sum(1 for p in book.principles if p.status == "active")
    abstained_n = sum(1 for p in book.principles if p.status == "abstained")
    total_tokens = int(call_res.input_tokens) + int(call_res.output_tokens)
    cost_report = {
        "proposer_model_id": call_res.model_id,
        "proposer_id": proposer_id,
        "validator_id": validator_id,
        "prompt_digest": prompt_digest,
        "setup_calls": 1,
        "setup_input_tokens": int(call_res.input_tokens),
        "setup_output_tokens": int(call_res.output_tokens),
        "setup_total_tokens": total_tokens,
        "setup_latency_ms": round(float(call_res.latency_ms), 3),
        "setup_malformed_proposals": malformed_count,
        "proposed_count": len(proposed_ids),
        "active_count": active_n,
        "abstained_count": abstained_n,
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
    - Parses responses via strict ``parse_v05_action`` (rejecting unclosed ``<think>``
      blocks, prohibitions, and partial identifier matches).
    - Tracks ``reasoning_budget_tokens`` and ``last_request_options`` cleanly.
    """

    def __init__(
        self,
        *,
        base_backend: GIV04LLMBackend,
        reasoning_budget_tokens: int = 0,
        simulate_reasoning_tokens: bool = False,
    ) -> None:
        if reasoning_budget_tokens < 0:
            raise ValueError("reasoning_budget_tokens must be >= 0")
        self._base = base_backend
        self.reasoning_budget_tokens = reasoning_budget_tokens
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
            "max_tokens": self.reasoning_budget_tokens + 32,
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
            raw_text = str(msg.get("content") or "")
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
    "LLMProposalCallResult",
    "M5ProposerBackend",
    "MockLLMM5ProposerBackend",
    "OpenAICompatM5ProposerBackend",
    "build_g1_proposer_prompt",
    "induce_and_validate_m5_with_llm",
    "parse_llm_m5_proposals",
    "parse_v05_action",
    "run_gi_v05_offline_comparison",
    "run_gi_v05_two_world_zero_leakage_gate",
]
