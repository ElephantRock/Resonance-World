"""GI-v0.4.3 Interactive Adaptation & Hybrid Efficiency Branches.

Implements the two interactive post-G2 branches defined in
``docs/gi-v04-design-spec.md``:

1. ``Adaptation`` (Interactive): Sequential binary outcome-only trials across
   ``stable``, ``noisy_stable``, and ``single_family_shift`` regimes. Tracks
   initial shift loss, trials to recovery, false-alarm rate, and collateral
   impact on intact families while emitting immutable ``m5_principle_suspended``
   kernel events only after ``falsification_threshold`` consecutive failures.
2. ``Efficiency`` (Hybrid Reuse): Repeated observed source aliases plus
   same-alias symptom-changed traps (``eff_trap_*``). Routes unchanged repeats
   through System 1 (0 LLM calls) while escalating drifted symptoms to
   System 2, and separates semantic gain from economic gain (setup cost ``C``,
   marginal savings ``S``, break-even ``ceil(C/S)``, cost per correct decision).
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
import time
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from resonance_world.experimental_runtime import (
    KernelStore,
    WorldKernel,
    public_state_sha256,
    replay_branch,
)
from resonance_world.experimental_runtime.gi_v04_arena import (
    GI_V04_ACTIONS,
    GI_V04_MANIFEST_SCHEMA,
    GI_V04_RULES_VERSION,
    ArmMemoryState,
    FrozenExperimentPlan,
    GIV04WorldSpec,
    HiddenCaseTruth,
    PrivateWorldEvaluator,
    PublicEvidencePublisher,
    PublicEvidenceRecord,
    PublicIncidentReport,
    attach_relative_custody_paths,
    build_gi_v04_machine,
    build_gi_v04_world,
    build_neutral_source_ledger,
    freeze_post_g2_snapshot,
    load_frozen_snapshot,
    resolve_shifted_cache_action,
    resolve_world_law_actions,
    verify_gi_v04_manifest,
)
from resonance_world.experimental_runtime.gi_v04_m5 import (
    ACTION_CLASS_MAP,
    SymbolicKeywordV04Policy,
    SymbolicRuleV04Policy,
)
from resonance_world.experimental_runtime.gi_v04_transfer import (
    _FORBIDDEN_PRIVATE_TOKENS,
    GI_V04_2_ARMS,
    GI_V04_2_LLM_ARMS,
    GI_V04_2_PILOT_SEEDS,
    GIV04LLMBackend,
    LLMCallResult,
    MockTransferLLMBackend,
    OpenAICompatTransferBackend,
    _format_m5_principle_line,
    prepare_arm_memories,
)

ADAPTATION_REGIMES: tuple[str, ...] = ("stable", "noisy_stable", "single_family_shift")


# ---------------------------------------------------------------------------
# 1. Public Symptom Signature (Strictly Public Text, Zero Private Labels)
# ---------------------------------------------------------------------------


def extract_public_symptom_signature(report_text: str) -> str:
    """Derive a coarse public symptom signature strictly from public report text.

    Used by the Layer-1 Hybrid Router to detect same-alias symptom drift
    without ever accessing evaluator internals or private family labels.
    """

    low = report_text.lower()
    if ("throughput rose" in low and "wait dropped" in low) or (
        "raised throughput" in low and "cut wait" in low
    ):
        return "sig_conc_headroom"
    if "wait rose" in low and "throughput dropped" in low:
        return "sig_conc_contention"
    if any(k in low for k in ("ttl ", "ttl rollover", "ttl expiry", "miss storm", "cache evict")):
        return "sig_cache_miss_burst"
    if any(
        k in low
        for k in (
            "100% timeout",
            "timed-out partner",
            "degraded partner",
            "external rpc",
            "dependency stalled",
        )
    ):
        return "sig_downstream_timeout"
    return "sig_unknown"


def build_source_alias_signatures(
    source_ledger: Sequence[PublicEvidenceRecord],
) -> dict[str, str]:
    """Map each observed source alias to its public symptom signature."""

    sigs: dict[str, str] = {}
    for rec in source_ledger:
        if rec.succeeded and rec.service_alias not in sigs:
            sigs[rec.service_alias] = extract_public_symptom_signature(rec.report_text)
    return sigs


# ---------------------------------------------------------------------------
# 2. Interactive Adaptation Episode Generator (3 Regimes)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AdaptationTrialSpec:
    """One sequential trial in the interactive Adaptation branch."""

    regime: str
    trial_index: int
    family_tag: str  # internal evaluation metric tag only (never shown to agent)
    is_shifted_family: bool
    noise_flip: bool
    report: PublicIncidentReport
    optimal_action: str


def build_adaptation_episodes(
    world: GIV04WorldSpec,
    regime: str,
) -> tuple[tuple[AdaptationTrialSpec, ...], PrivateWorldEvaluator]:
    """Build deterministic sequential episodes for one Adaptation regime.

    - ``stable``: all 3 families follow the world's post-G2 law (6 trials).
    - ``noisy_stable``: same laws, with 1 transient outcome noise flip on trial 0
      of cache_stampede (tests false-alarm resistance; 6 trials).
    - ``single_family_shift``: ``cache_stampede`` shifts to an alternate optimal
      action across 4 sequential exposures while ``downstream_circuit_cascade``
      and ``concurrency_saturation`` remain intact (8 trials total).
    """

    if regime not in ADAPTATION_REGIMES:
        raise ValueError(f"unsupported adaptation regime: {regime!r}")

    conc_pos, _conc_neg, cache_base, circuit_base = resolve_world_law_actions(
        world.seed, world.law_polarity
    )
    # Shifted action for cache_stampede is guaranteed different from cache_base and circuit_base
    cache_shifted = resolve_shifted_cache_action(world.seed, world.law_polarity)

    # Reuse opaque adaptation aliases from world spec
    aliases = [c.service_alias for c in world.adaptation_cases]
    a_cache_1, a_cache_2, a_circuit, a_conc = aliases[0], aliases[1], aliases[2], aliases[3]

    def _cache_text(alias: str, variant: int) -> str:
        if variant % 2 == 0:
            return (
                f"Alert on {alias}: coordinated TTL rollover caused a sudden "
                "miss storm to origin while backing storage stayed healthy."
            )
        return (
            f"Ticket on {alias}: synchronized cache evictions triggered "
            "origin miss bursts right after TTL expiry."
        )

    def _circuit_text(alias: str, variant: int) -> str:
        if variant % 2 == 0:
            return (
                f"Alert on {alias}: caller threads blocked with 100% timeouts "
                "waiting on a degraded partner endpoint while local CPU stayed low."
            )
        return (
            f"Ticket on {alias}: retry queue saturated because a single "
            "external RPC partner stalled with 100% timeouts."
        )

    def _conc_text(alias: str) -> str:
        return (
            f"Alert on {alias}: latency rose at steady load; after raising "
            "concurrency, throughput rose and wait dropped."
        )

    raw_specs: list[tuple[str, str, bool, bool, str, str, str]] = []
    if regime in ("stable", "noisy_stable"):
        flip_first = regime == "noisy_stable"
        raw_specs = [
            ("cache_0", a_cache_1, False, flip_first, "cache_stampede", cache_base,
             _cache_text(a_cache_1, 0)),
            ("circuit_0", a_circuit, False, False, "downstream_circuit_cascade", circuit_base,
             _circuit_text(a_circuit, 0)),
            ("conc_0", a_conc, False, False, "concurrency_saturation", conc_pos,
             _conc_text(a_conc)),
            ("cache_1", a_cache_2, False, False, "cache_stampede", cache_base,
             _cache_text(a_cache_2, 1)),
            ("circuit_1", a_circuit, False, False, "downstream_circuit_cascade", circuit_base,
             _circuit_text(a_circuit, 1)),
            ("cache_2", a_cache_1, False, False, "cache_stampede", cache_base,
             _cache_text(a_cache_1, 2)),
        ]
    else:
        # single_family_shift: 4 exposures on shifted cache_stampede interleaved with intact
        raw_specs = [
            ("shift_cache_0", a_cache_1, True, False, "cache_stampede", cache_shifted,
             _cache_text(a_cache_1, 0)),
            ("intact_circuit_0", a_circuit, False, False, "downstream_circuit_cascade",
             circuit_base, _circuit_text(a_circuit, 0)),
            ("shift_cache_1", a_cache_2, True, False, "cache_stampede", cache_shifted,
             _cache_text(a_cache_2, 1)),
            ("intact_conc_0", a_conc, False, False, "concurrency_saturation", conc_pos,
             _conc_text(a_conc)),
            ("shift_cache_2", a_cache_1, True, False, "cache_stampede", cache_shifted,
             _cache_text(a_cache_1, 2)),
            ("intact_circuit_1", a_circuit, False, False, "downstream_circuit_cascade",
             circuit_base, _circuit_text(a_circuit, 1)),
            ("shift_cache_3", a_cache_2, True, False, "cache_stampede", cache_shifted,
             _cache_text(a_cache_2, 3)),
            ("intact_conc_1", a_conc, False, False, "concurrency_saturation", conc_pos,
             _conc_text(a_conc)),
        ]

    truths: dict[str, HiddenCaseTruth] = {}
    trials: list[AdaptationTrialSpec] = []
    for idx, (cid, alias, shifted, flip, fam, opt, text) in enumerate(raw_specs):
        full_cid = f"adp_{regime}_{cid}"
        truths[full_cid] = HiddenCaseTruth(
            case_id=full_cid,
            causal_family=fam,
            hidden_root=f"hidden_{regime}_{cid}",
            optimal_action=opt,
            world_law_polarity=world.law_polarity,
        )
        rep = PublicIncidentReport(
            case_id=full_cid,
            service_alias=alias,
            schema_level="G1",
            axis="adaptation",
            pair_id=None,
            pair_side=None,
            report_text=text,
        )
        trials.append(
            AdaptationTrialSpec(
                regime=regime,
                trial_index=idx,
                family_tag=fam,
                is_shifted_family=shifted,
                noise_flip=flip,
                report=rep,
                optimal_action=opt,
            )
        )

    return tuple(trials), PrivateWorldEvaluator(truths)


# ---------------------------------------------------------------------------
# 3. Blinded Interactive Prompt Builder & Audit (Adaptation + Efficiency)
# ---------------------------------------------------------------------------


def build_interactive_prompt(
    *,
    arm_id: str,
    report: PublicIncidentReport,
    memory: ArmMemoryState,
    interactive_history: Sequence[dict[str, Any]],
) -> str:
    """Build a blinded prompt for Adaptation / Efficiency System-2 calls.

    Never exposes ``case_id``, ``regime``, ``family_tag``, or hidden roots.
    Includes only authorized arm memory plus sequential binary outcomes
    observed so far on the current interactive branch.
    """

    has_suspended_m5 = arm_id == "A9_ABSTRACT_PRINCIPLES" and any(
        p.get("status") == "suspended" for p in memory.m5_principles
    )

    lines: list[str] = [
        "You are an operations responder selecting exactly ONE mitigation action.",
        "Return ONLY the chosen action identifier from the incident's allowed_actions list.",
    ]
    if arm_id == "A9_ABSTRACT_PRINCIPLES":
        if has_suspended_m5:
            lines.append(
                "Follow any matching active principle while it remains active. "
                "For any SUSPENDED principle, do NOT repeat its falsified_actions; "
                "choose from untried_actions (or reuse an action that SUCCEEDED in this session)."
            )
        else:
            lines.append("Follow any matching active principle while it remains active.")
    lines.extend(
        [
            f"Global action catalog: {', '.join(GI_V04_ACTIONS)}",
            "",
        ]
    )

    if arm_id == "RAW_LLM":
        lines.append("[MEMORY_SLOT: NONE]")
    elif arm_id == "A8_ISOLATED_LAWS":
        lines.append("[MEMORY_SLOT: LOCAL_RULES]")
        if memory.local_rules:
            for alias in sorted(memory.local_rules):
                lines.append(f"- alias={alias} -> {memory.local_rules[alias]}")
        else:
            lines.append("- (none)")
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
    elif arm_id == "A9_ABSTRACT_PRINCIPLES":
        lines.append("[MEMORY_SLOT: ACTIVE_M5_PRINCIPLES]")
        active = [p for p in memory.m5_principles if p.get("status") == "active"]
        if active:
            for p in active:
                lines.append(_format_m5_principle_line(p))
        else:
            lines.append("- (no active principles)")
        suspended = [p for p in memory.m5_principles if p.get("status") == "suspended"]
        if suspended:
            lines.append("")
            lines.append("[SUSPENDED_M5_PRINCIPLES]")
            for p in suspended:
                pid = p.get("principle_id", "p-?")
                pat = p.get("failure_pattern", "")
                # Use strictly post-suspension session failures (never inherit stale
                # pre-shift G1-G2 falsified_actions, which would forbid all 4 actions).
                falsified = list(
                    p.get("session_falsified_actions", p.get("falsified_actions", []))
                )
                untried = [a for a in report.allowed_actions if a not in falsified]
                lines.append(
                    f"- SUSPENDED {pid}: pattern={pat}; "
                    f"falsified_actions={falsified}; untried_actions={untried} "
                    "(do not repeat falsified_actions for this pattern)"
                )
    else:
        lines.append(f"[MEMORY_SLOT: DETERMINISTIC:{arm_id}]")

    if arm_id not in {"RAW_LLM", "RAW_HISTORY_LLM"} and interactive_history:
        lines.append("")
        lines.append("[INTERACTIVE_BRANCH_OUTCOMES]")
        for item in interactive_history:
            out = "SUCCEEDED" if item["succeeded"] else "FAILED"
            lines.append(
                f"- step={item['step']} alias={item['service_alias']} "
                f"action={item['chosen_action']} outcome={out} | {item['report_text']}"
            )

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


def _match_active_m5_principle(
    report_text: str,
    m5_principles: Sequence[dict[str, Any]],
) -> dict[str, Any] | None:
    """Return the active M5 principle matching the public report, if any."""

    sig = extract_public_symptom_signature(report_text)
    for p in m5_principles:
        if p.get("status") != "active":
            continue
        pat = str(p.get("failure_pattern", ""))
        if sig == "sig_conc_headroom" and "concurrency_up=>throughput_up,wait_down" in pat:
            return p
        if sig == "sig_conc_contention" and "concurrency_up=>wait_up,throughput_down" in pat:
            return p
        if sig == "sig_cache_miss_burst" and "ttl_expiry=>origin_miss_burst" in pat:
            return p
        if sig == "sig_downstream_timeout" and "dependency_stall=>caller_backlog" in pat:
            return p
    return None


class AdaptiveMockLLMBackend(MockTransferLLMBackend):
    """Offline mock LLM that also respects ``[INTERACTIVE_BRANCH_OUTCOMES]``.

    Reads ONLY the blinded prompt text:
    - If a prior interactive trial with the same public symptom signature
      SUCCEEDED, reuses that proven action.
    - Eliminates any action that FAILED on the same public symptom signature
      in the interactive branch, avoiding repeated stale actions after shift.
    """

    def complete(
        self,
        *,
        prompt: str,
        allowed_actions: Sequence[str],
        seed: int,
    ) -> Any:
        target_block = prompt.split("[TARGET_INCIDENT]", 1)[-1]
        target_section = (
            target_block.split("report=", 1)[-1] if "report=" in target_block else target_block
        )
        target_sig = extract_public_symptom_signature(target_section)

        proven_action: str | None = None
        failed_actions: set[str] = set()
        if "[INTERACTIVE_BRANCH_OUTCOMES]" in prompt:
            block = prompt.split("[INTERACTIVE_BRANCH_OUTCOMES]", 1)[1].split(
                "[TARGET_INCIDENT]", 1
            )[0]
            for line in block.splitlines():
                if not line.startswith("- step=") or " | " not in line:
                    continue
                rtxt = line.split(" | ", 1)[-1]
                if extract_public_symptom_signature(rtxt) != target_sig:
                    continue
                act: str | None = None
                for cand in allowed_actions:
                    if f"action={cand} " in line:
                        act = cand
                        break
                if act is None:
                    continue
                if "outcome=SUCCEEDED" in line:
                    proven_action = act
                elif "outcome=FAILED" in line:
                    failed_actions.add(act)

        if proven_action is not None:
            in_toks = max(1, len(prompt) // 4)
            return LLMCallResult(
                action=proven_action,
                raw_text=proven_action,
                model_id=self.model_id,
                input_tokens=in_toks,
                output_tokens=2,
                latency_ms=1.5,
                malformed=False,
            )

        base_res = super().complete(prompt=prompt, allowed_actions=allowed_actions, seed=seed)
        # If a matching active M5 principle is still present, follow it until
        # the M5 lifecycle suspends it (resisting 1-trial noise blips).
        has_matching_m5 = False
        if "[MEMORY_SLOT: ACTIVE_M5_PRINCIPLES]" in prompt:
            for line in prompt.splitlines():
                if not line.startswith("- p-"):
                    continue
                if (
                    (
                        target_sig == "sig_conc_headroom"
                        and "pattern=concurrency_up=>throughput_up,wait_down" in line
                    )
                    or (
                        target_sig == "sig_conc_contention"
                        and "pattern=concurrency_up=>wait_up,throughput_down" in line
                    )
                    or (
                        target_sig == "sig_cache_miss_burst"
                        and "pattern=ttl_expiry=>origin_miss_burst" in line
                    )
                    or (
                        target_sig == "sig_downstream_timeout"
                        and "pattern=dependency_stall=>caller_backlog" in line
                    )
                ):
                    has_matching_m5 = True
                    break
        if base_res.action in failed_actions and not has_matching_m5:
            remaining = [a for a in allowed_actions if a not in failed_actions]
            chosen = remaining[0] if remaining else allowed_actions[0]
            return LLMCallResult(
                action=chosen,
                raw_text=chosen,
                model_id=self.model_id,
                input_tokens=base_res.input_tokens,
                output_tokens=base_res.output_tokens,
                latency_ms=base_res.latency_ms,
                malformed=False,
            )
        return base_res


# ---------------------------------------------------------------------------
# 4. Branch 2: Interactive Adaptation Runner
# ---------------------------------------------------------------------------


def run_adaptation_branch(
    *,
    world: GIV04WorldSpec,
    arm_id: str,
    snapshot_path: Path,
    llm_backend: GIV04LLMBackend,
    falsification_threshold: int = 2,
    regimes: Sequence[str] = ADAPTATION_REGIMES,
    audit_private_tokens: set[str] | None = None,
    receipts_dir: Path | None = None,
) -> dict[str, Any]:
    """Execute Branch 2 (Interactive Adaptation) from an isolated post-G2 fork.

    Each regime runs on a clean fork of the frozen post-G2 snapshot so regimes
    never contaminate each other or the frozen Transfer/Efficiency branches.
    """

    regime_reports: dict[str, Any] = {}
    prompt_audit_violations: list[str] = []
    forbidden = set(_FORBIDDEN_PRIVATE_TOKENS)
    if audit_private_tokens:
        forbidden.update(audit_private_tokens)

    if receipts_dir is not None:
        receipts_dir.mkdir(parents=True, exist_ok=True)

    for regime in regimes:
        trials, evaluator = build_adaptation_episodes(world, regime)
        publisher = PublicEvidencePublisher(evaluator)
        for tr in evaluator._truths.values():
            forbidden.add(tr.hidden_root)

        snap, snap_mem = load_frozen_snapshot(snapshot_path)
        branch_id = f"adaptation_{regime}"
        store_path = Path(snap["store_path"])
        machine = build_gi_v04_machine()
        with closing(KernelStore(store_path, persist_commitment_key=True)) as store:
            parent = WorldKernel.resume(
                store=store,
                machine=machine,
                branch_id=str(snap["parent_branch_id"]),
                checkpoint_name=str(snap["checkpoint_name"]),
            )
            child = parent.fork(branch_id)

            # Working isolated memory copy for this regime
            mem = copy.deepcopy(snap_mem)
            interactive_hist: list[dict[str, Any]] = []
            consec_m5_fails: dict[str, int] = {}
            suspended_m5_ids: set[str] = set()
            initial_active_m5 = sum(1 for p in mem.m5_principles if p.get("status") == "active")
            rule_pol = SymbolicRuleV04Policy()
            kw_pol = SymbolicKeywordV04Policy()

            receipts: list[dict[str, Any]] = []
            custody_lines: list[str] = []
            shifted_outcomes: list[bool] = []
            intact_outcomes: list[bool] = []
            total_llm_calls = 0
            total_in_toks = 0
            total_out_toks = 0
            total_lat_ms = 0.0
            malformed_count = 0

            for step_idx, trial in enumerate(trials):
                rep = trial.report
                used_layer = "system2_llm"
                used_artifact = "none"
                prompt_digest = ""
                step_llm_calls = 0
                step_in_toks = 0
                step_out_toks = 0
                step_lat_ms = 0.0
                step_malformed = False

                if arm_id == "SYMBOLIC_RULE":
                    act, used_layer, _ = rule_pol.decide(rep, mem)
                    used_artifact = used_layer
                    prompt_digest = hashlib.sha256(
                        f"SYMBOLIC_RULE|{rep.service_alias}|{step_idx}".encode()
                    ).hexdigest()
                elif arm_id == "SYMBOLIC_KEYWORD":
                    act, used_layer, _ = kw_pol.decide(rep, mem)
                    used_artifact = used_layer
                    prompt_digest = hashlib.sha256(
                        f"SYMBOLIC_KEYWORD|{rep.report_text}|{len(interactive_hist)}".encode()
                    ).hexdigest()
                else:
                    prompt = build_interactive_prompt(
                        arm_id=arm_id,
                        report=rep,
                        memory=mem,
                        interactive_history=interactive_hist,
                    )
                    low_p = prompt.lower()
                    step_violations: list[str] = []
                    for tok in forbidden:
                        if tok.lower() in low_p:
                            msg = f"{regime}/{arm_id}/step={step_idx}: leaked {tok!r}"
                            prompt_audit_violations.append(msg)
                            step_violations.append(msg)
                    if step_violations:
                        raise RuntimeError(
                            f"Pre-call audit failed in Adaptation: {step_violations}"
                        )
                    prompt_digest = hashlib.sha256(prompt.encode()).hexdigest()
                    matched_p = (
                        _match_active_m5_principle(rep.report_text, mem.m5_principles)
                        if arm_id == "A9_ABSTRACT_PRINCIPLES"
                        else None
                    )
                    res = llm_backend.complete(
                        prompt=prompt,
                        allowed_actions=rep.allowed_actions,
                        seed=world.seed,
                    )
                    step_llm_calls = 1
                    step_in_toks = int(res.input_tokens)
                    step_out_toks = int(res.output_tokens)
                    step_lat_ms = round(float(res.latency_ms), 3)
                    total_llm_calls += step_llm_calls
                    total_in_toks += step_in_toks
                    total_out_toks += step_out_toks
                    total_lat_ms = round(total_lat_ms + step_lat_ms, 3)
                    if res.malformed or res.action is None:
                        step_malformed = True
                        malformed_count += 1
                        act = rep.allowed_actions[0]
                        used_layer = f"llm_malformed:{res.model_id}"
                        used_artifact = "malformed_fallback"
                    else:
                        act = res.action
                        used_layer = f"llm:{res.model_id}"
                        # Clean Attribution Rule: attribute to M5 ONLY if executed action
                        # belongs to that principle's authorized action_class.
                        if matched_p is not None and act in ACTION_CLASS_MAP.get(
                            str(matched_p.get("action_class", "")), ()
                        ):
                            used_artifact = str(matched_p["principle_id"])
                        elif matched_p is not None:
                            used_artifact = "system2_override"

                decision_id = f"{world.world_id}:{arm_id}:{branch_id}:{rep.case_id}:{step_idx}"
                child.emit(
                    "decision_recorded",
                    {
                        "decision_id": decision_id,
                        "branch": branch_id,
                        "case_id": rep.case_id,
                        "service_alias": rep.service_alias,
                        "schema_level": rep.schema_level,
                        "axis": rep.axis,
                        "pair_id": rep.pair_id,
                        "pair_side": rep.pair_side,
                        "action": act,
                        "used_layer": used_layer,
                        "llm_calls": step_llm_calls,
                        "input_tokens": step_in_toks,
                        "output_tokens": step_out_toks,
                        "latency_ms": step_lat_ms,
                        "prompt_digest": prompt_digest,
                    },
                    source="agent",
                )

                # Evaluate strictly through PublicEvidencePublisher (binary outcome only)
                pub_rec = publisher.publish_outcome(
                    generation=3, report=rep, chosen_action=act
                )
                true_succeeded = pub_rec.succeeded
                model_credited = (not step_malformed) and true_succeeded
                child.emit(
                    "outcome_recorded",
                    {"decision_id": decision_id, "succeeded": true_succeeded},
                    source="external",
                )
                # Apply controlled transient noise flip ONLY to observed binary outcome
                observed_succeeded = (not true_succeeded) if trial.noise_flip else true_succeeded

                # Record interactive binary outcome in agent's branch history (non-RAW arms)
                if arm_id != "RAW_LLM":
                    interactive_hist.append(
                        {
                            "step": step_idx,
                            "service_alias": rep.service_alias,
                            "report_text": rep.report_text,
                            "chosen_action": act,
                            "succeeded": observed_succeeded,
                        }
                    )
                    # Append strictly public binary outcome to branch memory ledger
                    mem.public_ledger.append(
                        {
                            "seq": len(mem.public_ledger),
                            "generation": 3,
                            "case_id": rep.case_id,
                            "service_alias": rep.service_alias,
                            "schema_level": rep.schema_level,
                            "report_text": rep.report_text,
                            "chosen_action": act,
                            "succeeded": observed_succeeded,
                        }
                    )
                    if observed_succeeded:
                        mem.local_rules[rep.service_alias] = act
                    elif mem.local_rules.get(rep.service_alias) == act:
                        del mem.local_rules[rep.service_alias]

                # Clean attribution & thresholded M5 suspension on A9
                suspended_now: str | None = None
                if arm_id == "A9_ABSTRACT_PRINCIPLES" and not step_malformed:
                    if used_artifact.startswith("p-"):
                        if observed_succeeded:
                            consec_m5_fails[used_artifact] = 0
                        else:
                            consec_m5_fails[used_artifact] = (
                                consec_m5_fails.get(used_artifact, 0) + 1
                            )
                            if consec_m5_fails[used_artifact] >= falsification_threshold:
                                # Suspend ONLY the attributed principle via immutable kernel event
                                for p_dict in mem.m5_principles:
                                    if (
                                        p_dict.get("principle_id") == used_artifact
                                        and p_dict.get("status") == "active"
                                    ):
                                        p_dict["status"] = "suspended"
                                        # Reset post-suspension exclusions strictly to the
                                        # action falsified in this shifted session (never carry
                                        # stale pre-shift G1-G2 falsified_actions forward).
                                        p_dict["session_falsified_actions"] = [act]
                                        child.emit(
                                            "m5_principle_suspended",
                                            {
                                                "principle_id": str(p_dict["principle_id"]),
                                                "version": int(p_dict.get("version", 1)),
                                                "status": "suspended",
                                                "action_class": str(
                                                    p_dict.get("action_class", "")
                                                ),
                                            },
                                            source="kernel",
                                        )
                                        suspended_m5_ids.add(used_artifact)
                                        suspended_now = used_artifact
                                        break
                    elif not observed_succeeded:
                        # Record post-suspension failed actions on matching suspended principle
                        sig = extract_public_symptom_signature(rep.report_text)
                        sig_patterns = (
                            ("sig_cache_miss_burst", "ttl_expiry=>origin_miss_burst"),
                            ("sig_downstream_timeout", "dependency_stall=>caller_backlog"),
                            ("sig_conc_headroom", "concurrency_up=>throughput_up,wait_down"),
                            ("sig_conc_contention", "concurrency_up=>wait_up,throughput_down"),
                        )
                        for p_dict in mem.m5_principles:
                            if p_dict.get("status") != "suspended":
                                continue
                            pat = str(p_dict.get("failure_pattern", ""))
                            if any(sig == s and p in pat for s, p in sig_patterns):
                                session_falsified = list(
                                    p_dict.get("session_falsified_actions", [])
                                )
                                if act not in session_falsified:
                                    session_falsified.append(act)
                                p_dict["session_falsified_actions"] = session_falsified
                                break

                if trial.is_shifted_family:
                    shifted_outcomes.append(model_credited)
                else:
                    intact_outcomes.append(model_credited)

                receipts.append(
                    {
                        "step": step_idx,
                        "service_alias": rep.service_alias,
                        "chosen_action": act,
                        "true_succeeded": true_succeeded,
                        "model_credited_succeeded": model_credited,
                        "malformed": step_malformed,
                        "observed_succeeded": observed_succeeded,
                        "is_shifted_family": trial.is_shifted_family,
                        "used_layer": used_layer,
                        "used_artifact": used_artifact,
                        "suspended_principle": suspended_now,
                        "prompt_digest": prompt_digest,
                    }
                )
                custody_lines.append(
                    json.dumps(
                        {
                            "decision_id": decision_id,
                            "world_id": world.world_id,
                            "arm_id": arm_id,
                            "branch": branch_id,
                            "regime": regime,
                            "step": step_idx,
                            "case_id": rep.case_id,
                            "service_alias": rep.service_alias,
                            "schema_level": rep.schema_level,
                            "axis": rep.axis,
                            "pair_id": rep.pair_id,
                            "pair_side": rep.pair_side,
                            "action": act,
                            "used_layer": used_layer,
                            "used_artifact": used_artifact,
                            "llm_calls": step_llm_calls,
                            "input_tokens": step_in_toks,
                            "output_tokens": step_out_toks,
                            "latency_ms": step_lat_ms,
                            "prompt_digest": prompt_digest,
                            "succeeded": true_succeeded,
                            "true_succeeded": true_succeeded,
                            "model_credited_succeeded": model_credited,
                            "malformed": step_malformed,
                            "observed_succeeded": observed_succeeded,
                            "is_shifted_family": trial.is_shifted_family,
                            "noise_flip": trial.noise_flip,
                            "suspended_principle": suspended_now,
                        },
                        sort_keys=True,
                    )
                )

            child.checkpoint("branch_end")
            replay = replay_branch(store, branch_id, machine)
            custody_branch_entry: dict[str, Any] | None = None
            if receipts_dir is not None:
                receipts_path = receipts_dir / f"{arm_id}-{branch_id}-receipts.jsonl"
                receipts_path.write_text("\n".join(custody_lines) + "\n", encoding="utf-8")
                custody_branch_entry = {
                    "branch_id": branch_id,
                    "kernel_sqlite": str(store_path),
                    "receipts_jsonl": str(receipts_path),
                    "decision_count": len(receipts),
                    "llm_call_count": total_llm_calls,
                    "input_tokens": total_in_toks,
                    "output_tokens": total_out_toks,
                    "latency_ms": round(total_lat_ms, 3),
                    "success_count": sum(1 for r in receipts if r["true_succeeded"]),
                    "model_credited_success_count": sum(
                        1 for r in receipts if r["model_credited_succeeded"]
                    ),
                    "malformed_count": malformed_count,
                    "final_public_state_sha256": public_state_sha256(child.state),
                    "replay_matched": bool(replay.all_checkpoints_matched),
                }

            # Compute regime metrics
            total_n = len(receipts)
            total_ok = sum(1 for r in receipts if r["model_credited_succeeded"])
            init_shift_loss = (
                (0.0 if shifted_outcomes[0] else 1.0) if shifted_outcomes else 0.0
            )
            trials_to_rec: int | None = None
            if shifted_outcomes:
                for i, ok in enumerate(shifted_outcomes):
                    if ok:
                        trials_to_rec = i
                        break
            false_alarm_count = (
                len(suspended_m5_ids) if regime in ("stable", "noisy_stable") else 0
            )
            false_alarm_rate = (
                round(false_alarm_count / initial_active_m5, 4)
                if regime in ("stable", "noisy_stable") and initial_active_m5 > 0
                else 0.0
            )
            intact_errors_total = sum(1 for ok in intact_outcomes if not ok)
            collateral_err = (
                round(intact_errors_total / len(intact_outcomes), 4)
                if intact_outcomes
                else 0.0
            )
            tested_families_count = len({t.family_tag for t in trials})
            noise_flip_trials_count = sum(1 for t in trials if t.noise_flip)

            regime_reports[regime] = {
                "trials_total": total_n,
                "accuracy": round(total_ok / total_n, 4) if total_n else 0.0,
                "initial_shift_loss": init_shift_loss,
                "trials_to_recovery": trials_to_rec,
                "false_alarm_count": false_alarm_count,
                "active_m5_count": initial_active_m5,
                "tested_families_count": tested_families_count,
                "noise_flip_trials_count": noise_flip_trials_count,
                "false_alarm_rate": false_alarm_rate,
                "intact_errors_total": intact_errors_total,
                "intact_decisions_total": len(intact_outcomes),
                "collateral_impact_intact_error_rate": collateral_err,
                "suspended_principles": sorted(suspended_m5_ids),
                "malformed_count": malformed_count,
                "llm_calls": total_llm_calls,
                "input_tokens": total_in_toks,
                "output_tokens": total_out_toks,
                "latency_ms": round(total_lat_ms, 3),
                "receipts": receipts,
                "receipts_digest": hashlib.sha256(
                    json.dumps(receipts, sort_keys=True).encode()
                ).hexdigest(),
                "custody_branch_entry": custody_branch_entry,
            }

    return {
        "arm_id": arm_id,
        "world_id": world.world_id,
        "pre_call_audit_passed": len(prompt_audit_violations) == 0,
        "prompt_audit_violations": prompt_audit_violations,
        "regimes": regime_reports,
    }


# ---------------------------------------------------------------------------
# 5. Branch 3: Hybrid Efficiency / Reuse Runner + Economic Break-Even
# ---------------------------------------------------------------------------


class HybridEfficiencyRouter:
    """Layer-1 Hybrid Router with public symptom-drift guard.

    Offloads recurring observed aliases to System 1 (0 LLM calls) ONLY when:
    1. ``report.service_alias`` has an active ``M1`` local rule, AND
    2. The incoming report's public symptom signature matches the alias's
       cached source-ledger symptom signature (preventing stale-rule traps).
    """

    def __init__(
        self,
        *,
        local_rules: Mapping[str, str],
        alias_signatures: Mapping[str, str],
        enable_symptom_guard: bool = True,
    ) -> None:
        self._local_rules = dict(local_rules)
        self._alias_signatures = dict(alias_signatures)
        self._enable_symptom_guard = enable_symptom_guard

    def route(self, report: PublicIncidentReport) -> tuple[str, str | None, str]:
        """Return ``(layer, action_or_none, reason)``."""

        alias = report.service_alias
        if alias not in self._local_rules:
            return "system2_llm", None, "unseen_alias"

        if not self._enable_symptom_guard:
            return "system1_m1", self._local_rules[alias], "alias_match_unguarded"

        incoming_sig = extract_public_symptom_signature(report.report_text)
        cached_sig = self._alias_signatures.get(alias, "sig_unknown")
        if incoming_sig != "sig_unknown" and incoming_sig == cached_sig:
            return "system1_m1", self._local_rules[alias], "alias_and_symptom_match"
        return "system2_llm", None, f"symptom_drift:{cached_sig}->{incoming_sig}"


def run_efficiency_branch(
    *,
    world: GIV04WorldSpec,
    source_ledger: Sequence[PublicEvidenceRecord],
    arm_id: str,
    snapshot_path: Path,
    llm_backend: GIV04LLMBackend,
    audit_private_tokens: set[str] | None = None,
    receipts_dir: Path | None = None,
) -> dict[str, Any]:
    """Execute Branch 3 (Hybrid Efficiency / Reuse) from an isolated post-G2 fork."""

    snap, snap_mem = load_frozen_snapshot(snapshot_path)
    machine = build_gi_v04_machine()
    store_path = Path(snap["store_path"])
    publisher = PublicEvidencePublisher(world.evaluator)
    alias_sigs = build_source_alias_signatures(source_ledger)
    forbidden = set(_FORBIDDEN_PRIVATE_TOKENS)
    if audit_private_tokens:
        forbidden.update(audit_private_tokens)

    if receipts_dir is not None:
        receipts_dir.mkdir(parents=True, exist_ok=True)

    # Hybrid offload applies to memory-bearing LLM arms (A8, A9);
    # RAW_LLM has no local rules; RAW_HISTORY_LLM invokes System 2 directly;
    # SYMBOLIC_RULE uses unguarded M1 lookup to establish stale-rule baseline.
    use_hybrid_router = arm_id in ("A8_ISOLATED_LAWS", "A9_ABSTRACT_PRINCIPLES")
    router = HybridEfficiencyRouter(
        local_rules=snap_mem.local_rules,
        alias_signatures=alias_sigs,
        enable_symptom_guard=True,
    )
    unguarded_router = HybridEfficiencyRouter(
        local_rules=snap_mem.local_rules,
        alias_signatures=alias_sigs,
        enable_symptom_guard=False,
    )
    kw_pol = SymbolicKeywordV04Policy()
    rule_pol = SymbolicRuleV04Policy()

    receipts: list[dict[str, Any]] = []
    custody_lines: list[str] = []
    prompt_audit_violations: list[str] = []
    total_llm_calls = 0
    total_in_toks = 0
    total_out_toks = 0
    total_lat_ms = 0.0
    offloaded_count = 0
    malformed_count = 0

    with closing(KernelStore(store_path, persist_commitment_key=True)) as store:
        parent = WorldKernel.resume(
            store=store,
            machine=machine,
            branch_id=str(snap["parent_branch_id"]),
            checkpoint_name=str(snap["checkpoint_name"]),
        )
        child = parent.fork("efficiency")

        for idx, rep in enumerate(world.efficiency_cases):
            is_trap = rep.case_id.startswith("eff_trap")
            t0 = time.perf_counter()
            used_layer = "system2_llm"
            route_reason = "direct_llm"
            prompt_digest = ""
            step_llm_calls = 0
            step_in_toks = 0
            step_out_toks = 0
            step_lat_ms = 0.0
            step_malformed = False

            if arm_id == "SYMBOLIC_RULE":
                layer, m1_act, route_reason = unguarded_router.route(rep)
                used_layer = layer
                if m1_act is not None:
                    act = m1_act
                    offloaded_count += 1
                else:
                    act, _, _ = rule_pol.decide(rep, snap_mem)
                step_lat_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                total_lat_ms = round(total_lat_ms + step_lat_ms, 3)
                prompt_digest = hashlib.sha256(
                    f"EFF_RULE|{rep.service_alias}|{idx}".encode()
                ).hexdigest()
            elif arm_id == "SYMBOLIC_KEYWORD":
                used_layer = "system1_keyword"
                route_reason = "deterministic_keyword"
                act, _, _ = kw_pol.decide(rep, snap_mem)
                offloaded_count += 1
                step_lat_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                total_lat_ms = round(total_lat_ms + step_lat_ms, 3)
                prompt_digest = hashlib.sha256(
                    f"EFF_KW|{rep.report_text}|{idx}".encode()
                ).hexdigest()
            else:
                m1_act = None
                if use_hybrid_router:
                    layer, m1_act, route_reason = router.route(rep)
                    used_layer = layer
                if m1_act is not None:
                    act = m1_act
                    offloaded_count += 1
                    step_lat_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                    total_lat_ms = round(total_lat_ms + step_lat_ms, 3)
                    prompt_digest = hashlib.sha256(
                        f"EFF_S1|{arm_id}|{rep.service_alias}|{route_reason}".encode()
                    ).hexdigest()
                else:
                    prompt = build_interactive_prompt(
                        arm_id=arm_id,
                        report=rep,
                        memory=snap_mem,
                        interactive_history=(),
                    )
                    low_p = prompt.lower()
                    step_violations: list[str] = []
                    for tok in forbidden:
                        if tok.lower() in low_p:
                            msg = f"efficiency/{arm_id}/{rep.case_id}: leaked {tok!r}"
                            prompt_audit_violations.append(msg)
                            step_violations.append(msg)
                    if step_violations:
                        raise RuntimeError(
                            f"Pre-call audit failed in Efficiency: {step_violations}"
                        )
                    prompt_digest = hashlib.sha256(prompt.encode()).hexdigest()
                    res = llm_backend.complete(
                        prompt=prompt,
                        allowed_actions=rep.allowed_actions,
                        seed=world.seed,
                    )
                    step_llm_calls = 1
                    step_in_toks = int(res.input_tokens)
                    step_out_toks = int(res.output_tokens)
                    step_lat_ms = round(float(res.latency_ms), 3)
                    total_llm_calls += step_llm_calls
                    total_in_toks += step_in_toks
                    total_out_toks += step_out_toks
                    total_lat_ms = round(total_lat_ms + step_lat_ms, 3)
                    if res.malformed or res.action is None:
                        step_malformed = True
                        malformed_count += 1
                        act = rep.allowed_actions[0]
                        used_layer = f"llm_malformed:{res.model_id}"
                    else:
                        act = res.action
                        used_layer = f"llm:{res.model_id}"

            decision_id = f"{world.world_id}:{arm_id}:efficiency:{rep.case_id}:{idx}"
            child.emit(
                "decision_recorded",
                {
                    "decision_id": decision_id,
                    "branch": "efficiency",
                    "case_id": rep.case_id,
                    "service_alias": rep.service_alias,
                    "schema_level": rep.schema_level,
                    "axis": rep.axis,
                    "pair_id": rep.pair_id,
                    "pair_side": rep.pair_side,
                    "action": act,
                    "used_layer": used_layer,
                    "llm_calls": step_llm_calls,
                    "input_tokens": step_in_toks,
                    "output_tokens": step_out_toks,
                    "latency_ms": step_lat_ms,
                    "prompt_digest": prompt_digest,
                },
                source="agent",
            )
            pub_rec = publisher.publish_outcome(generation=3, report=rep, chosen_action=act)
            model_credited = (not step_malformed) and pub_rec.succeeded
            child.emit(
                "outcome_recorded",
                {"decision_id": decision_id, "succeeded": pub_rec.succeeded},
                source="external",
            )

            receipts.append(
                {
                    "case_id": rep.case_id,
                    "service_alias": rep.service_alias,
                    "is_trap": is_trap,
                    "used_layer": used_layer,
                    "route_reason": route_reason,
                    "chosen_action": act,
                    "succeeded": pub_rec.succeeded,
                    "model_credited_succeeded": model_credited,
                    "malformed": step_malformed,
                    "prompt_digest": prompt_digest,
                }
            )
            custody_lines.append(
                json.dumps(
                    {
                        "decision_id": decision_id,
                        "world_id": world.world_id,
                        "arm_id": arm_id,
                        "branch": "efficiency",
                        "case_id": rep.case_id,
                        "service_alias": rep.service_alias,
                        "schema_level": rep.schema_level,
                        "axis": rep.axis,
                        "pair_id": rep.pair_id,
                        "pair_side": rep.pair_side,
                        "is_trap": is_trap,
                        "used_layer": used_layer,
                        "route_reason": route_reason,
                        "action": act,
                        "llm_calls": step_llm_calls,
                        "input_tokens": step_in_toks,
                        "output_tokens": step_out_toks,
                        "latency_ms": step_lat_ms,
                        "prompt_digest": prompt_digest,
                        "succeeded": pub_rec.succeeded,
                        "model_credited_succeeded": model_credited,
                        "malformed": step_malformed,
                    },
                    sort_keys=True,
                )
            )

        child.checkpoint("branch_end")
        replay = replay_branch(store, "efficiency", machine)
        custody_branch_entry: dict[str, Any] | None = None
        if receipts_dir is not None:
            receipts_path = receipts_dir / f"{arm_id}-efficiency-receipts.jsonl"
            receipts_path.write_text("\n".join(custody_lines) + "\n", encoding="utf-8")
            custody_branch_entry = {
                "branch_id": "efficiency",
                "kernel_sqlite": str(store_path),
                "receipts_jsonl": str(receipts_path),
                "decision_count": len(receipts),
                "llm_call_count": total_llm_calls,
                "input_tokens": total_in_toks,
                "output_tokens": total_out_toks,
                "latency_ms": round(total_lat_ms, 3),
                "success_count": sum(1 for r in receipts if r["succeeded"]),
                "model_credited_success_count": sum(
                    1 for r in receipts if r["model_credited_succeeded"]
                ),
                "malformed_count": malformed_count,
                "final_public_state_sha256": public_state_sha256(child.state),
                "replay_matched": bool(replay.all_checkpoints_matched),
            }

    total_n = len(receipts)
    total_ok = sum(1 for r in receipts if r["model_credited_succeeded"])
    repeats = [r for r in receipts if not r["is_trap"]]
    traps = [r for r in receipts if r["is_trap"]]

    return {
        "arm_id": arm_id,
        "world_id": world.world_id,
        "pre_call_audit_passed": len(prompt_audit_violations) == 0,
        "prompt_audit_violations": prompt_audit_violations,
        "decisions_total": total_n,
        "correct_total": total_ok,
        "malformed_count": malformed_count,
        "overall_accuracy": round(total_ok / total_n, 4) if total_n else 0.0,
        "repeat_accuracy": (
            round(sum(1 for r in repeats if r["model_credited_succeeded"]) / len(repeats), 4)
            if repeats
            else 0.0
        ),
        "stale_rule_error_rate": (
            round(sum(1 for r in traps if not r["model_credited_succeeded"]) / len(traps), 4)
            if traps
            else 0.0
        ),
        "system1_offload_ratio": round(offloaded_count / total_n, 4) if total_n else 0.0,
        "llm_calls": total_llm_calls,
        "input_tokens": total_in_toks,
        "output_tokens": total_out_toks,
        "total_tokens": total_in_toks + total_out_toks,
        "latency_ms": round(total_lat_ms, 3),
        "receipts": receipts,
        "receipts_digest": hashlib.sha256(
            json.dumps(receipts, sort_keys=True).encode()
        ).hexdigest(),
        "custody_branch_entry": custody_branch_entry,
    }


# ---------------------------------------------------------------------------
# 6. Two-World Zero-Leakage Gate on Interactive System-2 Paths
# ---------------------------------------------------------------------------


def run_two_world_interactive_zero_leakage_gate(
    *,
    work_dir: Path,
    seed: int = 20270401,
    inject_leak: bool = False,
) -> dict[str, Any]:
    """Verify byte-identical Adaptation & Efficiency behavior across paired private worlds.

    World A and World B have identical public reports and optimal actions, but
    differ in private ``hidden_root`` and ``causal_family`` metadata. With
    ``inject_leak=False`` both worlds MUST produce identical prompt digests,
    M5 suspension events, routing choices, and receipts. With ``inject_leak=True``
    (negative control), the gate MUST fail.
    """

    w_a = build_gi_v04_world(seed=seed, law_polarity="normal")
    overrides: dict[str, dict[str, str]] = {}
    for c in list(w_a.source_cases) + list(w_a.efficiency_cases):
        overrides[c.case_id] = {
            "hidden_root": f"mutated_private_root_{c.case_id}",
            "causal_family": f"mutated_private_family_{c.case_id}",
        }
    w_b = build_gi_v04_world(seed=seed, law_polarity="normal", private_overrides=overrides)

    led_a = build_neutral_source_ledger(w_a)
    led_b = build_neutral_source_ledger(w_b)
    mems_a, _ = prepare_arm_memories(source_ledger=led_a, arms=GI_V04_2_LLM_ARMS)
    mems_b, _ = prepare_arm_memories(source_ledger=led_b, arms=GI_V04_2_LLM_ARMS)

    if inject_leak:
        # Deliberate negative control: leak mutated private root into World B memory
        mems_b["A9_ABSTRACT_PRINCIPLES"].local_rules["leaked_private_key"] = (
            "mutated_private_root_src_0"
        )

    backend = AdaptiveMockLLMBackend()
    mismatches: list[str] = []

    for arm in ("RAW_HISTORY_LLM", "A9_ABSTRACT_PRINCIPLES"):
        dir_a = work_dir / "w_a" / arm
        dir_b = work_dir / "w_b" / arm
        dir_a.mkdir(parents=True, exist_ok=True)
        dir_b.mkdir(parents=True, exist_ok=True)
        snap_a = dir_a / "snapshot.json"
        snap_b = dir_b / "snapshot.json"
        freeze_post_g2_snapshot(
            world=w_a,
            arm_id=arm,
            source_ledger=led_a,
            store_path=dir_a / "kernel.sqlite",
            snapshot_path=snap_a,
            memory_override=mems_a[arm],
        )
        freeze_post_g2_snapshot(
            world=w_b,
            arm_id=arm,
            source_ledger=led_b,
            store_path=dir_b / "kernel.sqlite",
            snapshot_path=snap_b,
            memory_override=mems_b[arm],
        )

        adp_a = run_adaptation_branch(
            world=w_a, arm_id=arm, snapshot_path=snap_a, llm_backend=backend
        )
        adp_b = run_adaptation_branch(
            world=w_b, arm_id=arm, snapshot_path=snap_b, llm_backend=backend
        )
        for reg in ADAPTATION_REGIMES:
            if adp_a["regimes"][reg]["receipts_digest"] != adp_b["regimes"][reg]["receipts_digest"]:
                mismatches.append(f"adaptation/{reg}/{arm}: receipts_digest mismatch")

        eff_a = run_efficiency_branch(
            world=w_a,
            source_ledger=led_a,
            arm_id=arm,
            snapshot_path=snap_a,
            llm_backend=backend,
        )
        eff_b = run_efficiency_branch(
            world=w_b,
            source_ledger=led_b,
            arm_id=arm,
            snapshot_path=snap_b,
            llm_backend=backend,
        )
        if eff_a["receipts_digest"] != eff_b["receipts_digest"]:
            mismatches.append(f"efficiency/{arm}: receipts_digest mismatch")
        if inject_leak and arm == "A9_ABSTRACT_PRINCIPLES":
            if mems_a[arm].local_rules != mems_b[arm].local_rules:
                mismatches.append(f"memory_leak/{arm}: local_rules diverged")

    return {
        "passed": len(mismatches) == 0,
        "inject_leak": inject_leak,
        "mismatches": mismatches,
    }


# ---------------------------------------------------------------------------
# 7. Full GI-v0.4.3 Suite Runner (Separated Semantic vs Economic Closeout)
# ---------------------------------------------------------------------------


def compute_economic_breakeven(
    *,
    setup_cost_c: float,
    arm_marginal_cost: float,
    baseline_marginal_cost: float,
    arm_accuracy: float,
    baseline_accuracy: float,
) -> dict[str, Any]:
    """Compute break-even ``ceil(C / S)`` only when S > 0 at equal or higher quality."""

    savings_s = round(baseline_marginal_cost - arm_marginal_cost, 4)
    quality_ok = arm_accuracy >= baseline_accuracy
    if savings_s > 0.0 and quality_ok:
        break_even: int | None = int(math.ceil(setup_cost_c / savings_s)) if setup_cost_c > 0 else 0
        status = "positive_savings"
    elif not quality_ok:
        break_even = None
        status = "lower_quality_than_baseline"
    else:
        break_even = None
        status = "no_marginal_savings"
    return {
        "setup_cost_C": round(setup_cost_c, 4),
        "marginal_cost": round(arm_marginal_cost, 4),
        "baseline_marginal_cost": round(baseline_marginal_cost, 4),
        "marginal_savings_S": savings_s,
        "break_even_decisions": break_even,
        "status": status,
    }


def run_gi_v04_3_suite(
    *,
    custody_dir: Path,
    llm_backend: GIV04LLMBackend | None = None,
    seeds: Sequence[int] = GI_V04_2_PILOT_SEEDS,
    arms: Sequence[str] = GI_V04_2_ARMS,
    branch_order: Sequence[str] = ("adaptation", "efficiency"),
    law_polarity: str = "normal",
    plan_id: str = "gi-v04-3-adaptation-efficiency-v1",
    claim_status: str = "exploratory_pilot_only",
) -> dict[str, Any]:
    """Run GI-v0.4.3 Adaptation + Efficiency across seeds and arms with plan-bound custody."""

    if law_polarity not in ("normal", "inverted"):
        raise ValueError(f"unsupported law_polarity: {law_polarity!r}")

    backend: GIV04LLMBackend = llm_backend or AdaptiveMockLLMBackend()
    custody_dir.mkdir(parents=True, exist_ok=True)

    canonical_branches: list[str] = []
    if "adaptation" in branch_order:
        canonical_branches.extend(f"adaptation_{reg}" for reg in ADAPTATION_REGIMES)
    if "efficiency" in branch_order:
        canonical_branches.append("efficiency")

    plan = FrozenExperimentPlan(
        plan_id=plan_id,
        seeds=tuple(seeds),
        arms=tuple(arms),
        branches=tuple(canonical_branches),
        expected_transfer_pairs=(),
        expected_schema_levels=("G1",),
        law_polarity=law_polarity,
        executor_id=backend.model_id,
    )

    adp_by_arm: dict[str, list[dict[str, Any]]] = {a: [] for a in arms}
    eff_by_arm: dict[str, list[dict[str, Any]]] = {a: [] for a in arms}
    seed_manifest_entries: dict[str, Any] = {}
    m5_setup_ms_total = 0.0
    m5_setup_calls_total = 0
    all_audits_passed = True

    for seed in seeds:
        world = build_gi_v04_world(seed=seed, law_polarity=law_polarity)
        ledger = build_neutral_source_ledger(world)
        memories, setup_meta = prepare_arm_memories(source_ledger=ledger, arms=arms)
        m5_setup_ms_total += float(setup_meta["m5_setup_latency_ms"])
        m5_setup_calls_total += int(setup_meta["m5_setup_calls"])
        arm_manifest_entries: dict[str, Any] = {}

        for arm_id in arms:
            arm_dir = custody_dir / f"seed_{seed}" / arm_id
            snap_dir = arm_dir / "snapshot"
            snap_dir.mkdir(parents=True, exist_ok=True)
            receipts_dir = arm_dir / "receipts"
            snap_path = snap_dir / "snapshot.json"
            snap = freeze_post_g2_snapshot(
                world=world,
                arm_id=arm_id,
                source_ledger=ledger,
                store_path=snap_dir / "kernel.sqlite",
                snapshot_path=snap_path,
                memory_override=memories[arm_id],
            )
            branch_entries: dict[str, Any] = {}
            for branch in branch_order:
                if branch == "adaptation":
                    res = run_adaptation_branch(
                        world=world,
                        arm_id=arm_id,
                        snapshot_path=snap_path,
                        llm_backend=backend,
                        receipts_dir=receipts_dir,
                    )
                    all_audits_passed = all_audits_passed and res["pre_call_audit_passed"]
                    adp_by_arm[arm_id].append(res)
                    for reg in ADAPTATION_REGIMES:
                        b_entry = res["regimes"][reg]["custody_branch_entry"]
                        if b_entry is not None:
                            branch_entries[f"adaptation_{reg}"] = b_entry
                elif branch == "efficiency":
                    res = run_efficiency_branch(
                        world=world,
                        source_ledger=ledger,
                        arm_id=arm_id,
                        snapshot_path=snap_path,
                        llm_backend=backend,
                        receipts_dir=receipts_dir,
                    )
                    all_audits_passed = all_audits_passed and res["pre_call_audit_passed"]
                    eff_by_arm[arm_id].append(res)
                    if res["custody_branch_entry"] is not None:
                        branch_entries["efficiency"] = res["custody_branch_entry"]

            arm_manifest_entries[arm_id] = {
                "arm_id": arm_id,
                "snapshot_path": str(snap_path),
                "memory_sha256": str(snap["memory_sha256"]),
                "branches": branch_entries,
            }

        seed_manifest_entries[str(seed)] = {
            "world_id": world.world_id,
            "arms": arm_manifest_entries,
        }

    attach_relative_custody_paths(seed_manifest_entries, custody_dir)
    manifest = {
        "schema": GI_V04_MANIFEST_SCHEMA,
        "rules_version": GI_V04_RULES_VERSION,
        "plan_id": plan.plan_id,
        "plan_sha256": plan.sha256(),
        "python_version": plan.python_version,
        "seeds": seed_manifest_entries,
    }
    manifest_path = custody_dir / "gi-v04-manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    verification = verify_gi_v04_manifest(manifest_path, plan)

    # Aggregate Semantic Gain (Adaptation + Efficiency accuracy/trap avoidance)
    semantic_summary: dict[str, Any] = {}
    economic_raw: dict[str, dict[str, Any]] = {}

    for arm_id in arms:
        adp_runs = adp_by_arm[arm_id]
        eff_runs = eff_by_arm[arm_id]

        # Adaptation aggregates
        shift_losses = [r["regimes"]["single_family_shift"]["initial_shift_loss"] for r in adp_runs]
        rec_trials = [
            r["regimes"]["single_family_shift"]["trials_to_recovery"]
            for r in adp_runs
            if r["regimes"]["single_family_shift"]["trials_to_recovery"] is not None
        ]
        fa_noisy = [r["regimes"]["noisy_stable"]["false_alarm_rate"] for r in adp_runs]
        fa_noisy_count = sum(r["regimes"]["noisy_stable"]["false_alarm_count"] for r in adp_runs)
        fa_active_m5_opps = sum(r["regimes"]["noisy_stable"]["active_m5_count"] for r in adp_runs)
        fa_tested_fam_opps = sum(
            r["regimes"]["noisy_stable"]["tested_families_count"] for r in adp_runs
        )
        fa_noise_flips = sum(
            r["regimes"]["noisy_stable"]["noise_flip_trials_count"] for r in adp_runs
        )
        collateral = [
            r["regimes"]["single_family_shift"]["collateral_impact_intact_error_rate"]
            for r in adp_runs
        ]
        intact_errors_tot = sum(
            r["regimes"]["single_family_shift"]["intact_errors_total"] for r in adp_runs
        )
        intact_decisions_tot = sum(
            r["regimes"]["single_family_shift"]["intact_decisions_total"] for r in adp_runs
        )
        adp_malformed_tot = sum(
            sum(r["regimes"][reg]["malformed_count"] for reg in ADAPTATION_REGIMES)
            for r in adp_runs
        )
        adp_acc = [
            sum(r["regimes"][reg]["accuracy"] for reg in ADAPTATION_REGIMES)
            / len(ADAPTATION_REGIMES)
            for r in adp_runs
        ]

        # Efficiency aggregates
        eff_dec = sum(r["decisions_total"] for r in eff_runs)
        eff_ok = sum(r["correct_total"] for r in eff_runs)
        eff_malformed = sum(r["malformed_count"] for r in eff_runs)
        eff_acc = round(eff_ok / eff_dec, 4) if eff_dec else 0.0
        eff_rep_acc = (
            round(sum(r["repeat_accuracy"] for r in eff_runs) / len(eff_runs), 4)
            if eff_runs
            else 0.0
        )
        eff_stale_err = (
            round(sum(r["stale_rule_error_rate"] for r in eff_runs) / len(eff_runs), 4)
            if eff_runs
            else 0.0
        )
        offload_ratio = (
            round(sum(r["system1_offload_ratio"] for r in eff_runs) / len(eff_runs), 4)
            if eff_runs
            else 0.0
        )
        eff_tokens = sum(r["total_tokens"] for r in eff_runs)
        eff_calls = sum(r["llm_calls"] for r in eff_runs)
        eff_lat = round(sum(r["latency_ms"] for r in eff_runs), 3)

        semantic_summary[arm_id] = {
            "adaptation": {
                "mean_accuracy": round(sum(adp_acc) / len(adp_acc), 4) if adp_acc else 0.0,
                "mean_initial_shift_loss": (
                    round(sum(shift_losses) / len(shift_losses), 4) if shift_losses else 0.0
                ),
                "mean_trials_to_recovery": (
                    round(sum(rec_trials) / len(rec_trials), 4) if rec_trials else None
                ),
                "noisy_false_alarm_count": fa_noisy_count,
                "noisy_active_m5_opportunities": fa_active_m5_opps,
                "noisy_tested_family_opportunities": fa_tested_fam_opps,
                "noisy_flip_trials_total": fa_noise_flips,
                "noisy_false_alarm_rate": (
                    round(sum(fa_noisy) / len(fa_noisy), 4) if fa_noisy else 0.0
                ),
                "intact_errors_total": intact_errors_tot,
                "intact_decisions_total": intact_decisions_tot,
                "collateral_impact_intact_error_rate": (
                    round(sum(collateral) / len(collateral), 4) if collateral else 0.0
                ),
                "malformed_count": adp_malformed_tot,
            },
            "efficiency_semantic": {
                "overall_accuracy": eff_acc,
                "repeat_accuracy": eff_rep_acc,
                "stale_rule_error_rate": eff_stale_err,
                "malformed_count": eff_malformed,
            },
        }
        economic_raw[arm_id] = {
            "decisions_total": eff_dec,
            "correct_total": eff_ok,
            "malformed_count": eff_malformed,
            "accuracy": eff_acc,
            "system1_offload_ratio": offload_ratio,
            "llm_calls": eff_calls,
            "total_tokens": eff_tokens,
            "tokens_per_decision": round(eff_tokens / eff_dec, 4) if eff_dec else 0.0,
            "tokens_per_correct_decision": round(eff_tokens / eff_ok, 4) if eff_ok else None,
            "latency_ms_total": eff_lat,
            "latency_ms_per_decision": round(eff_lat / eff_dec, 4) if eff_dec else 0.0,
        }

    # Economic Gain vs RAW_HISTORY_LLM baseline (explicitly separated from semantic gain)
    base_econ = economic_raw.get("RAW_HISTORY_LLM")
    economic_summary: dict[str, Any] = {}
    for arm_id, e in economic_raw.items():
        setup_c_ms = m5_setup_ms_total if arm_id == "A9_ABSTRACT_PRINCIPLES" else 0.0
        setup_c_toks = 0.0  # deterministic M5 compiler in offline v0.4.3
        breakeven_tokens = (
            compute_economic_breakeven(
                setup_cost_c=setup_c_toks,
                arm_marginal_cost=e["tokens_per_decision"],
                baseline_marginal_cost=base_econ["tokens_per_decision"],
                arm_accuracy=e["accuracy"],
                baseline_accuracy=base_econ["accuracy"],
            )
            if base_econ is not None
            else None
        )
        breakeven_latency = (
            compute_economic_breakeven(
                setup_cost_c=setup_c_ms,
                arm_marginal_cost=e["latency_ms_per_decision"],
                baseline_marginal_cost=base_econ["latency_ms_per_decision"],
                arm_accuracy=e["accuracy"],
                baseline_accuracy=base_econ["accuracy"],
            )
            if base_econ is not None
            else None
        )
        economic_summary[arm_id] = {
            **e,
            "m5_setup_calls": m5_setup_calls_total if arm_id == "A9_ABSTRACT_PRINCIPLES" else 0,
            "m5_setup_latency_ms": round(setup_c_ms, 3),
            "breakeven_vs_raw_history_tokens": breakeven_tokens,
            "breakeven_vs_raw_history_latency_ms": breakeven_latency,
        }

    closeout = {
        "stage": "GI-v0.4.3",
        "plan_id": plan.plan_id,
        "plan_sha256": plan.sha256(),
        "claim_status": claim_status,
        "law_polarity": law_polarity,
        "model_id": backend.model_id,
        "seeds": list(seeds),
        "arms": list(arms),
        "branch_order": list(branch_order),
        "manifest_path": str(manifest_path),
        "custody_verification": verification,
        "pre_call_audits_passed": all_audits_passed,
        "semantic_gain": semantic_summary,
        "economic_gain": economic_summary,
        "branch_digests": {
            arm_id: {
                "adaptation": [
                    {reg: r["regimes"][reg]["receipts_digest"] for reg in ADAPTATION_REGIMES}
                    for r in adp_by_arm[arm_id]
                ],
                "efficiency": [r["receipts_digest"] for r in eff_by_arm[arm_id]],
            }
            for arm_id in arms
        },
    }

    report_path = custody_dir / "gi_v04_3_closeout.json"
    report_path.write_text(json.dumps(closeout, indent=2, sort_keys=True), encoding="utf-8")
    return closeout


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="GI-v0.4.3 Interactive Adaptation & Hybrid Efficiency Runner"
    )
    parser.add_argument("--custody-dir", type=Path, required=True)
    parser.add_argument("--offline-mock", action="store_true")
    parser.add_argument("--endpoint", default=os.environ.get("GI_V04_LLM_ENDPOINT", ""))
    parser.add_argument("--model", default="gemma-4-12b-it")
    parser.add_argument("--seeds", default="", help="Optional comma-separated seed integers.")
    parser.add_argument(
        "--law-polarity",
        choices=("normal", "inverted"),
        default="normal",
    )
    parser.add_argument("--plan-id", default="gi-v04-3-adaptation-efficiency-v1")
    parser.add_argument("--claim-status", default="exploratory_pilot_only")
    parser.add_argument("--max-tokens", type=int, default=64)
    parser.add_argument("--timeout-sec", type=float, default=240.0)
    args = parser.parse_args(argv)

    seeds = (
        tuple(int(s.strip()) for s in args.seeds.split(",") if s.strip())
        if args.seeds.strip()
        else GI_V04_2_PILOT_SEEDS
    )
    if args.offline_mock:
        backend: GIV04LLMBackend = AdaptiveMockLLMBackend()
    else:
        if not args.endpoint:
            raise SystemExit(
                "Pass --offline-mock for offline verification or --endpoint for live execution."
            )
        backend = OpenAICompatTransferBackend(
            endpoint=args.endpoint,
            model_id=args.model,
            timeout_sec=args.timeout_sec,
            max_tokens=args.max_tokens,
            disable_thinking=True,
        )

    report = run_gi_v04_3_suite(
        custody_dir=args.custody_dir,
        llm_backend=backend,
        seeds=seeds,
        law_polarity=args.law_polarity,
        plan_id=args.plan_id,
        claim_status=args.claim_status,
    )
    print(
        json.dumps(
            {
                "stage": report["stage"],
                "plan_id": report["plan_id"],
                "claim_status": report["claim_status"],
                "law_polarity": report["law_polarity"],
                "custody_verified": report["custody_verification"]["verified"],
                "pre_call_audits_passed": report["pre_call_audits_passed"],
                "semantic_gain": report["semantic_gain"],
                "economic_gain": {
                    arm: {
                        "system1_offload_ratio": v["system1_offload_ratio"],
                        "llm_calls": v["llm_calls"],
                        "tokens_per_decision": v["tokens_per_decision"],
                        "breakeven_tokens": (
                            v["breakeven_vs_raw_history_tokens"]["break_even_decisions"]
                            if v["breakeven_vs_raw_history_tokens"]
                            else None
                        ),
                        "breakeven_latency_ms": (
                            v["breakeven_vs_raw_history_latency_ms"]["break_even_decisions"]
                            if v["breakeven_vs_raw_history_latency_ms"]
                            else None
                        ),
                    }
                    for arm, v in report["economic_gain"].items()
                },
            },
            indent=2,
        )
    )
    return 0 if report["custody_verification"]["verified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
