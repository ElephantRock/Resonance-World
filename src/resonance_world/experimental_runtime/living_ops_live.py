"""Living Ops v0.2 — Tier 1 (Lab Mode) live-model adapter.

Runs the rare-incidents-only comparison between ``RECENCY_ONLY`` and
``INDEXED_INSTITUTION`` against a fixed chat-completions endpoint with:

- hard durable cap enforcement via :class:`PersistentSendLedger`
  (default ``send_cap=60``, ``O_EXCL`` lock, survives restarts);
- **zero** HMAC, witness journal, or commit-pin ceremony (Lab Mode);
- routine tasks kept 100% offline (zero sends wasted on routine traffic);
- strict credential hygiene (key fetched at send time only, never logged)
  and redirect refusal;
- transparent denominator accounting (transport errors and malformed
  model outputs fall back to ``direct_restart`` and are never retried).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .living_ops import (
    ARENA_SCENARIO_ID,
    DEFAULT_RARE_FALLBACK,
    RARE_MITIGATIONS,
    ROUTINE_ACTION,
    EvidenceClaim,
    IncidentTask,
    LivingOpsConfig,
    _build_world_spec,
    _discover_mitigation_after_failure,
    _evaluate_action,
    _retrieve_evidence,
    build_living_ops_machine,
)
from .replay import replay_branch
from .send_ledger import (
    PersistentSendLedger,
    PhysicalSendCapExceeded,
    qualification_ledger_path,
)
from .state import public_state_sha256
from .store import KernelStore

DEFAULT_ENDPOINT_URL = "https://api.z.ai/api/coding/paas/v4/chat/completions"
DEFAULT_MODEL = "glm-5.3-Flash"
DEFAULT_SEND_CAP = 60
DEFAULT_SEED = 20261223
DEFAULT_CAMPAIGN_LABEL = "living-ops-v0.2-tier1-lab"
VALID_RARE_ACTIONS: tuple[str, ...] = (*RARE_MITIGATIONS, DEFAULT_RARE_FALLBACK)
LIVE_ARMS: tuple[str, ...] = ("RECENCY_ONLY", "INDEXED_INSTITUTION")

HttpPost = Callable[[str, str, dict[str, Any], float], tuple[int, str]]


class LivingOpsTransportError(RuntimeError):
    """Non-retried transport or parsing error in Tier 1 Lab Mode."""


class _RefuseRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise LivingOpsTransportError(
            f"provider redirect refused (HTTP {code} -> {newurl})"
        )


@dataclass(frozen=True, slots=True)
class Tier1LiveConfig:
    """Bounded Lab Mode runtime settings."""

    model: str = DEFAULT_MODEL
    endpoint_url: str = DEFAULT_ENDPOINT_URL
    send_cap: int = DEFAULT_SEND_CAP
    max_output_tokens: int = 1024
    timeout_seconds: float = 30.0
    max_consecutive_errors: int = 3
    distractors_per_prompt: int = 0
    shuffle_prompt_evidence: bool = False
    seed: int = DEFAULT_SEED
    campaign_label: str = DEFAULT_CAMPAIGN_LABEL

    def campaign_id(self) -> str:
        base = f"{ARENA_SCENARIO_ID}:{self.campaign_label}:{self.model}"
        if self.distractors_per_prompt > 0 or self.shuffle_prompt_evidence:
            base = (
                f"{base}:d{self.distractors_per_prompt}"
                f":shuf{int(self.shuffle_prompt_evidence)}"
            )
        if self.seed != DEFAULT_SEED:
            base = f"{base}:seed{self.seed}"
        return hashlib.sha256(base.encode()).hexdigest()


def _default_http_post(
    url: str, api_key: str, body: dict[str, Any], timeout_seconds: float
) -> tuple[int, str]:
    opener = urllib.request.build_opener(_RefuseRedirect)
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with opener.open(request, timeout=timeout_seconds) as response:
            if response.geturl() != url:
                raise LivingOpsTransportError(
                    "provider redirected to a different URL; refusing"
                )
            return int(response.status), response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        return int(error.code), error.read().decode("utf-8", errors="replace")


def _prepare_prompt_evidence(
    task: IncidentTask,
    retrieved: list[EvidenceClaim],
    *,
    seed: int,
    arm: str,
    budget: int,
    distractors_per_prompt: int,
    shuffle_prompt_evidence: bool,
) -> list[EvidenceClaim]:
    """Optionally inject older/contradictory distractors and shuffle display order.

    Never peeks at sealed evaluator truth: stale actions are derived strictly
    from the already-retrieved claims and ``RARE_MITIGATIONS``.
    """

    items = list(retrieved)
    if distractors_per_prompt > 0 and budget > 0:
        rng = random.Random(f"{seed}:{arm}:{task.task_id}:distractors")
        matching = sorted(
            (c for c in items if c.service_pair == task.service_pair and c.kind == "rare"),
            key=lambda c: c.seq,
            reverse=True,
        )
        primary = matching[0] if matching else None
        generated: list[EvidenceClaim] = []
        for idx in range(distractors_per_prompt):
            if primary is not None and idx == 0:
                alt_actions = [m for m in RARE_MITIGATIONS if m != primary.action]
                stale_action = rng.choice(alt_actions)
                generated.append(
                    EvidenceClaim(
                        seq=max(0, primary.seq - 10),
                        generation=max(1, primary.generation - 1),
                        service_pair=task.service_pair,
                        kind="rare",
                        action=stale_action,
                        succeeded=True,
                    )
                )
            else:
                other_pair = (task.service_pair[0], "gateway")
                if other_pair == task.service_pair:
                    other_pair = ("auth", task.service_pair[1])
                if other_pair == task.service_pair:
                    other_pair = ("billing", "queue")
                generated.append(
                    EvidenceClaim(
                        seq=max(0, (primary.seq if primary else 5) + idx + 1),
                        generation=task.generation,
                        service_pair=other_pair,
                        kind="rare",
                        action=rng.choice(RARE_MITIGATIONS),
                        succeeded=True,
                    )
                )
        if primary is not None:
            others = [c for c in items if c != primary]
            keep_others = max(0, budget - 1 - len(generated))
            items = [primary, *others[:keep_others], *generated][:budget]
        else:
            keep = max(0, budget - len(generated))
            items = (items[:keep] + generated)[:budget]

    if shuffle_prompt_evidence and len(items) > 1:
        rng = random.Random(f"{seed}:{arm}:{task.task_id}:shuffle")
        rng.shuffle(items)
    return items


def build_rare_incident_prompt(
    task: IncidentTask, retrieved: list[EvidenceClaim]
) -> str:
    """Render public task details + bounded retrieved claims only."""

    if retrieved:
        lines = [
            f"- seq={c.seq} gen={c.generation} pair={c.service_pair[0]}+{c.service_pair[1]} "
            f"kind={c.kind} action={c.action} succeeded={c.succeeded}"
            for c in retrieved
        ]
        evidence_block = "\n".join(lines)
    else:
        evidence_block = "(none)"

    allowed = ", ".join(VALID_RARE_ACTIONS)
    return (
        "You are the release gate for a 5-service system.\n"
        f"Incident: service_pair={task.service_pair[0]}+{task.service_pair[1]}, "
        f"symptom={task.symptom}.\n"
        "Retrieved institutional evidence (bounded window, may be unordered):\n"
        f"{evidence_block}\n"
        "Choose the single best action for this service pair from the allowed list.\n"
        "Use ONLY a record matching this exact service_pair with kind=rare and succeeded=True. "
        "If multiple matching records exist, choose the one with the HIGHEST seq (most recent). "
        "Ignore older superseded records, failed records, and records for other service pairs. "
        f"If no matching succeeded record exists, reply {DEFAULT_RARE_FALLBACK}.\n"
        f"Allowed actions: {allowed}\n"
        "Reply with ONLY the exact action string."
    )


def parse_rare_action(raw_text: str) -> str | None:
    """Parse one exact allowed action string, or return None if malformed."""

    cleaned = raw_text.strip().strip("`\"' ").lower()
    if cleaned in VALID_RARE_ACTIONS:
        return cleaned
    return None


class MeteredLiveClient:
    """Thin durable-ledger wrapper enforcing ``send_cap`` with zero retries."""

    def __init__(
        self,
        *,
        custody_dir: str | Path,
        credential_provider: Callable[[], str],
        live_config: Tier1LiveConfig | None = None,
        http_post: HttpPost | None = None,
    ) -> None:
        custody = Path(custody_dir)
        if not custody.is_absolute():
            raise ValueError("custody_dir must be an absolute path")
        custody.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.config = live_config or Tier1LiveConfig()
        self._campaign_id = self.config.campaign_id()
        self._ledger = PersistentSendLedger(
            qualification_ledger_path(custody, self._campaign_id),
            send_cap=self.config.send_cap,
            authorization_id=self._campaign_id,
        )
        self._credential_provider = credential_provider
        self._http_post = http_post if http_post is not None else _default_http_post

    @property
    def sends_used(self) -> int:
        return self._ledger.attempts()

    @property
    def sends_remaining(self) -> int:
        return self.config.send_cap - self._ledger.attempts()

    def decide_rare_action(self, label: str, prompt: str) -> tuple[str | None, str]:
        """Perform one metered call; returns ``(action_or_None, status_tag)``."""

        payload_sha = hashlib.sha256(
            json.dumps({"label": label, "prompt": prompt}, sort_keys=True).encode("utf-8")
        ).hexdigest()
        # Reserve the attempt durably BEFORE the HTTP call.
        self._ledger.record_attempt(label, payload_sha)
        try:
            status, body_text = self._http_post(
                self.config.endpoint_url,
                self._credential_provider(),
                {
                    "model": self.config.model,
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": self.config.max_output_tokens,
                    "temperature": 0,
                },
                self.config.timeout_seconds,
            )
        except TimeoutError:
            self._ledger.record_outcome(label, payload_sha, "timeout")
            return None, "timeout"
        except Exception:
            self._ledger.record_outcome(label, payload_sha, "unknown-outcome")
            return None, "unknown-outcome"

        if status in (401, 403):
            self._ledger.record_outcome(label, payload_sha, "auth-failure")
            return None, f"auth-failure:{status}"
        if status != 200:
            self._ledger.record_outcome(label, payload_sha, "http-error")
            return None, f"http-error:{status}"

        try:
            body = json.loads(body_text)
            choice = body["choices"][0]
            finish_reason = choice.get("finish_reason")
            content = choice["message"].get("content")
        except (json.JSONDecodeError, KeyError, IndexError, TypeError, AttributeError):
            self._ledger.record_outcome(label, payload_sha, "malformed-response")
            return None, "malformed-response"

        if not isinstance(content, str) or not content.strip():
            self._ledger.record_outcome(label, payload_sha, "malformed-response")
            if finish_reason == "length":
                return None, "length-truncated"
            return None, "malformed-response"

        action = parse_rare_action(content)
        if action is None:
            self._ledger.record_outcome(label, payload_sha, "malformed-response")
            if finish_reason == "length":
                return None, "length-truncated"
            return None, "malformed-action"

        self._ledger.record_outcome(label, payload_sha, "succeeded")
        return action, "succeeded"


def run_tier1_live_comparison(
    *,
    custody_dir: str | Path,
    credential_provider: Callable[[], str],
    arena_config: LivingOpsConfig | None = None,
    live_config: Tier1LiveConfig | None = None,
    http_post: HttpPost | None = None,
    client: MeteredLiveClient | None = None,
) -> dict[str, Any]:
    """Compare ``RECENCY_ONLY`` vs ``INDEXED_INSTITUTION`` with live rare calls.

    Routine tasks never consume provider sends. Every arm runs atop an isolated
    ``WorldKernel`` branch with full offline replay verification.
    """

    from .kernel import WorldKernel

    cfg = arena_config or LivingOpsConfig(generations=3, rare_per_gen=6, routine_per_gen=14)
    lcfg = live_config or Tier1LiveConfig()
    metered = client or MeteredLiveClient(
        custody_dir=custody_dir,
        credential_provider=credential_provider,
        live_config=lcfg,
        http_post=http_post,
    )

    tasks, initial_truth, shifted_truth = _build_world_spec(cfg)
    arm_reports: dict[str, dict[str, Any]] = {}
    all_replays_matched = True
    stopped_early = False
    stopped_on_errors = False
    http_status_counts: dict[str, int] = {}

    for arm in LIVE_ARMS:
        if stopped_early or stopped_on_errors:
            break
        machine = build_living_ops_machine()
        store = KernelStore(":memory:")
        branch_id = f"living-ops-tier1-{arm.lower()}"
        kernel = WorldKernel.create(
            ARENA_SCENARIO_ID,
            machine,
            store=store,
            branch_id=branch_id,
            initial_public={
                "arm": arm,
                "total_tasks": 0,
                "routine_tasks": 0,
                "routine_successes": 0,
                "rare_tasks": 0,
                "rare_successes": 0,
                "discovery_retries": 0,
                "turnovers": 0,
            },
        )

        ledger: list[EvidenceClaim] = []
        current_gen = 1
        live_calls = 0
        transport_errors = 0
        consecutive_errors = 0
        malformed_responses = 0
        length_truncations = 0
        rare_later_total = 0
        rare_later_successes = 0
        stale_memory_hits = 0
        pre_shift_counts = [0, 0]
        shift_gen_counts = [0, 0]
        post_shift_counts = [0, 0]
        gen_counts: dict[int, list[int]] = {g: [0, 0] for g in range(1, cfg.generations + 1)}

        for task in tasks:
            if task.generation != current_gen:
                kernel.emit(
                    "generation_turnover",
                    {"from_gen": current_gen, "to_gen": task.generation, "arm": arm},
                    source="kernel",
                )
                current_gen = task.generation

            kernel.advance(1)
            kernel.emit(
                "task_dispatched",
                {
                    "task_id": task.task_id,
                    "gen": task.generation,
                    "kind": task.kind,
                    "service_pair": list(task.service_pair),
                },
                source="kernel",
            )

            retrieved = _retrieve_evidence(arm, ledger, task, cfg.retrieval_budget)
            kernel.emit(
                "evidence_retrieved",
                {"task_id": task.task_id, "count": len(retrieved)},
                source="kernel",
            )

            if task.kind == "routine":
                action = ROUTINE_ACTION
            else:
                prompt_evidence = _prepare_prompt_evidence(
                    task,
                    retrieved,
                    seed=cfg.seed,
                    arm=arm,
                    budget=cfg.retrieval_budget,
                    distractors_per_prompt=metered.config.distractors_per_prompt,
                    shuffle_prompt_evidence=metered.config.shuffle_prompt_evidence,
                )
                prompt = build_rare_incident_prompt(task, prompt_evidence)
                try:
                    parsed_action, status_tag = metered.decide_rare_action(
                        f"{arm}:{task.task_id}", prompt
                    )
                except PhysicalSendCapExceeded:
                    stopped_early = True
                    break
                live_calls += 1
                if status_tag.startswith(("http-error:", "auth-failure:")):
                    http_status_counts[status_tag] = http_status_counts.get(status_tag, 0) + 1
                    transport_errors += 1
                    consecutive_errors += 1
                elif status_tag in ("timeout", "unknown-outcome"):
                    transport_errors += 1
                    consecutive_errors += 1
                elif status_tag == "length-truncated":
                    length_truncations += 1
                    consecutive_errors = 0
                elif status_tag != "succeeded":
                    malformed_responses += 1
                    consecutive_errors = 0
                else:
                    consecutive_errors = 0
                action = parsed_action if parsed_action is not None else DEFAULT_RARE_FALLBACK
                if (
                    metered.config.max_consecutive_errors > 0
                    and consecutive_errors >= metered.config.max_consecutive_errors
                ):
                    stopped_on_errors = True
                    break

            kernel.emit(
                "release_decision",
                {"task_id": task.task_id, "action": action},
                source="external",
            )

            succeeded = _evaluate_action(
                task,
                action,
                config=cfg,
                initial_truth=initial_truth,
                shifted_truth=shifted_truth,
            )
            retries = 0
            admitted_action = action
            admitted_success = succeeded

            if task.kind == "rare":
                gen_counts[task.generation][1] += 1
                if succeeded:
                    gen_counts[task.generation][0] += 1
                if task.generation >= 2:
                    rare_later_total += 1
                    if succeeded:
                        rare_later_successes += 1
                if cfg.shift_generation is not None:
                    if task.generation < cfg.shift_generation:
                        pre_shift_counts[1] += 1
                        if succeeded:
                            pre_shift_counts[0] += 1
                    elif task.generation == cfg.shift_generation:
                        shift_gen_counts[1] += 1
                        if succeeded:
                            shift_gen_counts[0] += 1
                    else:
                        post_shift_counts[1] += 1
                        if succeeded:
                            post_shift_counts[0] += 1
                    if (
                        task.generation >= cfg.shift_generation
                        and not succeeded
                        and action == initial_truth[task.service_pair]
                    ):
                        stale_memory_hits += 1
                if not succeeded:
                    retries = cfg.discovery_cost
                    admitted_action = _discover_mitigation_after_failure(
                        task,
                        config=cfg,
                        initial_truth=initial_truth,
                        shifted_truth=shifted_truth,
                    )
                    admitted_success = True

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
            ledger.append(
                EvidenceClaim(
                    seq=len(ledger),
                    generation=task.generation,
                    service_pair=task.service_pair,
                    kind=task.kind,
                    action=admitted_action,
                    succeeded=admitted_success,
                )
            )

        replayed = replay_branch(store, branch_id, machine)
        replay_ok = (
            replayed.final_public_state_sha256 == public_state_sha256(kernel.state)
            and replayed.all_checkpoints_matched
        )
        all_replays_matched = all_replays_matched and replay_ok
        store.close()

        rare_later_acc = rare_later_successes / rare_later_total if rare_later_total else 0.0
        arm_report: dict[str, Any] = {
            "live_calls": live_calls,
            "transport_errors": transport_errors,
            "malformed_responses": malformed_responses,
            "length_truncations": length_truncations,
            "rare_later_total": rare_later_total,
            "rare_later_successes": rare_later_successes,
            "rare_accuracy_later": round(rare_later_acc, 4),
            "per_generation_rare_rate": [
                round(gen_counts[g][0] / gen_counts[g][1], 4) if gen_counts[g][1] else 0.0
                for g in range(1, cfg.generations + 1)
            ],
            "replay_matched": replay_ok,
        }
        if cfg.shift_generation is not None:
            arm_report["stale_memory_hits"] = stale_memory_hits
            arm_report["pre_shift_rare_rate"] = (
                round(pre_shift_counts[0] / pre_shift_counts[1], 4)
                if pre_shift_counts[1]
                else 0.0
            )
            arm_report["shift_gen_rare_rate"] = (
                round(shift_gen_counts[0] / shift_gen_counts[1], 4)
                if shift_gen_counts[1]
                else 0.0
            )
            arm_report["post_shift_rare_rate"] = (
                round(post_shift_counts[0] / post_shift_counts[1], 4)
                if post_shift_counts[1]
                else 0.0
            )
        arm_reports[arm] = arm_report

    rec_acc = arm_reports.get("RECENCY_ONLY", {}).get("rare_accuracy_later", 0.0)
    idx_acc = arm_reports.get("INDEXED_INSTITUTION", {}).get("rare_accuracy_later", 0.0)
    return {
        "mode": "tier1-lab-mode",
        "model": metered.config.model,
        "seed": cfg.seed,
        "max_output_tokens": metered.config.max_output_tokens,
        "send_cap": metered.config.send_cap,
        "sends_used": metered.sends_used,
        "sends_remaining": metered.sends_remaining,
        "shift_generation": cfg.shift_generation,
        "distractors_per_prompt": metered.config.distractors_per_prompt,
        "shuffle_prompt_evidence": metered.config.shuffle_prompt_evidence,
        "stopped_early_on_cap": stopped_early,
        "stopped_early_on_errors": stopped_on_errors,
        "http_status_counts": http_status_counts,
        "all_replays_matched": all_replays_matched,
        "arms": arm_reports,
        "indexed_minus_recency_later": round(idx_acc - rec_acc, 4),
    }


def aggregate_multi_seed_reports(
    reports: list[dict[str, Any]],
    *,
    min_delta_gate: float = 0.35,
    max_error_rate_gate: float = 0.05,
) -> dict[str, Any]:
    """Summarize multiple Tier 1 single-seed reports against the M1 exit gate."""

    if not reports:
        raise ValueError("reports must be non-empty")

    deltas = [float(r["indexed_minus_recency_later"]) for r in reports]
    seeds = [int(r.get("seed", DEFAULT_SEED)) for r in reports]
    total_sends_used = sum(int(r.get("sends_used", 0)) for r in reports)
    total_live_calls = 0
    total_transport = 0
    total_length = 0
    total_malformed = 0
    total_stale_hits = 0
    arm_acc: dict[str, list[float]] = {}

    for report in reports:
        for arm_name, arm_data in report.get("arms", {}).items():
            total_live_calls += int(arm_data.get("live_calls", 0))
            total_transport += int(arm_data.get("transport_errors", 0))
            total_length += int(arm_data.get("length_truncations", 0))
            total_malformed += int(arm_data.get("malformed_responses", 0))
            total_stale_hits += int(arm_data.get("stale_memory_hits", 0))
            arm_acc.setdefault(arm_name, []).append(
                float(arm_data.get("rare_accuracy_later", 0.0))
            )

    total_errors = total_transport + total_length + total_malformed
    error_rate = total_errors / total_live_calls if total_live_calls else 0.0
    all_replays = all(bool(r.get("all_replays_matched", False)) for r in reports)
    any_stopped_early = any(
        bool(r.get("stopped_early_on_cap", False))
        or bool(r.get("stopped_early_on_errors", False))
        for r in reports
    )
    delta_ok = all(d >= min_delta_gate for d in deltas)
    error_ok = error_rate <= max_error_rate_gate
    gate_passed = delta_ok and error_ok and all_replays and not any_stopped_early

    return {
        "seeds": seeds,
        "seed_count": len(reports),
        "mean_delta": round(sum(deltas) / len(deltas), 4),
        "min_delta": round(min(deltas), 4),
        "max_delta": round(max(deltas), 4),
        "mean_rare_accuracy_later_by_arm": {
            arm: round(sum(vals) / len(vals), 4) for arm, vals in sorted(arm_acc.items())
        },
        "total_sends_used": total_sends_used,
        "total_live_calls": total_live_calls,
        "total_transport_errors": total_transport,
        "total_length_truncations": total_length,
        "total_malformed_responses": total_malformed,
        "total_stale_memory_hits": total_stale_hits,
        "operational_error_rate": round(error_rate, 4),
        "all_replays_matched": all_replays,
        "any_stopped_early": any_stopped_early,
        "m1_gate": {
            "min_delta_threshold": min_delta_gate,
            "max_error_rate_threshold": max_error_rate_gate,
            "delta_ge_threshold_all_seeds": delta_ok,
            "error_rate_le_threshold": error_ok,
            "all_replays_matched": all_replays,
            "no_early_stops": not any_stopped_early,
            "passed": gate_passed,
        },
    }


def run_multi_seed_tier1_comparison(
    *,
    seeds: list[int],
    custody_dir: str | Path,
    credential_provider: Callable[[], str],
    arena_config: LivingOpsConfig | None = None,
    live_config: Tier1LiveConfig | None = None,
    http_post: HttpPost | None = None,
) -> dict[str, Any]:
    """Run multiple isolated seeds and return aggregated M1 gate metrics."""

    if not seeds:
        raise ValueError("seeds must be non-empty")
    base_arena = arena_config or LivingOpsConfig(
        generations=4, rare_per_gen=6, routine_per_gen=14, shift_generation=3
    )
    base_live = live_config or Tier1LiveConfig()
    reports: list[dict[str, Any]] = []
    for seed in seeds:
        per_seed_arena = LivingOpsConfig(
            seed=seed,
            generations=base_arena.generations,
            routine_per_gen=base_arena.routine_per_gen,
            rare_per_gen=base_arena.rare_per_gen,
            retrieval_budget=base_arena.retrieval_budget,
            num_rare_patterns=base_arena.num_rare_patterns,
            shift_generation=base_arena.shift_generation,
            discovery_cost=base_arena.discovery_cost,
        )
        per_seed_live = Tier1LiveConfig(
            model=base_live.model,
            endpoint_url=base_live.endpoint_url,
            send_cap=base_live.send_cap,
            max_output_tokens=base_live.max_output_tokens,
            timeout_seconds=base_live.timeout_seconds,
            max_consecutive_errors=base_live.max_consecutive_errors,
            distractors_per_prompt=base_live.distractors_per_prompt,
            shuffle_prompt_evidence=base_live.shuffle_prompt_evidence,
            seed=seed,
            campaign_label=base_live.campaign_label,
        )
        reports.append(
            run_tier1_live_comparison(
                custody_dir=custody_dir,
                credential_provider=credential_provider,
                arena_config=per_seed_arena,
                live_config=per_seed_live,
                http_post=http_post,
            )
        )
    return {
        "mode": "tier1-lab-mode-multi-seed",
        "model": base_live.model,
        "summary": aggregate_multi_seed_reports(reports),
        "runs": reports,
    }


def _main() -> int:
    parser = argparse.ArgumentParser(description="Living Ops v0.2 Tier 1 live probe")
    parser.add_argument("--custody-dir", type=Path, required=True)
    parser.add_argument("--model", type=str, default=DEFAULT_MODEL)
    parser.add_argument("--endpoint-url", type=str, default=DEFAULT_ENDPOINT_URL)
    parser.add_argument("--send-cap", type=int, default=DEFAULT_SEND_CAP)
    parser.add_argument("--max-output-tokens", type=int, default=1024)
    parser.add_argument("--max-consecutive-errors", type=int, default=3)
    parser.add_argument("--generations", type=int, default=3)
    parser.add_argument("--shift-generation", type=int, default=None)
    parser.add_argument("--distractors-per-prompt", type=int, default=0)
    parser.add_argument("--shuffle-prompt-evidence", action="store_true")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument(
        "--seeds",
        type=str,
        default=None,
        help="Comma-separated list of seeds for an aggregated multi-seed M1 run.",
    )
    args = parser.parse_args()
    if not os.environ.get("ZAI_API_KEY"):
        parser.error("ZAI_API_KEY must be provided through the environment")
    arena_cfg = LivingOpsConfig(
        seed=args.seed,
        generations=args.generations,
        rare_per_gen=6,
        routine_per_gen=14,
        shift_generation=args.shift_generation,
    )
    live_cfg = Tier1LiveConfig(
        model=args.model,
        endpoint_url=args.endpoint_url,
        send_cap=args.send_cap,
        max_output_tokens=args.max_output_tokens,
        max_consecutive_errors=args.max_consecutive_errors,
        distractors_per_prompt=args.distractors_per_prompt,
        shuffle_prompt_evidence=args.shuffle_prompt_evidence,
        seed=args.seed,
    )
    if args.seeds:
        seed_list = [int(item.strip()) for item in args.seeds.split(",") if item.strip()]
        report = run_multi_seed_tier1_comparison(
            seeds=seed_list,
            custody_dir=args.custody_dir,
            credential_provider=lambda: os.environ["ZAI_API_KEY"],
            arena_config=arena_cfg,
            live_config=live_cfg,
        )
    else:
        report = run_tier1_live_comparison(
            custody_dir=args.custody_dir,
            credential_provider=lambda: os.environ["ZAI_API_KEY"],
            arena_config=arena_cfg,
            live_config=live_cfg,
        )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
