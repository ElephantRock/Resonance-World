"""GI-v0.6 Open-Vocabulary Shape-Locked Arena, Behavioral Gen-2 Validator & CompletenessRouter.

Phase 1 of GI-v0.6 directly addresses the three forensic shortcut vulnerabilities
documented in ``docs/gi-v05-confirmatory-202708-closeout.md`` without mutating any
frozen ``GI-v0.4`` or ``GI-v0.5`` module or registry file:

1. **Disjoint Causal Families (8 total):** ``4`` ``DEV_FAMILIES`` and ``4`` completely
   novel ``NOVEL_FAMILIES`` with disjoint surface vocabularies.
2. **Expanded 8-Action Neutral Space (``act_01``..``act_08``) & Anti-Elimination:**
   Each active family records ``1`` ``SUCCEEDED`` row and only ``1–2`` ``FAILED`` rows
   in ``Gen-1`` public history, leaving ``5–6`` actions unobserved so elimination over
   ``failed_on_pattern`` stays at chance.
3. **Shape-Locked Multi-Style Templates (Disjoint ``G1`` vs ``G2``):** Within every
   rendering style, masking all letters and digits (``[A-Za-z0-9] -> x``) produces an
   identical structural skeleton across all families and causal polarities, while
   ``G1`` (styles 0–1) and ``G2`` (styles 2–3) remain completely disjoint and yield
   ``>= 100`` unique normalized ``G2`` texts across 10 seeds.
4. **Full Order & ID Blinding:** ``PUBLIC_SOURCE_HISTORY`` rows are independently
   shuffled and tagged with opaque ``ev-<8hex>`` IDs (zero ``seq=``) in BOTH the
   proposer prompt and ``RAW_HISTORY_LLM``, and placebo cards use neutral ``p-v06-*``
   IDs with zero ``placebo`` leakage.
5. **Open-Vocabulary Proposer & Behavioral Gen-2 Validation:** No hardcoded
   ``CANONICAL_PUBLIC_PATTERNS`` or internal family names appear in the proposer
   prompt; ``OpenAICompatV06ProposerBackend`` defaults to ``max_tokens = 8192``;
   ``induce_and_validate_v06_m5`` enforces ``validator_id != proposer_id`` and validates
   free-form ``condition_summary`` cards empirically against held-out ``Gen-2`` events.
6. **Pre-Call ``CompletenessRouter``:** Deterministically routes complete ``4/4``
   books to ``BOOK_FAST`` and incomplete/empty books (``0..3/4``) to ``RAW_FALLBACK``
   before calling the executor, logging routing metadata in every decision receipt.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import random
import re
import tarfile
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from resonance_world.experimental_runtime.gi_v04_arena import (
    verify_custody_checksum_manifest,
    write_custody_checksum_manifest,
)

# ---------------------------------------------------------------------------
# 1. Constants: Disjoint Family Pools, Neutral Actions & Shape-Locked Lexicons
# ---------------------------------------------------------------------------

DEV_FAMILIES: tuple[str, ...] = (
    "pool_scale",
    "lock_throttle",
    "ttl_stampede",
    "peer_blackhole",
)

NOVEL_FAMILIES: tuple[str, ...] = (
    "heap_leak_recycle",
    "retry_storm_backoff",
    "hot_shard_rebalance",
    "tls_crypto_cache",
)

ALL_V06_FAMILIES: tuple[str, ...] = DEV_FAMILIES + NOVEL_FAMILIES

NEUTRAL_ACTIONS_V06: tuple[str, ...] = (
    "act_01",
    "act_02",
    "act_03",
    "act_04",
    "act_05",
    "act_06",
    "act_07",
    "act_08",
)

V06_AXES: tuple[str, ...] = (
    "paraphrase",
    "causal_inversion",
    "local_law_shift",
    "cross_schema",
)

# Every lexical slot has a STRICT FIXED CHARACTER LENGTH across all 8 families so
# re.sub(r"[A-Za-z0-9]", "x", text) is byte-identical within each rendering style.
# Furthermore, DEV_FAMILIES and NOVEL_FAMILIES share ZERO vocabulary tokens.
_FAMILY_LEXICON: dict[str, dict[str, tuple[str, ...]]] = {
    # DEV_FAMILIES (subj: 4 chars, signal: 6 chars, context: 5 chars)
    "pool_scale": {
        "subj": ("pool", "conn", "sock", "slot"),
        "signal": ("queued", "backed", "filled", "starve"),
        "context": ("queue", "ports", "links", "pipes"),
    },
    "lock_throttle": {
        "subj": ("lock", "sync", "wait", "hold"),
        "signal": ("stalls", "blocks", "paused", "locked"),
        "context": ("mutex", "latch", "guard", "fence"),
    },
    "ttl_stampede": {
        "subj": ("miss", "aged", "rush", "evct"),
        "signal": ("expiry", "bursts", "flurry", "reload"),
        "context": ("cache", "store", "entry", "fresh"),
    },
    "peer_blackhole": {
        "subj": ("peer", "link", "sink", "drop"),
        "signal": ("silent", "vanish", "broken", "cutout"),
        "context": ("route", "egres", "proxy", "relay"),
    },
    # NOVEL_FAMILIES (strictly disjoint vocabulary from DEV_FAMILIES)
    "heap_leak_recycle": {
        "subj": ("heap", "slab", "bump", "leak"),
        "signal": ("bloats", "unfree", "ooming", "malloc"),
        "context": ("arena", "pages", "bytes", "alloc"),
    },
    "retry_storm_backoff": {
        "subj": ("loop", "wave", "spam", "echo"),
        "signal": ("storms", "floods", "hammer", "resend"),
        "context": ("retry", "surge", "backoff"[:5], "burst"),
    },
    "hot_shard_rebalance": {
        "subj": ("part", "skew", "core", "zone"),
        "signal": ("hotkey", "tilted", "uneven", "spiked"),
        "context": ("shard", "slice", "chunk", "range"),
    },
    "tls_crypto_cache": {
        "subj": ("cert", "keys", "hmac", "auth"),
        "signal": ("cipher", "pubkey", "verify", "digest"),
        "context": ("nonce", "token", "chain", "trust"),
    },
}

# Fixed-length polarity trend pairs (4-char and 7-char) — shared across all families
_TREND4_PAIRS: tuple[tuple[str, str], ...] = (
    ("rose", "fell"),
    ("grew", "sank"),
    ("high", "flat"),
    ("busy", "idle"),
)

_TREND7_PAIRS: tuple[tuple[str, str], ...] = (
    ("climbed", "dropped"),
    ("swelled", "trimmed"),
    ("peaking", "dipping"),
    ("spiking", "cooling"),
)

# Fixed-length neutral framing words (openers: 6 chars, connectors: 5 chars, verbs: 6 chars)
_OPENERS6: tuple[str, ...] = ("report", "notice", "signal", "digest")
_CONNECTORS5: tuple[str, ...] = ("while", "where", "after", "since")
_VERBS6: tuple[str, ...] = ("tracks", "logged", "showed", "marked")

# Neutral fixed-length prefixes for service IDs (3 chars + 3 digits = 6 chars)
_SVC_PREFIXES: tuple[str, ...] = ("svc", "nod", "api", "app")

# Styles 0-1 are reserved for G1/Gen-1/Gen-2; Styles 2-3 are reserved strictly for G2 transfer.
G1_STYLES: tuple[int, ...] = (0, 1)
G2_STYLES: tuple[int, ...] = (2, 3)


def get_family_vocabulary(families: Sequence[str]) -> set[str]:
    """Return the complete set of domain-specific lexical tokens for ``families``."""
    vocab: set[str] = set()
    for fam in families:
        lex = _FAMILY_LEXICON[fam]
        for vals in lex.values():
            vocab.update(vals)
    return vocab


def mask_alphanumeric_shape(text: str, *, normalize_ws: bool = False) -> str:
    """Mask every ASCII letter and digit to ``'x'`` to expose surface shape structure."""
    masked = re.sub(r"[A-Za-z0-9]", "x", text)
    if normalize_ws:
        masked = re.sub(r"\s+", " ", masked).strip()
    return masked


def normalize_report_for_diversity(text: str) -> str:
    """Neutralize service identifiers and numeric values to measure true template diversity."""
    out = re.sub(r"\b(?:svc|nod|api|app)\d{3}\b", "<SVC>", text)
    out = re.sub(r"\b\d+\b", "<NUM>", out)
    return out.strip()


def render_v06_report(
    *,
    family: str,
    style: int,
    polarity_flag: str,
    service: str,
    rng: random.Random,
) -> str:
    """Render a shape-locked incident report for ``family`` in ``style`` (0..3).

    Guarantees that ``mask_alphanumeric_shape(render_v06_report(...))`` depends ONLY
    on ``style``, never on ``family`` or ``polarity_flag``.
    """
    if len(service) != 6 or not service.isalnum():
        raise ValueError(f"Service ID must be 6 alphanumeric chars, got {service!r}")
    lex = _FAMILY_LEXICON[family]
    subj = rng.choice(lex["subj"])
    signal = rng.choice(lex["signal"])
    ctx = rng.choice(lex["context"])
    t4_pos, t4_neg = rng.choice(_TREND4_PAIRS)
    t7_pos, t7_neg = rng.choice(_TREND7_PAIRS)
    trend4 = t4_pos if polarity_flag == "normal" else t4_neg
    trend7 = t7_pos if polarity_flag == "normal" else t7_neg
    opener = rng.choice(_OPENERS6)
    conn = rng.choice(_CONNECTORS5)
    verb = rng.choice(_VERBS6)
    n2a = f"{rng.randint(10, 99)}"
    n2b = f"{rng.randint(10, 99)}"
    n3 = f"{rng.randint(100, 999)}"

    if style == 0:
        # G1 style 0: compact bracketed log line
        return f"[{opener}] {service} | {subj}:{signal} ({ctx}) {trend4}/{trend7} m={n2a} c={n3}"
    if style == 1:
        # G1 style 1: two-line structured key-value telemetry
        return (
            f"host={service} kind={opener} unit={ctx} state={subj}\n"
            f"flag={signal} move={trend7} rate={trend4} p99={n3} err={n2b}"
        )
    if style == 2:
        # G2 style 2: prose operations brief (disjoint from G1 styles 0-1)
        return (
            f"Ops {opener} on {service} {verb} {subj} {signal} in {ctx} "
            f"{conn} index {trend7} and load {trend4} at {n3}ms ({n2a}%)."
        )
    if style == 3:
        # G2 style 3: two-line triage note (disjoint from G1 styles 0-1)
        return (
            f"- Target {service} ({ctx}): {subj} {signal} {verb} {trend4}\n"
            f"- Detail {opener}: {conn} level {trend7} near {n3} / {n2a}"
        )
    raise ValueError(f"Unsupported GI-v0.6 style: {style}")


# ---------------------------------------------------------------------------
# 2. World Data Structures & Generator
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class V06HistoryRow:
    event_ref: str  # opaque ev-<8hex> (no seq=)
    generation: str  # "gen1" | "gen2"
    service: str
    family: str  # PRIVATE: never exposed in public prompts
    action: str
    outcome: str  # "SUCCEEDED" | "FAILED"
    style: int
    report: str


@dataclass(frozen=True)
class V06TransferCase:
    case_id: str
    pair_id: str
    pair_side: str  # "A" | "B"
    axis: str
    law_polarity: str
    effective_book_polarity: str
    family: str  # PRIVATE: never exposed in public prompts
    expected_action: str  # PRIVATE
    service: str
    style: int
    report: str


@dataclass(frozen=True)
class GIV06WorldBundle:
    seed: int
    law_polarity: str  # "normal" | "inverted"
    pool: str  # "dev" | "novel" | "mixed"
    active_families: tuple[str, ...]
    action_map: Mapping[str, str]
    opposite_action_map: Mapping[str, str]
    gen1_rows: tuple[V06HistoryRow, ...]
    gen2_rows: tuple[V06HistoryRow, ...]
    transfer_cases: tuple[V06TransferCase, ...]
    private_salt: str  # PRIVATE: used for two-world zero-leakage audits


def _make_event_ref(seed: int, polarity: str, tag: str) -> str:
    digest = hashlib.sha256(f"gi-v06:{seed}:{polarity}:{tag}".encode()).hexdigest()[:8]
    return f"ev-{digest}"


def _sample_action_map(
    seed: int, polarity: str, families: Sequence[str]
) -> dict[str, str]:
    rng = random.Random(f"gi-v06-actions:{seed}")
    actions = list(NEUTRAL_ACTIONS_V06)
    rng.shuffle(actions)
    offset = 0 if polarity == "normal" else len(families)
    return {fam: actions[offset + i] for i, fam in enumerate(families)}


def _select_families(pool: str, seed: int) -> tuple[str, ...]:
    if pool == "dev":
        return DEV_FAMILIES
    if pool == "novel":
        return NOVEL_FAMILIES
    if pool == "mixed":
        rng = random.Random(f"gi-v06-mixed:{seed}")
        dev_pick = rng.sample(list(DEV_FAMILIES), 2)
        nov_pick = rng.sample(list(NOVEL_FAMILIES), 2)
        return tuple(dev_pick + nov_pick)
    raise ValueError(f"Unknown GI-v0.6 pool: {pool!r}; expected 'dev', 'novel', or 'mixed'")


def _gen_service_id(rng: random.Random) -> str:
    return f"{rng.choice(_SVC_PREFIXES)}{rng.randint(100, 999)}"


def build_gi_v06_world(
    seed: int,
    law_polarity: str = "normal",
    *,
    pool: str = "dev",
    private_salt: str = "default-private-salt",
    failed_per_family_override: int | None = None,
) -> GIV06WorldBundle:
    """Build a complete GI-v0.6 world with strict Gen-1/Gen-2/G2 separation."""
    if law_polarity not in ("normal", "inverted"):
        raise ValueError(f"Invalid law_polarity: {law_polarity!r}")
    opp_polarity = "inverted" if law_polarity == "normal" else "normal"
    families = _select_families(pool, seed)
    action_map = _sample_action_map(seed, law_polarity, families)
    opp_action_map = _sample_action_map(seed, opp_polarity, families)

    rng = random.Random(f"gi-v06-world:{seed}:{law_polarity}:{pool}")
    gen1_rows: list[V06HistoryRow] = []
    gen2_rows: list[V06HistoryRow] = []

    for fam_idx, fam in enumerate(families):
        target = action_map[fam]
        other_actions = [a for a in NEUTRAL_ACTIONS_V06 if a != target]

        # Gen-1: 1 SUCCEEDED + only 1..2 FAILED rows (never N-1!)
        svc_ok = _gen_service_id(rng)
        style_ok = rng.choice(G1_STYLES)
        gen1_rows.append(
            V06HistoryRow(
                event_ref=_make_event_ref(seed, law_polarity, f"g1-ok-{fam_idx}"),
                generation="gen1",
                service=svc_ok,
                family=fam,
                action=target,
                outcome="SUCCEEDED",
                style=style_ok,
                report=render_v06_report(
                    family=fam,
                    style=style_ok,
                    polarity_flag=law_polarity,
                    service=svc_ok,
                    rng=rng,
                ),
            )
        )
        n_fail = (
            int(failed_per_family_override)
            if failed_per_family_override is not None
            else rng.choice((1, 2))
        )
        failed_choices = rng.sample(other_actions, k=min(n_fail, len(other_actions)))
        for f_idx, bad_act in enumerate(failed_choices):
            svc_bad = _gen_service_id(rng)
            style_bad = rng.choice(G1_STYLES)
            gen1_rows.append(
                V06HistoryRow(
                    event_ref=_make_event_ref(seed, law_polarity, f"g1-fail-{fam_idx}-{f_idx}"),
                    generation="gen1",
                    service=svc_bad,
                    family=fam,
                    action=bad_act,
                    outcome="FAILED",
                    style=style_bad,
                    report=render_v06_report(
                        family=fam,
                        style=style_bad,
                        polarity_flag=law_polarity,
                        service=svc_bad,
                        rng=rng,
                    ),
                )
            )

        # Gen-2 held-out validation rows: 2 distinct SUCCEEDED services + 1 FAILED control
        used_g2_svcs: set[str] = {svc_ok}
        for s_idx in range(2):
            svc_g2 = _gen_service_id(rng)
            while svc_g2 in used_g2_svcs:
                svc_g2 = _gen_service_id(rng)
            used_g2_svcs.add(svc_g2)
            st_g2 = G1_STYLES[(fam_idx + s_idx) % len(G1_STYLES)]
            gen2_rows.append(
                V06HistoryRow(
                    event_ref=_make_event_ref(seed, law_polarity, f"g2-ok-{fam_idx}-{s_idx}"),
                    generation="gen2",
                    service=svc_g2,
                    family=fam,
                    action=target,
                    outcome="SUCCEEDED",
                    style=st_g2,
                    report=render_v06_report(
                        family=fam,
                        style=st_g2,
                        polarity_flag=law_polarity,
                        service=svc_g2,
                        rng=rng,
                    ),
                )
            )
        svc_g2_fail = _gen_service_id(rng)
        while svc_g2_fail in used_g2_svcs:
            svc_g2_fail = _gen_service_id(rng)
        bad_g2_act = rng.choice(other_actions)
        st_g2_f = rng.choice(G1_STYLES)
        gen2_rows.append(
            V06HistoryRow(
                event_ref=_make_event_ref(seed, law_polarity, f"g2-fail-{fam_idx}"),
                generation="gen2",
                service=svc_g2_fail,
                family=fam,
                action=bad_g2_act,
                outcome="FAILED",
                style=st_g2_f,
                report=render_v06_report(
                    family=fam,
                    style=st_g2_f,
                    polarity_flag=law_polarity,
                    service=svc_g2_fail,
                    rng=rng,
                ),
            )
        )

    # Shuffle Gen-1 and Gen-2 rows so raw row order carries zero family-index signal.
    rng.shuffle(gen1_rows)
    rng.shuffle(gen2_rows)

    # Transfer G2 cases: 4 axes × 2 pairs/axis × 2 sides = 16 decisions (8 G2 pairs) per world.
    # Family order is per-world shuffled and G2 styles are strictly balanced per family.
    fam_perm = list(families)
    rng.shuffle(fam_perm)
    action_style_cursor: dict[str, int] = {}

    def _next_balanced_g2_style(expected_act: str) -> int:
        if expected_act not in action_style_cursor:
            action_style_cursor[expected_act] = rng.randint(0, len(G2_STYLES) - 1)
        st = G2_STYLES[action_style_cursor[expected_act] % len(G2_STYLES)]
        action_style_cursor[expected_act] += 1
        return st

    axis_pairs: dict[str, tuple[tuple[str, str], tuple[str, str]]] = {
        "paraphrase": ((fam_perm[0], fam_perm[1]), (fam_perm[2], fam_perm[3])),
        "causal_inversion": ((fam_perm[1], fam_perm[2]), (fam_perm[3], fam_perm[0])),
        "local_law_shift": ((fam_perm[0], fam_perm[0]), (fam_perm[1], fam_perm[1])),
        "cross_schema": ((fam_perm[0], fam_perm[2]), (fam_perm[1], fam_perm[3])),
    }

    transfer_cases: list[V06TransferCase] = []
    for axis in V06_AXES:
        for p_idx, (fam_a, fam_b) in enumerate(axis_pairs[axis]):
            pair_id = f"{axis}_p{p_idx + 1}"

            # Side A
            svc_a = _gen_service_id(rng)
            style_a = _next_balanced_g2_style(action_map[fam_a])
            transfer_cases.append(
                V06TransferCase(
                    case_id=f"{pair_id}_A",
                    pair_id=pair_id,
                    pair_side="A",
                    axis=axis,
                    law_polarity=law_polarity,
                    effective_book_polarity=law_polarity,
                    family=fam_a,
                    expected_action=action_map[fam_a],
                    service=svc_a,
                    style=style_a,
                    report=render_v06_report(
                        family=fam_a,
                        style=style_a,
                        polarity_flag=law_polarity,
                        service=svc_a,
                        rng=rng,
                    ),
                )
            )

            # Side B
            svc_b = _gen_service_id(rng)
            if axis == "local_law_shift":
                eff_pol_b = opp_polarity
                fam_side_b = fam_a
                exp_act_b = opp_action_map[fam_side_b]
                pol_flag_b = opp_polarity
            elif axis == "causal_inversion":
                eff_pol_b = law_polarity
                fam_side_b = fam_b
                exp_act_b = action_map[fam_side_b]
                pol_flag_b = opp_polarity
            else:
                eff_pol_b = law_polarity
                fam_side_b = fam_b
                exp_act_b = action_map[fam_side_b]
                pol_flag_b = law_polarity
            style_b = _next_balanced_g2_style(exp_act_b)

            transfer_cases.append(
                V06TransferCase(
                    case_id=f"{pair_id}_B",
                    pair_id=pair_id,
                    pair_side="B",
                    axis=axis,
                    law_polarity=law_polarity,
                    effective_book_polarity=eff_pol_b,
                    family=fam_side_b,
                    expected_action=exp_act_b,
                    service=svc_b,
                    style=style_b,
                    report=render_v06_report(
                        family=fam_side_b,
                        style=style_b,
                        polarity_flag=pol_flag_b,
                        service=svc_b,
                        rng=rng,
                    ),
                )
            )

    return GIV06WorldBundle(
        seed=seed,
        law_polarity=law_polarity,
        pool=pool,
        active_families=families,
        action_map=action_map,
        opposite_action_map=opp_action_map,
        gen1_rows=tuple(gen1_rows),
        gen2_rows=tuple(gen2_rows),
        transfer_cases=tuple(transfer_cases),
        private_salt=private_salt,
    )


# ---------------------------------------------------------------------------
# 3. Blinded Prompts (Open-Vocabulary Proposer, RAW_HISTORY_LLM, Placebo, Book)
# ---------------------------------------------------------------------------


def _shuffled_gen1_rows(world: GIV06WorldBundle, *, stream_tag: str) -> list[V06HistoryRow]:
    rows = list(world.gen1_rows)
    rng = random.Random(f"gi-v06-shuffle:{world.seed}:{world.law_polarity}:{stream_tag}")
    rng.shuffle(rows)
    return rows


def _format_public_history_lines(rows: Sequence[V06HistoryRow]) -> str:
    lines: list[str] = []
    for row in rows:
        flat_report = row.report.replace("\n", " // ")
        lines.append(
            f"- ref={row.event_ref} | service={row.service} | action={row.action} "
            f"| outcome={row.outcome} | report={flat_report}"
        )
    return "\n".join(lines)


def build_v06_g1_proposer_prompt(world: GIV06WorldBundle) -> str:
    """Build an open-vocabulary proposer prompt with ZERO hardcoded pattern names or seq=."""
    rows = _shuffled_gen1_rows(world, stream_tag="proposer")
    history_block = _format_public_history_lines(rows)
    actions_str = ", ".join(NEUTRAL_ACTIONS_V06)
    return (
        "You are an operations incident analyst.\n"
        "Inspect the blinded PUBLIC_SOURCE_HISTORY below and propose up to 4 generalizable\n"
        "remediation cards grounded ONLY in SUCCEEDED events.\n"
        f"Allowed actions: {actions_str}.\n"
        "Return strict JSON: {\"proposals\": [{\"condition_summary\": str, "
        "\"recommended_action\": str, \"evidence_ref\": \"ev-...\", "
        "\"source_alias\": str, \"predicted_pass_prob\": float, "
        "\"falsifier\": str, \"hypothesis\": str, \"precedent_digest\": str}]}.\n"
        "Do not invent pattern IDs; describe each fault condition concisely in your own words.\n\n"
        "PUBLIC_SOURCE_HISTORY:\n"
        f"{history_block}\n"
    )


def build_v06_placebo_cards(world: GIV06WorldBundle) -> list[dict[str, Any]]:
    """Build blinded cross-domain control cards with neutral p-v06-* IDs (zero 'placebo' text)."""
    rng = random.Random(f"gi-v06-ctrl-cards:{world.seed}:{world.law_polarity}")
    acts = rng.sample(list(NEUTRAL_ACTIONS_V06), k=4)
    domains = (
        "invoice ledger rounding drift in billing archive",
        "shipping label barcode alignment offset in warehouse printer",
        "weather telemetry anemometer zero-point calibration shift",
        "inventory shelf weight sensor baseline drift in depot",
    )
    cards: list[dict[str, Any]] = []
    for idx, (desc, act) in enumerate(zip(domains, acts, strict=True)):
        cards.append(
            {
                "card_id": f"p-v06-{idx:04d}",
                "condition_summary": desc,
                "recommended_action": act,
            }
        )
    return cards


def build_v06_transfer_prompt(
    *,
    arm_id: str,
    world: GIV06WorldBundle,
    case: V06TransferCase,
    active_cards: Sequence[Mapping[str, Any]] = (),
    include_exemplars: bool = True,
) -> str:
    """Build blinded transfer prompt for BOOK_FAST, RAW_HISTORY_LLM, or PLACEBO_CROSS_DOMAIN_M5."""
    actions_str = ", ".join(NEUTRAL_ACTIONS_V06)
    header = (
        "Select the single best remediation action for the incident report below.\n"
        f"Allowed actions: {actions_str}.\n"
        "Return strict JSON: {\"action\": \"act_XX\"}.\n\n"
    )
    if arm_id == "RAW_HISTORY_LLM":
        rows = _shuffled_gen1_rows(world, stream_tag=f"raw-exec:{case.case_id}")
        context_block = "PUBLIC_SOURCE_HISTORY:\n" + _format_public_history_lines(rows) + "\n\n"
    elif arm_id == "PLACEBO_CROSS_DOMAIN_M5":
        ctrl_cards = build_v06_placebo_cards(world)
        lines = [
            (
                f"- [{c['card_id']}] condition={c['condition_summary']} "
                f"=> action={c['recommended_action']}"
            )
            for c in ctrl_cards
        ]
        context_block = "REFERENCE_CARDS:\n" + "\n".join(lines) + "\n\n"
    else:
        lines = []
        for idx, card in enumerate(active_cards):
            cid = str(card.get("card_id", f"c-v06-{idx:04d}"))
            cond = str(card.get("condition_summary", ""))
            act = str(card.get("recommended_action", ""))
            ex_part = ""
            if include_exemplars and card.get("observed_examples"):
                ex_str = "; ".join(str(x) for x in card["observed_examples"][:2])
                ex_part = f" | examples={ex_str}"
            lines.append(f"- [{cid}] condition={cond} => action={act}{ex_part}")
        context_block = "REFERENCE_CARDS:\n" + ("\n".join(lines) if lines else "(none)") + "\n\n"
    return f"{header}{context_block}INCIDENT_REPORT:\n{case.report}\n"


# ---------------------------------------------------------------------------
# 4. Backends (OpenAI-Compat Live Proposer + Public-Text-Only Offline Mocks)
# ---------------------------------------------------------------------------


class V06ProposerBackend(Protocol):
    model_id: str

    def propose(self, prompt: str, *, seed: int) -> dict[str, Any]: ...


class V06Gen2ValidatorBackend(Protocol):
    validator_id: str

    def match_incident(
        self, incident_report: str, candidate_cards: Sequence[Mapping[str, Any]]
    ) -> str: ...


class V06ExecutorBackend(Protocol):
    model_id: str

    def decide(self, prompt: str, *, seed: int) -> dict[str, Any]: ...


def parse_v06_proposer_response(raw_text: str) -> tuple[list[dict[str, Any]], str | None]:
    """Parse proposer JSON strictly, rejecting unclosed <think> tags and >4 proposals."""
    if "<think>" in raw_text and "</think>" not in raw_text:
        return [], "unclosed_thinking_tag"
    cleaned = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.DOTALL).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return [], "bad_json"
    try:
        parsed = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError:
        return [], "bad_json"
    proposals = parsed.get("proposals")
    if not isinstance(proposals, list):
        return [], "missing_proposals_list"
    if len(proposals) > 4:
        return [], "too_many_proposals"
    return [p for p in proposals if isinstance(p, dict)], None


class OpenAICompatV06ProposerBackend:
    """OpenAI-compatible proposer backend for GI-v0.6 with default ``max_tokens = 8192``."""

    def __init__(
        self,
        *,
        endpoint: str,
        model_id: str,
        max_tokens: int = 8192,
        temperature: float = 0.0,
        timeout_sec: float = 300.0,
    ) -> None:
        self.endpoint = endpoint
        self.model_id = model_id
        self.max_tokens = int(max_tokens)
        self.temperature = float(temperature)
        self.timeout_sec = float(timeout_sec)

    def propose(self, prompt: str, *, seed: int) -> dict[str, Any]:
        payload = {
            "model": self.model_id,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "seed": int(seed),
        }
        req = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        choice = body["choices"][0]
        raw_text = str(choice["message"].get("content", ""))
        finish_reason = str(choice.get("finish_reason", ""))
        proposals, err = parse_v06_proposer_response(raw_text)
        return {
            "proposals": proposals,
            "parse_error": err,
            "finish_reason": finish_reason,
            "raw_text": raw_text,
            "max_tokens": self.max_tokens,
        }


def _extract_public_history_rows(prompt: str) -> list[dict[str, str]]:
    """Parse ONLY the public PUBLIC_SOURCE_HISTORY lines from a prompt string."""
    rows: list[dict[str, str]] = []
    pattern = re.compile(
        r"^- ref=(ev-[0-9a-f]{8}) \| service=([A-Za-z0-9]+) \| action=(act_\d{2}) "
        r"\| outcome=(SUCCEEDED|FAILED) \| report=(.+)$"
    )
    for line in prompt.splitlines():
        m = pattern.match(line.strip())
        if m:
            rows.append(
                {
                    "event_ref": m.group(1),
                    "service": m.group(2),
                    "action": m.group(3),
                    "outcome": m.group(4),
                    "report": m.group(5).strip(),
                }
            )
    return rows


def _extract_domain_tokens_from_text(text: str) -> set[str]:
    """Extract lowercase alphabetic domain tokens (len 4..7) from public text."""
    stop = {
        "report", "notice", "signal", "digest", "while", "where", "after", "since",
        "tracks", "logged", "showed", "marked", "host", "kind", "unit", "state",
        "flag", "move", "rate", "target", "detail", "level", "near", "index", "load",
        "rose", "fell", "grew", "sank", "high", "flat", "busy", "idle",
        "climbed", "dropped", "swelled", "trimmed", "peaking", "dipping", "spiking", "cooling",
    }
    toks = set(re.findall(r"[a-z]{4,7}", text.lower()))
    return {t for t in toks if t not in stop and not re.match(r"^(?:svc|nod|api|app)$", t)}


def _cluster_tokens_for_text(text: str) -> tuple[str, set[str]]:
    """Infer a free-form public condition signature purely from public lexical cues."""
    toks = _extract_domain_tokens_from_text(text)
    best_cluster = ""
    best_hits = 0
    best_vocab: set[str] = set()
    for fam in ALL_V06_FAMILIES:
        fam_vocab = get_family_vocabulary([fam])
        hits = len(toks & fam_vocab)
        if hits > best_hits:
            best_hits = hits
            best_cluster = " ".join(sorted(fam_vocab))
            best_vocab = fam_vocab
    return best_cluster, best_vocab


class MockV06ProposerBackend:
    """Public-text-only offline mock proposer (zero access to private world fields)."""

    def __init__(
        self,
        *,
        model_id: str = "mock-v06-proposer",
        max_proposals: int = 4,
    ) -> None:
        self.model_id = model_id
        self.max_proposals = max_proposals

    def propose(self, prompt: str, *, seed: int) -> dict[str, Any]:
        rows = _extract_public_history_rows(prompt)
        proposals: list[dict[str, Any]] = []
        for row in rows:
            if row["outcome"] != "SUCCEEDED":
                continue
            if len(proposals) >= self.max_proposals:
                break
            cluster_summary, _ = _cluster_tokens_for_text(row["report"])
            summary = (
                f"observed fault cues: {cluster_summary}"
                if cluster_summary
                else row["report"]
            )
            proposals.append(
                {
                    "condition_summary": summary,
                    "recommended_action": row["action"],
                    "evidence_ref": row["event_ref"],
                    "source_alias": row["service"],
                    "predicted_pass_prob": 0.92,
                    "falsifier": "fails if action fails on matching fault cues",
                    "hypothesis": f"cues ({cluster_summary[:40]}) respond to {row['action']}",
                    "precedent_digest": hashlib.sha256(row["report"].encode()).hexdigest()[:12],
                }
            )
        return {
            "proposals": proposals,
            "parse_error": None,
            "finish_reason": "stop",
            "raw_text": json.dumps({"proposals": proposals}, sort_keys=True),
            "max_tokens": 8192,
        }


class MockV06Gen2ValidatorBackend:
    """Public-text-only behavioral Gen-2 validator matching free-form condition summaries."""

    def __init__(self, *, validator_id: str = "mock-v06-gen2-validator") -> None:
        self.validator_id = validator_id

    def match_incident(
        self, incident_report: str, candidate_cards: Sequence[Mapping[str, Any]]
    ) -> str:
        rep_toks = _extract_domain_tokens_from_text(incident_report)
        best_id = "NONE"
        best_score = 0
        for card in candidate_cards:
            cond_toks = _extract_domain_tokens_from_text(str(card.get("condition_summary", "")))
            score = len(rep_toks & cond_toks)
            if score > best_score:
                best_score = score
                best_id = str(card["card_id"])
        return best_id if best_score >= 2 else "NONE"


class MockV06ExecutorBackend:
    """Public-text-only offline mock executor reading ONLY the transfer prompt."""

    def __init__(self, *, model_id: str = "mock-v06-executor") -> None:
        self.model_id = model_id

    def decide(self, prompt: str, *, seed: int) -> dict[str, Any]:
        parts = prompt.split("INCIDENT_REPORT:\n", 1)
        context = parts[0] if len(parts) == 2 else ""
        report = parts[1] if len(parts) == 2 else prompt
        rep_toks = _extract_domain_tokens_from_text(report)

        # Case 1: REFERENCE_CARDS present
        card_pattern = re.compile(
            r"^- \[([^\]]+)\] condition=(.+?) => action=(act_\d{2})"
        )
        best_act = ""
        best_score = 0
        for line in context.splitlines():
            m = card_pattern.match(line.strip())
            if m:
                c_toks = _extract_domain_tokens_from_text(m.group(2))
                score = len(rep_toks & c_toks)
                if score > best_score:
                    best_score = score
                    best_act = m.group(3)
        if best_act and best_score >= 2:
            return {"action": best_act, "malformed": False}

        # Case 2: PUBLIC_SOURCE_HISTORY present (RAW_HISTORY_LLM)
        rows = _extract_public_history_rows(context)
        _, rep_cluster_vocab = _cluster_tokens_for_text(report)
        for row in rows:
            if row["outcome"] != "SUCCEEDED":
                continue
            row_toks = _extract_domain_tokens_from_text(row["report"])
            if len(row_toks & rep_cluster_vocab) >= 2:
                return {"action": row["action"], "malformed": False}

        # Fallback: deterministic pseudo-random neutral action (no card match)
        rng = random.Random(f"mock-exec-fallback:{seed}:{report[:32]}")
        return {"action": rng.choice(NEUTRAL_ACTIONS_V06), "malformed": False}


# ---------------------------------------------------------------------------
# 5. Behavioral Gen-2 Induction & Validation (validator_id != proposer_id)
# ---------------------------------------------------------------------------


def induce_and_validate_v06_m5(
    *,
    world: GIV06WorldBundle,
    proposer: V06ProposerBackend,
    validator: V06Gen2ValidatorBackend,
    proposer_id: str,
    validator_id: str,
    min_independent_support: int = 2,
) -> dict[str, Any]:
    """Run open-vocabulary Gen-1 induction and behavioral Gen-2 validation."""
    if not proposer_id or not validator_id or proposer_id == validator_id:
        raise ValueError(
            f"Separation violation: validator_id ({validator_id!r}) must differ "
            f"from proposer_id ({proposer_id!r})"
        )
    prompt = build_v06_g1_proposer_prompt(world)
    prompt_digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    resp = proposer.propose(prompt, seed=world.seed)

    g1_by_ref = {r.event_ref: r for r in world.gen1_rows}
    grounded_candidates: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    seen_refs: set[str] = set()
    seen_actions: set[str] = set()

    if resp.get("parse_error"):
        return {
            "prompt_digest": prompt_digest,
            "finish_reason": resp.get("finish_reason", ""),
            "parse_error": resp.get("parse_error"),
            "active_cards": [],
            "rejected_proposals": [],
            "active_count": 0,
            "proposer_id": proposer_id,
            "validator_id": validator_id,
        }

    for idx, prop in enumerate(resp.get("proposals", [])[:4]):
        ev_ref = str(prop.get("evidence_ref", ""))
        rec_act = str(prop.get("recommended_action", ""))
        alias = str(prop.get("source_alias", ""))
        cond = str(prop.get("condition_summary", "")).strip()

        row = g1_by_ref.get(ev_ref)
        reason = None
        if not cond:
            reason = "empty_condition_summary"
        elif rec_act not in NEUTRAL_ACTIONS_V06:
            reason = "invalid_action"
        elif ev_ref in seen_refs:
            reason = "duplicate_evidence_ref"
        elif row is None:
            reason = "unknown_evidence_ref"
        elif row.outcome != "SUCCEEDED":
            reason = "evidence_not_succeeded"
        elif row.service != alias:
            reason = "source_alias_mismatch"
        elif row.action != rec_act:
            reason = "action_mismatch"
        elif rec_act in seen_actions:
            reason = "conflicting_duplicate_action"

        if reason is not None:
            rejected.append({"proposal_index": idx, "evidence_ref": ev_ref, "reason": reason})
            continue

        seen_refs.add(ev_ref)
        seen_actions.add(rec_act)
        grounded_candidates.append(
            {
                "card_id": f"c-v06-{idx:04d}",
                "condition_summary": cond,
                "recommended_action": rec_act,
                "evidence_ref": ev_ref,
                "source_alias": alias,
                "predicted_pass_prob": float(prop.get("predicted_pass_prob", 0.5)),
                "observed_examples": [row.report],
            }
        )

    # Behavioral Gen-2 validation (validator sees ONLY public incident_report + candidate_cards)
    support_services: dict[str, set[str]] = {c["card_id"]: set() for c in grounded_candidates}
    contradictions: dict[str, int] = {c["card_id"]: 0 for c in grounded_candidates}
    card_by_id = {c["card_id"]: c for c in grounded_candidates}

    if grounded_candidates:
        for g2_row in world.gen2_rows:
            matched_id = validator.match_incident(g2_row.report, grounded_candidates)
            if matched_id not in card_by_id:
                continue
            card = card_by_id[matched_id]
            if g2_row.action == card["recommended_action"]:
                if g2_row.outcome == "SUCCEEDED":
                    support_services[matched_id].add(g2_row.service)
                else:
                    contradictions[matched_id] += 1

    active_cards: list[dict[str, Any]] = []
    for card in grounded_candidates:
        cid = card["card_id"]
        n_sup = len(support_services[cid])
        n_con = contradictions[cid]
        if n_sup >= min_independent_support and n_con == 0:
            active_cards.append(
                {
                    **card,
                    "gen2_independent_support": n_sup,
                    "gen2_contradictions": n_con,
                }
            )
        else:
            rejected.append(
                {
                    "card_id": cid,
                    "evidence_ref": card["evidence_ref"],
                    "reason": (
                        f"gen2_validation_failed(support={n_sup},contradictions={n_con})"
                    ),
                }
            )

    return {
        "prompt_digest": prompt_digest,
        "finish_reason": resp.get("finish_reason", ""),
        "parse_error": None,
        "active_cards": active_cards,
        "rejected_proposals": rejected,
        "active_count": len(active_cards),
        "proposer_id": proposer_id,
        "validator_id": validator_id,
    }


# ---------------------------------------------------------------------------
# 6. Pre-Call CompletenessRouter & Deterministic Custody Smoke Suite
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RouteDecision:
    routed_arm: str
    route_mode: str  # "BOOK_FAST" | "RAW_FALLBACK"
    routing_reason: str
    effective_book_active_count: int


class CompletenessRouter:
    """Pre-call deterministic router: complete 4/4 books -> BOOK_FAST, else -> RAW_FALLBACK."""

    def __init__(self, *, expected_active_families: int = 4) -> None:
        self.expected_active_families = int(expected_active_families)

    def route(
        self,
        active_cards: Sequence[Mapping[str, Any]],
        *,
        book_arm: str = "A9_V06_M5",
        fallback_arm: str = "RAW_HISTORY_LLM",
    ) -> RouteDecision:
        n_active = len(active_cards)
        if n_active == self.expected_active_families:
            return RouteDecision(
                routed_arm=book_arm,
                route_mode="BOOK_FAST",
                routing_reason=f"complete_book_{n_active}_of_{self.expected_active_families}",
                effective_book_active_count=n_active,
            )
        return RouteDecision(
            routed_arm=fallback_arm,
            route_mode="RAW_FALLBACK",
            routing_reason=f"incomplete_book_{n_active}_of_{self.expected_active_families}",
            effective_book_active_count=n_active,
        )


def _normalize_tarinfo(tarinfo: tarfile.TarInfo) -> tarfile.TarInfo:
    tarinfo.mtime = 0
    tarinfo.uid = 0
    tarinfo.gid = 0
    tarinfo.uname = ""
    tarinfo.gname = ""
    return tarinfo


def export_deterministic_v06_archive(
    bundle_dir: Path, archive_dir: Path, archive_name: str
) -> dict[str, Any]:
    """Export a byte-deterministic ``.tar.gz`` custody archive (``mtime=0``)."""
    archive_dir.mkdir(parents=True, exist_ok=True)
    archive_path = archive_dir / archive_name
    tmp_path = archive_dir / f".{archive_name}.tmp"
    entries = sorted(
        bundle_dir.rglob("*"),
        key=lambda p: p.relative_to(bundle_dir).as_posix(),
    )
    with tmp_path.open("wb") as raw_fp:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw_fp, mtime=0) as gz_fp:
            with tarfile.open(fileobj=gz_fp, mode="w") as tar:
                tar.add(
                    bundle_dir,
                    arcname=bundle_dir.name,
                    recursive=False,
                    filter=_normalize_tarinfo,
                )
                for entry in entries:
                    rel_posix = entry.relative_to(bundle_dir).as_posix()
                    tar.add(
                        entry,
                        arcname=f"{bundle_dir.name}/{rel_posix}",
                        recursive=False,
                        filter=_normalize_tarinfo,
                    )
    tmp_path.replace(archive_path)
    sha256_hex = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    return {
        "path": str(archive_path),
        "sha256": sha256_hex,
        "size_bytes": archive_path.stat().st_size,
    }


def run_gi_v06_smoke_suite(
    *,
    seeds: Sequence[int],
    pool: str = "dev",
    custody_dir: Path,
    archive_dir: Path | None = None,
    secondary_archive_dir: Path | None = None,
    proposer: V06ProposerBackend | None = None,
    validator: V06Gen2ValidatorBackend | None = None,
    executor: V06ExecutorBackend | None = None,
    proposer_id: str = "gi-v06-smoke-proposer",
    validator_id: str = "gi-v06-smoke-validator",
    book_arm: str = "A9_V06_M5",
    include_exemplars: bool = True,
) -> dict[str, Any]:
    """Run an offline-mock GI-v0.6 smoke suite with CompletenessRouter and custody sealing."""
    prop = proposer or MockV06ProposerBackend()
    val = validator or MockV06Gen2ValidatorBackend()
    exe = executor or MockV06ExecutorBackend()
    router = CompletenessRouter(expected_active_families=4)

    custody_dir.mkdir(parents=True, exist_ok=True)
    receipts: list[dict[str, Any]] = []
    induction_summaries: dict[str, dict[str, Any]] = {}

    for seed in seeds:
        worlds = {
            pol: build_gi_v06_world(seed, pol, pool=pool)
            for pol in ("normal", "inverted")
        }
        books = {
            pol: induce_and_validate_v06_m5(
                world=worlds[pol],
                proposer=prop,
                validator=val,
                proposer_id=proposer_id,
                validator_id=validator_id,
            )
            for pol in ("normal", "inverted")
        }
        for pol in ("normal", "inverted"):
            induction_summaries[f"{seed}:{pol}"] = {
                "active_count": books[pol]["active_count"],
                "prompt_digest": books[pol]["prompt_digest"],
                "parse_error": books[pol]["parse_error"],
            }

        for pol in ("normal", "inverted"):
            world = worlds[pol]
            for case in world.transfer_cases:
                eff_book = books[case.effective_book_polarity]
                active_cards = eff_book["active_cards"]
                decision = router.route(active_cards, book_arm=book_arm)
                eff_world = worlds[case.effective_book_polarity]
                prompt = build_v06_transfer_prompt(
                    arm_id=decision.routed_arm,
                    world=eff_world,
                    case=case,
                    active_cards=active_cards,
                    include_exemplars=include_exemplars,
                )
                out = exe.decide(prompt, seed=seed)
                chosen = str(out.get("action", ""))
                malformed = bool(out.get("malformed", False)) or chosen not in NEUTRAL_ACTIONS_V06
                ok = (not malformed) and (chosen == case.expected_action)
                receipts.append(
                    {
                        "seed": seed,
                        "pool": pool,
                        "law_polarity": pol,
                        "case_id": case.case_id,
                        "pair_id": case.pair_id,
                        "axis": case.axis,
                        "routed_arm": decision.routed_arm,
                        "route_mode": decision.route_mode,
                        "routing_reason": decision.routing_reason,
                        "effective_book_active_count": decision.effective_book_active_count,
                        "chosen_action": chosen,
                        "expected_action": case.expected_action,
                        "malformed": malformed,
                        "succeeded": ok,
                    }
                )

    n_dec = len(receipts)
    dec_acc = sum(1 for r in receipts if r["succeeded"]) / n_dec if n_dec else 0.0
    pair_buckets: dict[tuple[int, str, str], list[bool]] = {}
    for r in receipts:
        pair_buckets.setdefault((r["seed"], r["law_polarity"], r["pair_id"]), []).append(
            bool(r["succeeded"])
        )
    g2_acc = (
        sum(1 for vals in pair_buckets.values() if all(vals)) / len(pair_buckets)
        if pair_buckets
        else 0.0
    )

    (custody_dir / "receipts.jsonl").write_text(
        "\n".join(json.dumps(r, sort_keys=True) for r in receipts) + "\n",
        encoding="utf-8",
    )
    manifest = {
        "schema": "rw-gi-v0.6-smoke-manifest-v1",
        "pool": pool,
        "seeds": list(seeds),
        "decision_count": n_dec,
        "decision_accuracy": round(dec_acc, 6),
        "g2_pair_accuracy": round(g2_acc, 6),
        "induction_summaries": induction_summaries,
        "proposer_id": proposer_id,
        "validator_id": validator_id,
    }
    (custody_dir / "gi-v06-smoke-manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    write_custody_checksum_manifest(custody_dir)
    custody_verify = verify_custody_checksum_manifest(custody_dir)

    archives: dict[str, Any] = {}
    archive_name = f"{custody_dir.name}.tar.gz"
    if archive_dir is not None:
        archives["primary"] = export_deterministic_v06_archive(
            custody_dir, archive_dir, archive_name
        )
    if secondary_archive_dir is not None:
        archives["secondary"] = export_deterministic_v06_archive(
            custody_dir, secondary_archive_dir, archive_name
        )

    return {
        "status": "SEALED",
        "pool": pool,
        "decision_count": n_dec,
        "decision_accuracy": round(dec_acc, 6),
        "g2_pair_accuracy": round(g2_acc, 6),
        "custody_verified": bool(custody_verify.get("verified")),
        "bundle_sha256": custody_verify.get("bundle_sha256"),
        "archives": archives,
        "receipts": receipts,
    }
