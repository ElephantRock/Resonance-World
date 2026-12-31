# GI-v0.5 Track A Confirmatory Closeout (`202708`, `N = 40`)

> **Official Confirmatory Verdict:** **`FAIL`** (`overall_passed = false`)
> **Governance Disposition:** No promotion in `configs/mechanism-registry-v0.1.json`; no retroactive change to thresholds, ceilings, or frozen plan; permanent consumption of holdout seeds `20270801..20270840` and `s8_seed = 20270799`; **permanent closeout of the `GI-v0.5` arena** with zero additional GPU spend, transitioning to an adversarially qualified `GI-v0.6` arena.

---

## 1. Official Verdict & Governance Summary

The preregistered live confirmatory campaign for **GI-v0.5 Track A (Option A)** executed on **`main @ 190b02f`** (`PR #330`) under the frozen machine-readable contract [`configs/gi-v05-confirmatory-plan.json`](../configs/gi-v05-confirmatory-plan.json) (`expected_plan_sha256 = ac31de55dd4ca3a11d75ddbc46462106a12002805ca467953b9a7edf001af27a`):

- **Scope:** `40` isolated holdout seeds (`20270801..20270840`, balanced `4 × 10` across law indices) × `2` polarities (`80` worlds) × `14` decisions/world × `11` arms = **`12,320` decisions** (`1,120` per arm), plus disjoint **`s8_seed = 20270799`** (`12` prompts × `5` repeats × `2` models) and **`2,240` fragility twin probes** (`1,120` for `B`, `1,120` for `Y`).
- **Execution Runtime:** `25,009.6 s` net (`17,147.0 s` in run `-001` for Phase 1 + `S8_Q`, plus `7,862.6 s` in resumed run `-003` for Phase 2 + `S8_G` + Phase 3 + automatic sealing at `2026-12-31T22:46:30Z`, `exit_code = 0`).
- **Protocol Integrity:** `status = "SEALED"`, `audit_passed = true`, `CUSTODY_SHA256SUMS.json` verified `7/7`, `_checkpoints/` removed upon sealing, and `0.00%` malformed executor outputs across all arms.
- **Strategic Decision:** Because the official confirmatory verdict is **`FAIL`** and post-hoc forensic inspection below demonstrates structural shortcut vulnerabilities in the `GI-v0.5` arena itself, `GI-v0.5` is closed permanently without further GPU investment. All lessons transfer to `GI-v0.6` under mandatory pre-live qualification gates.

---

## 2. Custody Anchors & Independent Cleanroom Verification

| Anchor / Artifact | Value / SHA-256 | Notes |
| :--- | :--- | :--- |
| Frozen plan (`configs/gi-v05-confirmatory-plan.json`) | `ac31de55dd4ca3a11d75ddbc46462106a12002805ca467953b9a7edf001af27a` | Unchanged byte-for-byte |
| Sealed bundle (`bundle_sha256`, `7/7` files) | `e087656e69e5875b96b353080379accc16f8ab737e1597695a1c45e275c79a07` | `_checkpoints/` deleted after seal |
| Frozen books (`frozen_books_sha256`) | `27c2e22a225832fa8677cbeec7d62a47396e93909d37b651da9db8ea6992b205` | Verified against anchor |
| Primary archive `.tar.gz` (`1,524,758` B) | `d9cabf9f3b61410696532cae584912a1f5a7167e97c3bd75486c1eb6716b4dc9` | `artifacts/archives/gi_v05_confirmatory_202708.tar.gz` |
| Secondary archive `.tar.gz` (`1,524,758` B) | `61742845d5bcbf5936c06b532d3ccc782cc424b9e6cb033aa2ba1d310c7f5c22` | Off-workspace custody copy |
| Decompressed `.tar` payload (`16,578,560` B) | `0cddc72e848b2a121e5fc6d12518e11935bf0a6121db27c08bf7a98fb459e94c` | **100% byte-identical** across primary & secondary |

