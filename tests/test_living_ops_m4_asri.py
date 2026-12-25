"""Offline tests for Living Ops v0.2 Phase M4 (ASRI capability adapter)."""

from __future__ import annotations

import json
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from resonance_world.experimental_runtime.asri_qwen_worker import (
    _mock_answer_from_prompt,
    resolve_local_hf_snapshot,
)
from resonance_world.experimental_runtime.living_ops_m2 import MultiHopConfig
from resonance_world.experimental_runtime.living_ops_m4_asri import (
    ASRI_CONTRACT_VERSION,
    ASRIExecutionReceipt,
    ASRIModelArtifact,
    LMStudioOpenAIBackend,
    MockASRIBackend,
    PersistentSubprocessASRIBackend,
    SubprocessASRIBackend,
    _default_lmstudio_base_url,
    receipt_from_asri_dict,
    run_m4_asri_comparison,
    strip_thinking_tags,
    verify_m4_asri_manifest,
)


def test_m4_asri_offline_comparison_and_compute_accounting() -> None:
    backend = MockASRIBackend()
    report = run_m4_asri_comparison(
        backend,
        MultiHopConfig(seed=20270201, generations=4, shift_generation=3, enable_multi_hop=True),
    )

    assert report["contract_version"] == ASRI_CONTRACT_VERSION
    assert report["all_replays_matched"] is True
    assert report["total_compute"]["estimated_cloud_cost_usd"] == 0.0
    assert report["total_compute"]["calls"] == 72  # 3 arms * 24 rare tasks
    assert report["contextgraph_minus_recency_later"] >= 0.50
    assert report["contextgraph_minus_flat_later"] >= 0.40
    cg = report["arms"]["CONTEXTGRAPH_TOPOLOGY"]
    assert cg["stale_memory_hits"] > 0
    assert cg["post_shift_rare_rate"] > cg["shift_gen_rare_rate"]
    assert cg["compute"]["input_tokens"] > 0
    assert cg["compute"]["output_tokens"] > 0
    assert cg["compute"]["successes_per_1k_output_tokens"] > 0.0


def test_m4_asri_negative_control_ties_when_multihop_disabled() -> None:
    backend = MockASRIBackend()
    report = run_m4_asri_comparison(
        backend,
        MultiHopConfig(seed=20270201, generations=4, shift_generation=None, enable_multi_hop=False),
    )
    assert report["all_replays_matched"] is True
    assert report["contextgraph_minus_flat_later"] == 0.0


def test_m4_asri_privacy_boundary_rejects_chain_of_thought() -> None:
    with pytest.raises(ValueError, match="privacy boundary violation"):
        ASRIExecutionReceipt(
            run_id="r1",
            model_id="asri-mock",
            policy_id="s0",
            input_digest="abc",
            reasoning_iterations=1,
            specialists_activated=(),
            retrieval_count=2,
            verifier_count=0,
            tool_calls=0,
            input_tokens=10,
            output_tokens=2,
            latency_ms=5.0,
            resource_metrics={"chain_of_thought": 1.0},
        )


def test_m4_asri_receipt_adapter_normalizes_asri_contracts_schema() -> None:
    raw_asri_receipt = {
        "run_id": "run-01",
        "request_id": "req-01",
        "policy_id": "s0-adaptive",
        "model_id": "Qwen/Qwen3-4B@1cfa9a720891",
        "answer": "drain_queue",
        "specialists_activated": ["s0-direct"],
        "usage": {
            "input_tokens": 120,
            "output_tokens": 4,
            "provider_calls": 1,
            "reasoning_iterations": 2,
            "retrieval_count": 4,
            "verifier_count": 1,
            "tool_calls": 0,
            "latency_ms": 42.5,
            "estimated_cost_usd": 0.0,
        },
        "outcome_metrics": {"confidence": 0.9},
    }
    normalized = receipt_from_asri_dict(raw_asri_receipt, input_digest="deadbeef")
    assert normalized.model_id == "Qwen/Qwen3-4B@1cfa9a720891"
    assert normalized.input_digest == "deadbeef"
    assert normalized.reasoning_iterations == 2
    assert normalized.verifier_count == 1
    assert normalized.input_tokens == 120
    assert normalized.output_tokens == 4
    assert normalized.resource_metrics["provider_calls"] == 1.0


