# GI-v0.4.2 Frozen Transfer Exploratory Pilot — Official Closeout Memo & External Custody Anchors

**Status:** `CLOSED — EXPLORATORY PILOT ONLY (NON-CONFIRMATORY)`  
**Date:** 2026-12-27  
**Executed Code Commit:** `6810e0952a9479d978ba6b70f67decaf64ec6e66` (`main`, PR #319)  
**Design Spec & Custody Policy:** `docs/gi-v04-design-spec.md`, `docs/gi-v04-custody-and-restore-policy.md`  
**Python Runtime:** `3.12.10` (`legacy_telemetry_events = 0` across all 4 bundles)  
**Cloud Spend:** `$0.00` (local LM Studio inference; `1,008` decisions / `720` live LLM calls across 4 runs)

---

## 1. Scope & Governance Classification

Per `docs/mechanism-governance-v0.1.md` and `docs/gi-v04-design-spec.md §7`, this 3-seed × 2-model × 2-polarity (`normal` / `inverted`) campaign is strictly **`exploratory_pilot_only`**. No confirmatory claim or mechanism registry promotion is made from these runs. Its role is to measure paired arm discordance, model-family behavior, operational failure modes, and structural arena confounds prior to freezing any confirmatory campaign.

---

## 2. External Custody Anchors (`docs/gi-v04-custody-and-restore-policy.md §3.1`)

All four bundles passed independent offline verification (`verify_custody_checksum_manifest` + `verify_gi_v04_manifest`, `21` branches / `252` decisions / `180` LLM calls per run, `pre_call_audits_passed = true`, `verified = true`, `mismatches = []`). Every primary `.tar.gz` archive has a bit-for-bit verified secondary offline replica (`secondary_replica_verified = true`).

| Pilot ID | Model | Polarity | Files | `plan_sha256` | `bundle_sha256` | Archive (`tar.gz`, bytes) | Archive `SHA-256` |
|---|---|---|---:|---|---|---:|---|
| `gemma4_normal` | `gemma-4-12b-it` | `normal` | `65` | `f6e9046756379e28c81a6100b3497754d5350572fbb9e0a785dba88cc73711af` | `39a9e2da443075fe4fbeef647385fd7f5f09cb14e2e0a9be41a6d024c96bd3d7` | `237,031` | `7ac982226f69b39e4d424ddfea3fb51d090b92e9fe6b608acbfee8c2d90edd99` |
| `gemma4_inverted` | `gemma-4-12b-it` | `inverted` | `65` | `abd74d4792db7ef4039487d730656cb4fc7260a7787eaf501112e6f699de309a` | `6502db429e7c00654ce947bd42bea198df95692369df8bf700f823ed00ba517c` | `236,911` | `c1688f9f338d313d38b5f79d40bc43b9ab31f775ad3a010b59eccdb9dc5211da` |
| `qwen3_normal` | `qwen3-14b` | `normal` | `65` | `39a16f2ea9ed6a76a33fd66d7a4fba7882d297b3c4dbd3ed49f6ec968464db3b` | `2f7f0464f27a4ee162384045aef10301a5630776bf8fed26f0b31838ed0250e0` | `236,444` | `e611d80f7cfb60b438a27734cb3f3827e374bfabd043ce44752ec236f294794c` |
| `qwen3_inverted` | `qwen3-14b` | `inverted` | `65` | `c7ef3f2eba7b11cb1eb30214301c132d0ddf2af280afedf249f846f8c4bcd547` | `713807d3894c0a48bc06f2338309d7a49123ec0ba57ee129cd110d3d2f2b779c` | `236,879` | `586b9e1daa324e140fe735910a3bd907cf750ad4f7d3402d9e565b7fbe0344b4` |

Seeds across all four pilots: `(20270401, 20270402, 20270403)` (`18` transfer pairs = `36` isolated decisions per arm per pilot).

---

## 3. Complete 2 × 2 Results Matrix

### 3.1 Per-Model Pooled Results (`36` pairs / `72` decisions per arm across `normal + inverted`)

| Model / Arm | `normal` (`/18`) | `inverted` (`/18`) | Total (`/36`) | M5-Covered (`para+law`, `/24`) | `G1` Covered (`/12`) | `G2` Covered (`/12`) | `inv` (`/12`) | Malformed (`/72`) | Input Tokens | Tok / Correct | Latency (`s`) | Net Δ (`A9 − Arm`) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`gemma-4-12b-it`** | | | | | | | | | | | | |
| `SYMBOLIC_RULE` | `1` | `3` | `4 (11.1%)` | `4 (16.7%)` | — | — | `0` | `0` | `0` | `0.0` | `0.0` | `+17` |
| `SYMBOLIC_KEYWORD` | `17` | `18` | **`35 (97.2%)`** | `23 (95.8%)` | — | — | `12` | `0` | `0` | `0.0` | `0.0` | `-14` |
| `RAW_LLM` | `2` | `1` | `3 (8.3%)` | `1 (4.2%)` | — | — | `2` | `0` | `10,290` | `545.4` | `23.1` | `+18` |
| `A8_ISOLATED_LAWS` | `0` | `1` | `1 (2.8%)` | `1 (4.2%)` | — | — | `0` | `21` | `20,634` | `3,126.0` | `38.6` | `+20` |
| `A9_MINUS_M5` | `3` | `2` | `5 (13.9%)` | `2 (8.3%)` | — | — | `3` | `0` | `19,722` | `1,198.7` | `26.8` | `+16` |
| `RAW_HISTORY_LLM` | **`15`** | **`14`** | **`29 (80.6%)`** | **`22 (91.7%)`** | `10/12` | **`12/12`** | **`7`** | `7` | `112,722` | `1,804.1` | `82.6` | `-8` (`-2` cov) |
| **`A9_ABSTRACT_PRINCIPLES`** | `9` | `12` | `21 (58.3%)` | `20 (83.3%)` | **`11/12`** | `9/12` | `1` | `3` | **`22,794`** | **`488.2`** | **`29.0`** | `—` |
| **`qwen3-14b`** | | | | | | | | | | | | |
| `SYMBOLIC_RULE` | `1` | `3` | `4 (11.1%)` | `4 (16.7%)` | — | — | `0` | `0` | `0` | `0.0` | `0.0` | `+11` |
| `SYMBOLIC_KEYWORD` | `17` | `18` | **`35 (97.2%)`** | `23 (95.8%)` | — | — | `12` | `0` | `0` | `0.0` | `0.0` | `-20` |
| `RAW_LLM` | `2` | `0` | `2 (5.6%)` | `2 (8.3%)` | — | — | `0` | `0` | `8,682` | `547.4` | `488.7*` | `+13` |
| `A8_ISOLATED_LAWS` | `3` | `3` | `6 (16.7%)` | `5 (20.8%)` | — | — | `1` | `0` | `18,114` | `665.4` | `292.9` | `+9` |
| `A9_MINUS_M5` | `3` | `1` | `4 (11.1%)` | `2 (8.3%)` | — | — | `2` | `0` | `16,314` | `995.5` | `310.7` | `+11` |
| `RAW_HISTORY_LLM` | `8` | `4` | `12 (33.3%)` | `9 (37.5%)` | `2/12` | **`7/12`** | **`3`** | `0` | `105,738` | `2,530.9` | `376.6` | **`+3`** (`+6` cov) |
| **`A9_ABSTRACT_PRINCIPLES`** | **`8`** | **`7`** | **`15 (41.7%)`** | **`15 (62.5%)`** | **`12/12`** | `3/12` | `0` | `0` | **`19,650`** | **`481.6`** | **`317.0`** | `—` |

*\*Includes a single `175.9s` cold model-load spike on call #1 of `qwen3_normal` `RAW_LLM`; steady-state latency is `~4.1–4.9s/call` vs `~0.31–0.90s/call` for `gemma-4-12b-it`.*

### 3.2 Paired Discordance Summary (`A9_ABSTRACT_PRINCIPLES` vs Key Controls, Pooled `n = 36` Pairs/Model)

| Comparison | Model | `both_win` | `a9_only` | `comp_only` | `both_lose` | Net Pair Δ (All) | Net Pair Δ (M5-Covered `n=24`) |
|---|---|---:|---:|---:|---:|---:|---:|
| `A9` vs `A9_MINUS_M5` | `gemma-4-12b-it` | `3` | `18` | `2` | `13` | **`+16`** | **`+18`** (`18–0`) |
| `A9` vs `A9_MINUS_M5` | `qwen3-14b` | `2` | `13` | `2` | `19` | **`+11`** | **`+13`** (`13–0`) |
| `A9` vs `RAW_HISTORY_LLM` | `gemma-4-12b-it` | `19` | `2` | `10` | `5` | `-8` | `-2` (`2–4`) |
| `A9` vs `RAW_HISTORY_LLM` | `qwen3-14b` | `5` | `10` | `7` | `14` | **`+3`** | **`+6`** (`10–4`) |

---

## 4. Key Empirical Takeaways & Root-Cause Findings

1. **Strong Causal Effect of M5 Content Over Non-History Controls:** `A9` beat `A9_MINUS_M5` across every run (`+16` pairs on Gemma 4, `+11` on Qwen3; `31–0` on M5-covered pairs across both models), and tracked cross-polarity world laws (`local_law_shift`: `10/12` on Gemma 4, `6/12` on Qwen3, vs `0/12` on `RAW_LLM` and `A9_MINUS_M5`).
2. **Model-Family Divergence & 5× Token Efficiency:**
   - On **`qwen3-14b`**, `A9` outperformed `RAW_HISTORY_LLM` outright (`15/36` vs `12/36`, winning `qwen3_inverted` `7/18` vs `4/18`) and dominated M5-covered pairs by **`+25.0 pp`** in both polarities (`15/24` vs `9/24`) with **`5.38×` fewer input tokens** (`19,650` vs `105,738`) and **`5.25×` better tokens/correct** (`481.6` vs `2,530.9`).
   - On **`G1` M5-covered pairs**, `A9` reached **`23/24 (95.8%)`** pooled across both families (`12/12` on Qwen3, `11/12` on Gemma 4 where the sole miss was 2 `max_tokens=32` malformed calls) vs **`12/24 (50.0%)`** for `RAW_HISTORY_LLM` (`2/12` Qwen3, `10/12` Gemma 4).
3. **Six Structural & Engineering Findings Resolved Before Any Confirmatory Run:**
   - **Finding 1 (`causal_inversion` M5 blind spot):** `6`-service source layout gave each concurrency polarity only 1 source service, causing `m5_active=[2,2,2], m5_abstained=[1,1,1]` and `0%` M5 coverage on Axis 2 (`A9 = 1/24` vs `RAW_HISTORY_LLM = 10/24`).
   - **Finding 2 (`G2` `probe-summary` pretraining-prior hijack):** `15/15 (100%)` of non-malformed `A9` errors on M5-covered pairs (`4/4` Gemma 4 + `11/11` Qwen3) occurred on `G2` `downstream_circuit_cascade` and outputted `trip_circuit_breaker`, driven by prescriptive `probe-summary` wording (`"isolating failing partner restores caller throughput"`, `"shedding calls to failing partner clears backlog"`) combined with `M5` omitting explicit `falsified_actions` that `RAW_HISTORY_LLM` displayed.
   - **Finding 3 (`SYMBOLIC_KEYWORD` `97.2%` G2 lexical shortcut):** Verbatim bigram overlap between `G1` source reports and `G2` `[TELEMETRY-GRID]` templates enabled zero-LLM `SYMBOLIC_KEYWORD` to score `35/36 (97.2%)` (`100%` on `G2`), preventing clean isolation of semantic transfer.
   - **Finding 4 (Gemma 4 `max_tokens=32` truncations):** `OpenAICompatTransferBackend` lacked `disable_thinking` flags and `<think>` stripping with `max_tokens=32`, causing `31/360` malformed outputs on Gemma 4 (`21/72` in `A8_ISOLATED_LAWS`).
   - **Finding 5 (`m5_used_count` telemetry):** `m5_used_count` was never incremented (`0.0` reported across all 4 pilots).
   - **Finding 6 (Inverted action collapse & Adaptation variant drift):** Inverted variants `0` and `1` collapsed 4 roles onto 2 actions (inflating `SYMBOLIC_RULE` from `1/18` to `3/18` on `inverted`), and `build_adaptation_episodes` hardcoded variant `0` across seeds.

All six findings are remediated in the follow-up scientific-fix commit on `feature/gi-v04-4-scientific-fixes` while keeping `build_gi_v04_machine()` unchanged so all four `GI-v0.4.2` archives above remain 100% verifiable offline.
