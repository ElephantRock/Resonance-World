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

## 5. Verified 3-Seed Live Ablation Results (`GI-v0.1`, 2026-12-25)

Executed locally via Qantara + LM Studio (`127.0.0.1:1234`, RTX 3080 Ti `12 GB VRAM`, `$0.00` cloud cost) across **3 seeds** (`20270201`, `20270202`, `20270203`) using **`gemma-4-12b-it`** (primary, `Q4_K_M`, `RB=0` via `reasoning_effort="none"`) and **`qwen3-14b`** (secondary, `Q4_K_M`, `RB=0` via `chat_template_kwargs.enable_thinking=False`), `--max-new-tokens 128`, `--request-timeout 300`:

- **Total live calls:** `504` (`168` per seed, `72` per arm across 3 seeds), **`0/504` malformed responses**.
- **Offline cryptographic verification (`--verify-only`):** `3/3` manifests **`verified: true`**, `mismatches: []`, `21/21` SQLite replays matched, `504/504` receipts verified.

| Arm | Mechanisms | Per-Seed Later (`s1, s2, s3` / 18) | Total Later (`G2–G4`) | Delta vs `BASE` | Pre-Shift (`G1–G2`) | Shift Gen (`G3`) | Post-Shift (`G4`) | Stale Hits | Out Tokens | Succ / 1k Out |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `BASE` | Baseline (M4) | `[14, 1, 6]` | `21/54 (0.3889)` | `0.0000` | `0.3889` | `0.2222` | `0.4444` | `8` | `358` | `58.66` |
| `A2_DIVERSITY` | `M2` only | `[13, 5, 5]` | `23/54 (0.4259)` | `+0.0370` | `0.4722` | `0.2222` | `0.3333` | `10` | `352` | `65.34` |
| `A3_REFRAMING` | `M3` only | `[12, 4, 7]` | `23/54 (0.4259)` | `+0.0370` | `0.4167` | `0.1667` | `0.5556` | `10` | `362` | `63.54` |
| `A5_COMP_REF` | `M1 + M3` | `[12, 10, 11]` | `33/54 (0.6111)` | `+0.2222` | `0.6111` | `0.1667` | `0.8333` | `15` | `360` | `91.67` |
| `A1_COMPRESSION` | `M1` only | `[12, 11, 11]` | `34/54 (0.6296)` | `+0.2407` | `0.6389` | `0.1667` | `0.8333` | `15` | `359` | `94.71` |
| `A6_FULL_GI` | `M1 + M2 + M3` | `[13, 12, 11]` | `36/54 (0.6667)` | `+0.2778` | `0.6667` | `0.1667` | `0.9444` | `13` | `340` | `105.88` |
| **`A4_COMP_DIV`** | **`M1 + M2`** | **`[13, 13, 12]`** | **`38/54 (0.7037)`** | **`+0.3148`** | `0.6111` | `0.1667` | **`0.9444`** | `15` | `347` | **`109.51`** |

### Key Verified Findings

1. **Beyond-baseline & above-cloud-reference performance with small local models:** `A4_COMP_DIV` (`M1 + M2`) lifted `gemma-4-12b-it` + `qwen3-14b` from `21/54 (0.3889)` to **`38/54 (0.7037)`** (`+0.3148`), surpassing the M3 cloud reference ceiling (`glm-5.3-Flash` / `glm-5.4` = `35/54 = 0.6481`) at `$0.00` cloud cost and nearly doubling token efficiency (`109.51` vs `58.66` successes/1k output tokens). `A6_FULL_GI` (`36/54 = 0.6667`) also surpassed the cloud reference while using the fewest output tokens (`340`).
2. **Variance collapse via M1 Conceptual Compression:** Raw `BASE` swung wildly across seeds (`[14, 1, 6]`), whereas `A1_COMPRESSION` stabilized at `[12, 11, 11]` and `A4_COMP_DIV` at `[13, 13, 12]`, lifting post-shift recovery (`G4`) from `0.4444` to `0.8333` (`M1`) and **`0.9444` (`17/18`)** (`M1 + M2`).
3. **Positive super-additive synergy between M1 and M2:** `Δ(M1) = +0.2407` and `Δ(M2) = +0.0370` sum to `+0.2778`, while observed `Δ(M1 + M2) = +0.3148` (**`+0.0370` positive synergy**). Cross-family diversity adds modest lift on noisy raw logs alone, but compounds sharply once M1 distills the ledger into clean conceptual laws.
4. **Remaining bottleneck (`GI-v0.2` target):** `M3` (`v0.1` per-task prompt reframing) added slight lift alone (`+0.0370`) and trimmed stale hits in `A6` (`15 -> 13`), but caused mild prompt friction on top of `M1`. Meanwhile, all `M1` arms suffered an institutional-dogma lag during the exact shift generation (`G3 = 0.1667`, `stale = 13–15`). `GI-v0.2` targets this directly with a public-signal **Generation-Level Regime-Shift Detector (`M4`)** inside `ConceptualLawBook`.

