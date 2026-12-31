# GI-v0.5 Exploratory Pilot Closeout & Confirmatory-Prep Audit

**Status:** Exploratory pilot campaign CLOSED on seeds `20270401..20270403` (`gi_v05_exploratory_live_pilot_only` — **zero** confirmatory claims; `GI-v0.4` frozen artifacts and `configs/mechanism-registry-v0.1.json` untouched).
**Code Baseline:** `main @ b8e7c51` (hardened in this closeout PR prior to freezing any `GI-v0.5` confirmatory plan).
**Governance Reference:** `docs/mechanism-governance-v0.1.md` and `docs/gi-v05-design-spec.md`.

## 1. Executive Summary of the Three Exploratory Waves

All exploratory live pilots were executed on the fixed 3-seed × 2-polarity (`normal`, `inverted`) neutral-action (`act_alpha`..`act_delta`) arena (`6` worlds, `24` required causal roles, `84` transfer decisions per arm per reasoning budget) on local RTX 3080 Ti hardware via LM Studio (`http://127.0.0.1:1234/v1/chat/completions`) and Qantara `gpu` lane. Every bundle passed independent cryptographic verification (`verify_custody_checksum_manifest`, `mismatches = []`).

### Wave 1 — Initial Live Induction (`v1 → v2`, Pre-Blinding, `RB = 0`)

Wave 1 tested end-to-end `Gen-1` LLM proposal + independent `Gen-2` validation (`C > 0`) under neutral action names, first exposing strict prompt/schema brittleness (`v1`) and then verifying recovery after proposer hardening (`v2`, PR `#325`):

| Run (`artifacts/` folder) | Model | `bundle_sha256` | Active Roles | Setup Tokens (`C`) | `A9` Dec Rate | `A9` `G2 Pair` | `RAW` `G2 Pair` | Fragility | Token Break-Even |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `gi_v05_pilot_gemma4_12b_neutral_rb0` (`v1`) | `gemma-4-12b-it` | `0940f06459af99d05d5545717faa46bd506294a11e22cc28d5eb05424657bad5` | `6/24` | `11,766` | `0.5238` | `0.3750` | `0.8750` | `0.2024` | `lower_quality_than_baseline` |
| `gi_v05_pilot_gemma4_12b_neutral_rb0_v2` (`v2`) | `gemma-4-12b-it` | `44f732df7a54f33142b8cf6508e7305cb47dc02ee1cc0fc0a8ffde24c5dcd2a5` | `24/24` | `14,538` | `1.0000` | `1.0000` | `0.8750` | `0.0000` | `11` decisions |
| `gi_v05_pilot_qwen3_14b_neutral_rb0` (`v1`) | `qwen3-14b` | `2ed63f743879452fd01ae7c3e81a25a57ea0b91a358b282087bf231a18e26fa2` | `0/24` | `9,472` | `0.2738` | `0.1667` | `0.0833` | `0.2024` | `lower_quality_than_baseline` |
| `gi_v05_pilot_qwen3_14b_neutral_rb0_v2` (`v2`) | `qwen3-14b` | `84c76d4737dd3028f536b885591834e66aee90c61856d681f71b1976dd98ee2c` | `17/24` | `13,269` | `0.7143` | `0.3750` | `0.1250` | `0.0119` | `10` decisions |

### Wave 2 — Executor Bounded Reasoning (`RB = 0` vs `RB = 128` vs `RB = 512` on `qwen3-14b`)

Wave 2 tested whether granting thinking tokens to the **executor** (`RB > 0`) could lift `qwen3-14b`'s `G2` plateau, and diagnosed truncation failure modes:

| Run (`artifacts/` folder) | `bundle_sha256` | Active Roles | RB | `A9` Dec Rate | `A9` `G2 Pair` | `A9` Malformed | Truncated `<think>` | Token Break-Even |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `gi_v05_pilot_qwen3_14b_neutral_rb0_rb128` | `770a2b3f69ce294c2f1dfe2d08f9d4d520d45c8b0b18cb1f23a7aa88808ac0c4` | `17/24` | `RB=0` / `RB=128` | `0.7143` / `0.0357` | `0.3750` / `0.0000` | `0.0` / high (`333/336` trunc) | `333/336` at `RB=128` | `10` / degenerate (pre-guard) |
| `gi_v05_pilot_qwen3_14b_neutral_rb0_rb512` | `dc24c30364edb533c117f1490ebb84a89eccdb9377ed86ee92e0888db50bd63b` | `17/24` | `RB=0` / `RB=512` | `0.7143` / `0.7262` | `0.3750` / `0.5000` | `0.0` / `0.1548` | `0` / `122` | `10` / `invalid_degenerate_arm` |

