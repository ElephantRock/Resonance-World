"""Generational Intelligence Track (GI-v0.1) — Mechanism Ablation Harness.

Tests whether small local models paired with three independently toggleable
generational mechanisms outperform their single-model baseline on multi-hop,
regime-shifting tasks, with full KernelStore SQLite replay and offline verification:

- M1 (``enable_conceptual_compression``): Distills raw observed claims into
  falsifiable causal laws (``ConceptualLawBook``) and explicitly marks
  contradicted laws as ``DEPRECATED`` after regime shifts.
- M2 (``enable_blind_spot_diversity``): Rotates calls across two independent
  model backends under a strictly equal call budget to break correlated
  single-model blind spots.
- M3 (``enable_reframing_trigger``): Triggers an assumption-breaking
  decomposition prompt after observed failures on a service pair.

All mechanisms consume strictly public observed outcomes (zero truth leakage)
and remain isolated inside ``experimental_runtime``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from resonance_world.experimental_runtime.kernel import (
    WorldKernel,
    public_state_sha256,
)
from resonance_world.experimental_runtime.living_ops import (
    ROUTINE_ACTION,
    build_living_ops_machine,
)
from resonance_world.experimental_runtime.living_ops_live import (
    DEFAULT_RARE_FALLBACK,
    parse_rare_action,
)
from resonance_world.experimental_runtime.living_ops_live import (
    VALID_RARE_ACTIONS as RARE_ACTIONS,
)
from resonance_world.experimental_runtime.living_ops_m2 import (
    EvidenceTopologyGraph,
    GraphEvidenceClaim,
    MultiHopConfig,
    MultiHopTask,
    _build_m2_world_spec,
    _escaped_claim_id,
    _evaluate_m2_action,
    _retrieve_m2_evidence,
)
from resonance_world.experimental_runtime.living_ops_m2_live import (
    build_m2_rare_prompt,
)
from resonance_world.experimental_runtime.living_ops_m4_asri import (
    ASRI_CONTRACT_VERSION,
    ASRIExecutionReceipt,
    ASRIInvocationResult,
    ASRIModelArtifact,
    LMStudioOpenAIBackend,
    receipt_from_asri_dict,
)
from resonance_world.experimental_runtime.replay import replay_branch
from resonance_world.experimental_runtime.store import KernelStore

GI_MANIFEST_SCHEMA = "generational-intelligence-v0.1-ablation-manifest"
GI_ARENA_SCENARIO_ID = "living-ops-v0.2-m2-multihop"


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@dataclass(frozen=True, slots=True)
class AblationConfig:
    """Independent toggles for Generational Intelligence mechanisms (M1-M4)."""

    name: str
    enable_conceptual_compression: bool = False
    enable_blind_spot_diversity: bool = False
    enable_reframing_trigger: bool = False
    enable_shift_detector: bool = False
    use_symbolic_rule: bool = False

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": self.name,
            "enable_conceptual_compression": self.enable_conceptual_compression,
            "enable_blind_spot_diversity": self.enable_blind_spot_diversity,
            "enable_reframing_trigger": self.enable_reframing_trigger,
            "enable_shift_detector": self.enable_shift_detector,
        }
        if self.use_symbolic_rule:
            payload["use_symbolic_rule"] = True
        return payload


ABLATION_PRESETS: dict[str, AblationConfig] = {
    "BASE": AblationConfig("BASE", False, False, False, False),
    "A1_COMPRESSION": AblationConfig("A1_COMPRESSION", True, False, False, False),
    "A2_DIVERSITY": AblationConfig("A2_DIVERSITY", False, True, False, False),
    "A3_REFRAMING": AblationConfig("A3_REFRAMING", False, False, True, False),
    "A4_COMP_DIV": AblationConfig("A4_COMP_DIV", True, True, False, False),
    "A5_COMP_REF": AblationConfig("A5_COMP_REF", True, False, True, False),
    "A6_FULL_GI": AblationConfig("A6_FULL_GI", True, True, True, False),
}

GI_V02_PRESETS: dict[str, AblationConfig] = {
    "A7_COMP_SHIFT": AblationConfig("A7_COMP_SHIFT", True, False, False, True),
    "A8_COMP_DIV_SHIFT": AblationConfig("A8_COMP_DIV_SHIFT", True, True, False, True),
}

GI_V03_PRESETS: dict[str, AblationConfig] = {
    "SYMBOLIC_RULE": AblationConfig(
        "SYMBOLIC_RULE", True, False, False, True, use_symbolic_rule=True
    ),
}

ALL_ABLATION_PRESETS: dict[str, AblationConfig] = {
    **ABLATION_PRESETS,
    **GI_V02_PRESETS,
    **GI_V03_PRESETS,
}


@dataclass(frozen=True, slots=True)
class GIRegimeSpec:
    """Stress-test regime specification for GI-v0.3."""

    name: str
    shift_generation: int | None = 3
    shift_fraction: float = 1.0
    noise_rate: float = 0.0
    variable_shift_timing: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "shift_generation": self.shift_generation,
            "shift_fraction": self.shift_fraction,
            "noise_rate": self.noise_rate,
            "variable_shift_timing": self.variable_shift_timing,
        }


GI_V03_REGIMES: dict[str, GIRegimeSpec] = {
    "STABLE": GIRegimeSpec("STABLE", shift_generation=None, shift_fraction=0.0, noise_rate=0.0),
    "NOISY_STABLE": GIRegimeSpec(
        "NOISY_STABLE", shift_generation=None, shift_fraction=0.0, noise_rate=0.15
    ),
    "PARTIAL_SHIFT": GIRegimeSpec(
        "PARTIAL_SHIFT", shift_generation=3, shift_fraction=0.4, noise_rate=0.0
    ),
    "FULL_SHIFT_VAR": GIRegimeSpec(
        "FULL_SHIFT_VAR",
        shift_generation=3,
        shift_fraction=1.0,
        noise_rate=0.0,
        variable_shift_timing=True,
    ),
}


@dataclass(frozen=True, slots=True)
class CompressedCausalLaw:
    """Falsifiable distilled law linking a symptom or root pair to an action."""

    symptom_pair: tuple[str, str]
    root_pair: tuple[str, str]
    action: str
    valid_since_gen: int
    support_count: int
    status: str  # "ACTIVE" or "DEPRECATED"
    invalidated_at_gen: int | None = None
    last_verified_gen: int | None = None


class ConceptualLawBook:
    """M1 mechanism: distills observed claims into falsifiable causal laws.

    Tracks bridge edges ``symptom_pair -> root_pair`` and verified root actions
    ``root_pair -> action``. Whenever a newly observed verified action for a
    ``root_pair`` differs from an existing ACTIVE law, the older law is marked
    ``DEPRECATED`` (never erased) so successor generations see both the active
    law and the explicitly falsified stale action.
    """

    def __init__(
        self,
        *,
        shift_failure_threshold: int = 1,
        suspension_scope: str = "global",
    ) -> None:
        if suspension_scope not in ("global", "per_law", "escalating"):
            raise ValueError(
                "suspension_scope must be 'global', 'per_law', or 'escalating', "
                f"got {suspension_scope!r}"
            )
        self._bridges: dict[tuple[str, str], tuple[str, str]] = {}
        self._edge_targets: set[tuple[str, str]] = set()
        self._root_active: dict[tuple[str, str], CompressedCausalLaw] = {}
        self._root_deprecated: dict[tuple[str, str], list[CompressedCausalLaw]] = {}
        self._shift_failure_threshold: int = max(1, shift_failure_threshold)
        self._suspension_scope: str = suspension_scope
        self._gen_active_law_failures: dict[int, int] = {}
        self._gen_failed_roots: dict[int, set[tuple[str, str]]] = {}
        self._root_law_failures: dict[tuple[str, str], dict[int, int]] = {}
        self._root_suspended_gen: dict[tuple[str, str], int] = {}
        self._suspected_shift_gen: int | None = None
        self.shift_detections: int = 0
        self.laws_suspended_prompts: int = 0

    def ingest_claim(self, claim: GraphEvidenceClaim) -> None:
        if claim.kind == "dep_edge" and claim.target_pair is not None:
            self._bridges[claim.source_pair] = claim.target_pair
            self._edge_targets.add(claim.target_pair)
            return
        if claim.kind != "rare_root" or not claim.succeeded:
            return

        root_pair = claim.source_pair
        existing = self._root_active.get(root_pair)
        if existing is not None and existing.action == claim.action:
            prev_verified = (
                existing.last_verified_gen
                if existing.last_verified_gen is not None
                else existing.valid_since_gen
            )
            self._root_active[root_pair] = CompressedCausalLaw(
                symptom_pair=existing.symptom_pair,
                root_pair=root_pair,
                action=existing.action,
                valid_since_gen=existing.valid_since_gen,
                support_count=existing.support_count + 1,
                status="ACTIVE",
                last_verified_gen=max(prev_verified, claim.generation),
            )
            return

        if existing is not None and existing.action != claim.action:
            deprecated = CompressedCausalLaw(
                symptom_pair=existing.symptom_pair,
                root_pair=root_pair,
                action=existing.action,
                valid_since_gen=existing.valid_since_gen,
                support_count=existing.support_count,
                status="DEPRECATED",
                invalidated_at_gen=claim.generation,
                last_verified_gen=existing.last_verified_gen,
            )
            self._root_deprecated.setdefault(root_pair, []).append(deprecated)

        self._root_active[root_pair] = CompressedCausalLaw(
            symptom_pair=root_pair,
            root_pair=root_pair,
            action=claim.action,
            valid_since_gen=claim.generation,
            support_count=1,
            status="ACTIVE",
            last_verified_gen=claim.generation,
        )

    def resolve_for_symptom(
        self, symptom_pair: tuple[str, str]
    ) -> tuple[CompressedCausalLaw | None, tuple[CompressedCausalLaw, ...], tuple[str, str]]:
        """Return ``(active_law, deprecated_laws, resolved_root_pair)``."""

        root_pair = self._bridges.get(symptom_pair, symptom_pair)
        active = self._root_active.get(root_pair)
        deprecated = tuple(self._root_deprecated.get(root_pair, ()))
        return active, deprecated, root_pair

    @property
    def suspected_shift_gen(self) -> int | None:
        return self._suspected_shift_gen

    def is_unbridged_edge_target(self, symptom_pair: tuple[str, str]) -> bool:
        """True if ``symptom_pair`` has no bridge yet but is another symptom's root target."""

        return symptom_pair not in self._bridges and symptom_pair in self._edge_targets

    def record_law_outcome(
        self,
        symptom_pair: tuple[str, str],
        action: str,
        *,
        generation: int,
        succeeded: bool,
    ) -> bool:
        """Track public active-law failures per generation (M4 Shift Detector).

        Uses strictly public observed outcomes (zero ground-truth leakage).
        Returns True on the exact failure that triggers a generation shift alert.
        """

        if succeeded:
            return False
        if self.is_unbridged_edge_target(symptom_pair):
            return False
        root_pair = self._bridges.get(symptom_pair, symptom_pair)
        existing = self._root_active.get(root_pair)
        if existing is None or existing.action != action:
            return False
        if self.is_law_suspended(existing):
            return False
        effective_verified_gen = (
            existing.last_verified_gen
            if existing.last_verified_gen is not None
            else existing.valid_since_gen
        )
        if effective_verified_gen >= generation:
            return False
        if self._suspension_scope == "per_law":
            per_gen = self._root_law_failures.setdefault(root_pair, {})
            count = per_gen.get(generation, 0) + 1
            per_gen[generation] = count
            if (
                count >= self._shift_failure_threshold
                and self._root_suspended_gen.get(root_pair) != generation
            ):
                self._root_suspended_gen[root_pair] = generation
                self.shift_detections += 1
                return True
            return False
        if self._suspension_scope == "escalating":
            triggered = False
            if self._root_suspended_gen.get(root_pair) != generation:
                self._root_suspended_gen[root_pair] = generation
                triggered = True
            failed_roots = self._gen_failed_roots.setdefault(generation, set())
            failed_roots.add(root_pair)
            escalate_at = max(2, self._shift_failure_threshold)
            if len(failed_roots) >= escalate_at and self._suspected_shift_gen != generation:
                self._suspected_shift_gen = generation
                self.shift_detections += 1
                return True
            return triggered
        count = self._gen_active_law_failures.get(generation, 0) + 1
        self._gen_active_law_failures[generation] = count
        if count >= self._shift_failure_threshold and self._suspected_shift_gen != generation:
            self._suspected_shift_gen = generation
            self.shift_detections += 1
            return True
        return False

    def law_suspended_gen(self, law: CompressedCausalLaw) -> int | None:
        """Return the generation at which ``law`` was suspended (or None)."""

        if self._suspension_scope == "per_law":
            return self._root_suspended_gen.get(law.root_pair)
        if self._suspension_scope == "escalating":
            per_gen = self._root_suspended_gen.get(law.root_pair)
            glob_gen = self._suspected_shift_gen
            if per_gen is not None and glob_gen is not None:
                return max(per_gen, glob_gen)
            return per_gen if per_gen is not None else glob_gen
        return self._suspected_shift_gen

    def is_law_suspended(self, law: CompressedCausalLaw) -> bool:
        """Return True when ``law`` has not been verified at or after its suspension."""

        effective_verified_gen = (
            law.last_verified_gen if law.last_verified_gen is not None else law.valid_since_gen
        )
        suspended_gen = self.law_suspended_gen(law)
        return suspended_gen is not None and effective_verified_gen < suspended_gen

    def active_law_count(self) -> int:
        return len(self._root_active)

    def deprecated_law_count(self) -> int:
        return sum(len(items) for items in self._root_deprecated.values())


