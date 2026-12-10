"""Per-session sequencer: ordering, gap timer, idempotency, and background compilation."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime
from typing import Any, Callable, Protocol

from app.session import CompiledRuleset, Session, InflightEntry

logger = logging.getLogger("nightwatch.sequencer")

# §10.3 silent-spec decision switch: duplicate comparison ignores received_at.
IGNORE_RECEIVED_AT_ON_DUPLICATE = True


class RuleCompilerProtocol(Protocol):
    async def compile_ruleset(self, ruleset: dict[str, Any]) -> CompiledRuleset: ...


class CompilationFailedError(Exception):
    """Raised when a ruleset fails compilation (mapped to HTTP 422)."""


def canonical_payload(event: dict[str, Any]) -> str:
    """Compute canonical JSON string for duplicate/mismatch comparison."""
    if IGNORE_RECEIVED_AT_ON_DUPLICATE:
        payload = {k: v for k, v in event.items() if k != "received_at"}
    else:
        payload = event
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


ExecuteEventFn = Callable[[Session, dict[str, Any], datetime], tuple[int, dict[str, Any]]]


class Sequencer:
    """Manages all active night sessions and sequences their events."""

    def __init__(
        self,
        compiler: RuleCompilerProtocol,
        execute_event: ExecuteEventFn,
    ) -> None:
        self.sessions: dict[str, Session] = {}
        self._sessions_guard = asyncio.Lock()
        self.compiler = compiler
        self.execute_event = execute_event

    def get_session(self, session_id: str) -> Session | None:
        return self.sessions.get(session_id)

    async def handle_valid_event(
        self,
        event: dict[str, Any],
        ts_dt: datetime,
    ) -> tuple[int, dict[str, Any]]:
        session_id: str = event["session_id"]
        seq: int = event["seq"]
        event_type: str = event["type"]
        canon = canonical_payload(event)

        if event_type == "SESSION_START":
            async with self._sessions_guard:
                session = self.sessions.get(session_id)
                if session is None:
                    session = Session.from_session_start(event)
                    self.sessions[session_id] = session
        else:
            session = self.sessions.get(session_id)
            if session is None:
                return 400, {"error": "UNKNOWN_SESSION"}

        fut: asyncio.Future[tuple[int, dict[str, Any]]]
        async with session.lock:
            # 1. Already completed
            if seq in session.completed:
                c_canon, c_status, c_body = session.completed[seq]
                if canon == c_canon:
                    return c_status, c_body
                return 409, {"error": "PAYLOAD_MISMATCH"}

            # 2. Already skipped due to gap timeout
            if seq in session.skipped:
                return 409, {"error": "STALE_SEQ"}

            # 3. Already inflight (buffered or executing)
            if seq in session.inflight:
                existing = session.inflight[seq]
                if canon == existing.canon:
                    fut = existing.future
                else:
                    return 409, {"error": "PAYLOAD_MISMATCH"}
            # 4. Older than next_expected
            elif seq < session.next_expected:
                return 409, {"error": "STALE_SEQ"}
            else:
                # 5. New valid future or current seq
                loop = asyncio.get_running_loop()
                fut = loop.create_future()
                compile_task: asyncio.Task[CompiledRuleset] | None = None
                if event_type in ("SESSION_START", "RULES_UPDATE"):
                    ruleset_dict = (
                        event["config"]["rules"]
                        if event_type == "SESSION_START"
                        else event["rules"]
                    )
                    compile_task = asyncio.create_task(
                        self.compiler.compile_ruleset(ruleset_dict)
                    )

                entry = InflightEntry(
                    seq=seq,
                    canon=canon,
                    future=fut,
                    arrival_monotonic=time.monotonic(),
                    event=event,
                    ts_dt=ts_dt,
                    compile_task=compile_task,
                )
                session.inflight[seq] = entry
                self._pump_locked(session)

        return await asyncio.shield(fut)

    def _pump_locked(self, session: Session) -> None:
        """Advance gaps if expired, drain all ready CPU events, or launch drain task for compile."""
        while True:
            # Drain synchronous ready events as far as possible
            while session.next_expected in session.inflight:
                entry = session.inflight[session.next_expected]
                if entry.compile_task is not None and not entry.compile_task.done():
                    # Must wait for compilation without holding session.lock
                    entry.executing = True
                    self._cancel_gap_timer_locked(session)
                    if session.drain_task is None or session.drain_task.done():
                        session.drain_task = asyncio.create_task(
                            self._drain_async(session)
                        )
                    return

                self._finish_entry_locked(session, entry)

            # Next expected has NOT arrived. Check if a gap exists.
            if not session.inflight:
                self._cancel_gap_timer_locked(session)
                return

            earliest_arrival = min(e.arrival_monotonic for e in session.inflight.values())
            deadline = earliest_arrival + session.gap_timeout_s
            now = time.monotonic()
            if deadline <= now:
                self._skip_to_next_buffered_locked(session)
                continue

            self._arm_gap_timer_locked(session, deadline)
            return

    def _finish_entry_locked(self, session: Session, entry: InflightEntry) -> None:
        """Complete a single entry synchronously under session.lock."""
        seq = entry.seq
        assert seq == session.next_expected
        entry.executing = True

        if entry.compile_task is not None:
            # compile_task is guaranteed done here
            try:
                compiled_ruleset = entry.compile_task.result()
                session.ruleset = compiled_ruleset
                status, body = self.execute_event(session, entry.event, entry.ts_dt)
            except CompilationFailedError:
                status, body = 422, {"error": "COMPILATION_FAILED"}
                # RL §1.8: 422 takes its seq turn; failed SESSION_START keeps empty rules;
                # failed RULES_UPDATE keeps previous ruleset; neither appends rules update error to history?
                # Wait: RL §1.6.1 says history = every valid, non-duplicate event already processed;
                # non-money RULES_UPDATE failure still counts as seq turn (next_expected advances).
            except Exception as exc:
                logger.exception("Unexpected compilation error on seq %s: %s", seq, exc)
                status, body = 422, {"error": "COMPILATION_FAILED"}
        else:
            status, body = self.execute_event(session, entry.event, entry.ts_dt)

        session.inflight.pop(seq, None)
        session.completed[seq] = (entry.canon, status, body)
        session.next_expected += 1
        if not entry.future.done():
            entry.future.set_result((status, body))

    def _skip_to_next_buffered_locked(self, session: Session) -> None:
        if not session.inflight:
            return
        min_buffered = min(session.inflight.keys())
        for missing_seq in range(session.next_expected, min_buffered):
            session.skipped.add(missing_seq)
        session.next_expected = min_buffered

    def _cancel_gap_timer_locked(self, session: Session) -> None:
        if session.gap_timer_task is not None:
            session.gap_timer_task.cancel()
            session.gap_timer_task = None
            session.gap_timer_deadline = None

    def _arm_gap_timer_locked(self, session: Session, deadline: float) -> None:
        if (
            session.gap_timer_task is not None
            and not session.gap_timer_task.done()
            and session.gap_timer_deadline is not None
            and abs(session.gap_timer_deadline - deadline) < 1e-6
        ):
            return
        self._cancel_gap_timer_locked(session)
        session.gap_timer_deadline = deadline
        session.gap_timer_task = asyncio.create_task(
            self._gap_timer_coro(session, deadline)
        )

    async def _gap_timer_coro(self, session: Session, deadline: float) -> None:
        try:
            delay = deadline - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            async with session.lock:
                if session.gap_timer_task is not asyncio.current_task():
                    return
                session.gap_timer_task = None
                session.gap_timer_deadline = None
                self._pump_locked(session)
        except asyncio.CancelledError:
            return

    async def _drain_async(self, session: Session) -> None:
        """Await pending compile_task without holding session.lock, then resume pumping."""
        while True:
            compile_task: asyncio.Task[CompiledRuleset] | None = None
            async with session.lock:
                entry = session.inflight.get(session.next_expected)
                if entry is None or entry.compile_task is None or entry.compile_task.done():
                    self._pump_locked(session)
                    # Check if _pump_locked stopped at another pending compile_task
                    next_entry = session.inflight.get(session.next_expected)
                    if (
                        next_entry is None
                        or next_entry.compile_task is None
                        or next_entry.compile_task.done()
                    ):
                        session.drain_task = None
                        return
                    compile_task = next_entry.compile_task
                else:
                    compile_task = entry.compile_task

            # Await compilation outside session.lock so other requests/sessions don't block
            try:
                await asyncio.shield(compile_task)
            except Exception:
                pass
