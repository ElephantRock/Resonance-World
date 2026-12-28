# GI-v0.4.4 / GI-v0.4.5 Frozen Transfer & GI-v0.4.3 Interactive Adaptation/Efficiency — Exploratory Pilot Closeout Memo & External Custody Anchors

**Status:** `CLOSED — EXPLORATORY PILOT ONLY (NON-CONFIRMATORY)`  
**Date:** 2026-12-28  
**Branch:** `feature/gi-v04-4-scientific-fixes` (base `main @ 6810e09`, PR #319)  
**Design Spec & Custody Policy:** `docs/gi-v04-design-spec.md`, `docs/gi-v04-custody-and-restore-policy.md`, `docs/mechanism-governance-v0.1.md`  
**Prior Baseline Memo:** `docs/gi-v04-2-pilot-closeout.md` (`4` bundles on `6810e09`)  
**Python Runtime:** `3.12.10` (`pre_call_audits_passed = true`, `legacy_telemetry_events = 0` across all `18` post-`v0.4.2` bundles; `22` cumulative dual-archived bundles total)  
**Cloud Spend:** `$0.00` (local LM Studio inference on `gemma-4-12b-it` and `qwen3-14b`, `disable_thinking=True`)

## 1. Scope & Governance Classification

Per `docs/mechanism-governance-v0.1.md` and `docs/gi-v04-design-spec.md §7`, all live campaigns closed in this memo are strictly **`exploratory_pilot_only`**. No confirmatory claim or mechanism registry promotion is made from these 3-seed pilots. Their role is to verify the scientific fixes from `GI-v0.4.2`, test out-of-sample generalization on fresh unseen seeds (`20270501..20270503`), validate the interactive `Adaptation` and hybrid `Efficiency` branches (`GI-v0.4.3`) across both `normal` and `inverted` law polarities, and supply empirical paired-discordance estimates to size a prospectively frozen Confirmatory Gate.

## 2. Engineering Progression (`6810e09` → `feature/gi-v04-4-scientific-fixes`)

1. **`b653473` (`GI-v0.4.4`):** Covered `causal_inversion` in `M5` via balanced 2-service-per-polarity source coverage, decoupled `G2` telemetry templates from `G1` lexical shortcuts, hardened `OpenAICompatTransferBackend` (`disable_thinking`, `<think>` stripping, `max_tokens=64`), fixed `m5_used_count` accounting, and aligned `GI-v0.4.3` adaptation episodes with seed-driven law variants.
   - *Result:* `G1` jumped to `100.0%` (`18/18`) on `gemma-4-12b-it` and `88.9%` (`16/18`) on `qwen3-14b`; `A9` malformed responses dropped from `31/360` to `0/72`; `causal_inversion` jumped from `1/24` (`v0.4.2`) to `9/12` (Gemma 4) and `6/12` (Qwen3). Forensic audit showed `36/39 (92.3%)` of remaining `G2` errors (`25%` accuracy) were caused by `ACTION_TO_CLASS` semantic poisoning and terse pattern slugs.
2. **`5541600` (`GI-v0.4.5`):** Removed semantic `ACTION_TO_CLASS` bias from `M5`, and added anonymized `G1` `observed_examples` and explicit `excluded_if` clauses to `M5` principles.
   - *Result:* `G2` jumped by **`+41.7 pp`** on dev seeds (`25% → 66.67%`) and reached **`69.44%`** on fresh unseen seeds (`20270501..03`) with zero dev→unseen overfitting (`80.56% → 81.94%`).
3. **`GI-v0.4.3` Interactive Adaptation & Polarity Support (`v2` + `law_polarity`):**
   - Added explicit `[SUSPENDED_M5_PRINCIPLES]` rendering with `falsified_actions` (later tightened so the failed-action exclusion instruction and neutral `untried_actions` list appear only when at least one `M5` principle is actually suspended, protecting `noisy_stable` against transient single-trial overrides).
   - Added full `law_polarity: str = "normal" | "inverted"` support to `run_gi_v04_3_suite`, closeout manifests, and CLI (`--law-polarity`), verified by `33/33` passing offline tests in `tests/test_gi_v04*.py` and clean `ruff check src tests scripts`.

## 3. Track 1 — Frozen Transfer Results (`GI-v0.4.5 @ 5541600`)

Executed across **8 live runs** (`2` models × `2` polarities × `2` disjoint 3-seed sets: dev `20270401..03` and fresh unseen `20270501..03`; **`1,440` live LLM calls / `2,016` decisions total**):

| Arm | Dev `2 × 2` (`20270401..03`, `/72`) | Unseen `2 × 2` (`20270501..03`, `/72`) | Grand Total (`/144`) | Net Δ (`A9 − Arm`) |
|---|---:|---:|---:|---:|
| **`A9_ABSTRACT_PRINCIPLES`** | **`58/72 (80.56%)`** | **`59/72 (81.94%)`** | **`117/144 (81.25%)`** | **#1 in `8/8` runs** |
| `RAW_HISTORY_LLM` | `31/72 (43.06%)` | `41/72 (56.94%)` | `72/144 (50.00%)` | **`+45`** (`47–2`, `2.70×–2.72×` fewer input tokens) |
| `SYMBOLIC_KEYWORD` | `34/72 (47.22%)` | `26/72 (36.11%)` | `60/144 (41.67%)` | **`+57`** |
| `A9_MINUS_M5` | `13/72 (18.06%)` | `11/72 (15.28%)` | `24/144 (16.67%)` | **`+93`** (`95–2`) |

- **Per-model unseen (`20270501..03`) highlights:** `gemma-4-12b-it` reached **`34/36 (94.44%)`** (`18/18 = 100.0%` on `normal` with `G1=100%`, `G2=100%`; `16/18 = 88.89%` on `inverted`); `qwen3-14b` held steady at **`25/36 (69.44%)`** across both dev and unseen (`G1 = 100%` / `88.9%`, `G2 = 50%` under `disable_thinking=True`).
- **Zero overfitting:** Pooled `A9` accuracy rose slightly from dev (`80.56%`) to fresh unseen seeds (`81.94%`), with `G2` improving from `24/36 (66.67%)` to `25/36 (69.44%)`.

## 4. Track 2 — Interactive Adaptation & Hybrid Efficiency (`GI-v0.4.3`, Unseen Seeds `20270501..03`)

Executed across **6 live bundles** (`v1 normal`, `v2 normal`, `v2 inverted` × `2` models; `342` live LLM calls / `504` decisions per bundle = `2,052` live LLM calls / `3,024` decisions total):

### 4.1 Hybrid Efficiency (`12` decisions/arm/bundle; `72` cumulative decisions for `A9`)
- **`A9_ABSTRACT_PRINCIPLES`:** **`72/72 (100.0%)`** across all `6/6` bundles (`v1 normal`, `v2 normal`, `v2 inverted` on both models), **`0.0%`** `stale_rule_error_rate`, **`0.75`** `system1_offload_ratio` (`3` LLM calls vs `12`), **`10.06×–11.32×` fewer tokens** and **`3.89×–6.41×` lower latency** vs `RAW_HISTORY_LLM`, achieving quality-gated `positive_savings` (`break_even`: `0` decisions tokens, `1` decision latency).
- **Controls:** `SYMBOLIC_RULE` and `SYMBOLIC_KEYWORD` suffered `100.0%` stale-rule error on symptom-drifted traps; `RAW_HISTORY_LLM` scored `33.3%–83.3%` with `66.7%–100%` trap errors at `10×` higher token cost.

### 4.2 Interactive Adaptation (`stable`, `noisy_stable`, `single_family_shift`)

| Model / Run | `A9` Mean Acc | `RAW_HISTORY_LLM` | `A9_MINUS_M5` | `noisy_stable` / `fa` | `single_family_shift` Rec (`coll`) |
|---|---:|---:|---:|---:|---:|
| `qwen3-14b` (`v1 normal`) | `84.72%` | `61.57%` | — | `100.0%` / `0.0` | `1/3` (`0.0%`) |
| `qwen3-14b` (`v2 normal`) | `87.50%` | `43.52%` | — | `100.0%` / `0.0` | **`2/3`** at `rec=2.0` (`0.0%`) |
| **`qwen3-14b` (`v2 inverted`)** | **`88.89%`** | `37.96%` (`+50.93 pp`) | `42.13%` | **`100.0%` / `0.0`** | **`2/3`** at `rec=2.0` (`0.0%`) |
| `gemma-4-12b-it` (`v1 normal`) | **`86.11%`** | `84.72%` | — | `100.0%` / `0.0` | `1/3` (`0.0%`) |
| `gemma-4-12b-it` (`v2 normal`) | `82.87%` | — | — | `94.44%` / `0.0` | `1/3` (`0.0%`) |
| `gemma-4-12b-it` (`v2 inverted`) | `84.26%` | `84.26%` | `34.72%` | `94.44%` / `0.0` | `1/3` at `rec=2.0` (`0.0%`) |

- **Surgical suspension & zero collateral:** Across all `18/18` model-seed runs (`6` bundles × `3` seeds), `A9` suspended **only** `["p-0003"]` under `single_family_shift` with **`0.0%` collateral error** on intact families and **`0.0` false alarms** under `noisy_stable`.
- **Forensic refinement committed after `v2` pilots:** Inspection of `gemma-4-12b-it` `v2` receipts showed `v2` cut post-suspension repetition `3×` (`75% → 25%`), while a single same-alias `system2_override` in `noisy_stable` (`seed=20270503, step=5`) was triggered by rendering the exclusion instruction even when no principle was suspended. The final commit scopes the exclusion wording and `untried_actions` strictly to active `[SUSPENDED_M5_PRINCIPLES]` states.

## 5. External Custody Anchors (`18` Post-`v0.4.2` Dual-Archived Bundles)

All `18` bundles below are dual-archived in `artifacts/archives/` and an independent off-workspace secondary custody archive (per `docs/gi-v04-custody-and-restore-policy.md §2.4`), with bit-for-bit verified `SHA-256` equality and isolated `python -B` clean-room restore verification (`verified = true`, `pre_call_audits_passed = true`):

| Archive Filename | Files | Bytes | `bundle_sha256` | Archive `SHA-256` |
|---|---:|---:|---|---|
| `gi_v04_4_pilot_gemma4_normal.tar.gz` | `65` | `258,733` | `a446d371abdb8020df63eaa045a88009af9e60b00ab6da4937fb8a52777cd72b` | `944106a6aaef8fa5804aec0aaecd3186ac6661f55e2835dbce2896b0a99a9712` |
| `gi_v04_4_pilot_gemma4_inverted.tar.gz` | `65` | `258,837` | `7e75da881a04c2d2940afebd5e4fd9aedf4a624097b683fee65ba85ba08676cf` | `cd2bb773c25622fcca0f6dae27ab8738b5a7dd00c3f183badaef1586b54c19c6` |
| `gi_v04_4_pilot_qwen3_normal.tar.gz` | `65` | `258,254` | `99404a8132afc6dc1dbc8c8437944d8eeb14b7c55e0bdc3d615365f13a23db23` | `4805a8c47d6b69cd6b8948d02c0033cd6c5715ef41ee57d6530ff9b63c884796` |
| `gi_v04_4_pilot_qwen3_inverted.tar.gz` | `65` | `257,928` | `8826e812247c75224d0c4ab803f118bc8fbf46fe903e71e8687206c418bee858` | `6d08416b84f966c88b48144466894c44732172fc4e4c3df5176189d1650ebaae` |
| `gi_v04_5_pilot_gemma4_normal.tar.gz` | `65` | `260,834` | `92a2985556ab1fc2aa5c0faf147066d8c6819c71fda238a756c62c42306c946a` | `11a695c1e4d867733a76858f3e40e6dd4c775ef29e7c9ec1df05eb325c7b3f4a` |
| `gi_v04_5_pilot_gemma4_inverted.tar.gz` | `65` | `260,640` | `813a664f8622dcf9a016e32f9ee2015d321ab2a67d7c4d92e273876925499d5a` | `5a740942fffbc8af98dbf812baab5fc722dcee901f1cf441d00a753c3c22f589` |
| `gi_v04_5_pilot_qwen3_normal.tar.gz` | `65` | `261,409` | `35eb5932a985f779cff4a395b898aaaf8b892b1c0594e64800675da7b9e4c3e8` | `05b663ea004d273d5c06eb103aa397de3f2d69a04176c0c5a3bbe690c7ad7a7d` |
| `gi_v04_5_pilot_qwen3_inverted.tar.gz` | `65` | `260,597` | `88656a4aa4ea968119aafced67c669940281507bc592697d1e424959f9bc23ae` | `37cb569f26640130aed09ef98379e74f957edf9fe993b73c2f269da354cdf9a8` |
| `gi_v04_5_unseen_202705_gemma4_normal.tar.gz` | `65` | `260,786` | `cc3cbaa8c8319f58d4700c3597b94bcd82d897b7dc72c4382e7e4cca979aa547` | `ac8c5efe27aeb125177879c4c02a6868765d1062a5303024422ca56a527aea48` |
| `gi_v04_5_unseen_202705_gemma4_inverted.tar.gz` | `65` | `260,434` | `61aa57ef6473f9dd8bffd57407d22682066280438972f1e95decc5f7393388fd` | `c08d3a6145d04ab79c03bc2384e0a38a409f50d89e0bd977db673143b2605914` |
| `gi_v04_5_unseen_202705_qwen3_normal.tar.gz` | `65` | `260,844` | `9d2df843edd5cac13fc62a0e61d0de3cb30a4410d4df714abdecc77a43446058` | `51df137be005267f2e195a045cb54ac13e81317147c8d1c463f91fe035d46585` |
| `gi_v04_5_unseen_202705_qwen3_inverted.tar.gz` | `65` | `260,692` | `de9444b4316efa4685e902f2967745601c612cc964c3ccfafa1c9a302da148f8` | `1cbdd1231c80986efcc36325232e70f36b2d507bc675a2d4b74421b07f985d35` |
| `gi_v04_3_pilot_202705_gemma4_normal.tar.gz` | `85` | `213,294` | `f26e730752117d0d0b63553ffaad1e6d4a8019d2fc68dc6f9b763b7c9021a81b` | `dc074b8815a9d0a54a683d132e5b726c9f503a42fb060129299f27da47d7c57e` |
| `gi_v04_3_pilot_202705_qwen3_normal.tar.gz` | `85` | `213,923` | `c6120144e3d21c93f77c297c0360915b392edc6035cf642d5b5d77a389260f86` | `66a5c6247fa260f8b79edaedb64ffc98f20abf8f195aab490adc59d334ccf7de` |
| `gi_v04_3_v2_pilot_202705_gemma4_normal.tar.gz` | `85` | `214,506` | `33a92215192429f70c08475894eacd73319bc685730dff6a96df140b9e7d64f9` | `a8498c02f0fb8aece706e03fa800fc46378bec29c03110801c1b5636ee23137c` |
| `gi_v04_3_v2_pilot_202705_qwen3_normal.tar.gz` | `85` | `214,743` | `b997838e090aec9e9f7cf5176aa76bb05bb6e705dbd98b46b07012893c6ff00f` | `d319139a688f61a64149dc256cc83f639890a7fd8ec689e5d6cb09fc606f15c6` |
| `gi_v04_3_v2_pilot_202705_gemma4_inverted.tar.gz` | `85` | `214,621` | `d8440984a5438ef02372a6e441fd225ac473212076f6f3b81fbcf27f53e177a1` | `528fa3b06eda88ea30b2a3decae11bdfa7f43be491aab4d60b459a6618231e45` |
| `gi_v04_3_v2_pilot_202705_qwen3_inverted.tar.gz` | `85` | `215,106` | `60ccb305968651c22751fbca1e66a18bd001b241424b75503ffa44a7bd032674` | `e26f4ff13cad0a3621ebc08ad6c63ae2535c435e689853f76a22da69c16a20e0` |

## 6. Remaining Open Gaps & Next Gate

1. **Confirmatory Gate:** Freeze a pre-registered statistical contract (`N` fresh seeds, `SESOI`, CI method, stopping rule) using the observed `47–2` paired discordance before running any confirmatory campaign.
2. **Qwen3 `G2` `RB=0` ceiling (`50%`):** Evaluate a bounded thinking budget (`RB > 0`) ablation in a separate track to measure accuracy lift vs token/latency cost on `causal_inversion` and `pair_law_g2`.
3. **Beyond deterministic `M5` & `G1/G2`:** Future `GI-v0.5+` stages will test open-ended LLM-proposed `M5` induction with independent validation and cross-environment capability portability (`G3`).
