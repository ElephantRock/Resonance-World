"""Regression tests for the independent review findings on PR #311.

Each test class maps to one review finding. These tests fail on commit
``c75bb430`` and must pass on every follow-up commit.
"""

from __future__ import annotations

import json
import sqlite3

import pytest

from resonance_world.experimental_runtime.kernel import WorldKernel
from resonance_world.experimental_runtime.scenario import (
    ScriptedPolicy,
    build_machine,
    drive,
    start_kernel,
)
from resonance_world.experimental_runtime.store import KernelStore

# Fixed commitment key for file-backed stores that must survive reopening.
TEST_KEY = bytes(range(16, 48))


def test_duplicate_decision_is_rejected_after_being_recorded() -> None:
    """P0-3: the answered set must be updated once a decision is recorded."""

    store = KernelStore()
    kernel = start_kernel(store)
    request = kernel.request_decision()
    kernel.record_decision(request, {"action": "harvest"}, model_id="test-model")

    with pytest.raises(ValueError, match="already answered"):
        kernel.record_decision(request, {"action": "maintain"}, model_id="test-model")

    second = [event for event in kernel.events() if event.kind == "agent_decision"]
    assert len(second) == 1
    assert second[0].payload["decision"]["action"] == "harvest"


def test_forged_request_from_another_branch_is_rejected() -> None:
    parent_store = KernelStore()
    parent = start_kernel(parent_store)
    drive(parent, ticks=5, policy=ScriptedPolicy())
    child = parent.fork("child")

    request = parent.request_decision()
    with pytest.raises(ValueError, match="different branch"):
        child.record_decision(request, {"action": "harvest"}, model_id="test-model")


def test_stale_request_is_rejected_after_the_world_advances() -> None:
    store = KernelStore()
    kernel = start_kernel(store)
    request = kernel.request_decision()
    kernel.advance()

    with pytest.raises(ValueError, match="stale"):
        kernel.record_decision(request, {"action": "harvest"}, model_id="test-model")


def test_request_not_matching_latest_observation_is_rejected() -> None:
    store = KernelStore()
    kernel = start_kernel(store)
    first = kernel.request_decision()
    second = kernel.request_decision()
    assert first.request_id != second.request_id

    with pytest.raises(ValueError, match="latest recorded observation"):
        kernel.record_decision(first, {"action": "harvest"}, model_id="test-model")
    kernel.record_decision(second, {"action": "harvest"}, model_id="test-model")


def test_answered_requests_survive_resume() -> None:
    store = KernelStore()
    kernel = start_kernel(store)
    policy = ScriptedPolicy()
    drive(kernel, ticks=10, policy=policy)
    kernel.checkpoint("head")

    resumed = WorldKernel.resume(
        store=store, branch_id="main", machine=build_machine(), checkpoint_name="head"
    )
    answered = resumed._answered_observations
    assert len(answered) == 2  # ticks 4 and 9 carry decisions

    stale = resumed.request_decision()
    # A reconstructed kernel must not accept the pre-resume answered set as new.
    assert stale.observation_seq not in answered
    resumed.record_decision(stale, {"action": "maintain"}, model_id="test-model")
    with pytest.raises(ValueError, match="already answered"):
        resumed.record_decision(stale, {"action": "harvest"}, model_id="test-model")


def test_forged_request_id_is_rejected() -> None:
    """P0: a fabricated id must not bypass the one-answer guarantee."""

    from resonance_world.experimental_runtime.views import DecisionRequest

    store = KernelStore()
    kernel = start_kernel(store)
    request = kernel.request_decision()
    kernel.record_decision(request, {"action": "harvest"}, model_id="test-model")

    forged = DecisionRequest(
        request_id="forged-" + "0" * 32,
        branch_id=request.branch_id,
        tick=request.tick,
        observation_seq=request.observation_seq,
        observation=request.observation,
    )
    with pytest.raises(ValueError, match="identity does not match"):
        kernel.record_decision(forged, {"action": "maintain"}, model_id="test-model")

    decisions = [event for event in kernel.events() if event.kind == "agent_decision"]
    assert len(decisions) == 1


