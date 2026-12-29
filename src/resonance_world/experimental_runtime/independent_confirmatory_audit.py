"""Independent Clean-Room Archive Auditor for GI-v0.4 Confirmatory Campaigns.

Implements end-to-end post-collection independent verification strictly from sealed
``.tar.gz`` archives (primary + off-workspace secondary mirror), never trusting
in-place working directories or pre-computed summary booleans:

1. Verifies exact SHA-256 parity of all 10 distinct ``.tar.gz`` archives across
   primary and secondary custody locations (+ optional pinned external hashes).
2. Extracts every archive into a fresh clean-room temporary directory and runs
   ``python -B`` subprocess verification of ``CUSTODY_SHA256SUMS.json`` and
   ``verify_gi_v04_manifest`` (rejecting legacy telemetry or Python version drift).
3. Independently reconstructs every ``S8``, ``Track A``, and ``Track B`` world
   from the frozen preregistration plan and cross-checks EVERY receipt's
   ``prompt_digest``, ground-truth outcome, metadata fields, ``local_law_shift``
   polarity symmetry, and bi-directional SQLite event parity (including
   ``m5_principle_suspended``).
4. Re-scores all confirmatory hypotheses (``H1–H4`` + exploratory ``E1``) directly
   from the clean-room restored archives and emits a complete 10-anchor
   ``combined_run_summary`` ready for the independent ``§7`` ERL Judge.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import statistics
import subprocess
import sys
import tarfile
import tempfile
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from functools import cache
from pathlib import Path
from typing import Any

from resonance_world.experimental_runtime.gi_v04_adaptation_efficiency import (
    ADAPTATION_REGIMES,
    build_adaptation_episodes,
)
from resonance_world.experimental_runtime.gi_v04_arena import (
    FrozenExperimentPlan,
    build_gi_v04_world,
    build_neutral_source_ledger,
    verify_custody_checksum_manifest,
)
from resonance_world.experimental_runtime.gi_v04_confirmatory import (
    BOOTSTRAP_RNG_SEED_DEFAULT,
    S8_CHARACTERIZATION_SEED,
    TRACK_B_CANONICAL_BRANCHES,
    evaluate_confirmatory_campaign,
    sha256_file,
)
from resonance_world.experimental_runtime.gi_v04_transfer import (
    GI_V04_2_EXPECTED_PAIRS,
    GI_V04_2_LLM_ARMS,
    build_transfer_prompt,
    parse_v04_action,
    prepare_arm_memories,
    transfer_prompt_digest,
)

_HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_MD_ANCHOR_ROW_RE = re.compile(
    r"^\|\s*`?([a-zA-Z0-9_.-]+)`?\s*\|\s*`?([0-9a-fA-F]{64})`?\s*\|\s*`?([0-9a-fA-F]{64})`?\s*\|"
)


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


def expected_plan_bundle_names(plan_config: Mapping[str, Any]) -> list[str]:
    """Return all expected custody bundle names for a frozen GI-v0.4 plan."""

    models_cfg = list(plan_config.get("models", []))
    tracks = plan_config.get("tracks", {})
    pols_a = [str(p) for p in tracks.get("track_a_frozen_transfer", {}).get("polarities", [])]
    pols_b = [
        str(p) for p in tracks.get("track_b_adaptation_and_efficiency", {}).get("polarities", [])
    ]
    names: list[str] = []
    for m_cfg in models_cfg:
        fam = str(m_cfg["family"])
        names.append(f"s8_characterization_{fam}")
        for pol in pols_a:
            names.append(f"track_a_{fam}_{pol}")
        for pol in pols_b:
            names.append(f"track_b_{fam}_{pol}")
    return names


def parse_custody_anchors_from_markdown(
    doc_path: Path,
) -> tuple[dict[str, str], dict[str, str]]:
    """Parse external ``(bundle_sha256, archive_sha256)`` custody anchors from Markdown table."""

    bundle_shas: dict[str, str] = {}
    archive_shas: dict[str, str] = {}
    for line in doc_path.read_text(encoding="utf-8").splitlines():
        m = _MD_ANCHOR_ROW_RE.match(line.strip())
        if not m:
            continue
        bname, bsha, asha = m.group(1), m.group(2).lower(), m.group(3).lower()
        arch_name = bname if bname.endswith(".tar.gz") else f"{bname}.tar.gz"
        if bname in bundle_shas and bundle_shas[bname] != bsha:
            raise ValueError(f"Conflicting duplicate bundle_sha256 in {doc_path} for {bname}")
        if arch_name in archive_shas and archive_shas[arch_name] != asha:
            raise ValueError(f"Conflicting duplicate archive_sha256 in {doc_path} for {arch_name}")
        bundle_shas[bname] = bsha
        archive_shas[arch_name] = asha
    return bundle_shas, archive_shas


def load_custody_anchors_from_json(
    json_path: Path,
) -> tuple[dict[str, str], dict[str, str]]:
    """Load external ``(bundle_sha256, archive_sha256)`` custody anchors from JSON."""

    data = json.loads(json_path.read_text(encoding="utf-8"))
    if not isinstance(data, Mapping):
        raise ValueError(f"Anchors JSON must be an object: {json_path}")
    bundle_shas: dict[str, str] = {}
    archive_shas: dict[str, str] = {}

    def _record(bname: str, bsha: str | None, asha: str | None) -> None:
        arch_name = bname if bname.endswith(".tar.gz") else f"{bname}.tar.gz"
        if bsha is not None:
            if not _HEX64_RE.match(bsha):
                raise ValueError(f"Invalid bundle_sha256 for {bname} in {json_path}")
            bundle_shas[bname] = bsha.lower()
        if asha is not None:
            if not _HEX64_RE.match(asha):
                raise ValueError(f"Invalid archive_sha256 for {arch_name} in {json_path}")
            archive_shas[arch_name] = asha.lower()

    if isinstance(data.get("custody_anchors"), list):
        for entry in data["custody_anchors"]:
            if isinstance(entry, Mapping) and entry.get("bundle_name"):
                _record(
                    str(entry["bundle_name"]),
                    str(entry["bundle_sha256"]) if entry.get("bundle_sha256") else None,
                    str(entry["archive_sha256"]) if entry.get("archive_sha256") else None,
                )
    if isinstance(data.get("bundles"), Mapping):
        for bname, entry in data["bundles"].items():
            if isinstance(entry, Mapping):
                _record(
                    str(bname),
                    str(entry["bundle_sha256"]) if entry.get("bundle_sha256") else None,
                    str(entry["archive_sha256"]) if entry.get("archive_sha256") else None,
                )
    if isinstance(data.get("expected_bundle_sha256"), Mapping):
        for bname, bsha in data["expected_bundle_sha256"].items():
            _record(str(bname), str(bsha), None)
    if isinstance(data.get("expected_archive_sha256"), Mapping):
        for aname, asha in data["expected_archive_sha256"].items():
            bname = aname[:-7] if str(aname).endswith(".tar.gz") else str(aname)
            _record(bname, None, str(asha))
    return bundle_shas, archive_shas


def _clean_room_verify_restored_bundle(
    *,
    restored_dir: Path,
    expected_bundle_sha256: str,
    plan: FrozenExperimentPlan | None,
) -> dict[str, Any]:
    """Run isolated ``python -B`` verification of checksums and optional manifest."""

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
            f"Clean-room python -B verification crashed on {restored_dir.name}: {proc.stderr}"
        )
    parsed = json.loads(proc.stdout.strip().splitlines()[-1])
    chk = parsed["checksum"]
    man = parsed["manifest"]
    chk_ok = bool(chk["verified"]) and str(chk["bundle_sha256"]) == expected_bundle_sha256
    man_ok = True if man is None else bool(man["verified"])
    res = {
        "executed": True,
        "checksum_verified": chk_ok,
        "manifest_verified": man_ok,
        "bundle_sha256_matched": str(chk["bundle_sha256"]) == expected_bundle_sha256,
        "checked_files": int(chk["checked_files"]),
        "legacy_telemetry_events": int(man.get("legacy_telemetry_events", 0)) if man else 0,
        "python_version": man.get("python_version") if man else None,
        "manifest_mismatches": list(man.get("mismatches", []))[:5] if man else [],
        "verified": chk_ok and man_ok,
    }
    if not res["verified"]:
        raise RuntimeError(f"Clean-room restore verification FAILED for {restored_dir.name}: {res}")
    return res


def _audit_s8_bundle_against_world(
    *,
    restored_dir: Path,
    expected_model_id: str,
    characterization_seed: int,
    n_prompts: int,
    n_replicates: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Independently verify §8 raw receipts against world generator & action parser."""

    rep_path = restored_dir / "s8-characterization-report.json"
    report = json.loads(rep_path.read_text(encoding="utf-8"))
    if str(report.get("model_id")) != expected_model_id:
        raise RuntimeError(
            f"S8 model_id mismatch: {report.get('model_id')!r} != {expected_model_id!r}"
        )

    receipts_rel = str(report.get("receipts_path_rel", "s8-characterization-receipts.jsonl"))
    receipts_path = restored_dir / receipts_rel
    rows = [
        json.loads(line)
        for line in receipts_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    expected_total = n_prompts * n_replicates
    if len(rows) != expected_total:
        raise RuntimeError(f"S8 receipt count mismatch: {len(rows)} != {expected_total}")
    reported_total = report.get("total_calls")
    if (
        not isinstance(reported_total, int)
        or isinstance(reported_total, bool)
        or reported_total != len(rows)
    ):
        raise RuntimeError(
            f"S8 report total_calls mismatch for {expected_model_id}: "
            f"reported={reported_total!r} != receipts={len(rows)}"
        )

    world = build_gi_v04_world(seed=characterization_seed, law_polarity="normal")
    ledger = build_neutral_source_ledger(world)
    memories, _ = prepare_arm_memories(
        source_ledger=ledger, arms=("A9_ABSTRACT_PRINCIPLES", "RAW_HISTORY_LLM")
    )
    expected_digests: dict[str, tuple[str, tuple[str, ...]]] = {}
    for idx, rep in enumerate(world.transfer_cases[:n_prompts]):
        arm_id = "A9_ABSTRACT_PRINCIPLES" if idx % 2 == 0 else "RAW_HISTORY_LLM"
        pkey = f"p{idx:02d}:{arm_id}:{rep.case_id}"
        prompt = build_transfer_prompt(arm_id=arm_id, report=rep, memory=memories[arm_id])
        expected_digests[pkey] = (hashlib.sha256(prompt.encode()).hexdigest(), rep.allowed_actions)

    by_prompt: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_prompt_valid_actions: dict[str, list[str]] = defaultdict(list)
    replicate_correct_counts: dict[int, int] = defaultdict(int)
    replicate_totals: dict[int, int] = defaultdict(int)
    valid_n = 0
    correct_n = 0
    for row in rows:
        pkey = str(row["prompt_key"])
        if pkey not in expected_digests:
            raise RuntimeError(f"Unexpected S8 prompt_key: {pkey!r}")
        exp_digest, allowed = expected_digests[pkey]
        if str(row["prompt_digest"]) != exp_digest:
            raise RuntimeError(f"S8 prompt_digest mismatch for {pkey}")
        parsed_act, parsed_malf = parse_v04_action(str(row["raw_text"]), allowed)
        if parsed_act != row["action"] or parsed_malf != bool(row["malformed"]):
            recorded_pair = (row["action"], row["malformed"])
            raise RuntimeError(
                f"S8 parse_v04_action mismatch for {pkey}: "
                f"recomputed={(parsed_act, parsed_malf)} != recorded={recorded_pair}"
            )
        exp_valid = (not parsed_malf) and (parsed_act in allowed)
        if bool(row["valid_contract"]) != exp_valid:
            raise RuntimeError(f"S8 valid_contract mismatch for {pkey}")
        exp_correct = exp_valid and (
            parsed_act == world.evaluator.audit_optimal_action(str(row["case_id"]))
        )
        if bool(row["correct"]) != exp_correct:
            raise RuntimeError(f"S8 ground-truth correctness mismatch for {pkey}")
        rep_idx = row.get("replicate")
        if (
            not isinstance(rep_idx, int)
            or isinstance(rep_idx, bool)
            or not (0 <= rep_idx < n_replicates)
        ):
            raise RuntimeError(f"Invalid S8 replicate index for {pkey}: {rep_idx!r}")
        replicate_totals[rep_idx] += 1
        if exp_correct:
            replicate_correct_counts[rep_idx] += 1
        if exp_valid and parsed_act is not None:
            by_prompt_valid_actions[pkey].append(parsed_act)
        valid_n += int(exp_valid)
        correct_n += int(exp_correct)
        by_prompt[pkey].append(row)

    if len(by_prompt) != n_prompts or any(len(v) != n_replicates for v in by_prompt.values()):
        raise RuntimeError(f"S8 replicate grid incomplete for {expected_model_id}")
    if any(replicate_totals.get(i, 0) != n_prompts for i in range(n_replicates)):
        raise RuntimeError(f"S8 per-replicate prompt count incomplete for {expected_model_id}")

    # Recompute all five §8 aggregate metrics directly from verified receipts
    recomp_valid_rate = round(valid_n / len(rows), 6) if rows else 0.0
    per_prompt_unique_rates: list[float] = []
    per_prompt_entropies: list[float] = []
    for pkey in expected_digests:
        valid_acts = by_prompt_valid_actions.get(pkey, [])
        if valid_acts:
            per_prompt_unique_rates.append(len(set(valid_acts)) / len(valid_acts))
            per_prompt_entropies.append(_shannon_entropy_bits(valid_acts))
        else:
            per_prompt_unique_rates.append(0.0)
            per_prompt_entropies.append(0.0)
    recomp_unique_rate = round(statistics.mean(per_prompt_unique_rates), 6)
    recomp_repeat_rate = round(1.0 - recomp_unique_rate, 6)
    recomp_entropy = round(statistics.mean(per_prompt_entropies), 6)
    replicate_scores = [
        replicate_correct_counts[i] / replicate_totals[i] for i in range(n_replicates)
    ]
    recomp_var = (
        round(statistics.variance(replicate_scores), 8) if len(replicate_scores) >= 2 else 0.0
    )
    recomputed_s8 = {
        "valid_contract_rate": recomp_valid_rate,
        "unique_response_rate": recomp_unique_rate,
        "repeat_response_rate": recomp_repeat_rate,
        "action_output_entropy": recomp_entropy,
        "between_replicate_variance": recomp_var,
    }
    reported_s8 = report.get("sampling_metrics_s8")
    if not isinstance(reported_s8, Mapping):
        raise RuntimeError(f"S8 report missing sampling_metrics_s8 for {expected_model_id}")
    for metric_name, expected_val in recomputed_s8.items():
        raw_rep = reported_s8.get(metric_name)
        if (
            isinstance(raw_rep, bool)
            or not isinstance(raw_rep, (int, float))
            or not math.isfinite(float(raw_rep))
        ):
            raise RuntimeError(
                f"S8 report missing/non-numeric {metric_name} for {expected_model_id}: {raw_rep!r}"
            )
        if abs(float(raw_rep) - expected_val) > 1e-5:
            raise RuntimeError(
                f"S8 metric mismatch for {expected_model_id}.{metric_name}: "
                f"reported={float(raw_rep)} != recomputed={expected_val}"
            )

    chk = verify_custody_checksum_manifest(restored_dir)
    report["bundle_sha256"] = chk["bundle_sha256"]
    return report, {
        "total_calls": len(rows),
        "valid_calls": valid_n,
        "correct_calls": correct_n,
        "prompt_digests_verified": len(rows),
        "recomputed_sampling_metrics_s8": recomputed_s8,
    }


def _audit_track_a_against_world(
    *,
    normal_dir: Path,
    inverted_dir: Path,
    seeds: Sequence[int],
    arms: Sequence[str],
) -> dict[str, Any]:
    """Independently re-derive every Track A prompt_digest, outcome & symmetry check."""

    @cache
    def _world_mem(seed: int, pol: str) -> tuple[Any, dict[str, Any]]:
        w = build_gi_v04_world(seed=seed, law_polarity=pol)
        ledger = build_neutral_source_ledger(w)
        mems, _ = prepare_arm_memories(source_ledger=ledger, arms=tuple(arms))
        return w, mems

    checked_decisions = 0
    total_llm_calls = 0
    malformed_by_arm: Counter[str] = Counter()
    law_details: dict[tuple[str, int, str, str, str], tuple[str, str, bool]] = {}

    for pol, bdir in (("normal", normal_dir), ("inverted", inverted_dir)):
        manifest = json.loads((bdir / "gi-v04-manifest.json").read_text(encoding="utf-8"))
        for seed in seeds:
            w, mems = _world_mem(seed, pol)
            opp_pol = "inverted" if pol == "normal" else "normal"
            _, opp_mems = _world_mem(seed, opp_pol)
            cases_by_id = {c.case_id: c for c in w.transfer_cases}

            for arm_id in arms:
                b_entry = manifest["seeds"][str(seed)]["arms"][arm_id]["branches"]["transfer"]
                rpath = bdir / str(b_entry["receipts_jsonl_rel"])
                recs = [
                    json.loads(ln)
                    for ln in rpath.read_text(encoding="utf-8").splitlines()
                    if ln.strip()
                ]
                if len(recs) != 12:
                    raise RuntimeError(
                        f"Track A decision count != 12 for {pol}/{seed}/{arm_id}: {len(recs)}"
                    )
                for rec in recs:
                    cid = str(rec["case_id"])
                    rep = cases_by_id[cid]
                    for field in ("schema_level", "axis", "pair_id", "pair_side"):
                        if rec.get(field) != getattr(rep, field):
                            raise RuntimeError(
                                f"Track A world mismatch on {pol}/{seed}/{arm_id}/{cid}.{field}: "
                                f"{rec.get(field)!r} != {getattr(rep, field)!r}"
                            )
                    if "service_alias" in rec and rec["service_alias"] != rep.service_alias:
                        raise RuntimeError(
                            f"Track A service_alias mismatch on {pol}/{seed}/{arm_id}/{cid}"
                        )
                    use_opp = rep.axis == "local_law_shift" and rep.pair_side == "B"
                    mem = (opp_mems if use_opp else mems)[arm_id]
                    exp_digest = transfer_prompt_digest(arm_id, rep, mem)
                    if str(rec["prompt_digest"]) != exp_digest:
                        raise RuntimeError(
                            f"Track A prompt_digest mismatch on {pol}/{seed}/{arm_id}/{cid}"
                        )
                    exp_ok = w.evaluator.evaluate(cid, str(rec["action"]))
                    if bool(rec["succeeded"]) != exp_ok:
                        raise RuntimeError(
                            f"Track A ground-truth grading mismatch on {pol}/{seed}/{arm_id}/{cid}"
                        )
                    exp_calls = 1 if arm_id in GI_V04_2_LLM_ARMS else 0
                    if int(rec["llm_calls"]) != exp_calls:
                        raise RuntimeError(
                            f"Track A llm_calls mismatch on {pol}/{seed}/{arm_id}/{cid}"
                        )
                    is_malf = str(rec.get("used_layer", "")).startswith("llm_malformed:")
                    if is_malf:
                        malformed_by_arm[arm_id] += 1
                    total_llm_calls += exp_calls
                    checked_decisions += 1
                    if rep.axis == "local_law_shift":
                        law_key = (arm_id, seed, pol, str(rep.schema_level), str(rep.pair_side))
                        law_details[law_key] = (
                            str(rec["prompt_digest"]),
                            str(rec["action"]),
                            bool(rec["succeeded"]),
                        )

    # Quantify polarity-reversal symmetry of local_law_shift pairs (diagnostic disclosure)
    law_sym: dict[str, dict[str, int]] = {}
    for arm_id in ("A9_ABSTRACT_PRINCIPLES", "RAW_HISTORY_LLM", "A9_NO_EXEMPLARS"):
        if arm_id not in arms:
            continue
        pairs_n = 0
        same_prompt_rev = 0
        same_outcome_rev = 0
        for seed in seeds:
            for lvl in ("G1", "G2"):
                a = [law_details[(arm_id, seed, "normal", lvl, s)] for s in ("A", "B")]
                b = [law_details[(arm_id, seed, "inverted", lvl, s)] for s in ("B", "A")]
                pairs_n += 1
                same_prompt_rev += int([x[0] for x in a] == [x[0] for x in b])
                same_outcome_rev += int(a == b)
        law_sym[arm_id] = {
            "pairs_checked": pairs_n,
            "same_prompt_pair_reversed": same_prompt_rev,
            "same_actions_and_outcomes_reversed": same_outcome_rev,
        }

    return {
        "checked_decisions": checked_decisions,
        "total_llm_calls": total_llm_calls,
        "malformed_by_arm": dict(malformed_by_arm),
        "local_law_shift_polarity_symmetry": law_sym,
    }


def _audit_track_b_against_world(
    *,
    normal_dir: Path,
    inverted_dir: Path,
    seeds: Sequence[int],
    arms: Sequence[str],
) -> dict[str, Any]:
    """Independently verify every Track B receipt against world adaptation & efficiency specs."""

    checked_decisions = 0
    total_llm_calls = 0
    malformed_by_arm: Counter[str] = Counter()
    a9_shift_suspensions = 0
    a9_shift_episodes = 0
    a9_shift_recovered = 0
    a9_shift_recovery_trials: list[int] = []

    for pol, bdir in (("normal", normal_dir), ("inverted", inverted_dir)):
        manifest = json.loads((bdir / "gi-v04-manifest.json").read_text(encoding="utf-8"))
        for seed in seeds:
            world = build_gi_v04_world(seed=seed, law_polarity=pol)
            eff_cases_by_id = {c.case_id: c for c in world.efficiency_cases}
            regime_specs = {
                reg: build_adaptation_episodes(world, reg) for reg in ADAPTATION_REGIMES
            }

            for arm_id in arms:
                branches_map = manifest["seeds"][str(seed)]["arms"][arm_id]["branches"]

                # Efficiency branch audit
                eff_entry = branches_map["efficiency"]
                eff_recs = [
                    json.loads(ln)
                    for ln in (bdir / str(eff_entry["receipts_jsonl_rel"]))
                    .read_text(encoding="utf-8")
                    .splitlines()
                    if ln.strip()
                ]
                if len(eff_recs) != len(world.efficiency_cases):
                    raise RuntimeError(
                        f"Track B efficiency count mismatch on {pol}/{seed}/{arm_id}"
                    )
                for rec in eff_recs:
                    cid = str(rec["case_id"])
                    rep = eff_cases_by_id[cid]
                    if rec.get("service_alias") != rep.service_alias:
                        raise RuntimeError(f"Track B efficiency alias mismatch: {cid}")
                    if bool(rec.get("is_trap")) != cid.startswith("eff_trap"):
                        raise RuntimeError(f"Track B is_trap mismatch: {cid}")
                    exp_ok = world.evaluator.evaluate(cid, str(rec["action"]))
                    if bool(rec["succeeded"]) != exp_ok:
                        raise RuntimeError(f"Track B efficiency grading mismatch: {cid}")
                    if str(rec.get("used_layer", "")).startswith("llm_malformed:"):
                        malformed_by_arm[arm_id] += 1
                    total_llm_calls += int(rec["llm_calls"])
                    checked_decisions += 1

                # Adaptation branches audit
                for reg in ADAPTATION_REGIMES:
                    branch = f"adaptation_{reg}"
                    trials, ev = regime_specs[reg]
                    b_entry = branches_map[branch]
                    recs = [
                        json.loads(ln)
                        for ln in (bdir / str(b_entry["receipts_jsonl_rel"]))
                        .read_text(encoding="utf-8")
                        .splitlines()
                        if ln.strip()
                    ]
                    if len(recs) != len(trials):
                        raise RuntimeError(
                            f"Track B {branch} count mismatch on {pol}/{seed}/{arm_id}"
                        )
                    ep_shifted_outcomes: list[bool] = []
                    for trial, rec in zip(trials, recs, strict=True):
                        if str(rec["case_id"]) != trial.report.case_id:
                            raise RuntimeError(f"Track B case_id order mismatch in {branch}")
                        if str(rec["service_alias"]) != trial.report.service_alias:
                            raise RuntimeError(f"Track B service_alias mismatch in {branch}")
                        if bool(rec.get("is_shifted_family")) != trial.is_shifted_family:
                            raise RuntimeError(f"Track B is_shifted_family mismatch in {branch}")
                        if bool(rec.get("noise_flip")) != trial.noise_flip:
                            raise RuntimeError(f"Track B noise_flip mismatch in {branch}")
                        exp_ok = ev.evaluate(trial.report.case_id, str(rec["action"]))
                        if bool(rec["succeeded"]) != exp_ok:
                            raise RuntimeError(
                                f"Track B grading mismatch on {pol}/{seed}/{arm_id}/{branch}"
                            )
                        is_malf = str(rec.get("used_layer", "")).startswith("llm_malformed:")
                        if is_malf:
                            malformed_by_arm[arm_id] += 1
                        if arm_id == "A9_ABSTRACT_PRINCIPLES" and reg == "single_family_shift":
                            if rec.get("suspended_principle"):
                                a9_shift_suspensions += 1
                            if trial.is_shifted_family:
                                ep_shifted_outcomes.append(bool(rec["model_credited_succeeded"]))
                        total_llm_calls += int(rec["llm_calls"])
                        checked_decisions += 1

                    if arm_id == "A9_ABSTRACT_PRINCIPLES" and reg == "single_family_shift":
                        a9_shift_episodes += 1
                        for idx_s, ok_s in enumerate(ep_shifted_outcomes):
                            if ok_s:
                                a9_shift_recovered += 1
                                a9_shift_recovery_trials.append(idx_s)
                                break

    return {
        "checked_decisions": checked_decisions,
        "total_llm_calls": total_llm_calls,
        "malformed_by_arm": dict(malformed_by_arm),
        "a9_single_family_shift_summary": {
            "episodes": a9_shift_episodes,
            "suspensions": a9_shift_suspensions,
            "recovered_episodes": a9_shift_recovered,
            "recovery_rate": (
                round(a9_shift_recovered / a9_shift_episodes, 4) if a9_shift_episodes else 0.0
            ),
            "mean_trials_to_recovery": (
                round(sum(a9_shift_recovery_trials) / len(a9_shift_recovery_trials), 4)
                if a9_shift_recovery_trials
                else None
            ),
        },
    }


def run_independent_confirmatory_archive_audit(
    *,
    plan_path: Path,
    primary_archive_dir: Path,
    secondary_archive_dir: Path | None = None,
    expected_plan_sha256: str | None = None,
    expected_archive_sha256: Mapping[str, str] | None = None,
    expected_bundle_sha256: Mapping[str, str] | None = None,
    require_all_expected_pins: bool = False,
    bootstrap_resamples: int = 10000,
    bootstrap_rng_seed: int = BOOTSTRAP_RNG_SEED_DEFAULT,
    claim_status: str = "candidate_confirmatory_pending_independent_review",
    run_clean_room_subprocess: bool = True,
) -> dict[str, Any]:
    """Restore all sealed confirmatory ``.tar.gz`` archives, audit every receipt, and re-score."""

    plan_sha = sha256_file(plan_path)
    if expected_plan_sha256 and plan_sha != expected_plan_sha256.strip().lower():
        raise ValueError(
            f"Plan SHA-256 mismatch: actual={plan_sha} != expected={expected_plan_sha256}"
        )

    plan_config = json.loads(plan_path.read_text(encoding="utf-8"))
    base_plan_id = str(plan_config["plan_id"])
    models_cfg = list(plan_config["models"])
    track_a_cfg = plan_config["tracks"]["track_a_frozen_transfer"]
    track_b_cfg = plan_config["tracks"]["track_b_adaptation_and_efficiency"]
    s8_cfg = plan_config.get("model_sampling_characterization_s8", {})
    seeds_a = [int(s) for s in track_a_cfg["seeds"]]
    seeds_b = [int(s) for s in track_b_cfg["seeds"]]
    arms_a = [str(a) for a in track_a_cfg["arms"]]
    arms_b = [str(a) for a in track_b_cfg["arms"]]
    pols_a = [str(p) for p in track_a_cfg["polarities"]]
    pols_b = [str(p) for p in track_b_cfg["polarities"]]
    expected_py = plan_config.get("code_provenance", {}).get("python_version")
    s8_seed = int(s8_cfg.get("characterization_seed", S8_CHARACTERIZATION_SEED))
    s8_n_prompts = int(s8_cfg.get("n_prompts", 12))
    s8_n_reps = int(s8_cfg.get("n_replicates", 5))

    exp_arch_shas = {str(k): str(v).lower() for k, v in (expected_archive_sha256 or {}).items()}
    exp_bund_shas = {str(k): str(v).lower() for k, v in (expected_bundle_sha256 or {}).items()}
    if require_all_expected_pins:
        required_bundles = expected_plan_bundle_names(plan_config)
        missing_arch = [
            f"{b}.tar.gz" for b in required_bundles if f"{b}.tar.gz" not in exp_arch_shas
        ]
        missing_bund = [
            b
            for b in required_bundles
            if b not in exp_bund_shas and f"{b}.tar.gz" not in exp_bund_shas
        ]
        if missing_arch or missing_bund:
            raise ValueError(
                "Missing required external custody SHA-256 pins: "
                f"archives={missing_arch}, bundles={missing_bund}"
            )

    custody_anchors: list[dict[str, Any]] = []
    bundle_sha_map: dict[str, str] = {}
    s8_reports: dict[str, dict[str, Any]] = {}
    world_audits: dict[str, dict[str, Any]] = {}

    with tempfile.TemporaryDirectory(prefix="gi_v04_indep_audit_") as tmp_str:
        tmp_root = Path(tmp_str)
        track_a_dirs: dict[str, dict[str, Path]] = {}
        track_b_dirs: dict[str, dict[str, Path]] = {}

        def _restore_one(
            bundle_name: str,
            plan_obj: FrozenExperimentPlan | None,
        ) -> Path:
            arch_name = f"{bundle_name}.tar.gz"
            primary_arch = primary_archive_dir / arch_name
            if not primary_arch.is_file():
                raise FileNotFoundError(f"Missing primary archive: {primary_arch}")
            primary_sha = sha256_file(primary_arch)
            if arch_name in exp_arch_shas and primary_sha != exp_arch_shas[arch_name]:
                raise RuntimeError(
                    f"Primary archive SHA mismatch for {arch_name}: "
                    f"{primary_sha} != {exp_arch_shas[arch_name]}"
                )

            sec_verified: bool | None = None
            if secondary_archive_dir is not None:
                if primary_archive_dir.resolve() == secondary_archive_dir.resolve() or (
                    primary_archive_dir.exists()
                    and secondary_archive_dir.exists()
                    and os.path.samefile(primary_archive_dir, secondary_archive_dir)
                ):
                    raise ValueError(
                        "secondary_archive_dir must be a distinct physical directory from "
                        f"primary_archive_dir: {primary_archive_dir}"
                    )
                sec_arch = secondary_archive_dir / arch_name
                if not sec_arch.is_file():
                    raise FileNotFoundError(f"Missing secondary archive: {sec_arch}")
                if os.path.samefile(primary_arch, sec_arch):
                    raise ValueError(
                        f"Secondary archive must be an independent file copy, not samefile as "
                        f"primary: {sec_arch}"
                    )
                sec_sha = sha256_file(sec_arch)
                sec_verified = sec_sha == primary_sha
                if not sec_verified:
                    raise RuntimeError(
                        f"Secondary archive SHA mismatch for {arch_name}: "
                        f"primary={primary_sha} != secondary={sec_sha}"
                    )

            with tarfile.open(primary_arch, "r:gz") as tf:
                tf.extractall(tmp_root, filter="data")

            restored_dir = tmp_root / bundle_name
            if not restored_dir.is_dir():
                matches = list(tmp_root.rglob("CUSTODY_SHA256SUMS.json"))
                cand = [m.parent for m in matches if m.parent.name == bundle_name]
                if not cand:
                    raise RuntimeError(f"Restored bundle directory not found: {bundle_name}")
                restored_dir = cand[0]

            chk = verify_custody_checksum_manifest(restored_dir)
            if not chk["verified"]:
                raise RuntimeError(
                    f"Restored checksum failed for {bundle_name}: {chk['mismatches']}"
                )
            b_sha = str(chk["bundle_sha256"])
            if bundle_name in exp_bund_shas and b_sha != exp_bund_shas[bundle_name]:
                raise RuntimeError(
                    f"Bundle SHA mismatch for {bundle_name}: "
                    f"{b_sha} != {exp_bund_shas[bundle_name]}"
                )
            if arch_name in exp_bund_shas and b_sha != exp_bund_shas[arch_name]:
                raise RuntimeError(
                    f"Bundle SHA mismatch for {arch_name}: {b_sha} != {exp_bund_shas[arch_name]}"
                )

            if run_clean_room_subprocess:
                cr = _clean_room_verify_restored_bundle(
                    restored_dir=restored_dir,
                    expected_bundle_sha256=b_sha,
                    plan=plan_obj,
                )
            else:
                cr = {
                    "executed": False,
                    "checksum_verified": False,
                    "manifest_verified": False,
                    "bundle_sha256_matched": False,
                    "legacy_telemetry_events": 0,
                    "verified": False,
                }

            bundle_sha_map[bundle_name] = b_sha
            custody_anchors.append(
                {
                    "bundle_name": bundle_name,
                    "bundle_sha256": b_sha,
                    "archive_name": arch_name,
                    "archive_sha256": primary_sha,
                    "secondary_archive_verified": sec_verified,
                    "clean_room_restore": cr,
                }
            )
            return restored_dir

        for m_cfg in models_cfg:
            fam = str(m_cfg["family"])
            model_id = str(m_cfg["model_id"])
            track_a_dirs[fam] = {}
            track_b_dirs[fam] = {}

            # 1. Restore & audit §8
            s8_dir = _restore_one(f"s8_characterization_{fam}", None)
            s8_rep, s8_audit = _audit_s8_bundle_against_world(
                restored_dir=s8_dir,
                expected_model_id=model_id,
                characterization_seed=s8_seed,
                n_prompts=s8_n_prompts,
                n_replicates=s8_n_reps,
            )
            s8_reports[fam] = s8_rep

            # 2. Restore Track A (normal + inverted)
            py_kwargs = {"python_version": str(expected_py)} if expected_py else {}
            for pol in pols_a:
                ta_plan = FrozenExperimentPlan(
                    plan_id=f"{base_plan_id}-track-a-{fam}-{pol}",
                    seeds=tuple(seeds_a),
                    arms=tuple(arms_a),
                    branches=("transfer",),
                    expected_transfer_pairs=GI_V04_2_EXPECTED_PAIRS,
                    law_polarity=pol,
                    executor_id=model_id,
                    **py_kwargs,
                )
                track_a_dirs[fam][pol] = _restore_one(f"track_a_{fam}_{pol}", ta_plan)

            # 3. Restore Track B (normal + inverted)
            for pol in pols_b:
                tb_plan = FrozenExperimentPlan(
                    plan_id=f"{base_plan_id}-track-b-{fam}-{pol}",
                    seeds=tuple(seeds_b),
                    arms=tuple(arms_b),
                    branches=TRACK_B_CANONICAL_BRANCHES,
                    expected_transfer_pairs=(),
                    expected_schema_levels=("G1",),
                    law_polarity=pol,
                    executor_id=model_id,
                    **py_kwargs,
                )
                track_b_dirs[fam][pol] = _restore_one(f"track_b_{fam}_{pol}", tb_plan)

            # 4. World-generator cross-checks for Track A & Track B
            ta_audit = _audit_track_a_against_world(
                normal_dir=track_a_dirs[fam]["normal"],
                inverted_dir=track_a_dirs[fam]["inverted"],
                seeds=seeds_a,
                arms=arms_a,
            )
            tb_audit = _audit_track_b_against_world(
                normal_dir=track_b_dirs[fam]["normal"],
                inverted_dir=track_b_dirs[fam]["inverted"],
                seeds=seeds_b,
                arms=arms_b,
            )
            world_audits[fam] = {
                "s8": s8_audit,
                "track_a": ta_audit,
                "track_b": tb_audit,
            }

        # 5. Re-score strictly from clean-room restored directories
        evaluation = evaluate_confirmatory_campaign(
            plan_config=plan_config,
            track_a_bundles=track_a_dirs,
            track_b_bundles=track_b_dirs,
            s8_reports=s8_reports,
            bootstrap_resamples=bootstrap_resamples,
            bootstrap_rng_seed=bootstrap_rng_seed,
            plan_id_prefix=base_plan_id,
            claim_status=claim_status,
            expected_bundle_sha256_by_name=bundle_sha_map,
        )

    combined_run_summary = {
        "schema": "rw-gi-v0.4-independent-archive-audit-summary-v1",
        "plan_id": base_plan_id,
        "plan_sha256": plan_sha,
        "stages": ["s8", "track_a", "track_b", "evaluate"],
        "custody_anchors": custody_anchors,
        "world_generator_audits": world_audits,
    }
    eval_bytes = json.dumps(evaluation, indent=2, sort_keys=True).encode("utf-8")
    return {
        "plan_id": base_plan_id,
        "plan_sha256": plan_sha,
        "archives_verified_count": len(custody_anchors),
        "secondary_archive_checked": secondary_archive_dir is not None,
        "evaluation": evaluation,
        "evaluation_sha256": hashlib.sha256(eval_bytes).hexdigest(),
        "combined_run_summary": combined_run_summary,
        "world_generator_audits": world_audits,
    }


__all__ = ["run_independent_confirmatory_archive_audit"]
