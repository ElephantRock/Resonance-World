"""Offline zero-GPU custody & mandatory restore-drill tests (Item 7 / D2-C2)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from resonance_world.experimental_runtime.gi_v04_arena import (
    GI_V04_CUSTODY_CHECKSUMS_FILENAME,
    FrozenExperimentPlan,
    _resolve_custody_path,
    verify_custody_checksum_manifest,
    verify_gi_v04_manifest,
    write_custody_checksum_manifest,
)
from resonance_world.experimental_runtime.gi_v04_transfer import (
    GI_V04_2_EXPECTED_PAIRS,
    MockTransferLLMBackend,
    _score_arm_receipts,
    run_gi_v04_2_transfer_pilot,
)


def test_gi_v04_custody_archive_delete_and_restore_drill(tmp_path: Path) -> None:
    """Full Item-7 offline restore drill: archive, delete original, restore, verify & negative."""

    orig_dir = tmp_path / "orig-custody"
    arms = ("A9_ABSTRACT_PRINCIPLES", "A9_MINUS_M5")
    plan_id = "gi-v04-2-restore-drill-v1"
    rep = run_gi_v04_2_transfer_pilot(
        custody_dir=orig_dir,
        llm_backend=MockTransferLLMBackend(),
        seeds=(20270401,),
        arms=arms,
        law_polarity="normal",
        plan_id=plan_id,
    )
    assert rep["custody_verification"]["verified"] is True

    # 1. Seal checksum manifest and pack into standalone tar.gz archive
    checksums_path = write_custody_checksum_manifest(orig_dir)
    assert checksums_path.name == GI_V04_CUSTODY_CHECKSUMS_FILENAME
    pre_check = verify_custody_checksum_manifest(orig_dir)
    assert pre_check["verified"] is True, pre_check
    assert pre_check["checked_files"] >= 7

    archive_path = tmp_path / "gi-v04-custody-bundle.tar.gz"
    with tarfile.open(archive_path, "w:gz") as tar:
        for path in sorted(orig_dir.rglob("*")):
            tar.add(path, arcname=path.relative_to(orig_dir).as_posix())

    # 2. Delete original custody directory completely (zero dependency on original paths)
    shutil.rmtree(orig_dir)
    assert not orig_dir.exists()

    # 3. Extract archive to a brand-new clean directory
    restored_dir = tmp_path / "clean-room-restored"
    restored_dir.mkdir()
    with tarfile.open(archive_path, "r:gz") as tar:
        tar.extractall(restored_dir, filter="data")

    # 4. Verify bundle SHA-256 integrity on restored directory
    post_check = verify_custody_checksum_manifest(restored_dir)
    assert post_check["verified"] is True, post_check
    assert post_check["bundle_sha256"] == pre_check["bundle_sha256"]

    # 5. Run plan-bound manifest verification + re-scoring in a fresh isolated Python subprocess
    restored_manifest = restored_dir / "gi-v04-manifest.json"
    plan = FrozenExperimentPlan(
        plan_id=plan_id,
        seeds=(20270401,),
        arms=arms,
        branches=("transfer",),
        expected_transfer_pairs=GI_V04_2_EXPECTED_PAIRS,
        law_polarity="normal",
        executor_id="mock-transfer-llm-v04",
    )
    sub_code = "\n".join(
        [
            "import json",
            "from pathlib import Path",
            "from resonance_world.experimental_runtime.gi_v04_arena import (",
            "    FrozenExperimentPlan, verify_gi_v04_manifest,",
            ")",
            "from resonance_world.experimental_runtime.gi_v04_transfer import (",
            "    GI_V04_2_EXPECTED_PAIRS,",
            ")",
            f"plan = FrozenExperimentPlan(plan_id={plan_id!r}, seeds=(20270401,), "
            f"arms={arms!r}, branches=('transfer',), "
            "expected_transfer_pairs=GI_V04_2_EXPECTED_PAIRS, "
            "law_polarity='normal', executor_id='mock-transfer-llm-v04')",
            f"res = verify_gi_v04_manifest(Path({str(restored_manifest)!r}), plan)",
            "assert res['verified'] is True, res",
            "assert res['legacy_telemetry_events'] == 0, res",
            "assert res['python_version'] == plan.python_version, res",
        ]
    )
    subprocess.run([sys.executable, "-B", "-c", sub_code], check=True, timeout=30)

    # Confirm re-scored arm summaries from restored receipts match pre-archive report exactly
    manifest_data = json.loads(restored_manifest.read_text(encoding="utf-8"))
    for arm_id in arms:
        b_entry = manifest_data["seeds"]["20270401"]["arms"][arm_id]["branches"]["transfer"]
        rel_receipts = restored_dir / Path(b_entry["receipts_jsonl_rel"])
        recs = [
            json.loads(line)
            for line in rel_receipts.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        rescored = _score_arm_receipts(recs)
        assert rescored["decisions_correct"] == rep["arm_summaries"][arm_id]["decisions_correct"]
        assert rescored["pairs_both_correct"] == rep["arm_summaries"][arm_id]["pairs_both_correct"]

    # 6. Negative controls on restored copy:
    # (a) Incompatible python_version -> rejected
    bad_py_plan = FrozenExperimentPlan(
        plan_id=plan_id,
        seeds=(20270401,),
        arms=arms,
        branches=("transfer",),
        expected_transfer_pairs=GI_V04_2_EXPECTED_PAIRS,
        law_polarity="normal",
        executor_id="mock-transfer-llm-v04",
        python_version="3.10.0-incompatible",
    )
    bad_py = verify_gi_v04_manifest(restored_manifest, bad_py_plan)
    assert bad_py["verified"] is False
    assert any("python_version" in m for m in bad_py["mismatches"]), bad_py

    # (b) Path traversal outside custody_root -> rejected directly and via manifest verifier
    with pytest.raises(ValueError, match="escapes root"):
        _resolve_custody_path(restored_dir, "../../etc/x", str(restored_dir / "unused"))

    # (c) Flip 1 byte in a restored receipt -> fails checksum verifier
    a9_entry = manifest_data["seeds"]["20270401"]["arms"]["A9_ABSTRACT_PRINCIPLES"]["branches"][
        "transfer"
    ]
    a9_receipts = restored_dir / Path(a9_entry["receipts_jsonl_rel"])
    orig_bytes = a9_receipts.read_bytes()
    flipped = bytearray(orig_bytes)
    flipped[0] ^= 0x01
    a9_receipts.write_bytes(bytes(flipped))
    bad_sum = verify_custody_checksum_manifest(restored_dir)
    assert bad_sum["verified"] is False
    assert any("sha256 mismatch" in m for m in bad_sum["mismatches"]), bad_sum
    a9_receipts.write_bytes(orig_bytes)

    # (d) Manifest with traversal relative path -> rejected by verify_gi_v04_manifest
    escaped_manifest = json.loads(restored_manifest.read_text(encoding="utf-8"))
    escaped_manifest["seeds"]["20270401"]["arms"]["A9_ABSTRACT_PRINCIPLES"]["branches"][
        "transfer"
    ]["receipts_jsonl_rel"] = "../../etc/x"
    escaped_path = restored_dir / "escaped-manifest.json"
    escaped_path.write_text(json.dumps(escaped_manifest), encoding="utf-8")
    bad_escape = verify_gi_v04_manifest(escaped_path, plan)
    assert bad_escape["verified"] is False
    assert any("escapes root" in m for m in bad_escape["mismatches"]), bad_escape
    escaped_path.unlink()

    # (e) Delete a custody file -> fails both checksum & manifest verifiers
    a9_receipts.unlink()
    missing_sum = verify_custody_checksum_manifest(restored_dir)
    assert missing_sum["verified"] is False
    assert any("missing file" in m for m in missing_sum["mismatches"]), missing_sum
    missing_ver = verify_gi_v04_manifest(restored_manifest, plan)
    assert missing_ver["verified"] is False
    assert any("missing custody files" in m for m in missing_ver["mismatches"]), missing_ver