## 6. `GI-v0.2` — Generation-Level Regime-Shift Detector (`M4`)

To break the `G3` institutional-dogma bottleneck without ground-truth leakage or extra calls, `GI-v0.2` adds an optional fourth orthogonal mechanism (`enable_shift_detector: bool = False`, default `False` to preserve full `GI-v0.1` backward compatibility):

| Arm ID | M1 (Compression) | M2 (Diversity) | M3 (Reframing) | M4 (Shift Detector) | What It Isolates |
|---|:---:|:---:|:---:|:---:|---|
| `A7_COMP_SHIFT` | 1 | 0 | 0 | 1 | Marginal effect of `M4` on top of `M1` (`A7 − A1`) |
| `A8_COMP_DIV_SHIFT` | 1 | 1 | 0 | 1 | `M4` combined with the `GI-v0.1` winner (`A8 − A4`) |

### Mechanism Design (Zero Ground-Truth Leakage)

1. **Public failure observation:** After each rare task outcome, `ConceptualLawBook.record_law_outcome(...)` checks whether the executed action matched an active pre-shift law (`valid_since_gen < current_generation`) and failed (`succeeded == False`).
2. **Generation-level suspension:** Once failures against pre-shift active laws in a generation reach `shift_failure_threshold` (default `1`), `ConceptualLawBook` marks `suspected_shift_gen = generation`. Any law with `valid_since_gen < suspected_shift_gen` is immediately suspended (`is_law_suspended(law) == True`).
3. **Prompt-level dogma break:** When `enable_shift_detector` is enabled and a symptom's active law is suspended, `build_gi_prompt` replaces `[ACTIVE LAW ... -> USE ACTION: X]` with `[SUSPECTED REGIME SHIFT at gen_X | PRIOR LAW SUSPENDED] DO NOT USE suspended pre-shift action: X`, instructing the model to avoid the stale pre-shift action and explore a fresh candidate.
4. **Automatic post-shift restoration:** As soon as a new outcome in `generation >= suspected_shift_gen` is verified and distilled into `ConceptualLawBook`, its `valid_since_gen >= suspected_shift_gen` so `is_law_suspended` automatically becomes `False` and `M1` compression resumes at full strength.
5. **False-alarm & collision guards:** Already-suspended laws (`is_law_suspended(existing)`) never re-trigger shift alerts in later generations, and `is_unbridged_edge_target(symptom_pair)` prevents unbridged 2-hop symptoms from colliding with another symptom's `root_pair` law.

### Verified 3-Seed Live Ablation Results (`GI-v0.2`, 2026-12-25)

Executed locally via Qantara + LM Studio (`127.0.0.1:1234`, RTX 3080 Ti `12 GB VRAM`, `$0.00` cloud cost, `4251.8s`) across **3 seeds** (`20270201`, `20270202`, `20270203`) using `gemma-4-12b-it` (primary, `RB=0`) and `qwen3-14b` (secondary, `RB=0`), `--max-new-tokens 128`, `--request-timeout 300`, `--disable-thinking`:

