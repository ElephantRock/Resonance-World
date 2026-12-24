"""Living Ops v0.2 — Phase M2 Tier 1 (Lab Mode) live-model adapter.

Runs the 3-arm multi-hop comparison (``RECENCY_ONLY``, ``FLAT_EXACT_INDEX``,
``CONTEXTGRAPH_TOPOLOGY``) against a fixed chat-completions endpoint using
the existing durable :class:`MeteredLiveClient` / ``send_ledger.py`` wrapper:

- routine tasks stay 100% offline (zero sends wasted on routine traffic);
- ``max_output_tokens=1024`` by default to avoid reasoning truncation;
- separate accounting for ``transport_errors``, ``length_truncations``, and
  ``malformed_responses`` (all stay in the denominator, zero hidden retries);
- fail-fast HTTP circuit breaker (``max_consecutive_errors=3``);
- isolated ``campaign_label`` so M2 ledgers never collide with M1 ledgers.
"""

from __future__ import annotations

import argparse
import json
import os
import random
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .living_ops import DEFAULT_RARE_FALLBACK, ROUTINE_ACTION, build_living_ops_machine
from .living_ops_live import (
    DEFAULT_ENDPOINT_URL,
    DEFAULT_MODEL,
    VALID_RARE_ACTIONS,
    HttpPost,
    MeteredLiveClient,
    Tier1LiveConfig,
)
from .living_ops_m2 import (
    M2_ARENA_SCENARIO_ID,
    M2_ARMS,
    EvidenceTopologyGraph,
    GraphEvidenceClaim,
    MultiHopConfig,
    MultiHopTask,
    _build_m2_world_spec,
    _escaped_claim_id,
    _evaluate_m2_action,
    _retrieve_m2_evidence,
)
from .replay import replay_branch
from .send_ledger import PhysicalSendCapExceeded
from .state import public_state_sha256
from .store import KernelStore

M2_CAMPAIGN_LABEL = "living-ops-v0.2-m2-tier1-lab"
M2_DEFAULT_SEND_CAP = 90
M2_DEFAULT_SEED = 20261224


def build_m2_rare_prompt(
    task: MultiHopTask, retrieved: list[GraphEvidenceClaim]
) -> str:
    """Render public symptom_pair + bounded retrieved graph claims only."""

    if retrieved:
        lines: list[str] = []
        for c in retrieved:
            src = f"{c.source_pair[0]}+{c.source_pair[1]}"
            dst = f"{c.target_pair[0]}+{c.target_pair[1]}" if c.target_pair else "-"
            lines.append(
                f"- seq={c.seq} gen={c.generation} kind={c.kind} "
                f"src={src} dst={dst} action={c.action} succeeded={c.succeeded}"
            )
        evidence_block = "\n".join(lines)
    else:
        evidence_block = "(none)"

    allowed = ", ".join(VALID_RARE_ACTIONS)
    sym_pair = f"{task.symptom_pair[0]}+{task.symptom_pair[1]}"
    return (
        "You are the release gate for an 8-service system with multi-hop cascades.\n"
        f"Incident: symptom_pair={sym_pair}, symptom={task.symptom}.\n"
        "Retrieved evidence graph window (bounded, may be unordered):\n"
        f"{evidence_block}\n"
        "Instructions:\n"
        "1. A kind=dep_edge record links src (symptom pair) to dst (root-cause pair).\n"
        "2. Valid root pairs are this exact symptom_pair plus any dst linked from it "
        "by a kind=dep_edge record in the window.\n"
        "3. Choose ONLY a kind=rare_root record with succeeded=True whose src is in "
        "the valid root pairs. If multiple match, pick the one with the HIGHEST seq.\n"
        f"4. Otherwise reply {DEFAULT_RARE_FALLBACK}.\n"
        f"Allowed actions: {allowed}\n"
        "Reply with ONLY the exact action string."
    )