def test_m4_asri_disk_custody_and_offline_verification(tmp_path: Path) -> None:
    backend = MockASRIBackend()
    report = run_m4_asri_comparison(
        backend,
        MultiHopConfig(seed=20270202, generations=4, shift_generation=3, enable_multi_hop=True),
        custody_dir=tmp_path,
    )
    manifest_path = Path(report["manifest_path"])
    assert manifest_path.exists()

    verified = verify_m4_asri_manifest(manifest_path)
    assert verified["verified"] is True
    assert verified["checked_sqlite_files"] == 3
    assert verified["checked_receipt_files"] == 3
    assert verified["checked_receipts"] == 72
    assert verified["mismatches"] == []

    # Tamper with one receipt file and confirm verifier catches it.
    receipts_file = Path(report["arms"]["CONTEXTGRAPH_TOPOLOGY"]["receipts_jsonl"])
    receipts_file.write_text(receipts_file.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    tampered = verify_m4_asri_manifest(manifest_path)
    assert tampered["verified"] is False
    assert any("receipts SHA-256 mismatch" in msg for msg in tampered["mismatches"])


def test_m4_asri_subprocess_bridge_zero_import_boundary(tmp_path: Path) -> None:
    bridge_script = tmp_path / "fake_asri_bridge.py"
    bridge_script.write_text(
        "import hashlib, json, sys\n"
        "req = json.loads(sys.stdin.read())\n"
        "digest = hashlib.sha256(req['prompt'].encode('utf-8')).hexdigest()\n"
        "out = {\n"
        "  'answer': 'drain_queue',\n"
        "  'receipt': {\n"
        "    'run_id': req['run_id'],\n"
        "    'model_id': 'local/subprocess-test@1234',\n"
        "    'policy_id': req['policy_id'],\n"
        "    'input_digest': digest,\n"
        "    'specialists_activated': ['s0-subprocess'],\n"
        "    'usage': {\n"
        "      'input_tokens': 32,\n"
        "      'output_tokens': 1,\n"
        "      'provider_calls': 1,\n"
        "      'reasoning_iterations': 1,\n"
        "      'retrieval_count': req['retrieval_count'],\n"
        "      'verifier_count': 0,\n"
        "      'tool_calls': 0,\n"
        "      'latency_ms': 3.2,\n"
        "      'estimated_cost_usd': 0.0,\n"
        "    },\n"
        "  },\n"
        "}\n"
        "print(json.dumps(out))\n",
        encoding="utf-8",
    )
    artifact = ASRIModelArtifact(
        model_id="local/subprocess-test@1234",
        architecture_version="asri-s0-bridge",
        checkpoint_digest="sha256:bridge-test",
        training_manifest_digest="sha256:bridge-manifest",
        total_parameters=4_000_000_000,
        active_parameter_policy="s0-greedy",
    )
    backend = SubprocessASRIBackend(
        artifact=artifact,
        command=[sys.executable, str(bridge_script)],
    )
    result = backend.invoke(
        run_id="bridge-1",
        policy_id="s0",
        prompt="Current rare incident symptom pair: auth+billing",
        retrieval_count=2,
    )
    assert result.raw_answer == "drain_queue"
    assert result.receipt.model_id == "local/subprocess-test@1234"
    assert result.receipt.retrieval_count == 2
    assert result.receipt.output_tokens == 1
    assert json.loads(json.dumps(result.receipt.to_dict()))["run_id"] == "bridge-1"


def test_m4_persistent_worker_reuses_single_pid_and_exits_cleanly(tmp_path: Path) -> None:
    worker_script = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "resonance_world"
        / "experimental_runtime"
        / "asri_qwen_worker.py"
    )
    artifact = ASRIModelArtifact(
        model_id="Qwen/Qwen3-4B-Instruct-2507@mock",
        architecture_version="asri-s0-mock-worker",
        checkpoint_digest="sha256:mock",
        training_manifest_digest="sha256:mock",
        total_parameters=4_000_000_000,
        active_parameter_policy="s0-greedy-nonthinking",
    )
    backend = PersistentSubprocessASRIBackend(
        artifact=artifact,
        command=[
            sys.executable,
            str(worker_script),
            "--mode",
            "mock",
            "--model-id",
            artifact.model_id,
        ],
    )
    with backend:
        pid_before = backend.worker_pid
        assert pid_before is not None
        assert backend.is_running is True
        report = run_m4_asri_comparison(
            backend,
            MultiHopConfig(seed=20270203, generations=4, shift_generation=3, enable_multi_hop=True),
            custody_dir=tmp_path,
        )
        assert backend.worker_pid == pid_before

    assert backend.is_running is False
    assert backend.worker_pid is None
    assert report["all_replays_matched"] is True
    assert report["total_compute"]["calls"] == 72
    assert report["contextgraph_minus_recency_later"] >= 0.50
    assert report["contextgraph_minus_flat_later"] >= 0.40

    # Confirm every persisted receipt across all 3 arms came from one single worker PID.
    all_pids: set[float] = set()
    for arm_data in report["arms"].values():
        receipts_file = Path(arm_data["receipts_jsonl"])
        for line in receipts_file.read_text(encoding="utf-8").splitlines():
            if line.strip():
                all_pids.add(json.loads(line)["resource_metrics"]["worker_pid"])
    assert len(all_pids) == 1
    verified = verify_m4_asri_manifest(report["manifest_path"])
    assert verified["verified"] is True