def test_same_observation_cannot_be_answered_twice_under_a_new_identity() -> None:
    from resonance_world.experimental_runtime.views import DecisionRequest

    store = KernelStore()
    kernel = start_kernel(store)
    request = kernel.request_decision()
    kernel.record_decision(request, {"action": "harvest"}, model_id="test-model")

    # A second, honestly derived request for the same observation (correct
    # canonical id, same observation_seq and tick) must still be rejected:
    # the observation event itself is consumed exactly once.
    replayed = DecisionRequest(
        request_id=request.request_id,
        branch_id="main",
        tick=request.tick,
        observation_seq=request.observation_seq,
        observation=request.observation,
    )
    with pytest.raises(ValueError, match="already answered"):
        kernel.record_decision(replayed, {"action": "maintain"}, model_id="test-model")


# ---------------------------------------------------------------------------
# P0-4: atomicity of world transition and storage
# ---------------------------------------------------------------------------


class _FailingStore(KernelStore):
    """A store whose next append can be made to fail on demand."""

    def __init__(self) -> None:
        super().__init__()
        self.fail_next = False
        self.failures = 0

    def append_event(self, branch_id, event, *, sealed_payload=None):  # type: ignore[override]
        if self.fail_next:
            self.fail_next = False
            self.failures += 1
            import sqlite3

            raise sqlite3.OperationalError("injected storage failure")
        return super().append_event(branch_id, event, sealed_payload=sealed_payload)


def test_world_does_not_advance_when_storage_fails() -> None:
    """P0-4: a failed append must leave the live engine at the logged state."""

    store = _FailingStore()
    kernel = start_kernel(store)
    first = kernel.emit("world_effect", {"tick": 0})
    hash_after_first = kernel.state_hash()
    count_after_first = kernel.event_count

    store.fail_next = True
    with pytest.raises(sqlite3.OperationalError, match="injected"):
        kernel.emit("world_effect", {"tick": 0})

    assert kernel.state_hash() == hash_after_first
    assert kernel.event_count == count_after_first
    assert len(kernel.events()) == count_after_first

    # The failed sequence number is not consumed: the next event takes it.
    second = kernel.emit("world_effect", {"tick": 0})
    assert second.seq == first.seq + 1
    assert kernel.event_count == count_after_first + 1


def test_sealed_state_is_not_committed_when_storage_fails() -> None:
    store = _FailingStore()
    kernel = start_kernel(store)
    drive(kernel, ticks=4, policy=ScriptedPolicy())
    sealed_before = dict(kernel._sealed)
    state_hash = kernel.state_hash()
    store_count = store.event_count("main")

    store.fail_next = True
    kernel.schedule(
        "assessment",
        {"epoch": 99, "stress": 9},
        source="external",
        visibility="private",
    )
    with pytest.raises(sqlite3.OperationalError, match="injected"):
        kernel.advance()

    assert kernel.state_hash() == state_hash
    assert kernel._sealed == sealed_before
    assert store.event_count("main") == store_count


def test_log_stays_verifiable_after_recovered_storage_failure() -> None:
    from resonance_world.experimental_runtime.replay import replay_branch

    store = _FailingStore()
    kernel = start_kernel(store)
    drive(kernel, ticks=6, policy=ScriptedPolicy())
    store.fail_next = True
    with pytest.raises(sqlite3.OperationalError, match="injected"):
        kernel.emit("world_effect", {"tick": kernel.tick})
    drive(kernel, ticks=2, policy=ScriptedPolicy())

    result = replay_branch(store, "main", build_machine())
    assert result.final_state_sha256 == kernel.state_hash()
    assert result.all_checkpoints_matched or not result.checkpoint_verifications


