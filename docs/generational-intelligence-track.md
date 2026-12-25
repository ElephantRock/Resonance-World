# Generational Intelligence Track (`GI-v0.1`) — Mechanism Ablation Charter

**Branch:** `feature/generational-intelligence-track` (from `main` @ `a5359b1`)  
**Date:** 2026-12-25  
**Status:** Track Opened — Offline Ablation Harness Implemented & Verified (`$0.00` compute)

## 1. Core Research Question

> Can small local models (`12B–14B`, `Reasoning Budget = 0`) paired with structured generational mechanisms in `Resonance-World` solve multi-hop, regime-shifting problems beyond their individual baseline ceiling (`gemma-4-12b-it` `0.4259`, `qwen3-14b` `0.3889`), and **which specific mechanism drives the gain**?

Rather than treating "multi-generation intelligence" as a black box, `GI-v0.1` isolates **three orthogonal, independently toggleable mechanisms** modeled on human cultural/scientific accumulation:

| Code | Mechanism | Toggle Flag | Core Hypothesis |
|---|---|---|---|
| **M1** | **Conceptual Compression** | `enable_conceptual_compression` | Distilling raw incident logs into falsifiable 2-hop causal laws (`ConceptualLawBook`) and explicitly deprecating falsified laws after regime shifts reduces noise and `stale_memory_hits`. |
| **M2** | **Uncorrelated Blind-Spot Diversity** | `enable_blind_spot_diversity` | Rotating independent model families (`gemma-4-12b-it` + `qwen3-14b`) under an identical call budget breaks correlated single-model blind spots (e.g., `seed=20270203` vs `20270202`). |
| **M3** | **Problem Reframing Trigger** | `enable_reframing_trigger` | Triggering an explicit assumption-breaking decomposition prompt after observed failures prevents small models from repeating stale frames without adding extra calls. |

## 2. Controlled 7-Arm Ablation Matrix

Every arm runs the exact same `MultiHopConfig` task stream, seed, retrieval cap (`k=4`), total live call count (`24` rare calls/seed/arm), and `KernelStore` SQLite replay:

| Arm ID | M1 (Compression) | M2 (Diversity) | M3 (Reframing) | What It Isolates |
|---|:---:|:---:|:---:|---|
| `BASE` | 0 | 0 | 0 | Exact M4 `CONTEXTGRAPH_TOPOLOGY` baseline (single model, raw claims) |
| `A1_COMPRESSION` | 1 | 0 | 0 | Marginal effect of M1 (`Δ_M1 = A1 − BASE`) |
| `A2_DIVERSITY` | 0 | 1 | 0 | Marginal effect of M2 (`Δ_M2 = A2 − BASE`) |
| `A3_REFRAMING` | 0 | 0 | 1 | Marginal effect of M3 (`Δ_M3 = A3 − BASE`) |
| `A4_COMP_DIV` | 1 | 1 | 0 | Interaction between compressed laws & cross-family diversity |
| `A5_COMP_REF` | 1 | 0 | 1 | Interaction between law invalidation & problem reframing |
| `A6_FULL_GI` | 1 | 1 | 1 | Full stack lift (`Δ_FULL`) & synergy (`Δ_FULL − (Δ_M1 + Δ_M2 + Δ_M3)`) |

## 3. Non-Negotiable Scientific Controls

1. **Zero ground-truth leakage:** `ConceptualLawBook` (M1) and `ReframingTracker` (M3) read strictly from public observed outcomes already recorded in the arm's own ledger—never from sealed `initial_truth` or `shifted_truth`.
2. **Equal call budget:** Enabling M2 (`enable_blind_spot_diversity`) routes calls across primary and secondary backends without increasing total calls per arm (`24` rare calls/seed).
3. **Transparent denominator & offline verification:** Every arm persists `kernel.sqlite`, `receipts.jsonl`, and `gi-ablation-manifest.json` verified offline via `--verify-only` (`verified: true`, `mismatches: []`), tracking `malformed_responses`, `stale_memory_hits`, `post_shift_rare_rate`, and `successes_per_1k_output_tokens`.
4. **Strict boundary preservation:** Lives inside `src/resonance_world/experimental_runtime/generational_intelligence.py`; never modifies frozen `v0.1` artifacts or production `observer-only` boundaries.

## 4. Running the Ablation Suite

Offline deterministic mock ablation (all 7 arms, `$0.00`, zero GPU):

```bash
python -m resonance_world.experimental_runtime.generational_intelligence \
  --mode mock \
  --seed 20270201 \
  --custody-dir "/abs/path/to/gi_mock_ablation"
```

Live local LM Studio ablation (`gemma-4-12b-it` primary + `qwen3-14b` secondary, `RB=0`, `$0.00` cloud cost):

```bash
python -m resonance_world.experimental_runtime.generational_intelligence \
  --mode openai-local \
  --host 127.0.0.1 --port 1234 \
  --primary-model gemma-4-12b-it --primary-params 12000000000 \
  --secondary-model qwen3-14b --secondary-params 14000000000 \
  --seed 20270201 --max-new-tokens 128 --disable-thinking \
  --custody-dir "/abs/path/to/gi_live_ablation"
```

Offline cryptographic verification:

```bash
python -m resonance_world.experimental_runtime.generational_intelligence \
  --verify-only \
  --manifest "/abs/path/to/gi_live_ablation/seed-20270201/gi-ablation-manifest.json"
```