Key Wave 2 diagnostic findings:
1. `RB = 128` catastrophically truncated `qwen3-14b` (`333/336` decisions truncated mid-thought), motivating the degenerate-arm break-even guard (`max_breakeven_malformed_rate = 0.10`) and `reasoning_content` custody in PR `#325`.
2. At `RB = 512`, truncation remained too high (`122` truncated receipts; `A9` malformed `0.1548 > 0.10`), invalidating break-even (`invalid_degenerate_arm`).
3. Post-hoc stratification on the `17/24` `qwen3-14b` book cleanly separated **covered roles (`98.4%` accuracy)** from **uncovered roles (`0.0%` accuracy)**, with strong coverage separability (`ROC-AUC = 0.89736`), proving the primary bottleneck on `qwen3-14b` was **incomplete Gen-1 induction**, not executor reasoning budget.

### Wave 3 — Hardened Blinded `A/B/C/D/E + Cross-Book Swap` Campaign (`main @ b8e7c51`, `RB = 0`)

Following adversarial blinding (`blind_order_and_refs=True`, opaque `ev-<8hex>` refs, anti-brute-force guards, PR `#326`) and Arm `C` template parity (`excluded_if=[]`, `m5_book_source="deterministic_ceiling"`, PR `#327`), all 6 live GPU runs completed `exit=0` with `0.0` executor `malformed_rate` across every arm:

| Run | Folder (`artifacts/`) | `bundle_sha256` | Book Source | Active | `C` Tokens | `C` Latency (ms) | `A9` Dec Rate | `G1 Pair` | `G2 Pair` | `G2` Axes (`cache/inv/law/para`) | Token Break-Even | Latency Break-Even |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **1 — Arm A (`qwen3` fast)** | `gi_v05_blinded_armA_qwen3_fast` | `dea1b2cc681969647b000c5ea18d65c6d121945e0f97358a6971b5e25769a35a` | `induced_this_run` | `7/24` | `14,461` | `233,120.5` | `0.4524` (`38/84`) | `0.5000` | `0.3333` | `3/6 · 0/6 · 2/6 · 3/6` | `lower_quality` (`null`) | `lower_quality` (`null`) |
| **2 — Arm B (`qwen3` think)** | `gi_v05_blinded_armB_qwen3_think` | `32b587b4714f285b648812fb1ec6ce4a6e0b6b385c1e0699372190f536aa9bdb` | `induced_this_run` | **`24/24`** | `22,331` | `452,086.7` | **`0.9405`** (`79/84`) | **`1.0000`** | **`0.8333`** | `5/6 · 4/6 · 6/6 · 5/6` | **`17` decisions** (`S=1350`) | **`10,414` decisions** (`S=43.41ms`) |
| **3 — Arm C (`det` on `qwen3`)** | `gi_v05_blinded_armC_det_on_qwen3` | `cbb49923bba3f75ee82e7e612a6bda2d4df9636f900d3ee917edef5eb6e60fe3` | `deterministic_ceiling` | **`24/24`** | `0` | `0.0` | `0.9167` (`77/84`) | `1.0000` | `0.7083` | `3/6 · 5/6 · 4/6 · 5/6` | `0` decisions (`S=1350`) | `0` decisions (`S=41.78ms`) |
| **4 — Gemma4 Fast** | `gi_v05_blinded_gemma4_fast` | `15a6f8f140e426d9369e42b07fc347988f58d6280cece2151c393d17bf7c0085` | `induced_this_run` | `22/24` | `15,426` | `204,067.3` | `0.9643` (`81/84`) | `0.9444` | **`0.9583`** | `6/6 · 5/6 · 6/6 · 6/6` | **`11` decisions** (`S=1439`) | **`381` decisions** (`S=535.77ms`) |
| **5 — Swap #1 (`Gemma4 → Qwen3`)** | `gi_v05_blinded_swap_gemma4_on_qwen3` | `b33d92e3ee511f7fe35f84188991c3d53bcfc3fdf20cf43f75475e96e98a85a6` | `loaded_frozen_books` | `22/24` | `15,426` *(inh.)* | `204,067.3` *(src)* | `0.8929` (`75/84`) | `0.9444` | `0.7917` | `4/6 · 4/6 · 5/6 · 6/6` | **`12` decisions** (`S=1384.2`) | *(inherits `setup_latency_ms` post-fix)* |
| **6 — Swap #2 (`Qwen3-B → Gemma4`)** | `gi_v05_blinded_swap_qwen3B_on_gemma4` | `15c917ad2270547001b00876d35dc5122df0227dc81be2c0d74bf68a8679e1b2` | `loaded_frozen_books` | **`24/24`** | `22,331` *(inh.)* | `452,086.7` *(src)* | **`1.0000`** (`84/84`) | **`1.0000`** | **`1.0000`** | **`6/6 · 6/6 · 6/6 · 6/6`** | **`16` decisions** (`S=1400`) | *(inherits `setup_latency_ms` post-fix)* |