def test_partial_sqlite_failure_rolls_back_the_whole_append() -> None:
    """P0: a failure on the sealed INSERT must not leave the event row."""

    store = KernelStore()
    kernel = start_kernel(store)
    drive(kernel, ticks=4, policy=ScriptedPolicy())
    next_seq = store.event_count("main")
    before = store.event_count("main")

    # Pre-seed a conflicting sealed row for exactly the next sequence, so
    # the event INSERT succeeds and the sealed INSERT fails.
    store._conn.execute(
        "INSERT INTO sealed_payloads (branch_id, seq, payload, payload_sha256, recorded_at) "
        "VALUES ('main', ?, '{}', 'conflict', 'test')",
        (next_seq,),
    )
    store._conn.commit()

    kernel.schedule(
        "assessment",
        {"epoch": 99, "stress": 3},
        source="external",
        visibility="private",
    )
    with pytest.raises(ValueError, match="rolled back"):
        kernel.advance()

    assert store.event_count("main") == before  # no orphan event row committed
    row = store._conn.execute(
        "SELECT payload FROM sealed_payloads WHERE branch_id = 'main' AND seq = ?",
        (next_seq,),
    ).fetchone()
    assert row[0] == "{}"  # pre-existing sealed row untouched

    # The connection is clean: a public append at that seq succeeds.
    repaired = kernel.emit("world_effect", {"tick": kernel.tick})
    assert repaired.seq == next_seq
    assert store.event_count("main") == before + 1


def test_advance_failure_keeps_queued_events_for_retry() -> None:
    """P0: a mid-drain storage failure must not discard queued drafts."""

    store = _FailingStore()
    kernel = start_kernel(store)
    for index in range(3):
        kernel.schedule("world_effect", {"index": index})

    store.fail_next = True
    with pytest.raises(sqlite3.OperationalError, match="injected"):
        kernel.advance()

    assert kernel._scheduler.pending() == 3  # failed draft requeued, none lost
    assert store.failures == 1

    kernel.advance()  # retry completes the same three drafts, once each
    effects = [event for event in kernel.events() if event.kind == "world_effect"]
    assert [event.payload["index"] for event in effects] == [0, 1, 2]
    assert kernel._scheduler.pending() == 0


# ---------------------------------------------------------------------------
# P1: event payload immutability through returned references
# ---------------------------------------------------------------------------


def test_recorded_event_payload_is_read_only_at_every_depth() -> None:
    store = KernelStore()
    kernel = start_kernel(store)
    drive(kernel, ticks=5, policy=ScriptedPolicy())

    decision = next(event for event in kernel.events() if event.kind == "agent_decision")
    with pytest.raises(TypeError):
        decision.payload["injected"] = True
    with pytest.raises(TypeError):
        decision.payload["decision"]["action"] = "forged"

    effects = next(event for event in kernel.events() if event.kind == "world_effect")
    with pytest.raises(TypeError):
        effects.payload["injected"] = True


def test_observation_events_are_read_only_through_the_view() -> None:
    store = KernelStore()
    kernel = start_kernel(store)
    drive(kernel, ticks=2, policy=ScriptedPolicy())

    request = kernel.request_decision()
    target = request.observation.new_events[-1]
    with pytest.raises(TypeError):
        target.payload["injected"] = True


def test_frozen_event_round_trips_replay_unchanged() -> None:
    from resonance_world.experimental_runtime.replay import replay_branch

    store = KernelStore()
    kernel = start_kernel(store)
    drive(kernel, ticks=10, policy=ScriptedPolicy())

    result = replay_branch(store, "main", build_machine())
    assert result.final_state_sha256 == kernel.state_hash()
    assert result.recorded_agent_decisions == 2


# ---------------------------------------------------------------------------
# Round 3, item 1: fingerprint covers every execution constant
# ---------------------------------------------------------------------------


def test_fingerprint_distinguishes_constants_when_bytecode_is_identical() -> None:
    """Round 3 P1: identical co_code with different co_consts must differ."""

    from resonance_world.experimental_runtime.machine import StateMachine

    namespace_a = {"__name__": "rw_const_test"}
    namespace_b = {"__name__": "rw_const_test"}
    exec(
        "def world_rule(state, event, sealed):\n"
        "    checked = event.tick + 1\n"
        "    return state\n",
        namespace_a,
    )
    exec(
        "def world_rule(state, event, sealed):\n"
        "    checked = event.tick + 2\n"
        "    return state\n",
        namespace_b,
    )
    fn_a = namespace_a["world_rule"]
    fn_b = namespace_b["world_rule"]

    # Reproduction preconditions from the review: same bytecode, different
    # constants, no retrievable source.
    assert fn_a.__code__.co_code == fn_b.__code__.co_code
    assert fn_a.__code__.co_consts != fn_b.__code__.co_consts

    machine_a = StateMachine()
    machine_b = StateMachine()
    machine_a.register("tick", fn_a)
    machine_b.register("tick", fn_b)
    assert machine_a.fingerprint() != machine_b.fingerprint()

    # And the guard holds end to end: a branch recorded under machine_a
    # cannot be resumed or replayed under machine_b.
    store = KernelStore()
    kernel = WorldKernel.create(
        "consts-test", machine_a, store=store, branch_id="consts-test"
    )
    kernel.advance(2)
    with pytest.raises(ValueError, match="fingerprint"):
        WorldKernel.resume(store=store, branch_id="consts-test", machine=machine_b)
    with pytest.raises(ValueError, match="fingerprint"):
        from resonance_world.experimental_runtime.replay import replay_branch

        replay_branch(store, "consts-test", machine_b)


