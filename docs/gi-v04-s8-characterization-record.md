# GI-v0.4 Pre-Campaign Model Sampling Characterization Record (§8)

- **Plan ID:** `gi-v04-confirmatory-campaign-202706`
- **Frozen Plan SHA-256:** `b83c60f8d0b8045036cf9a99048fab6ec87fc98aae3c4f5d579916f78dc911fb`
- **Frozen Execution Code Commit:** `154a6e29a016a58e731e5295b680cccf3e2f0771`
- **Preregistration Freeze Commit:** `8c9a48f` (`feature/gi-v04-confirmatory-prereg`, pushed externally prior to execution)
- **Execution Date (UTC):** `2026-12-28` (`7m 7s` serial wall-clock across both models, `$0.00` cloud spend)
- **Characterization Seed:** `20270499` (strictly disjoint from confirmatory holdout seeds `20270601..20270612`)
- **Governance Basis:** `docs/mechanism-governance-v0.1.md` §8 (`12` canonical GI-v0.4 prompts × `5` replicates = `60` calls/model, `120` total)

## 1. Mandatory §8 Sampling Metrics (`temperature=0.0`, `max_tokens=64`, `disable_thinking=True`)

| Model | Calls | `valid_contract_rate` | `action_output_entropy` (within-prompt) | Marginal Action Entropy (bits) | `unique_response_rate` | `repeat_response_rate` | `between_replicate_variance` |
|---|---:|---:|---:|---:|---:|---:|---:|
| `gemma-4-12b-it` | `60` | **`1.0000`** (`60/60`, `0` malformed) | **`0.0`** | `1.784159` | `0.2000` (`1/5`) | `0.8000` (`4/5`) | **`0.0`** (`[0.75]*5`) |
| `qwen3-14b` | `60` | **`1.0000`** (`60/60`, `0` malformed) | **`0.0`** | `1.554585` | `0.2000` (`1/5`) | `0.8000` (`4/5`) | **`0.0`** (`[0.4167]*5`) |

## 2. Operational & Transport Observations

- **Zero contract failures or reasoning-tag leakage:** Mean output length was `5.2` tokens (`gemma-4-12b-it`) and `5.0` tokens (`qwen3-14b`), with `0/120` malformed responses.
- **Steady-state throughput:** `0.846 s/call` (`gemma-4-12b-it`, initial load `92.8 s`) and `2.783 s/call` (`qwen3-14b`, automatic JIT model swap `119.3 s` on a single `12 GB VRAM` GPU).
- **Exclusive GPU lane requirement:** A subsequent exploratory launch outside the host GPU queue broker was preempted by an external `lms-cli unloadModel` call at `52m 48s` before completing `track_a_gemma4_normal`; the partial directory was discarded unexamined (zero interim peeking), and confirmatory execution should be dispatched through the host's exclusive `gpu` lane so no concurrent job unloads an active model mid-run.

## 3. External Custody Anchors (Dual-Archived & Clean-Room `python -B` Verified)

Both §8 custody bundles passed `verify_custody_checksum_manifest`, dual-archiving (`artifacts/archives/` + independent off-workspace secondary custody archive per `docs/gi-v04-custody-and-restore-policy.md §2.4`), and isolated `python -B` clean-room restoration (`verified = true`, `bundle_sha256_matched = true`, `legacy_telemetry_events = 0`):

| Archive Filename | `bundle_sha256` | `archive_sha256` | Secondary Archive Verified | Clean-Room `python -B` Restore |
|---|---|---|---|---|
| `s8_characterization_gemma4.tar.gz` | `b07ee64731ce067e3499e18b67b6ab7869b4c53f490fe21b1f36b7e1b759f118` | `98f58776505b08aa6a2ef683e57ca9aceae371674c1205178314c61932885631` | `true` | `verified` |
| `s8_characterization_qwen3.tar.gz` | `95c14787d115ddecb5b0e8826394a04edc9e4d32c5a52d168c429e0aabf8aa92` | `36b1186d52ea836a6aee5093f527b007d3d9c7a1f343ae956f69fc0057df4fc8` | `true` | `verified` |