Reference baselines on Wave 3:
- **`qwen3-14b`:** `RAW_HISTORY_LLM` = `42/84` (`0.5000`), `G1=0.4444`, `G2=0.1250` (`0.0833` in Run 5 after model reload; `82/84` exact decision match vs Runs 1–3, `84/84` within Runs 1–3); `PLACEBO_CROSS_DOMAIN_M5` = `22/84` (`0.2619`), `G1=0.0556`, `G2=0.0833` (`84/84` across Runs 2/3/5).
- **`gemma-4-12b-it`:** `RAW_HISTORY_LLM` = `81/84` (`0.9643`), `G1=1.0000`, `G2=0.8750` (`84/84` exact match across Runs 4 & 6); `PLACEBO_CROSS_DOMAIN_M5` = `16/84` (`0.1905`), `G1=0.0556`, `G2=0.0000` (`84/84` exact match across Runs 4 & 6).
- **Zero-exemplar cross-family transfer (`A9_NO_EXEMPLARS_LLM_M5`):** In Swap #2 (`Qwen3-B → Gemma4`), the thinking-induced `Qwen3-B` book achieved **`84/84` (`1.0000`, `G2 Pair = 1.0000`)** even with **zero exemplars**, compared to `0.4583` on `Qwen3` and `0.3333` in Swap #1.

## 2. Critical Methodological Audit Findings (Fixed in This PR)

Deep forensic inspection of Wave 3 uncovered five subtle audit gaps that are now closed in code before any confirmatory preregistration:

1. **Arm `B` vs Arm `C` Card-Order / Display-ID Sensitivity (`24/24` Content Match, Yet `14/84` Prompt Parity):**
   - Although Arm `B` (`0.8333` `G2 Pair`) outperformed Arm `C` (`0.7083` `G2 Pair`) on `qwen3-14b`, inspecting `frozen-m5-books.json` revealed that **`24/24` active cards had identical `(failure_pattern, recommended_action, excluded_if)` content** across `B` and `C`.
   - The apparent `+0.1250` gap came from `15/24` differing `principle_id` assignments (`p-v05-0000..0003`) and card display ordering (inducing `11/40` G2-level response shifts on `qwen3-14b`, with `prompt_digest` matching on only `14/84` decisions).
   - **Fix:** `canonicalize_v05_cards_for_display` now deterministically orders cards by `displayed_pattern_order` and normalizes display IDs to `p-v05-0000..` (preserving `original_principle_id`), guaranteeing `84/84` `prompt_digest` parity for content-identical books across all `24` output permutations.
2. **Dual Economic Break-Even Reality (Tokens vs Wall-Clock Latency):**
   - Under token accounting, Arm `B` breaks even at **`17` decisions** (`C = 22,331` tokens, `S = 1,350` tokens/decision).
   - Under wall-clock latency accounting on local single-GPU inference, thinking induction took **`452.1 s`** (`452,086.7 ms`) while saving only **`43.41 ms/decision`** on `qwen3-14b` (`269.98 ms` vs `313.39 ms`), yielding a wall-clock break-even of **`10,414` decisions** (versus **`381` decisions** for `gemma-4-12b-it` fast induction, where `C = 204.1 s` and `S = 535.77 ms/decision`).
   - **Fix:** `gi_v05_arena.py` now reports BOTH `breakeven_tokens_c_over_s_vs_raw_history` and `breakeven_latency_ms_c_over_s_vs_raw_history` with identical degenerate-arm guards, and `frozen-m5-books.json` exports and inherits `setup_latency_ms`.
3. **Unconditional Proposer Calibration (`raw_brier`):**
   - Conditional Gen-2 `Brier` in Wave 3 looked deceptively good for Arm `A` (`0.0315`) because `17/24` malformed proposals were discarded prior to Gen-2 scoring.
   - Scoring all `24` raw proposals with `predicted_pass_prob` against final activation reveals the true calibration gap: **Arm `A` `raw_brier = 0.4585`** (`7/24` activated despite high confidence) vs **Arm `B` `raw_brier = 0.0273`** (`24/24` activated).
   - **Fix:** `gi_v05_llm_m5.py` and `gi_v05_arena.py` now compute and aggregate `raw_to_activation_calibration` alongside legacy `calibration_summary`.