- **Gzip Header Note (Fixed in `PR #331`):** Primary and secondary `.tar.gz` files differed by **1 byte** at offset `[4]` (the `gzip` header `mtime` field: `44db366b` vs `45db366b`, 1 second apart because `_export_custody_archive` compressed twice via `tarfile.open(..., "w:gz")`), while their decompressed `.tar` streams (`16,578,560` bytes) and `bundle_sha256` are 100% byte-identical. Historical archives are preserved untouched; `PR #331` makes `_export_custody_archive` byte-deterministic (`mtime=0`, sorted paths, normalized `TarInfo`) for all future runs.
- **Independent Cleanroom Re-Evaluation:** Running `scripts/run_gi_v05_confirmatory.py --evaluate-only` directly against the secondary archive with `--acceptor-id gi-v05-independent-cleanroom-acceptor` returned `audit_passed = true` and **100% exact match** across every metric and verdict with the live directory evaluation. Independent rescoring additionally confirmed `12,320/12,320` decisions, `320/320` canonical G2 pairs per arm (`320/320` books across all proposer arms), `2,240/2,240` fragility twin probes, and `S8` determinism (`12/12` exact action match across all 4 pairwise repeat audits for both `qwen3-14b` and `gemma-4-12b-it`, `total_same_payload_action_diffs = 0`).

---

## 3. Official Primary Gates, Operational Guards & Preregistered Diagnostics

### 3.1 Primary Confirmatory Gates (`FWER <= 0.05`, `bounded_test(stake=0.9)` + Holm)

| Primary Gate | Component | `observed_mean` | `raw_p` | `holm_adjusted_p` | `marginal_95_lcb` | `minimum_passed` | Gate Verdict |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`induce`** | `B_roles - A_roles` | `+0.459375` | `2.352e-06` | `4.871e-05` (rank 1) | `+0.314317` | `True` (≥ `+0.25`) | **FAIL** |
| **`induce`** | `B - A` | `+0.387500` | `1.624e-05` | `4.871e-05` (rank 1) | `+0.247108` | `True` (≥ `+0.15`) | **FAIL** |
| **`value`** | `B - Dq` | `+0.362500` | `2.312e-05` | `4.871e-05` (rank 2) | `+0.235156` | `True` (≥ `+0.20`) | **FAIL** |
| **`value`** | `B - Eq` | `+0.531250` | `2.459e-07` | `4.871e-05` (rank 2) | `+0.397098` | `True` (≥ `+0.25`) | **FAIL** |
| **`portable`** | `Y - Eg` | `+0.728125` | `2.852e-09` | `1.000000` (rank 3) | `+0.574867` | `True` (≥ `+0.50`) | **FAIL** |
| **`portable`** | `Y - Dg` (`null = -0.05`) | `-0.046875` | `1.000000` | `1.000000` (rank 3) | `-0.162423` | `True` (N/A) | **FAIL** |

**Exact Failure Attribution:**

1. **Three Shared Operational Guards Failed (`operational_guards_passed = false`):**
   - `b_stop_rate = 73/80 (91.25%)` — failed `< 95%` threshold (`b_stop_rate_ok = false`).
   - `b_empty_book_rate = 7/80 (8.75%)` — failed `> 5%` threshold (`b_empty_book_rate_ok = false`).
   - `y_noex_observed_g2 = 262/320 (81.88%)` — failed `< 85%` threshold (`y_noex_observed_ok = false`).
   - All remaining guards **passed**: `malformed_rate = 0.00%` across all 9 evaluated arms, `blind_order_and_refs = true`, `canonicalize_v05_cards_for_display = true`, and `books_sha256_anchor_ok = true`.
2. **Gate-Specific Failures:**
   - **`induce` (`holm_rejected = true`, `minimums_passed = true`, `extra_criteria_passed = false`):** Failed `raw_brier` full-coverage lock (`complete_coverage = false`). Arm `A` achieved `80/80 (100%)` coverage with `mean_raw_brier = 0.413984`; arm `B` achieved `mean_raw_brier = 0.057057` on `73/80 (91.25%)` calibrated worlds, missing the 7 non-stopped empty-book worlds (`20270811:normal`, `20270820:normal`, `20270822:normal`, `20270827:normal`, `20270828:normal`, `20270830:inverted`, `20270838:inverted`).
   - **`value` (`holm_rejected = true`, `minimums_passed = true`, `extra_criteria_passed = true`):** Passed every statistical and economic criterion (`B - Dq = +36.25 pp`, `B - Eq = +53.13 pp`, net `+15,713.84` tokens/book at `14` decisions on `qwen3-14b`, `no_observed_g2_decline = true`), failing **solely** due to the shared operational guard lock.
   - **`portable` (`holm_rejected = false`, `minimums_passed = true`, `extra_criteria_passed = false`):** Passed `Y - Eg = +72.81 pp (p = 2.852e-09)`, but failed non-inferiority `Y - Dg` at `-5 pp` (`observed = -4.69 pp`, `95% LCB = -16.24 pp`, `p = 1.0`), failed the quality-preservation economic condition (`Y = 0.8250 < Dg = 0.8719`, despite `+16,389.69` cross-tokenizer indexed net tokens/book: `4,007.26` `qwen3-14b` setup tokens vs `1,456.93` `gemma-4-12b-it` marginal savings/decision), and failed the `Y_noex >= 85%` guard (`81.88%`).

