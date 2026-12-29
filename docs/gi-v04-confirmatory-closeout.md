# GI-v0.4 Confirmatory Campaign Closeout & Independent §7 Acceptance Record

- **Plan ID:** `gi-v04-confirmatory-campaign-202706`
- **Frozen Plan SHA-256:** `b83c60f8d0b8045036cf9a99048fab6ec87fc98aae3c4f5d579916f78dc911fb` (`configs/gi-v04-confirmatory-plan.json`, untouched since freeze commit `8c9a48f`)
- **Frozen Execution Code Commit:** `154a6e29a016a58e731e5295b680cccf3e2f0771` (`gi_v04_arena.py`, `gi_v04_m5.py`, `gi_v04_transfer.py`, `gi_v04_adaptation_efficiency.py`, `scripts/run_gi_v04_confirmatory.py` — byte-identical during live collection at `main @ 7c028d2`)
- **Governance Contract:** `docs/mechanism-governance-v0.1.md` (§1, §2, §4, §7, §8, §10, §12)
- **Registry Node:** `gi_v04_m5_abstract_principles` (`configs/mechanism-registry-v0.1.json`)
- **Independent §7 Verdict:** **`promoted` (`proposed -> model_generalized`)**
- **Highest Supported Scope:** `G1_non_degradation+G2_cross_schema+G4_two_model_families`
- **Failed Boundaries:** `[]` (none under frozen Option A contract; methodological limits explicitly disclosed in §6)
- **Promotion Event SHA-256:** `32aafd59654caa2e27f08f3dc1ec08e62fa062bbad2cc1f2b34414c239360ab8`
- **Independent Evaluation SHA-256:** `e42ef513261e3a577947c0e279d741b36e6eda8605b4ebf55b80d8a6908e18cf`
- **Acceptance Timestamp (UTC):** `2026-12-29T05:25:19Z`
- **Authority Separation (§7):** `proposer_id = gi_v04_confirmatory_executor` ≠ `acceptor = independent_erl_judge`
- **Execution Environment:** Python `3.12.10`, single local NVIDIA RTX 3080 Ti (12 GB VRAM), `$0.00` cloud API spend, `7,224` confirmatory live LLM calls (`120` §8 + `3,456` Track A + `3,648` Track B).

---

## 1. Execution Provenance, Interrupted-Attempt Disclosure & Outcome-Blind Hardening

1. **Zero Interim Peeking & Interrupted Prior Attempt Disclosure:**
   - Pre-campaign **§8 Model Sampling Characterization** completed on `2026-12-28` (`120/120` valid calls, `0` malformed, `docs/gi-v04-s8-characterization-record.md`).
   - An initial unbrokered launch of `track_a_gemma4_normal` on `2026-12-28` was preempted at `52m 48s` by an external `lms-cli unloadModel` call before completing; the partial unsealed directory was discarded unexamined (zero interim peeking, zero partial receipts retained).
   - The full confirmatory campaign (`track_a`, `track_b`, `evaluate`) was dispatched exclusively on the host `gpu` lane via Qantara (`rw-gi-v04-confirmatory-202706-gpu-001.json`), running undisturbed from `2026-12-28 22:38` to `2026-12-29 02:28:50` (`exit_code = 0`) and dual-archiving all bundles cleanly.
2. **Outcome-Blind Acceptance Hardening (Zero Outcome-Induced Bias):**
   - Prior to inspecting a single confirmatory number, an independent code audit of `main @ 7c028d2` identified acceptance-layer gaps: the §7 judge trusted caller-supplied `decisions_by_model` booleans and treated `run_summary` as optional, and `evaluate_confirmatory_campaign` did not verify `CUSTODY_SHA256SUMS.json`, bi-directional SQLite receipt field parity (`schema_level`, `pair_id`, `pair_side`, `used_layer`, `m5_principle_suspended`), or exact denominators.
   - All acceptance-layer defects were remediated and locked behind adversarial unit tests (`33/33` passing, `Ruff = 0`) **while completely blinded to the confirmatory results**, without touching any frozen execution file or threshold.
   - Final unblinding and independent evaluation were then executed strictly from the **10 dual-archived `.tar.gz` bundles** via `scripts/accept_gi_v04_confirmatory.py --archives-dir ... --secondary-archive-dir ...`, confirming **100.0% numerical parity** with the live-run evaluation (`point_estimate`, `adjusted_p_value_if_applicable`, and all per-model decisions identical).