4. **Anchored Cryptographic Verification of Loaded Frozen Books:**
   - **Fix:** `run_gi_v05_pilot_suite` (`--expected-books-sha256`) and sibling `CUSTODY_SHA256SUMS.json` verification now fail closed (`ValueError`) on any byte modification to `frozen-m5-books.json` (including card `recommended_action` or `setup_total_tokens`).
5. **Fail-Closed Transfer Determinism Verification:**
   - **Fix:** `verify_transfer_determinism` in `gi_v05_arena.py` enforces canonical receipt keys, raises `ValueError` on zero decisions or mismatched `(world_id, case_id)` sets, and separates `same_payload_action_diffs` from prompt-induced diffs.

## 3. Explicit Scientific Claim Boundaries

| Claim Area | Exploratory Evidence Status (`20270401..20270403`) | Boundary / What Is **Not** Yet Claimed |
| :--- | :--- | :--- |
| **Async System-2 Induction (`B`) > Fast Induction (`A`) under Blinding** | **Strongly supported (exploratory):** `24/24` vs `7/24` roles, `0` vs `17` malformed, `G2 Pair 0.8333` vs `0.3333`, `raw_brier 0.0273` vs `0.4585`. | Exploratory only (3 seeds); requires disjoint confirmatory holdout seeds before promotion. |
| **Cross-Family Knowledge Transfer (`Qwen3-B → Gemma4`)** | **Strongly supported (exploratory):** `84/84` (`1.0000`) with and without exemplars; isolates proposer quality (`Qwen3-B` > `Gemma4` fast) from executor quality (`Gemma4` > `Qwen3`). | Measured on two 12B–14B local families only; broader family generalization not yet tested. |
| **Semantic Superiority of `B` over Deterministic Ceiling `C`** | **Not supported (refuted as artifact):** `24/24` card content was identical; `+0.1250` gap was card-order/ID sensitivity, now eliminated by `canonicalize_v05_cards_for_display`. | Confirmatory hypothesis for `B` vs `C` must be **non-inferiority** within margin `δ`, not semantic superiority. |
| **Economic Amortization (`C > 0`)** | **Dual-axis finding:** Rapid token break-even (`11–17` decisions), but long single-GPU wall-clock latency break-even (`10,414` decisions for `Qwen3-B` vs `381` for `Gemma4` fast). | Latency amortization depends on batching/hardware and async off-path induction; cannot be conflated with token break-even. |
| **Open-Vocabulary Pattern Discovery** | **Not tested in `GI-v0.5`:** Proposals are constrained to the 4 `CANONICAL_PUBLIC_PATTERNS`. | Deferred explicitly to `GI-v0.6` open-vocabulary induction. |
| **Confirmatory Generalization & Registry Promotion** | **Not yet executed:** All 3 seeds `20270401..20270403` are **consumed as exploratory** and MUST NOT be reused. | `configs/mechanism-registry-v0.1.json` remains frozen at `GI-v0.4` until a separate `GI-v0.5` confirmatory plan passes on fresh holdout seeds. |

## 4. Readiness Checklist Before Freezing `configs/gi-v05-confirmatory-plan.json`

1. **Disjoint Holdout Seeds Only:** Exclude `20270401`, `20270402`, `20270403` permanently from the confirmatory seed list; sample fresh seeds committed in a dedicated preregistration PR before any live confirmatory GPU call.
2. **Statistically Justified Sample Size (`N` worlds / `G2` pairs):** Derive `N` explicitly from the pre-registered non-inferiority margin `δ` for `B` vs `C` (and superiority power for `B > A`, `B > RAW_HISTORY`, `B > PLACEBO`) rather than picking an ad-hoc seed count.
3. **Mandatory Closeout Controls Active:** Keep `blind_order_and_refs=True`, `canonicalize_v05_cards_for_display` enabled, `--expected-books-sha256` pinned for all cross-book swaps, and report both token and latency break-even plus `raw_to_activation_calibration` and `verify_transfer_determinism`.
4. **Re-enable Fragility & Adaptation in Confirmatory Scope (or Scope Explicitly):** Decide in the preregistration whether `fragility` and `bursty_two_blip_noise` adaptation are co-primary gates or a separate confirmatory phase.
