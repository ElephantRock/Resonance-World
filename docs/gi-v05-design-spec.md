# GI-v0.5 Design Specification — LLM-Proposed M5 Induction, Real Setup Cost (`C > 0`) & Bounded Reasoning (`RB > 0`)

**Status** — [Exploratory pilots closed](gi-v05-pilot-closeout.md). [Confirmatory Track A](#8-confirmatory-track-a) is an offline draft. The pilot procedures below remain the historical reference.
**Governance Alignment:** `docs/mechanism-governance-v0.1.md` (post-`GI-v0.4` `model_generalized` closeout; no live `GI-v0.5` confirmatory claims until exploratory pilots complete and a dedicated `GI-v0.5` preregistration is frozen on disjoint holdout seeds).

---

## 1. Motivation Beyond GI-v0.4

In `GI-v0.4`, `extract_m5_from_public_ledger` compiles `M5` abstract principles via a deterministic compiler (`m5_setup_calls = 0`, `C_tokens = 0`). That design cleanly isolated whether **the `M5` representation itself** beats `RAW_HISTORY_LLM` on `G2` cross-schema transfer, while leaving two open scientific questions documented in `docs/gi-v04-4-to-v04-5-and-v04-3-closeout.md §6`:

1. **Open-ended LLM induction (`C > 0`):** Can an LLM acting as a **Gen-1 Proposer** induce valid, falsifiable `M5` principles strictly from authorized `Gen-1` public outcomes, verified by an **independent Gen-2 Validator** (`validator_id != proposer_id`), and how many downstream decisions `N* = ceil(C / S)` are required to amortize the non-zero induction cost `C > 0`?
2. **Bounded reasoning budget (`RB > 0`) on `G2`:** For models whose `G2` accuracy plateaus under `RB = 0` (e.g., `qwen3-14b` at `50%` in `GI-v0.4.5` pilots), does a bounded thinking channel (`RB ∈ {32, 64, 128}` with strict `<think>` stripping prior to `parse_v04_action`) raise `G2` accuracy enough to improve `successes_per_1k_output_tokens`, or does `RB = 0` remain Pareto-optimal?

---

## 2. Core GI-v0.5 Architecture (`gi_v05_llm_m5.py`)

### 2.1 Strict Proposer / Validator Separation (`Gen-1 -> Gen-2`)

```text
Authorized Gen-1 Public Ledger (only generation == 1)
   ↓  [Pre-Call Privacy Audit — fail-closed]
LLM M5 Proposer (proposer_id; emits structured JSON candidates; C_tokens > 0, C_latency > 0)
   ↓  [Strict JSON + action-menu schema parser; malformed proposals isolated]
AbstractPrincipleBook (all candidates start strictly in status = "proposed")
   ↓  [Independent Gen-2 Validator; validator_id != proposer_id]
Authorized Gen-2 Public Ledger (only generation == 2, disjoint service_alias)
   ↓  [min_independent_support >= 2 distinct services; any Gen-2 failure -> "abstained"]
Active M5 Principles (status = "active") + Real Induction Cost Report (C > 0)
```

- **Zero Private Leakage:** Both the `Gen-1` proposer prompt and the `Gen-2` validator consume strictly `PublicEvidenceRecord` (`report_text`, `chosen_action`, binary `succeeded`). Hidden causal family, `hidden_root`, and `optimal_action` are never exposed.
- **Anti-Self-Ratification Invariant:** `validator_id != proposer_id` is enforced fail-closed before any LLM proposal call is issued.
- **No Single-Shot Crystallization:** A candidate proposed from `Gen-1` can never reach `active` without independent positive corroboration on a distinct `Gen-2` service (`len(support_services) >= 2`).
- **Operational Error Isolation:** Malformed JSON, unclosed `<think>` truncations, or out-of-menu actions emitted by the proposer are counted in `setup_malformed_proposals` and discarded without crashing or corrupting valid principles.

### 2.2 Honest Economic Break-Even (`C > 0`)

Unlike `GI-v0.4` (`C_tokens = 0`), `GI-v0.5` records actual induction tokens (`C_tokens = setup_input_tokens + setup_output_tokens`) and induction latency (`C_latency_ms`) and computes:

$$N^*_{\text{tokens}} = \left\lceil \frac{C_{\text{tokens}}}{S_{\text{tokens}}} \right\rceil, \qquad S_{\text{tokens}} = \text{tokens/decision}(\text{RAW\_HISTORY}) - \text{tokens/decision}(\text{A9\_LLM\_M5})$$

Break-even is reported as `positive_savings` **only** when $S > 0$ AND `accuracy(A9_LLM_M5) >= accuracy(RAW_HISTORY)`.

### 2.3 Bounded Reasoning Budget Harness (`RB > 0`)

`BoundedReasoningTransferBackend` parameterizes an explicit `reasoning_budget_tokens` (`0`, `32`, `64`, `128`, `256`):
- At `RB = 0`: disables thinking (`reasoning_effort="none"`, `enable_thinking=False`, `max_tokens=64`).
- At `RB > 0`: enables bounded thinking (`max_tokens = RB + 32`), strips closed `<think>...</think>` blocks prior to `parse_v04_action`, and flags unclosed `<think>` truncations as malformed (counted in the denominator, never credited as a model win).
- Reports `decision_rate`, `pair_both_correct_rate`, `g2_pair_rate`, `malformed_count`, `output_tokens`, and `successes_per_1k_output_tokens`.

---

## 3. Mandatory Offline Zero-GPU Gates (Verified in `tests/test_gi_v05_llm_m5.py`)

1. **Two-World Zero-Leakage Gate:** Paired worlds differing only in private evaluator metadata (`hidden_root`, `causal_family`) produce byte-identical proposer prompts, parsed proposals, active M5 principles, and induction digests; a deliberate negative-control leak MUST fail the gate.
2. **Anti-Self-Ratification Gate:** Passing `validator_id == proposer_id` raises `ValueError` before issuing any proposer call.
3. **Malformed / Hallucinated Proposal Gate:** Corrupted JSON or out-of-catalog actions increment `setup_malformed_proposals` without corrupting active principles.
4. **Honest `C > 0` Break-Even Gate:** `A9_LLM_INDUCED_M5` reports `setup_calls >= 1`, `setup_total_tokens > 0`, and positive integer `break_even_decisions > 0` against `RAW_HISTORY_LLM`.
5. **Bounded `RB > 0` Channel Gate:** Valid `<think>...</think>\naction` parses cleanly while unclosed `<think>...` truncations are strictly flagged `malformed=True`.

---

## 4. Post-GI-v0.4 Scientific Extensions (`gi_v05_arena.py` & `RW-IDEA-001` / `RW-IDEA-002`)

Addressing all methodological limitations uncovered during the `GI-v0.4` confirmatory post-closeout analysis (while keeping `gi_v04_*` frozen):

1. **`RW-IDEA-001` — Proposer Calibration & Precedent Gate (`gi_v05_llm_m5.py`):**
   - Requires structured pre-validation fields (`hypothesis`, `expected_effect`, `abort_if`, `predicted_pass_prob` ∈ `[0, 1]`, and `precedent_digest`) tied to `[REJECTED_PRECEDENTS]`.
   - Blocks repeat proposals of previously abstained `(failure_pattern, verified_action)` pairs and scores proposer probabilities via exact **Brier score** & **Brier Skill Score** vs historical baseline rate.
2. **`RW-IDEA-002` — Balanced Cross-Domain Structural Placebo & Dual-Reported Fragility (`gi_v05_arena.py`):**
   - Adds `PLACEBO_CROSS_DOMAIN_M5` (4 unrelated-domain M5 cards verified by `audit_placebo_balance` for equal count, balanced action coverage, matched length, and zero pattern overlap) so `A9_LLM_INDUCED_M5` must beat both `RAW_HISTORY_LLM` AND structured placebo cards.
   - Evaluates a semantics-preserving surface-perturbation twin for every transfer case, logging `fragility_rate` and reporting BOTH `all_cases` and `stable_cases_only` (zero silent cherry-picking).
3. **Neutral Action Space & Full 3-Family `G2` Coverage (`gi_v05_arena.py`):**
   - Supports `action_mode="neutral"` via a deterministic seed-shuffled bijection (`act_alpha`..`act_delta`) removing lexical bias from action names (directly targeting the `Qwen3` action-group swap collapse observed in `GI-v0.4`).
   - Adds `pair_cache_g2` so `G2` distributed telemetry covers all 3 operational families (`cache_stampede`, `downstream_circuit_cascade`, `concurrency_saturation`).
4. **Hardened Bursty-Noise & Order-Independent Sustained Adaptation (`gi_v05_arena.py`):**
   - Tests `single_blip_noise`, `spaced_two_blip_noise`, and **`bursty_two_blip_noise`** (genuinely capable of tripping `falsification_threshold = 2`, resolving the `GI-v0.4` single-flip ceiling).
   - Samples the shifted action uniformly independent of `allowed_actions` list order (`resolve_v05_shifted_action`) and tracks `ever_recovered`, `sustained_two_consecutive_recovered`, `final_exposure_correct`, and `relapsed`.
5. **Full `raw_text` & `parse_v05_action-v1` Receipt Custody (`scripts/run_gi_v05_pilot.py`):**
   - Every transfer and adaptation JSONL receipt stores verbatim `raw_text` + `parser_version="parse_v05_action-v1"` and seals `CUSTODY_SHA256SUMS.json`.

---

## 5. Proposer Hardening & Pilot Safety Guards (`gi_v05_llm_m5.py`, `gi_v05_arena.py`)

1. **World-Level `INDUCTION_FAILED` Gate (`max_induction_failure_rate = 0.20`):**
   - Every world's proposer setup receipt records `induction_status` (`"OK"` vs `"INDUCTION_FAILED"` when `active_count == 0`), `setup_malformed_reasons`, and transparent `filled_by_harness` metadata for deterministically derived empty `applies_if`/`falsifier`/`abort_if` fields.
   - If `induction_failure_rate > max_induction_failure_rate`, `run_gi_v05_pilot_suite` aborts before transfer/adaptation (`status="INDUCTION_FAILED_ABORTED"`, `induction_gate_aborted=True`) and seals custody receipts cleanly.
   - When `0 < induction_failure_rate <= max_induction_failure_rate`, failed worlds are excluded from clean `contrasts_g2` AND from `clean_tokens_per_decision` used in break-even marginal savings `S`, while keeping full actual `setup_cost_C` (`setup_cost_includes_excluded_worlds=True`).
2. **Degenerate-Arm Break-Even Guard (`max_breakeven_malformed_rate = 0.10`):**
   - Each arm reports explicit `malformed_rate` and `clean_tokens_per_decision`.
   - `breakeven_tokens_c_over_s_vs_raw_history` rejects `"positive_savings"` (setting `break_even_decisions=None` and recording `invalidation_reasons`) if either `A9` or `RAW_HISTORY` exceeds `max_breakeven_malformed_rate`, if `A9` `g2_pair_rate <= 0.0`, or if `A9` fails `beats_placebo_g2` (`status="invalid_degenerate_arm"`), or if `A9` `g2_pair_rate < RAW_HISTORY` `g2_pair_rate` (`status="lower_quality_than_baseline"`).
3. **`reasoning_content` Custody & `truncated_thinking_count` at `RB > 0`:**
   - `BoundedReasoningTransferBackend` reconstructs OpenAI-compatible `message.reasoning_content` / `message.reasoning` into `<think>...</think>\n{content}` when `content` is non-empty, or unclosed `<think>{reasoning}` when truncated mid-thought (`content == ""`), ensuring `parse_v05_action` rejects truncations as `malformed=True` while preserving full thinking traces in `transfer-receipts.jsonl`.
   - Each RB summary reports `truncated_thinking_count` (count of receipts containing an unclosed `<think>` tag), and `RB > 0` requests append a concise, arm-symmetric thinking-budget instruction while leaving `RB = 0` payloads byte-identical.
4. **Traceable `placebo_balance_audits`:**
   - Each entry in `placebo_balance_audits` carries `world_id`, `seed`, `law_polarity`, and `mismatch_category` (`"none"`, `"partial_induction_card_count"`, or `"placebo_construction_error"`), keeping `placebo_balance_all_passed` strict while clearly distinguishing incomplete live induction from placebo construction bugs.

---

## 6. Adversarial Blinding, Anti-Brute-Force & Arms A/B/C/D/E Readiness

Closing the structural loopholes uncovered during adversarial stress testing while enabling clean 5-arm (`A/B/C/D/E`) and cross-book swap (`Gemma ↔ Qwen3`) evaluations without touching `gi_v04_*`:

1. **Order & Opaque-Reference Blinding (`blind_order_and_refs=True` by default in pilot runs):**
   - `build_g1_proposer_prompt` deterministically shuffles both `g1_records` (`gi-v05-g1-order:{seed}:{scope_tag}`) and `CANONICAL_PUBLIC_PATTERNS` (`gi-v05-pat-order:{seed}:{scope_tag}`) under independent PRNGs and replaces integer `seq` indices with opaque `ev-<8hex>` references (`SHA-256(gi-v05-evref:{seed}:{scope_tag}:{seq})[:8]`).
   - `parse_llm_m5_proposals(..., opaque_ref_mode=True)` requires opaque `"evidence_ref"` strings and rejects raw integer `seq` (`bad_evidence_ref`).
   - `proposer-setup-receipts.jsonl` seals `blind_order_and_refs`, `displayed_pattern_order`, and `opaque_ref_to_seq`.
2. **Anti-`BruteForce16`, `g1_pattern_mismatch` & Unclosed `<think>` Guards:**
   - `parse_llm_m5_proposals` immediately rejects any output containing an unclosed `<think>` tag (`unclosed_thinking_tag`), enforces `max_proposals = len(CANONICAL_PUBLIC_PATTERNS)` (`4`, rejecting excess entries with `too_many_proposals`), and rejects conflicting actions for the same `failure_pattern` before Gen-2 validation (`duplicate_pattern_proposal`), while preserving G1-grounding fallback when multiple refs exist for the same `(failure_pattern, verified_action)`.
   - `induce_and_validate_m5_with_llm` verifies that `failure_pattern` appears in `_extract_direction_signature(src_rec.report_text)` (`g1_pattern_mismatch`) and reports `required_roles_total` and `role_activation_rate`.
3. **Placebo ID Blinding & End-to-End Payload Custody (`A/B` Proposer & Executor):**
   - `build_placebo_cross_domain_m5_cards` uses `"principle_id": f"p-v05-{idx:04d}"` (never exposing `"placebo"` in any prompt text) while keeping `"is_placebo_cross_domain": True` internal-only.
   - `OpenAICompatM5ProposerBackend` defaults to `max_tokens=4096`, sends explicit `chat_template_kwargs: {"enable_thinking": not self.disable_thinking}` in both modes (CLI `--proposer-enable-thinking`, `--proposer-max-tokens`), and records `finish_reason`, `reasoning_text`, `effective_payload_digest`, `disable_thinking`, and `max_tokens` in proposer setup receipts.
   - Every `transfer-receipts.jsonl` and `fragility-twin-receipts.jsonl` row records `effective_payload_digest` alongside `prompt_digest` so `RB > 0` payload transformations are cryptographically auditable.
4. **Deterministic Ceiling Arm `C` & Fail-Closed Frozen M5 Books (`Gemma ↔ Qwen3` Swap):**
   - `DeterministicCeilingM5ProposerBackend` (`--proposer-mode deterministic-ceiling`) provides a zero-token public-Gen-1-only ceiling proposer (`setup_tokens = 0`) that defaults to `normalize_excluded_if=True` (emitting `excluded_if=[]` to match live `A/B` cards, with `normalize_excluded_if=False` available for diagnostic `_OPPOSITE_CUES` injection), sorts proposals deterministically by displayed pattern order, and stamps `m5_book_source="deterministic_ceiling"` in both the summary and `frozen-m5-books.json`.
   - Every non-aborted pilot exports `frozen-m5-books.json` (sealed into `CUSTODY_SHA256SUMS.json`) keyed by `"{seed}:{law_polarity}"` with `world_id`, `seed`, `law_polarity`, `action_mode`, `source_ledger_sha256`, `canonical_to_public`, `card_template_version` (`"gi-v05-card-template-v1"`), `proposer_model_id`, `setup_total_tokens`, and `cards`.
   - Loading `--proposer-mode load-frozen-books --load-m5-books-from <path>` validates all 7 bindings fail-closed (`ValueError`) before any executor call, records `m5_book_source="loaded_frozen_books"`, `loaded_books_sha256`, and `setup_cost_inherited_from_book`, and charges the inherited setup cost in economic break-even.

---

## 7. Confirmatory-Prep Hardening (`canonicalize_v05_cards_for_display`, Anchored Book Lock, `raw_brier`, Latency Break-Even & Determinism Audit)

Closing the five methodological audit items surfaced during the exploratory closeout (`docs/gi-v05-pilot-closeout.md`) prior to freezing any `GI-v0.5` confirmatory preregistration:

1. **Canonical Card Display Ordering & Display IDs (`canonicalize_v05_cards_for_display`):**
   - Deterministically orders active M5 cards by the world's `displayed_pattern_order` (fallback `CANONICAL_PUBLIC_PATTERNS`, secondary tie-break `(failure_pattern, recommended_action)`), preserves the historical acceptance ID in `original_principle_id`, and assigns canonical display IDs `p-v05-0000..` by final display position.
   - Applied both in `_book_to_v05_cards` and when loading `frozen-m5-books.json`, guaranteeing `84/84` `prompt_digest` parity across any two content-identical books (such as Arm `B` and Arm `C`) regardless of proposer output permutation.
2. **Cryptographic Anchor Lock on Frozen M5 Books (`--expected-books-sha256` + Sibling `CUSTODY_SHA256SUMS.json`):**
   - `run_gi_v05_pilot_suite(..., expected_books_sha256=...)` (CLI `--expected-books-sha256`) rejects any mismatch against `loaded_books_sha256` with `ValueError` before issuing executor calls.
   - Whenever a sibling `CUSTODY_SHA256SUMS.json` exists next to `frozen-m5-books.json`, its recorded SHA-256 entry is verified fail-closed (`ValueError` on tampering to card actions or `setup_total_tokens`), recording `books_sha256_verified_against_anchor: bool` and inheriting `setup_latency_ms` alongside `setup_total_tokens`.
3. **Unconditional Proposer Calibration (`raw_to_activation_calibration`), Latency Break-Even & 4-Axis `G2` Summary:**
   - `induce_and_validate_m5_with_llm` retains `calibration_summary` (Gen-2 conditional) for backward compatibility and adds `raw_to_activation_calibration` over **all** readable raw proposals carrying `predicted_pass_prob` (scoring pre-Gen-2 rejections as `0.0` and only `active` principles as `1.0`), aggregated in `setup_cost_summary` (`mean_proposer_raw_brier_score`, `mean_proposer_raw_confidence`, `mean_proposer_activation_rate`).
   - Each RB transfer summary adds per-arm `latency_ms_per_decision`, `clean_latency_ms_per_decision`, `breakeven_latency_ms_c_over_s_vs_raw_history` (with identical degenerate-arm guards), and explicit 4-axis `g2_by_axis` (`pair_cache_g2`, `pair_inv_g2`, `pair_law_g2`, `pair_para_g2`).
4. **Fail-Closed Transfer Determinism Auditor (`verify_transfer_determinism`):**
   - Exported from `gi_v05_arena.py`, verifies decision-level action agreement on `(world_id, case_id)` using canonical receipt keys (`arm_id`, `reasoning_budget_tokens`, `action`, `model_credited_succeeded`, `effective_payload_digest`, `prompt_digest`), raises `ValueError` on zero-denominator or mismatched case sets, and isolates `same_payload_action_diffs`.

---

## 8. Confirmatory Track A (Option A, Frozen `N = 40`)

> **Campaign Status (Closed — `FAIL`, no registry promotion):** The preregistered `N = 40` live confirmatory campaign on `main @ 190b02f` (`20270801..20270840` + `s8_seed = 20270799`) completed and sealed on 2027-01-01 with official verdict **`FAIL`** (`overall_passed = false`). See the [official confirmatory closeout](gi-v05-confirmatory-202708-closeout.md) for custody anchors, gate verdicts, and the post-hoc forensic analysis closing the `GI-v0.5` arena. The frozen preregistration rules below remain unchanged for historical auditability.

**Frozen preregistration (`status = "frozen_preregistered"`).** The [machine-readable plan](../configs/gi-v05-confirmatory-plan.json) covers the four known patterns and the two tested model families under **Option A** (`planned_seed_count = 40`, pinned holdout `20270801..20270840` balanced `4 × 10` across the four law indices, plus disjoint `s8_seed = 20270799`). Zero confirmatory LLM calls were executed on these seeds prior to freeze. The [pilot closeout](gi-v05-pilot-closeout.md) remains exploratory. The following rules govern prospective scoring, leaving historical pilot summaries unchanged.

### Comparisons and scoring

Use paired seeds, both polarities, neutral actions, blinded references, canonical display IDs and fast executors (`RB = 0`). Keep the Qwen3 proposer prompt and 4,096-token cap identical across A and B. Toggle proposer thinking only. C uses the public deterministic book (`normalize_excluded_if = True`). Load the exact frozen B book on Gemma (Y), including a second condition without examples (`Y_noex`), verifying `--expected-books-sha256` and `CUSTODY_SHA256SUMS.json` fail-closed. Share the raw history (D) and placebo (E) observations **once per executor** (`Dq`, `Eq` on Q; `Dg`, `Eg` on G). Audit placebo construction and report incomplete induction separately. E measures removal of relevant information.

| Primary gate (Holm family, FWER ≤ 0.05) | Per-seed comparisons | Additional observed criteria |
| --- | --- | --- |
| `induce` | `B_roles - A_roles > 0`, `B - A > 0` | At least `+25` pp roles and `+15` pp G2 respectively; lower unconditional `raw_brier` for B than A (missing calibration on any world in A or B blocks the gate). |
| `value` | `B - Dq > 0`, `B - Eq > 0` | At least `+20` pp over `Dq` and `+25` pp over `Eq` respectively, plus positive per-book net token savings at 14 decisions and no observed G2 decline vs `Dq`. |
| `portable` | `Y - Eg > 0`, `Y - Dg > -0.05` | At least `+50` pp over `Eg`, at least `85%` observed G2 on `Y_noex`, plus positive per-book net token savings at 14 decisions and no observed G2 decline vs `Dg`. |

**Mandatory diagnostic ceiling (`diagnostic_ceiling`, outside primary α):** Report `B_roles - C_roles` (reference margin `-0.05`), `B - C` (reference margin `-0.075`), and `C - A` with marginal `95% LCB` from `bounded_test`, alongside content agreement, `prompt_digest` agreement, and `effective_payload_digest` agreement. Moving ceiling non-inferiority out of the primary Holm family prevents the conservative zero-variance tie floor (`0.955^N <= 0.05`) from inflating the core study to `N = 208` while keeping ceiling parity transparently audited in every confirmatory report.

Report fragility twins for `B` and `Y`, the two Gemma-proposer cells (`G` on `G` and `X: G→Q`) completing the `2×2` matrix, latency break-even, and mirror-collapsed G2 (`7` unique pairs/seed) as secondary analyses. Defer H4 adaptation to a separate study after replacement-principle promotion is available.

Each seed has eight role slots and eight G2 pairs. Average the two polarities within each axis, then average all four axes equally (`25%` per axis). Require both sides correct. Report a sensitivity analysis averaging the two mirrored law-pair scores into one of seven equal-weight observations per seed. Keep ties, malformed responses and empty books. Give zero credit to malformed outputs and to decisions depending on a failed effective book (`active_count == 0`). On side B of `local_law_shift` use the opposite polarity's book (`eff_pol`), including for failed-book zeroing and cost attribution. `Dq/Dg/Eq/Eg` retain their own full denominators. Run `A` through the full horizon without the pilot's early induction cutoff. Score valid raw probabilities against activation including rejected candidates, average equally across worlds, and disclose raw coverage. An absent world calibration score blocks the Brier comparison.

### One test for discrete, paired seed differences

For each contrast use one bounded difference `d` per independent seed. With fixed stake `b = 0.9` and null boundary `m`, use

```text
T = product_s(1 + b*d_s) / (1 + b*m)^N
p = min(1, 1/T)
lower(alpha) = max(-1, (exp((sum_s log(1+b*d_s) + log(alpha))/N) - 1)/b)
```

All factors are positive. For independent seeds whose average expected difference is at most `m`, independence and the arithmetic–geometric mean inequality give `E[T] ≤ 1`. Markov's inequality then bounds the false rejection rate, even at zero sample variance. The stake leaves a positive factor after a whole-seed loss. This conservative fixed-horizon test follows the [bounded-mean betting approach](https://arxiv.org/abs/2010.09686). Dependence between books inside a seed is allowed. Independence across seeds must be justified before freeze.

Take the largest component p-value within each primary gate (`induce`, `value`, `portable`). Apply [Holm step-down](https://stat.ethz.ch/R-manual/R-devel/library/stats/html/p.adjust.html) to those **three** values at family level `0.05`. Report individual `95%` lower bounds, raw and adjusted p-values, seed differences, ties and effective sample counts. All three primary gates and all operational guards must pass.

### Fixed cost horizon

Each effective book serves `14` primary decisions across G1 and G2. For each book charge actual setup `C_i` including reasoning and compute `S_i` as the mean token difference between matching `D` and the book arm. Record `ceil(C_i / S_i)` only for positive savings. Retain every book in mean net savings `mean_i(14 × S_i − C_i)`, including setup for failed books. Require this mean to be positive with no observed G2 decline against `D` for `B` and `Y` separately. Show latency separately and split token counts by tokenizer (`Qwen3` vs `Gemma4`) for `Y`. Count inherited setup once per standalone deployment and once overall in actual campaign spending.

### Offline sizing and known-answer checks

Run from the repository root with Python 3.12:

```sh
python -B scripts/plan_gi_v05_confirmatory.py
python -B -m pytest -q tests/test_gi_v05_plan.py
```

The script draws an entire paired seed profile at once, preserving shared books and controls across all three primary gates. No arena seeds or model calls are used. Four scenarios are simulated with `4,000` replicates across 14 balanced grid sizes (`16..128`): `proxy_only`, `design` (`10%` partial 2-role loss), `partial_20` (`20%` partial 2-role loss), and `cluster_stress` (`17%` partial loss + `2%` one-empty-book seeds).

| Independent seeds | `design` passes | `design` Hoeffding LB | `partial_20` passes | `cluster_stress` passes |
| ---: | ---: | ---: | ---: | ---: |
| 24 | 2120/4000 (53.00%) | 50.35% | 724/4000 (18.10%) | 618/4000 (15.45%) |
| **28 (`candidate_n`)** | **3332/4000 (83.30%)** | **80.65%** | 1767/4000 (44.18%) | 1499/4000 (37.48%) |
| 32 | 3856/4000 (96.40%) | 93.75% | 2818/4000 (70.45%) | 2316/4000 (57.90%) |
| 36 | 3978/4000 (99.45%) | 96.80% | 3480/4000 (87.00%) | 2946/4000 (73.65%) |
| **40 (`planned_seed_count`)** | **3996/4000 (99.90%)** | **97.25%** | **3780/4000 (94.50%)** | **3372/4000 (84.30%)** |

Under Option A, `candidate_n = 28` first clears the `80%` Hoeffding lower bound under `design`, and **`planned_seed_count = 40`** (balanced `4 × 10` across the four law indices) secures `99.90%` under `design`, `94.50%` under `partial_20`, and `84.30%` under `cluster_stress`.

### Selective 3-phase model-batched runner & live freeze

The selective confirmatory runner (`src/resonance_world/experimental_runtime/gi_v05_confirmatory.py` and `scripts/run_gi_v05_confirmatory.py`) shares `Dq/Eq` and `Dg/Eg` once per executor and schedules execution in **3 model-batched phases** (`phase1_q` on `Q` including `B` fragility and `S8_Q`; `phase2_g` on `G` including `Y` fragility, `S8_G`, and optional `G_fast`/`G_on_G`; and optional `phase3_x` on `Q` for `X_G_ON_Q`), reducing single-GPU model reloads from `6,720` swaps to **`1` swap** (or **`2` swaps** with `include_secondary_2x2=True`). It persists atomic per-(phase, seed) checkpoints under `_checkpoints/` with campaign-config fingerprinting, strict zero-peeking (no p-values or gate verdicts computed until all phases and `N` seeds complete), staged custody sealing before checkpoint removal, dual `.tar.gz` custody archives, and fail-closed `--mode live` validation (`status = "frozen_preregistered"`, exact `40` balanced seeds, and disjoint `s8_seed`). Restore custody archives and independently rescore (`--evaluate-only` with `acceptor_id != proposer_id`) before any registry decision.