def test_fingerprint_covers_rules_version_and_external_dependencies() -> None:
    from resonance_world.experimental_runtime.machine import StateMachine

    def _build(rules_version: str, dependencies: dict[str, str] | None = None) -> StateMachine:
        machine = StateMachine(rules_version=rules_version, external_dependencies=dependencies)
        machine.register("tick", _reducer_a)
        return machine

    baseline = _build("g1-v9-rules-v1", {"provider": "zai"})
    assert _build("g1-v9-rules-v1", {"provider": "zai"}).fingerprint() == baseline.fingerprint()
    assert _build("g1-v9-rules-v2", {"provider": "zai"}).fingerprint() != baseline.fingerprint()
    assert _build("g1-v9-rules-v1", {"provider": "other"}).fingerprint() != baseline.fingerprint()
    assert _build("g1-v9-rules-v1").fingerprint() != baseline.fingerprint()

    with pytest.raises(ValueError, match="rules_version"):
        StateMachine(rules_version="")


# ---------------------------------------------------------------------------
# Round 3, item 2: payload representation unified across live and replay
# ---------------------------------------------------------------------------


def test_replay_sees_the_same_frozen_payload_types_as_live() -> None:
    """Round 3 P1: a list payload must reach reducers as a tuple in both paths."""

    import dataclasses

    from resonance_world.experimental_runtime.events import WorldEvent
    from resonance_world.experimental_runtime.kernel import WorldKernel
    from resonance_world.experimental_runtime.replay import replay_state
    from resonance_world.experimental_runtime.state import WorldState

    def listy_reducer(state: WorldState, event: WorldEvent, sealed: object) -> WorldState:
        public = dict(state.public)
        public["items_type"] = type(event.payload["items"]).__name__
        return dataclasses.replace(state, public=public)

    machine = build_machine()
    machine.register("listy", listy_reducer)

    store = KernelStore()
    kernel = WorldKernel.create(
        "listy-test",
        machine,
        store=store,
        branch_id="listy-test",
        initial_public={"items_type": ""},
        initial_private={},
    )
    kernel.emit("listy", {"items": [1, 2, 3]})

    # Live execution sees the frozen (tuple) representation.
    assert kernel.state.public["items_type"] == "tuple"

    replayed = replay_state(store, "listy-test", machine)
    # Replay must see exactly the same representation and hash.
    assert replayed.public["items_type"] == "tuple"
    from resonance_world.experimental_runtime.state import full_state_bytes

    assert full_state_bytes(replayed) == full_state_bytes(kernel.state)


# ---------------------------------------------------------------------------
# P0-1: confidentiality of sealed payloads and state digests
# ---------------------------------------------------------------------------


def _kernel_with_secret_kind(store) -> WorldKernel:
    """A kernel whose machine also reduces an opaque private 'secret' kind."""

    machine = build_machine()
    machine.register("secret", lambda state, event, sealed: state)
    return WorldKernel.create(
        "secret-test",
        machine,
        store=store,
        initial_public={"stock": 1},
        initial_private={"hidden_threshold": 6},
    )


