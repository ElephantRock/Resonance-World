# GI-v0.6 Phase 1 Design Spec — Open-Vocabulary Shape-Locked Arena & Qualification Gate

## 1. Motivation (Forensic Lessons from GI-v0.5 Closeout)

The official `GI-v0.5 Track A` confirmatory campaign (`202708`, `N=40`, closed with verdict `FAIL` in `docs/gi-v05-confirmatory-202708-closeout.md`) exposed three structural defects in the `GI-v0.5` arena that must be eliminated **before** any live GPU evaluation in `GI-v0.6`:

1. **Surface Shape & Order Shortcuts:** `G1` and `G2` incident reports varied in character length and punctuation by family, and `PUBLIC_SOURCE_HISTORY` exposed `seq=` ordering, enabling non-semantic shortcut classification.
2. **Failed-List Elimination Shortcut:** With 4 actions and `N-1 = 3` failed actions recorded per pattern, a blind agent could deduce the winning action from `failed_on_pattern` alone without understanding the incident.
3. **Closed-Vocabulary & Truncation Bias:** Hardcoded `CANONICAL_PUBLIC_PATTERNS` leaked taxonomy names into proposer prompts, low `max_tokens` caused `<think>` truncation (`empty books`), and unrouted incomplete books were forced through `BOOK_FAST` instead of falling back cleanly before calling the executor.

Phase 1 (`PR #332`) builds a completely isolated `GI-v0.6` arena and a fail-closed 6-gate adversarial qualification suite — **with zero modifications** to frozen `GI-v0.4`, `GI-v0.5`, or `configs/mechanism-registry-v0.1.json`.

## 2. Disjoint Family Pools (8 Families) & Expanded 8-Action Space

- **`DEV_FAMILIES` (`4`):** `pool_scale`, `lock_throttle`, `ttl_stampede`, `peer_blackhole` (re-authored inside shape-locked templates).
- **`NOVEL_FAMILIES` (`4` held-out unseen families):** `heap_leak_recycle`, `retry_storm_backoff`, `hot_shard_rebalance`, `tls_crypto_cache`.
- `DEV_FAMILIES` and `NOVEL_FAMILIES` have **zero family overlap** and **zero lexical vocabulary overlap**.
- **Neutral Action Space (`8`):** `act_01`..`act_08`, deterministically permuted per `(seed, law_polarity)`.
- **Anti-Elimination History:** Each active family records `1` `SUCCEEDED` row and only `1–2` `FAILED` rows in `Gen-1`, leaving `5–6` unobserved actions so elimination over `failed_on_pattern` stays at chance (`<= 0.25`).

## 3. Shape-Locked Multi-Style Templates & Full Blinding

- Four fixed-length rendering styles enforce strict alphanumeric skeleton invariance: `re.sub(r"[A-Za-z0-9]", "x", text)` depends **only** on `style`, never on family or causal polarity.
- `G1` / `Gen-1` / `Gen-2` use styles `(0, 1)`; `G2` transfer cases use disjoint styles `(2, 3)` across `paraphrase`, `causal_inversion`, `local_law_shift`, and `cross_schema`, generating `>= 100` unique normalized `G2` texts per pool across 10 seeds.
- `PUBLIC_SOURCE_HISTORY` rows are independently shuffled and tagged with opaque `ev-<8hex>` identifiers (`zero seq=`) in both the proposer prompt and `RAW_HISTORY_LLM`.
- Cross-domain control cards use neutral `p-v06-*` IDs with zero `"placebo"` wording.

## 4. Open-Vocabulary Proposer, Behavioral Gen-2 Validator & CompletenessRouter

- **Open-Vocabulary Proposer (`OpenAICompatV06ProposerBackend`):** Defaults to `max_tokens = 8192`, contains zero internal family names or `CANONICAL_PUBLIC_PATTERNS`, caps output at `<= 4` proposals, and fails closed on `unclosed_thinking_tag`.
- **Behavioral `Gen-2` Validator (`induce_and_validate_v06_m5`):** Enforces `validator_id != proposer_id` and evaluates free-form `condition_summary` cards empirically on held-out `Gen-2` rows (`>= min_independent_support` distinct services and `0` contradictions).
- **Pre-Call `CompletenessRouter`:** Deterministically routes complete `4/4` books to `BOOK_FAST` (`A9_V06_M5`) and incomplete/empty books (`0..3/4`) to `RAW_FALLBACK` (`RAW_HISTORY_LLM`) **before** invoking the executor, recording `routed_arm`, `route_mode`, `routing_reason`, and `effective_book_active_count` in every receipt.
- **Custody Sealing:** `run_gi_v06_smoke_suite` writes `CUSTODY_SHA256SUMS.json` and exports byte-deterministic `.tar.gz` custody archives (`mtime = 0`, normalized `TarInfo`).

## 5. Six-Gate Fail-Closed Qualification (`scripts/run_gi_v06_qualification.py`)

| Gate | Adversarial Check | Pass Criterion |
|---|---|---|
| `shape_and_order_shortcut_gate` | `[A-Za-z0-9] -> x` (raw & ws-norm) + order rank | `decision_rate <= 0.25` AND `g2_pair_rate <= 0.10` |
| `failed_list_elimination_gate` | Stripped oracle book (`failed_on_pattern` only) | `decision_rate <= 0.25` |
| `blind_order_proposer_gate` | Position-only proposer ignoring text | `role_activation_rate <= 0.25` |
| `template_diversity_and_disjointness_gate` | Normalized G2 diversity & split/pool disjointness | `>= 100` unique G2 texts/pool, `0` overlaps |
| `open_vocabulary_and_blinding_gate` | Zero taxonomy/`placebo`/`seq=` + two-world salt test | `0` leaks & `0` two-world mismatches |
| `completeness_router_gate` | Pre-call routing table + degraded-book offline-mock | Exact `4/4` vs `<4`, routed G2 > unrouted G2 |

## 6. Out of Scope for Phase 1 (Deferred to Phase 2)

Live GPU execution, preregistered `GI-v0.6` confirmatory campaign plans, confirmatory statistical inference engines, and registry promotions are intentionally excluded from Phase 1 and deferred until after Phase 1 passes review and merges to `main`.