- **Total live calls:** `288` (`96` per seed, `72` per arm across 3 seeds), **`0/288` malformed responses**.
- **Offline cryptographic verification (`--verify-only`):** `3/3` manifests **`verified: true`**, `mismatches: []`, `12/12` SQLite replays matched, `288/288` receipts verified.

| Arm | Mechanisms | Per-Seed Later (`s1, s2, s3` / 18) | Total Later (`G2–G4`) | `G2` | Shift Gen (`G3`) | Post-Shift (`G4`) | Stale Hits | `M4` Det / Susp | Out Tokens | Succ / 1k Out |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `A1_COMPRESSION` | `M1` | `[12, 11, 11]` | `34/54 (0.6296)` | `0.8889` | `0.1667` | `0.8333` | `15` | `0 / 0` | `359` | `94.71` |
| `A4_COMP_DIV` | `M1 + M2` | `[13, 13, 12]` | `38/54 (0.7037)` | `1.0000` | `0.1667` | `0.9444` | `15` | `0 / 0` | `347` | `109.51` |
| **`A7_COMP_SHIFT`** | **`M1 + M4`** | `[13, 11, 12]` | **`36/54 (0.6667)`** | `0.8889` | **`0.2778`** | `0.8333` | **`4`** (`-73%`) | `3 / 11` | `358` | `100.56` |
| **`A8_COMP_DIV_SHIFT`** | **`M1 + M2 + M4`** | **`[15, 13, 14]`** | **`42/54 (0.7778)`** | **`1.0000`** | **`0.3889`** | **`0.9444`** | **`6`** (`-60%`) | `3 / 10` | **`342`** | **`122.81`** |

### Key Verified `GI-v0.2` Findings

1. **New verified ceiling (`42/54 = 0.7778`, `2.00×` `BASE`):** `A8_COMP_DIV_SHIFT` (`M1 + M2 + M4`) lifted 3-seed later-generation accuracy from `21/54 (0.3889)` (`BASE`) and `38/54 (0.7037)` (`A4_COMP_DIV`) to **`42/54 (0.7778)`** (`+0.3889` over `BASE`, `+0.0741` over `A4`), while using fewer output tokens (`342` vs `347`) and reaching **`122.81` successes/1k output tokens** (`2.09×` `BASE`).
2. **`G3` institutional-dogma bottleneck broken with zero `G2`/`G4` regression:** `G3` jumped from `0.1667` to **`0.2778`** (`A7`, `+67%` relative) and **`0.3889`** (`A8`, `+133%` relative, hitting `0.50` on seeds `20270201` and `20270203`), while `stale_memory_hits` dropped from `15` to **`4`** (`A7`) and **`6`** (`A8`) with **`0` false alarms** (`m4_shift_detections = 3` across 3 seeds).
3. **Super-additive `M2 × M4` synergy:** Adding `M4` to `M1` alone gained `+2` tasks (`+0.0371`), whereas adding `M4` to `M1 + M2` gained **`+4` tasks (`+0.0741`)** — suspending stale pre-shift laws during `G3` compounds with cross-family diversity (`gemma-4-12b-it` + `qwen3-14b`) to explore uncorrelated alternatives.
4. **Bit-for-bit control reproducibility:** `A1_COMPRESSION` (`34/54`) and `A4_COMP_DIV` (`38/54`) matched `GI-v0.1` results identically across all 3 seeds, confirming zero side effects on `GI-v0.1` presets.

### Independent Audit Findings, Fixes, & Methodological Scope (`GI-v0.2` Hardening)

An independent audit of `GI-v0.1` + `GI-v0.2` (`792` recorded GI decisions verified via prompt-digest reconstruction and SQLite replay) surfaced two concrete engineering bugs (now fixed in this branch) and three methodological boundaries that directly shape `GI-v0.3`:

