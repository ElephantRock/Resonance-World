"""Ephemeral JSONL worker bridging Living Ops M4 to local Resonance-ASRI Qwen3-4B.

Runs inside the ``Resonance-ASRI`` Python environment (e.g. ``C:\\AI\\ASRI\\.venv``)
with zero top-level ``torch``/``transformers`` imports so ``Resonance-World`` can
unit-test the protocol, snapshot resolution, and shutdown cleanup completely
offline on CPU.

Protocol (one JSON object per line on stdin/stdout):
- Request:  ``{"run_id", "policy_id", "prompt", "retrieval_count"}``
- Shutdown: ``{"command": "shutdown"}``
- Response: ``{"answer": "...", "receipt": {...}}``

On shutdown or EOF, explicitly releases model/tokenizer references and clears
CUDA cache before exiting so 0 MB of VRAM remains occupied.
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any


def resolve_local_hf_snapshot(
    *,
    hf_home: Path,
    model_id: str,
    revision: str | None = None,
) -> tuple[Path, str]:
    """Resolve an offline Hugging Face snapshot directory without network access."""

    repo_dir = hf_home / "hub" / ("models--" + model_id.replace("/", "--")) / "snapshots"
    if not repo_dir.is_dir():
        raise FileNotFoundError(f"local HF snapshots directory not found: {repo_dir}")

    if revision:
        target = repo_dir / revision
        if not target.is_dir():
            raise FileNotFoundError(f"pinned HF snapshot not found: {target}")
        return target, revision

    candidates = sorted(p for p in repo_dir.iterdir() if p.is_dir())
    if not candidates:
        raise FileNotFoundError(f"no snapshot directories found under {repo_dir}")
    if len(candidates) > 1:
        names = [p.name for p in candidates]
        raise ValueError(
            f"multiple snapshots found for {model_id!r} ({names}); pass --revision explicitly"
        )
    chosen = candidates[0]
    return chosen, chosen.name


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _mock_answer_from_prompt(prompt: str) -> str:
    """Offline prompt-only responder matching ``living_ops_m4_asri`` mock behavior."""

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
        return "direct_restart"
    matches = [
        (seq_val, act)
        for seq_val, src, act in root_actions
        if src == symptom_pair or src in dep_targets
    ]
    if matches:
        matches.sort(key=lambda item: item[0])
        return matches[-1][1]
    return "direct_restart"


def _serve_mock(model_id: str) -> int:
    pid = float(os.getpid())
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        req = json.loads(line)
        if req.get("command") == "shutdown":
            break
        prompt = str(req["prompt"])
        answer = _mock_answer_from_prompt(prompt)
        out = {
            "answer": answer,
            "receipt": {
                "run_id": str(req["run_id"]),
                "model_id": model_id,
                "policy_id": str(req["policy_id"]),
                "input_digest": _sha256_text(prompt),
                "reasoning_iterations": 1,
                "specialists_activated": ["s0-mock-worker"],
                "retrieval_count": int(req.get("retrieval_count", 0)),
                "verifier_count": 0,
                "tool_calls": 0,
                "input_tokens": max(1, len(prompt.split())),
                "output_tokens": max(1, len(answer.split())),
                "latency_ms": 1.0,
                "resource_metrics": {
                    "provider_calls": 1.0,
                    "estimated_cost_usd": 0.0,
                    "worker_pid": pid,
                },
                "outcome_metrics": {},
            },
        }
        sys.stdout.write(json.dumps(out, separators=(",", ":")) + "\n")
        sys.stdout.flush()
    return 0


def _serve_qwen_local(
    *,
    asri_src: Path,
    hf_home: Path,
    model_id: str,
    revision: str | None,
    max_new_tokens: int,
    device: str,
    dtype_name: str,
) -> int:
    if str(asri_src) not in sys.path:
        sys.path.insert(0, str(asri_src))

    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["HF_HOME"] = str(hf_home)

    import torch
    from resonance_asri.providers.qwen_local import QwenLocalProvider
    from resonance_asri.reference.config import QwenReferenceConfig
    from resonance_asri.reference.loader import load_frozen_qwen_reference

    _, resolved_rev = resolve_local_hf_snapshot(
        hf_home=hf_home,
        model_id=model_id,
        revision=revision,
    )
    ref_cfg = QwenReferenceConfig(
        model_id=model_id,
        revision=resolved_rev,
        dtype_name=dtype_name,
        device=device,
        trust_remote_code=False,
        enable_thinking=False,
        hf_home=hf_home,
    )
    loaded: Any = None
    provider: Any = None
    try:
        loaded = load_frozen_qwen_reference(ref_cfg)
        provider = QwenLocalProvider.from_reference(
            loaded=loaded,
            max_new_tokens=max_new_tokens,
        )
        pid = float(os.getpid())
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            req = json.loads(line)
            if req.get("command") == "shutdown":
                break
            prompt = str(req["prompt"])
            resp = provider.complete(prompt=prompt, purpose="living_ops_m4_rare")
            stats = provider.last_stats
            latency_ms = float(stats.latency_ms) if stats is not None else 0.0
            out = {
                "answer": resp.text,
                "receipt": {
                    "run_id": str(req["run_id"]),
                    "model_id": provider.model_id,
                    "policy_id": str(req["policy_id"]),
                    "input_digest": _sha256_text(prompt),
                    "reasoning_iterations": 1,
                    "specialists_activated": ["s0-qwen-local"],
                    "retrieval_count": int(req.get("retrieval_count", 0)),
                    "verifier_count": 0,
                    "tool_calls": 0,
                    "input_tokens": int(resp.input_tokens),
                    "output_tokens": int(resp.output_tokens),
                    "latency_ms": latency_ms,
                    "resource_metrics": {
                        "provider_calls": 1.0,
                        "estimated_cost_usd": 0.0,
                        "worker_pid": pid,
                    },
                    "outcome_metrics": {},
                },
            }
            sys.stdout.write(json.dumps(out, separators=(",", ":")) + "\n")
            sys.stdout.flush()
    finally:
        provider = None
        loaded = None
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            torch.cuda.ipc_collect()
    return 0


def _main() -> int:
    parser = argparse.ArgumentParser(description="Ephemeral JSONL worker for Living Ops M4 ASRI")
    parser.add_argument("--mode", choices=("mock", "qwen-local"), default="mock")
    parser.add_argument("--asri-src", type=Path, default=Path(r"C:\AI\Resonance-ASRI\src"))
    parser.add_argument("--hf-home", type=Path, default=Path(r"D:\huggingface_cache"))
    parser.add_argument("--model-id", type=str, default="Qwen/Qwen3-4B-Instruct-2507")
    parser.add_argument("--revision", type=str, default="")
    parser.add_argument("--max-new-tokens", type=int, default=64)
    parser.add_argument("--device", type=str, default="cuda:0")
    parser.add_argument("--dtype", type=str, default="bfloat16")
    args = parser.parse_args()

    if args.mode == "mock":
        return _serve_mock(args.model_id)
    return _serve_qwen_local(
        asri_src=args.asri_src,
        hf_home=args.hf_home,
        model_id=args.model_id,
        revision=args.revision or None,
        max_new_tokens=args.max_new_tokens,
        device=args.device,
        dtype_name=args.dtype,
    )


if __name__ == "__main__":
    raise SystemExit(_main())
