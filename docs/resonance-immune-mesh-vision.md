# Resonance Immune Mesh — Self-Amortizing Cognitive Immunity & Federated `M5-Vaccines`

**Status:** Prospective architectural vision & verified offline prototype (`Zero GPU` executed; strictly additive on top of frozen `GI-v0.4` / `GI-v0.5` / `Living Ops M2` / `LocalFirstEscalationRouter` / `§7 Mechanism Registry`).  
**Governance Scope:** Offline conceptual & simulation proof-of-concept (`offline_prototype_only`). No live production or confirmatory claims are made by this document; any future live evaluation requires its own prospectively frozen statistical contract per `docs/mechanism-governance-v0.1.md`.

---

## 1. The Structural Bottleneck in Modern Agentic AI

Production AI agent deployments are currently trapped between two brittle extremes:

| Dominant Paradigm | Core Strength | Fatal Operational Flaw |
|---|---|---|
| **Weight Fine-Tuning / RLHF** | Low prompt overhead for one fixed model | Knowledge dies on every 3–6 month model swap; obsolete rules cannot be surgically suspended without retraining. |
| **Raw Log RAG / Long Context** | Model-agnostic, quick to wire | Linear token cost forever, flushed by routine noise, brittle across schema changes (`G2`), and lacks causal falsifiers. |

`Resonance-World` breaks this binary by proving that **institutional operational intelligence can live outside model weights and outside raw logs** as versioned, falsifiable, model-agnostic abstract principles (`M5`) protected by epistemic isolation, guarded `System 1` offload, topology-drift edge lifecycles, and constitutional `§7` governance.

---

## 2. Three-Pillar Architecture of the Resonance Immune Mesh

```text
           [Wave 1: Novel High-Criticality G2 Incident]
                                │
             LocalFirstEscalationRouter (AgentPassport + W9)
                                │
             ┌──────────────────┴──────────────────┐
             ▼                                     ▼
   Cloud Frontier (Discovery)            Signed M5-Vaccine Pack
   (pays once at boundary)               (exported from Org A,
             │                            zero private data/aliases)
             ▼                                     │
   GI-v0.5 LLM Induction (C > 0)                   ▼
   Gen-1 Proposer != Gen-2 Validator     Org B Shadow Court (proposed)
             │                           (independent validation)
             └──────────────────┬──────────────────┘
                                ▼
              Active M5 Principle Book (Model-Agnostic)
              ┌─────────────────┴─────────────────┐
              ▼                                   ▼
   Local LLM (RB=0, $0.00)            Adversarial Auto-Falsifier
   solves unseen G2 cross-schema      (tests counter-law & inversion;
              │                        emits v(k+1) -> §7 Registry)
              ▼
   Guarded System 1 (M1 + Symptom-Drift Guard, 0 LLM calls, < 1 ms)
   + EvidenceTopologyGraph Edge Lifecycle (0% collateral on drift)
```

### Pillar 1 — Self-Amortizing Distillation (`Cloud → M5 → Local RB=0 → System 1`)
- **Discovery only at the frontier:** `LocalFirstEscalationRouter` escalates novel, high-criticality, or below-floor incidents to a Cloud Frontier model under W9 `calibrated_criticality_pricing` and a hard spend cap.
- **Compounding knowledge asset:** Instead of letting that cloud spend evaporate after one answer, outcomes are compiled into auditable `M5` principles (`C > 0` tracked explicitly), independently validated, and transferred to **`$0.00` local models (`RB=0`)** for unseen `G2` cross-schema cases, and then compiled into **guarded `System 1`** (`0` LLM calls, `< 1 ms`) for recurring verified aliases.
- **Economic signature:** Cumulative cloud spend flattens toward zero over recurring waves while operational accuracy remains anchored near Cloud Frontier accuracy — even across regime shifts and same-alias symptom-drift traps!

### Pillar 2 — Zero-Leakage Federated `M5-Vaccines` (`SignedM5VaccinePack` + `ShadowCourtImporter`)
- **Federated learning without sharing weights or raw logs:** Organization A exports a verified active `M5` principle as a cryptographically signed `SignedM5VaccinePack` containing **only** stripped abstract causal structure (`failure_pattern`, `applies_if`, `excluded_if`, `action_class`, `predicted_effect`, `falsifier`, anonymized symptoms, `pack_sha256`, and `§7` provenance hash). A fail-closed privacy gate blocks any service alias, raw log header, or forbidden private token from leaving Org A.
- **Shadow Court quarantine on import:** Organization B imports the vaccine **strictly in `status = "proposed"`** — never auto-activating untrusted external rules. An independent Org B validator (`validator_id != proposer_id`) tests the vaccine against Org B's own binary outcomes:
  - *Consistent world law:* Promotes to `active` (`first-shot cross-org immunity`).
  - *Opposite / counter-law world:* Immediately marks `abstained` with **`0%` collateral damage** to Org B's existing knowledge.

### Pillar 3 — Adversarial Auto-Falsifier & Governed Self-Evolution (`evolution_eligible`)
- An independent `AdversarialLawMutator` probes every active `M5` principle with synthetic counter-law, bag-of-words-identical causal inversion, and symptom-drift attacks, producing a calibrated **immunity score**.
- Any exposed boundary defect (e.g., missing `excluded_if` clause against an inverted cue) generates a child revision (`v(k+1)`) entering the `§7` append-only registry strictly at `posthoc_motivated` — achieving governed self-evolution under `proposer_id != acceptor_id`.

---

## 3. Verified Offline Prototype & Three-Curve Benchmark

Implemented in `src/resonance_world/experimental_runtime/immune_mesh_prototype.py` and runnable via `scripts/demo_immune_mesh.py`:

- **Three-Curve Comparison (`run_self_amortizing_mesh_simulation`):** Compares `ALL_CLOUD_FRONTIER`, `ALL_LOCAL_STATIC`, and `RESONANCE_IMMUNE_MESH` across multi-wave operational streams containing unseen `G2` transfer, routine repeats, same-alias symptom-drift traps, and a mid-stream regime shift.
- **Cross-Org Vaccine Proof (`export_m5_vaccine_pack` + `ShadowCourtImporter`):** Verifies zero private leakage on export, safe promotion on law-compatible Org B, and zero-collateral rejection on counter-law Org B.
- **Adversarial Immunity Audit (`run_adversarial_m5_audit`):** Proves missing `excluded_if` vulnerabilities are caught automatically and routed into governed `posthoc_motivated` child revisions rather than silent in-place mutation.
