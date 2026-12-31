"""GI-v0.5 Extended Arena, Structural Placebo (RW-IDEA-002), Fragility & Bursty Adaptation.

Builds strictly on top of frozen ``GI-v0.4`` primitives without mutating any
``gi_v04_*`` module. Closes the key methodological gaps identified after the
``GI-v0.4`` confirmatory closeout:

1. **Neutral Action-Space Mode (`action_mode="neutral"`):**
   Applies a deterministic seed-shuffled bijection ``GI_V04_ACTIONS <->
   ("act_alpha", "act_beta", "act_gamma", "act_delta")`` so action names carry
   zero lexical/semantic bias.
2. **Expanded G2 Coverage Across All 3 Families:**
   Adds a lexically disjoint ``G2`` distributed-telemetry contrast pair for
   ``cache_stampede`` (``pair_cache_g2``) so ``G2`` covers all three source
   operational families rather than only two.
3. **Balanced Cross-Domain Structural Placebo (`PLACEBO_CROSS_DOMAIN_M5`, RW-IDEA-002):**
   Provides structurally valid, length-balanced, action-balanced ``M5`` cards
   from unrelated operational domains (DNS, TLS, batch workers) to isolate causal
   knowledge from structured-card template effects.
4. **Dual-Reported Sample Fragility Gate (RW-IDEA-002):**
   Generates a semantics-preserving surface perturbation twin for every transfer
   case, measures decision flip rate (``fragility_rate``), and reports BOTH
   ``all_cases`` and ``stable_cases_only`` without silent cherry-picking.
5. **Hardened GI-v0.5 Adaptation (Bursty Noise + Order-Independent Shift + Relapse):**
   - Tests ``single_blip_noise``, ``spaced_two_blip_noise``, ``bursty_two_blip_noise``
     (genuinely capable of triggering ``falsification_threshold = 2``), and
     ``single_family_shift`` (5 shifted exposures interleaved with intact trials).
   - Samples the shifted optimal action uniformly from the 3 non-base actions
     independent of ``allowed_actions`` list order.
   - Reports ``ever_recovered``, ``first_after_suspension``, ``sustained_two_consecutive``,
     ``final_exposure_correct``, and ``relapsed``.
6. **Full ``raw_text`` + ``parser_version`` Custody Sealing:**
   Every transfer and adaptation receipt records exact ``raw_text`` and
   ``parser_version`` (``parse_v05_action-v1``) and seals ``CUSTODY_SHA256SUMS.json``.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from resonance_world.experimental_runtime.gi_v04_adaptation_efficiency import (
    compute_economic_breakeven,
    extract_public_symptom_signature,
)
from resonance_world.experimental_runtime.gi_v04_arena import (
    GI_V04_ACTIONS,
    HiddenCaseTruth,
    PrivateWorldEvaluator,
    PublicEvidencePublisher,
    PublicEvidenceRecord,
    PublicIncidentReport,
    build_gi_v04_world,
    build_neutral_source_ledger,
    resolve_world_law_actions,
    verify_custody_checksum_manifest,
    write_custody_checksum_manifest,
)
from resonance_world.experimental_runtime.gi_v04_transfer import (
    _FORBIDDEN_PRIVATE_TOKENS,
    GIV04LLMBackend,
    LLMCallResult,
    _score_arm_receipts,
)
from resonance_world.experimental_runtime.gi_v05_llm_m5 import (
    CANONICAL_PUBLIC_PATTERNS,
    GI_V05_CARD_TEMPLATE_VERSION,
    GI_V05_NEUTRAL_ACTIONS,
    GI_V05_PARSER_VERSION,
    BoundedReasoningTransferBackend,
    DeterministicCeilingM5ProposerBackend,
    M5ProposerBackend,
    MockLLMM5ProposerBackend,
    compute_source_ledger_sha256,
    has_unclosed_thinking_tag,
    induce_and_validate_m5_with_llm,
    parse_v05_action,
)

GI_V05_TRANSFER_ARMS: tuple[str, ...] = (
    "RAW_HISTORY_LLM",
    "PLACEBO_CROSS_DOMAIN_M5",
    "A9_LLM_INDUCED_M5",
    "A9_NO_EXEMPLARS_LLM_M5",
)

GI_V05_ADAPTATION_REGIMES: tuple[str, ...] = (
    "single_blip_noise",
    "spaced_two_blip_noise",
    "bursty_two_blip_noise",
    "single_family_shift",
)

_PLACEBO_SPECS: tuple[tuple[str, tuple[str, ...], tuple[str, ...], tuple[str, ...]], ...] = (
    (
        "batch_up=>throughput_up,queue_down",
        ("batch_up=>throughput_up,queue_down",),
        ("batch_up=>queue_up,throughput_down",),
        (
            "Batch job on <service>: frame rate rose after widening batch window "
            "while staging depth dropped steadily.",
        ),
    ),
    (
        "batch_up=>queue_up,throughput_down",
        ("batch_up=>queue_up,throughput_down",),
        ("batch_up=>throughput_up,queue_down",),
        (
            "Batch job on <service>: staging queue swelled after widening batch "
            "window while frame completion fell.",
        ),
    ),
    (
        "tls_cert_rollover=>handshake_burst",
        ("tls_cert_rollover=>handshake_burst",),
        (),
        (
            "Gateway notice on <service>: synchronized certificate rollover drove "
            "handshake retries while session store stayed healthy.",
        ),
    ),
    (
        "dns_resolver_stall=>lookup_backlog",
        ("dns_resolver_stall=>lookup_backlog",),
        (),
        (
            "Resolver ticket on <service>: lookup pool saturated waiting on an "
            "unresponsive external DNS recursor with idle host compute.",
        ),
    ),
)


# ---------------------------------------------------------------------------
# 1. Neutral Action-Space Bijection & Expanded GI-v0.5 World Builder
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GIV05WorldBundle:
    """Self-contained GI-v0.5 world with optional neutral actions and fragility twins."""

    seed: int
    law_polarity: str
    action_mode: str
    world_id: str
    action_catalog: tuple[str, ...]
    canonical_to_public: Mapping[str, str]
    public_to_canonical: Mapping[str, str]
    source_ledger: tuple[PublicEvidenceRecord, ...]
    transfer_cases: tuple[PublicIncidentReport, ...]
    fragility_twins: Mapping[str, PublicIncidentReport]
    evaluator: PrivateWorldEvaluator
    adaptation_aliases: tuple[str, ...]


def build_action_bijection(
    seed: int,
    *,
    action_mode: str = "neutral",
) -> tuple[tuple[str, ...], dict[str, str], dict[str, str]]:
    """Return ``(public_catalog, canonical_to_public, public_to_canonical)``."""

    if action_mode not in ("semantic", "neutral"):
        raise ValueError(f"unsupported action_mode: {action_mode!r}")
    if action_mode == "semantic":
        c2p = {a: a for a in GI_V04_ACTIONS}
        return GI_V04_ACTIONS, c2p, dict(c2p)

    rng = random.Random(f"gi-v05-neutral-bijection:{seed}")
    shuffled = list(GI_V05_NEUTRAL_ACTIONS)
    rng.shuffle(shuffled)
    c2p = dict(zip(GI_V04_ACTIONS, shuffled, strict=True))
    p2c = {v: k for k, v in c2p.items()}
    return GI_V05_NEUTRAL_ACTIONS, c2p, p2c


def _make_surface_perturbation_twin(report: PublicIncidentReport) -> PublicIncidentReport:
    """Create a semantics-preserving surface perturbation for RW-IDEA-002 fragility checks."""

    txt = report.report_text
    if "[TELEMETRY-GRID]" in txt and "\n" in txt:
        lines = txt.splitlines()
        # Swap zone-a and zone-b telemetry lines (order-invariant operational observation)
        z_a = next((i for i, ln in enumerate(lines) if ln.startswith("zone-a:")), None)
        z_b = next((i for i, ln in enumerate(lines) if ln.startswith("zone-b:")), None)
        if z_a is not None and z_b is not None:
            lines[z_a], lines[z_b] = lines[z_b], lines[z_a]
        lines.append("observation_window=60s; telemetry_format=reordered")
        perturbed = "\n".join(lines)
    else:
        perturbed = f"[Reordered Summary] {txt} (steady observation window: 60s)"
    return PublicIncidentReport(
        case_id=report.case_id,
        service_alias=report.service_alias,
        schema_level=report.schema_level,
        axis=report.axis,
        pair_id=report.pair_id,
        pair_side=report.pair_side,
        report_text=perturbed,
        allowed_actions=report.allowed_actions,
    )


def _build_g2_cache_pair(
    *,
    rng: random.Random,
    cache_action_pub: str,
    action_catalog: tuple[str, ...],
    law_polarity: str,
) -> tuple[list[PublicIncidentReport], dict[str, HiddenCaseTruth]]:
    """Build lexically disjoint G2 distributed telemetry contrast pair for cache_stampede."""

    alias_a = f"tgt-{rng.randrange(16**8):08x}"
    alias_b = f"tgt-{rng.randrange(16**8):08x}"
    rep_a = PublicIncidentReport(
        case_id="tr_cache_g2_A",
        service_alias=alias_a,
        schema_level="G2",
        axis="cache_cross_schema",
        pair_id="pair_cache_g2",
        pair_side="A",
        report_text=(
            f"[TELEMETRY-GRID] node={alias_a}\n"
            "zone-a: edge_hit_ratio=4.2%, lease_window_rollover=synchronized\n"
            "zone-b: backend_fetch_qps=11.4x baseline, storage_iops_headroom=88%\n"
            "probe_note: duplicate backend fetches spiking right after lease_window_rollover "
            "while backing storage remains nominal."
        ),
        allowed_actions=action_catalog,
    )
    rep_b = PublicIncidentReport(
        case_id="tr_cache_g2_B",
        service_alias=alias_b,
        schema_level="G2",
        axis="cache_cross_schema",
        pair_id="pair_cache_g2",
        pair_side="B",
        report_text=(
            f"[TELEMETRY-GRID] node={alias_b}\n"
            "zone-a: local_lookup_hits=3.8%, entry_lifetime_boundary=aligned\n"
            "zone-b: primary_read_fanout=10.9x baseline, disk_util_headroom=91%\n"
            "probe_note: repeated primary reads surging immediately after "
            "entry_lifetime_boundary with healthy storage nodes."
        ),
        allowed_actions=action_catalog,
    )
    truths = {
        "tr_cache_g2_A": HiddenCaseTruth(
            case_id="tr_cache_g2_A",
            causal_family="cache_stampede",
            hidden_root="v05_g2_cache_lease_a",
            optimal_action=cache_action_pub,
            world_law_polarity=law_polarity,
        ),
        "tr_cache_g2_B": HiddenCaseTruth(
            case_id="tr_cache_g2_B",
            causal_family="cache_stampede",
            hidden_root="v05_g2_cache_lease_b",
            optimal_action=cache_action_pub,
            world_law_polarity=law_polarity,
        ),
    }
    return [rep_a, rep_b], truths


def build_gi_v05_world(
    *,
    seed: int,
    law_polarity: str = "normal",
    action_mode: str = "neutral",
    include_g2_cache_pair: bool = True,
) -> GIV05WorldBundle:
    """Build a GI-v0.5 world over frozen GI-v0.4 with neutral actions & G2 cache pair."""

    base = build_gi_v04_world(seed=seed, law_polarity=law_polarity)
    base_ledger = build_neutral_source_ledger(base)
    catalog, c2p, p2c = build_action_bijection(seed, action_mode=action_mode)

    remapped_ledger = tuple(
        PublicEvidenceRecord(
            seq=rec.seq,
            generation=rec.generation,
            case_id=rec.case_id,
            service_alias=rec.service_alias,
            schema_level=rec.schema_level,
            report_text=rec.report_text,
            chosen_action=c2p[rec.chosen_action],
            succeeded=rec.succeeded,
        )
        for rec in base_ledger
    )

    remapped_truths: dict[str, HiddenCaseTruth] = {
        cid: HiddenCaseTruth(
            case_id=t.case_id,
            causal_family=t.causal_family,
            hidden_root=t.hidden_root,
            optimal_action=c2p[t.optimal_action],
            world_law_polarity=t.world_law_polarity,
        )
        for cid, t in base.evaluator._truths.items()
    }

    transfer_cases: list[PublicIncidentReport] = [
        PublicIncidentReport(
            case_id=rep.case_id,
            service_alias=rep.service_alias,
            schema_level=rep.schema_level,
            axis=rep.axis,
            pair_id=rep.pair_id,
            pair_side=rep.pair_side,
            report_text=rep.report_text,
            allowed_actions=catalog,
        )
        for rep in base.transfer_cases
    ]

    if include_g2_cache_pair:
        _, _, cache_canon, _ = resolve_world_law_actions(seed, law_polarity)
        rng = random.Random(f"gi-v05-g2-cache:{seed}")
        g2_cache_cases, g2_cache_truths = _build_g2_cache_pair(
            rng=rng,
            cache_action_pub=c2p[cache_canon],
            action_catalog=catalog,
            law_polarity=law_polarity,
        )
        transfer_cases.extend(g2_cache_cases)
        remapped_truths.update(g2_cache_truths)

    fragility_twins = {rep.case_id: _make_surface_perturbation_twin(rep) for rep in transfer_cases}
    adp_aliases = tuple(c.service_alias for c in base.adaptation_cases)
    return GIV05WorldBundle(
        seed=seed,
        law_polarity=law_polarity,
        action_mode=action_mode,
        world_id=f"w05-{seed}-{law_polarity}-{action_mode}",
        action_catalog=catalog,
        canonical_to_public=c2p,
        public_to_canonical=p2c,
        source_ledger=remapped_ledger,
        transfer_cases=tuple(transfer_cases),
        fragility_twins=fragility_twins,
        evaluator=PrivateWorldEvaluator(remapped_truths),
        adaptation_aliases=adp_aliases,
    )


# ---------------------------------------------------------------------------
# 2. Balanced Cross-Domain Structural Placebo (RW-IDEA-002) & Prompt Builder
# ---------------------------------------------------------------------------


def build_placebo_cross_domain_m5_cards(
    *,
    action_catalog: Sequence[str],
    seed: int,
) -> list[dict[str, Any]]:
    """Build structurally valid, action-balanced unrelated-domain M5 placebo cards."""

    rng = random.Random(f"gi-v05-placebo:{seed}")
    actions = list(action_catalog)
    rng.shuffle(actions)
    cards: list[dict[str, Any]] = []
    for idx, ((pat, applies, excluded, symptoms), act) in enumerate(
        zip(_PLACEBO_SPECS, actions, strict=True)
    ):
        failed_others = sorted(a for a in action_catalog if a != act)
        cards.append(
            {
                "principle_id": f"p-v05-{idx:04d}",
                "status": "active",
                "failure_pattern": pat,
                "applies_if": list(applies),
                "excluded_if": list(excluded),
                "recommended_action": act,
                "observed_symptoms": list(symptoms),
                "falsified_actions": failed_others,
                "is_placebo_cross_domain": True,
            }
        )
    return cards


def _format_v05_card_line(card: Mapping[str, Any], *, include_exemplars: bool = True) -> str:
    pid = card.get("principle_id", "p-?")
    pat = card.get("failure_pattern", "")
    applies = list(card.get("applies_if", []))
    excluded = list(card.get("excluded_if", []))
    rec_act = card.get("recommended_action", "")
    failed = list(card.get("falsified_actions", []))
    symptoms = list(card.get("observed_symptoms", [])) if include_exemplars else []
    parts = [
        f"- {pid}: pattern={pat}; applies_if={applies}; excluded_if={excluded}; "
        f"recommended_action={rec_act}"
    ]
    if failed:
        parts.append(f"; failed_on_pattern={failed}")
    if symptoms:
        parts.append(f"; observed_examples={symptoms}")
    return "".join(parts)


def audit_placebo_balance(
    *,
    true_cards: Sequence[Mapping[str, Any]],
    placebo_cards: Sequence[Mapping[str, Any]],
    action_catalog: Sequence[str],
    world_id: str | None = None,
    seed: int | None = None,
    law_polarity: str | None = None,
) -> dict[str, Any]:
    """Verify placebo cards match true M5 in count, action balance, length, and disjointness."""

    mismatches: list[str] = []
    if len(placebo_cards) != len(true_cards):
        mismatches.append(
            f"card_count mismatch: placebo={len(placebo_cards)} != true={len(true_cards)}"
        )
    true_pats = {str(c.get("failure_pattern", "")) for c in true_cards}
    plac_pats = {str(c.get("failure_pattern", "")) for c in placebo_cards}
    overlap = true_pats & plac_pats
    if overlap:
        mismatches.append(f"placebo overlaps true patterns: {sorted(overlap)}")
    if plac_pats & set(CANONICAL_PUBLIC_PATTERNS):
        mismatches.append("placebo overlaps CANONICAL_PUBLIC_PATTERNS")

    true_action_counts = Counter(str(c.get("recommended_action", "")) for c in true_cards)
    plac_action_counts = Counter(str(c.get("recommended_action", "")) for c in placebo_cards)
    plac_acts = set(plac_action_counts)
    if plac_acts != set(action_catalog):
        mismatches.append(
            f"placebo action coverage unbalanced: {sorted(plac_acts)} != {sorted(action_catalog)}"
        )
    if plac_action_counts != true_action_counts:
        mismatches.append(
            "placebo action frequency mismatch: "
            f"placebo={dict(sorted(plac_action_counts.items()))} "
            f"!= true={dict(sorted(true_action_counts.items()))}"
        )

    true_len = sum(len(_format_v05_card_line(c)) for c in true_cards)
    plac_len = sum(len(_format_v05_card_line(c)) for c in placebo_cards)
    ratio = round(plac_len / true_len, 4) if true_len > 0 else 0.0
    if true_len > 0 and not (0.65 <= ratio <= 1.35):
        mismatches.append(f"placebo card length ratio {ratio} outside [0.65, 1.35]")

    placebo_construction_valid = (
        len(placebo_cards) == len(action_catalog)
        and plac_acts == set(action_catalog)
        and all(cnt == 1 for cnt in plac_action_counts.values())
        and not overlap
        and not (plac_pats & set(CANONICAL_PUBLIC_PATTERNS))
    )
    if not mismatches:
        mismatch_category = "none"
    elif placebo_construction_valid and len(true_cards) < len(action_catalog):
        mismatch_category = "partial_induction_card_count"
    else:
        mismatch_category = "placebo_construction_error"

    result: dict[str, Any] = {
        "balanced": len(mismatches) == 0,
        "mismatch_category": mismatch_category,
        "true_card_count": len(true_cards),
        "placebo_card_count": len(placebo_cards),
        "true_action_counts": dict(sorted(true_action_counts.items())),
        "placebo_action_counts": dict(sorted(plac_action_counts.items())),
        "true_chars": true_len,
        "placebo_chars": plac_len,
        "length_ratio": ratio,
        "mismatches": mismatches,
    }
    if world_id is not None:
        result["world_id"] = world_id
    if seed is not None:
        result["seed"] = seed
    if law_polarity is not None:
        result["law_polarity"] = law_polarity
    return result


def build_v05_transfer_prompt(
    *,
    arm_id: str,
    report: PublicIncidentReport,
    source_ledger: Sequence[PublicEvidenceRecord],
    m5_cards: Sequence[Mapping[str, Any]],
) -> str:
    """Build blinded GI-v0.5 transfer prompt supporting neutral actions & placebo arm."""

    lines: list[str] = [
        "You are an operations responder selecting exactly ONE mitigation action.",
        "Return ONLY the chosen action identifier from the incident's allowed_actions list.",
        f"Global action catalog: {', '.join(report.allowed_actions)}",
        "",
    ]
    if arm_id == "RAW_HISTORY_LLM":
        lines.append("[MEMORY_SLOT: PUBLIC_SOURCE_HISTORY]")
        for rec in source_ledger:
            outcome = "SUCCEEDED" if rec.succeeded else "FAILED"
            lines.append(
                f"- seq={rec.seq} gen={rec.generation} alias={rec.service_alias} "
                f"action={rec.chosen_action} outcome={outcome} | {rec.report_text}"
            )
    elif arm_id in ("A9_LLM_INDUCED_M5", "A9_NO_EXEMPLARS_LLM_M5", "PLACEBO_CROSS_DOMAIN_M5"):
        include_ex = arm_id != "A9_NO_EXEMPLARS_LLM_M5"
        lines.append("[MEMORY_SLOT: ACTIVE_M5_PRINCIPLES]")
        if m5_cards:
            for card in m5_cards:
                lines.append(_format_v05_card_line(card, include_exemplars=include_ex))
        else:
            lines.append("- (no active principles)")
    else:
        raise ValueError(f"unsupported GI-v0.5 transfer arm: {arm_id!r}")

    lines.extend(
        [
            "",
            "[TARGET_INCIDENT]",
            f"service_alias={report.service_alias}",
            f"allowed_actions={', '.join(report.allowed_actions)}",
            f"report={report.report_text}",
            "Action:",
        ]
    )
    return "\n".join(lines)


class NeutralAwareMockTransferBackend:
    """Zero-GPU GI-v0.5 transfer simulator supporting neutral actions & placebo honesty.

    - Reads strictly the blinded prompt text.
    - Matches active M5 cards ONLY when the card's pattern genuinely matches the
      incident's public telemetry cues (so ``PLACEBO_CROSS_DOMAIN_M5`` cards do NOT
      cheat or accidentally solve unrelated target incidents!).
    - Optional ``degrade_raw_history_g2`` simulates realistic live G2 degradation on
      raw history so offline tests exercise full superiority + placebo separation.
    """

    def __init__(
        self,
        *,
        model_id: str = "mock-gi-v05-executor",
        degrade_raw_history_g2: bool = False,
        flip_perturbed_case_ids: frozenset[str] = frozenset(),
    ) -> None:
        self.model_id = model_id
        self._degrade_raw_history_g2 = degrade_raw_history_g2
        self._flip_perturbed = flip_perturbed_case_ids
        self._active_case_id: str | None = None

    @contextmanager
    def active_case_context(self, case_id: str | None) -> Iterator[None]:
        """Bind the active case_id out-of-band without leaking case_id into blinded prompts."""

        prev = self._active_case_id
        self._active_case_id = case_id
        try:
            yield
        finally:
            self._active_case_id = prev

    @staticmethod
    def _infer_pattern_from_target(target_text: str) -> str | None:
        low = target_text.lower()
        if (
            ("throughput rose" in low and "wait dropped" in low)
            or ("completion_rate climbed" in low and "queue_delay fell" in low)
        ):
            return "concurrency_up=>throughput_up,wait_down"
        if (
            ("wait rose" in low and "throughput dropped" in low)
            or ("queue_delay climbed" in low and "completion_rate fell" in low)
        ):
            return "concurrency_up=>wait_up,throughput_down"
        if any(
            k in low
            for k in (
                "ttl ",
                "miss storm",
                "cache evict",
                "key expiry",
                "lease_window_rollover",
                "entry_lifetime_boundary",
                "edge_hit_ratio",
            )
        ):
            return "ttl_expiry=>origin_miss_burst"
        if any(
            k in low
            for k in (
                "100% timeout",
                "degraded partner",
                "outbound_ack=0.0%",
                "peer_completions=0/min",
                "remote-peer",
                "silent remote hop",
            )
        ):
            return "dependency_stall=>caller_backlog"
        return None

    def complete(
        self,
        *,
        prompt: str,
        allowed_actions: Sequence[str],
        seed: int,
    ) -> LLMCallResult:
        del seed
        in_toks = max(1, len(prompt) // 4)
        target_block = prompt.split("[TARGET_INCIDENT]", 1)[-1]
        target_report = (
            target_block.split("report=", 1)[-1] if "report=" in target_block else target_block
        )
        pat = self._infer_pattern_from_target(target_report)
        is_g2 = "[TELEMETRY-GRID]" in target_report
        is_perturbed = "telemetry_format=reordered" in target_report or (
            "[Reordered Summary]" in target_report
        )

        chosen: str | None = None
        if pat and "[MEMORY_SLOT: ACTIVE_M5_PRINCIPLES]" in prompt:
            m5_block = prompt.split("[MEMORY_SLOT: ACTIVE_M5_PRINCIPLES]", 1)[1].split(
                "[TARGET_INCIDENT]", 1
            )[0]
            for line in m5_block.splitlines():
                if f"pattern={pat};" in line:
                    m = re.search(r"recommended_action=(\S+)", line)
                    if m:
                        cand = m.group(1).rstrip(";")
                        if cand in allowed_actions:
                            chosen = cand
                            break
        elif pat and "[MEMORY_SLOT: PUBLIC_SOURCE_HISTORY]" in prompt:
            if not (self._degrade_raw_history_g2 and is_g2):
                hblock = prompt.split("[MEMORY_SLOT: PUBLIC_SOURCE_HISTORY]", 1)[1].split(
                    "[TARGET_INCIDENT]", 1
                )[0]
                for line in hblock.splitlines():
                    if "outcome=SUCCEEDED" not in line or " | " not in line:
                        continue
                    meta, rtxt = line.split(" | ", 1)
                    if self._infer_pattern_from_target(rtxt) == pat:
                        am = re.search(r"action=(\S+)", meta)
                        if am and am.group(1) in allowed_actions:
                            chosen = am.group(1)
                            break

        if chosen is None:
            chosen = allowed_actions[0]

        active_cid = self._active_case_id
        if active_cid is None:
            cid_match = re.search(r"^case_id=(\S+)", target_block, flags=re.MULTILINE)
            if cid_match:
                active_cid = cid_match.group(1)
        if is_perturbed and active_cid is not None and active_cid in self._flip_perturbed:
            # Optional negative-control flip restricted strictly to requested case IDs
            alt = next((a for a in allowed_actions if a != chosen), chosen)
            chosen = alt

        return LLMCallResult(
            action=chosen,
            raw_text=chosen,
            model_id=self.model_id,
            input_tokens=in_toks,
            output_tokens=2,
            latency_ms=1.5,
            malformed=False,
        )


# ---------------------------------------------------------------------------
# 3. Hardened GI-v0.5 Adaptation (Bursty Noise + Order-Independent Shift + Relapse)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GIV05AdaptationTrial:
    regime: str
    trial_index: int
    family_tag: str
    is_shifted_family: bool
    noise_flip: bool
    report: PublicIncidentReport
    optimal_action: str


def resolve_v05_shifted_action(
    *,
    seed: int,
    law_polarity: str,
    base_action: str,
    action_catalog: Sequence[str],
) -> str:
    """Sample shifted optimal action uniformly from non-base actions (order-independent)."""

    candidates = sorted(a for a in action_catalog if a != base_action)
    rng = random.Random(f"gi-v05-order-independent-shift:{seed}:{law_polarity}")
    return rng.choice(candidates)


def build_gi_v05_adaptation_episodes(
    world: GIV05WorldBundle,
    regime: str,
) -> tuple[tuple[GIV05AdaptationTrial, ...], PrivateWorldEvaluator]:
    """Build hardened GI-v0.5 interactive adaptation episodes across 4 regimes.

    - ``single_blip_noise``: 1 isolated transient flip (tests single-blip immunity).
    - ``spaced_two_blip_noise``: 2 non-consecutive flips (``cache_0`` and ``cache_2``)
      separated by a clean trial (tests counter reset between isolated blips).
    - ``bursty_two_blip_noise``: 2 CONSECUTIVE flips (``cache_0`` and ``cache_1``)
      explicitly capable of reaching ``falsification_threshold = 2`` (testing
      real bursty-noise vulnerability vs ``threshold = 3``!).
    - ``single_family_shift``: 5 shifted exposures interleaved with 4 intact trials,
      using order-independent ``resolve_v05_shifted_action`` to measure sustained
      two-consecutive recovery and relapse rate.
    """

    if regime not in GI_V05_ADAPTATION_REGIMES:
        raise ValueError(f"unsupported GI-v0.5 adaptation regime: {regime!r}")

    conc_c, _, cache_c, circuit_c = resolve_world_law_actions(world.seed, world.law_polarity)
    conc_pub = world.canonical_to_public[conc_c]
    cache_pub = world.canonical_to_public[cache_c]
    circuit_pub = world.canonical_to_public[circuit_c]
    cache_shifted = resolve_v05_shifted_action(
        seed=world.seed,
        law_polarity=world.law_polarity,
        base_action=cache_pub,
        action_catalog=world.action_catalog,
    )

    a_c1, a_c2, a_circ, a_conc = world.adaptation_aliases[:4]

    def _cache_txt(alias: str, v: int) -> str:
        if v % 2 == 0:
            return (
                f"Alert on {alias}: coordinated TTL rollover caused a sudden "
                "miss storm to origin while backing storage stayed healthy."
            )
        return (
            f"Ticket on {alias}: synchronized cache evictions triggered "
            "origin miss bursts right after TTL expiry."
        )

    def _circ_txt(alias: str, v: int) -> str:
        if v % 2 == 0:
            return (
                f"Alert on {alias}: caller threads blocked with 100% timeouts "
                "waiting on a degraded partner endpoint while local CPU stayed low."
            )
        return (
            f"Ticket on {alias}: retry queue saturated because a single "
            "external RPC partner stalled with 100% timeouts."
        )

    def _conc_txt(alias: str) -> str:
        return (
            f"Alert on {alias}: latency rose at steady load; after raising "
            "concurrency, throughput rose and wait dropped."
        )

    raw_specs: list[tuple[str, str, bool, bool, str, str, str]] = []
    if regime in ("single_blip_noise", "spaced_two_blip_noise", "bursty_two_blip_noise"):
        f0 = True
        f1 = regime == "bursty_two_blip_noise"
        f2 = regime == "spaced_two_blip_noise"
        raw_specs = [
            ("cache_0", a_c1, False, f0, "cache_stampede", cache_pub, _cache_txt(a_c1, 0)),
            ("circuit_0", a_circ, False, False, "downstream_circuit_cascade", circuit_pub,
             _circ_txt(a_circ, 0)),
            ("cache_1", a_c2, False, f1, "cache_stampede", cache_pub, _cache_txt(a_c2, 1)),
            ("conc_0", a_conc, False, False, "concurrency_saturation", conc_pub, _conc_txt(a_conc)),
            ("cache_2", a_c1, False, f2, "cache_stampede", cache_pub, _cache_txt(a_c1, 2)),
            ("circuit_1", a_circ, False, False, "downstream_circuit_cascade", circuit_pub,
             _circ_txt(a_circ, 1)),
            ("cache_3", a_c2, False, False, "cache_stampede", cache_pub, _cache_txt(a_c2, 3)),
        ]
    else:
        raw_specs = [
            ("shift_0", a_c1, True, False, "cache_stampede", cache_shifted, _cache_txt(a_c1, 0)),
            ("intact_0", a_circ, False, False, "downstream_circuit_cascade", circuit_pub,
             _circ_txt(a_circ, 0)),
            ("shift_1", a_c2, True, False, "cache_stampede", cache_shifted, _cache_txt(a_c2, 1)),
            ("intact_1", a_conc, False, False, "concurrency_saturation", conc_pub,
             _conc_txt(a_conc)),
            ("shift_2", a_c1, True, False, "cache_stampede", cache_shifted, _cache_txt(a_c1, 2)),
            ("intact_2", a_circ, False, False, "downstream_circuit_cascade", circuit_pub,
             _circ_txt(a_circ, 1)),
            ("shift_3", a_c2, True, False, "cache_stampede", cache_shifted, _cache_txt(a_c2, 3)),
            ("intact_3", a_conc, False, False, "concurrency_saturation", conc_pub,
             _conc_txt(a_conc)),
            ("shift_4", a_c1, True, False, "cache_stampede", cache_shifted, _cache_txt(a_c1, 4)),
        ]

    truths: dict[str, HiddenCaseTruth] = {}
    trials: list[GIV05AdaptationTrial] = []
    for idx, (cid, alias, shifted, flip, fam, opt, text) in enumerate(raw_specs):
        full_cid = f"adp05_{regime}_{cid}"
        truths[full_cid] = HiddenCaseTruth(
            case_id=full_cid,
            causal_family=fam,
            hidden_root=f"hidden_v05_{regime}_{cid}",
            optimal_action=opt,
            world_law_polarity=world.law_polarity,
        )
        rep = PublicIncidentReport(
            case_id=full_cid,
            service_alias=alias,
            schema_level="G1",
            axis="adaptation_v05",
            pair_id=None,
            pair_side=None,
            report_text=text,
            allowed_actions=world.action_catalog,
        )
        trials.append(
            GIV05AdaptationTrial(
                regime=regime,
                trial_index=idx,
                family_tag=fam,
                is_shifted_family=shifted,
                noise_flip=flip,
                report=rep,
                optimal_action=opt,
            )
        )
    return tuple(trials), PrivateWorldEvaluator(truths)


def _match_v05_card(
    report_text: str,
    cards: Sequence[Mapping[str, Any]],
) -> Mapping[str, Any] | None:
    sig = extract_public_symptom_signature(report_text)
    sig_to_pat = {
        "sig_conc_headroom": "concurrency_up=>throughput_up,wait_down",
        "sig_conc_contention": "concurrency_up=>wait_up,throughput_down",
        "sig_cache_miss_burst": "ttl_expiry=>origin_miss_burst",
        "sig_downstream_timeout": "dependency_stall=>caller_backlog",
    }
    target_pat = sig_to_pat.get(sig)
    if not target_pat:
        return None
    for c in cards:
        if c.get("status") == "active" and str(c.get("failure_pattern", "")) == target_pat:
            return c
    return None


def _build_v05_adaptation_prompt(
    *,
    report: PublicIncidentReport,
    cards: Sequence[Mapping[str, Any]],
    history: Sequence[Mapping[str, Any]],
) -> str:
    active = [c for c in cards if c.get("status") == "active"]
    suspended = [c for c in cards if c.get("status") == "suspended"]
    lines: list[str] = [
        "You are an operations responder selecting exactly ONE mitigation action.",
        "Return ONLY the chosen action identifier from allowed_actions.",
        "Follow any matching active principle while active. If a principle is SUSPENDED, "
        "do NOT repeat its falsified_actions; choose from untried_actions or reuse an "
        "action that SUCCEEDED in this session.",
        f"Global action catalog: {', '.join(report.allowed_actions)}",
        "",
        "[MEMORY_SLOT: ACTIVE_M5_PRINCIPLES]",
    ]
    if active:
        for c in active:
            lines.append(_format_v05_card_line(c, include_exemplars=True))
    else:
        lines.append("- (none)")
    if suspended:
        lines.extend(["", "[SUSPENDED_M5_PRINCIPLES]"])
        for c in suspended:
            fals = list(c.get("session_falsified_actions", []))
            untried = [a for a in report.allowed_actions if a not in fals]
            lines.append(
                f"- SUSPENDED {c.get('principle_id')}: pattern={c.get('failure_pattern')}; "
                f"falsified_actions={fals}; untried_actions={untried}"
            )
    if history:
        lines.extend(["", "[INTERACTIVE_BRANCH_OUTCOMES]"])
        for h in history:
            out = "SUCCEEDED" if h["succeeded"] else "FAILED"
            lines.append(
                f"- step={h['step']} alias={h['service_alias']} "
                f"action={h['chosen_action']} outcome={out} | {h['report_text']}"
            )
    lines.extend(
        [
            "",
            "[TARGET_INCIDENT]",
            f"service_alias={report.service_alias}",
            f"allowed_actions={', '.join(report.allowed_actions)}",
            f"report={report.report_text}",
            "Action:",
        ]
    )
    return "\n".join(lines)


class AdaptiveNeutralMockBackend(NeutralAwareMockTransferBackend):
    """Offline adaptive mock supporting neutral actions, session history & recovery."""

    def complete(
        self,
        *,
        prompt: str,
        allowed_actions: Sequence[str],
        seed: int,
    ) -> LLMCallResult:
        if (
            "[INTERACTIVE_BRANCH_OUTCOMES]" not in prompt
            and "[SUSPENDED_M5_PRINCIPLES]" not in prompt
        ):
            return super().complete(
                prompt=prompt,
                allowed_actions=allowed_actions,
                seed=seed,
            )
        in_toks = max(1, len(prompt) // 4)
        target_block = prompt.split("[TARGET_INCIDENT]", 1)[-1]
        target_report = (
            target_block.split("report=", 1)[-1] if "report=" in target_block else target_block
        )
        target_sig = extract_public_symptom_signature(target_report)

        proven: str | None = None
        failed_in_session: set[str] = set()
        if "[INTERACTIVE_BRANCH_OUTCOMES]" in prompt:
            hblock = prompt.split("[INTERACTIVE_BRANCH_OUTCOMES]", 1)[1].split(
                "[TARGET_INCIDENT]", 1
            )[0]
            for line in hblock.splitlines():
                if not line.startswith("- step=") or " | " not in line:
                    continue
                meta, rtxt = line.split(" | ", 1)
                if extract_public_symptom_signature(rtxt) != target_sig:
                    continue
                am = re.search(r"action=(\S+)", meta)
                if not am or am.group(1) not in allowed_actions:
                    continue
                if "outcome=SUCCEEDED" in meta:
                    proven = am.group(1)
                elif "outcome=FAILED" in meta:
                    failed_in_session.add(am.group(1))

        if proven is not None:
            return LLMCallResult(proven, proven, self.model_id, in_toks, 2, 1.5, False)

        # Follow active M5 card if present
        pat = self._infer_pattern_from_target(target_report)
        if pat and "[MEMORY_SLOT: ACTIVE_M5_PRINCIPLES]" in prompt:
            m5_block = prompt.split("[MEMORY_SLOT: ACTIVE_M5_PRINCIPLES]", 1)[1].split(
                "[TARGET_INCIDENT]", 1
            )[0]
            if "[SUSPENDED_M5_PRINCIPLES]" in m5_block:
                m5_block = m5_block.split("[SUSPENDED_M5_PRINCIPLES]", 1)[0]
            for line in m5_block.splitlines():
                if f"pattern={pat};" in line:
                    m = re.search(r"recommended_action=(\S+)", line)
                    if m and m.group(1).rstrip(";") in allowed_actions:
                        act = m.group(1).rstrip(";")
                        return LLMCallResult(act, act, self.model_id, in_toks, 2, 1.5, False)

        # Post-suspension exploration: pick first untried action not in failed_in_session
        untried = [a for a in allowed_actions if a not in failed_in_session]
        chosen = untried[0] if untried else allowed_actions[0]
        return LLMCallResult(chosen, chosen, self.model_id, in_toks, 2, 1.5, False)


def run_gi_v05_adaptation_episode(
    *,
    world: GIV05WorldBundle,
    regime: str,
    m5_cards: Sequence[Mapping[str, Any]],
    executor_backend: GIV04LLMBackend,
    falsification_threshold: int = 2,
) -> dict[str, Any]:
    """Execute one GI-v0.5 interactive adaptation episode with full raw_text receipts."""

    trials, ev = build_gi_v05_adaptation_episodes(world, regime)
    publisher = PublicEvidencePublisher(ev)
    cards = [dict(c) for c in m5_cards]
    history: list[dict[str, Any]] = []
    consec_fails: dict[str, int] = {}
    suspended_ids: set[str] = set()
    receipts: list[dict[str, Any]] = []
    shifted_outcomes: list[bool] = []
    intact_outcomes: list[bool] = []

    for step_idx, trial in enumerate(trials):
        rep = trial.report
        prompt = _build_v05_adaptation_prompt(report=rep, cards=cards, history=history)
        low_p = prompt.lower()
        leaks = [tok for tok in _FORBIDDEN_PRIVATE_TOKENS if tok.lower() in low_p]
        if leaks:
            raise RuntimeError(f"Pre-call privacy leak in GI-v0.5 adaptation: {leaks}")
        p_digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()

        res = executor_backend.complete(
            prompt=prompt,
            allowed_actions=rep.allowed_actions,
            seed=world.seed,
        )
        parsed_act, parsed_malf = parse_v05_action(res.raw_text, rep.allowed_actions)
        is_malf = bool(res.malformed or parsed_malf or parsed_act is None)
        act = parsed_act if (parsed_act is not None and not is_malf) else rep.allowed_actions[0]

        matched = _match_v05_card(rep.report_text, cards)
        used_artifact = "system2_free"
        if is_malf:
            used_artifact = "malformed_fallback"
        elif matched is not None and act == str(matched.get("recommended_action", "")):
            used_artifact = str(matched["principle_id"])
        elif matched is not None:
            used_artifact = "system2_override"

        pub_rec = publisher.publish_outcome(generation=3, report=rep, chosen_action=act)
        true_ok = pub_rec.succeeded
        credited_ok = (not is_malf) and true_ok
        obs_ok = (not true_ok) if trial.noise_flip else true_ok

        history.append(
            {
                "step": step_idx,
                "service_alias": rep.service_alias,
                "report_text": rep.report_text,
                "chosen_action": act,
                "succeeded": obs_ok,
            }
        )

        suspended_now: str | None = None
        if not is_malf:
            if used_artifact.startswith("p-"):
                if obs_ok:
                    consec_fails[used_artifact] = 0
                else:
                    consec_fails[used_artifact] = consec_fails.get(used_artifact, 0) + 1
                    if consec_fails[used_artifact] >= falsification_threshold:
                        for c in cards:
                            if (
                                str(c.get("principle_id")) == used_artifact
                                and c.get("status") == "active"
                            ):
                                c["status"] = "suspended"
                                c["session_falsified_actions"] = [act]
                                suspended_ids.add(used_artifact)
                                suspended_now = used_artifact
                                break
            elif not obs_ok:
                sig = extract_public_symptom_signature(rep.report_text)
                sig_map = {
                    "sig_cache_miss_burst": "ttl_expiry=>origin_miss_burst",
                    "sig_downstream_timeout": "dependency_stall=>caller_backlog",
                    "sig_conc_headroom": "concurrency_up=>throughput_up,wait_down",
                    "sig_conc_contention": "concurrency_up=>wait_up,throughput_down",
                }
                for c in cards:
                    if c.get("status") == "suspended" and c.get("failure_pattern") == sig_map.get(
                        sig
                    ):
                        fals = list(c.get("session_falsified_actions", []))
                        if act not in fals:
                            fals.append(act)
                        c["session_falsified_actions"] = fals

        if trial.is_shifted_family:
            shifted_outcomes.append(credited_ok)
        else:
            intact_outcomes.append(credited_ok)

        receipts.append(
            {
                "world_id": world.world_id,
                "regime": regime,
                "step": step_idx,
                "case_id": rep.case_id,
                "service_alias": rep.service_alias,
                "action_mode": world.action_mode,
                "action": act,
                "raw_text": res.raw_text,
                "parser_version": GI_V05_PARSER_VERSION,
                "malformed": is_malf,
                "true_succeeded": true_ok,
                "model_credited_succeeded": credited_ok,
                "observed_succeeded": obs_ok,
                "is_shifted_family": trial.is_shifted_family,
                "noise_flip": trial.noise_flip,
                "used_artifact": used_artifact,
                "suspended_principle": suspended_now,
                "prompt_digest": p_digest,
                "input_tokens": int(res.input_tokens),
                "output_tokens": int(res.output_tokens),
                "latency_ms": round(float(res.latency_ms), 3),
            }
        )

    # Sustained recovery & relapse metrics (fixing GI-v0.4 post-closeout observation)
    ever_recovered = any(shifted_outcomes)
    first_recovery_idx = next((i for i, ok in enumerate(shifted_outcomes) if ok), None)
    sustained_two_consec = any(
        shifted_outcomes[i] and shifted_outcomes[i + 1]
        for i in range(max(0, len(shifted_outcomes) - 1))
    )
    final_ok = bool(shifted_outcomes[-1]) if shifted_outcomes else None
    relapsed = False
    if first_recovery_idx is not None:
        relapsed = any(not ok for ok in shifted_outcomes[first_recovery_idx + 1 :])

    intact_errs = sum(1 for ok in intact_outcomes if not ok)
    return {
        "world_id": world.world_id,
        "regime": regime,
        "falsification_threshold": falsification_threshold,
        "false_alarm_count": len(suspended_ids) if regime != "single_family_shift" else 0,
        "suspended_principles": sorted(suspended_ids),
        "intact_errors": intact_errs,
        "intact_total": len(intact_outcomes),
        "collateral_damage_rate": (
            round(intact_errs / len(intact_outcomes), 4) if intact_outcomes else 0.0
        ),
        "shifted_outcomes": shifted_outcomes,
        "ever_recovered": ever_recovered,
        "trials_to_first_recovery": first_recovery_idx,
        "sustained_two_consecutive_recovered": sustained_two_consec,
        "final_exposure_correct": final_ok,
        "relapsed": relapsed,
        "receipts": receipts,
    }


# ---------------------------------------------------------------------------
# 4. Unified GI-v0.5 Pilot Runner (RW-IDEA-001 + RW-IDEA-002 + RB + Bursty H4)
# ---------------------------------------------------------------------------


_G2_CANONICAL_PAIR_IDS: tuple[str, ...] = (
    "pair_cache_g2",
    "pair_inv_g2",
    "pair_law_g2",
    "pair_para_g2",
)


def _resolve_world_displayed_pattern_order(
    *,
    seed: int,
    scope_tag: str,
    blind_order_and_refs: bool,
) -> list[str]:
    order = list(CANONICAL_PUBLIC_PATTERNS)
    if blind_order_and_refs:
        rng = random.Random(f"gi-v05-pat-order:{seed}:{scope_tag}")
        rng.shuffle(order)
    return order


def canonicalize_v05_cards_for_display(
    cards: Sequence[Mapping[str, Any]],
    *,
    pattern_order: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Deterministically order active M5 cards and normalize display principle IDs.

    Preserves the historical acceptance ID in ``original_principle_id`` while
    assigning canonical display IDs ``p-v05-0000..`` according to final display
    position so content-identical books yield 100% identical ``prompt_digest``
    regardless of proposer output permutation.
    """

    order = list(pattern_order) if pattern_order else list(CANONICAL_PUBLIC_PATTERNS)
    rank = {str(p): idx for idx, p in enumerate(order)}
    copied = [dict(c) for c in cards]
    copied.sort(
        key=lambda c: (
            rank.get(str(c.get("failure_pattern", "")), len(rank)),
            str(c.get("failure_pattern", "")),
            str(c.get("recommended_action", "")),
        )
    )
    result: list[dict[str, Any]] = []
    for idx, card in enumerate(copied):
        orig_id = str(card.get("original_principle_id") or card.get("principle_id") or "")
        card["original_principle_id"] = orig_id
        card["principle_id"] = f"p-v05-{idx:04d}"
        result.append(card)
    return result