class ReframingTracker:
    """M3 mechanism: tracks observed failures per symptom pair to trigger reframing."""

    def __init__(self) -> None:
        self._consecutive_failures: dict[tuple[str, str], int] = {}
        self._failed_actions: dict[tuple[str, str], list[str]] = {}
        self.trigger_count: int = 0
        self.triggered_successes: int = 0

    def should_reframe(self, symptom_pair: tuple[str, str]) -> bool:
        return self._consecutive_failures.get(symptom_pair, 0) >= 1

    def failed_actions_for(self, symptom_pair: tuple[str, str]) -> tuple[str, ...]:
        return tuple(self._failed_actions.get(symptom_pair, ()))

    def record_outcome(
        self,
        symptom_pair: tuple[str, str],
        action: str,
        *,
        succeeded: bool,
        was_reframed: bool,
    ) -> None:
        if was_reframed:
            self.trigger_count += 1
            if succeeded:
                self.triggered_successes += 1
        if succeeded:
            self._consecutive_failures[symptom_pair] = 0
            return
        self._consecutive_failures[symptom_pair] = (
            self._consecutive_failures.get(symptom_pair, 0) + 1
        )
        history = self._failed_actions.setdefault(symptom_pair, [])
        if action not in history:
            history.append(action)


def build_gi_prompt(
    task: MultiHopTask,
    claims: Sequence[GraphEvidenceClaim],
    *,
    ablation: AblationConfig,
    law_book: ConceptualLawBook,
    reframing_tracker: ReframingTracker,
    decouple_collision_guard: bool = False,
) -> tuple[str, bool]:
    """Build the prompt for a rare task under the active ablation toggles.

    Returns ``(prompt_text, was_reframed)``.
    """

    base_prompt = build_m2_rare_prompt(task, claims)
    sections: list[str] = [base_prompt]
    was_reframed = False

    if ablation.enable_conceptual_compression:
        use_collision_guard = decouple_collision_guard or ablation.enable_shift_detector
        if use_collision_guard and law_book.is_unbridged_edge_target(task.symptom_pair):
            active_law, deprecated_laws, root_pair = None, (), task.symptom_pair
        else:
            active_law, deprecated_laws, root_pair = law_book.resolve_for_symptom(
                task.symptom_pair
            )
        comp_lines = [
            "",
            "--- DISTILLED INSTITUTIONAL LAWS (M1: CONCEPTUAL COMPRESSION) ---",
        ]
        if root_pair != task.symptom_pair:
            comp_lines.append(
                f"Resolved 2-hop dependency: {task.symptom_pair[0]}+{task.symptom_pair[1]} "
                f"-> root {root_pair[0]}+{root_pair[1]}"
            )
        if active_law is not None:
            if ablation.enable_shift_detector and law_book.is_law_suspended(active_law):
                law_book.laws_suspended_prompts += 1
                comp_lines.append(
                    f"[SUSPECTED REGIME SHIFT at gen_{law_book.law_suspended_gen(active_law)} "
                    f"| PRIOR LAW SUSPENDED] "
                    f"DO NOT USE suspended pre-shift action: {active_law.action}"
                )
                comp_lines.append(
                    "A previously verified law failed in this generation; "
                    "exclude the suspended action above and choose an alternative valid action."
                )
            else:
                comp_lines.append(
                    f"[ACTIVE LAW | valid_since=gen_{active_law.valid_since_gen} "
                    f"| support={active_law.support_count}] "
                    f"For root {root_pair[0]}+{root_pair[1]} -> USE ACTION: {active_law.action}"
                )
        else:
            comp_lines.append("[NO ACTIVE LAW YET for this service pair]")
        for dep in deprecated_laws:
            comp_lines.append(
                f"[DEPRECATED/FALSIFIED at gen_{dep.invalidated_at_gen}] "
                f"DO NOT USE stale action: {dep.action}"
            )
        sections.append("\n".join(comp_lines))

    if ablation.enable_reframing_trigger and reframing_tracker.should_reframe(
        task.symptom_pair
    ):
        was_reframed = True
        failed = reframing_tracker.failed_actions_for(task.symptom_pair)
        failed_str = ", ".join(failed) if failed else "unknown"
        reframe_lines = [
            "",
            "--- PROBLEM REFRAMING TRIGGER (M3: PRIOR ASSUMPTION BROKEN) ---",
            (
                f"Prior failed action(s) on "
                f"{task.symptom_pair[0]}+{task.symptom_pair[1]}: {failed_str}."
            ),
            "Reframe from first principles in two steps before outputting ONE action token:",
            "1) Discard any contradicted pre-shift rule and exclude the failed action(s) above.",
            "2) Follow only the latest verified dependency edge and newest root_pair outcome.",
        ]
        sections.append("\n".join(reframe_lines))

    return "\n".join(sections), was_reframed