def test_low_entropy_sealed_payload_cannot_be_brute_forced(tmp_path) -> None:
    """P0-1: a short secret must not be guessable from its commitment."""

    from resonance_world.adapters import sha256_json

    alphabet = "K7AB"  # includes the true secret; 16-candidate space
    secret = "K7"
    store = KernelStore(tmp_path / "world.sqlite3")
    kernel = _kernel_with_secret_kind(store)
    kernel.emit("secret", {"code": secret}, source="external", visibility="private")

    sealed_event = next(
        event for event in store.iter_events("main") if event.visibility == "private"
    )
    commitment = sealed_event.payload_sha256

    # Bare digests verify guesses directly: none may match, even the true one.
    assert sha256_json({"code": secret}) != commitment
    keyed_matches = []
    for first in alphabet:
        for second in alphabet:
            guess = {"code": first + second}
            assert sha256_json(guess) != commitment
            if store.commit_payload(guess) == commitment:
                keyed_matches.append(guess["code"])

    # A key holder can verify the true payload; a keyless attacker cannot
    # test any guess against the published commitment at all.
    assert keyed_matches == [secret]


def test_public_log_and_state_digests_carry_no_sealed_plaintext(tmp_path) -> None:
    import sqlite3

    store = KernelStore(tmp_path / "world.sqlite3")
    kernel = _kernel_with_secret_kind(store)
    kernel.emit("secret", {"code": "K7"}, source="external", visibility="private")
    kernel.state_hash()
    store.close()

    connection = sqlite3.connect(str(tmp_path / "world.sqlite3"))
    rows = connection.execute(
        "SELECT payload FROM events WHERE branch_id = 'main'"
    ).fetchall()
    connection.close()
    for row in rows:
        assert row[0] is None or "K7" not in row[0]


def test_commitment_key_custody_modes(tmp_path) -> None:
    from resonance_world.experimental_runtime.store import KernelStore as KS

    key = bytes(range(16, 48))
    first = KS(commitment_key=key)
    second = KS(commitment_key=key)
    assert first.commitment_key == key
    assert first.commit_payload({"x": 1}) == second.commit_payload({"x": 1})

    world_path = tmp_path / "custody.sqlite3"
    persisted = KS(world_path, commitment_key=key, persist_commitment_key=True)
    persisted.close()
    reopened = KS(world_path)
    assert reopened.commitment_key == key

    with pytest.raises(ValueError, match="does not match"):
        KS(world_path, commitment_key=bytes(range(48, 80)))


def test_invalid_commitment_keys_are_rejected() -> None:
    from resonance_world.experimental_runtime.store import KernelStore as KS

    with pytest.raises(ValueError, match="16 to 64 bytes"):
        KS(commitment_key=b"short")
    with pytest.raises(ValueError, match="16 to 64 bytes"):
        KS(commitment_key=b"x" * 65)


def test_legacy_store_files_are_rejected(tmp_path) -> None:
    import sqlite3

    world_path = tmp_path / "legacy.sqlite3"
    store = KernelStore(world_path)
    store.close()
    connection = sqlite3.connect(str(world_path))
    connection.execute(
        "UPDATE meta SET value = 'world-kernel-store-v1' WHERE key = 'schema_version'"
    )
    connection.commit()
    connection.close()

    from resonance_world.experimental_runtime.store import KernelStore as KS

    with pytest.raises(ValueError, match="schema"):
        KS(world_path)


# ---------------------------------------------------------------------------
# P0-2: external anchoring defeats fully recomputed rewrites
# ---------------------------------------------------------------------------


def _recompute_all_internal_digests(connection, branch_id: str) -> None:
    """Simulate a malicious local rewrite: rewrite an event payload and
    recompute every internal digest so the log is self-consistent."""

    from resonance_world.adapters import sha256_json
    from resonance_world.experimental_runtime.events import event_digest

    row = connection.execute(
        "SELECT seq, tick, kind, source, visibility, depends_on, payload_sha256 "
        "FROM events WHERE branch_id = ? AND visibility = 'public' LIMIT 1",
        (branch_id,),
    ).fetchone()
    new_payload = '{"rewritten": true}'
    depends_on = tuple(json.loads(row[5]))
    record_digest = event_digest(
        seq=row[0],
        tick=row[1],
        kind=row[2],
        source=row[3],
        visibility=row[4],
        payload_sha256=sha256_json(json.loads(new_payload)),
        depends_on=depends_on,
    )
    connection.execute(
        "UPDATE events SET payload = ?, payload_sha256 = ?, event_sha256 = ? "
        "WHERE branch_id = ? AND seq = ?",
        (
            new_payload,
            sha256_json(json.loads(new_payload)),
            record_digest,
            branch_id,
            row[0],
        ),
    )
    connection.commit()