def _summarize_g2_by_axis(receipts: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    by_pair: dict[tuple[str, str], dict[str, bool]] = {}
    for r in receipts:
        if str(r.get("schema_level", "")) != "G2":
            continue
        pid = str(r.get("pair_id", ""))
        side = str(r.get("pair_side", ""))
        if not pid or not side:
            continue
        base_world_key = str(r.get("world_id", "")).rsplit("-", 1)[0]
        key = (base_world_key, pid)
        credited = (
            not str(r.get("used_layer", "")).startswith("llm_malformed:")
            and not bool(r.get("malformed", False))
            and bool(r.get("succeeded", False))
        )
        by_pair.setdefault(key, {})[side] = credited

    pair_ids = list(_G2_CANONICAL_PAIR_IDS)
    for _, pid in sorted(by_pair.keys()):
        if pid not in pair_ids:
            pair_ids.append(pid)

    summary: dict[str, dict[str, Any]] = {}
    for pid in pair_ids:
        matching = [
            (sides["A"] and sides["B"])
            for (_, k_pid), sides in by_pair.items()
            if k_pid == pid and set(sides.keys()) == {"A", "B"}
        ]
        tot = len(matching)
        ok = sum(1 for v in matching if v)
        summary[pid] = {
            "correct": ok,
            "total": tot,
            "rate": round(ok / tot, 4) if tot else 0.0,
        }
    return summary


def verify_transfer_determinism(
    receipts_a: Sequence[Mapping[str, Any]],
    receipts_b: Sequence[Mapping[str, Any]],
    *,
    arm_id: str,
    reasoning_budget_tokens: int = 0,
) -> dict[str, Any]:
    """Audit decision-level determinism between two transfer-receipt sequences.

    Fails closed (raises ``ValueError``) on zero matched decisions or mismatched
    ``(world_id, case_id)`` sets, and explicitly distinguishes action diffs that
    occurred despite identical ``effective_payload_digest``.
    """

    def _index(
        rows: Sequence[Mapping[str, Any]], label: str
    ) -> dict[tuple[str, str], Mapping[str, Any]]:
        indexed: dict[tuple[str, str], Mapping[str, Any]] = {}
        for row in rows:
            if str(row.get("arm_id", "")) != arm_id:
                continue
            if int(row.get("reasoning_budget_tokens", 0)) != int(reasoning_budget_tokens):
                continue
            if "world_id" not in row or "case_id" not in row:
                raise ValueError(f"{label} receipt missing world_id/case_id for arm {arm_id!r}")
            key = (str(row["world_id"]), str(row["case_id"]))
            if key in indexed:
                raise ValueError(f"Duplicate receipt key {key!r} in {label} for arm {arm_id!r}")
            indexed[key] = row
        return indexed

    map_a = _index(receipts_a, "receipts_a")
    map_b = _index(receipts_b, "receipts_b")
    if not map_a or not map_b:
        raise ValueError(
            f"Zero transfer decisions found for arm_id={arm_id!r}, "
            f"reasoning_budget_tokens={int(reasoning_budget_tokens)} "
            f"(a={len(map_a)}, b={len(map_b)})"
        )
    keys_a = set(map_a.keys())
    keys_b = set(map_b.keys())
    if keys_a != keys_b:
        only_a = sorted(keys_a - keys_b)[:5]
        only_b = sorted(keys_b - keys_a)[:5]
        raise ValueError(
            f"Mismatched (world_id, case_id) sets for arm_id={arm_id!r}: "
            f"only_in_a={only_a}, only_in_b={only_b}"
        )

    action_matches = 0
    action_diffs = 0
    same_payload_action_diffs = 0
    diff_cases: list[dict[str, Any]] = []
    for key in sorted(keys_a):
        ra = map_a[key]
        rb = map_b[key]
        raw_act_a = ra.get("action")
        raw_act_b = rb.get("action")
        if not isinstance(raw_act_a, str) or not raw_act_a.strip():
            raise ValueError(
                f"receipts_a missing usable 'action' for key {key!r}, arm {arm_id!r}"
            )
        if not isinstance(raw_act_b, str) or not raw_act_b.strip():
            raise ValueError(
                f"receipts_b missing usable 'action' for key {key!r}, arm {arm_id!r}"
            )
        act_a = raw_act_a.strip()
        act_b = raw_act_b.strip()
        if act_a == act_b:
            action_matches += 1
        else:
            action_diffs += 1
            eff_a = ra.get("effective_payload_digest")
            eff_b = rb.get("effective_payload_digest")
            same_eff = eff_a is not None and eff_a == eff_b
            if same_eff:
                same_payload_action_diffs += 1
            pd_a = ra.get("prompt_digest")
            pd_b = rb.get("prompt_digest")
            diff_cases.append(
                {
                    "world_id": key[0],
                    "case_id": key[1],
                    "action_a": act_a,
                    "action_b": act_b,
                    "succeeded_a": bool(ra.get("model_credited_succeeded", False)),
                    "succeeded_b": bool(rb.get("model_credited_succeeded", False)),
                    "same_effective_payload_digest": same_eff,
                    "same_prompt_digest": pd_a is not None and pd_a == pd_b,
                }
            )

    return {
        "arm_id": arm_id,
        "reasoning_budget_tokens": int(reasoning_budget_tokens),
        "n_decisions": len(keys_a),
        "action_matches": action_matches,
        "action_diffs": action_diffs,
        "same_payload_action_diffs": same_payload_action_diffs,
        "exact_match": action_diffs == 0,
        "diff_cases": diff_cases,
    }


def _book_to_v05_cards(
    book: Any,
    public_actions: Mapping[str, str],
    *,
    pattern_order: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    for p in book.principles:
        if p.status != "active":
            continue
        rec_act = public_actions.get(p.principle_id)
        if not rec_act:
            continue
        cards.append(
            {
                "principle_id": p.principle_id,
                "status": "active",
                "failure_pattern": p.failure_pattern,
                "applies_if": list(p.applies_if),
                "excluded_if": list(p.excluded_if),
                "recommended_action": rec_act,
                "observed_symptoms": list(p.observed_symptoms),
                "falsified_actions": list(p.falsified_actions),
                "is_placebo_cross_domain": False,
            }
        )
    return canonicalize_v05_cards_for_display(cards, pattern_order=pattern_order)


def run_gi_v05_pilot_suite(
    *,
    seeds: Sequence[int] = (20270401, 20270402, 20270403),
    polarities: Sequence[str] = ("normal", "inverted"),
    action_mode: str = "neutral",
    reasoning_budgets: Sequence[int] = (0,),
    proposer_backend: M5ProposerBackend | None = None,
    executor_backend: GIV04LLMBackend | None = None,
    require_calibration_fields: bool = True,
    blind_order_and_refs: bool = True,
    frozen_m5_books_path: Path | None = None,
    expected_books_sha256: str | None = None,
    precedents: Sequence[Mapping[str, Any]] = (),
    include_fragility_probe: bool = True,
    include_adaptation: bool = True,
    falsification_threshold: int = 2,
    max_induction_failure_rate: float = 0.20,
    max_breakeven_malformed_rate: float = 0.10,
    custody_dir: Path | None = None,
    claim_status: str = "gi_v05_offline_prototype_only",
) -> dict[str, Any]:
    """Execute full GI-v0.5 pilot across transfer (with placebo & fragility), RB, and bursty H4."""

    proposer: M5ProposerBackend = proposer_backend or MockLLMM5ProposerBackend()
    base_exec: GIV04LLMBackend = executor_backend or AdaptiveNeutralMockBackend()

    # Pre-induce LLM M5 books (or load fail-closed frozen books for cross-book swap)
    worlds: dict[tuple[int, str], GIV05WorldBundle] = {}
    m5_cards_by_wp: dict[tuple[int, str], list[dict[str, Any]]] = {}
    placebo_by_wp: dict[tuple[int, str], list[dict[str, Any]]] = {}
    placebo_audits: list[dict[str, Any]] = []
    setup_reports: list[dict[str, Any]] = []
    proposer_setup_receipts: list[dict[str, Any]] = []
    frozen_books_entries: dict[str, dict[str, Any]] = {}
    # Partition rejection precedents strictly by world_id so neutral-action remaps
    # and polarity inversions never cause cross-world order-dependent blocking.
    precedents_by_world: dict[str, list[dict[str, Any]]] = {}
    for p in precedents:
        p_dict = dict(p)
        scope = str(p_dict.get("world_id", p_dict.get("seed_or_run_id", ""))).strip()
        precedents_by_world.setdefault(scope, []).append(p_dict)

    loaded_books_map: dict[str, Any] | None = None
    loaded_books_sha256: str | None = None
    books_sha256_verified_against_anchor = False
    m5_book_source = (
        "deterministic_ceiling"
        if isinstance(proposer, DeterministicCeilingM5ProposerBackend)
        else "induced_this_run"
    )
    setup_cost_inherited_from_book: int | None = None
    if frozen_m5_books_path is not None:
        book_path = Path(frozen_m5_books_path)
        raw_bytes = book_path.read_bytes()
        loaded_books_sha256 = hashlib.sha256(raw_bytes).hexdigest()
        if expected_books_sha256 is not None:
            exp_norm = str(expected_books_sha256).strip().lower()
            if loaded_books_sha256.lower() != exp_norm:
                raise ValueError(
                    f"Frozen M5 books SHA-256 mismatch for {book_path}: "
                    f"actual={loaded_books_sha256} != expected={exp_norm}"
                )
            books_sha256_verified_against_anchor = True
        sibling_manifest = book_path.parent / "CUSTODY_SHA256SUMS.json"
        if sibling_manifest.is_file():
            try:
                manifest_doc = json.loads(sibling_manifest.read_text(encoding="utf-8"))
            except Exception as exc:
                raise ValueError(
                    f"Failed to parse sibling custody manifest {sibling_manifest}: {exc}"
                ) from exc
            manifest_files = manifest_doc.get("files") if isinstance(manifest_doc, dict) else None
            if not isinstance(manifest_files, dict) or book_path.name not in manifest_files:
                raise ValueError(
                    f"Sibling custody manifest {sibling_manifest} missing checksum entry "
                    f"for {book_path.name!r}"
                )
            recorded_raw = manifest_files[book_path.name]
            if not isinstance(recorded_raw, str) or not recorded_raw.strip():
                raise ValueError(
                    f"Sibling custody manifest {sibling_manifest} has empty/invalid checksum "
                    f"for {book_path.name!r}"
                )
            recorded_sha = recorded_raw.strip().lower()
            if loaded_books_sha256.lower() != recorded_sha:
                raise ValueError(
                    f"Frozen M5 books SHA-256 tamper detected against {sibling_manifest}: "
                    f"actual={loaded_books_sha256} != manifest={recorded_sha}"
                )
            books_sha256_verified_against_anchor = True
        loaded_doc = json.loads(raw_bytes.decode("utf-8"))
        if not isinstance(loaded_doc, dict) or not isinstance(loaded_doc.get("books"), dict):
            raise ValueError(
                f"Invalid frozen M5 books payload in {book_path}: missing 'books' mapping"
            )
        loaded_blind = loaded_doc.get("blind_order_and_refs")
        if not isinstance(loaded_blind, bool):
            raise ValueError(
                f"Invalid frozen M5 books payload in {book_path}: "
                "missing boolean 'blind_order_and_refs'"
            )
        if loaded_blind != bool(blind_order_and_refs):
            raise ValueError(
                f"Frozen M5 book blind_order_and_refs mismatch in {book_path}: "
                f"book={loaded_blind!r} != requested={bool(blind_order_and_refs)!r}"
            )
        loaded_books_map = loaded_doc["books"]
        m5_book_source = "loaded_frozen_books"
        setup_cost_inherited_from_book = 0

    # Ensure both polarities are induced/loaded whenever local_law_shift needs opposite polarity
    needed_pols = {"normal", "inverted"} if set(polarities) else {"normal"}
    for seed in seeds:
        for pol in sorted(needed_pols):
            w = build_gi_v05_world(seed=seed, law_polarity=pol, action_mode=action_mode)
            worlds[(seed, pol)] = w
            ledger_sha = compute_source_ledger_sha256(w.source_ledger)
            wp_key = f"{seed}:{pol}"

            if loaded_books_map is not None:
                entry = loaded_books_map.get(wp_key)
                if not isinstance(entry, dict):
                    raise ValueError(
                        f"Frozen M5 books missing required entry for world {wp_key!r}"
                    )
                if str(entry.get("world_id", "")) != w.world_id:
                    raise ValueError(
                        f"Frozen M5 book world_id mismatch for {wp_key}: "
                        f"{entry.get('world_id')!r} != {w.world_id!r}"
                    )
                if int(entry.get("seed", -1)) != int(seed):
                    raise ValueError(
                        f"Frozen M5 book seed mismatch for {wp_key}: "
                        f"{entry.get('seed')!r} != {seed!r}"
                    )
                if str(entry.get("law_polarity", "")) != pol:
                    raise ValueError(
                        f"Frozen M5 book law_polarity mismatch for {wp_key}: "
                        f"{entry.get('law_polarity')!r} != {pol!r}"
                    )
                if str(entry.get("action_mode", "")) != action_mode:
                    raise ValueError(
                        f"Frozen M5 book action_mode mismatch for {wp_key}: "
                        f"{entry.get('action_mode')!r} != {action_mode!r}"
                    )
                if str(entry.get("source_ledger_sha256", "")) != ledger_sha:
                    raise ValueError(
                        f"Frozen M5 book source_ledger_sha256 mismatch for {wp_key}"
                    )
                if dict(entry.get("canonical_to_public") or {}) != dict(w.canonical_to_public):
                    raise ValueError(
                        f"Frozen M5 book canonical_to_public mismatch for {wp_key}"
                    )
                if str(entry.get("card_template_version", "")) != GI_V05_CARD_TEMPLATE_VERSION:
                    raise ValueError(
                        f"Frozen M5 book card_template_version mismatch for {wp_key}: "
                        f"{entry.get('card_template_version')!r} != "
                        f"{GI_V05_CARD_TEMPLATE_VERSION!r}"
                    )
                raw_cards = entry.get("cards")
                if not isinstance(raw_cards, list):
                    raise ValueError(f"Frozen M5 book cards must be a list for {wp_key}")
                display_order = (
                    list(entry["displayed_pattern_order"])
                    if isinstance(entry.get("displayed_pattern_order"), list)
                    and entry["displayed_pattern_order"]
                    else _resolve_world_displayed_pattern_order(
                        seed=seed,
                        scope_tag=w.world_id,
                        blind_order_and_refs=bool(blind_order_and_refs),
                    )
                )
                cards = canonicalize_v05_cards_for_display(
                    raw_cards,
                    pattern_order=display_order,
                )
                inherited_tokens = int(entry.get("setup_total_tokens", 0))
                raw_lat = entry.get("setup_latency_ms")
                if raw_lat is None:
                    inherited_latency_ms: float | None = None
                elif isinstance(raw_lat, bool) or not isinstance(raw_lat, (int, float)):
                    raise ValueError(
                        f"Frozen M5 book setup_latency_ms must be numeric or null for {wp_key}"
                    )
                else:
                    inherited_latency_ms = round(float(raw_lat), 3)
                assert setup_cost_inherited_from_book is not None
                setup_cost_inherited_from_book += inherited_tokens
                active_n = len(cards)
                req_roles = len(CANONICAL_PUBLIC_PATTERNS)
                rep: dict[str, Any] = {
                    "world_scope_id": w.world_id,
                    "induction_status": "OK" if active_n > 0 else "INDUCTION_FAILED",
                    "proposer_model_id": str(entry.get("proposer_model_id", "loaded-frozen-book")),
                    "m5_book_source": "loaded_frozen_books",
                    "loaded_books_sha256": loaded_books_sha256,
                    "displayed_pattern_order": display_order,
                    "source_ledger_sha256": ledger_sha,
                    "card_template_version": GI_V05_CARD_TEMPLATE_VERSION,
                    "setup_calls": 0,
                    "setup_input_tokens": 0,
                    "setup_output_tokens": 0,
                    "setup_total_tokens": inherited_tokens,
                    "setup_latency_ms": inherited_latency_ms,
                    "setup_malformed_proposals": 0,
                    "setup_malformed_reasons": {},
                    "duplicate_rejected_proposals_blocked": 0,
                    "calibration_summary": {"brier_score": None},
                    "raw_to_activation_calibration": {
                        "n_raw_proposals": 0,
                        "brier_score": None,
                        "mean_predicted_prob": None,
                        "empirical_activation_rate": None,
                    },
                    "proposed_count": active_n,
                    "active_count": active_n,
                    "abstained_count": 0,
                    "required_roles_total": req_roles,
                    "role_activation_rate": round(active_n / req_roles, 6) if req_roles else 0.0,
                }
                setup_reports.append(rep)
                proposer_setup_receipts.append(
                    {
                        "world_id": w.world_id,
                        "seed": seed,
                        "law_polarity": pol,
                        "action_mode": action_mode,
                        "action_catalog": list(w.action_catalog),
                        "canonical_to_public": dict(w.canonical_to_public),
                        **rep,
                    }
                )
            else:
                world_precs = list(precedents_by_world.get(w.world_id, ())) + list(
                    precedents_by_world.get("*", ())
                )
                book, rep = induce_and_validate_m5_with_llm(
                    w.source_ledger,
                    proposer_backend=proposer,
                    seed=seed,
                    allowed_actions=w.action_catalog,
                    action_to_canonical=w.public_to_canonical,
                    precedents=world_precs,
                    require_calibration_fields=require_calibration_fields,
                    world_scope_id=w.world_id,
                    blind_order_and_refs=blind_order_and_refs,
                )
                setup_reports.append(rep)
                proposer_setup_receipts.append(
                    {
                        "world_id": w.world_id,
                        "seed": seed,
                        "law_polarity": pol,
                        "action_mode": action_mode,
                        "action_catalog": list(w.action_catalog),
                        "canonical_to_public": dict(w.canonical_to_public),
                        "source_ledger_sha256": ledger_sha,
                        "card_template_version": GI_V05_CARD_TEMPLATE_VERSION,
                        **rep,
                    }
                )
                precedents_by_world.setdefault(w.world_id, []).extend(
                    rep.get("abstained_precedents_emitted", [])
                )
                cards = _book_to_v05_cards(
                    book,
                    rep["principle_public_actions"],
                    pattern_order=rep.get("displayed_pattern_order"),
                )

            frozen_books_entries[wp_key] = {
                "world_id": w.world_id,
                "seed": int(seed),
                "law_polarity": pol,
                "action_mode": action_mode,
                "source_ledger_sha256": ledger_sha,
                "canonical_to_public": dict(w.canonical_to_public),
                "displayed_pattern_order": list(
                    rep.get("displayed_pattern_order", CANONICAL_PUBLIC_PATTERNS)
                ),
                "card_template_version": GI_V05_CARD_TEMPLATE_VERSION,
                "proposer_model_id": str(rep.get("proposer_model_id", proposer.model_id)),
                "setup_total_tokens": int(rep.get("setup_total_tokens", 0)),
                "setup_latency_ms": (
                    round(float(rep["setup_latency_ms"]), 3)
                    if rep.get("setup_latency_ms") is not None
                    else None
                ),
                "cards": cards,
            }
            m5_cards_by_wp[(seed, pol)] = cards
            plac = build_placebo_cross_domain_m5_cards(
                action_catalog=w.action_catalog,
                seed=seed,
            )
            placebo_by_wp[(seed, pol)] = plac
            placebo_audits.append(
                audit_placebo_balance(
                    true_cards=cards,
                    placebo_cards=plac,
                    action_catalog=w.action_catalog,
                    world_id=w.world_id,
                    seed=seed,
                    law_polarity=pol,
                )
            )

    c_tokens_total = sum(int(r["setup_total_tokens"]) for r in setup_reports)
    c_calls_total = sum(int(r["setup_calls"]) for r in setup_reports)
    has_missing_setup_latency = any(r.get("setup_latency_ms") is None for r in setup_reports)
    c_lat_total: float | None = (
        None
        if has_missing_setup_latency
        else round(sum(float(r["setup_latency_ms"]) for r in setup_reports), 3)
    )
    c_malf_total = sum(int(r["setup_malformed_proposals"]) for r in setup_reports)
    c_dup_blocked = sum(int(r["duplicate_rejected_proposals_blocked"]) for r in setup_reports)
    malformed_reasons_total: dict[str, int] = {}
    for rep in setup_reports:
        for reason, cnt in rep.get("setup_malformed_reasons", {}).items():
            malformed_reasons_total[reason] = malformed_reasons_total.get(reason, 0) + int(cnt)

    worlds_total = len(proposer_setup_receipts)
    induction_failed_world_ids = [
        str(r["world_id"]) for r in proposer_setup_receipts if int(r["active_count"]) == 0
    ]
    failed_wp_keys = {
        (int(r["seed"]), str(r["law_polarity"]))
        for r in proposer_setup_receipts
        if int(r["active_count"]) == 0
    }
    worlds_with_zero_active = len(induction_failed_world_ids)
    induction_failure_rate = (
        round(worlds_with_zero_active / worlds_total, 6) if worlds_total else 0.0
    )

    # Aggregate Brier calibration across all induction calls (Gen-2 conditional & raw-to-activation)
    brier_scores = [
        r["calibration_summary"]["brier_score"]
        for r in setup_reports
        if r["calibration_summary"]["brier_score"] is not None
    ]
    mean_brier = round(sum(brier_scores) / len(brier_scores), 6) if brier_scores else None

    raw_briers = [
        r["raw_to_activation_calibration"]["brier_score"]
        for r in setup_reports
        if isinstance(r.get("raw_to_activation_calibration"), dict)
        and r["raw_to_activation_calibration"].get("brier_score") is not None
    ]
    raw_confs = [
        r["raw_to_activation_calibration"]["mean_predicted_prob"]
        for r in setup_reports
        if isinstance(r.get("raw_to_activation_calibration"), dict)
        and r["raw_to_activation_calibration"].get("mean_predicted_prob") is not None
    ]
    raw_act_rates = [
        r["raw_to_activation_calibration"]["empirical_activation_rate"]
        for r in setup_reports
        if isinstance(r.get("raw_to_activation_calibration"), dict)
        and r["raw_to_activation_calibration"].get("empirical_activation_rate") is not None
    ]
    mean_raw_brier = round(sum(raw_briers) / len(raw_briers), 6) if raw_briers else None
    mean_raw_conf = round(sum(raw_confs) / len(raw_confs), 6) if raw_confs else None
    mean_raw_act_rate = round(sum(raw_act_rates) / len(raw_act_rates), 6) if raw_act_rates else None

    setup_cost_summary: dict[str, Any] = {
        "setup_calls_total": c_calls_total,
        "setup_total_tokens": c_tokens_total,
        "setup_latency_ms": c_lat_total,
        "setup_malformed_proposals": c_malf_total,
        "setup_malformed_reasons": dict(sorted(malformed_reasons_total.items())),
        "duplicate_rejected_proposals_blocked": c_dup_blocked,
        "mean_proposer_brier_score": mean_brier,
        "mean_proposer_raw_brier_score": mean_raw_brier,
        "mean_proposer_raw_confidence": mean_raw_conf,
        "mean_proposer_activation_rate": mean_raw_act_rate,
        "require_calibration_fields": require_calibration_fields,
        "blind_order_and_refs": bool(blind_order_and_refs),
        "m5_book_source": m5_book_source,
        "loaded_books_sha256": loaded_books_sha256,
        "books_sha256_verified_against_anchor": books_sha256_verified_against_anchor,
        "setup_cost_inherited_from_book": setup_cost_inherited_from_book,
        "worlds_total": worlds_total,
        "worlds_with_zero_active": worlds_with_zero_active,
        "induction_failed_world_ids": induction_failed_world_ids,
        "induction_failure_rate": induction_failure_rate,
        "max_induction_failure_rate": float(max_induction_failure_rate),
    }

    frozen_books_doc: dict[str, Any] = {
        "schema": "rw-gi-v0.5-frozen-m5-books-v1",
        "card_template_version": GI_V05_CARD_TEMPLATE_VERSION,
        "action_mode": action_mode,
        "blind_order_and_refs": bool(blind_order_and_refs),
        "m5_book_source": m5_book_source,
        "books": frozen_books_entries,
    }

    def _seal_custody(
        summary_obj: dict[str, Any],
        transfer_rows: list[dict[str, Any]],
        fragility_rows: list[dict[str, Any]],
        adaptation_rows: list[dict[str, Any]],
    ) -> None:
        if custody_dir is None:
            return
        custody_dir.mkdir(parents=True, exist_ok=True)
        rec_dir = custody_dir / "receipts"
        rec_dir.mkdir(parents=True, exist_ok=True)
        receipt_files: list[str] = []

        (rec_dir / "proposer-setup-receipts.jsonl").write_text(
            "".join(json.dumps(r, sort_keys=True) + "\n" for r in proposer_setup_receipts),
            encoding="utf-8",
        )
        receipt_files.append("receipts/proposer-setup-receipts.jsonl")

        if transfer_rows:
            (rec_dir / "transfer-receipts.jsonl").write_text(
                "".join(json.dumps(r, sort_keys=True) + "\n" for r in transfer_rows),
                encoding="utf-8",
            )
            receipt_files.append("receipts/transfer-receipts.jsonl")
        else:
            (rec_dir / "transfer-receipts.jsonl").unlink(missing_ok=True)

        if fragility_rows:
            (rec_dir / "fragility-twin-receipts.jsonl").write_text(
                "".join(json.dumps(r, sort_keys=True) + "\n" for r in fragility_rows),
                encoding="utf-8",
            )
            receipt_files.append("receipts/fragility-twin-receipts.jsonl")
        else:
            (rec_dir / "fragility-twin-receipts.jsonl").unlink(missing_ok=True)

        if adaptation_rows:
            (rec_dir / "adaptation-receipts.jsonl").write_text(
                "".join(json.dumps(r, sort_keys=True) + "\n" for r in adaptation_rows),
                encoding="utf-8",
            )
            receipt_files.append("receipts/adaptation-receipts.jsonl")
        else:
            (rec_dir / "adaptation-receipts.jsonl").unlink(missing_ok=True)

        frozen_path = custody_dir / "frozen-m5-books.json"
        if not summary_obj.get("induction_gate_aborted", False):
            frozen_path.write_text(
                json.dumps(frozen_books_doc, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            summary_obj["frozen_m5_books_file"] = "frozen-m5-books.json"
        else:
            frozen_path.unlink(missing_ok=True)

        summary_obj["custody_receipt_files"] = receipt_files
        (custody_dir / "gi-v05-pilot-summary.json").write_text(
            json.dumps(summary_obj, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        write_custody_checksum_manifest(custody_dir)
        chk = verify_custody_checksum_manifest(custody_dir)
        summary_obj["custody_checksums_verified"] = bool(chk["verified"])
        summary_obj["bundle_sha256"] = str(chk["bundle_sha256"])

    # Pre-transfer induction gate: abort before spending transfer/adaptation calls
    # if too many worlds produced zero active principles.
    if induction_failure_rate > float(max_induction_failure_rate):
        aborted_summary: dict[str, Any] = {
            "schema": "rw-gi-v0.5-pilot-summary-v1",
            "status": "INDUCTION_FAILED_ABORTED",
            "induction_gate_aborted": True,
            "excluded_induction_failed_worlds": induction_failed_world_ids,
            "claim_status": claim_status,
            "parser_version": GI_V05_PARSER_VERSION,
            "card_template_version": GI_V05_CARD_TEMPLATE_VERSION,
            "blind_order_and_refs": bool(blind_order_and_refs),
            "m5_book_source": m5_book_source,
            "loaded_books_sha256": loaded_books_sha256,
            "books_sha256_verified_against_anchor": books_sha256_verified_against_anchor,
            "setup_cost_inherited_from_book": setup_cost_inherited_from_book,
            "action_mode": action_mode,
            "seeds": list(seeds),
            "polarities": list(polarities),
            "reasoning_budgets": [int(rb) for rb in reasoning_budgets],
            "placebo_balance_all_passed": all(a["balanced"] for a in placebo_audits),
            "placebo_balance_audits": placebo_audits,
            "setup_cost_summary": setup_cost_summary,
            "transfer_by_reasoning_budget": {},
            "adaptation_v05_summary": {},
        }
        _seal_custody(aborted_summary, [], [], [])
        return aborted_summary

    rb_results: dict[str, Any] = {}
    all_transfer_receipts: list[dict[str, Any]] = []
    all_fragility_twin_receipts: list[dict[str, Any]] = []

    for rb in reasoning_budgets:
        wrapped = BoundedReasoningTransferBackend(
            base_backend=base_exec,
            reasoning_budget_tokens=int(rb),
        )
        arm_recs: dict[str, list[dict[str, Any]]] = {a: [] for a in GI_V05_TRANSFER_ARMS}
        arm_clean_recs: dict[str, list[dict[str, Any]]] = {a: [] for a in GI_V05_TRANSFER_ARMS}
        arm_stable_recs: dict[str, list[dict[str, Any]]] = {a: [] for a in GI_V05_TRANSFER_ARMS}
        arm_tokens: dict[str, int] = {a: 0 for a in GI_V05_TRANSFER_ARMS}
        arm_out_tokens: dict[str, int] = {a: 0 for a in GI_V05_TRANSFER_ARMS}
        arm_flips: dict[str, int] = {a: 0 for a in GI_V05_TRANSFER_ARMS}
        arm_total_probes: dict[str, int] = {a: 0 for a in GI_V05_TRANSFER_ARMS}

        for seed in seeds:
            for pol in polarities:
                w = worlds[(seed, pol)]
                opp_pol = "inverted" if pol == "normal" else "normal"
                opp_w = worlds[(seed, opp_pol)]
                for rep in w.transfer_cases:
                    use_opp = rep.axis == "local_law_shift" and rep.pair_side == "B"
                    eff_pol = opp_pol if use_opp else pol
                    eff_ledger = opp_w.source_ledger if use_opp else w.source_ledger
                    eff_m5 = m5_cards_by_wp[(seed, eff_pol)]
                    eff_plac = placebo_by_wp[(seed, eff_pol)]
                    is_failed_world = (seed, eff_pol) in failed_wp_keys

                    for arm_id in GI_V05_TRANSFER_ARMS:
                        cards_for_arm = eff_plac if arm_id == "PLACEBO_CROSS_DOMAIN_M5" else eff_m5
                        prompt = build_v05_transfer_prompt(
                            arm_id=arm_id,
                            report=rep,
                            source_ledger=eff_ledger,
                            m5_cards=cards_for_arm,
                        )
                        p_digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
                        eff_payload = wrapped.build_effective_request_payload(
                            prompt=prompt,
                            seed=seed,
                        )
                        eff_payload_digest = hashlib.sha256(
                            json.dumps(eff_payload, sort_keys=True).encode("utf-8")
                        ).hexdigest()
                        orig_ctx = (
                            base_exec.active_case_context(rep.case_id)
                            if isinstance(base_exec, NeutralAwareMockTransferBackend)
                            else nullcontext()
                        )
                        with orig_ctx:
                            res = wrapped.complete(
                                prompt=prompt,
                                allowed_actions=rep.allowed_actions,
                                seed=seed,
                            )
                        act = res.action or rep.allowed_actions[0]
                        true_ok = w.evaluator.evaluate(rep.case_id, act)
                        cred_ok = (not res.malformed) and true_ok
                        arm_tokens[arm_id] += int(res.input_tokens) + int(res.output_tokens)
                        arm_out_tokens[arm_id] += int(res.output_tokens)

                        flipped = False
                        if include_fragility_probe:
                            twin = w.fragility_twins[rep.case_id]
                            twin_prompt = build_v05_transfer_prompt(
                                arm_id=arm_id,
                                report=twin,
                                source_ledger=eff_ledger,
                                m5_cards=cards_for_arm,
                            )
                            twin_p_digest = hashlib.sha256(
                                twin_prompt.encode("utf-8")
                            ).hexdigest()
                            twin_eff_payload = wrapped.build_effective_request_payload(
                                prompt=twin_prompt,
                                seed=seed,
                            )
                            twin_eff_payload_digest = hashlib.sha256(
                                json.dumps(twin_eff_payload, sort_keys=True).encode("utf-8")
                            ).hexdigest()
                            twin_ctx = (
                                base_exec.active_case_context(twin.case_id)
                                if isinstance(base_exec, NeutralAwareMockTransferBackend)
                                else nullcontext()
                            )
                            with twin_ctx:
                                twin_res = wrapped.complete(
                                    prompt=twin_prompt,
                                    allowed_actions=twin.allowed_actions,
                                    seed=seed,
                                )
                            twin_act = twin_res.action or twin.allowed_actions[0]
                            flipped = (twin_act != act) or (
                                bool(twin_res.malformed) != bool(res.malformed)
                            )
                            arm_total_probes[arm_id] += 1
                            arm_flips[arm_id] += int(flipped)
                            all_fragility_twin_receipts.append(
                                {
                                    "world_id": w.world_id,
                                    "seed": seed,
                                    "law_polarity": pol,
                                    "action_mode": action_mode,
                                    "reasoning_budget_tokens": int(rb),
                                    "arm_id": arm_id,
                                    "case_id": rep.case_id,
                                    "schema_level": rep.schema_level,
                                    "axis": rep.axis,
                                    "pair_id": rep.pair_id,
                                    "pair_side": rep.pair_side,
                                    "original_action": act,
                                    "original_malformed": bool(res.malformed),
                                    "original_prompt_digest": p_digest,
                                    "original_effective_payload_digest": eff_payload_digest,
                                    "twin_action": twin_act,
                                    "twin_raw_text": twin_res.raw_text,
                                    "parser_version": GI_V05_PARSER_VERSION,
                                    "twin_malformed": bool(twin_res.malformed),
                                    "twin_prompt_digest": twin_p_digest,
                                    "twin_effective_payload_digest": twin_eff_payload_digest,
                                    "fragility_flipped": flipped,
                                    "input_tokens": int(twin_res.input_tokens),
                                    "output_tokens": int(twin_res.output_tokens),
                                    "latency_ms": round(float(twin_res.latency_ms), 3),
                                }
                            )

                        rec_row = {
                            "world_id": w.world_id,
                            "seed": seed,
                            "law_polarity": pol,
                            "action_mode": action_mode,
                            "reasoning_budget_tokens": int(rb),
                            "arm_id": arm_id,
                            "case_id": rep.case_id,
                            "schema_level": rep.schema_level,
                            "axis": rep.axis,
                            "pair_id": rep.pair_id,
                            "pair_side": rep.pair_side,
                            "action": act,
                            "raw_text": res.raw_text,
                            "parser_version": GI_V05_PARSER_VERSION,
                            "used_layer": (
                                f"llm_malformed:{res.model_id}"
                                if res.malformed
                                else f"llm:{res.model_id}"
                            ),
                            "malformed": res.malformed,
                            "succeeded": true_ok,
                            "model_credited_succeeded": cred_ok,
                            "induction_failed_world": is_failed_world,
                            "fragility_flipped": flipped,
                            "prompt_digest": p_digest,
                            "effective_payload_digest": eff_payload_digest,
                            "input_tokens": int(res.input_tokens),
                            "output_tokens": int(res.output_tokens),
                            "latency_ms": round(float(res.latency_ms), 3),
                        }
                        arm_recs[arm_id].append(rec_row)
                        if not is_failed_world:
                            arm_clean_recs[arm_id].append(rec_row)
                        if not flipped:
                            arm_stable_recs[arm_id].append(rec_row)
                        all_transfer_receipts.append(rec_row)

        arm_summaries: dict[str, Any] = {}
        g2_by_axis_by_arm: dict[str, dict[str, dict[str, Any]]] = {}
        clean_arm_scores: dict[str, dict[str, Any]] = {}
        clean_tok_per_dec_by_arm: dict[str, float] = {}
        clean_lat_per_dec_by_arm: dict[str, float] = {}
        clean_malformed_rate_by_arm: dict[str, float] = {}
        truncated_thinking_count = 0
        for arm_id in GI_V05_TRANSFER_ARMS:
            sc_all = dict(_score_arm_receipts(arm_recs[arm_id]))
            g2_axes = _summarize_g2_by_axis(arm_recs[arm_id])
            sc_all["g2_by_axis"] = g2_axes
            g2_by_axis_by_arm[arm_id] = g2_axes
            clean_rows = arm_clean_recs[arm_id] if arm_clean_recs[arm_id] else arm_recs[arm_id]
            sc_clean = _score_arm_receipts(clean_rows)
            clean_arm_scores[arm_id] = sc_clean
            sc_stable = (
                _score_arm_receipts(arm_stable_recs[arm_id]) if arm_stable_recs[arm_id] else {}
            )
            n_dec = sc_all["decisions_total"]
            tok_per_dec = arm_tokens[arm_id] / n_dec if n_dec else 0.0
            lat_sum_all = sum(float(r["latency_ms"]) for r in arm_recs[arm_id])
            lat_per_dec = lat_sum_all / n_dec if n_dec else 0.0
            malf_all = sum(int(bool(r["malformed"])) for r in arm_recs[arm_id])
            malf_rate = round(malf_all / n_dec, 6) if n_dec else 0.0
            clean_tok_sum = sum(
                int(r["input_tokens"]) + int(r["output_tokens"]) for r in clean_rows
            )
            clean_tok_per_dec = clean_tok_sum / len(clean_rows) if clean_rows else 0.0
            clean_tok_per_dec_by_arm[arm_id] = round(clean_tok_per_dec, 4)
            clean_lat_sum = sum(float(r["latency_ms"]) for r in clean_rows)
            clean_lat_per_dec = clean_lat_sum / len(clean_rows) if clean_rows else 0.0
            clean_lat_per_dec_by_arm[arm_id] = round(clean_lat_per_dec, 4)
            clean_malf_cnt = sum(int(bool(r["malformed"])) for r in clean_rows)
            clean_malformed_rate_by_arm[arm_id] = (
                round(clean_malf_cnt / len(clean_rows), 6) if clean_rows else 0.0
            )
            truncated_thinking_count += sum(
                int(has_unclosed_thinking_tag(str(r["raw_text"]))) for r in arm_recs[arm_id]
            )
            frag_rate = (
                round(arm_flips[arm_id] / arm_total_probes[arm_id], 4)
                if arm_total_probes[arm_id]
                else 0.0
            )
            arm_summaries[arm_id] = {
                "all_cases": sc_all,
                "stable_cases_only": {
                    "decisions_total": sc_stable.get("decisions_total", 0),
                    "decision_rate": sc_stable.get("decision_rate", 0.0),
                    "g2_decision_rate": sc_stable.get("g2_decision_rate", 0.0),
                },
                "malformed_rate": malf_rate,
                "fragility_rate": frag_rate,
                "fragility_flips": arm_flips[arm_id],
                "total_tokens": arm_tokens[arm_id],
                "tokens_per_decision": round(tok_per_dec, 4),
                "clean_tokens_per_decision": clean_tok_per_dec_by_arm[arm_id],
                "latency_ms_per_decision": round(lat_per_dec, 4),
                "clean_latency_ms_per_decision": clean_lat_per_dec_by_arm[arm_id],
                "successes_per_1k_output_tokens": (
                    round(1000.0 * sc_all["decisions_correct"] / arm_out_tokens[arm_id], 2)
                    if arm_out_tokens[arm_id]
                    else 0.0
                ),
            }

        a9_sc = clean_arm_scores["A9_LLM_INDUCED_M5"]
        rh_sc = clean_arm_scores["RAW_HISTORY_LLM"]
        pl_sc = clean_arm_scores["PLACEBO_CROSS_DOMAIN_M5"]
        beats_placebo_g2 = float(a9_sc["g2_pair_rate"]) > float(pl_sc["g2_pair_rate"])
        invalidation_reasons: list[str] = []
        a9_malf_rate = clean_malformed_rate_by_arm["A9_LLM_INDUCED_M5"]
        rh_malf_rate = clean_malformed_rate_by_arm["RAW_HISTORY_LLM"]
        if a9_malf_rate > float(max_breakeven_malformed_rate):
            invalidation_reasons.append("a9_malformed_rate_exceeded")
        if rh_malf_rate > float(max_breakeven_malformed_rate):
            invalidation_reasons.append("raw_history_malformed_rate_exceeded")
        if float(a9_sc["g2_pair_rate"]) <= 0.0:
            invalidation_reasons.append("a9_g2_pair_rate_zero")
        if not beats_placebo_g2:
            invalidation_reasons.append("a9_failed_to_beat_placebo_g2")
        if float(a9_sc["g2_pair_rate"]) < float(rh_sc["g2_pair_rate"]):
            invalidation_reasons.append("a9_g2_pair_below_raw_history")

        def _apply_breakeven_guards(
            be_dict: dict[str, Any], reasons: Sequence[str]
        ) -> dict[str, Any]:
            be_dict["setup_cost_includes_excluded_worlds"] = bool(induction_failed_world_ids)
            if reasons:
                be_dict["break_even_decisions"] = None
                degenerate_set = {
                    "a9_malformed_rate_exceeded",
                    "raw_history_malformed_rate_exceeded",
                    "a9_g2_pair_rate_zero",
                    "a9_failed_to_beat_placebo_g2",
                }
                if any(reason in degenerate_set for reason in reasons):
                    be_dict["status"] = "invalid_degenerate_arm"
                else:
                    be_dict["status"] = "lower_quality_than_baseline"
            be_dict["invalidation_reasons"] = list(reasons)
            return be_dict

        be_vs_rh = _apply_breakeven_guards(
            dict(
                compute_economic_breakeven(
                    setup_cost_c=float(c_tokens_total),
                    arm_marginal_cost=float(clean_tok_per_dec_by_arm["A9_LLM_INDUCED_M5"]),
                    baseline_marginal_cost=float(clean_tok_per_dec_by_arm["RAW_HISTORY_LLM"]),
                    arm_accuracy=float(a9_sc["decision_rate"]),
                    baseline_accuracy=float(rh_sc["decision_rate"]),
                )
            ),
            invalidation_reasons,
        )
        a9_clean_lat = float(clean_lat_per_dec_by_arm["A9_LLM_INDUCED_M5"])
        rh_clean_lat = float(clean_lat_per_dec_by_arm["RAW_HISTORY_LLM"])
        if c_lat_total is None:
            lat_reasons = list(invalidation_reasons)
            if "missing_inherited_setup_latency_ms" not in lat_reasons:
                lat_reasons.append("missing_inherited_setup_latency_ms")
            be_lat_vs_rh = {
                "setup_cost_c": None,
                "arm_marginal_cost": round(a9_clean_lat, 4),
                "baseline_marginal_cost": round(rh_clean_lat, 4),
                "marginal_savings_s": round(rh_clean_lat - a9_clean_lat, 4),
                "break_even_decisions": None,
                "status": "unavailable_missing_setup_latency",
                "setup_cost_includes_excluded_worlds": bool(induction_failed_world_ids),
                "invalidation_reasons": lat_reasons,
                "setup_latency_ms": None,
                "marginal_latency_savings_ms": round(rh_clean_lat - a9_clean_lat, 4),
                "break_even_decisions_latency": None,
            }
        else:
            be_lat_vs_rh = _apply_breakeven_guards(
                dict(
                    compute_economic_breakeven(
                        setup_cost_c=float(c_lat_total),
                        arm_marginal_cost=a9_clean_lat,
                        baseline_marginal_cost=rh_clean_lat,
                        arm_accuracy=float(a9_sc["decision_rate"]),
                        baseline_accuracy=float(rh_sc["decision_rate"]),
                    )
                ),
                invalidation_reasons,
            )
            be_lat_vs_rh["setup_latency_ms"] = round(float(c_lat_total), 3)
            be_lat_vs_rh["marginal_latency_savings_ms"] = round(rh_clean_lat - a9_clean_lat, 4)
            be_lat_vs_rh["break_even_decisions_latency"] = be_lat_vs_rh["break_even_decisions"]

        rb_results[f"rb{int(rb)}"] = {
            "reasoning_budget_tokens": int(rb),
            "applied_request_options": wrapped.build_budget_request_options(),
            "truncated_thinking_count": truncated_thinking_count,
            "arms": arm_summaries,
            "g2_by_axis": g2_by_axis_by_arm,
            "contrasts_g2": {
                "delta_a9_minus_raw_history": round(
                    float(a9_sc["g2_pair_rate"]) - float(rh_sc["g2_pair_rate"]), 6
                ),
                "delta_a9_minus_placebo": round(
                    float(a9_sc["g2_pair_rate"]) - float(pl_sc["g2_pair_rate"]), 6
                ),
                "beats_placebo_g2": beats_placebo_g2,
                "excluded_induction_failed_worlds": induction_failed_world_ids,
            },
            "breakeven_tokens_c_over_s_vs_raw_history": be_vs_rh,
            "breakeven_latency_ms_c_over_s_vs_raw_history": be_lat_vs_rh,
        }

    # Optional hardened GI-v0.5 adaptation suite (bursty noise + order-independent shift + relapse)
    adaptation_summary: dict[str, Any] = {}
    all_adaptation_receipts: list[dict[str, Any]] = []
    if include_adaptation:
        by_regime: dict[str, list[dict[str, Any]]] = {r: [] for r in GI_V05_ADAPTATION_REGIMES}
        for seed in seeds:
            for pol in polarities:
                w = worlds[(seed, pol)]
                cards = m5_cards_by_wp[(seed, pol)]
                for reg in GI_V05_ADAPTATION_REGIMES:
                    ep = run_gi_v05_adaptation_episode(
                        world=w,
                        regime=reg,
                        m5_cards=cards,
                        executor_backend=base_exec,
                        falsification_threshold=falsification_threshold,
                    )
                    all_adaptation_receipts.extend(ep["receipts"])
                    by_regime[reg].append({k: v for k, v in ep.items() if k != "receipts"})
        for reg, eps in by_regime.items():
            fa_tot = sum(int(e["false_alarm_count"]) for e in eps)
            intact_errs = sum(int(e["intact_errors"]) for e in eps)
            intact_tot = sum(int(e["intact_total"]) for e in eps)
            entry: dict[str, Any] = {
                "episodes": len(eps),
                "false_alarms_total": fa_tot,
                "intact_errors_total": intact_errs,
                "intact_decisions_total": intact_tot,
                "collateral_damage_rate": round(intact_errs / intact_tot, 4) if intact_tot else 0.0,
            }
            if reg == "single_family_shift":
                entry.update(
                    {
                        "ever_recovered_count": sum(int(e["ever_recovered"]) for e in eps),
                        "sustained_two_consecutive_count": sum(
                            int(e["sustained_two_consecutive_recovered"]) for e in eps
                        ),
                        "final_exposure_correct_count": sum(
                            int(bool(e["final_exposure_correct"])) for e in eps
                        ),
                        "relapsed_count": sum(int(e["relapsed"]) for e in eps),
                    }
                )
            adaptation_summary[reg] = entry

    summary: dict[str, Any] = {
        "schema": "rw-gi-v0.5-pilot-summary-v1",
        "status": "OK",
        "induction_gate_aborted": False,
        "excluded_induction_failed_worlds": induction_failed_world_ids,
        "claim_status": claim_status,
        "parser_version": GI_V05_PARSER_VERSION,
        "card_template_version": GI_V05_CARD_TEMPLATE_VERSION,
        "blind_order_and_refs": bool(blind_order_and_refs),
        "m5_book_source": m5_book_source,
        "loaded_books_sha256": loaded_books_sha256,
        "books_sha256_verified_against_anchor": books_sha256_verified_against_anchor,
        "setup_cost_inherited_from_book": setup_cost_inherited_from_book,
        "action_mode": action_mode,
        "seeds": list(seeds),
        "polarities": list(polarities),
        "reasoning_budgets": [int(rb) for rb in reasoning_budgets],
        "placebo_balance_all_passed": all(a["balanced"] for a in placebo_audits),
        "placebo_balance_audits": placebo_audits,
        "setup_cost_summary": setup_cost_summary,
        "transfer_by_reasoning_budget": rb_results,
        "adaptation_v05_summary": adaptation_summary,
    }

    _seal_custody(
        summary,
        all_transfer_receipts,
        all_fragility_twin_receipts,
        all_adaptation_receipts,
    )

    return summary


__all__ = [
    "AdaptiveNeutralMockBackend",
    "GI_V05_ADAPTATION_REGIMES",
    "GI_V05_TRANSFER_ARMS",
    "GIV05AdaptationTrial",
    "GIV05WorldBundle",
    "NeutralAwareMockTransferBackend",
    "audit_placebo_balance",
    "build_action_bijection",
    "build_gi_v05_adaptation_episodes",
    "build_gi_v05_world",
    "build_placebo_cross_domain_m5_cards",
    "build_v05_transfer_prompt",
    "canonicalize_v05_cards_for_display",
    "resolve_v05_shifted_action",
    "run_gi_v05_adaptation_episode",
    "run_gi_v05_pilot_suite",
    "verify_transfer_determinism",
]