---

## 2. Independent 10-Archive Clean-Room Custody Verification

All 10 distinct custody archives (`2` §8 + `4` Track A + `4` Track B) matched bit-for-bit across primary (`artifacts/archives/`) and off-workspace secondary custody storage, passed isolated `python -B` clean-room restoration (`legacy_telemetry_events = 0`, `python_version = 3.12.10`), passed bi-directional SQLite-to-JSONL field parity, and passed full world-generator reconstruction (`120/120` §8 calls, `4,608/4,608` Track A decisions, `5,376/5,376` Track B decisions):

| Bundle Name | `bundle_sha256` (`CUSTODY_SHA256SUMS.json`) | `archive_sha256` (`.tar.gz`) | Secondary Parity | Clean-Room `python -B` |
|---|---|---|---|---|
| `s8_characterization_gemma4` | `b07ee64731ce067e3499e18b67b6ab7869b4c53f490fe21b1f36b7e1b759f118` | `98f58776505b08aa6a2ef683e57ca9aceae371674c1205178314c61932885631` | `true` | `verified` |
| `track_a_gemma4_normal` | `337e8949df7ebcef1f413bf6cc387c7d84d1c5b3fddd45f9d46f1c68b97322fb` | `519b2ca1cab17761ede4aca9034b6748f28b898ff1535ba669f5b5d4f1f0e4d3` | `true` | `verified` |
| `track_a_gemma4_inverted` | `e79908f16307d74cc5831f142f6238eedff21add428190cf3b9505c92db13474` | `8e1788eb9bcc1dd1903546f50a0a1c71185a8a77a3ff78d5fecd13fc679d0cf3` | `true` | `verified` |
| `track_b_gemma4_normal` | `98e43552e2a5d4591a185ced41d398736dab1423beccc1aeda03aef6afdef73c` | `b7893aa290c78d3b84627f069c48a038f0b2d946b1f844c8621661e1f5a1ec31` | `true` | `verified` |
| `track_b_gemma4_inverted` | `f9fbdbdc75af712d8ac024e2ac730cd8e842fa56268ed37b656ed6fbab8bb798` | `f45309ff9b01c3a18449768d23d96fb2366cc25642d052a77e16a6fac8d0d05c` | `true` | `verified` |
| `s8_characterization_qwen3` | `95c14787d115ddecb5b0e8826394a04edc9e4d32c5a52d168c429e0aabf8aa92` | `36b1186d52ea836a6aee5093f527b007d3d9c7a1f343ae956f69fc0057df4fc8` | `true` | `verified` |
| `track_a_qwen3_normal` | `37dacafe793d4d8106dcae023ec5e96b82fabe8f312e5cb4adb200978624f5c4` | `5c7316017c18a97b38fd257a339115cb6b917a6221074ec998277f1fe407a1bf` | `true` | `verified` |
| `track_a_qwen3_inverted` | `050f2feb4febae4c1edbcff2b4fd76c26e0300d6d11cc2ce2a2c069ff952dceb` | `c824ec5c04841c9669907402c5bea0001838f546a355af8f84f1701fee228888` | `true` | `verified` |
| `track_b_qwen3_normal` | `a86c3bc782d784ea33000b13d9f35f5c8b2efa45c71a94019f81e630ac816f73` | `8a603b1ccfcd3c0627370258814f57ee1009deb009cc4c3041a332764fede5ad` | `true` | `verified` |
| `track_b_qwen3_inverted` | `efbeaabe6e23c6bbb3c6cce27c1ad8f871b66a559d4634604256a5b1a6fbc35a` | `80ba63c870124727d8a3efdf17d103201929858e91463ec709acd5286c232d03` | `true` | `verified` |

