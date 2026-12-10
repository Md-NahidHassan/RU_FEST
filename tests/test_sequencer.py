"""Sequencer tests: OOO, gaps, STALE_SEQ, duplicates, PAYLOAD_MISMATCH, concurrency, isolation, fuzz."""

from __future__ import annotations

import asyncio
import copy
import random
from datetime import datetime, timedelta
from typing import Any

import pytest

from app.compiler import RuleCompiler
from app.sequencer import CompilationFailedError
from tests.conftest import (
    make_asgi_client,
    make_offline_compiler,
    make_session_start,
    make_transfer,
)


def _ts_plus(mins: int) -> str:
    dt = datetime.fromisoformat("2026-12-10T22:00:00+06:00") + timedelta(minutes=mins)
    return dt.isoformat()


@pytest.mark.asyncio
async def test_ooo_and_duplicate_after_rules_update():
    cache = {
        "r1": {
            "when": {"fact": "event.amount", "op": "gte", "value": 50000},
            "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False},
            "stop": True,
        },
        "r2": {
            "when": {"fact": "event.amount", "op": "gte", "value": 100},
            "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": False},
            "stop": True,
        },
    }
    compiler = make_offline_compiler(cache)
    rules_1 = {
        "version": "R-1",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [{"id": "R1", "priority": 10, "enabled": True, "text": "r1"}],
    }
    rules_2 = {
        "version": "R-2",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [{"id": "R2", "priority": 10, "enabled": True, "text": "r2"}],
    }

    async with make_asgi_client(compiler) as client:
        r = await client.post("/decide", json=make_session_start(rules=rules_1))
        assert r.status_code == 200

        t2 = make_transfer(seq=2, ts=_ts_plus(2), amount=500)
        t3 = make_transfer(seq=3, ts=_ts_plus(3), amount=600)

        # Send seq 3 first, then seq 2 40ms later
        async def send_t3():
            return await client.post("/decide", json=t3)

        async def send_t2():
            await asyncio.sleep(0.04)
            return await client.post("/decide", json=t2)

        r3, r2 = await asyncio.gather(send_t3(), send_t2())
        assert r2.status_code == 200 and r2.json()["balance_after"] == 99500
        assert r3.status_code == 200 and r3.json()["balance_after"] == 98900
        orig_r2 = r2.json()

        # RULES_UPDATE seq 4
        r4 = await client.post(
            "/decide",
            json={
                "session_id": "S-1",
                "seq": 4,
                "type": "RULES_UPDATE",
                "ts": _ts_plus(4),
                "received_at": _ts_plus(4),
                "rules": rules_2,
            },
        )
        assert r4.status_code == 200

        # Duplicate of seq 2 after RULES_UPDATE (even with different received_at!) returns exact original body
        t2_dup = copy.deepcopy(t2)
        t2_dup["received_at"] = _ts_plus(10)
        r2_dup = await client.post("/decide", json=t2_dup)
        assert r2_dup.status_code == 200
        assert r2_dup.json() == orig_r2

        # Different payload for seq 2 -> 409 PAYLOAD_MISMATCH
        t2_diff = copy.deepcopy(t2)
        t2_diff["amount"] = 501
        r2_diff = await client.post("/decide", json=t2_diff)
        assert r2_diff.status_code == 409
        assert r2_diff.json() == {"error": "PAYLOAD_MISMATCH"}


@pytest.mark.asyncio
async def test_gap_skip_multiple_gaps_and_late_copy_excluded_from_history():
    cache = {
        "cnt": {
            "when": {"fact": "f.out_count_30m", "op": "gte", "value": 1},
            "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False},
            "stop": True,
        }
    }
    compiler = make_offline_compiler(cache)
    rules = {
        "version": "R-1",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [{"id": "R-CNT", "priority": 10, "enabled": True, "text": "cnt"}],
    }

    async with make_asgi_client(compiler) as client:
        r = await client.post(
            "/decide",
            json=make_session_start(rules=rules, gap_timeout_ms=150),
        )
        assert r.status_code == 200

        # seq 2 missing; seq 4 missing; send seq 5 first, then 60ms later send seq 3
        t3 = make_transfer(seq=3, ts=_ts_plus(3), amount=1000)
        t5 = make_transfer(seq=5, ts=_ts_plus(5), amount=1000)

        async def send_t5():
            return await client.post("/decide", json=t5)

        async def send_t3():
            await asyncio.sleep(0.06)
            return await client.post("/decide", json=t3)

        r5, r3 = await asyncio.gather(send_t5(), send_t3())
        assert r3.status_code == 200
        assert r3.json()["facts"]["f.out_count_30m"] == 0
        assert r5.status_code == 200
        assert r5.json()["facts"]["f.out_count_30m"] == 1

        # Late copy of skipped seq 2 -> STALE_SEQ and must NOT enter history
        t2_late = make_transfer(seq=2, ts=_ts_plus(2), amount=1000)
        r2_late = await client.post("/decide", json=t2_late)
        assert r2_late.status_code == 409
        assert r2_late.json() == {"error": "STALE_SEQ"}

        # Late copy of skipped seq 4 -> STALE_SEQ
        t4_late = make_transfer(seq=4, ts=_ts_plus(4), amount=1000)
        r4_late = await client.post("/decide", json=t4_late)
        assert r4_late.status_code == 409
        assert r4_late.json() == {"error": "STALE_SEQ"}

        # Next seq 6 should see only seq 3 and seq 5 (count == 2, not 3 or 4)
        t6 = make_transfer(seq=6, ts=_ts_plus(6), amount=1000)
        r6 = await client.post("/decide", json=t6)
        assert r6.status_code == 200
        assert r6.json()["facts"]["f.out_count_30m"] == 2