def test_anchor_detects_fully_recomputed_rewrite(tmp_path) -> None:
    from resonance_world.experimental_runtime.anchoring import verify_log_anchor

    world_path = tmp_path / "world.sqlite3"
    store = KernelStore(world_path, commitment_key=TEST_KEY)
    kernel = start_kernel(store)
    drive(kernel, ticks=6, policy=ScriptedPolicy())
    anchor = kernel.log_anchor()
    assert anchor["event_count"] == store.event_count("main")
    store.close()

    connection = sqlite3.connect(str(world_path))
    _recompute_all_internal_digests(connection, "main")
    connection.close()

    reopened = KernelStore(world_path, commitment_key=TEST_KEY)
    # Internal consistency passes: every stored digest verifies.
    rewritten_events = reopened.iter_events("main")
    # ...but the externally held anchor exposes the rewrite.
    assert verify_log_anchor(rewritten_events, anchor, branch_id="main") is False
    assert reopened.log_anchor("main") != anchor


def test_anchor_is_stable_and_scope_bound() -> None:
    from resonance_world.experimental_runtime.anchoring import verify_log_anchor

    store = KernelStore()
    kernel = start_kernel(store)
    drive(kernel, ticks=4, policy=ScriptedPolicy())
    anchor = kernel.log_anchor()

    same = WorldKernel.resume(store=store, branch_id="main", machine=build_machine())
    assert verify_log_anchor(same.events(), anchor, branch_id="main") is True
    assert verify_log_anchor(same.events()[:-1], anchor, branch_id="main") is False


def test_anchor_rejects_cross_branch_and_identity_substitution() -> None:
    """P1: a log from another branch or world must fail anchor verification."""

    from resonance_world.experimental_runtime.anchoring import verify_log_anchor

    store = KernelStore()
    parent = start_kernel(store)
    drive(parent, ticks=4, policy=ScriptedPolicy())
    child = parent.fork("branch-1")
    drive(child, ticks=2, policy=ScriptedPolicy())

    parent_anchor = parent.log_anchor()
    # The child log can never satisfy an anchor bound to the parent branch,
    # scenario identity, and genesis commitment.
    assert verify_log_anchor(child.events(), parent_anchor, branch_id="branch-1") is False
    assert verify_log_anchor(child.events(), parent_anchor, branch_id="main") is False
    assert (
        verify_log_anchor(
            parent.events(),
            parent_anchor,
            branch_id="main",
            scenario_id=parent.scenario_id,
            genesis_state_sha256=store.get_branch("main").genesis_state_sha256,
        )
        is True
    )


def test_machine_fingerprint_covers_reducer_code_not_just_names() -> None:
    """P1: a changed reducer body must change the fingerprint."""

    from resonance_world.experimental_runtime.machine import StateMachine

    namespace_a = {"__name__": "rw_fp_test"}
    namespace_b = {"__name__": "rw_fp_test"}
    exec("def world_rule(state, event, sealed):\n    return state\n", namespace_a)
    exec(
        "def world_rule(state, event, sealed):\n"
        "    return None\n"
        "    return state\n",
        namespace_b,
    )
    machine_a = StateMachine()
    machine_b = StateMachine()
    machine_a.register("tick", namespace_a["world_rule"])
    machine_b.register("tick", namespace_b["world_rule"])

    # Same module and qualname, different executed content.
    assert machine_a.fingerprint() != machine_b.fingerprint()

    # Deterministic across rebuilds of the same registry.
    machine_a_again = StateMachine()
    machine_a_again.register("tick", namespace_a["world_rule"])
    assert machine_a.fingerprint() == machine_a_again.fingerprint()