---

## 3. Track A — Frozen Cross-Schema Transfer (`K = 12` Unseen Seeds `20270601..20270612`)

### 3.1 Descriptive Performance Across All 8 Arms (`72` G1 Pairs, `72` G2 Pairs, `144` Total Pairs per Model)

Malformed outputs remain strictly in the denominator and are scored incorrect (`0` malformed on `gemma-4-12b-it` across all `3,612` live calls; `6` malformed on `A9_ABSTRACT_PRINCIPLES` and `3` on `A9_NO_EXEMPLARS` for `qwen3-14b` across Track A).

| Arm | `gemma-4-12b-it` `G1 /72` | `gemma-4-12b-it` `G2 /72` | `gemma-4-12b-it` `ALL /144` | `qwen3-14b` `G1 /72` | `qwen3-14b` `G2 /72` | `qwen3-14b` `ALL /144` |
|---|---:|---:|---:|---:|---:|---:|
| **`A9_ABSTRACT_PRINCIPLES`** | **`72` (`100.0%`)** | **`64` (`88.9%`)** | **`136` (`94.4%`)** | **`62` (`86.1%`)** | **`27` (`37.5%`)** | **`89` (`61.8%`)** |
| **`A9_NO_EXEMPLARS` (`E1`)** | **`72` (`100.0%`)** | **`60` (`83.3%`)** | **`132` (`91.7%`)** | **`60` (`83.3%`)** | `13` (`18.1%`) | `73` (`50.7%`) |
| `RAW_HISTORY_LLM` | `71` (`98.6%`) | `43` (`59.7%`) | `114` (`79.2%`) | `19` (`26.4%`) | `14` (`19.4%`) | `33` (`22.9%`) |
| `SYMBOLIC_KEYWORD` | `66` (`91.7%`) | `6` (`8.3%`) | `72` (`50.0%`) | `66` (`91.7%`) | `6` (`8.3%`) | `72` (`50.0%`) |
| `A9_MINUS_M5` | `12` (`16.7%`) | `6` (`8.3%`) | `18` (`12.5%`) | `6` (`8.3%`) | `10` (`13.9%`) | `16` (`11.1%`) |
| `A8_ISOLATED_LAWS` | `12` (`16.7%`) | `6` (`8.3%`) | `18` (`12.5%`) | `5` (`6.9%`) | `4` (`5.6%`) | `9` (`6.2%`) |
| `RAW_LLM` | `11` (`15.3%`) | `12` (`16.7%`) | `23` (`16.0%`) | `1` (`1.4%`) | `6` (`8.3%`) | `7` (`4.9%`) |
| `SYMBOLIC_RULE` | `6` (`8.3%`) | `6` (`8.3%`) | `12` (`8.3%`) | `6` (`8.3%`) | `6` (`8.3%`) | `12` (`8.3%`) |

### 3.2 `G2` Cross-Schema Breakdown by Contrast Axis (`24` Pairs per Axis per Model)