@pytest.mark.asyncio
async def test_duplicate_while_buffered_and_mismatch_while_buffered():
    async with make_asgi_client() as client:
        await client.post("/decide", json=make_session_start(gap_timeout_ms=200))

        t3 = make_transfer(seq=3, ts=_ts_plus(3), amount=1000)
        t3_mismatch = make_transfer(seq=3, ts=_ts_plus(3), amount=9999)
        t2 = make_transfer(seq=2, ts=_ts_plus(2), amount=500)

        async def send_t3_a():
            return await client.post("/decide", json=t3)

        async def send_t3_b():
            await asyncio.sleep(0.03)
            return await client.post("/decide", json=t3)

        async def send_t3_bad():
            await asyncio.sleep(0.05)
            return await client.post("/decide", json=t3_mismatch)

        async def send_t2():
            await asyncio.sleep(0.08)
            return await client.post("/decide", json=t2)

        r3a, r3b, r3bad, r2 = await asyncio.gather(
            send_t3_a(), send_t3_b(), send_t3_bad(), send_t2()
        )
        assert r2.status_code == 200
        assert r3a.status_code == 200
        assert r3b.status_code == 200
        assert r3a.json() == r3b.json()
        assert r3a.json()["balance_after"] == 98500
        assert r3bad.status_code == 409
        assert r3bad.json() == {"error": "PAYLOAD_MISMATCH"}


@pytest.mark.asyncio
async def test_slow_rules_update_does_not_get_skipped_and_duplicate_422():
    class SlowFailCompiler(RuleCompiler):
        async def compile_ruleset(self, ruleset: dict[str, Any]):
            if ruleset["version"] == "R-SLOW":
                await asyncio.sleep(0.25)  # Longer than gap_timeout_ms=100ms
                return await super().compile_ruleset(ruleset)
            if ruleset["version"] == "R-BAD":
                raise CompilationFailedError("boom")
            return await super().compile_ruleset(ruleset)

    compiler = SlowFailCompiler(
        llm_client=make_offline_compiler().llm,
        initial_cache={
            "slow_rule": {
                "when": {"fact": "event.amount", "op": "gte", "value": 500},
                "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False},
                "stop": True,
            }
        },
    )

    async with make_asgi_client(compiler) as client:
        await client.post("/decide", json=make_session_start(gap_timeout_ms=100))

        # seq 2 is slow RULES_UPDATE (250ms > 100ms gap_timeout_ms), seq 3 arrives behind it
        ru2 = {
            "session_id": "S-1",
            "seq": 2,
            "type": "RULES_UPDATE",
            "ts": _ts_plus(2),
            "received_at": _ts_plus(2),
            "rules": {
                "version": "R-SLOW",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [{"id": "R1", "priority": 1, "enabled": True, "text": "slow_rule"}],
            },
        }
        t3 = make_transfer(seq=3, ts=_ts_plus(3), amount=1000)

        async def send_ru2():
            return await client.post("/decide", json=ru2)

        async def send_t3():
            await asyncio.sleep(0.03)
            return await client.post("/decide", json=t3)

        r2, r3 = await asyncio.gather(send_ru2(), send_t3())
        assert r2.status_code == 200
        assert r3.status_code == 200
        assert r3.json()["decision"] == "HOLD"
        assert r3.json()["matched_rules"] == ["R1"]

        # Failing RULES_UPDATE seq 4 -> 422, duplicate returns 422, previous ruleset stays live
        ru4 = {
            "session_id": "S-1",
            "seq": 4,
            "type": "RULES_UPDATE",
            "ts": _ts_plus(4),
            "received_at": _ts_plus(4),
            "rules": {
                "version": "R-BAD",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [{"id": "R-BAD", "priority": 1, "enabled": True, "text": "bad"}],
            },
        }
        r4 = await client.post("/decide", json=ru4)
        assert r4.status_code == 422
        assert r4.json() == {"error": "COMPILATION_FAILED"}

        r4_dup = await client.post("/decide", json=ru4)
        assert r4_dup.status_code == 422
        assert r4_dup.json() == {"error": "COMPILATION_FAILED"}

        t5 = make_transfer(seq=5, ts=_ts_plus(5), amount=1000)
        r5 = await client.post("/decide", json=t5)
        assert r5.status_code == 200
        assert r5.json()["decision"] == "HOLD"