def run_m2_tier1_live_comparison(
    *,
    custody_dir: str | Path,
    credential_provider: Callable[[], str],
    arena_config: MultiHopConfig | None = None,
    live_config: Tier1LiveConfig | None = None,
    http_post: HttpPost | None = None,
    client: MeteredLiveClient | None = None,
) -> dict[str, Any]:
    """Compare all 3 M2 arms on rare incidents with durable ledger metering."""

    from .kernel import WorldKernel

    cfg = arena_config or MultiHopConfig(seed=M2_DEFAULT_SEED, generations=4)
    base_live = live_config or Tier1LiveConfig(
        send_cap=M2_DEFAULT_SEND_CAP,
        max_output_tokens=1024,
        seed=cfg.seed,
        campaign_label=M2_CAMPAIGN_LABEL,
    )
    lcfg = Tier1LiveConfig(
        model=base_live.model,
        endpoint_url=base_live.endpoint_url,
        send_cap=base_live.send_cap,
        max_output_tokens=base_live.max_output_tokens,
        timeout_seconds=base_live.timeout_seconds,
        max_consecutive_errors=base_live.max_consecutive_errors,
        distractors_per_prompt=base_live.distractors_per_prompt,
        shuffle_prompt_evidence=base_live.shuffle_prompt_evidence,
        seed=cfg.seed,
        campaign_label=base_live.campaign_label,
    )
    metered = client or MeteredLiveClient(
        custody_dir=custody_dir,
        credential_provider=credential_provider,
        live_config=lcfg,
        http_post=http_post,
    )

    tasks, symptom_to_pattern, initial_truth, shifted_truth = _build_m2_world_spec(cfg)
    arm_reports: dict[str, dict[str, Any]] = {}
    all_replays_matched = True
    stopped_early = False
    stopped_on_errors = False
    http_status_counts: dict[str, int] = {}

    for arm in M2_ARMS:
        if stopped_early or stopped_on_errors:
            break
        machine = build_living_ops_machine()
        store = KernelStore(":memory:")
        branch_id = f"living-ops-m2-tier1-{arm.lower()}"
        kernel = WorldKernel.create(
            M2_ARENA_SCENARIO_ID,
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

        ledger: list[GraphEvidenceClaim] = []
        topo_graph = EvidenceTopologyGraph()
        current_gen = 1
        live_calls = 0
        transport_errors = 0
        length_truncations = 0
        malformed_responses = 0
        consecutive_errors = 0
        rare_later_total = 0
        rare_later_successes = 0
        stale_memory_hits = 0
        pre_counts = [0, 0]
        shift_counts = [0, 0]
        post_counts = [0, 0]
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
                    "service_pair": list(task.symptom_pair),
                },
                source="kernel",
            )

            retrieved = _retrieve_m2_evidence(
                arm, ledger, topo_graph, task, cfg.retrieval_budget
            )
            kernel.emit(
                "evidence_retrieved",
                {"task_id": task.task_id, "count": len(retrieved)},
                source="kernel",
            )

            if task.kind == "routine":
                action = ROUTINE_ACTION
            else:
                display_claims = list(retrieved)
                if lcfg.shuffle_prompt_evidence and len(display_claims) > 1:
                    rng = random.Random(f"{cfg.seed}:{arm}:{task.task_id}:m2shuffle")
                    rng.shuffle(display_claims)
                prompt = build_m2_rare_prompt(task, display_claims)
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

            succeeded = _evaluate_m2_action(
                task,
                action,
                config=cfg,
                initial_truth=initial_truth,
                shifted_truth=shifted_truth,
            )
            retries = 0
            if task.kind == "rare":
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
                        if cfg.shift_generation is not None
                        and task.generation >= cfg.shift_generation
                        else initial_truth
                    )
                    discovered_action = active[task.symptom_pair]
                    if pattern.symptom_pair != pattern.root_pair:
                        edge_claim = GraphEvidenceClaim(
                            claim_id=_escaped_claim_id(arm, len(ledger)),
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
                    root_claim = GraphEvidenceClaim(
                        claim_id=_escaped_claim_id(arm, len(ledger)),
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
                else:
                    root_claim = GraphEvidenceClaim(
                        claim_id=_escaped_claim_id(arm, len(ledger)),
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
            else:
                routine_claim = GraphEvidenceClaim(
                    claim_id=_escaped_claim_id(arm, len(ledger)),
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
            "length_truncations": length_truncations,
            "malformed_responses": malformed_responses,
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
                round(pre_counts[0] / pre_counts[1], 4) if pre_counts[1] else 0.0
            )
            arm_report["shift_gen_rare_rate"] = (
                round(shift_counts[0] / shift_counts[1], 4) if shift_counts[1] else 0.0
            )
            arm_report["post_shift_rare_rate"] = (
                round(post_counts[0] / post_counts[1], 4) if post_counts[1] else 0.0
            )
        arm_reports[arm] = arm_report

    rec_acc = arm_reports.get("RECENCY_ONLY", {}).get("rare_accuracy_later", 0.0)
    flat_acc = arm_reports.get("FLAT_EXACT_INDEX", {}).get("rare_accuracy_later", 0.0)
    cg_acc = arm_reports.get("CONTEXTGRAPH_TOPOLOGY", {}).get("rare_accuracy_later", 0.0)
    return {
        "arena": M2_ARENA_SCENARIO_ID,
        "mode": "tier1-lab-mode-m2",
        "model": metered.config.model,
        "seed": cfg.seed,
        "enable_multi_hop": cfg.enable_multi_hop,
        "shift_generation": cfg.shift_generation,
        "shuffle_prompt_evidence": lcfg.shuffle_prompt_evidence,
        "max_output_tokens": metered.config.max_output_tokens,
        "send_cap": metered.config.send_cap,
        "sends_used": metered.sends_used,
        "sends_remaining": metered.sends_remaining,
        "stopped_early_on_cap": stopped_early,
        "stopped_early_on_errors": stopped_on_errors,
        "http_status_counts": http_status_counts,
        "all_replays_matched": all_replays_matched,
        "arms": arm_reports,
        "contextgraph_minus_recency_later": round(cg_acc - rec_acc, 4),
        "contextgraph_minus_flat_later": round(cg_acc - flat_acc, 4),
    }


def aggregate_m2_multi_seed_reports(
    reports: list[dict[str, Any]],
    *,
    min_cg_vs_recency_gate: float = 0.15,
    max_error_rate_gate: float = 0.05,
) -> dict[str, Any]:
    """Summarize multiple M2 single-seed reports against the M2 exit gate."""

    if not reports:
        raise ValueError("reports must be non-empty")

    cg_rec_deltas = [float(r["contextgraph_minus_recency_later"]) for r in reports]
    cg_flat_deltas = [float(r["contextgraph_minus_flat_later"]) for r in reports]
    seeds = [int(r.get("seed", M2_DEFAULT_SEED)) for r in reports]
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
    cg_rec_ok = all(d >= min_cg_vs_recency_gate for d in cg_rec_deltas)
    cg_flat_ok = all(d > 0.0 for d in cg_flat_deltas)
    error_ok = error_rate <= max_error_rate_gate
    gate_passed = (
        cg_rec_ok and cg_flat_ok and error_ok and all_replays and not any_stopped_early
    )

    return {
        "seeds": seeds,
        "seed_count": len(reports),
        "mean_cg_minus_recency": round(sum(cg_rec_deltas) / len(cg_rec_deltas), 4),
        "min_cg_minus_recency": round(min(cg_rec_deltas), 4),
        "mean_cg_minus_flat": round(sum(cg_flat_deltas) / len(cg_flat_deltas), 4),
        "min_cg_minus_flat": round(min(cg_flat_deltas), 4),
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
        "m2_gate": {
            "cg_minus_recency_ge_threshold": cg_rec_ok,
            "cg_minus_flat_positive_all_seeds": cg_flat_ok,
            "error_rate_le_threshold": error_ok,
            "all_replays_matched": all_replays,
            "no_early_stops": not any_stopped_early,
            "passed": gate_passed,
        },
    }


def run_m2_multi_seed_tier1_comparison(
    *,
    seeds: list[int],
    custody_dir: str | Path,
    credential_provider: Callable[[], str],
    arena_config: MultiHopConfig | None = None,
    live_config: Tier1LiveConfig | None = None,
    http_post: HttpPost | None = None,
) -> dict[str, Any]:
    """Run multiple isolated M2 seeds and evaluate the M2 exit gate."""

    if not seeds:
        raise ValueError("seeds must be non-empty")
    base_arena = arena_config or MultiHopConfig(generations=4, shift_generation=3)
    base_live = live_config or Tier1LiveConfig(
        send_cap=M2_DEFAULT_SEND_CAP,
        max_output_tokens=1024,
        campaign_label=M2_CAMPAIGN_LABEL,
    )
    reports: list[dict[str, Any]] = []
    for seed in seeds:
        per_seed_arena = MultiHopConfig(
            seed=seed,
            generations=base_arena.generations,
            routine_per_gen=base_arena.routine_per_gen,
            rare_per_gen=base_arena.rare_per_gen,
            retrieval_budget=base_arena.retrieval_budget,
            shift_generation=base_arena.shift_generation,
            enable_multi_hop=base_arena.enable_multi_hop,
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
            run_m2_tier1_live_comparison(
                custody_dir=custody_dir,
                credential_provider=credential_provider,
                arena_config=per_seed_arena,
                live_config=per_seed_live,
                http_post=http_post,
            )
        )
    return {
        "mode": "tier1-lab-mode-m2-multi-seed",
        "model": base_live.model,
        "summary": aggregate_m2_multi_seed_reports(reports),
        "runs": reports,
    }


def _main() -> int:
    parser = argparse.ArgumentParser(description="Living Ops v0.2 M2 Tier 1 live probe")
    parser.add_argument("--custody-dir", type=Path, required=True)
    parser.add_argument("--model", type=str, default=DEFAULT_MODEL)
    parser.add_argument("--endpoint-url", type=str, default=DEFAULT_ENDPOINT_URL)
    parser.add_argument("--send-cap", type=int, default=M2_DEFAULT_SEND_CAP)
    parser.add_argument("--max-output-tokens", type=int, default=1024)
    parser.add_argument("--max-consecutive-errors", type=int, default=3)
    parser.add_argument("--generations", type=int, default=4)
    parser.add_argument("--shift-generation", type=int, default=None)
    parser.add_argument("--disable-multi-hop", action="store_true")
    parser.add_argument("--shuffle-prompt-evidence", action="store_true")
    parser.add_argument("--seed", type=int, default=M2_DEFAULT_SEED)
    parser.add_argument(
        "--seeds",
        type=str,
        default=None,
        help="Comma-separated list of seeds for an aggregated M2 multi-seed run.",
    )
    args = parser.parse_args()
    if not os.environ.get("ZAI_API_KEY"):
        parser.error("ZAI_API_KEY must be provided through the environment")

    arena_cfg = MultiHopConfig(
        seed=args.seed,
        generations=args.generations,
        shift_generation=args.shift_generation,
        enable_multi_hop=not args.disable_multi_hop,
    )
    live_cfg = Tier1LiveConfig(
        model=args.model,
        endpoint_url=args.endpoint_url,
        send_cap=args.send_cap,
        max_output_tokens=args.max_output_tokens,
        max_consecutive_errors=args.max_consecutive_errors,
        shuffle_prompt_evidence=args.shuffle_prompt_evidence,
        seed=args.seed,
        campaign_label=M2_CAMPAIGN_LABEL,
    )
    if args.seeds:
        seed_list = [int(item.strip()) for item in args.seeds.split(",") if item.strip()]
        report = run_m2_multi_seed_tier1_comparison(
            seeds=seed_list,
            custody_dir=args.custody_dir,
            credential_provider=lambda: os.environ["ZAI_API_KEY"],
            arena_config=arena_cfg,
            live_config=live_cfg,
        )
    else:
        report = run_m2_tier1_live_comparison(
            custody_dir=args.custody_dir,
            credential_provider=lambda: os.environ["ZAI_API_KEY"],
            arena_config=arena_cfg,
            live_config=live_cfg,
        )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