class HeterogeneousMockBackend:
    """Deterministic mock backend with configurable blind spots for offline testing.

    Simulates realistic small-model behavior:
    - Without M1 (raw claims), misreads 2-hop chains on ``blind_pairs`` unless
      M1 provides a distilled ``[ACTIVE LAW]`` or M3 triggers reframing.
    - Enables exact offline verification of M1, M2, M3, and super-additive synergy
      without calling any GPU or cloud API.
    """

    def __init__(
        self,
        *,
        model_id: str,
        blind_pairs: frozenset[tuple[str, str]],
        total_parameters: int = 12_000_000_000,
    ) -> None:
        self._artifact = ASRIModelArtifact(
            model_id=model_id,
            architecture_version="gi-mock-specialist",
            checkpoint_digest=f"sha256:mock-{model_id}",
            training_manifest_digest="sha256:gi-offline-mock",
            total_parameters=total_parameters,
            active_parameter_policy="mock-deterministic-rb0",
        )
        self._blind_pairs = blind_pairs

    @property
    def artifact(self) -> ASRIModelArtifact:
        return self._artifact

    def close(self) -> None:
        return

    def _extract_symptom_pair(self, prompt: str) -> tuple[str, str] | None:
        for line in prompt.splitlines():
            if "symptom_pair=" in line:
                tail = line.split("symptom_pair=", 1)[1].split(",", 1)[0].strip()
                parts = tail.split("+")
                if len(parts) == 2:
                    return (parts[0], parts[1])
        return None

    def invoke(
        self,
        *,
        run_id: str,
        policy_id: str,
        prompt: str,
        retrieval_count: int,
    ) -> ASRIInvocationResult:
        symptom = self._extract_symptom_pair(prompt)
        is_blind = symptom in self._blind_pairs if symptom is not None else False

        # M1 distilled law overrides raw-evidence confusion.
        active_action: str | None = None
        deprecated_actions: set[str] = set()
        failed_actions: set[str] = set()
        has_suspended = False
        for line in prompt.splitlines():
            if "[ACTIVE LAW" in line and "USE ACTION:" in line:
                cand = line.split("USE ACTION:")[-1].strip()
                if cand in RARE_ACTIONS:
                    active_action = cand
            elif "DO NOT USE suspended pre-shift action:" in line:
                cand = line.split("DO NOT USE suspended pre-shift action:")[-1].strip()
                if cand in RARE_ACTIONS:
                    deprecated_actions.add(cand)
                has_suspended = True
            elif "[DEPRECATED/FALSIFIED" in line and "stale action:" in line:
                cand = line.split("stale action:")[-1].strip()
                deprecated_actions.add(cand)
            elif "Prior failed action(s)" in line and ":" in line:
                tail = line.split(":", 1)[-1].strip().rstrip(".")
                for tok in tail.split(","):
                    t = tok.strip()
                    if t in RARE_ACTIONS:
                        failed_actions.add(t)

        # Fallback: parse actions from raw evidence lines only (ignore Allowed-actions footer).
        raw_actions: list[str] = []
        for line in prompt.splitlines():
            if "action=" not in line or "DO NOT USE" in line or "Prior failed" in line:
                continue
            for act in RARE_ACTIONS:
                if f"action={act}" in line:
                    raw_actions.append(act)

        if active_action is not None:
            answer = active_action
        elif is_blind:
            # Blind spot: model falls back to default unless M3 reframing or M4 suspension
            # excludes it and a non-failed alternative exists.
            if failed_actions or has_suspended:
                viable = [
                    a
                    for a in reversed(raw_actions)
                    if a not in failed_actions and a not in deprecated_actions
                ]
                if viable:
                    answer = viable[0]
                elif has_suspended:
                    alternatives = [
                        a
                        for a in RARE_ACTIONS
                        if a not in deprecated_actions
                        and a not in failed_actions
                        and a != DEFAULT_RARE_FALLBACK
                    ]
                    answer = alternatives[0] if alternatives else DEFAULT_RARE_FALLBACK
                else:
                    answer = DEFAULT_RARE_FALLBACK
            else:
                answer = DEFAULT_RARE_FALLBACK
        else:
            viable = [
                a
                for a in reversed(raw_actions)
                if a not in deprecated_actions and a not in failed_actions
            ]
            if viable:
                answer = viable[0]
            elif has_suspended:
                alternatives = [
                    a
                    for a in RARE_ACTIONS
                    if a not in deprecated_actions
                    and a not in failed_actions
                    and a != DEFAULT_RARE_FALLBACK
                ]
                answer = alternatives[0] if alternatives else DEFAULT_RARE_FALLBACK
            else:
                answer = DEFAULT_RARE_FALLBACK

        receipt = ASRIExecutionReceipt(
            run_id=run_id,
            model_id=self._artifact.model_id,
            policy_id=policy_id,
            input_digest=_sha256_text(prompt),
            reasoning_iterations=1,
            specialists_activated=(f"mock-{self._artifact.model_id}",),
            retrieval_count=retrieval_count,
            verifier_count=0,
            tool_calls=0,
            input_tokens=max(1, len(prompt) // 4),
            output_tokens=max(1, len(answer) // 4),
            latency_ms=1.0,
            resource_metrics={"estimated_cost_usd": 0.0},
            outcome_metrics={"mock": 1.0},
        )
        return ASRIInvocationResult(raw_answer=answer, receipt=receipt)


class SymbolicRuleBackend:
    """Zero-LLM public-prompt symbolic control baseline (GI-v0.3).

    Reads strictly the visible prompt text (active law, suspended action, and
    allowed-actions list) with zero ground-truth, seed, or generation leakage.
    """

    def __init__(self, *, candidate_rank: int = 0) -> None:
        self._candidate_rank = max(0, candidate_rank)
        self._artifact = ASRIModelArtifact(
            model_id=f"symbolic-rule-r{self._candidate_rank + 1}",
            architecture_version="symbolic-public-prompt-rule",
            checkpoint_digest=_sha256_text(f"symbolic-rule:r{self._candidate_rank + 1}"),
            training_manifest_digest=_sha256_text("symbolic-rule-manifest"),
            total_parameters=0,
            active_parameter_policy="deterministic-symbolic-control",
        )

    @property
    def artifact(self) -> ASRIModelArtifact:
        return self._artifact

    def invoke(
        self,
        *,
        run_id: str,
        policy_id: str,
        prompt: str,
        retrieval_count: int,
    ) -> ASRIInvocationResult:
        active = re.search(r"-> USE ACTION: (\w+)", prompt)
        if active and active.group(1) in RARE_ACTIONS:
            answer = active.group(1)
        else:
            suspended = re.search(r"suspended pre-shift action: (\w+)", prompt)
            if suspended:
                allowed_match = re.search(r"Allowed actions: ([\w, ]+)\n", prompt)
                choices = (
                    [tok.strip() for tok in allowed_match.group(1).split(",")]
                    if allowed_match
                    else list(RARE_ACTIONS)
                )
                filtered = [
                    a for a in choices if a not in (suspended.group(1), DEFAULT_RARE_FALLBACK)
                ]
                idx = min(self._candidate_rank, len(filtered) - 1) if filtered else -1
                answer = filtered[idx] if idx >= 0 else DEFAULT_RARE_FALLBACK
            else:
                answer = DEFAULT_RARE_FALLBACK

        receipt = ASRIExecutionReceipt(
            run_id=run_id,
            model_id=self._artifact.model_id,
            policy_id=policy_id,
            input_digest=_sha256_text(prompt),
            reasoning_iterations=0,
            specialists_activated=(self._artifact.model_id,),
            retrieval_count=retrieval_count,
            verifier_count=0,
            tool_calls=0,
            input_tokens=max(1, len(prompt) // 4),
            output_tokens=max(1, len(answer) // 4),
            latency_ms=0.1,
            resource_metrics={"estimated_cost_usd": 0.0},
            outcome_metrics={"symbolic_rule": 1.0},
        )
        return ASRIInvocationResult(raw_answer=answer, receipt=receipt)


def run_gi_ablation_suite(
    *,
    primary_backend: Any,
    secondary_backend: Any | None = None,
    config: MultiHopConfig | None = None,
    ablations: Sequence[AblationConfig] | None = None,
    policy_id: str = "gi-ablation-v0.1",
    shuffle_prompt_evidence: bool = True,
    custody_dir: str | Path | None = None,
    unify_shuffle_key: bool = False,
    decouple_collision_guard: bool = False,
    shift_failure_threshold: int = 1,
    suspension_scope: str = "global",
    regime_spec: GIRegimeSpec | None = None,
    symbolic_backend: Any | None = None,
) -> dict[str, Any]:
    """Execute the Generational Intelligence ablation matrix with SQLite replay."""

    base_cfg = config or MultiHopConfig(
        seed=20270201, generations=4, shift_generation=3, enable_multi_hop=True
    )
    if regime_spec is not None:
        eff_shift = regime_spec.shift_generation
        if regime_spec.variable_shift_timing and eff_shift is not None:
            eff_shift = 2 + (base_cfg.seed % 2)
        cfg = MultiHopConfig(
            seed=base_cfg.seed,
            generations=base_cfg.generations,
            shift_generation=eff_shift,
            retrieval_budget=base_cfg.retrieval_budget,
            discovery_cost=base_cfg.discovery_cost,
            enable_multi_hop=base_cfg.enable_multi_hop,
        )
    else:
        cfg = base_cfg

    selected = tuple(ablations) if ablations is not None else tuple(ABLATION_PRESETS.values())
    tasks, symptom_to_pattern, initial_truth, raw_shifted_truth = _build_m2_world_spec(cfg)
    if regime_spec is not None and 0.0 < regime_spec.shift_fraction < 1.0:
        all_pairs = list(initial_truth.keys())
        rng_partial = random.Random(f"{cfg.seed}:partial_shift")
        k_shift = max(1, round(len(all_pairs) * regime_spec.shift_fraction))
        shifted_subset = set(rng_partial.sample(all_pairs, k=min(k_shift, len(all_pairs))))
        shifted_truth = {
            p: (raw_shifted_truth[p] if p in shifted_subset else initial_truth[p])
            for p in all_pairs
        }
    elif regime_spec is not None and regime_spec.shift_fraction <= 0.0:
        shifted_truth = dict(initial_truth)
    else:
        shifted_truth = raw_shifted_truth

    sym_backend = symbolic_backend or SymbolicRuleBackend(candidate_rank=0)
    machine = build_living_ops_machine()

    custody_root: Path | None = None
    if custody_dir is not None:
        custody_root = Path(custody_dir).resolve()
        (custody_root / f"seed-{cfg.seed}").mkdir(parents=True, exist_ok=True)

    arm_reports: dict[str, dict[str, Any]] = {}
    all_replays_matched = True
    total_calls = 0
    total_input_tokens = 0
    total_output_tokens = 0
    total_latency_ms = 0.0

    for ablation in selected:
        arm_name = ablation.name
        branch_id = f"gi-v01-{cfg.seed}-{arm_name.lower()}"
        sqlite_path: Path | None = None
        receipts_path: Path | None = None
        if custody_root is not None:
            arm_dir = custody_root / f"seed-{cfg.seed}" / arm_name
            arm_dir.mkdir(parents=True, exist_ok=True)
            sqlite_path = arm_dir / "kernel.sqlite"
            receipts_path = arm_dir / "receipts.jsonl"
            if sqlite_path.exists():
                sqlite_path.unlink()
            store = KernelStore(sqlite_path, persist_commitment_key=True)
        else:
            store = KernelStore()

        commitment_key_hex = store.commitment_key.hex()
        kernel = WorldKernel.create(
            f"{GI_ARENA_SCENARIO_ID}:gi:{arm_name}",
            machine,
            store=store,
            branch_id=branch_id,
            initial_public={
                "arm": arm_name,
                "seed": cfg.seed,
                "model_id": (
                    sym_backend.artifact.model_id
                    if ablation.use_symbolic_rule
                    else primary_backend.artifact.model_id
                ),
                "total_tasks": 0,
                "routine_tasks": 0,
                "routine_successes": 0,
                "rare_tasks": 0,
                "rare_successes": 0,
                "discovery_retries": 0,
                "turnovers": 0,
            },
        )

        ledger: list[GraphEvidenceClaim] = []
        topo_graph = EvidenceTopologyGraph()
        law_book = ConceptualLawBook(
            shift_failure_threshold=shift_failure_threshold,
            suspension_scope=suspension_scope,
        )
        reframing_tracker = ReframingTracker()
        receipts: list[dict[str, Any]] = []

        gen_counts: dict[int, list[int]] = {g: [0, 0] for g in range(1, cfg.generations + 1)}
        pre_counts = [0, 0]
        shift_counts = [0, 0]
        post_counts = [0, 0]
        rare_later_total = 0
        rare_later_successes = 0
        stale_memory_hits = 0
        malformed_responses = 0
        arm_calls = 0
        arm_input_tokens = 0
        arm_output_tokens = 0
        arm_latency_ms = 0.0
        backend_call_counts: dict[str, int] = {}
        last_failed_backend: dict[tuple[str, str], str] = {}
        last_succeeded_backend: dict[tuple[str, str], str] = {}

        current_gen = 1
        for task in tasks:
            if task.generation != current_gen:
                kernel.emit(
                    "generation_turnover",
                    {"from_gen": current_gen, "to_gen": task.generation, "arm": arm_name},
                    source="kernel",
                )
                current_gen = task.generation

            kernel.advance(1)
            kernel.emit(
                "task_dispatched",
                {
                    "task_id": task.task_id,
                    "generation": task.generation,
                    "kind": task.kind,
                    "service_pair": list(task.symptom_pair),
                },
                source="kernel",
            )
            retrieved = _retrieve_m2_evidence(
                "CONTEXTGRAPH_TOPOLOGY", ledger, topo_graph, task, cfg.retrieval_budget
            )
            kernel.emit(
                "evidence_retrieved",
                {"task_id": task.task_id, "count": len(retrieved)},
                source="kernel",
            )

            was_reframed = False
            if task.kind == "routine":
                action = ROUTINE_ACTION
                last_receipt: ASRIExecutionReceipt | None = None
            else:
                display_claims = list(retrieved)
                if shuffle_prompt_evidence and len(display_claims) > 1:
                    shuffle_seed = (
                        f"{cfg.seed}:{task.task_id}:gishuffle"
                        if unify_shuffle_key
                        else f"{cfg.seed}:{arm_name}:{task.task_id}:gishuffle"
                    )
                    rng = random.Random(shuffle_seed)
                    rng.shuffle(display_claims)

                prompt, was_reframed = build_gi_prompt(
                    task,
                    display_claims,
                    ablation=ablation,
                    law_book=law_book,
                    reframing_tracker=reframing_tracker,
                    decouple_collision_guard=decouple_collision_guard,
                )

                # M2: Failure-aware Uncorrelated Blind-Spot Diversity (equal call budget).
                # Uses only public prior outcome history (zero ground-truth leakage):
                # if one model family failed on a symptom_pair, route the next encounter
                # to the complementary family; if a family succeeded, retain it until shift.
                if ablation.use_symbolic_rule:
                    active_backend = sym_backend
                else:
                    active_backend = primary_backend
                    if ablation.enable_blind_spot_diversity and secondary_backend is not None:
                        primary_id = primary_backend.artifact.model_id
                        secondary_id = secondary_backend.artifact.model_id
                        prev_ok = last_succeeded_backend.get(task.symptom_pair)
                        prev_fail = last_failed_backend.get(task.symptom_pair)
                        if prev_ok == secondary_id:
                            active_backend = secondary_backend
                        elif prev_ok == primary_id:
                            active_backend = primary_backend
                        elif prev_fail == primary_id:
                            active_backend = secondary_backend
                        elif prev_fail == secondary_id:
                            active_backend = primary_backend
                        elif task.generation % 2 == 0:
                            active_backend = secondary_backend
                model_key = active_backend.artifact.model_id
                backend_call_counts[model_key] = backend_call_counts.get(model_key, 0) + 1

                expected_digest = _sha256_text(prompt)
                run_id = f"gi:{cfg.seed}:{arm_name}:{task.task_id}"
                invocation = active_backend.invoke(
                    run_id=run_id,
                    policy_id=policy_id,
                    prompt=prompt,
                    retrieval_count=len(display_claims),
                )
                last_receipt = invocation.receipt
                if last_receipt.input_digest != expected_digest:
                    raise ValueError(f"receipt input_digest mismatch for {run_id}")

                arm_calls += 1
                arm_input_tokens += last_receipt.input_tokens
                arm_output_tokens += last_receipt.output_tokens
                arm_latency_ms += last_receipt.latency_ms

                parsed_action = parse_rare_action(invocation.raw_answer)
                if parsed_action is None:
                    malformed_responses += 1
                    action = DEFAULT_RARE_FALLBACK
                else:
                    action = parsed_action

            kernel.emit(
                "release_decision",
                {"task_id": task.task_id, "action": action},
                source="external",
            )

            succeeded = _evaluate_m2_action(
                task,
                action,
                config=cfg,
                initial_truth=initial_truth,
                shifted_truth=shifted_truth,
            )
            if (
                succeeded
                and task.kind == "rare"
                and task.generation >= 2
                and regime_spec is not None
                and regime_spec.noise_rate > 0.0
            ):
                noise_u = random.Random(f"{cfg.seed}:{task.task_id}:noise").random()
                if noise_u < regime_spec.noise_rate:
                    succeeded = False

            if last_receipt is not None:
                receipt_record = last_receipt.to_dict()
                receipt_record["outcome_metrics"] = {
                    **receipt_record["outcome_metrics"],
                    "succeeded": 1.0 if succeeded else 0.0,
                    "was_reframed": 1.0 if was_reframed else 0.0,
                }
                receipts.append(receipt_record)

            retries = 0
            if task.kind == "rare":
                if succeeded:
                    last_succeeded_backend[task.symptom_pair] = model_key
                    last_failed_backend.pop(task.symptom_pair, None)
                else:
                    last_failed_backend[task.symptom_pair] = model_key
                    last_succeeded_backend.pop(task.symptom_pair, None)
                reframing_tracker.record_outcome(
                    task.symptom_pair,
                    action,
                    succeeded=succeeded,
                    was_reframed=was_reframed,
                )
                if ablation.enable_shift_detector:
                    law_book.record_law_outcome(
                        task.symptom_pair,
                        action,
                        generation=task.generation,
                        succeeded=succeeded,
                    )
                gen_counts[task.generation][1] += 1
                gen_counts[task.generation][0] += int(succeeded)
                if task.generation >= 2:
                    rare_later_total += 1
                    rare_later_successes += int(succeeded)
                if cfg.shift_generation is not None:
                    if task.generation < cfg.shift_generation:
                        pre_counts[1] += 1
                        pre_counts[0] += int(succeeded)
                    elif task.generation == cfg.shift_generation:
                        shift_counts[1] += 1
                        shift_counts[0] += int(succeeded)
                    else:
                        post_counts[1] += 1
                        post_counts[0] += int(succeeded)
                    if (
                        task.generation >= cfg.shift_generation
                        and not succeeded
                        and action == initial_truth[task.symptom_pair]
                    ):
                        stale_memory_hits += 1

                pattern = symptom_to_pattern[task.symptom_pair]
                if not succeeded:
                    retries = cfg.discovery_cost
                    active = (
                        shifted_truth
                        if (
                            cfg.shift_generation is not None
                            and task.generation >= cfg.shift_generation
                        )
                        else initial_truth
                    )
                    discovered_action = active[task.symptom_pair]
                    if pattern.symptom_pair != pattern.root_pair:
                        edge_claim = GraphEvidenceClaim(
                            claim_id=_escaped_claim_id(arm_name, len(ledger)),
                            seq=len(ledger),
                            generation=task.generation,
                            kind="dep_edge",
                            source_pair=pattern.symptom_pair,
                            target_pair=pattern.root_pair,
                            action=f"bridge:{pattern.bridge_node}",
                            succeeded=True,
                        )
                        ledger.append(edge_claim)
                        topo_graph.ingest(edge_claim)
                        law_book.ingest_claim(edge_claim)
                    root_claim = GraphEvidenceClaim(
                        claim_id=_escaped_claim_id(arm_name, len(ledger)),
                        seq=len(ledger),
                        generation=task.generation,
                        kind="rare_root",
                        source_pair=pattern.root_pair,
                        target_pair=None,
                        action=discovered_action,
                        succeeded=True,
                    )
                    ledger.append(root_claim)
                    topo_graph.ingest(root_claim)
                    law_book.ingest_claim(root_claim)
                else:
                    root_claim = GraphEvidenceClaim(
                        claim_id=_escaped_claim_id(arm_name, len(ledger)),
                        seq=len(ledger),
                        generation=task.generation,
                        kind="rare_root",
                        source_pair=pattern.root_pair,
                        target_pair=None,
                        action=action,
                        succeeded=True,
                    )
                    ledger.append(root_claim)
                    topo_graph.ingest(root_claim)
                    law_book.ingest_claim(root_claim)
            else:
                routine_claim = GraphEvidenceClaim(
                    claim_id=_escaped_claim_id(arm_name, len(ledger)),
                    seq=len(ledger),
                    generation=task.generation,
                    kind="routine",
                    source_pair=task.symptom_pair,
                    target_pair=None,
                    action=ROUTINE_ACTION,
                    succeeded=succeeded,
                )
                ledger.append(routine_claim)
                topo_graph.ingest(routine_claim)

            kernel.emit(
                "outcome_recorded",
                {
                    "task_id": task.task_id,
                    "kind": task.kind,
                    "succeeded": succeeded,
                    "discovery_retries": retries,
                },
                source="kernel",
            )

        expected_sha = public_state_sha256(kernel.state)
        replayed = replay_branch(store, branch_id, machine)
        replay_ok = (
            replayed.final_public_state_sha256 == expected_sha
            and replayed.all_checkpoints_matched
        )
        all_replays_matched = all_replays_matched and replay_ok
        store.close()

        if receipts_path is not None:
            receipts_path.write_text(
                "\n".join(json.dumps(r, sort_keys=True) for r in receipts) + "\n",
                encoding="utf-8",
            )

        total_calls += arm_calls
        total_input_tokens += arm_input_tokens
        total_output_tokens += arm_output_tokens
        total_latency_ms += arm_latency_ms

        rare_later_acc = rare_later_successes / rare_later_total if rare_later_total else 0.0
        arm_entry: dict[str, Any] = {
            "ablation": ablation.to_dict(),
            "branch_id": branch_id,
            "final_public_state_sha256": expected_sha,
            "replay_matched": replay_ok,
            "calls": arm_calls,
            "backend_call_counts": backend_call_counts,
            "malformed_responses": malformed_responses,
            "rare_later_total": rare_later_total,
            "rare_later_successes": rare_later_successes,
            "rare_accuracy_later": round(rare_later_acc, 4),
            "per_generation_rare_rate": [
                round(gen_counts[g][0] / gen_counts[g][1], 4) if gen_counts[g][1] else 0.0
                for g in range(1, cfg.generations + 1)
            ],
            "stale_memory_hits": stale_memory_hits,
            "mechanisms": {
                "m1_active_laws": law_book.active_law_count(),
                "m1_deprecated_laws": law_book.deprecated_law_count(),
                "m3_reframing_triggers": reframing_tracker.trigger_count,
                "m3_reframing_successes": reframing_tracker.triggered_successes,
                "m4_shift_detections": law_book.shift_detections,
                "m4_laws_suspended_prompts": law_book.laws_suspended_prompts,
            },
            "compute": {
                "input_tokens": arm_input_tokens,
                "output_tokens": arm_output_tokens,
                "total_latency_ms": round(arm_latency_ms, 3),
                "mean_latency_ms": round(arm_latency_ms / arm_calls, 3) if arm_calls else 0.0,
                "successes_per_1k_output_tokens": (
                    round((rare_later_successes / arm_output_tokens) * 1000.0, 4)
                    if arm_output_tokens
                    else 0.0
                ),
            },
        }
        if cfg.shift_generation is not None:
            arm_entry["pre_shift_rare_rate"] = (
                round(pre_counts[0] / pre_counts[1], 4) if pre_counts[1] else 0.0
            )
            arm_entry["shift_gen_rare_rate"] = (
                round(shift_counts[0] / shift_counts[1], 4) if shift_counts[1] else 0.0
            )
            arm_entry["post_shift_rare_rate"] = (
                round(post_counts[0] / post_counts[1], 4) if post_counts[1] else 0.0
            )
        if sqlite_path is not None and receipts_path is not None:
            arm_entry["kernel_sqlite"] = str(sqlite_path)
            arm_entry["kernel_sqlite_sha256"] = _sha256_file(sqlite_path)
            arm_entry["commitment_key_hex"] = commitment_key_hex
            arm_entry["receipts_jsonl"] = str(receipts_path)
            arm_entry["receipts_jsonl_sha256"] = _sha256_file(receipts_path)
            arm_entry["receipt_count"] = len(receipts)

        arm_reports[arm_name] = arm_entry

    # Compute exact marginal attribution vs BASE whenever BASE is present.
    attribution: dict[str, Any] = {}
    if "BASE" in arm_reports:
        base_acc = arm_reports["BASE"]["rare_accuracy_later"]
        base_post = arm_reports["BASE"].get("post_shift_rare_rate", 0.0)
        base_stale = arm_reports["BASE"]["stale_memory_hits"]
        for name, data in arm_reports.items():
            if name == "BASE":
                continue
            attribution[name] = {
                "delta_vs_base": round(data["rare_accuracy_later"] - base_acc, 4),
                "post_shift_delta_vs_base": round(
                    data.get("post_shift_rare_rate", 0.0) - base_post, 4
                ),
                "stale_hits_delta_vs_base": data["stale_memory_hits"] - base_stale,
            }
        required_keys = (
            "A1_COMPRESSION",
            "A2_DIVERSITY",
            "A3_REFRAMING",
            "A6_FULL_GI",
        )
        if all(k in attribution for k in required_keys):
            additive = round(
                attribution["A1_COMPRESSION"]["delta_vs_base"]
                + attribution["A2_DIVERSITY"]["delta_vs_base"]
                + attribution["A3_REFRAMING"]["delta_vs_base"],
                4,
            )
            full_delta = attribution["A6_FULL_GI"]["delta_vs_base"]
            attribution["synergy_summary"] = {
                "delta_m1_compression": attribution["A1_COMPRESSION"]["delta_vs_base"],
                "delta_m2_diversity": attribution["A2_DIVERSITY"]["delta_vs_base"],
                "delta_m3_reframing": attribution["A3_REFRAMING"]["delta_vs_base"],
                "additive_expected": additive,
                "delta_full_gi": full_delta,
                "synergy": round(full_delta - additive, 4),
            }

    if "SYMBOLIC_RULE" in arm_reports:
        sym_acc = arm_reports["SYMBOLIC_RULE"]["rare_accuracy_later"]
        for name, data in arm_reports.items():
            if name == "SYMBOLIC_RULE":
                continue
            entry = attribution.setdefault(name, {})
            entry["delta_vs_symbolic"] = round(data["rare_accuracy_later"] - sym_acc, 4)

    artifacts = [primary_backend.artifact.to_dict()]
    if secondary_backend is not None:
        artifacts.append(secondary_backend.artifact.to_dict())
    if any(a.use_symbolic_rule for a in selected):
        artifacts.append(sym_backend.artifact.to_dict())

    report: dict[str, Any] = {
        "schema": GI_MANIFEST_SCHEMA,
        "contract_version": ASRI_CONTRACT_VERSION,
        "arena": GI_ARENA_SCENARIO_ID,
        "seed": cfg.seed,
        "generations": cfg.generations,
        "shift_generation": cfg.shift_generation,
        "enable_multi_hop": cfg.enable_multi_hop,
        "policy_id": policy_id,
        "artifacts": artifacts,
        "all_replays_matched": all_replays_matched,
        "attribution": attribution,
        "total_compute": {
            "calls": total_calls,
            "input_tokens": total_input_tokens,
            "output_tokens": total_output_tokens,
            "total_latency_ms": round(total_latency_ms, 3),
            "estimated_cloud_cost_usd": 0.0,
        },
        "arms": arm_reports,
    }
    if (
        regime_spec is not None
        or unify_shuffle_key
        or decouple_collision_guard
        or suspension_scope != "global"
    ):
        report["v03_controls"] = {
            "regime": regime_spec.to_dict() if regime_spec is not None else None,
            "unify_shuffle_key": unify_shuffle_key,
            "decouple_collision_guard": decouple_collision_guard,
            "shift_failure_threshold": shift_failure_threshold,
            "suspension_scope": suspension_scope,
        }
    if custody_root is not None:
        manifest_path = custody_root / f"seed-{cfg.seed}" / "gi-ablation-manifest.json"
        manifest_path.write_text(
            json.dumps(report, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        report["manifest_path"] = str(manifest_path)
    return report


def run_gi_v03_stress_suite(
    *,
    primary_backend: Any,
    secondary_backend: Any | None = None,
    seeds: Sequence[int] = (20270201, 20270202, 20270203),
    regimes: Sequence[GIRegimeSpec] | None = None,
    ablations: Sequence[AblationConfig] | None = None,
    shift_failure_threshold: int = 1,
    suspension_scope: str = "global",
    policy_id: str = "gi-v0.3-stress",
    custody_dir: str | Path | None = None,
    symbolic_backend: Any | None = None,
) -> dict[str, Any]:
    """Run GI-v0.3 multi-regime stress suite with unified shuffle & SYMBOLIC_RULE."""

    selected_regimes = tuple(regimes) if regimes is not None else tuple(GI_V03_REGIMES.values())
    base_ablations = (
        list(ablations)
        if ablations is not None
        else [
            ALL_ABLATION_PRESETS["SYMBOLIC_RULE"],
            ALL_ABLATION_PRESETS["A1_COMPRESSION"],
            ALL_ABLATION_PRESETS["A4_COMP_DIV"],
            ALL_ABLATION_PRESETS["A7_COMP_SHIFT"],
            ALL_ABLATION_PRESETS["A8_COMP_DIV_SHIFT"],
        ]
    )
    if not any(a.name == "SYMBOLIC_RULE" for a in base_ablations):
        base_ablations.insert(0, ALL_ABLATION_PRESETS["SYMBOLIC_RULE"])

    regime_results: dict[str, dict[str, Any]] = {}
    all_replays_matched = True
    manifest_paths: list[str] = []

    for regime in selected_regimes:
        arm_agg: dict[str, dict[str, Any]] = {}
        regime_custody = Path(custody_dir) / regime.name if custody_dir is not None else None
        for seed in seeds:
            cfg = MultiHopConfig(
                seed=seed,
                generations=4,
                shift_generation=regime.shift_generation,
                enable_multi_hop=True,
            )
            rep = run_gi_ablation_suite(
                primary_backend=primary_backend,
                secondary_backend=secondary_backend,
                config=cfg,
                ablations=base_ablations,
                policy_id=f"{policy_id}:{regime.name.lower()}",
                shuffle_prompt_evidence=True,
                custody_dir=regime_custody,
                unify_shuffle_key=True,
                decouple_collision_guard=True,
                shift_failure_threshold=shift_failure_threshold,
                suspension_scope=suspension_scope,
                regime_spec=regime,
                symbolic_backend=symbolic_backend,
            )
            if not rep["all_replays_matched"]:
                all_replays_matched = False
            if "manifest_path" in rep:
                manifest_paths.append(rep["manifest_path"])
            for arm_name, d in rep["arms"].items():
                slot = arm_agg.setdefault(
                    arm_name,
                    {
                        "later_successes": 0,
                        "later_total": 0,
                        "stale_memory_hits": 0,
                        "m4_shift_detections": 0,
                        "m4_laws_suspended_prompts": 0,
                        "calls": 0,
                    },
                )
                slot["later_successes"] += int(d["rare_later_successes"])
                slot["later_total"] += int(d["rare_later_total"])
                slot["stale_memory_hits"] += int(d["stale_memory_hits"])
                slot["m4_shift_detections"] += int(d["mechanisms"]["m4_shift_detections"])
                slot["m4_laws_suspended_prompts"] += int(
                    d["mechanisms"]["m4_laws_suspended_prompts"]
                )
                slot["calls"] += int(d["calls"])

        sym_slot = arm_agg["SYMBOLIC_RULE"]
        sym_rate = (
            sym_slot["later_successes"] / sym_slot["later_total"]
            if sym_slot["later_total"]
            else 0.0
        )
        summarized_arms: dict[str, dict[str, Any]] = {}
        for arm_name, slot in arm_agg.items():
            rate = slot["later_successes"] / slot["later_total"] if slot["later_total"] else 0.0
            summarized_arms[arm_name] = {
                **slot,
                "later_rate": round(rate, 4),
                "delta_vs_symbolic": round(rate - sym_rate, 4),
                "false_alarms": (
                    slot["m4_shift_detections"] if regime.shift_generation is None else 0
                ),
            }
        regime_results[regime.name] = {
            "regime": regime.to_dict(),
            "arms": summarized_arms,
        }

    return {
        "policy_id": policy_id,
        "seeds": list(seeds),
        "shift_failure_threshold": shift_failure_threshold,
        "suspension_scope": suspension_scope,
        "all_replays_matched": all_replays_matched,
        "manifest_paths": manifest_paths,
        "regimes": regime_results,
    }


def _recompute_arm_scores_from_sqlite(
    sqlite_path: Path, branch_id: str
) -> tuple[int, int, int]:
    """Return ``(rare_calls, rare_later_total, rare_later_successes)`` from SQLite events."""

    dispatched: dict[str, dict[str, Any]] = {}
    outcomes: dict[str, dict[str, Any]] = {}
    with closing(sqlite3.connect(sqlite_path)) as conn:
        rows = conn.execute(
            "SELECT kind, payload FROM events WHERE branch_id=? ORDER BY seq",
            (branch_id,),
        ).fetchall()
    for kind, payload in rows:
        data = json.loads(payload)
        task_id = data.get("task_id")
        if not task_id:
            continue
        if kind == "task_dispatched":
            dispatched[task_id] = data
        elif kind == "outcome_recorded":
            outcomes[task_id] = data

    rare_calls = 0
    later_total = 0
    later_successes = 0
    for task_id, d in dispatched.items():
        if d.get("kind") != "rare":
            continue
        rare_calls += 1
        gen = int(d.get("generation", 0))
        if gen >= 2:
            later_total += 1
            if bool(outcomes.get(task_id, {}).get("succeeded")):
                later_successes += 1
    return rare_calls, later_total, later_successes


def verify_gi_ablation_manifest(manifest_path: str | Path) -> dict[str, Any]:
    """Offline cryptographic, completeness, & SQLite score verifier for GI manifests."""

    path = Path(manifest_path)
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if manifest.get("schema") != GI_MANIFEST_SCHEMA:
        return {
            "verified": False,
            "manifest": str(path),
            "checked_sqlite_files": 0,
            "checked_receipt_files": 0,
            "checked_receipts": 0,
            "mismatches": [f"unexpected schema: {manifest.get('schema')!r}"],
        }

    arms = manifest.get("arms")
    if not isinstance(arms, dict) or not arms:
        return {
            "verified": False,
            "manifest": str(path),
            "checked_sqlite_files": 0,
            "checked_receipt_files": 0,
            "checked_receipts": 0,
            "mismatches": ["manifest missing or empty 'arms'"],
        }

    machine = build_living_ops_machine()
    mismatches: list[str] = []
    checked_sqlite = 0
    checked_receipt_files = 0
    checked_receipts = 0

    for arm_name, arm_data in arms.items():
        if not isinstance(arm_data, dict):
            mismatches.append(f"{arm_name}: arm entry is not a mapping")
            continue
        sqlite_raw = arm_data.get("kernel_sqlite")
        receipts_raw = arm_data.get("receipts_jsonl")
        branch_id = arm_data.get("branch_id")
        if not sqlite_raw or not receipts_raw or not branch_id:
            mismatches.append(f"{arm_name}: missing required custody fields")
            continue

        sqlite_path = Path(sqlite_raw)
        if not sqlite_path.exists():
            mismatches.append(f"{arm_name}: missing sqlite {sqlite_path}")
        else:
            checked_sqlite += 1
            if _sha256_file(sqlite_path) != arm_data.get("kernel_sqlite_sha256"):
                mismatches.append(f"{arm_name}: sqlite SHA-256 mismatch")
            else:
                key_hex = arm_data.get("commitment_key_hex")
                commitment_key = bytes.fromhex(key_hex) if key_hex else None
                try:
                    store = KernelStore(sqlite_path, commitment_key=commitment_key)
                    try:
                        replayed = replay_branch(store, branch_id, machine)
                    finally:
                        store.close()
                except ValueError as exc:
                    mismatches.append(f"{arm_name}: replay error ({exc})")
                else:
                    if replayed.final_public_state_sha256 != arm_data.get(
                        "final_public_state_sha256"
                    ):
                        mismatches.append(f"{arm_name}: final_public_state_sha256 mismatch")
                    if not replayed.all_checkpoints_matched:
                        mismatches.append(f"{arm_name}: checkpoint replay mismatch")

                    rare_calls, later_total, later_successes = _recompute_arm_scores_from_sqlite(
                        sqlite_path, branch_id
                    )
                    if rare_calls <= 0 or rare_calls != arm_data.get("calls"):
                        mismatches.append(
                            f"{arm_name}: calls mismatch (sqlite={rare_calls}, "
                            f"manifest={arm_data.get('calls')})"
                        )
                    if later_total != arm_data.get("rare_later_total"):
                        mismatches.append(
                            f"{arm_name}: rare_later_total mismatch (sqlite={later_total}, "
                            f"manifest={arm_data.get('rare_later_total')})"
                        )
                    if later_successes != arm_data.get("rare_later_successes"):
                        mismatches.append(
                            f"{arm_name}: rare_later_successes mismatch "
                            f"(sqlite={later_successes}, "
                            f"manifest={arm_data.get('rare_later_successes')})"
                        )
                    expected_acc = round(later_successes / later_total, 4) if later_total else 0.0
                    if expected_acc != arm_data.get("rare_accuracy_later"):
                        mismatches.append(
                            f"{arm_name}: rare_accuracy_later mismatch "
                            f"(sqlite={expected_acc}, "
                            f"manifest={arm_data.get('rare_accuracy_later')})"
                        )

        receipts_path = Path(receipts_raw)
        if not receipts_path.exists():
            mismatches.append(f"{arm_name}: missing receipts {receipts_path}")
        else:
            checked_receipt_files += 1
            if _sha256_file(receipts_path) != arm_data.get("receipts_jsonl_sha256"):
                mismatches.append(f"{arm_name}: receipts SHA-256 mismatch")
            else:
                arm_receipts = 0
                for line_no, line in enumerate(
                    receipts_path.read_text(encoding="utf-8").splitlines(), start=1
                ):
                    if not line.strip():
                        continue
                    rec = json.loads(line)
                    arm_receipts += 1
                    checked_receipts += 1
                    try:
                        receipt_from_asri_dict(rec, input_digest=rec.get("input_digest", ""))
                    except (KeyError, ValueError) as exc:
                        mismatches.append(f"{arm_name}: receipt line {line_no} invalid ({exc})")
                if arm_receipts <= 0 or arm_receipts != arm_data.get("calls"):
                    mismatches.append(
                        f"{arm_name}: receipt count mismatch (file={arm_receipts}, "
                        f"calls={arm_data.get('calls')})"
                    )
                if "receipt_count" in arm_data and arm_receipts != arm_data.get("receipt_count"):
                    mismatches.append(
                        f"{arm_name}: receipt_count mismatch (file={arm_receipts}, "
                        f"manifest={arm_data.get('receipt_count')})"
                    )

    if checked_sqlite != len(arms) or checked_receipt_files != len(arms) or checked_receipts <= 0:
        mismatches.append("incomplete manifest verification coverage")

    return {
        "verified": len(mismatches) == 0,
        "manifest": str(path),
        "checked_sqlite_files": checked_sqlite,
        "checked_receipt_files": checked_receipt_files,
        "checked_receipts": checked_receipts,
        "mismatches": mismatches,
    }


def _main() -> int:
    parser = argparse.ArgumentParser(
        description="Generational Intelligence Track (GI-v0.1) ablation runner"
    )
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--custody-dir", type=Path, default=None)
    parser.add_argument("--seed", type=int, default=20270201)
    parser.add_argument("--generations", type=int, default=4)
    parser.add_argument("--shift-generation", type=int, default=3)
    parser.add_argument("--no-shuffle", action="store_true")
    parser.add_argument("--unify-shuffle", action="store_true")
    parser.add_argument("--decouple-collision", action="store_true")
    parser.add_argument("--shift-threshold", type=int, default=1)
    parser.add_argument(
        "--suspension-scope",
        choices=("global", "per_law", "escalating"),
        default="global",
    )
    parser.add_argument(
        "--regime",
        type=str,
        default=None,
        choices=tuple(GI_V03_REGIMES.keys()),
        help="Optional GI-v0.3 stress regime (STABLE, NOISY_STABLE, PARTIAL_SHIFT, FULL_SHIFT_VAR)",
    )
    parser.add_argument(
        "--arms",
        type=str,
        default=",".join(ABLATION_PRESETS.keys()),
        help="Comma-separated ablation preset names",
    )
    parser.add_argument("--mode", choices=("mock", "openai-local"), default="mock")
    parser.add_argument("--host", type=str, default="127.0.0.1")
    parser.add_argument("--port", type=int, default=1234)
    parser.add_argument("--primary-model", type=str, default="gemma-4-12b-it")
    parser.add_argument("--primary-params", type=int, default=12_000_000_000)
    parser.add_argument("--secondary-model", type=str, default="qwen3-14b")
    parser.add_argument("--secondary-params", type=int, default=14_000_000_000)
    parser.add_argument("--max-new-tokens", type=int, default=128)
    parser.add_argument("--request-timeout", type=float, default=300.0)
    parser.add_argument("--disable-thinking", action="store_true")
    parser.add_argument("--allow-remote", action="store_true")
    args = parser.parse_args()

    if args.verify_only:
        if args.manifest is None:
            parser.error("--manifest is required with --verify-only")
        result = verify_gi_ablation_manifest(args.manifest)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result["verified"] else 1

    arm_names = [a.strip() for a in args.arms.split(",") if a.strip()]
    selected_ablations = [ALL_ABLATION_PRESETS[name] for name in arm_names]
    regime_spec = GI_V03_REGIMES[args.regime] if args.regime else None
    cfg = MultiHopConfig(
        seed=args.seed,
        generations=args.generations,
        shift_generation=args.shift_generation,
        enable_multi_hop=True,
    )

    if args.mode == "mock":
        _, symptom_to_pattern, _, _ = _build_m2_world_spec(cfg)
        all_pairs = list(symptom_to_pattern.keys())
        primary_blind = frozenset(all_pairs[:3])
        secondary_blind = frozenset(all_pairs[3:])
        primary = HeterogeneousMockBackend(
            model_id="mock-family-alpha",
            blind_pairs=primary_blind,
        )
        secondary = HeterogeneousMockBackend(
            model_id="mock-family-beta",
            blind_pairs=secondary_blind,
        )
        report = run_gi_ablation_suite(
            primary_backend=primary,
            secondary_backend=secondary,
            config=cfg,
            ablations=selected_ablations,
            policy_id="gi-v0.3-mock" if (args.regime or args.unify_shuffle) else "gi-v0.1-mock",
            shuffle_prompt_evidence=not args.no_shuffle,
            unify_shuffle_key=args.unify_shuffle,
            decouple_collision_guard=args.decouple_collision,
            shift_failure_threshold=args.shift_threshold,
            suspension_scope=args.suspension_scope,
            regime_spec=regime_spec,
            custody_dir=args.custody_dir,
        )
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0

    base_url = f"http://{args.host}:{args.port}"
    primary_art = ASRIModelArtifact(
        model_id=args.primary_model,
        architecture_version="lmstudio-openai-local",
        checkpoint_digest=f"gguf-local:{args.primary_model}",
        training_manifest_digest=f"lmstudio:{base_url}",
        total_parameters=args.primary_params,
        active_parameter_policy="openai-local-greedy-nonthinking",
    )
    secondary_art = ASRIModelArtifact(
        model_id=args.secondary_model,
        architecture_version="lmstudio-openai-local",
        checkpoint_digest=f"gguf-local:{args.secondary_model}",
        training_manifest_digest=f"lmstudio:{base_url}",
        total_parameters=args.secondary_params,
        active_parameter_policy="openai-local-greedy-nonthinking",
    )
    with (
        LMStudioOpenAIBackend(
            artifact=primary_art,
            base_url=base_url,
            model=args.primary_model,
            max_tokens=args.max_new_tokens,
            request_timeout_seconds=args.request_timeout,
            disable_thinking=args.disable_thinking,
            allow_remote=args.allow_remote,
        ) as primary_backend,
        LMStudioOpenAIBackend(
            artifact=secondary_art,
            base_url=base_url,
            model=args.secondary_model,
            max_tokens=args.max_new_tokens,
            request_timeout_seconds=args.request_timeout,
            disable_thinking=args.disable_thinking,
            allow_remote=args.allow_remote,
        ) as secondary_backend,
    ):
        report = run_gi_ablation_suite(
            primary_backend=primary_backend,
            secondary_backend=secondary_backend,
            config=cfg,
            ablations=selected_ablations,
            policy_id=(
                "gi-v0.3-lmstudio-local"
                if (args.regime or args.unify_shuffle)
                else "gi-v0.1-lmstudio-local"
            ),
            shuffle_prompt_evidence=not args.no_shuffle,
            unify_shuffle_key=args.unify_shuffle,
            decouple_collision_guard=args.decouple_collision,
            shift_failure_threshold=args.shift_threshold,
            suspension_scope=args.suspension_scope,
            regime_spec=regime_spec,
            custody_dir=args.custody_dir,
        )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
