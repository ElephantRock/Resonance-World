"""Living Ops v0.2 — Phase M4 Local ASRI Capability Adapter.

Implements the artifact- and receipt-based boundary specified in
``Resonance-ASRI/docs/resonance-world-interface.md`` without importing
``resonance_asri`` or ``torch`` internals:

- Versioned World-facing contract (``ASRI_CONTRACT_VERSION``) exposing
  ``ASRIModelArtifact`` and ``ASRIExecutionReceipt`` with all 14 fields from
  the interface specification.
- Privacy boundary enforcement: receipts report decisions and resource use,
  rejecting private chain-of-thought, hidden activations, or scratchpad fields.
- Zero cloud API spend: routine tasks stay offline and rare incidents invoke
  an ``ASRICapabilityBackend`` (either an in-process offline mock or an
  isolated cross-repo ``SubprocessASRIBackend`` calling a local ASRI model).
- Joint quality + compute reporting across all three M2/M3 arms
  (``RECENCY_ONLY``, ``FLAT_EXACT_INDEX``, ``CONTEXTGRAPH_TOPOLOGY``) with
  optional on-disk ``KernelStore`` SQLite persistence, ``receipts.jsonl``,
  ``m4-asri-manifest.json``, and offline replay verification.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .kernel import WorldKernel
from .living_ops import DEFAULT_RARE_FALLBACK, ROUTINE_ACTION, build_living_ops_machine
from .living_ops_live import parse_rare_action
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
)
from .living_ops_m2_live import build_m2_rare_prompt
from .replay import replay_branch
from .state import public_state_sha256
from .store import KernelStore

ASRI_CONTRACT_VERSION = "asri-world-contract-v0.1"
M4_MANIFEST_SCHEMA = "living-ops-v0.2-m4-asri-manifest"
FORBIDDEN_PRIVACY_KEYS: frozenset[str] = frozenset(
    {
        "chain_of_thought",
        "cot",
        "hidden_states",
        "activations",
        "scratchpad",
        "private_reasoning",
        "internal_state",
    }
)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_privacy_mapping(name: str, mapping: Mapping[str, Any]) -> None:
    for key in mapping:
        if key.strip().lower() in FORBIDDEN_PRIVACY_KEYS:
            raise ValueError(
                f"privacy boundary violation in {name}: forbidden key {key!r}"
            )


@dataclass(frozen=True, slots=True)
class ASRIModelArtifact:
    """World-facing immutable descriptor for a local ASRI model artifact."""

    model_id: str
    architecture_version: str
    checkpoint_digest: str
    training_manifest_digest: str
    total_parameters: int
    active_parameter_policy: str
    contract_version: str = ASRI_CONTRACT_VERSION

    def __post_init__(self) -> None:
        if not self.model_id.strip():
            raise ValueError("model_id must be non-empty")
        if not self.checkpoint_digest.strip():
            raise ValueError("checkpoint_digest must be non-empty")
        if self.total_parameters < 0:
            raise ValueError("total_parameters must be non-negative")

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_version": self.contract_version,
            "model_id": self.model_id,
            "architecture_version": self.architecture_version,
            "checkpoint_digest": self.checkpoint_digest,
            "training_manifest_digest": self.training_manifest_digest,
            "total_parameters": self.total_parameters,
            "active_parameter_policy": self.active_parameter_policy,
        }


@dataclass(frozen=True, slots=True)
class ASRIExecutionReceipt:
    """World-safe execution receipt matching Resonance-ASRI interface contract."""

    run_id: str
    model_id: str
    policy_id: str
    input_digest: str
    reasoning_iterations: int
    specialists_activated: tuple[str, ...]
    retrieval_count: int
    verifier_count: int
    tool_calls: int
    input_tokens: int
    output_tokens: int
    latency_ms: float
    resource_metrics: Mapping[str, float] = field(default_factory=dict)
    outcome_metrics: Mapping[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        nonneg = {
            "reasoning_iterations": self.reasoning_iterations,
            "retrieval_count": self.retrieval_count,
            "verifier_count": self.verifier_count,
            "tool_calls": self.tool_calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "latency_ms": self.latency_ms,
        }
        for name, value in nonneg.items():
            if value < 0:
                raise ValueError(f"{name} must be non-negative")
        _validate_privacy_mapping("resource_metrics", self.resource_metrics)
        _validate_privacy_mapping("outcome_metrics", self.outcome_metrics)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "model_id": self.model_id,
            "policy_id": self.policy_id,
            "input_digest": self.input_digest,
            "reasoning_iterations": self.reasoning_iterations,
            "specialists_activated": list(self.specialists_activated),
            "retrieval_count": self.retrieval_count,
            "verifier_count": self.verifier_count,
            "tool_calls": self.tool_calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "latency_ms": round(self.latency_ms, 3),
            "resource_metrics": dict(self.resource_metrics),
            "outcome_metrics": dict(self.outcome_metrics),
        }


@dataclass(frozen=True, slots=True)
class ASRIInvocationResult:
    """Pair of parsed-target answer text and its World-safe execution receipt."""

    raw_answer: str
    receipt: ASRIExecutionReceipt


def receipt_from_asri_dict(
    payload: Mapping[str, Any],
    *,
    input_digest: str,
) -> ASRIExecutionReceipt:
    """Normalize either a flat World receipt dict or an ASRI ``ExecutionReceipt`` dict."""

    usage = payload.get("usage")
    if isinstance(usage, Mapping):
        reasoning_iterations = int(usage.get("reasoning_iterations", 1))
        retrieval_count = int(usage.get("retrieval_count", 0))
        verifier_count = int(usage.get("verifier_count", 0))
        tool_calls = int(usage.get("tool_calls", 0))
        input_tokens = int(usage.get("input_tokens", 0))
        output_tokens = int(usage.get("output_tokens", 0))
        latency_ms = float(usage.get("latency_ms", 0.0))
        resource_metrics: dict[str, float] = {
            "provider_calls": float(usage.get("provider_calls", 1)),
        }
        if usage.get("estimated_cost_usd") is not None:
            resource_metrics["estimated_cost_usd"] = float(usage["estimated_cost_usd"])
    else:
        reasoning_iterations = int(payload.get("reasoning_iterations", 1))
        retrieval_count = int(payload.get("retrieval_count", 0))
        verifier_count = int(payload.get("verifier_count", 0))
        tool_calls = int(payload.get("tool_calls", 0))
        input_tokens = int(payload.get("input_tokens", 0))
        output_tokens = int(payload.get("output_tokens", 0))
        latency_ms = float(payload.get("latency_ms", 0.0))
        resource_metrics = {
            str(k): float(v) for k, v in dict(payload.get("resource_metrics", {})).items()
        }

    specialists = tuple(str(s) for s in payload.get("specialists_activated", ()))
    outcome_metrics = {
        str(k): float(v) for k, v in dict(payload.get("outcome_metrics", {})).items()
    }
    return ASRIExecutionReceipt(
        run_id=str(payload["run_id"]),
        model_id=str(payload["model_id"]),
        policy_id=str(payload["policy_id"]),
        input_digest=str(payload.get("input_digest") or input_digest),
        reasoning_iterations=reasoning_iterations,
        specialists_activated=specialists,
        retrieval_count=retrieval_count,
        verifier_count=verifier_count,
        tool_calls=tool_calls,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        latency_ms=latency_ms,
        resource_metrics=resource_metrics,
        outcome_metrics=outcome_metrics,
    )


class ASRICapabilityBackend(Protocol):
    """Repository-boundary protocol for invoking a local ASRI capability."""

    @property
    def artifact(self) -> ASRIModelArtifact: ...

    def invoke(
        self,
        *,
        run_id: str,
        policy_id: str,
        prompt: str,
        retrieval_count: int,
    ) -> ASRIInvocationResult: ...


def _default_offline_asri_answer(prompt: str) -> str:
    """Deterministic prompt-only policy for offline ASRI mock validation.

    Follows the same information boundary as a live model: reads only the
    rendered prompt text, extracts ``dep_edge`` bridges and ``rare_root``
    mitigations present in the prompt, and returns the latest matching action.
    """

    lines = prompt.splitlines()
    symptom_pair: str | None = None
    dep_targets: set[str] = set()
    root_actions: list[tuple[int, str, str]] = []

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("Incident: symptom_pair="):
            after = stripped.split("symptom_pair=", 1)[1]
            symptom_pair = after.split(",", 1)[0].strip()
        elif stripped.startswith("- seq="):
            parts = stripped[2:].split()
            kv: dict[str, str] = {}
            for token in parts:
                if "=" in token:
                    k, v = token.split("=", 1)
                    kv[k] = v
            kind = kv.get("kind")
            if kind == "dep_edge" and symptom_pair and kv.get("src") == symptom_pair:
                target = kv.get("dst")
                if target and target != "-":
                    dep_targets.add(target)
            elif kind == "rare_root" and kv.get("succeeded") == "True":
                seq_val = int(kv.get("seq", "0"))
                src = kv.get("src", "")
                act = kv.get("action", "")
                if act:
                    root_actions.append((seq_val, src, act))

    if symptom_pair is None:
        return DEFAULT_RARE_FALLBACK

    exact_or_bridged = [
        (seq_val, act)
        for seq_val, src, act in root_actions
        if src == symptom_pair or src in dep_targets
    ]
    if exact_or_bridged:
        exact_or_bridged.sort(key=lambda item: item[0])
        return exact_or_bridged[-1][1]
    return DEFAULT_RARE_FALLBACK


class MockASRIBackend:
    """Zero-GPU offline ASRI backend for deterministic testing and dry-runs."""

    def __init__(
        self,
        *,
        artifact: ASRIModelArtifact | None = None,
        answer_fn: Callable[[str], str] | None = None,
        reasoning_iterations: int = 1,
        verifier_count: int = 0,
        specialists: Sequence[str] = ("s0-direct",),
        latency_ms: float = 12.5,
    ) -> None:
        self._artifact = artifact or ASRIModelArtifact(
            model_id="asri-mock/qwen3-4b-offline@000000000000",
            architecture_version="asri-s0-mock",
            checkpoint_digest="sha256:offline-mock-checkpoint",
            training_manifest_digest="sha256:offline-mock-manifest",
            total_parameters=4_000_000_000,
            active_parameter_policy="s0-greedy-nonthinking",
        )
        self._answer_fn = answer_fn or _default_offline_asri_answer
        self._reasoning_iterations = reasoning_iterations
        self._verifier_count = verifier_count
        self._specialists = tuple(specialists)
        self._latency_ms = latency_ms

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
        raw_answer = self._answer_fn(prompt)
        input_tokens = max(1, len(prompt.split()))
        output_tokens = max(1, len(raw_answer.split()))
        receipt = ASRIExecutionReceipt(
            run_id=run_id,
            model_id=self._artifact.model_id,
            policy_id=policy_id,
            input_digest=_sha256_text(prompt),
            reasoning_iterations=self._reasoning_iterations,
            specialists_activated=self._specialists,
            retrieval_count=retrieval_count,
            verifier_count=self._verifier_count,
            tool_calls=0,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=self._latency_ms,
            resource_metrics={"provider_calls": 1.0, "estimated_cost_usd": 0.0},
            outcome_metrics={},
        )
        return ASRIInvocationResult(raw_answer=raw_answer, receipt=receipt)


class SubprocessASRIBackend:
    """Cross-repo local ASRI backend communicating strictly via JSON stdin/stdout.

    Avoids importing ``resonance_asri`` or ``torch`` into ``Resonance-World``.
    The external command reads one JSON object on stdin
    (``{"run_id", "policy_id", "prompt", "retrieval_count"}``) and prints one
    JSON object on stdout containing ``{"answer": "...", "receipt": {...}}``.
    """

    def __init__(
        self,
        *,
        artifact: ASRIModelArtifact,
        command: Sequence[str],
        timeout_seconds: float = 120.0,
    ) -> None:
        if not command:
            raise ValueError("command must be non-empty")
        self._artifact = artifact
        self._command = tuple(command)
        self._timeout_seconds = timeout_seconds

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
        request_payload = json.dumps(
            {
                "run_id": run_id,
                "policy_id": policy_id,
                "prompt": prompt,
                "retrieval_count": retrieval_count,
            }
        )
        completed = subprocess.run(
            list(self._command),
            input=request_payload,
            capture_output=True,
            text=True,
            timeout=self._timeout_seconds,
            check=True,
        )
        parsed = json.loads(completed.stdout)
        receipt = receipt_from_asri_dict(
            parsed["receipt"],
            input_digest=_sha256_text(prompt),
        )
        return ASRIInvocationResult(
            raw_answer=str(parsed["answer"]),
            receipt=receipt,
        )


class PersistentSubprocessASRIBackend:
    """Ephemeral per-run JSONL worker keeping a local model loaded for one run.

    Spawns a single child process (e.g. ``asri_qwen_worker.py`` inside the
    ``Resonance-ASRI`` venv), sends one JSON request line per rare incident,
    and guarantees full process termination and VRAM release on ``close()`` or
    context-manager ``__exit__``.
    """

    def __init__(
        self,
        *,
        artifact: ASRIModelArtifact,
        command: Sequence[str],
        env: Mapping[str, str] | None = None,
        shutdown_timeout_seconds: float = 15.0,
    ) -> None:
        if not command:
            raise ValueError("command must be non-empty")
        self._artifact = artifact
        self._command = tuple(command)
        self._env = dict(env) if env is not None else None
        self._shutdown_timeout_seconds = shutdown_timeout_seconds
        self._proc: subprocess.Popen[str] | None = None

    @property
    def artifact(self) -> ASRIModelArtifact:
        return self._artifact

    @property
    def worker_pid(self) -> int | None:
        return self._proc.pid if self._proc is not None else None

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self) -> None:
        if self.is_running:
            return
        self._proc = subprocess.Popen(
            list(self._command),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
            env=self._env,
        )

    def close(self) -> None:
        proc = self._proc
        if proc is None:
            return
        try:
            if proc.poll() is None and proc.stdin is not None:
                try:
                    proc.stdin.write(json.dumps({"command": "shutdown"}) + "\n")
                    proc.stdin.flush()
                except OSError:
                    pass
                try:
                    proc.stdin.close()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=self._shutdown_timeout_seconds)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=5.0)
        finally:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None and not stream.closed:
                    try:
                        stream.close()
                    except OSError:
                        pass
            self._proc = None

    def __enter__(self) -> PersistentSubprocessASRIBackend:
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        del exc_type, exc, tb
        self.close()

    def invoke(
        self,
        *,
        run_id: str,
        policy_id: str,
        prompt: str,
        retrieval_count: int,
    ) -> ASRIInvocationResult:
        if not self.is_running:
            self.start()
        proc = self._proc
        assert proc is not None and proc.stdin is not None and proc.stdout is not None
        request_line = json.dumps(
            {
                "run_id": run_id,
                "policy_id": policy_id,
                "prompt": prompt,
                "retrieval_count": retrieval_count,
            },
            separators=(",", ":"),
        )
        proc.stdin.write(request_line + "\n")
        proc.stdin.flush()
        response_line = proc.stdout.readline()
        if not response_line:
            stderr_text = proc.stderr.read() if proc.stderr is not None else ""
            raise RuntimeError(
                f"ASRI persistent worker exited unexpectedly (rc={proc.poll()}): "
                f"{stderr_text.strip()}"
            )
        parsed = json.loads(response_line)
        if "error" in parsed:
            raise RuntimeError(f"ASRI worker error: {parsed['error']}")
        receipt = receipt_from_asri_dict(
            parsed["receipt"],
            input_digest=_sha256_text(prompt),
        )
        return ASRIInvocationResult(
            raw_answer=str(parsed["answer"]),
            receipt=receipt,
        )


_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})


def strip_thinking_tags(text: str) -> str:
    """Strip ``<think>...</think>`` reasoning blocks without altering final text."""

    cleaned = _THINK_BLOCK_RE.sub("", text)
    if "</think>" in cleaned.lower():
        parts = re.split(r"</think>", cleaned, flags=re.IGNORECASE)
        cleaned = parts[-1]
    return cleaned.strip()


def _validate_loopback_base_url(base_url: str, *, allow_remote: bool = False) -> str:
    normalized = base_url.strip().rstrip("/")
    parsed = urllib.parse.urlparse(normalized)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError(f"invalid OpenAI-compatible base_url: {base_url!r}")
    if not allow_remote and parsed.hostname.lower() not in _LOOPBACK_HOSTS:
        raise ValueError(
            f"refusing non-loopback OpenAI base_url {base_url!r} for local M4 run "
            "(pass allow_remote=True only if explicitly intended)"
        )
    return normalized


def _default_lmstudio_base_url(host: str = "127.0.0.1", port: int = 1234) -> str:
    return f"http://{host}:{port}"


class LMStudioOpenAIBackend:
    """Local OpenAI-compatible HTTP backend for LM Studio / llama.cpp GGUF servers.

    Enforces loopback-only endpoints by default so M4 runs remain strictly local
    with ``estimated_cost_usd = 0.0``. Strips ``<think>...</think>`` reasoning
    blocks before action parsing while preserving reported token usage and latency
    in ``ASRIExecutionReceipt`` (never storing private chain-of-thought text).
    """

    def __init__(
        self,
        *,
        artifact: ASRIModelArtifact,
        base_url: str | None = None,
        model: str | None = None,
        api_key: str = "lm-studio",
        temperature: float = 0.0,
        max_tokens: int = 256,
        request_timeout_seconds: float = 120.0,
        strip_thinking: bool = True,
        disable_thinking: bool = False,
        allow_remote: bool = False,
        unload_command: Sequence[str] | None = None,
        specialist_tag: str = "s0-lmstudio-local",
    ) -> None:
        resolved_base = base_url if base_url is not None else _default_lmstudio_base_url()
        self._artifact = artifact
        self._base_url = _validate_loopback_base_url(resolved_base, allow_remote=allow_remote)
        self._model = model or artifact.model_id
        self._api_key = api_key
        self._temperature = float(temperature)
        self._max_tokens = int(max_tokens)
        self._request_timeout_seconds = float(request_timeout_seconds)
        self._strip_thinking = bool(strip_thinking)
        self._disable_thinking = bool(disable_thinking)
        self._unload_command = tuple(unload_command) if unload_command is not None else None
        self._specialist_tag = specialist_tag
        self._closed = False

    @property
    def artifact(self) -> ASRIModelArtifact:
        return self._artifact

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def is_closed(self) -> bool:
        return self._closed

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._unload_command:
            try:
                subprocess.run(
                    list(self._unload_command),
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=30.0,
                )
            except (OSError, subprocess.SubprocessError):
                pass

    def __enter__(self) -> LMStudioOpenAIBackend:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        del exc_type, exc, tb
        self.close()

    def invoke(
        self,
        *,
        run_id: str,
        policy_id: str,
        prompt: str,
        retrieval_count: int,
    ) -> ASRIInvocationResult:
        if self._closed:
            raise RuntimeError("LMStudioOpenAIBackend is closed")
        endpoint = f"{self._base_url}/v1/chat/completions"
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": self._temperature,
            "max_tokens": self._max_tokens,
            "stream": False,
        }
        if self._disable_thinking:
            payload["chat_template_kwargs"] = {"enable_thinking": False}
            payload["reasoning_effort"] = "none"
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self._api_key}",
        }
        request = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
        started = time.perf_counter()
        try:
            with urllib.request.urlopen(request, timeout=self._request_timeout_seconds) as resp:
                raw_bytes = resp.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace").strip()
            raise RuntimeError(
                f"LM Studio HTTP {exc.code} from {endpoint}: {detail}"
            ) from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(
                f"Failed to reach local OpenAI-compatible server at {endpoint}: {exc.reason}"
            ) from exc
        latency_ms = round((time.perf_counter() - started) * 1000.0, 3)

        parsed = json.loads(raw_bytes.decode("utf-8"))
        choices = parsed.get("choices") or []
        if not choices:
            raise RuntimeError(f"LM Studio response missing choices: {parsed}")
        message = choices[0].get("message") or {}
        content = str(message.get("content") or "")
        raw_answer = strip_thinking_tags(content) if self._strip_thinking else content.strip()

        usage = parsed.get("usage") or {}
        input_tokens = int(usage.get("prompt_tokens") or max(1, len(prompt.split())))
        output_tokens = int(usage.get("completion_tokens") or max(1, len(content.split())))
        receipt = ASRIExecutionReceipt(
            run_id=run_id,
            model_id=self._artifact.model_id,
            policy_id=policy_id,
            input_digest=_sha256_text(prompt),
            reasoning_iterations=1,
            specialists_activated=(self._specialist_tag,),
            retrieval_count=int(retrieval_count),
            verifier_count=0,
            tool_calls=0,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=latency_ms,
            resource_metrics={
                "provider_calls": 1.0,
                "estimated_cost_usd": 0.0,
            },
            outcome_metrics={},
        )
        return ASRIInvocationResult(raw_answer=raw_answer, receipt=receipt)


def run_m4_asri_comparison(
    backend: ASRICapabilityBackend,
    config: MultiHopConfig | None = None,
    *,
    policy_id: str = "asri-s0-local",
    shuffle_prompt_evidence: bool = True,
    custody_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Run all three Living Ops M2/M3 arms via a local ASRI capability backend."""

    cfg = config or MultiHopConfig(
        seed=20270201,
        generations=4,
        shift_generation=3,
        enable_multi_hop=True,
    )
    tasks, symptom_to_pattern, initial_truth, shifted_truth = _build_m2_world_spec(cfg)

    custody_root: Path | None = None
    if custody_dir is not None:
        custody_root = Path(custody_dir)
        if not custody_root.is_absolute():
            raise ValueError("custody_dir must be an absolute path")
        custody_root.mkdir(parents=True, exist_ok=True)

    arm_reports: dict[str, dict[str, Any]] = {}
    all_replays_matched = True
    total_input_tokens = 0
    total_output_tokens = 0
    total_latency_ms = 0.0
    total_calls = 0

    for arm in M2_ARMS:
        machine = build_living_ops_machine()
        sqlite_path: Path | None = None
        receipts_path: Path | None = None
        if custody_root is not None:
            arm_dir = custody_root / f"seed-{cfg.seed}" / arm
            arm_dir.mkdir(parents=True, exist_ok=True)
            sqlite_path = arm_dir / "kernel.sqlite"
            if sqlite_path.exists():
                raise FileExistsError(
                    f"refusing to overwrite existing evidence artifact: {sqlite_path}"
                )
            receipts_path = arm_dir / "receipts.jsonl"
            store = KernelStore(sqlite_path, persist_commitment_key=True)
        else:
            store = KernelStore()

        commitment_key_hex = store.commitment_key.hex()
        branch_id = f"living-ops-m4-asri-{cfg.seed}-{arm.lower()}"
        kernel = WorldKernel.create(
            M2_ARENA_SCENARIO_ID,
            machine,
            store=store,
            branch_id=branch_id,
            initial_public={
                "arm": arm,
                "seed": cfg.seed,
                "model_id": backend.artifact.model_id,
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
        receipts: list[dict[str, Any]] = []
        current_gen = 1
        arm_calls = 0
        malformed_responses = 0
        rare_later_total = 0
        rare_later_successes = 0
        stale_memory_hits = 0
        arm_input_tokens = 0
        arm_output_tokens = 0
        arm_latency_ms = 0.0
        arm_iterations = 0
        arm_verifiers = 0
        arm_tool_calls = 0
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
                last_receipt: ASRIExecutionReceipt | None = None
            else:
                display_claims = list(retrieved)
                if shuffle_prompt_evidence and len(display_claims) > 1:
                    rng = random.Random(f"{cfg.seed}:{arm}:{task.task_id}:m4shuffle")
                    rng.shuffle(display_claims)
                prompt = build_m2_rare_prompt(task, display_claims)
                expected_digest = _sha256_text(prompt)
                run_id = f"m4:{cfg.seed}:{arm}:{task.task_id}"
                invocation = backend.invoke(
                    run_id=run_id,
                    policy_id=policy_id,
                    prompt=prompt,
                    retrieval_count=len(display_claims),
                )
                last_receipt = invocation.receipt
                if last_receipt.input_digest != expected_digest:
                    raise ValueError(
                        f"ASRI receipt input_digest mismatch for {run_id}"
                    )
                if last_receipt.model_id != backend.artifact.model_id:
                    raise ValueError(
                        f"ASRI receipt model_id {last_receipt.model_id!r} does not "
                        f"match artifact {backend.artifact.model_id!r}"
                    )

                arm_calls += 1
                arm_input_tokens += last_receipt.input_tokens
                arm_output_tokens += last_receipt.output_tokens
                arm_latency_ms += last_receipt.latency_ms
                arm_iterations += last_receipt.reasoning_iterations
                arm_verifiers += last_receipt.verifier_count
                arm_tool_calls += last_receipt.tool_calls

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

            if last_receipt is not None:
                receipt_record = last_receipt.to_dict()
                receipt_record["outcome_metrics"] = {
                    **receipt_record["outcome_metrics"],
                    "succeeded": 1.0 if succeeded else 0.0,
                }
                receipts.append(receipt_record)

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
                        if (
                            cfg.shift_generation is not None
                            and task.generation >= cfg.shift_generation
                        )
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
            "branch_id": branch_id,
            "final_public_state_sha256": expected_sha,
            "replay_matched": replay_ok,
            "calls": arm_calls,
            "malformed_responses": malformed_responses,
            "rare_later_total": rare_later_total,
            "rare_later_successes": rare_later_successes,
            "rare_accuracy_later": round(rare_later_acc, 4),
            "per_generation_rare_rate": [
                round(gen_counts[g][0] / gen_counts[g][1], 4) if gen_counts[g][1] else 0.0
                for g in range(1, cfg.generations + 1)
            ],
            "stale_memory_hits": stale_memory_hits,
            "compute": {
                "input_tokens": arm_input_tokens,
                "output_tokens": arm_output_tokens,
                "total_latency_ms": round(arm_latency_ms, 3),
                "mean_latency_ms": round(arm_latency_ms / arm_calls, 3) if arm_calls else 0.0,
                "reasoning_iterations": arm_iterations,
                "verifier_count": arm_verifiers,
                "tool_calls": arm_tool_calls,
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

        arm_reports[arm] = arm_entry

    rec_acc = arm_reports["RECENCY_ONLY"]["rare_accuracy_later"]
    flat_acc = arm_reports["FLAT_EXACT_INDEX"]["rare_accuracy_later"]
    cg_acc = arm_reports["CONTEXTGRAPH_TOPOLOGY"]["rare_accuracy_later"]

    report: dict[str, Any] = {
        "schema": M4_MANIFEST_SCHEMA,
        "contract_version": ASRI_CONTRACT_VERSION,
        "arena": M2_ARENA_SCENARIO_ID,
        "seed": cfg.seed,
        "generations": cfg.generations,
        "shift_generation": cfg.shift_generation,
        "enable_multi_hop": cfg.enable_multi_hop,
        "policy_id": policy_id,
        "artifact": backend.artifact.to_dict(),
        "all_replays_matched": all_replays_matched,
        "contextgraph_minus_recency_later": round(cg_acc - rec_acc, 4),
        "contextgraph_minus_flat_later": round(cg_acc - flat_acc, 4),
        "total_compute": {
            "calls": total_calls,
            "input_tokens": total_input_tokens,
            "output_tokens": total_output_tokens,
            "total_latency_ms": round(total_latency_ms, 3),
            "estimated_cloud_cost_usd": 0.0,
        },
        "arms": arm_reports,
    }
    if custody_root is not None:
        manifest_path = custody_root / f"seed-{cfg.seed}" / "m4-asri-manifest.json"
        manifest_path.write_text(
            json.dumps(report, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        report["manifest_path"] = str(manifest_path)
    return report


def verify_m4_asri_manifest(manifest_path: str | Path) -> dict[str, Any]:
    """Offline verifier for M4 ASRI SQLite replay and receipt privacy/integrity."""

    path = Path(manifest_path)
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if manifest.get("schema") != M4_MANIFEST_SCHEMA:
        return {
            "verified": False,
            "manifest": str(path),
            "mismatches": [f"unexpected schema: {manifest.get('schema')!r}"],
        }

    machine = build_living_ops_machine()
    mismatches: list[str] = []
    checked_sqlite = 0
    checked_receipt_files = 0
    checked_receipts = 0

    for arm_name, arm_data in manifest.get("arms", {}).items():
        sqlite_path = Path(arm_data["kernel_sqlite"])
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
                        replayed = replay_branch(store, arm_data["branch_id"], machine)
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

        receipts_path = Path(arm_data["receipts_jsonl"])
        if not receipts_path.exists():
            mismatches.append(f"{arm_name}: missing receipts {receipts_path}")
        else:
            checked_receipt_files += 1
            if _sha256_file(receipts_path) != arm_data.get("receipts_jsonl_sha256"):
                mismatches.append(f"{arm_name}: receipts SHA-256 mismatch")
            else:
                for line_no, line in enumerate(
                    receipts_path.read_text(encoding="utf-8").splitlines(), start=1
                ):
                    if not line.strip():
                        continue
                    rec = json.loads(line)
                    checked_receipts += 1
                    try:
                        receipt_from_asri_dict(rec, input_digest=rec.get("input_digest", ""))
                    except (KeyError, ValueError) as exc:
                        mismatches.append(f"{arm_name}: receipt line {line_no} invalid ({exc})")

    return {
        "verified": len(mismatches) == 0,
        "manifest": str(path),
        "model_id": manifest.get("artifact", {}).get("model_id"),
        "checked_sqlite_files": checked_sqlite,
        "checked_receipt_files": checked_receipt_files,
        "checked_receipts": checked_receipts,
        "mismatches": mismatches,
    }


def _main() -> int:
    parser = argparse.ArgumentParser(description="Living Ops v0.2 M4 Local ASRI runner")
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--custody-dir", type=Path, default=None)
    parser.add_argument("--seed", type=int, default=20270201)
    parser.add_argument("--generations", type=int, default=4)
    parser.add_argument("--shift-generation", type=int, default=3)
    parser.add_argument("--no-shuffle", action="store_true")
    parser.add_argument("--mode", choices=("mock", "qwen-local", "openai-local"), default="mock")
    parser.add_argument("--worker-python", type=str, default=sys.executable)
    parser.add_argument("--asri-src", type=str, default=r"C:\AI\Resonance-ASRI\src")
    parser.add_argument("--hf-home", type=str, default=r"D:\huggingface_cache")
    parser.add_argument("--model-id", type=str, default="Qwen/Qwen3-4B-Instruct-2507")
    parser.add_argument("--revision", type=str, default="")
    parser.add_argument("--max-new-tokens", type=int, default=64)
    parser.add_argument("--host", type=str, default="127.0.0.1")
    parser.add_argument("--port", type=int, default=1234)
    parser.add_argument("--base-url", type=str, default="")
    parser.add_argument("--request-timeout", type=float, default=120.0)
    parser.add_argument("--no-strip-thinking", action="store_true")
    parser.add_argument("--disable-thinking", action="store_true")
    parser.add_argument("--allow-remote", action="store_true")
    parser.add_argument("--total-parameters", type=int, default=4_000_000_000)
    parser.add_argument("--unload-lms-model", type=str, default="")
    args = parser.parse_args()

    if args.verify_only:
        if args.manifest is None:
            parser.error("--manifest is required with --verify-only")
        result = verify_m4_asri_manifest(args.manifest)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result["verified"] else 1

    cfg = MultiHopConfig(
        seed=args.seed,
        generations=args.generations,
        shift_generation=args.shift_generation,
        enable_multi_hop=True,
    )
    rev_tag = args.revision[:12] if args.revision else "local"
    if args.mode == "openai-local":
        base_url = (
            args.base_url.strip() or _default_lmstudio_base_url(args.host, args.port)
        )
        artifact = ASRIModelArtifact(
            model_id=args.model_id,
            architecture_version="lmstudio-openai-local",
            checkpoint_digest=f"gguf-local:{args.revision or args.model_id}",
            training_manifest_digest=f"lmstudio:{base_url.rstrip('/')}",
            total_parameters=args.total_parameters,
            active_parameter_policy=(
                "openai-local-greedy-nonthinking"
                if args.disable_thinking
                else (
                    "openai-local-greedy-strip-think"
                    if not args.no_strip_thinking
                    else "openai-local-greedy-raw"
                )
            ),
        )
        unload_cmd = (
            ["lms", "unload", args.unload_lms_model] if args.unload_lms_model else None
        )
        with LMStudioOpenAIBackend(
            artifact=artifact,
            base_url=base_url,
            model=args.model_id,
            max_tokens=args.max_new_tokens,
            request_timeout_seconds=args.request_timeout,
            strip_thinking=not args.no_strip_thinking,
            disable_thinking=args.disable_thinking,
            allow_remote=args.allow_remote,
            unload_command=unload_cmd,
        ) as backend:
            report = run_m4_asri_comparison(
                backend,
                cfg,
                policy_id="lmstudio-openai-local",
                shuffle_prompt_evidence=not args.no_shuffle,
                custody_dir=args.custody_dir,
            )
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0

    worker_script = Path(__file__).resolve().with_name("asri_qwen_worker.py")
    if args.mode == "mock":
        artifact = ASRIModelArtifact(
            model_id=f"{args.model_id}@{rev_tag}",
            architecture_version="asri-s0-mock-worker",
            checkpoint_digest=f"sha256:{args.revision or 'offline-mock'}",
            training_manifest_digest="sha256:offline-mock-manifest",
            total_parameters=args.total_parameters,
            active_parameter_policy="s0-greedy-nonthinking",
        )
        command = [
            args.worker_python,
            str(worker_script),
            "--mode",
            "mock",
            "--model-id",
            artifact.model_id,
        ]
    else:
        from .asri_qwen_worker import resolve_local_hf_snapshot

        snapshot_path, resolved_rev = resolve_local_hf_snapshot(
            hf_home=Path(args.hf_home),
            model_id=args.model_id,
            revision=args.revision or None,
        )
        artifact = ASRIModelArtifact(
            model_id=f"{args.model_id}@{resolved_rev[:12]}",
            architecture_version="asri-s0-qwen-local",
            checkpoint_digest=f"hf-snapshot:{resolved_rev}",
            training_manifest_digest=f"hf-cache:{snapshot_path.name}",
            total_parameters=args.total_parameters,
            active_parameter_policy="s0-greedy-nonthinking",
        )
        command = [
            args.worker_python,
            str(worker_script),
            "--mode",
            "qwen-local",
            "--asri-src",
            args.asri_src,
            "--hf-home",
            args.hf_home,
            "--model-id",
            args.model_id,
            "--revision",
            resolved_rev,
            "--max-new-tokens",
            str(args.max_new_tokens),
        ]

    with PersistentSubprocessASRIBackend(artifact=artifact, command=command) as backend:
        report = run_m4_asri_comparison(
            backend,
            cfg,
            policy_id=f"asri-s0-{args.mode}",
            shuffle_prompt_evidence=not args.no_shuffle,
            custody_dir=args.custody_dir,
        )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