def test_m4_persistent_worker_closes_on_exception() -> None:
    worker_script = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "resonance_world"
        / "experimental_runtime"
        / "asri_qwen_worker.py"
    )
    artifact = ASRIModelArtifact(
        model_id="Qwen/Qwen3-4B-Instruct-2507@mock",
        architecture_version="asri-s0-mock-worker",
        checkpoint_digest="sha256:mock",
        training_manifest_digest="sha256:mock",
        total_parameters=4_000_000_000,
        active_parameter_policy="s0-greedy-nonthinking",
    )
    backend = PersistentSubprocessASRIBackend(
        artifact=artifact,
        command=[
            sys.executable,
            str(worker_script),
            "--mode",
            "mock",
            "--model-id",
            artifact.model_id,
        ],
    )
    with pytest.raises(RuntimeError, match="boom"):
        with backend:
            assert backend.is_running is True
            raise RuntimeError("boom")
    assert backend.is_running is False


def test_m4_resolve_local_hf_snapshot(tmp_path: Path) -> None:
    snap = tmp_path / "hub" / "models--Qwen--Qwen3-4B-Instruct-2507" / "snapshots" / "cdbee75f17c0"
    snap.mkdir(parents=True)
    resolved_path, rev = resolve_local_hf_snapshot(
        hf_home=tmp_path,
        model_id="Qwen/Qwen3-4B-Instruct-2507",
    )
    assert resolved_path == snap
    assert rev == "cdbee75f17c0"

    with pytest.raises(FileNotFoundError):
        resolve_local_hf_snapshot(hf_home=tmp_path, model_id="Qwen/Missing-Model")


def test_m4_strip_thinking_tags() -> None:
    assert strip_thinking_tags("<think>step 1\nstep 2</think>\n  drain_queue  ") == "drain_queue"
    assert strip_thinking_tags("reasoning without open tag</think>restart_worker") == (
        "restart_worker"
    )
    assert strip_thinking_tags("direct_restart") == "direct_restart"


def test_m4_lmstudio_rejects_non_loopback_base_url() -> None:
    artifact = ASRIModelArtifact(
        model_id="qwen3.5-9b-q4_k_m",
        architecture_version="lmstudio-openai-local",
        checkpoint_digest="gguf-local:test",
        training_manifest_digest="lmstudio:test",
        total_parameters=9_000_000_000,
        active_parameter_policy="openai-local-greedy-strip-think",
    )
    remote_url = urllib.parse.urlunparse(("https", "api.example.invalid", "", "", "", ""))
    with pytest.raises(ValueError, match="refusing non-loopback"):
        LMStudioOpenAIBackend(artifact=artifact, base_url=remote_url)

    allowed = LMStudioOpenAIBackend(
        artifact=artifact,
        base_url=remote_url,
        allow_remote=True,
    )
    assert allowed.is_closed is False
    allowed.close()
    assert allowed.is_closed is True