1. **Fixed — Partial-shift law restoration (`last_verified_gen`):** Previously, `ConceptualLawBook` judged suspension solely by origin `valid_since_gen`, which left unchanged laws permanently suspended even after re-confirmation in Gen 3+. `CompressedCausalLaw` now tracks `last_verified_gen` separately from `valid_since_gen` so unchanged laws re-confirmed at or after `suspected_shift_gen` are immediately restored.
2. **Fixed — Verifier completeness & score recomputation:** `verify_gi_ablation_manifest` now rejects empty/missing `arms`, verifies non-zero SQLite and receipt counts against `calls` / `receipt_count`, and recomputes `calls`, `rare_later_total`, `rare_later_successes`, and `rare_accuracy_later` directly from SQLite `events` to catch any tampered summary metric.
3. **Boundary — Non-apples-to-apples cloud reference:** The historical M3 cloud reference (`glm-5.3-Flash` / `glm-5.4 = 35/54 = 0.6481`) was measured on different seeds (`20270101–20270103`) and raw `CONTEXTGRAPH_TOPOLOGY` prompts without `M1` or `M4` (matching the deterministic optimal policy `72/72`). Comparing `A8 (42/54)` directly against `35/54` does **not** prove local models outperform cloud models under identical conditions.
4. **Boundary — Symbolic rule control (`public_rule`):** In an exploratory read-only control reading only the visible `A1`/`A7` prompt instructions without any LLM, simple fixed-rank symbolic policies scored **`39/54`** on `A1` and **`41`, `43`, `45` / 54** (mean `43/54`, `stale = 3`) on `A7` — matching `A8` (`42/54`). This shows that in the current closed-vocabulary arena with immediate simulator-revealed truth after one failure, the institutional scaffold (`M1 + M4`) supplies most of the gain.
5. **Next (`GI-v0.3`) priorities:** Unify evidence shuffle keys across arms (independent of `arm_name`), separate the unbridged-target collision guard from `M4`, include a mandatory `SYMBOLIC_RULE` control arm, and evaluate four regimes (stability, random failure noise without shift, partial shift, and variable-timing full shift) with delayed or incomplete feedback to isolate genuine LLM-plus-institution value.

## GI-v0.3: Experimental Controls, Mandatory Symbolic Baseline & 4-Regime Stress Suite

Implemented on `feature/gi-v03-stress-controls` (branched from `main @ 22ee83f`) with **100% backward compatibility** for GI-v0.1 and GI-v0.2 (`unify_shuffle_key=False`, `decouple_collision_guard=False`, `shift_failure_threshold=1` by default; `audit_gi.py` re-verified all `792` historical stored decisions and prompt digests with zero drift).

### Controls Added
1. **Unified evidence shuffle key (`--unify-shuffle` / `unify_shuffle_key=True`):** Shuffles prompt evidence using `(seed, task_id)` independent of `arm_name`.
2. **Decoupled root-target collision guard (`--decouple-collision` / `decouple_collision_guard=True`):** Separates the unbridged-target collision guard from `M4` so pre-shift prompts (`G1–G2`) are byte-identical across paired arms (`0/12` digest mismatches verified between `A4_COMP_DIV` and `A8_COMP_DIV_SHIFT`).
3. **Mandatory zero-LLM baseline (`SYMBOLIC_RULE` / `SymbolicRuleBackend`):** Deterministic public-prompt rule engine (`0` LLM parameters, `model_id = symbolic-rule-r1`) included in `GI_V03_PRESETS` and `run_gi_v03_stress_suite`, reporting `delta_vs_symbolic` in `attribution`.
4. **Four stress regimes (`GI_V03_REGIMES`) & configurable threshold (`--shift-threshold`):**
   - `STABLE`: No shift, no noise.
   - `NOISY_STABLE`: No shift, deterministic `15%` transient execution failures.
   - `PARTIAL_SHIFT`: `40%` of laws (`2/5` pairs) shift in Gen 3 while `60%` (`3/5` pairs) remain valid.
   - `FULL_SHIFT_VAR`: `100%` shift at variable timing (`shift_generation` varies by seed).

### Offline 3-Seed 4-Regime Stress Results (`20270201..20270203`, Mock Backends, `4/4` Custody Manifests Verified)