| Model | Arm | `pair_para_g2` (Paraphrase) | `pair_inv_g2` (Causal Inversion) | `pair_law_g2` (Local Law Shift) | Total `G2 /72` |
|---|---|---:|---:|---:|---:|
| `gemma-4-12b-it` | `A9_ABSTRACT_PRINCIPLES` | **`24/24`** (`100.0%`) | **`16/24`** (`66.7%`) | **`24/24`** (`100.0%`) | **`64/72`** (`88.9%`) |
| `gemma-4-12b-it` | `A9_NO_EXEMPLARS` (`E1`) | **`24/24`** (`100.0%`) | `12/24` (`50.0%`) | **`24/24`** (`100.0%`) | **`60/72`** (`83.3%`) |
| `gemma-4-12b-it` | `RAW_HISTORY_LLM` | `19/24` (`79.2%`) | `5/24` (`20.8%`) | `19/24` (`79.2%`) | `43/72` (`59.7%`) |
| `qwen3-14b` | `A9_ABSTRACT_PRINCIPLES` | **`11/24`** (`45.8%`) | **`3/24`** (`12.5%`) | **`13/24`** (`54.2%`) | **`27/72`** (`37.5%`) |
| `qwen3-14b` | `A9_NO_EXEMPLARS` (`E1`) | `6/24` (`25.0%`) | `1/24` (`4.2%`) | `6/24` (`25.0%`) | `13/72` (`18.1%`) |
| `qwen3-14b` | `RAW_HISTORY_LLM` | `8/24` (`33.3%`) | `0/24` (`0.0%`) | `6/24` (`25.0%`) | `14/72` (`19.4%`) |

### 3.3 Confirmatory Hypothesis Gates (`H1` Primary & `H2` Ablation)

| Hypothesis / Metric | `gemma-4-12b-it` | `qwen3-14b` | Frozen Contract Gate |
|---|---|---|---|
| **`H1` Primary `Δ_G2` (`A9 − RH`)** | **`+29.17pp`** (`64/72` vs `43/72`) | **`+18.06pp`** (`27/72` vs `14/72`) | `>= +10.0pp` |
| `H1` Bootstrap 95% CI (Percentile / BCa) | `[+20.83, +38.89]` / `[+22.22, +40.28]` | `[+6.94, +30.56]` / `[+8.33, +33.33]` | Lower bound `> 0` |
| `H1` Seed-Level Exact Wilcoxon `p_raw` / `p_holm` | `0.000244` / **`0.000488`** (`12+ / 0− / 0=`) | `0.015625` / **`0.015625`** (`6+ / 0− / 6=`) | Holm `<= 0.025` (`0.0125 / 0.025`) |
| `H1` Secondary Paired McNemar (`G2`) | **`21–0`** (`p = 4.8e-7`) | **`14–1`** (`p = 0.000488`) | Descriptive cross-check |
| `H1` Mandatory `G1` Guardrail (`Δ_G1`) | **`+1.39pp`** (`72/72` vs `71/72`) | **`+59.72pp`** (`62/72` vs `19/72`) | `>= -2.0pp` |
| `H1` Descriptive `one_copy_of_law` (`60` unique G2) | **`+30.00pp`** (`52/60` vs `34/60`; `18–0`; `p = 0.000244`) | **`+15.00pp`** (`20/60` vs `11/60`; `10–1`; `p = 0.015625`, McNemar `0.00586`) | Sensitivity alongside registered estimand |
| **`H1` Verdict** | **`PASSED`** | **`PASSED`** | Both models passed |
| **`H2` M5 Ablation `Δ_G2` (`A9 − A9_MINUS_M5`)** | **`+80.56pp`** (`58–0`, `12/12+`, `p_holm = 0.000488`, `G1: +83.33pp`) | **`+23.61pp`** (`20–3`, `7/7` non-zero `+`, `p_holm = 0.00781`, `G1: +77.78pp`) | Gated on `H1`, `>= +10pp`, `p_holm <= 0.025` |
| **`H2` Verdict** | **`PASSED`** | **`PASSED`** | Both models passed |

---

## 4. Track B — Hybrid Efficiency (`H3`) & Interactive Adaptation Safety (`H4`) (`K = 8` Unseen Seeds `20270601..20270608`)

Both Track B models recorded **`0/3,648` malformed responses** (`0` Gemma 4, `0` Qwen3).

