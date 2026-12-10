"""Engine tests: operators, rule combination, pipeline, ledger, holds, freeze, verdicts."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.engine import eval_condition
from tests.conftest import make_asgi_client, make_offline_compiler, make_session_start, make_transfer


def _ts(hour_offset_mins: int) -> str:
    dt = datetime.fromisoformat("2026-12-10T23:50:00+06:00") + timedelta(minutes=hour_offset_mins)
    return dt.isoformat()


def test_operator_semantics_strict_types_and_missing():
    ev = {
        "type": "TRANSFER",
        "amount": 1000,
        "memo": "Gift উপহার",
        "counterparty": {"first_seen": None},
    }
    facts = {
        "counterparty.is_new": True,
        "f.last_memo": None,
    }

    # is_missing
    assert eval_condition({"fact": "f.last_memo", "op": "is_missing", "value": None}, facts, ev) is True
    assert eval_condition({"fact": "event.counterparty.first_seen", "op": "is_missing", "value": None}, facts, ev) is True
    assert eval_condition({"fact": "unknown.score", "op": "is_missing", "value": None}, facts, ev) is True
    assert eval_condition({"fact": "event.amount", "op": "is_missing", "value": None}, facts, ev) is False

    # Missing/null facts return False for ALL other ops, including neq and not_in!
    assert eval_condition({"fact": "f.last_memo", "op": "neq", "value": "x"}, facts, ev) is False
    assert eval_condition({"fact": "f.last_memo", "op": "not_in", "value": ["x"]}, facts, ev) is False
    assert eval_condition({"fact": "f.last_memo", "op": "not_in", "value": []}, facts, ev) is False
    assert eval_condition({"fact": "unknown.score", "op": "neq", "value": 5}, facts, ev) is False

    # Surrounding `not` flips that False to True
    assert eval_condition({"not": {"fact": "f.last_memo", "op": "neq", "value": "x"}}, facts, ev) is True

    # Strict bool vs int: 1 != True
    assert eval_condition({"fact": "counterparty.is_new", "op": "eq", "value": 1}, facts, ev) is False
    assert eval_condition({"fact": "counterparty.is_new", "op": "neq", "value": 1}, facts, ev) is False
    assert eval_condition({"fact": "counterparty.is_new", "op": "gt", "value": 0}, facts, ev) is False
    assert eval_condition({"fact": "event.amount", "op": "in", "value": [True]}, facts, ev) is False
    assert eval_condition({"fact": "event.amount", "op": "not_in", "value": [True]}, facts, ev) is True

    # 1 in [True] -> False, True in [1] -> False
    ev_one = {"amount": 1}
    assert eval_condition({"fact": "event.amount", "op": "in", "value": [True]}, {}, ev_one) is False
    assert eval_condition({"fact": "counterparty.is_new", "op": "in", "value": [1]}, facts, ev) is False

    # Empty lists/groups
    assert eval_condition({"fact": "event.amount", "op": "in", "value": []}, facts, ev) is False
    assert eval_condition({"fact": "event.amount", "op": "not_in", "value": []}, facts, ev) is True
    assert eval_condition({"all": []}, facts, ev) is True
    assert eval_condition({"any": []}, facts, ev) is False

    # contains_any: NFC normalization, case-insensitive, empty string matches any present string
    assert eval_condition({"fact": "event.memo", "op": "contains_any", "value": ["উপহার"]}, facts, ev) is True
    assert eval_condition({"fact": "event.memo", "op": "contains_any", "value": ["GIFT"]}, facts, ev) is True
    assert eval_condition({"fact": "event.memo", "op": "contains_any", "value": [""]}, facts, ev) is True
    assert eval_condition({"fact": "event.memo", "op": "contains_any", "value": []}, facts, ev) is False
    assert eval_condition({"fact": "event.amount", "op": "contains_any", "value": [""]}, facts, ev) is False

    # String eq is case-sensitive, no trim
    assert eval_condition({"fact": "event.memo", "op": "eq", "value": "gift উপহার"}, facts, ev) is False
    assert eval_condition({"fact": "event.memo", "op": "eq", "value": "Gift উপহার"}, facts, ev) is True


@pytest.mark.asyncio
async def test_priority_tiebreak_stop_combination_and_default_hold_capacity():
    cache = {
        "r_b": {
            "when": {"fact": "event.amount", "op": "gte", "value": 100},
            "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False},
            "stop": False,
        },
        "r_a": {
            "when": {"fact": "event.amount", "op": "gte", "value": 100},
            "then": {"decision": "HOLD", "reason": "NONE", "freeze": False},
            "stop": False,
        },
        "r_c": {
            "when": {"fact": "event.amount", "op": "gte", "value": 500},
            "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": False},
            "stop": True,
        },
        "r_d": {
            "when": {"fact": "event.amount", "op": "gte", "value": 500},
            "then": {"decision": "APPROVE", "reason": "CARD_TESTING", "freeze": False},
            "stop": False,
        },
        "r_disabled": {
            "when": {"fact": "f.card_30m", "op": "gte", "value": 0},
            "then": {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": True},
            "stop": True,
        },
    }
    rules = {
        "version": "R-1",
        "default": {"decision": "HOLD", "reason": "DORMANT_REACTIVATION"},
        "rules": [
            {"id": "B", "priority": 10, "enabled": True, "text": "r_b"},
            {"id": "A", "priority": 10, "enabled": True, "text": "r_a"},
            {"id": "C", "priority": 20, "enabled": True, "text": "r_c"},
            {"id": "D", "priority": 30, "enabled": True, "text": "r_d"},
            {"id": "DIS", "priority": 1, "enabled": False, "text": "r_disabled"},
        ],
    }

    compiler = make_offline_compiler(cache)
    async with make_asgi_client(compiler) as client:
        # hold_capacity_per_hour = 1
        await client.post(
            "/decide",
            json=make_session_start(rules=rules, hold_capacity_per_hour=1),
        )

        # seq 2: amount=600 matches A (NONE), B (MULE_ACTIVITY), C (DECLINE/MULE_ACTIVITY, stop=True).
        # D is skipped because C stopped. Severity DECLINE wins; reasons deduped -> ["MULE_ACTIVITY"]
        r2 = await client.post("/decide", json=make_transfer(seq=2, ts=_ts(0), amount=600))
        d2 = r2.json()
        assert d2["decision"] == "DECLINE"
        assert d2["matched_rules"] == ["A", "B", "C"]
        assert d2["reason_codes"] == ["MULE_ACTIVITY"]
        assert d2["actions"] == []
        assert d2["balance_after"] == 100000
        assert "f.card_30m" not in d2["facts"]  # disabled rule fact excluded

        # seq 3: amount=200 matches A (HOLD/NONE), B (HOLD/MULE_ACTIVITY). Uses 1st hold of hour 23
        r3 = await client.post("/decide", json=make_transfer(seq=3, ts=_ts(1), amount=200))
        d3 = r3.json()
        assert d3["decision"] == "HOLD"
        assert d3["matched_rules"] == ["A", "B"]
        assert d3["reason_codes"] == ["NONE" if False else "MULE_ACTIVITY"]
        assert d3["balance_after"] == 99800

        # seq 4: amount=50 -> 0 matches -> default is HOLD -> hits capacity 1 -> becomes APPROVE / HOLD_CAPACITY_EXCEEDED
        r4 = await client.post("/decide", json=make_transfer(seq=4, ts=_ts(2), amount=50))
        d4 = r4.json()
        assert d4["decision"] == "APPROVE"
        assert d4["matched_rules"] == []
        assert d4["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
        assert d4["balance_after"] == 99750

        # seq 5: across midnight into hour 00 -> capacity resets for new Dhaka hour!
        r5 = await client.post("/decide", json=make_transfer(seq=5, ts=_ts(15), amount=50))
        d5 = r5.json()
        assert d5["decision"] == "HOLD"
        assert d5["reason_codes"] == ["DORMANT_REACTIVATION"]
        assert d5["balance_after"] == 99700


@pytest.mark.asyncio
async def test_ledger_holds_internal_freeze_salary_and_confirmed_fraud():
    cache = {
        "hold_internal": {
            "when": {"fact": "event.rail", "op": "eq", "value": "INTERNAL"},
            "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False},
            "stop": True,
        },
        "freeze_big": {
            "when": {"fact": "event.amount", "op": "gte", "value": 80000},
            "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True},
            "stop": True,
        },
        "check_fraud_payee": {
            "when": {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True},
            "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": False},
            "stop": True,
        },
    }
    rules = {
        "version": "R-1",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {"id": "R-FRZ", "priority": 10, "enabled": True, "text": "freeze_big"},
            {"id": "R-CF", "priority": 15, "enabled": True, "text": "check_fraud_payee"},
            {"id": "R-HI", "priority": 20, "enabled": True, "text": "hold_internal"},
        ],
    }

    async with make_asgi_client(make_offline_compiler(cache)) as client:
        await client.post("/decide", json=make_session_start(rules=rules))

        # seq 2: Approved INTERNAL transfer 10000 from A-1 to A-2 -> credits A-2 immediately
        # Wait: R-HI holds all INTERNAL transfers! Let's send NPSB or hold INTERNAL first:
        # seq 2: INTERNAL 10000 from A-1 to A-2 -> HOLD -> A-1=90000, A-2 still 50000
        r2 = await client.post(
            "/decide",
            json=make_transfer(seq=2, ts=_ts(0), account_id="A-1", amount=10000, rail="INTERNAL", cp_account="A-2"),
        )
        assert r2.json()["decision"] == "HOLD"
        assert r2.json()["balance_after"] == 90000

        # seq 3: ANALYST_VERDICT LEGIT on seq 2 -> credits A-2 (+10000 => 60000)
        r3 = await client.post(
            "/decide",
            json={
                "session_id": "S-1",
                "seq": 3,
                "type": "ANALYST_VERDICT",
                "ts": _ts(1),
                "received_at": _ts(1),
                "ref_seq": 2,
                "verdict": "LEGIT",
            },
        )
        assert r3.status_code == 200 and r3.json()["decision"] == "ACK"

        # Verify A-2 has 60000 via a small transfer from A-2 -> X-200
        r4 = await client.post(
            "/decide",
            json=make_transfer(seq=4, ts=_ts(2), account_id="A-2", customer_id="C-2", amount=5000, rail="NPSB", cp_account="X-200"),
        )
        assert r4.json()["decision"] == "APPROVE"
        assert r4.json()["balance_after"] == 55000

        # seq 5: FRAUD verdict on seq 4 (which was APPROVED, not held!) -> marks X-200 as confirmed_fraud!
        r5 = await client.post(
            "/decide",
            json={
                "session_id": "S-1",
                "seq": 5,
                "type": "ANALYST_VERDICT",
                "ts": _ts(3),
                "received_at": _ts(3),
                "ref_seq": 4,
                "verdict": "FRAUD",
            },
        )
        assert r5.status_code == 200

        # seq 6: Transfer from A-2 to X-200 now sees counterparty.confirmed_fraud == True -> DECLINE!
        r6 = await client.post(
            "/decide",
            json=make_transfer(seq=6, ts=_ts(4), account_id="A-2", customer_id="C-2", amount=1000, rail="NPSB", cp_account="X-200"),
        )
        assert r6.json()["decision"] == "DECLINE"
        assert r6.json()["facts"]["counterparty.confirmed_fraud"] is True

        # seq 7: HOLD on INTERNAL A-1 -> A-2 (5000), then FRAUD verdict releases A-1's reserved 5000
        r7 = await client.post(
            "/decide",
            json=make_transfer(seq=7, ts=_ts(5), account_id="A-1", amount=5000, rail="INTERNAL", cp_account="A-2"),
        )
        assert r7.json()["balance_after"] == 85000
        await client.post(
            "/decide",
            json={
                "session_id": "S-1",
                "seq": 8,
                "type": "ANALYST_VERDICT",
                "ts": _ts(6),
                "received_at": _ts(6),
                "ref_seq": 7,
                "verdict": "FRAUD",
            },
        )

        # seq 9: Freeze A-1 via amount >= 80000 (90000 available, so reaches step 4 -> freeze!)
        r9 = await client.post(
            "/decide",
            json=make_transfer(seq=9, ts=_ts(7), account_id="A-1", amount=85000, rail="NPSB", cp_account="X-300"),
        )
        assert r9.json()["decision"] == "DECLINE"
        assert r9.json()["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
        assert r9.json()["balance_after"] == 90000  # released 5000 + declined 85000

        # seq 10: Money-out on frozen A-1 -> step 2 ACCOUNT_FROZEN (no facts)
        r10 = await client.post(
            "/decide",
            json=make_transfer(seq=10, ts=_ts(8), account_id="A-1", amount=100, rail="NPSB"),
        )
        assert r10.json()["decision"] == "DECLINE"
        assert r10.json()["reason_codes"] == ["ACCOUNT_FROZEN"]
        assert "facts" not in r10.json()

        # seq 11: SALARY_CREDIT into frozen A-1 still credits!
        r11 = await client.post(
            "/decide",
            json={
                "session_id": "S-1",
                "seq": 11,
                "type": "SALARY_CREDIT",
                "ts": _ts(9),
                "received_at": _ts(9),
                "customer": {
                    "id": "C-1",
                    "segment": "SALARIED",
                    "age_band": "26-35",
                    "account_age_days": 365,
                    "last_active_days": 1,
                    "avg_monthly_out": 20000,
                    "home_geo": "Dhaka",
                },
                "account_id": "A-1",
                "amount": 10000,
                "source": "ACME Corp",
            },
        )
        assert r11.json()["decision"] == "APPROVE"
        assert r11.json()["balance_after"] == 100000
