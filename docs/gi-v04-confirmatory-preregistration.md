# GI-v0.4 Confirmatory Preregistration Contract

- **Plan ID:** `gi-v04-confirmatory-campaign-202706`
- **Revision:** `v1.1-pre-execution-option-a-audit-remediation` (zero confirmatory calls executed on `20270601..20270612` prior to freeze)
- **Status:** `frozen_preregistered` (locked before any execution on seeds `20270601..20270612`)
- **Frozen Timestamp (UTC):** `2026-12-28T14:32:00Z`
- **Governance Contract:** `docs/mechanism-governance-v0.1.md`
- **Machine-Readable Plan:** `configs/gi-v04-confirmatory-plan.json`
- **Frozen Plan SHA-256:** `b83c60f8d0b8045036cf9a99048fab6ec87fc98aae3c4f5d579916f78dc911fb`
- **Base `main` Commit (PR #320 merged):** `458fcfa6eb930a0848a22c68d65205298ce887ba`
- **Frozen Execution Code Commit (`gi_v04_confirmatory` + Track B fixes/custody + CLI):** `154a6e29a016a58e731e5295b680cccf3e2f0771`
- **Campaign Runner:** `scripts/run_gi_v04_confirmatory.py`
- **Pinned Python Runtime:** `3.12.10`

## 1. Scope, Authority Separation (§7), and Generalization Boundary

This preregistration governs the first confirmatory campaign for GI-v0.4 abstract operational principles (`M5`) across two independent open-weight model families (`gemma-4-12b-it` and `qwen3-14b`) on fresh, previously untouched holdout seeds (`20270601..20270612`).

- **Authority separation (`§7`):** `proposer_id = gi_v04_confirmatory_executor`, `acceptor_id = independent_erl_judge` (`proposer_id != acceptor_id`). The execution pipeline produces candidate evidence and custody bundles only; registry promotion (`proposed -> discovery_supported`, and `model_generalized` if both model families pass) requires independent review and an append-only promotion event.
- **Generalization scope:** Unseen seeds `20270601..20270612` span all four law variants (`3` seeds/variant in Track A; `2` seeds/variant in Track B) and both `normal` and `inverted` causal polarities within the GI-v0.4 generator, with mandatory separation of `G1` (same-schema new instances) and `G2` (new-schema same abstract operator). Claims remain bounded to `G1`/`G2` and `G4` (two model families) inside the GI-v0.4 generator; they do not claim `G5` naturalistic missions or `G6` embedded ecology.
- **External custody anchors:** Every Track A and Track B confirmatory bundle must pass `verify_gi_v04_manifest`, every bundle (including `§8`) must pass `verify_custody_checksum_manifest`, be dual-archived in `artifacts/archives/` plus an independent off-workspace secondary custody archive (configured externally per `docs/gi-v04-custody-and-restore-policy.md §2.4`), pass clean-room `python -B` restoration verification, and have both `bundle_sha256` and `archive_sha256` recorded in the repository governance closeout.

## 2. Pre-Campaign Model Sampling Characterization (§8)

Before any model enters a confirmatory claim, `run_s8_sampling_characterization` (`scripts/run_gi_v04_confirmatory.py --stages s8`) executes `12` canonical GI-v0.4 prompts × `5` replicates = **`60` calls/model** (`120` total) on held-out characterization seed **`20270499`** (strictly disjoint from `20270601..20270612`) under exact confirmatory settings (`temperature=0.0`, `max_tokens=64`, `disable_thinking=True`), reporting all five mandatory §8 metrics:

1. `unique_response_rate`
2. `action_output_entropy`
3. `repeat_response_rate`
4. `valid_contract_rate`
5. `between_replicate_variance`

Primary causal effects are estimated strictly **within each model** (`Delta_model = outcome_treatment - outcome_control`). Provider sampling parameters are never treated as a shared physical stochasticity scale.

## 3. Experimental Tracks & Pre-Registered Arms

### Track A — Frozen Transfer (`gi_v04_transfer.py`)
- **Unseen holdout seeds (`K = 12`):** `20270601..20270612` (`3` seeds per each of the `4` law variants).
- **Polarities:** `normal` and `inverted`, strictly paired within each seed (does not inflate independent unit count `K = 12`).
- **Units per model:** `24` `(seed, polarity)` worlds × `6` contrast pairs/world = **`144` contrast pairs** (**`72 G1 + 72 G2`**, reported separately).
- **Arms (`8` total: `2` deterministic + `6` LLM):** `SYMBOLIC_RULE`, `SYMBOLIC_KEYWORD`, `RAW_LLM`, `A8_ISOLATED_LAWS`, `RAW_HISTORY_LLM`, `A9_MINUS_M5`, `A9_ABSTRACT_PRINCIPLES`, and pre-registered exploratory arm **`A9_NO_EXEMPLARS`** (active M5 principles + `excluded_if` with `observed_examples` stripped at memory and prompt levels, verified by pre-call audit).
- **Custody:** Plan-bound `gi-v04-manifest.json` verified by `verify_gi_v04_manifest`.
- **LLM calls per model:** `24 worlds × 6 LLM arms × 12 decisions = 1,728` calls/model (`3,456` total).

### Track B — Interactive Adaptation & Hybrid Efficiency (`gi_v04_adaptation_efficiency.py`)
- **Unseen holdout seeds (`K = 8`):** `20270601..20270608` (`2` seeds per each of the `4` law variants) × `2` polarities (`normal`, `inverted`) = **`16` `(seed, polarity)` episodes/model**. Using `K = 8` balances all `4` law variants AND ensures exact one-sided seed-level Wilcoxon (`min p = 1 / 2^8 = 0.00390625`) can clear Holm `alpha_1 = 0.0125` for `H3` (impossible at `K = 6`, where `1 / 2^6 = 0.015625 > 0.0125`).
- **Seed overlap disclosure:** Seeds `20270601..20270608` overlap with Track A by design for orthogonal hypotheses (`H3` efficiency, `H4` adaptation) via isolated post-G2 frozen snapshots; zero outcomes cross between tracks.
- **Arms (`7` explicit: `2` deterministic + `5` LLM):** `SYMBOLIC_RULE`, `SYMBOLIC_KEYWORD`, `RAW_LLM`, `A8_ISOLATED_LAWS`, `RAW_HISTORY_LLM`, `A9_MINUS_M5`, `A9_ABSTRACT_PRINCIPLES`.
- **Custody branches (`4`, verified by `verify_gi_v04_manifest`):** `adaptation_stable`, `adaptation_noisy_stable`, `adaptation_single_family_shift`, and `efficiency`.
- **Denominators for `H4`:** `16` `noisy_stable` episodes × `4` active M5 principles/episode = **`64` active M5 principle-opportunities/model** (`0/64` false alarms required, exact one-sided Clopper-Pearson 95% upper bound `<= 4.57%`; alongside `48` tested-family opportunities and `16` noise-flip trials reported transparently) and **`64` intact-family decisions/model** (`collateral <= 5%` = `<= 3/64`).
- **Post-suspension fix (`154a6e2`):** Post-suspension `session_falsified_actions` resets cleanly at suspension so only session-falsified actions are excluded (leaving `3` `untried_actions`, never inheriting stale pre-shift `G1–G2` `falsified_actions`).
- **LLM calls per model:** `16 episodes × 114 calls = 1,824` calls/model (`3,648` total).

## 4. Required Statistical Contract (§2 — All 19 Mandatory Fields)

| §2 Field | Frozen Confirmatory Specification |
|---|---|
| `estimand` | **Primary (Option A):** Within-model cross-schema **`G2` paired-both-correct** transfer accuracy difference `Delta_G2 = P(A9_ABSTRACT_PRINCIPLES G2 both-correct) - P(RAW_HISTORY_LLM G2 both-correct)` across `K = 12` seeds (`72 G2` contrast pairs/model), paired with a mandatory **`G1` non-degradation guardrail** (`Delta_G1 >= -0.02` across `72 G1` contrast pairs). `G1`, `G2`, and combined `G1+G2` (`144` pairs) are all reported separately; decision-level accuracy is descriptive only. |
| `experimental_unit` | Independent world seed (`K = 12` for Track A; `K = 8` for Track B). `normal` and `inverted` are paired polarities within each seed. |
| `outcome_type` | Primary: paired seed-level continuous difference `Delta_G2_seed ∈ [-1, +1]` over `6` G2 pairs/seed. Secondary: paired binary pair-both-correct `{0, 1}` per G2 contrast pair (plus G1 and combined G1+G2 indicators). |
| `paired_or_unpaired_structure` | Strictly paired by identical `(seed, law_polarity, pair_id, post-G2 source_ledger snapshot)` across all arms. |
| `hypothesis_direction` | One-sided superiority (`Delta > 0`) for `H1` (`G2` primary), `H2` (`G2` ablation), `H3` (token savings), and `E1`; one-sided non-degradation guardrail for `H1_G1` (`Delta_G1 >= -0.02`) and safety gate for `H4` (`0/64` active-M5 false alarms, `collateral <= 5%`). |
| `alpha` | `0.025` one-sided per family (`0.05` two-sided equivalent), Holm-Bonferroni adjusted across `m = 2` models (`alpha_1 = 0.0125`, `alpha_2 = 0.025`). |
| `multiplicity_family` | **Hierarchical gatekeeping:** Primary family `H1` (`m = 2` models, Holm `0.0125 / 0.025`, `Delta_G2 >= +0.10`, CI lower bound `> 0`, and `Delta_G1 >= -0.02`). Secondary families `H2` (M5 `G2` ablation), `H3` (hybrid efficiency, `K = 8`), and `H4` (adaptation safety, `K = 8`), evaluated confirmatively on a model only if `H1` passes on that model. Exploratory family `E1` (`A9_NO_EXEMPLARS` vs `RAW_HISTORY_LLM` and vs `A9_ABSTRACT_PRINCIPLES`) is pre-registered and does not consume confirmatory alpha. |
| `planned_test` | **Primary:** Exact one-sided seed-level Wilcoxon signed-rank test (with exact sign-test cross-check) on `K = 12` independent `Delta_G2_seed` values per model (and `K = 8` seed token-savings values for `H3`). **Secondary:** Exact one-sided paired McNemar binomial test on `72` G2 contrast pairs (and `144` combined pairs) per model. |
| `confidence_interval_method` | Seed-level cluster bootstrap (`B = 10,000` resamples with replacement over `K` seeds, percentile and BCa 95% CI, fixed RNG seed `20270600`); exact Clopper-Pearson 95% upper bound for `H4` `0/64` false alarms (`<= 4.57%`). |
| `sample_size_justification` | In `GI-v0.4.5` pilots (`36 G1 + 36 G2` pairs/model), `G1` on `gemma-4-12b-it` was ceiling-saturated (`A9 36/36 = 100.0%` vs `RAW_HISTORY 35/36 = 97.2%`, `Delta_G1 = +2.78 pp`), whereas cross-schema `G2` transfer showed a large, consistent effect across both families: `gemma-4-12b-it` **`Delta_G2 = +27.78 pp`** (`10–0` discordant, `27.8%` discordant rate, `sd = 0.2509`) and `qwen3-14b` **`Delta_G2 = +30.56 pp`** (`11–0` discordant, `30.6%` discordant rate, `sd = 0.2453`; combined `21–0`). Over `K = 12` balanced seeds (`72 G2` pairs/model), empirical seed-level Monte Carlo simulation (`4,000` draws) gives joint power `P(exact Wilcoxon p <= 0.0125 AND Delta_G2 >= +0.10)` = **`0.989`** (`gemma4`) and **`0.993`** (`qwen3`), staying **`>= 0.947`** under `-5 pp` attenuation and **`>= 0.931`** even under `-8 pp` attenuation (`>= 0.90` target). Secondary G2 McNemar binomial power over `~20–22` discordant pairs is `0.900–0.982` at `85%–90%` win-share (`0.630–0.733` at `80%` win-share, reported in sensitivity). Track B uses `K = 8` balanced seeds (`4 × 2`) so exact seed-level Wilcoxon (`min p = 0.00390625`) clears Holm `alpha_1 = 0.0125` and `H4` `0/64` achieves a `< 5%` (`4.57%`) upper bound. |
| `target_power` | `>= 0.90` on primary seed-level Wilcoxon + SESOI (`Delta_G2 >= +0.10`) at Holm `alpha_1 = 0.0125` across both models even under `-8 pp` attenuation. |
| `minimum_analyzable_n` | Track A: `K = 12` complete seeds (`72 G2 + 72 G1 = 144` pairs/model). Track B: `K = 8` complete seeds (`64` active M5 principle-opportunities and `64` intact decisions/model). |
| `expected_information_structure` | `H1 (G2)`: `25%–31%` discordant rate (`18–22` G2 discordant pairs/model); `H2 (G2)`: `>= 45%` discordant rate; `H4`: `64` active M5 opportunities (`48` tested-family opportunities, `16` noise-flip trials) and `64` intact decisions/model. |
| `SESOI_or_materiality_gate` | `H1`: `Delta_G2 >= +0.10` (`+10 pp`) AND `Delta_G1 >= -0.02` (`G1` non-degradation). `H2`: `Delta_G2 >= +0.10`. `H3`: `accuracy_loss == 0.0`, `stale_rate == 0.0`, `token_reduction >= 5.0x`. `H4`: `false_alarms == 0/64` (any single false alarm fails `H4` for that model without erasing `H1–H3`) and `collateral <= 0.05` (`<= 3/64`). |
| `SESOI_type` | `conventional` (prospectively chosen advancement criterion per `§3`). |
| `SESOI_provenance` | Prospectively chosen from pilot cross-schema `G2` separation (`gemma-4-12b-it` `Delta_G2 = +27.78 pp`, `qwen3-14b` `Delta_G2 = +30.56 pp`; `GI-v0.4.3` `10.06x–11.32x` token reduction, `0/18` noisy episodes false alarms) while isolating `G2` from `G1` ceiling saturation on strong models without claiming natural world-economic materiality. |
| `stopping_rule` | Fixed-horizon execution: zero interim peeking, zero early stopping, zero adaptive seed extension. |
| `missing_or_incomplete_run_policy` | Malformed LLM outputs stay in the denominator and are scored incorrect in both Track A and Track B (never dropped, selectively retried, or attributed to M5 falsification). Hardware/transport crashes may resume strictly at deterministic bundle/seed boundaries only if `verify_gi_v04_manifest` passes with zero mismatches. |
| `replication_requirement` | Within-model confirmation across both `gemma-4-12b-it` and `qwen3-14b` on unseen seeds `20270601..20270612`, independently reviewed (`proposer_id != acceptor_id`). |

## 5. Required Result Record Schema (§2)

The final confirmatory closeout report (`gi-v04-confirmatory-evaluation.json`) MUST record all eight mandatory §2 result fields for every hypothesis (`H1–H4`) and `E1` per model:

`point_estimate`, `confidence_interval`, `analyzable_n`, `information_or_discordance_structure`, `raw_p_value_if_used`, `adjusted_p_value_if_applicable`, `registered_power_assumptions`, and `sensitivity_to_key_information_assumptions`.

## 6. Mechanistic Interpretation of `E1` (`A9_NO_EXEMPLARS`)

`A9_NO_EXEMPLARS` carries the exact active M5 abstract rules and `excluded_if` clauses of `A9_ABSTRACT_PRINCIPLES` with `observed_examples` stripped.
- If `A9_NO_EXEMPLARS` matches or closely tracks `A9_ABSTRACT_PRINCIPLES` and beats `RAW_HISTORY_LLM` on `G2`, the mechanistic claim **"abstract structural principles drive transfer"** is directly supported.
- If `A9_ABSTRACT_PRINCIPLES` substantially outperforms `A9_NO_EXEMPLARS` on `G2`, the accurate mechanistic claim is **"curated anonymized exemplar memory + exclusion rules drive transfer"**.

Both outcomes are scientifically informative and pre-registered before viewing any seed in `20270601..20270612`.

## 7. Local Execution & Serial Runtime Budget

Executed sequentially on a single local **NVIDIA RTX 3080 Ti (12 GB VRAM)** (`$0.00` cloud spend; models cannot co-reside in 12 GB VRAM):

- **`§8` Characterization (`60` calls/model, `120` total):** `~0.1 h`
- **Track A (`1,728` calls/model, `3,456` total):** `gemma-4-12b-it` `~0.4 h` + `qwen3-14b` `~2.7 h` ≈ **`~3.1 h`**
- **Track B (`K = 8`, `1,824` calls/model, `3,648` total):** `gemma-4-12b-it` `~0.4 h` + `qwen3-14b` `~2.9 h` ≈ **`~3.3 h`**
- **Combined serial wall-clock budget:** **`~6.0–7.0 hours`** (`3,612` calls/model, `7,224` total calls).
