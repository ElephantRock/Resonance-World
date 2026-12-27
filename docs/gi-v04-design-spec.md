# GI-v0.4 Design Specification — Abstract Principle Induction, Epistemic Isolation & Hybrid Transfer

**Status:** Frozen prospective design specification (base `main @ d5eef9e`, PR #318 merged). No live GPU runs have been executed yet.  
**Governance Alignment:** [`docs/mechanism-governance-v0.1.md`](./mechanism-governance-v0.1.md) (`proposed` pre-pilot design; confirmatory claims require a prospectively frozen statistical contract derived from pilot variance).  
**Production Boundary:** Preserves `ContextGraph v0.1.0` `observer-only` isolation and guarantees **0 drift** across the **1,656** historical verified decisions (`792` in GI-v0.1/v0.2 + `864` in GI-v0.3).

---

## 1. Motivation & Lesson Carried from GI-v0.3

Live local GI-v0.3 results (`gemma-4-12b-it` + `qwen3-14b`, `escalating / T=3`, `576` live LLM calls + `288` symbolic decisions across 4 regimes, `12/12` manifests verified) established two complementary boundaries:

1. **Familiar execution favors deterministic rules (`G2–G4`):** Zero-LLM `SYMBOLIC_RULE` (`190/216 = 87.96%`) outperformed `A8_COMP_DIV_SHIFT` (`179/216 = 82.87%`, `-5.09 pp`) once local rules were stabilized. On `A8`'s exact G2–G4 prompt history with an active law present, both tied (`158/176` vs `157/176`).
2. **Missing-knowledge regimes favor semantic reasoning (`G1` & unmapped cases):** Including `G1` reverses the aggregate ranking (`A8 = 211/288 = 73.26%` vs `SYMBOLIC_RULE = 202/288 = 70.14%`), and on `A8`'s exact history when no active law existed, `A8` scored `21/38` vs `0/38` (with the caveat that `SymbolicRuleBackend` fell back to `direct_restart`, which always fails in the v0.3 generator).
3. **Immediate ground-truth revelation collapses adaptive controls:** Because the v0.3 simulator revealed the true action immediately after one failure and each rare pair appeared once per generation, `global T=3` reproduced 100% of `escalating T=3` prompt digests, and `A8` differed from `A4` on only `2/288` decisions.

GI-v0.4 therefore shifts from **closed-vocabulary lookup with immediate truth reveal** to **epistemically isolated, outcome-only experience compilation (`M5`) and hybrid execution**.

---

## 2. Central Scientific Hypothesis & Generalization Scope

> **Primary Hypothesis:** Holding the source world, public evidence ledger, executor model, routing policy, and compute budget constant, compiling institutional experience from Generations 1–2 into auditable `M5` abstract principles improves **first-shot paired-contrast accuracy** on unseen target services compared against **`RAW_HISTORY_LLM`** (the same executor interpreting the exact same public source history directly without `M5`), and tracks causal intervention effects when surface wording changes or superficial cues invert.

### Claim Calibration on the Governance Ladder (`docs/mechanism-governance-v0.1.md`)

Generation numbers (`G1–G4` in simulation time) are strictly independent of the governance generalization ladder:

- **`G1` (New instances, same schema):** Unseen target service names and radically paraphrased incident reports preserving the same incident-log schema and variable roles.
- **`G2` (New schema, same abstract operator):** A held-out target schema with a different information organization (e.g., inferring dependency/concurrency causality from distributed multi-node telemetry summaries rather than a single chronological incident narrative), with abstract role mappings documented prospectively before execution.
- **`G3` (New reasoning family):** Explicitly **out of scope** for GI-v0.4.

`G1` and `G2` transfer scores are measured and reported **separately**.

---

## 3. Three-Layer Hybrid Architecture

### Layer 1 — Hybrid Router & System 1 (`M1` + `SymbolicRuleBackend`)
- Executes verified, active local rules deterministically (`0` LLM calls) when an incoming incident matches an authorized local key and its symptom signature has not drifted.
- **Opaque Local Aliasing:** Recurring visits to the same service share an opaque, random per-world alias that never encodes causal family or ground-truth solution and is never reused between source and target worlds. This gives "previously verified pair" an explicit, auditable routing key without leaking private labels.

### Layer 2 — System 2 (`LLM` Reasoner under Outcome-Only Feedback)
- Invoked only when no active `M1` rule matches, the matching rule is suspended, or symptoms contradict the cached rule signature.
- Sees only the authorized public incident report, the public action menu, and its arm's permitted memory.
- May emit post-outcome hypotheses into a pending queue; hypotheses are reviewed at generation boundaries and never rewrite System 1 in-place during a frozen transfer batch.

### Layer 3 — Abstract Principle Book (`M5`)

Every `M5` principle is a falsifiable, versioned record stored as an immutable input event in the GI-v0.4 state machine:

| Field Group | Required Fields | Contract Rule |
| :--- | :--- | :--- |
| **Audit Identity** | `principle_id`, `version`, `scope`, `parent_version` | Opaque IDs only; no hidden family/root tags exposed to executors. |
| **Predictive Content** | `failure_pattern`, `applies_if`, `excluded_if`, `action_class`, `predicted_effect`, `falsifier` | Mapping from `action_class` to executable public actions is frozen prospectively before execution. |
| **Evidence Ledger** | `evidence_refs`, `falsifications`, `last_verified_gen` | References only prior authorized source events; distinguishes independent services from paraphrases of the same incident. |
| **Lifecycle State** | `status` (`proposed` \| `source_validated` \| `active` \| `abstained` \| `suspended`) | **No single-shot crystallization.** Proposed from `G1` source experience, validated on independent `G2` source services; the proposer cannot self-ratify. |

**Clean Attribution Rule:** Every decision receipt records `(used_layer, rule_or_principle_id, version, executed_action, source_derivation)`. A single failed execution is attributed solely to the active artifact actually used and is never double-counted against `M1`, `M5`, and multiple agents simultaneously.

---

## 4. Epistemic Isolation & Zero-Leakage Contract

Diagnostic probing of `62b2dcd` (`probe_gi_v04_readiness.py`) confirmed that `generational_intelligence.py:1042–1094` leaks private simulator state in **both** branches:
- On failure: injects `active[task.symptom_pair]` and `pattern.root_pair`/`bridge_node` into the ledger and law book.
- On success: passes hidden `pattern.root_pair` as `source_pair` into the ledger and law book.

In GI-v0.4, the **Private World Evaluator** and the **Public Evidence Publisher** are strictly separated:

1. **Authorized Public Channel Only:** Executors, routers, retrieval indexes, and `M5` compilers receive **only** `(public_report, chosen_action, binary succeeded)` after the authorized disclosure boundary. Hidden causal family, `root_pair`, ground-truth action, and evaluator internals are inaccessible.
2. **`observed_delta` Exclusion:** Any narrative post-action `observed_delta` carrying information beyond binary `succeeded` is excluded from the primary contract and may only be evaluated in a separate, explicitly labeled channel ablation.
3. **Mandatory Two-World Zero-Leakage Gate (Offline CI):** Construct paired worlds differing *only* in private evaluator state (`root`, hidden solution, hidden family) with identical RNG and fixed mock responses. Assert 100% byte-identical retrieval sets, evidence ordering, routing choices, prompt digests, and actions until an authorized public divergence occurs (in frozen `Transfer`, through batch close). Include a deliberate negative-control leak test proving the gate fails when leakage is introduced. Re-run this gate after every new decision path (`M5` extraction, `M5` validation, System 2 updates).
4. **Mandatory Solvability / Identifiability Gate (Offline CI in `GI-v0.4.0`):** Group target instances by `(public_source_history, target_report, action_menu)` on the **raw** public ledger before any compression. Any pair sharing identical visible inputs while requiring mutually exclusive actions is disqualified from learnability scoring (or designated an explicit `abstain` test) so `M5` is never blamed for an unidentifiable world—and so `M5` information loss is never hidden by filtering on compressed representations.

---

## 5. Frozen Snapshot & Three-Branch Evaluation Design

### Source Phase (`G1–G2`)
- **6 source services** (2 per causal family) with intra-family variation, overlapping cross-family symptoms, and balanced alternative interventions so simple symptom-to-action memorization cannot separate competing mechanisms.
- **Shared Neutral Source Ledger:** In the primary comparison, `G1–G2` exploration runs under an arm-independent, balanced exploration policy producing one canonical public source ledger per world. Each arm derives its own permitted memory state from that exact ledger, eliminating history-divergence confounds. (Self-directed exploration cost is measured separately in the interactive `Adaptation` branch.)

### Versioned GI-v0.4 Machine & Complete State Freeze
- Diagnostic probing confirmed that `living_ops` at `62b2dcd` rejects `branch_fork` (`no reducer registered for event kind 'branch_fork'`) and leaves an empty orphan branch in `KernelStore`, while `ledger`, `topo_graph`, `law_book`, and router state live outside `kernel.state`.
- GI-v0.4 introduces a **new versioned state machine** registering `branch_fork` and immutable `M5` proposal/validation/suspension events—leaving `v0.1–v0.3` machine fingerprints untouched.
- At end of `G2`, each arm's **complete** decision-relevant state (kernel state, `ledger`, `topo_graph`, `law_book`, `M5`, router/model-selection stats, caches, RNG state) is serialized into a verified snapshot and validated via **cross-process resume** and **branch-execution-order invariance** (running branches in any order yields identical outputs).

### Three Independent Post-G2 Branches

| Branch | Execution Protocol | Primary Metrics |
| :--- | :--- | :--- |
| **1. `Transfer` (Frozen)** | Each target service starts from an isolated copy of the arm's frozen post-G2 snapshot. All target outcomes are withheld until the full batch closes (zero cross-service or G3→G4 leakage). | First-shot accuracy, **paired-both-correct** rate, `G1` vs `G2` scores separately, paired arm discordance. |
| **2. `Adaptation` (Interactive)** | Sequential binary outcomes across stable, noisy-stable, and single-family shift regimes. | Initial shift loss, trials to recovery, false-alarm rate, collateral impact on intact families. |
| **3. `Efficiency` (Reuse)** | Repeated observed services (with paraphrasing) plus same-alias symptom-changed traps. | Deterministic System-1 offload ratio, stale-rule error rate, setup cost `C`, marginal savings `S`, break-even `ceil(C/S)`, total cost per correct decision. |

---

## 6. Comparison Matrix (7 Arms)

| Arm | Specification & Role |
| :--- | :--- |
| `SYMBOLIC_RULE` | Exact local-key lookup (`M1`) + legitimate non-trivial fallback; logs rule-coverage ratio. |
| `SYMBOLIC_KEYWORD` | Frozen lexicon + word-order / n-gram / negation features + failed-action elimination, fit strictly on the public source ledger. |
| `RAW_LLM` | Current target report + action menu only; zero history, zero model-selection memory. |
| `A8_ISOLATED_LAWS` | Local keys + `M1`/`M4` under the binary-feedback contract; equal fallback reasoning budget to `A9`. |
| **`RAW_HISTORY_LLM`** | **Decisive control.** Same executor model, prompt shell, router, and budget as `A9`, reading the exact same public source ledger directly without `M5`. Includes a small-ledger full-fit check so abstraction is not confounded with context-window truncation. |
| **`A9_ABSTRACT_PRINCIPLES`** | Same components and budget as `RAW_HISTORY_LLM`, using `M5` compiled exclusively from the authorized source ledger. |
| `A9_MINUS_M5` | Mechanism-removal ablation replacing `M5` content with equal-length neutral text (no deliberate corruption). May be unified with `A8_ISOLATED_LAWS` **only** in branches where byte-identical visible state, evidence order, prompt bytes, routing, and cost are machine-verified. |

*Model fixation:* In `Transfer` (`M5` isolation), pin the executor model per task prospectively (or evaluate each model family separately) so adaptive model-switching does not confound principle quality; reserve model-switching for `Adaptation`.

---

## 7. Falsifiable Causal Contrast Protocol & Sample Sizing

To prevent keyword matching or pretraining priors from masquerading as institutional causal understanding, `Transfer` evaluates **three orthogonal contrast axes**:

1. **Paraphrase Invariance:** Same underlying mechanism and optimal action; radically different surface wording and report template.
2. **Causal Inversion (Bag-of-Words-Identical Pairs):** Identical unigram multiset with inverted intervention direction (e.g., *"After increasing concurrency, throughput rose and wait dropped"* vs *"After increasing concurrency, wait rose and throughput dropped"*), where the simulator law assigns opposite optimal actions. Scored on **both sides of the pair correct**.
3. **Two-World Local-Law Shift:** Identical target prompt and action menu across two paired worlds whose public source-world intervention laws are opposite; proves reliance on institutional experience rather than static pretraining priors.

### Pilot vs. Confirmatory Sample Structure
- **Pilot (`GI-v0.4.2`, 3 seeds — strictly exploratory):** **6 base cases × 2 isolated sides per seed = 18 pairs (36 decisions) per arm**, distributed evenly across the 3 axes (`6` pairs/axis). Step size is `5.56 pp` per pair overall (`16.67 pp` per axis). Paired world-versions in Axis 3 do not inflate the independent seed count.
- **Confirmatory Gate:** No confirmatory claim may be made from 3 pilot seeds. Pilot results supply observed paired discordance (`A9`-only wins vs `RAW_HISTORY_LLM`-only wins) and between-world variance to derive a prospectively frozen sample size, SESOI (with provenance), confidence interval method, and stopping rule per `docs/mechanism-governance-v0.1.md`.
- **Cost Accounting:** Report setup cost `C` (`M5` extraction + validation), marginal per-decision cost, token counts, latency, and break-even `ceil(C/S)` (positive `S` at equal or higher quality; never assume zero cost from local hosting).

---

## 8. Plan-Bound Custody Verification & Regression Baseline

Diagnostic probing confirmed that `verify_gi_ablation_manifest` at `62b2dcd` accepts a manifest after an entire arm (`A8`) is deleted. The GI-v0.4 verifier enforces:
1. **External Frozen Plan Check:** Validates every run against a pre-frozen experiment plan specifying exact seeds, arms, branches, base cases, and both sides of every contrast pair; rejects missing or duplicate entries.
2. **Globally Unique Decision Linkage:** Links JSONL receipts to SQLite events via a globally unique `decision_id` across worlds and branches, reconstructs prompt digests from events, verifies first-shot eligibility from event order, and reports `decision_count` separately from `llm_call_count`.
3. **Historical Regression Preservation:** Re-verifies all **1,656** historical decisions (`792` GI-v0.1/v0.2 + `864` GI-v0.3) with zero drift whenever legacy modules are touched. (Because local campaign artifacts live outside Git, CI must either mount a versioned reference archive or explicitly report the historical check as unexecuted rather than silently passing.)

---

## 9. Four-Stage Implementation Roadmap

**Prerequisite (Completed):** [PR #318](https://github.com/ElephantRock/Resonance-World/pull/318) squash-merged into `main @ d5eef9e` with all 4 items closed and `5/5` GitHub Actions checks green.

| Stage | Scope | Mandatory Gate to Advance |
| :--- | :--- | :--- |
| **`GI-v0.4.0`** | Source/target arena (`G1` + `G2` schemas), Private Evaluator vs Public Publisher split, versioned `v0.4` machine with `branch_fork`, full-state freeze + cross-process resume, contrast pairs, plan-bound verifier. | **Zero GPU:** Two-world zero-leakage gate passes (both outcomes + negative leak test), solvability gate passes on raw ledger, cross-process resume & branch-order invariance pass, plan-completeness verifier catches dropped arms, `1,656` historical regression stays clean. |
| **`GI-v0.4.1`** | `M5` lifecycle (`proposed -> source_validated -> active/abstain/suspended`), immutable `M5` events, `SYMBOLIC_RULE` + `SYMBOLIC_KEYWORD` deterministic baselines. | **Zero GPU:** Re-run all `v0.4.0` isolation/resume gates with `M5` enabled; verify abstention on insufficient evidence; machine-verify `A8` vs `A9_MINUS_M5` equivalence before any arm merge. |
| **`GI-v0.4.2`** | Pilot frozen `Transfer` run (`A9` vs `RAW_HISTORY_LLM`, `A8`, `RAW_LLM`, deterministic baselines) across `18` pairs (`36` decisions/arm) with `G1` and `G2` reported separately. | Pre-call prompt audit across all arms; paired-both-correct & discordant-pair variance logged; full cost accounting; **exploratory only** (sizes confirmatory campaign). |
| **`GI-v0.4.3`** | Interactive `Adaptation` (shift/noise recovery & false alarms) + `Efficiency` (System-1 offload ratio, stale-rule errors, `C/S` break-even). | Re-run zero-leakage gate on System-2 update paths; separate semantic gain from economic gain in closeout report. |