### 3.2 All 11 Arms — Canonical G2 & Four-Axis Breakdown (`320` pairs/arm, `80`/axis)

| Arm | Canonical G2 (`320`) | `cache_cross_schema` | `causal_inversion` | `local_law_shift` | `paraphrase` | Credited Decisions (`1,120`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `A` (`Q` fast) | `73/320` (`22.81%`) | `20/80` (`25.00%`) | `10/80` (`12.50%`) | `12/80` (`15.00%`) | `31/80` (`38.75%`) | `454/1,120` (`40.54%`; raw `511`) |
| `B` (`Q` think) | `197/320` (`61.56%`) | `46/80` (`57.50%`) | `51/80` (`63.75%`) | `48/80` (`60.00%`) | `52/80` (`65.00%`) | `888/1,120` (`79.29%`; raw `912`) |
| `C` (det. ceiling) | `230/320` (`71.88%`) | `55/80` (`68.75%`) | `56/80` (`70.00%`) | `60/80` (`75.00%`) | `59/80` (`73.75%`) | `1,017/1,120` (`90.80%`) |
| `Dq` (`Q` raw hist) | `81/320` (`25.31%`) | `16/80` (`20.00%`) | `5/80` (`6.25%`) | `24/80` (`30.00%`) | `36/80` (`45.00%`) | `583/1,120` (`52.05%`) |
| `Eq` (`Q` placebo) | `27/320` (`8.44%`) | `11/80` (`13.75%`) | `1/80` (`1.25%`) | `0/80` (`0.00%`) | `15/80` (`18.75%`) | `304/1,120` (`27.14%`) |
| `Dg` (`G` raw hist) | `279/320` (`87.19%`) | `80/80` (`100.00%`) | `39/80` (`48.75%`) | `80/80` (`100.00%`) | `80/80` (`100.00%`) | `1,078/1,120` (`96.25%`) |
| `Eg` (`G` placebo) | `31/320` (`9.69%`) | `1/80` (`1.25%`) | `6/80` (`7.50%`) | `0/80` (`0.00%`) | `24/80` (`30.00%`) | `325/1,120` (`29.02%`) |
| `Y` (`B` on `G`) | `264/320` (`82.50%`) | `69/80` (`86.25%`) | `66/80` (`82.50%`) | `60/80` (`75.00%`) | `69/80` (`86.25%`) | `977/1,120` (`87.23%`; raw `999`) |
| `Y_noex` (`B` no-ex on `G`) | `262/320` (`81.88%`) | `69/80` (`86.25%`) | `66/80` (`82.50%`) | `58/80` (`72.50%`) | `69/80` (`86.25%`) | `968/1,120` (`86.43%`; raw `990`) |
| `G_on_G` (`G`→`G`) | `259/320` (`80.94%`) | `72/80` (`90.00%`) | `53/80` (`66.25%`) | `66/80` (`82.50%`) | `68/80` (`85.00%`) | `986/1,120` (`88.04%`) |
| `X_G_ON_Q` (`G`→`Q`) | `194/320` (`60.62%`) | `45/80` (`56.25%`) | `41/80` (`51.25%`) | `53/80` (`66.25%`) | `55/80` (`68.75%`) | `918/1,120` (`81.96%`) |

*(Role accuracy: `A_roles = 0.40625`, `B_roles = 0.865625`, `C_roles = 1.0000`.)*

### 3.3 Preregistered Diagnostic & Secondary Analyses

- **Deterministic Ceiling (`diagnostic_ceiling`, outside primary α):** `C - A = +0.490625` (`95% LCB = +0.358434`, `raw_p = 6.949e-07`, `n_ties = 0`); `B_roles - C_roles = -0.134375` (`95% LCB = -0.227799`, `n_ties = 25`, reference `-0.05`); `B - C = -0.103125` (`95% LCB = -0.194508`, `n_ties = 28`, reference `-0.075`). Agreement rates between `B` and `C`: `content = 63/80 (78.75%)`, `prompt_digest = 78.75%`, `effective_payload_digest = 78.75%` — with **`882/882` exact action agreement** whenever the effective payload matched.
- **Mirror-Collapsed Sensitivity (`mirror_collapsed_g2_7_pairs`):** Fully consistent with primary scoring — `B - A = +0.3786` (`p = 1.843e-05`), `B - Dq = +0.3714` (`p = 1.570e-05`), `B - Eq = +0.5214` (`p = 2.928e-07`), `Y - Eg = +0.7250` (`p = 2.884e-09`), `Y - Dg = -0.0179` (`95% LCB = -0.1286`, `p = 1.0`).
- **Fragility Twins (`fragility_twins`):** `B = 58/1,120 (5.18%)` flips; `Y = 38/1,120 (3.39%)` flips.
- **Token & Latency Break-Even (`80` books, `7` failed):**
  - `B vs Dq`: token break-even median **`3.0` decisions** (range `3–5`); latency break-even median **`1,101.5` decisions** (mean `1,155.1`, range `359–2,964`; net `-133,834.2 ms/book` at `14` decisions).
  - `Y vs Dg`: token break-even median **`3.0` decisions** (range `3–4`); latency break-even median **`388` decisions** across `79` books (mean `401.2`, range `201–786`; net `-131,087.2 ms/book` at `14` decisions).

---

## 4. Post-Hoc Forensic Analysis & Transition to `GI-v0.6` (Non-Confirmatory)

> **Strict Separation Notice:** Everything in this section is **post-hoc forensic analysis** on the sealed receipts. It does **not** alter the official `FAIL` verdict above and carries zero confirmatory credit.

### 4.1 Root Cause of the 7 Empty `B` Books & Completeness Stratification

- **100% Token-Cap Truncation:** All `7/7` empty `B` books hit the `max_tokens = 4096` proposer budget (`5` `bad_json` truncations + `2` `unclosed_thinking_tag`), whereas `0/73` worlds finishing with `finish_reason == "stop"` produced an empty book (`63` complete `4/4` role books and `10` partial `2–3/4` role books).
- **Stratification by Effective `B` Book Completeness (`239` complete / `46` partial / `35` empty canonical pairs):** On the `239` pairs backed by a complete `4/4` book, `Gemma4` achieved **`882/882 (100.0%)` decisions**, **`239/239 (100.0%)` canonical G2 pairs**, and **zero fragility flips** under **both `Y` and `Y_noex` (no examples)** — compared to `206/239` for `Dg`, and overall `Y` outperformed `Dg` by **`+27` pairs (`66/80` vs `39/80`)** on `causal_inversion`.
- **Exploratory Completeness-Routing Hypothesis (for future preregistration):** Replaying the sealed receipts under a deterministic routing policy (*use the frozen book when all `4/4` roles are present; fall back to raw history on any incomplete or empty book*) yields **`312/320 (97.50%)` G2** and **`1,112/1,120` decisions even without examples**, with **`+11,397.29` indexed net tokens/book** (vs `279/320` for `Dg` and `264/320` for `Y`).

### 4.2 Direct Evidence Requiring Permanent Closeout of the `GI-v0.5` Arena

Forensic audits of the `GI-v0.5` task generator exposed three structural weaknesses that prevent `GI-v0.5` from serving as a credible confirmatory arena for future models:

1. **Format & Order Shortcut (`1,120/1,120`):** A zero-semantic shortcut using only text-shape cues and `PUBLIC_SOURCE_HISTORY` ordering solved **`1,120/1,120` decisions (`320/320` G2)** across all 40 holdout seeds without reading any word or number.
2. **Narrow Surface Template Diversity:** Only **`17` unique G2 report texts** appeared across all `640` G2 reports.
3. **Exclusion-Field Shortcut (`1,120/1,120`):** In deterministic book `C`, reading only `failed_on_pattern` after stripping both recommendations and examples still solved **`1,120/1,120` decisions** by elimination.

### 4.3 Mandatory Pre-Live Qualification Requirements for `GI-v0.6`

No live GPU campaign may launch in `GI-v0.6` until all three prerequisites are enforced in code and CI:

1. **Automated Adversarial Generator Qualification Gate:** Prove programmatically that both format/order shortcuts and `failed_on_pattern` elimination shortcuts fail at chance before freezing any `GI-v0.6` holdout.
2. **Disjoint Train/Test Surface Templates & Causal Families:** Separate report templates and causal families between induction and transfer evaluation to test open-ended generalization rather than closed-template lookup.
3. **Preregistered Completeness-Routing & Fallback Protocol:** Evaluate completeness-gated routing and upgraded proposer/fallback policies prospectively inside the newly qualified `GI-v0.6` arena.