def test_recorded_machine_fingerprint_cannot_be_repointed(tmp_path) -> None:
    from resonance_world.experimental_runtime.machine import StateMachine

    store = KernelStore(tmp_path / "world.sqlite3", commitment_key=TEST_KEY)
    kernel = start_kernel(store)
    recorded = store.machine_fingerprint("main")

    other = StateMachine()
    other.register("tick", _reducer_a)
    with pytest.raises(ValueError, match="cannot be updated"):
        store.set_machine_fingerprint("main", other.fingerprint())

    # The original identity is intact and still verifies.
    assert store.machine_fingerprint("main") == recorded
    resumed = WorldKernel.resume(store=store, branch_id="main", machine=build_machine())
    assert resumed.event_count == kernel.event_count


# ---------------------------------------------------------------------------
# P1: transition-machine identity and checkpoint cross-proof
# ---------------------------------------------------------------------------


def _reducer_a(state, event, sealed):
    return state


def _reducer_b(state, event, sealed):
    return state


def test_resume_rejects_a_different_reducer_registry(tmp_path) -> None:
    from resonance_world.experimental_runtime.machine import StateMachine

    store = KernelStore()
    kernel = start_kernel(store)
    drive(kernel, ticks=5, policy=ScriptedPolicy())

    other = StateMachine()
    for kind in build_machine().kinds():
        other.register(kind, _reducer_a)
    with pytest.raises(ValueError, match="fingerprint"):
        WorldKernel.resume(store=store, branch_id="main", machine=other)

    from resonance_world.experimental_runtime.replay import replay_branch

    with pytest.raises(ValueError, match="fingerprint"):
        replay_branch(store, "main", other)


def test_resume_proves_checkpoint_matches_the_log(tmp_path) -> None:
    import dataclasses

    from resonance_world.experimental_runtime.checkpoints import Checkpoint

    store = KernelStore()
    kernel = start_kernel(store)
    drive(kernel, ticks=5, policy=ScriptedPolicy())
    head_count = kernel.event_count
    earlier_state = dataclasses.replace(kernel.state, tick=2, event_count=2)
    forged = Checkpoint.build(
        branch_id="main",
        name="forged",
        state=earlier_state,
        state_digest=store.commit_state(earlier_state),
    )
    # Count is forged to the head so the head-only guard passes; the store's
    # own digest verification passes because the snapshot is internally
    # consistent. The log cross-proof must still reject it.
    object.__setattr__(forged, "event_count", head_count)
    store.save_checkpoint(forged)

    with pytest.raises(ValueError, match="does not match the state rebuilt"):
        WorldKernel.resume(
            store=store, branch_id="main", machine=build_machine(), checkpoint_name="forged"
        )


# ---------------------------------------------------------------------------
# P1: pending scheduler queue, deep immutability, payload isolation
# ---------------------------------------------------------------------------


def test_checkpoint_and_fork_reject_pending_scheduled_events() -> None:
    store = KernelStore()
    kernel = start_kernel(store)
    kernel.schedule("world_effect", {"tick": 0})

    with pytest.raises(ValueError, match="pending scheduled events"):
        kernel.checkpoint("mid")
    with pytest.raises(ValueError, match="pending scheduled events"):
        kernel.fork("child")

    kernel.advance()
    kernel.checkpoint("after-advance")
    kernel.fork("child")


def test_state_compartments_are_deeply_immutable() -> None:
    store = KernelStore()
    kernel = start_kernel(store)
    drive(kernel, ticks=2, policy=ScriptedPolicy())

    with pytest.raises(TypeError):
        kernel.state.public["stock"] = 999
    with pytest.raises(TypeError):
        kernel.state.private["hidden_threshold"] = 0

    # Reducers still build fresh state through replace; hashing is unchanged.
    before = kernel.state_hash()
    drive(kernel, ticks=1, policy=ScriptedPolicy())
    assert kernel.state_hash() != before


def test_recorded_payloads_do_not_alias_caller_state() -> None:
    store = KernelStore()
    kernel = start_kernel(store)

    payload = {"tick": 0, "note": "original"}
    event = kernel.emit("world_effect", payload)
    payload["note"] = "mutated-after-record"

    assert event.payload is not None
    assert event.payload["note"] == "original"
    assert kernel.events()[event.seq].payload["note"] == "original"


# ---------------------------------------------------------------------------
# Review round 4 (Codex PR #311 findings): canonical frozenset constants,
# observation watermark on resume, tuple payload freezing, genesis checkpoints
# ---------------------------------------------------------------------------


