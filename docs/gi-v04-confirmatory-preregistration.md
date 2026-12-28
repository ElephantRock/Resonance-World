# GI-v0.4 Confirmatory Preregistration Contract

- **Plan ID:** `gi-v04-confirmatory-campaign-202706`
- **Status:** `frozen_preregistered` (locked before any execution on seeds `20270601..20270612`)
- **Frozen Timestamp (UTC):** `2026-12-28T12:40:00Z`
- **Governance Contract:** `docs/mechanism-governance-v0.1.md`
- **Machine-Readable Plan:** `configs/gi-v04-confirmatory-plan.json`
- **Frozen Plan SHA-256:** `fa6fa348ce021fcbea662a8b616e1dec02fa1680be65593a1fe514791b30b070`
- **Base `main` Commit (PR #320 merged):** `458fcfa6eb930a0848a22c68d65205298ce887ba`
- **Frozen Execution Code Commit (`A9_NO_EXEMPLARS` + CLI):** `997f4d77710fadd21328d9d8a9f3c4f1596d26e5`
- **Pinned Python Runtime:** `3.12.10`

## 1. Scope, Authority Separation (§7), and Generalization Boundary

This preregistration governs the first confirmatory campaign for GI-v0.4 abstract operational principles (`M5`) across two independent open-weight model families (`gemma-4-12b-it` and `qwen3-14b`) on fresh, previously untouched holdout seeds (`20270601..20270612`).

- **Authority separation (`§7`):** `proposer_id = gi_v04_confirmatory_executor`, `acceptor_id = independent_erl_judge` (`proposer_id != acceptor_id`). The execution pipeline produces candidate evidence and custody bundles only; registry promotion (`proposed -> discovery_supported`, and `model_generalized` if both model families pass) requires independent review and an append-only promotion event.
- **Generalization scope:** Unseen seeds `20270601..20270612` span all four law variants (`3` seeds/variant) and both `normal` and `inverted` causal polarities within the GI-v0.4 generator, with mandatory separation of `G1` (same-schema new instances) and `G2` (new-schema same abstract operator). Claims remain bounded to `G1`/`G2` and `G4` (two model families) inside the GI-v0.4 generator; they do not claim `G5` naturalistic missions or `G6` embedded ecology.
- **External custody anchors:** Every confirmatory bundle must pass `verify_gi_v04_manifest`, be dual-archived in `artifacts/archives/` and `D:\Next AI\Qantara\queues\resonance_world\custody_archives/`, pass clean-room `python -B` restoration verification, and have both `bundle_sha256` and `archive_sha256` recorded in the repository governance closeout.

## 2. Pre-Campaign Model Sampling Characterization (§8)

Before any model enters a confirmatory claim, a frozen characterization check must report all five mandatory §8 metrics for both `gemma-4-12b-it` and `qwen3-14b` (`temperature=0.0`, `max_tokens=64`, `disable_thinking=True`):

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
- **Units per model:** `24` `(seed, polarity)` worlds × `6` contrast pairs/world = **`144` contrast pairs** (`72 G1 + 72 G2`, reported separately).
- **Arms (`8` total: `2` deterministic + `6` LLM):** `SYMBOLIC_RULE`, `SYMBOLIC_KEYWORD`, `RAW_LLM`, `A8_ISOLATED_LAWS`, `RAW_HISTORY_LLM`, `A9_MINUS_M5`, `A9_ABSTRACT_PRINCIPLES`, and pre-registered exploratory arm **`A9_NO_EXEMPLARS`** (active M5 principles + `excluded_if` with `observed_examples` stripped at memory and prompt levels, verified by pre-call audit).
- **LLM calls per model:** `24 worlds × 6 LLM arms × 12 decisions = 1,728` calls/model (`3,456` total).

### Track B — Interactive Adaptation & Hybrid Efficiency (`gi_v04_adaptation_efficiency.py`)
- **Unseen holdout seeds (`K = 6`):** `20270601..20270606` × `2` polarities (`normal`, `inverted`) = `12` `(seed, polarity)` episodes/model.
- **Seed overlap disclosure:** Seeds `20270601..20270606` overlap with Track A by design for orthogonal hypotheses (`H3` efficiency, `H4` adaptation) via isolated post-G2 frozen snapshots; zero outcomes cross between tracks.
- **Denominators for `H4`:** `12` `noisy_stable` episodes = **`36` active M5 principle-opportunities/model** (`0/36` false alarms required) and **`48` intact-family decisions/model** (`collateral <= 5%` = `<= 2/48`).
- **LLM calls per model:** `12 episodes × 114 calls = 1,368` calls/model (`2,736` total).

## 4. Required Statistical Contract (§2 — All 19 Mandatory Fields)

| §2 Field | Frozen Confirmatory Specification |
|---|---|
| `estimand` | Within-model difference in **paired-both-correct** transfer accuracy: `Delta_pair = P(A9_ABSTRACT_PRINCIPLES both-correct) - P(RAW_HISTORY_LLM both-correct)` across `K = 12` seeds (`144` contrast pairs = `72 G1 + 72 G2` per model, `G1` and `G2` reported separately; decision-level accuracy descriptive only). |
| `experimental_unit` | Independent world seed (`K = 12` for Track A; `K = 6` for Track B). `normal` and `inverted` are paired polarities within each seed. |
| `outcome_type` | Primary: paired seed-level continuous difference `Delta_seed ∈ [-1, +1]` over `12` pairs/seed. Secondary: paired binary pair-both-correct `{0, 1}` per contrast pair. |
| `paired_or_unpaired_structure` | Strictly paired by identical `(seed, law_polarity, pair_id, post-G2 source_ledger snapshot)` across all arms. |
| `hypothesis_direction` | One-sided superiority (`Delta > 0`) for `H1`, `H2`, `H3`, and `E1`; one-sided safety gate (`0/36` false alarms, `collateral <= 5%`) for `H4`. |
| `alpha` | `0.025` one-sided per family (`0.05` two-sided equivalent), Holm-Bonferroni adjusted across `m = 2` models (`alpha_1 = 0.0125`, `alpha_2 = 0.025`). |
| `multiplicity_family` | **Hierarchical gatekeeping:** Primary family `H1` (`m = 2` models, Holm `0.0125 / 0.025`). Secondary families `H2` (M5 ablation), `H3` (hybrid efficiency), and `H4` (adaptation safety), each `m = 2` Holm across models, evaluated confirmatively on a model only if `H1` passes on that model. Exploratory family `E1` (`A9_NO_EXEMPLARS` vs `RAW_HISTORY_LLM` and vs `A9_ABSTRACT_PRINCIPLES`) is pre-registered and does not consume confirmatory alpha. |
| `planned_test` | **Primary:** Exact one-sided seed-level Wilcoxon signed-rank test (with exact sign-test cross-check) on `K = 12` independent `Delta_seed` values per model. **Secondary:** Exact one-sided paired McNemar binomial test on `144` contrast pairs per model. |
| `confidence_interval_method` | Seed-level cluster bootstrap (`B = 10,000` resamples with replacement over `K` seeds, percentile/BCa 95% CI, fixed RNG seed `20270600`). |
| `sample_size_justification` | In `GI-v0.4.5` pilots (`144` pairs), `A9 vs RAW_HISTORY` had `49/144 (34.0%)` discordant pairs (`47` A9 wins, `2` RAW_HISTORY wins; `95.9%` win-share). Under a conservative `25%` discordant rate (`36` discordant pairs from `K = 12` seeds) and `80%` win-share, exact one-sided binomial power at Holm `alpha_1 = 0.0125` is **`0.916`** (`>= 0.90` target; `> 0.96` at observed `34%` discordance) while evenly balancing `3` seeds across each of the `4` law variants. |
| `target_power` | `>= 0.90` at Holm `alpha_1 = 0.0125` under conservative `25%` discordant rate (`36` discordant pairs) and `80%` win-share. |
| `minimum_analyzable_n` | Track A: `K = 12` complete seeds (`144` pairs/model). Track B: `K = 6` complete seeds (`36` noisy principle-opportunities/model). |
| `expected_information_structure` | `H1`: `25%–34%` discordant rate (`36–49` pairs/model); `H2`: `>= 50%` discordant rate; `H4`: `36` noisy opportunities and `48` intact decisions/model. |
| `SESOI_or_materiality_gate` | `H1`, `H2`: `Delta_pair >= +0.10` (`+10 pp` on paired-both-correct). `H3`: `accuracy_loss == 0.0`, `stale_rate == 0.0`, `token_reduction >= 5.0x`. `H4`: `false_alarms == 0/36` (any single false alarm fails `H4` for that model without erasing `H1–H3`) and `collateral <= 0.05` (`<= 2/48`). |
| `SESOI_type` | `conventional` (prospectively chosen advancement criterion per `§3`). |
| `SESOI_provenance` | Prospectively chosen from pilot separation (`GI-v0.4.5` `Delta_pair = +31.25 pp`; `GI-v0.4.3` `10.06x–11.32x` token reduction, `0/18` false alarms) without claiming natural world-economic materiality. |
| `stopping_rule` | Fixed-horizon execution: zero interim peeking, zero early stopping, zero adaptive seed extension. |
| `missing_or_incomplete_run_policy` | Malformed LLM outputs stay in the denominator and are scored incorrect (never dropped or selectively retried). Hardware/transport crashes may resume strictly at deterministic seed boundaries only if `verify_gi_v04_manifest` passes with zero mismatches. |
| `replication_requirement` | Within-model confirmation across both `gemma-4-12b-it` and `qwen3-14b` on unseen seeds `20270601..20270612`, independently reviewed (`proposer_id != acceptor_id`). |

## 5. Required Result Record Schema (§2)

The final confirmatory closeout report MUST record all eight mandatory §2 result fields for every hypothesis (`H1–H4`) and `E1` per model:

`point_estimate`, `confidence_interval`, `analyzable_n`, `information_or_discordance_structure`, `raw_p_value_if_used`, `adjusted_p_value_if_applicable`, `registered_power_assumptions`, and `sensitivity_to_key_information_assumptions`.

## 6. Mechanistic Interpretation of `E1` (`A9_NO_EXEMPLARS`)

`A9_NO_EXEMPLARS` carries the exact active M5 abstract rules and `excluded_if` clauses of `A9_ABSTRACT_PRINCIPLES` with `observed_examples` stripped.
- If `A9_NO_EXEMPLARS` matches or closely tracks `A9_ABSTRACT_PRINCIPLES` and beats `RAW_HISTORY_LLM`, the mechanistic claim **"abstract structural principles drive transfer"** is directly supported.
- If `A9_ABSTRACT_PRINCIPLES` substantially outperforms `A9_NO_EXEMPLARS`, the accurate mechanistic claim is **"curated anonymized exemplar memory + exclusion rules drive transfer"**.

Both outcomes are scientifically informative and pre-registered before viewing any seed in `20270601..20270612`.

## 7. Local Execution & Serial Runtime Budget

Executed sequentially on a single local **NVIDIA RTX 3080 Ti (12 GB VRAM)** via Qantara GPU lane (`$0.00` cloud spend; models cannot co-reside in 12 GB VRAM):

- **Track A (`1,728` calls/model, `3,456` total):** `gemma-4-12b-it` `~0.4 h` + `qwen3-14b` `~2.7 h` ≈ **`~3.1 h`**
- **Track B (`1,368` calls/model, `2,736` total):** `gemma-4-12b-it` `~0.3 h` + `qwen3-14b` `~2.2 h` ≈ **`~2.5 h`**
- **Combined serial wall-clock budget:** **`~5.5–6.5 hours`** (`3,096` calls/model, `6,192` total calls).