| Regime | `shift_threshold` | `SYMBOLIC_RULE` | `A1` / `A4` (no M4) | `A7` / `A8` (with M4) | M4 False Alarms (`A8`) |
| --- | :---: | :---: | :---: | :---: | :---: |
| `STABLE` | `1` & `2` | `54/54` (`1.0000`) | `53/54` (`0.9815`) | `53/54` (`0.9815`) | `0` |
| `NOISY_STABLE` | `1` | `41/54` (`0.7593`) | `48/54` (`0.8889`) | `41/54` (`0.7593`) | `4` |
| `NOISY_STABLE` | `2` | `49/54` (`0.9074`) | `48/54` (`0.8889`) | `48/54` (`0.8889`) | `1` |
| `PARTIAL_SHIFT` | `1` | `40/54` (`0.7407`) | `47/54` (`0.8704`) | `39/54` (`0.7222`) | `0` (`3` det) |
| `PARTIAL_SHIFT` | `2` | `44/54` (`0.8148`) | `47/54` (`0.8704`) | `43/54` (`0.7963`) | `0` (`3` det) |
| `FULL_SHIFT_VAR` | `1` | `42/54` (`0.7778`) | `38/54` (`0.7037`, `stale=15`) | `40/54` (`0.7407`, `stale=3`) | `0` (`3` det) |
| `FULL_SHIFT_VAR` | `2` | `40/54` (`0.7407`) | `38/54` (`0.7037`, `stale=15`) | `39/54` (`0.7222`, `stale=6`) | `0` (`3` det) |

**Key findings from offline stress testing:**
- Raising `shift_failure_threshold` from `1` to `2` cuts false alarms in `NOISY_STABLE` by **75%** (`4 -> 1`) and recovers `+12.96 pp` (`41/54 -> 48/54`), at a small cost of `1` extra stale hit per seed in `FULL_SHIFT_VAR` (`40/54 -> 39/54`).
- **Selective `per_law` vs. `global` suspension (`--suspension-scope per_law`, 3 seeds `20270201..20270203`, `all_replays_matched = True`):**
  - `PARTIAL_SHIFT`: `per_law (T=1)` raises `A8_COMP_DIV_SHIFT` from `39/54` (`72.22%`, `global T=1`) and `43/54` (`79.63%`, `global T=2`) to **`47/54` (`87.04%`)** (`+14.82 pp` vs `global T=1`), and raises `SYMBOLIC_RULE` to **`48/54` (`88.89%`)** by avoiding collateral suspension of unchanged laws.
  - `NOISY_STABLE`: `per_law (T=1)` isolates transient noise to the affected pair, holding `A8` at **`48/54` (`88.89%`)** vs `41/54` (`75.93%`) under `global (T=1)`.
  - `FULL_SHIFT_VAR`: `per_law (T=1)` cannot transfer shift detection across distinct laws, returning to `A4` (`38/54`, `stale=15`) vs `global (T=1)` (`40/54`, `stale=3`; `SYMBOLIC_RULE` `42/54` vs `39/54`). Because each rare pair appears once per generation, `per_law (T=2)` triggers `0` suspensions within a single generation.
- **Two-tier `escalating` suspension (`--suspension-scope escalating`, 3 seeds `20270201..20270203`, `all_replays_matched = True`):**
  - Suspends the failing root law individually on its 1st failure and escalates to global suspension once `max(2, shift_failure_threshold)` distinct laws fail in the same generation.
  - At `T=2` (`escalating_T2`): matches `global (T=2)` across all 4 regimes (`183/216 = 84.72%` on `A8`, `FA=1` in `NOISY_STABLE`, `43/54` in `PARTIAL_SHIFT`, `39/54` in `FULL_SHIFT_VAR`).
  - At `T=3` (`escalating_T3`): achieves the **best aggregate score across all 4 regimes (`187/216 = 86.57%` on `A8`; `190/216 = 87.96%` on `SYMBOLIC_RULE`)** — `53/54` in `STABLE` (`FA=0`), `48/54` in `NOISY_STABLE` (`FA=0`), `47/54` in `PARTIAL_SHIFT` (`0` global over-triggers), and `39/54` in `FULL_SHIFT_VAR` (`3/3` shifts detected, cutting `stale` from `15 -> 9`).
