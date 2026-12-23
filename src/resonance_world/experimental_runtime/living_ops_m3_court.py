"""Living Ops v0.2 — Phase M3 Confirmatory Runner (Tier 2 Court Mode).

Implements the preregistered spec in ``docs/v0.2-m3-preregistration.md``:

- untouched confirmatory seeds ``(20270101, 20270102, 20270103)``;
- on-disk ``KernelStore`` SQLite persistence per ``(model, seed, arm)``;
- SHA-256 manifest (``m3-manifest.json``) covering every SQLite file and
  ``send-ledger`` JSONL file, plus exact ``git_commit`` and config;
- strict three-label closeout taxonomy (``SUPPORTED``, ``NULL``, ``UNMEASURED``)
  for ``M3-H1``, ``M3-H2``, and ``M3-H3``;
- independent offline verifier (``--verify-only``) requiring zero network
  access and zero ``ZAI_API_KEY``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .kernel import WorldKernel
from .living_ops import DEFAULT_RARE_FALLBACK, ROUTINE_ACTION, build_living_ops_machine
from .living_ops_live import (
    DEFAULT_ENDPOINT_URL,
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
    _build_m2_world_spec,
    _escaped_claim_id,
    _evaluate_m2_action,
    _retrieve_m2_evidence,
    run_m2_comparison,
)
from .living_ops_m2_live import build_m2_rare_prompt
from .replay import replay_branch
from .send_ledger import PhysicalSendCapExceeded, qualification_ledger_path
from .state import public_state_sha256
from .store import KernelStore

M3_MANIFEST_SCHEMA = "living-ops-v0.2-m3-manifest"
M3_CAMPAIGN_LABEL = "living-ops-v0.2-m3-court"
M3_DEFAULT_MODEL = "glm-5.3-Flash"
M3_DEFAULT_SEEDS: tuple[int, ...] = (20270101, 20270102, 20270103)
M3_DEFAULT_SEND_CAP = 90
M3_DEFAULT_MAX_OUTPUT_TOKENS = 1024
M3_DEFAULT_SHIFT_GENERATION = 3
M3_DEFAULT_GENERATIONS = 4


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _current_git_commit() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=Path(__file__).resolve().parent,
            text=True,
            stderr=subprocess.DEVNULL,
        )
        return out.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _classify_m3_verdicts(
    seed_runs: list[dict[str, Any]],
    *,
    max_error_rate: float = 0.05,
) -> dict[str, Any]:
    """Apply the preregistered SUPPORTED / NULL / UNMEASURED taxonomy."""

    total_live_calls = 0
    total_transport = 0
    total_length = 0
    total_malformed = 0
    cg_minus_rec: list[float] = []
    cg_minus_flat: list[float] = []
    cg_shift_rates: list[float] = []
    cg_post_rates: list[float] = []
    cg_stale_hits = 0

    for run in seed_runs:
        cg_minus_rec.append(float(run["contextgraph_minus_recency_later"]))
        cg_minus_flat.append(float(run["contextgraph_minus_flat_later"]))
        for arm_name, arm_data in run["arms"].items():
            total_live_calls += int(arm_data["live_calls"])
            total_transport += int(arm_data["transport_errors"])
            total_length += int(arm_data["length_truncations"])
            total_malformed += int(arm_data["malformed_responses"])
            if arm_name == "CONTEXTGRAPH_TOPOLOGY":
                cg_stale_hits += int(arm_data.get("stale_memory_hits", 0))
                cg_shift_rates.append(float(arm_data.get("shift_gen_rare_rate", 0.0)))
                cg_post_rates.append(float(arm_data.get("post_shift_rare_rate", 0.0)))

    total_errors = total_transport + total_length + total_malformed
    error_rate = total_errors / total_live_calls if total_live_calls else 1.0
    all_replays = all(bool(r["all_replays_matched"]) for r in seed_runs)
    any_stopped_early = any(
        bool(r["stopped_early_on_cap"]) or bool(r["stopped_early_on_errors"])
        for r in seed_runs
    )
    measurable = (error_rate <= max_error_rate) and all_replays and not any_stopped_early

    mean_cg_rec = sum(cg_minus_rec) / len(cg_minus_rec)
    min_cg_rec = min(cg_minus_rec)
    mean_cg_flat = sum(cg_minus_flat) / len(cg_minus_flat)
    min_cg_flat = min(cg_minus_flat)
    mean_shift = sum(cg_shift_rates) / len(cg_shift_rates)
    mean_post = sum(cg_post_rates) / len(cg_post_rates)

    def _label(passed: bool) -> str:
        if not measurable:
            return "UNMEASURED"
        return "SUPPORTED" if passed else "NULL"

    h1_pass = (mean_cg_rec >= 0.20) and (min_cg_rec >= 0.15)
    h2_pass = (mean_cg_flat >= 0.15) and (min_cg_flat > 0.0)
    h3_pass = (cg_stale_hits > 0) and (mean_post > mean_shift)

    return {
        "measurable": measurable,
        "total_live_calls": total_live_calls,
        "total_transport_errors": total_transport,
        "total_length_truncations": total_length,
        "total_malformed_responses": total_malformed,
        "operational_error_rate": round(error_rate, 4),
        "all_replays_matched": all_replays,
        "any_stopped_early": any_stopped_early,
        "mean_cg_minus_recency": round(mean_cg_rec, 4),
        "min_cg_minus_recency": round(min_cg_rec, 4),
        "mean_cg_minus_flat": round(mean_cg_flat, 4),
        "min_cg_minus_flat": round(min_cg_flat, 4),
        "total_cg_stale_memory_hits": cg_stale_hits,
        "mean_cg_shift_gen_rate": round(mean_shift, 4),
        "mean_cg_post_shift_rate": round(mean_post, 4),
        "claims": {
            "M3-H1": _label(h1_pass),
            "M3-H2": _label(h2_pass),
            "M3-H3": _label(h3_pass),
        },
    }


def _run_m3_single_seed(
    *,
    seed: int,
    model_dir: Path,
    model: str,
    endpoint_url: str,
    send_cap: int,
    max_output_tokens: int,
    max_consecutive_errors: int,
    generations: int,
    shift_generation: int,
    shuffle_prompt_evidence: bool,
    credential_provider: Callable[[], str],
    http_post: HttpPost | None = None,
) -> dict[str, Any]:
    cfg = MultiHopConfig(
        seed=seed,
        generations=generations,
        shift_generation=shift_generation,
        enable_multi_hop=True,
    )
    lcfg = Tier1LiveConfig(
        model=model,
        endpoint_url=endpoint_url,
        send_cap=send_cap,
        max_output_tokens=max_output_tokens,
        max_consecutive_errors=max_consecutive_errors,
        shuffle_prompt_evidence=shuffle_prompt_evidence,
        seed=seed,
        campaign_label=M3_CAMPAIGN_LABEL,
    )
    model_dir.mkdir(parents=True, exist_ok=True)
    metered = MeteredLiveClient(
        custody_dir=model_dir,
        credential_provider=credential_provider,
        live_config=lcfg,
        http_post=http_post,
    )
    ledger_path = qualification_ledger_path(model_dir, lcfg.campaign_id())

    tasks, symptom_to_pattern, initial_truth, shifted_truth = _build_m2_world_spec(cfg)
    arm_reports: dict[str, dict[str, Any]] = {}
    all_replays_matched = True
    stopped_early = False
    stopped_on_errors = False
    http_status_counts: dict[str, int] = {}

    for arm in M2_ARMS:
        if stopped_early or stopped_on_errors:
            break
        arm_dir = model_dir / f"seed-{seed}" / arm
        arm_dir.mkdir(parents=True, exist_ok=True)
        sqlite_path = arm_dir / "kernel.sqlite"
        if sqlite_path.exists():
            raise FileExistsError(
                f"refusing to overwrite existing evidence artifact: {sqlite_path}"
            )

        machine = build_living_ops_machine()
        store = KernelStore(sqlite_path, persist_commitment_key=True)
        commitment_key_hex = store.commitment_key.hex()
        branch_id = f"living-ops-m3-{seed}-{arm.lower()}"
        kernel = WorldKernel.create(
            M2_ARENA_SCENARIO_ID,
            machine,
            store=store,
            branch_id=branch_id,
            initial_public={
                "arm": arm,
                "seed": seed,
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
                    rng = random.Random(f"{cfg.seed}:{arm}:{task.task_id}:m3shuffle")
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
                        if task.generation >= cfg.shift_generation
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

        expected_sha = public_state_sha256(kernel.state)
        replayed = replay_branch(store, branch_id, machine)
        replay_ok = (
            replayed.final_public_state_sha256 == expected_sha
            and replayed.all_checkpoints_matched
        )
        all_replays_matched = all_replays_matched and replay_ok
        store.close()

        rare_later_acc = rare_later_successes / rare_later_total if rare_later_total else 0.0
        arm_reports[arm] = {
            "branch_id": branch_id,
            "kernel_sqlite": str(sqlite_path),
            "kernel_sqlite_sha256": _sha256_file(sqlite_path),
            "commitment_key_hex": commitment_key_hex,
            "final_public_state_sha256": expected_sha,
            "replay_matched": replay_ok,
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
            "stale_memory_hits": stale_memory_hits,
            "pre_shift_rare_rate": (
                round(pre_counts[0] / pre_counts[1], 4) if pre_counts[1] else 0.0
            ),
            "shift_gen_rare_rate": (
                round(shift_counts[0] / shift_counts[1], 4) if shift_counts[1] else 0.0
            ),
            "post_shift_rare_rate": (
                round(post_counts[0] / post_counts[1], 4) if post_counts[1] else 0.0
            ),
        }

    rec_acc = arm_reports.get("RECENCY_ONLY", {}).get("rare_accuracy_later", 0.0)
    flat_acc = arm_reports.get("FLAT_EXACT_INDEX", {}).get("rare_accuracy_later", 0.0)
    cg_acc = arm_reports.get("CONTEXTGRAPH_TOPOLOGY", {}).get("rare_accuracy_later", 0.0)
    return {
        "seed": seed,
        "send_ledger": str(ledger_path),
        "send_ledger_sha256": _sha256_file(ledger_path) if ledger_path.exists() else "",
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


def run_m3_court_for_model(
    *,
    custody_dir: str | Path,
    model: str = M3_DEFAULT_MODEL,
    seeds: tuple[int, ...] = M3_DEFAULT_SEEDS,
    endpoint_url: str = DEFAULT_ENDPOINT_URL,
    send_cap: int = M3_DEFAULT_SEND_CAP,
    max_output_tokens: int = M3_DEFAULT_MAX_OUTPUT_TOKENS,
    max_consecutive_errors: int = 3,
    generations: int = M3_DEFAULT_GENERATIONS,
    shift_generation: int = M3_DEFAULT_SHIFT_GENERATION,
    shuffle_prompt_evidence: bool = True,
    credential_provider: Callable[[], str],
    http_post: HttpPost | None = None,
) -> tuple[dict[str, Any], Path]:
    """Run all confirmatory seeds for one model and persist ``m3-manifest.json``."""

    custody = Path(custody_dir)
    if not custody.is_absolute():
        raise ValueError("custody_dir must be an absolute path")
    model_dir = custody / "m3" / model
    model_dir.mkdir(parents=True, exist_ok=True)

    # Always record the offline negative control (0 live sends).
    ctrl = run_m2_comparison(
        MultiHopConfig(
            seed=seeds[0],
            generations=generations,
            shift_generation=None,
            enable_multi_hop=False,
        )
    )
    ctrl_claim = "SUPPORTED" if ctrl["contextgraph_minus_flat_later"] == 0.0 else "NULL"

    seed_runs: list[dict[str, Any]] = []
    for seed in seeds:
        seed_runs.append(
            _run_m3_single_seed(
                seed=seed,
                model_dir=model_dir,
                model=model,
                endpoint_url=endpoint_url,
                send_cap=send_cap,
                max_output_tokens=max_output_tokens,
                max_consecutive_errors=max_consecutive_errors,
                generations=generations,
                shift_generation=shift_generation,
                shuffle_prompt_evidence=shuffle_prompt_evidence,
                credential_provider=credential_provider,
                http_post=http_post,
            )
        )

    verdict = _classify_m3_verdicts(seed_runs)
    verdict["claims"]["M3-CTRL"] = ctrl_claim

    manifest: dict[str, Any] = {
        "schema": M3_MANIFEST_SCHEMA,
        "arena": M2_ARENA_SCENARIO_ID,
        "git_commit": _current_git_commit(),
        "model": model,
        "seeds": list(seeds),
        "generations": generations,
        "shift_generation": shift_generation,
        "shuffle_prompt_evidence": shuffle_prompt_evidence,
        "max_output_tokens": max_output_tokens,
        "send_cap_per_seed": send_cap,
        "offline_negative_control": {
            "enable_multi_hop": False,
            "contextgraph_minus_flat_later": ctrl["contextgraph_minus_flat_later"],
            "all_replays_matched": ctrl["all_replays_matched"],
            "verdict": ctrl_claim,
        },
        "verdict": verdict,
        "runs": seed_runs,
    }
    manifest_path = model_dir / "m3-manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    return manifest, manifest_path


def verify_m3_manifest(manifest_path: str | Path) -> dict[str, Any]:
    """Independently verify every SHA-256 digest and SQLite replay offline."""

    path = Path(manifest_path)
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if manifest.get("schema") != M3_MANIFEST_SCHEMA:
        return {
            "verified": False,
            "manifest": str(path),
            "mismatches": [f"unexpected schema: {manifest.get('schema')!r}"],
        }

    machine = build_living_ops_machine()
    mismatches: list[str] = []
    checked_sqlite = 0
    checked_ledgers = 0

    for run in manifest.get("runs", []):
        seed = run.get("seed")
        ledger_path = Path(run["send_ledger"])
        if not ledger_path.exists():
            mismatches.append(f"seed {seed}: missing send_ledger {ledger_path}")
        else:
            checked_ledgers += 1
            actual_ledger_sha = _sha256_file(ledger_path)
            if actual_ledger_sha != run.get("send_ledger_sha256"):
                mismatches.append(f"seed {seed}: send_ledger SHA-256 mismatch")

        for arm_name, arm_data in run.get("arms", {}).items():
            sqlite_path = Path(arm_data["kernel_sqlite"])
            if not sqlite_path.exists():
                mismatches.append(f"seed {seed} {arm_name}: missing sqlite {sqlite_path}")
                continue
            checked_sqlite += 1
            actual_sha = _sha256_file(sqlite_path)
            if actual_sha != arm_data.get("kernel_sqlite_sha256"):
                mismatches.append(f"seed {seed} {arm_name}: sqlite SHA-256 mismatch")
                continue
            key_hex = arm_data.get("commitment_key_hex")
            commitment_key = bytes.fromhex(key_hex) if key_hex else None
            try:
                store = KernelStore(sqlite_path, commitment_key=commitment_key)
                try:
                    replayed = replay_branch(store, arm_data["branch_id"], machine)
                finally:
                    store.close()
            except ValueError as exc:
                mismatches.append(f"seed {seed} {arm_name}: replay error ({exc})")
                continue
            if replayed.final_public_state_sha256 != arm_data.get("final_public_state_sha256"):
                mismatches.append(f"seed {seed} {arm_name}: final_public_state_sha256 mismatch")
            if not replayed.all_checkpoints_matched:
                mismatches.append(f"seed {seed} {arm_name}: checkpoint replay mismatch")

    return {
        "verified": len(mismatches) == 0,
        "manifest": str(path),
        "model": manifest.get("model"),
        "checked_ledgers": checked_ledgers,
        "checked_sqlite_files": checked_sqlite,
        "mismatches": mismatches,
        "claims": manifest.get("verdict", {}).get("claims", {}),
    }


def _main() -> int:
    parser = argparse.ArgumentParser(description="Living Ops v0.2 M3 Court Mode runner")
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--custody-dir", type=Path, default=None)
    parser.add_argument("--model", type=str, default=M3_DEFAULT_MODEL)
    parser.add_argument(
        "--seeds",
        type=str,
        default=",".join(str(s) for s in M3_DEFAULT_SEEDS),
    )
    parser.add_argument("--endpoint-url", type=str, default=DEFAULT_ENDPOINT_URL)
    parser.add_argument("--send-cap", type=int, default=M3_DEFAULT_SEND_CAP)
    parser.add_argument("--max-output-tokens", type=int, default=M3_DEFAULT_MAX_OUTPUT_TOKENS)
    parser.add_argument("--max-consecutive-errors", type=int, default=3)
    parser.add_argument("--generations", type=int, default=M3_DEFAULT_GENERATIONS)
    parser.add_argument("--shift-generation", type=int, default=M3_DEFAULT_SHIFT_GENERATION)
    parser.add_argument("--no-shuffle", action="store_true")
    args = parser.parse_args()

    if args.verify_only:
        if args.manifest is None:
            parser.error("--manifest is required with --verify-only")
        result = verify_m3_manifest(args.manifest)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result["verified"] else 1

    if args.custody_dir is None:
        parser.error("--custody-dir is required unless --verify-only is used")
    if not os.environ.get("ZAI_API_KEY"):
        parser.error("ZAI_API_KEY must be provided through the environment")

    seed_tuple = tuple(int(item.strip()) for item in args.seeds.split(",") if item.strip())
    manifest, manifest_path = run_m3_court_for_model(
        custody_dir=args.custody_dir,
        model=args.model,
        seeds=seed_tuple,
        endpoint_url=args.endpoint_url,
        send_cap=args.send_cap,
        max_output_tokens=args.max_output_tokens,
        max_consecutive_errors=args.max_consecutive_errors,
        generations=args.generations,
        shift_generation=args.shift_generation,
        shuffle_prompt_evidence=not args.no_shuffle,
        credential_provider=lambda: os.environ["ZAI_API_KEY"],
    )
    print(
        json.dumps(
            {
                "manifest_path": str(manifest_path),
                "model": manifest["model"],
                "seeds": manifest["seeds"],
                "verdict": manifest["verdict"],
                "offline_negative_control": manifest["offline_negative_control"],
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