def test_m4_lmstudio_disable_thinking_passes_chat_template_kwargs() -> None:
    seen_requests: list[dict[str, object]] = []

    class _MockChatHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            seen_requests.append(body)
            response_payload = {
                "id": "chatcmpl-nothink",
                "object": "chat.completion",
                "model": body["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "drain_queue"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
            }
            raw = json.dumps(response_payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            del format, args

    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockChatHandler)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        artifact = ASRIModelArtifact(
            model_id="qwen/qwen3.5-9b",
            architecture_version="lmstudio-openai-local",
            checkpoint_digest="gguf-local:mock",
            training_manifest_digest="lmstudio:loopback",
            total_parameters=9_000_000_000,
            active_parameter_policy="openai-local-greedy-nonthinking",
        )
        base_url = _default_lmstudio_base_url("127.0.0.1", port)
        with LMStudioOpenAIBackend(
            artifact=artifact,
            base_url=base_url,
            model="qwen/qwen3.5-9b",
            disable_thinking=True,
        ) as backend_nothink:
            res = backend_nothink.invoke(
                run_id="nothink-1",
                policy_id="s0",
                prompt="symptom: auth+billing",
                retrieval_count=1,
            )
            assert res.raw_answer == "drain_queue"

        with LMStudioOpenAIBackend(
            artifact=artifact,
            base_url=base_url,
            model="qwen/qwen3.5-9b",
            disable_thinking=False,
        ) as backend_default:
            backend_default.invoke(
                run_id="default-1",
                policy_id="s0",
                prompt="symptom: auth+billing",
                retrieval_count=1,
            )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5.0)

    assert len(seen_requests) == 2
    assert seen_requests[0].get("chat_template_kwargs") == {"enable_thinking": False}
    assert "chat_template_kwargs" not in seen_requests[1]


def test_m4_lmstudio_openai_backend_full_comparison_and_cleanup(tmp_path: Path) -> None:
    seen_requests: list[dict[str, object]] = []

    class _MockOpenAIHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            seen_requests.append(body)
            prompt = str(body["messages"][0]["content"])
            action = _mock_answer_from_prompt(prompt)
            response_payload = {
                "id": "chatcmpl-mock",
                "object": "chat.completion",
                "model": body["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": f"<think>checking 2-hop edge</think>\n{action}",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": max(1, len(prompt.split())),
                    "completion_tokens": 8,
                    "total_tokens": max(1, len(prompt.split())) + 8,
                },
            }
            raw = json.dumps(response_payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            del format, args

    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockOpenAIHandler)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        artifact = ASRIModelArtifact(
            model_id="Qwen3.5-9B-Q4_K_M",
            architecture_version="lmstudio-openai-local",
            checkpoint_digest="gguf-local:mock",
            training_manifest_digest="lmstudio:loopback",
            total_parameters=9_000_000_000,
            active_parameter_policy="openai-local-greedy-strip-think",
        )
        backend = LMStudioOpenAIBackend(
            artifact=artifact,
            base_url=_default_lmstudio_base_url("127.0.0.1", port),
            model="Qwen3.5-9B-Q4_K_M",
            max_tokens=128,
            strip_thinking=True,
        )
        with backend:
            assert backend.is_closed is False
            report = run_m4_asri_comparison(
                backend,
                MultiHopConfig(
                    seed=20270201, generations=4, shift_generation=3, enable_multi_hop=True
                ),
                custody_dir=tmp_path,
            )
        assert backend.is_closed is True
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5.0)

    assert len(seen_requests) == 72
    assert all(r["temperature"] == 0.0 for r in seen_requests)
    assert report["all_replays_matched"] is True
    assert report["total_compute"]["calls"] == 72
    assert report["total_compute"]["estimated_cloud_cost_usd"] == 0.0
    assert report["contextgraph_minus_recency_later"] >= 0.50
    assert report["contextgraph_minus_flat_later"] >= 0.40
    verified = verify_m4_asri_manifest(report["manifest_path"])
    assert verified["verified"] is True
    assert verified["checked_receipts"] == 72
    assert verified["mismatches"] == []