- Across `STABLE`, `NOISY_STABLE (T=2)`, and `FULL_SHIFT_VAR`, zero-LLM `SYMBOLIC_RULE` matches or outperforms the closed-vocabulary mock arms (`delta_vs_symbolic <= 0`), confirming why `SYMBOLIC_RULE` must remain mandatory in all future live LLM runs.

### Live Local 3-Seed 4-Regime Results (`20270201..20270203`, `gemma-4-12b-it` + `qwen3-14b`, `escalating / T=3`)

Executed locally on LM Studio via Qantara (`rw-gi-v03-live-escalating-t3-004`, `21621.5s`, **`576` live LLM calls**, **`0/576` malformed responses**, **`12/12` manifests verified** via `verify_gi_ablation_manifest`, `all_replays_matched = True`, `$0.00` cloud cost, custody in `artifacts/gi_v03_gemma4_qwen3_escalating_t3/`):

| Regime | `SYMBOLIC_RULE` (`0` LLM) | `A4_COMP_DIV` (no M4) | `A8_COMP_DIV_SHIFT` (`escalating/T=3`) | `delta_vs_symbolic` (`A8`) | M4 Det / FA (`A8`) |
| --- | :---: | :---: | :---: | :---: | :---: |
| `STABLE` | `54/54` (`100.00%`) `[18,18,18]` | `50/54` (`92.59%`) `[16,17,17]` | `50/54` (`92.59%`) `[16,17,17]` | `-7.41 pp` | `0` / `0` |
| `NOISY_STABLE` (`15%`) | `49/54` (`90.74%`) `[17,15,17]` | `46/54` (`85.19%`) `[16,14,16]` | `46/54` (`85.19%`) `[16,14,16]` | `-5.56 pp` | `0` / `0` |
| `PARTIAL_SHIFT` (`40%`) | `48/54` (`88.89%`) `[16,16,16]` | `45/54` (`83.33%`) `[14,15,16]` (`stale=5`) | `45/54` (`83.33%`) `[14,15,16]` (`stale=5`) | `-5.56 pp` | `0` / `0` |
| `FULL_SHIFT_VAR` (`100%`) | `39/54` (`72.22%`) `[13,13,13]` (`stale=9`) | `37/54` (`68.52%`) `[12,13,12]` (`stale=11`) | `38/54` (`70.37%`) `[13,13,12]` (`stale=9`) | `-1.85 pp` | `3` / `0` |
| **Aggregate (`216` tasks)** | **`190/216` (`87.96%`)** | **`178/216` (`82.41%`)** | **`179/216` (`82.87%`)** | **`-5.09 pp`** | **`3` true / `0` false** |

**Live scientific takeaways & `GI-v0.4` boundary:**
1. **Zero collateral damage & exact paired control:** Across `STABLE`, `NOISY_STABLE`, and `PARTIAL_SHIFT` (`162` tasks × 2 arms), `A8` with `escalating / T=3` produced **`0` false alarms**, **`0` over-triggers**, and byte-exact parity with `A4` (matching output token totals `330`, `330`, `335`), while catching `3/3` full shifts in `FULL_SHIFT_VAR` (`stale: 11 -> 9`, `38/54` vs `37/54`).
2. **Institutional scaffold vs. LLM contribution:** On every regime, zero-parameter `SYMBOLIC_RULE` (`190/216 = 87.96%`) outperformed the live `gemma-4-12b-it` + `qwen3-14b` ensemble (`A8 = 179/216 = 82.87%`, `delta = -5.09 pp`). This proves cleanly that in structured closed-vocabulary tasks with immediate ground-truth revelation, the crystallized institutional scaffold (`M1 + M4`) should run deterministically without LLM overhead — and that **GI-v0.4** must evaluate abstract principle induction and generalization onto unseen, unstructured/ambiguous scenarios with delayed or incomplete feedback where deterministic lookup cannot substitute for semantic reasoning.