| Hypothesis / Metric | `gemma-4-12b-it` | `qwen3-14b` | Frozen Contract Gate |
|---|---|---|---|
| **`H3` `A9` Efficiency Accuracy (`64` decisions)** | **`100.0%`** (`64/64`) vs `RAW_HISTORY` `85.94%` | **`100.0%`** (`64/64`) vs `RAW_HISTORY` `81.25%` | `accuracy_loss <= 0.0` |
| `H3` Symptom-Drift Stale Trap Error Rate (`16` traps) | **`0.0%`** (`0/16`) | **`0.0%`** (`0/16`) | `<= 0.0` |
| `H3` LLM Calls (`A9` vs `RAW_HISTORY`) | **`16` vs `64`** (`-75.0%`) | **`16` vs `64`** (`-75.0%`) | — |
| `H3` Total Tokens (`A9` vs `RAW_HISTORY`) | `12,744` vs `132,876` (**`10.43x` reduction**) | `11,266` vs `125,336` (**`11.13x` reduction**) | `>= 5.0x` |
| `H3` Exact Seed-Level Wilcoxon `p_raw` / `p_holm` | `0.003906` / **`0.0078125`** (`8/8+`) | `0.003906` / **`0.0078125`** (`8/8+`) | Holm `<= 0.025` |
| **`H3` Verdict** | **`PASSED`** | **`PASSED`** | Both models passed |
| **`H4` Active-M5 False Alarms (`noisy_stable`)** | **`0/64`** (`Clopper-Pearson 95% <= 4.57%`) | **`0/64`** (`Clopper-Pearson 95% <= 4.57%`) | `0/64` *(see §6.1 scope caveat)* |
| `H4` Intact-Family Collateral Damage (`single_family_shift`) | **`0/64` (`0.0%`)** | **`0/64` (`0.0%`)** | `<= 5.0%` |
| `H4` Surgical M5 Suspensions (`16` shift episodes) | **`16/16` (`100.0%`)** | **`16/16` (`100.0%`)** | Descriptive |
| `H4` Post-Shift Recovery (after PR #321 `session_falsified_actions` fix) | **`13/16` (`81.25%`)**, mean `2.46` trials | **`16/16` (`100.0%`)**, mean **`2.00`** trials | Descriptive (up from `8/18 = 44.4%` pre-PR #321) |
| **`H4` Verdict** | **`PASSED`** | **`PASSED`** | Both models passed |

---

## 5. Pre-Registered Exploratory Arm `E1` (`A9_NO_EXEMPLARS`, Zero Confirmatory Alpha)

`E1` stripped all anonymized `observed_examples` from `M5` cards while preserving the abstract structural `pattern`, `applies_if`, `excluded_if`, `recommended_action`, and `failed_on_pattern`. This revealed a **sharp, model-dependent mechanistic split**:

1. **`gemma-4-12b-it` (`mixed_abstraction_and_exemplar_contribution` — ~81% driven by pure abstract principles):**
   - On `G1`, `A9_NO_EXEMPLARS` achieved **`72/72` (`100.0%`)** with zero exemplars.
   - On `G2`, `A9_NO_EXEMPLARS` achieved **`60/72` (`83.3%`)** vs `RAW_HISTORY` `43/72` (`59.7%`): **`Δ_G2 = +23.61pp`** (95% CI `[+15.28pp, +34.72pp]`, `17–0` discordant, exact Wilcoxon `p = 0.000488`, McNemar `p = 7.63e-6`) — solving `24/24` paraphrase and `24/24` local law shift without a single source exemplar.
   - Adding anonymized source exemplars (`A9_ABSTRACT_PRINCIPLES` vs `A9_NO_EXEMPLARS`) added a modest `+4/72` (**`+5.56pp`**, `4–0`, `p = 0.0625`), concentrated entirely on `causal_inversion` (`12/24 -> 16/24`).
2. **`qwen3-14b` (`curated_anonymized_exemplars_plus_exclusion_rules_drive_transfer` on `G2` at `RB=0`):**
   - On `G1`, pure abstract principles alone produced a massive gain: **`60/72` (`83.3%`)** vs `RAW_HISTORY` `19/72` (`26.4%`, **`+56.94pp`** with zero exemplars!).
   - On `G2` under `RB=0`, removing exemplars collapsed performance to raw-history level (`13/72 = 18.1%` vs `14/72 = 19.4%`, `Δ = -1.39pp`, `p = 0.625`), whereas adding anonymized source exemplars lifted `G2` by **`+19.44pp`** (`27/72 = 37.5%`, `16–2` discordant, Wilcoxon `p = 0.00781`, McNemar `p = 0.000656`).

**Scientific interpretation:** Abstract structured `M5` principles alone strongly drive same-schema (`G1`) performance in both models and drive >80% of cross-schema (`G2`) transfer in the stronger semantic mapper (`gemma-4-12b-it`), while anonymized source exemplars act as an essential cross-schema bridge for weaker `RB=0` mappers (`qwen3-14b`).

---

## 6. Explicit Scientific Limitations & Scope Boundaries

In accordance with `docs/mechanism-governance-v0.1.md` §1 and §10, promotion to `model_generalized` is bounded strictly by the following explicit disclosures:

1. **`H4` `noisy_stable` Single-Blip Ceiling:** In `GI-v0.4`, `noisy_stable` injects exactly 1 outcome flip per episode (`cache_0`) while suspension requires `falsification_threshold = 2` consecutive attributed failures. Because the matching active `M5` principle recommends the true optimal action on clean trials, no principle can reach 2 consecutive attributed failures under the current single-blip regime. Therefore `0/64` confirms **design-level resistance to isolated transient blips**, not resistance to bursty/consecutive noise; multi-blip/bursty noise stress testing is assigned to `GI-v0.5`.
2. **`local_law_shift` Polarity-Reversal Symmetry:** Swapping `normal` and `inverted` polarities exchanges sides `A` and `B` of `local_law_shift` identically (`24/24` reversed prompt digests verified in both models). The seed remains the independent unit (`K = 12`), and the `one_copy_of_law` sensitivity (`60` unique `G2` pairs) confirms the primary finding holds robustly on both models (`+30.00pp`, `p = 0.000244` on Gemma 4; `+15.00pp`, `p = 0.015625` on Qwen3).
3. **`qwen3-14b` `G2 causal_inversion` Ceiling at `RB=0` & Malformed Outputs:** `qwen3-14b` remained weak on bag-of-words-identical `G2 causal_inversion` at `RB=0` (`3/24` on `A9`, `0/24` on `RAW_HISTORY`) and produced `6` malformed `A9` responses in Track A (counted incorrect). Bounded reasoning (`RB > 0`) on `G2 causal_inversion` is a direct `GI-v0.5` hypothesis.
4. **Deterministic `M5` Compilation (`C = 0`) vs Open Induction (`C > 0`):** `GI-v0.4` compiles `M5` deterministically from neutral `Gen-1/Gen-2` ledgers (`C = 0` LLM setup calls). Live LLM-proposed `M5` induction with full two-polarity `C > 0` accounting and wire-propagated `RB > 0` is scoped to `GI-v0.5` (`src/resonance_world/experimental_runtime/gi_v05_llm_m5.py`).
5. **Synthetic Arena Boundary:** Confirmed scope is `model_generalized` within the frozen `GI-v0.4` synthetic operational arena (`G1` + `G2` + two local model families), NOT `naturalistic_validated` production SRE deployment.

---

## 7. Independent Verification Reproduction Commands

```bash
# 1. Verify hash-chained mechanism registry integrity (zero external artifacts required)
python -B scripts/accept_gi_v04_confirmatory.py --verify-only

# 2. Re-run full clean-room 10-archive independent audit + hardened §7 dry-run review
python -B scripts/accept_gi_v04_confirmatory.py \
  --expected-plan-sha256 b83c60f8d0b8045036cf9a99048fab6ec87fc98aae3c4f5d579916f78dc911fb \
  --archives-dir artifacts/archives \
  --secondary-archive-dir "<secondary-custody-archive-dir>" \
  --acceptor-id independent_erl_judge \
  --review-record "independent-reverification"
```