def test_machine_fingerprint_is_stable_across_hash_seeds_for_frozenset_consts() -> None:
    """P1: frozenset constants in co_consts must not depend on PYTHONHASHSEED."""

    import os
    import subprocess
    import sys

    snippet = (
        "from resonance_world.experimental_runtime.machine import StateMachine\n"
        "def _membership_reducer(state, event, sealed):\n"
        "    if event.kind in {'alpha', 'beta', 'gamma', 'delta'}:\n"
        "        return state\n"
        "    return state\n"
        "m = StateMachine(rules_version='test-v1')\n"
        "m.register('alpha', _membership_reducer)\n"
        "print(m.fingerprint())\n"
    )
    fingerprints = []
    for seed in ("1", "2", "42", "999"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        proc = subprocess.run(
            [sys.executable, "-c", snippet],
            capture_output=True,
            text=True,
            check=True,
            env=env,
        )
        fingerprints.append(proc.stdout.strip())
    assert len(set(fingerprints)) == 1


def test_pending_decision_request_survives_checkpoint_and_resume(tmp_path) -> None:
    """P2: resume() must restore _last_observation_seq so pending requests work."""

    db_path = tmp_path / "pending-decision.sqlite"
    key = b"pending-decision-commitment-key!"
    store = KernelStore(db_path, commitment_key=key)
    kernel = start_kernel(store)
    kernel.advance(ticks=1)
    request = kernel.request_decision()
    kernel.checkpoint("pending-decision")
    store.close()

    reopened = KernelStore(db_path, commitment_key=key)
    try:
        resumed = WorldKernel.resume(
            store=reopened,
            branch_id="main",
            machine=build_machine(),
            checkpoint_name="pending-decision",
        )
        # Watermark restored: no duplicate already-observed events in observe().
        assert resumed.observe().new_events == ()
        decision_event = resumed.record_decision(
            request, {"action": "harvest"}, model_id="test-model"
        )
        assert decision_event.kind == "agent_decision"
        assert decision_event.depends_on == (request.observation_seq,)

        # One-answer guarantee still holds after resume (and across log-only resume).
        with pytest.raises(ValueError, match="already answered"):
            resumed.record_decision(request, {"action": "harvest"}, model_id="test-model")
        resumed_log_only = WorldKernel.resume(
            store=reopened, branch_id="main", machine=build_machine()
        )
        with pytest.raises(ValueError, match="already answered"):
            resumed_log_only.record_decision(
                request, {"action": "harvest"}, model_id="test-model"
            )
    finally:
        reopened.close()


def test_frozen_event_recursively_freezes_nested_mappings_inside_tuples() -> None:
    """P2: tuple elements in payloads must be recursively frozen like lists."""

    store = KernelStore()
    kernel = start_kernel(store)

    event = kernel.emit("world_effect", {"tick": 0, "items": ({"x": 1}, [{"y": 2}])})
    assert event.payload is not None
    with pytest.raises(TypeError):
        event.payload["items"][0]["x"] = 999
    with pytest.raises(TypeError):
        event.payload["items"][1][0]["y"] = 999
    assert kernel.events()[event.seq].payload["items"][0]["x"] == 1


def test_replay_verifies_genesis_checkpoint_before_and_after_events() -> None:
    """P2: replay_branch must verify checkpoints taken at event_count == 0."""

    from resonance_world.experimental_runtime.replay import replay_branch

    store = KernelStore()
    kernel = start_kernel(store)
    kernel.checkpoint("genesis")

    # Genesis-only branch (0 events)
    empty_replay = replay_branch(store, "main", build_machine())
    assert empty_replay.event_count == 0
    assert empty_replay.all_checkpoints_matched
    assert [cp.name for cp in empty_replay.checkpoint_verifications] == ["genesis"]

    # After subsequent events are recorded, genesis + later checkpoints both verify.
    drive(kernel, ticks=3, policy=ScriptedPolicy())
    kernel.checkpoint("after-three")
    full_replay = replay_branch(store, "main", build_machine())
    assert full_replay.all_checkpoints_matched
    assert [cp.name for cp in full_replay.checkpoint_verifications] == [
        "genesis",
        "after-three",
    ]
    assert full_replay.checkpoint_verifications[0].event_count == 0