@pytest.mark.asyncio
async def test_30_concurrent_money_outs_and_session_isolation():
    async with make_asgi_client() as client:
        # Session 1 has 10000 balance; 30 concurrent transfers of 1000 each -> max 10 approved!
        await client.post(
            "/decide",
            json=make_session_start(
                session_id="S-CONC",
                accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 10000}],
            ),
        )
        # Session 2 runs in parallel with 50000 balance on same account id A-1
        await client.post(
            "/decide",
            json=make_session_start(
                session_id="S-ISO",
                accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 50000}],
            ),
        )

        tasks_conc = [
            client.post(
                "/decide",
                json=make_transfer(session_id="S-CONC", seq=i, ts=_ts_plus(i), amount=1000),
            )
            for i in range(2, 32)
        ]
        tasks_iso = [
            client.post(
                "/decide",
                json=make_transfer(session_id="S-ISO", seq=i, ts=_ts_plus(i), amount=5000),
            )
            for i in range(2, 7)
        ]

        results = await asyncio.gather(*(tasks_conc + tasks_iso))
        conc_res = results[:30]
        iso_res = results[30:]

        approved_conc = [r.json() for r in conc_res if r.json()["decision"] == "APPROVE"]
        declined_conc = [r.json() for r in conc_res if r.json()["decision"] == "DECLINE"]
        assert len(approved_conc) == 10
        assert len(declined_conc) == 20
        assert all(d["reason_codes"] == ["INSUFFICIENT_FUNDS"] for d in declined_conc)
        assert all(d["balance_after"] == 0 for d in declined_conc)

        # Isolated session S-ISO approved all 5 transfers of 5000 -> balance_after 25000
        assert all(r.json()["decision"] == "APPROVE" for r in iso_res)
        assert iso_res[-1].json()["balance_after"] == 25000


@pytest.mark.asyncio
async def test_randomized_fuzz_against_inorder_oracle():
    rng = random.Random(42)
    cache = {
        "cnt_rule": {
            "when": {"fact": "f.out_count_15m", "op": "gte", "value": 2},
            "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False},
            "stop": True,
        }
    }
    rules = {
        "version": "R-FUZZ",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [{"id": "R-F", "priority": 10, "enabled": True, "text": "cnt_rule"}],
    }

    events = [make_session_start(session_id="S-FUZZ", rules=rules, gap_timeout_ms=120)]
    for s in range(2, 22):
        events.append(make_transfer(session_id="S-FUZZ", seq=s, ts=_ts_plus(s), amount=1000 + s))

    # Drop seq 6 and seq 13; shuffle waves of size 3; inject duplicates
    dropped = {6, 13}
    kept = [e for e in events[1:] if e["seq"] not in dropped]

    # Oracle: run kept events strictly in order on a fresh app
    oracle_responses: dict[int, dict[str, Any]] = {}
    async with make_asgi_client(make_offline_compiler(cache)) as oracle_client:
        await oracle_client.post("/decide", json=events[0])
        for ev in kept:
            resp = await oracle_client.post("/decide", json=ev)
            oracle_responses[ev["seq"]] = resp.json()

    # Fuzz run: send waves shuffled, wait briefly between waves so gap timer resolves drops
    async with make_asgi_client(make_offline_compiler(cache)) as fuzz_client:
        await fuzz_client.post("/decide", json=events[0])
        waves = [kept[i : i + 4] for i in range(0, len(kept), 4)]
        for wave in waves:
            shuffled = list(wave)
            rng.shuffle(shuffled)
            # Duplicate one item in wave
            dup = copy.deepcopy(shuffled[0])
            dup["received_at"] = _ts_plus(99)
            batch = shuffled + [dup]
            resps = await asyncio.gather(*(fuzz_client.post("/decide", json=e) for e in batch))
            for ev, resp in zip(batch, resps):
                assert resp.status_code == 200
                assert resp.json() == oracle_responses[ev["seq"]]

        # Late dropped copies arrive after gaps have been skipped -> STALE_SEQ
        for dseq in dropped:
            late = next(e for e in events if e["seq"] == dseq)
            r = await fuzz_client.post("/decide", json=late)
            assert r.status_code == 409
            assert r.json() == {"error": "STALE_SEQ"}
