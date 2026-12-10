"""Comprehensive tests for all 49 feature keywords + 8 built-in facts (57 total)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest

from app.engine import execute_event
from app.features import compute_fact
from app.keywords import BUILTINS, FEATURES
from app.session import Session
from tests.conftest import make_customer, make_session_start, make_transfer


BASE_TS = datetime.fromisoformat("2026-12-10T22:00:00+06:00")


def _ts(seconds: int) -> tuple[datetime, str]:
    dt = BASE_TS + timedelta(seconds=seconds)
    return dt, dt.isoformat()


def _new_session(balance: int = 500000) -> Session:
    return Session.from_session_start(
        make_session_start(
            accounts=[
                {"account_id": "A-1", "customer_id": "C-1", "balance": balance},
                {"account_id": "A-2", "customer_id": "C-2", "balance": balance},
                {"account_id": "A-3", "customer_id": "C-3", "balance": balance},
            ]
        )
    )


def _exec(session: Session, seq: int, ev_type: str, seconds: int, **kwargs: Any) -> dict[str, Any]:
    dt, ts_str = _ts(seconds)
    ev: dict[str, Any] = {
        "session_id": "S-1",
        "seq": seq,
        "type": ev_type,
        "ts": ts_str,
        "received_at": ts_str,
    }
    ev.update(kwargs)
    _status, body = execute_event(session, ev, dt)
    return body


def _fact(session: Session, keyword: str, ev: dict[str, Any], seconds: int) -> Any:
    dt, ts_str = _ts(seconds)
    ev = dict(ev)
    ev.setdefault("ts", ts_str)
    return compute_fact(keyword, session, ev, dt, int(dt.timestamp()))


def _login(
    session: Session,
    seq: int,
    seconds: int,
    *,
    cid: str = "C-1",
    device_id: str = "D-1",
    success: bool = False,
    geo: str = "Dhaka",
) -> None:
    _exec(
        session,
        seq,
        "LOGIN",
        seconds,
        customer=make_customer(cid=cid),
        device_id=device_id,
        geo=geo,
        success=success,
    )


def _mfs(
    session: Session,
    seq: int,
    seconds: int,
    *,
    account_id: str = "A-1",
    cid: str = "C-1",
    amount: int = 1000,
    agent_id: str = "AG-1",
    geo: str = "Dhaka",
    memo: str | None = None,
    has_memo_key: bool = False,
) -> None:
    kwargs: dict[str, Any] = dict(
        customer=make_customer(cid=cid),
        account_id=account_id,
        amount=amount,
        agent_id=agent_id,
        geo=geo,
    )
    if memo is not None or has_memo_key:
        kwargs["memo"] = memo
    _exec(session, seq, "MFS_CASHOUT", seconds, **kwargs)


def _card(
    session: Session,
    seq: int,
    seconds: int,
    *,
    account_id: str = "A-1",
    cid: str = "C-1",
    card_id: str = "CARD-1",
    amount: int = 50,
    entry_mode: str = "ONLINE",
) -> None:
    _exec(
        session,
        seq,
        "CARD_TXN",
        seconds,
        customer=make_customer(cid=cid),
        account_id=account_id,
        amount=amount,
        card_id=card_id,
        merchant={"id": "M-1", "category": "GROCERY", "country": "BD"},
        entry_mode=entry_mode,
    )


def _bill(session: Session, seq: int, seconds: int, *, account_id: str = "A-1", amount: int = 500) -> None:
    _exec(
        session,
        seq,
        "BILL_PAY",
        seconds,
        customer=make_customer(cid="C-1"),
        account_id=account_id,
        amount=amount,
        biller_category="ELECTRICITY",
    )


def _transfer(
    session: Session,
    seq: int,
    seconds: int,
    *,
    account_id: str = "A-1",
    cid: str = "C-1",
    amount: int = 1000,
    device_id: str = "D-1",
    cp_account: str = "X-1",
    first_seen: str | None = None,
    memo: str | None = None,
    has_memo_key: bool = False,
) -> None:
    dt, ts_str = _ts(seconds)
    ev = make_transfer(
        seq=seq,
        ts=ts_str,
        account_id=account_id,
        customer_id=cid,
        amount=amount,
        device_id=device_id,
        cp_account=cp_account,
        first_seen=first_seen,
        memo=memo,
    )
    if has_memo_key and memo is None:
        ev["memo"] = None
    execute_event(session, ev, dt)


# ---------------------------------------------------------------------------
# Built-ins (8 tests)
# ---------------------------------------------------------------------------


def test_builtin_account_balance():
    s = _new_session(balance=50000)
    ev = make_transfer(amount=1000)
    assert _fact(s, "account.balance", ev, 100) == 50000
    assert _fact(s, "account.balance", {"type": "LOGIN", "account_id": "A-1"}, 100) is None


def test_builtin_txn_hour():
    s = _new_session()
    ev = make_transfer()
    assert _fact(s, "txn.hour", ev, 0) == 22
    assert _fact(s, "txn.hour", ev, 3 * 3600) == 1
    assert _fact(s, "txn.hour", {"type": "LOGIN"}, 0) is None


def test_builtin_txn_geo_is_home():
    s = _new_session()
    assert _fact(s, "txn.geo_is_home", make_transfer(geo="Dhaka"), 10) is True
    assert _fact(s, "txn.geo_is_home", make_transfer(geo="Sylhet"), 10) is False
    assert _fact(s, "txn.geo_is_home", {"type": "BILL_PAY", "customer": make_customer()}, 10) is None


def test_builtin_txn_amount_pct_of_monthly_avg():
    s = _new_session()
    ev = make_transfer(amount=15000, customer=make_customer(avg_monthly_out=20000))
    assert _fact(s, "txn.amount_pct_of_monthly_avg", ev, 10) == 75
    ev_zero = make_transfer(amount=50, customer=make_customer(avg_monthly_out=0))
    assert _fact(s, "txn.amount_pct_of_monthly_avg", ev_zero, 10) == 5000


def test_builtin_counterparty_is_new():
    s = _new_session()
    assert _fact(s, "counterparty.is_new", make_transfer(first_seen=None), 10) is True
    assert _fact(s, "counterparty.is_new", make_transfer(first_seen="2026-12-01"), 10) is False
    assert _fact(s, "counterparty.is_new", {"type": "MFS_CASHOUT"}, 10) is None


def test_builtin_counterparty_first_seen_days():
    s = _new_session()
    assert _fact(s, "counterparty.first_seen_days", make_transfer(first_seen=None), 10) is None
    assert _fact(s, "counterparty.first_seen_days", make_transfer(first_seen="2026-12-05"), 10) == 5
    # After midnight (+3h -> 2026-12-11)
    assert _fact(s, "counterparty.first_seen_days", make_transfer(first_seen="2026-12-05"), 3 * 3600) == 6


def test_builtin_counterparty_confirmed_fraud():
    s = _new_session()
    ev = make_transfer(cp_account="X-BAD")
    assert _fact(s, "counterparty.confirmed_fraud", ev, 10) is False
    _transfer(s, 2, 10, cp_account="X-BAD")
    _exec(s, 3, "ANALYST_VERDICT", 20, ref_seq=2, verdict="FRAUD")
    assert _fact(s, "counterparty.confirmed_fraud", ev, 30) is True


def test_builtin_counterparty_mins_since_beneficiary_add():
    s = _new_session()
    ev = make_transfer(cp_account="X-BEN")
    assert _fact(s, "counterparty.mins_since_beneficiary_add", ev, 100) is None
    _exec(
        s,
        2,
        "BENEFICIARY_ADD",
        100,
        customer=make_customer(cid="C-1"),
        beneficiary={"account_id": "X-BEN", "bank": "DBBL", "name": "Ben"},
    )
    assert _fact(s, "counterparty.mins_since_beneficiary_add", ev, 100 + 119) == 1
    assert _fact(s, "counterparty.mins_since_beneficiary_add", ev, 100 + 120) == 2


# ---------------------------------------------------------------------------
# Features (all 49 keywords + boundary / edge checks)
# ---------------------------------------------------------------------------


def test_feature_agents_90m_inclusive():
    s = _new_session()
    _mfs(s, 2, 0, agent_id="AG-1")       # at T-5400 (boundary in)
    _mfs(s, 3, 100, agent_id="AG-2")
    cur = {"type": "MFS_CASHOUT", "account_id": "A-1", "agent_id": "AG-3"}
    assert _fact(s, "f.agents_90m", cur, 5400) == 3  # includes current!
    assert _fact(s, "f.agents_90m", cur, 5401) == 2  # seq 2 fell out by 1s
    assert _fact(s, "f.agents_90m", {"type": "TRANSFER"}, 5400) is None  # missing key -> None


def test_feature_bills_20m():
    s = _new_session()
    _bill(s, 2, 0)
    _bill(s, 3, 60)
    cur = {"type": "BILL_PAY", "account_id": "A-1"}
    assert _fact(s, "f.bills_20m", cur, 1200) == 2
    assert _fact(s, "f.bills_20m", cur, 1201) == 1


@pytest.mark.parametrize(
    ("kw", "window_m"),
    [
        ("f.card_cnt_5m", 5),
        ("f.card_count_10m", 10),
        ("f.card_txn_15m", 15),
        ("f.card_30m", 30),
    ],
)
def test_feature_card_counts(kw: str, window_m: int):
    s = _new_session()
    _card(s, 2, 0, card_id="CARD-1")
    _card(s, 3, 60, card_id="CARD-1")
    cur = {"type": "CARD_TXN", "card_id": "CARD-1"}
    w_s = window_m * 60
    assert _fact(s, kw, cur, w_s) == 2
    assert _fact(s, kw, cur, w_s + 1) == 1
    assert _fact(s, kw, {"type": "TRANSFER"}, w_s) is None  # missing card_id -> None


def test_feature_card_max_30m_and_120m():
    s = _new_session()
    _card(s, 2, 0, card_id="CARD-1", amount=400)
    _card(s, 3, 60, card_id="CARD-1", amount=900)
    cur_small = {"type": "CARD_TXN", "card_id": "CARD-1", "amount": 200}
    cur_big = {"type": "CARD_TXN", "card_id": "CARD-1", "amount": 1500}
    assert _fact(s, "f.card_max_30m", cur_big, 1800) == 900  # excludes current
    assert _fact(s, "f.card_max_30m", cur_big, 2000) is None
    assert _fact(s, "f.card_max_120m", cur_big, 7200) == 1500  # includes current
    assert _fact(s, "f.card_max_120m", cur_small, 7201) == 900


def test_feature_cash_count_60m_and_cash_max_45m_and_cashouts_10m():
    s = _new_session()
    _mfs(s, 2, 0, account_id="A-1", cid="C-1", amount=3000)
    _mfs(s, 3, 60, account_id="A-1", cid="C-1", amount=7000)
    cur = {"type": "MFS_CASHOUT", "account_id": "A-1", "customer": {"id": "C-1"}}
    assert _fact(s, "f.cashouts_10m", cur, 600) == 2
    assert _fact(s, "f.cashouts_10m", cur, 601) == 1
    assert _fact(s, "f.cash_max_45m", cur, 2700) == 7000
    assert _fact(s, "f.cash_max_45m", cur, 2800) is None
    assert _fact(s, "f.cash_count_60m", cur, 3600) == 2
    assert _fact(s, "f.cash_count_60m", cur, 3601) == 1


def test_feature_payee_distinct_senders():
    s = _new_session()
    _transfer(s, 2, 0, account_id="A-1", cid="C-1", cp_account="X-MULE")
    _transfer(s, 3, 100, account_id="A-2", cid="C-2", cp_account="X-MULE")
    cur = make_transfer(account_id="A-3", customer_id="C-3", cp_account="X-MULE")
    # Inclusive features: 15m, 30m, 60m
    assert _fact(s, "f.senders_15m", cur, 900) == 3
    assert _fact(s, "f.senders_15m", cur, 901) == 2
    assert _fact(s, "f.cp_senders_30m", cur, 1800) == 3
    assert _fact(s, "f.senders_to_cp_60m", cur, 3600) == 3
    # Exclusive feature: payers_60m
    assert _fact(s, "f.payers_60m", cur, 3600) == 2
    assert _fact(s, "f.payers_60m", cur, 3601) == 1


def test_feature_cust_amt_60m():
    s = _new_session()
    _login(s, 2, 0, cid="C-1", success=True)  # no amount -> skipped
    _transfer(s, 3, 60, account_id="A-1", cid="C-1", amount=2500)
    _mfs(s, 4, 120, account_id="A-1", cid="C-1", amount=9999)  # MFS does not count
    cur = make_transfer(customer_id="C-1", amount=1000)
    assert _fact(s, "f.cust_amt_60m", cur, 3600) == 2500
    assert _fact(s, "f.cust_amt_60m", cur, 3661) == 0


def test_feature_dev_features_and_mfs_without_device():
    s = _new_session()
    _transfer(s, 2, 0, device_id="D-1", amount=10000, cid="C-1")
    _transfer(s, 3, 60, device_id="D-1", amount=9999, cid="C-2", account_id="A-2")
    _mfs(s, 4, 90, amount=50000)  # MFS has no device_id -> never counts in f.dev_big_60m
    _login(s, 5, 120, cid="C-1", device_id="D-1", success=False)
    _login(s, 6, 150, cid="C-1", device_id="D-2", success=True)

    cur_d1 = make_transfer(device_id="D-1", customer_id="C-1")
    assert _fact(s, "f.dev_big_60m", cur_d1, 3600) == 1
    assert _fact(s, "f.dev_big_60m", {"type": "MFS_CASHOUT"}, 3600) is None
    assert _fact(s, "f.dev_fail_30m", cur_d1, 1800) == 1
    assert _fact(s, "f.dev_people_60m", cur_d1, 3600) == 2  # C-1 and C-2
    assert _fact(s, "f.devices_60m", cur_d1, 3600) == 2  # D-1 and D-2


@pytest.mark.parametrize(
    ("kw", "window_m"),
    [
        ("f.failed_logins_20m", 20),
        ("f.failed_25m", 25),
        ("f.failed_logins_30m", 30),
        ("f.failed_logins_45m", 45),
        ("f.failed_logins_60m", 60),
    ],
)
def test_feature_failed_logins(kw: str, window_m: int):
    s = _new_session()
    _login(s, 2, 0, cid="C-1", success=False)
    _login(s, 3, 60, cid="C-1", success=False)
    _login(s, 4, 120, cid="C-1", success=True)
    cur = make_transfer(customer_id="C-1")
    w_s = window_m * 60
    assert _fact(s, kw, cur, w_s) == 2
    assert _fact(s, kw, cur, w_s + 1) == 1


def test_feature_latest_values_and_no_fallback_on_null_memo():
    s = _new_session()
    _transfer(s, 2, 10, memo="first")
    _transfer(s, 3, 20, memo=None, has_memo_key=True)  # latest transfer has null memo!
    _mfs(s, 4, 30, memo="cashout memo")
    _exec(s, 5, "PASSWORD_RESET", 40, customer=make_customer(), device_id="D-1", method="CALL_CENTER")
    _exec(s, 6, "DEVICE_CHANGE", 50, customer=make_customer(), old_device_id="D-1", new_device_id="D-9")

    cur = make_transfer()
    assert _fact(s, "f.last_memo", cur, 100) is None  # no fallback to seq 2!
    assert _fact(s, "f.last_out_memo", cur, 100) == "cashout memo"
    assert _fact(s, "f.last_reset_method", cur, 100) == "CALL_CENTER"
    assert _fact(s, "f.new_device", cur, 100) == "D-9"


def test_feature_mins_since_family():
    s = _new_session()
    cur = make_transfer()
    for kw in (
        "f.mins_since_device_change",
        "f.mins_since_fail",
        "f.mins_since_login",
        "f.mins_since_out",
        "f.mins_since_reset",
        "f.mins_since_sim_swap",
    ):
        assert _fact(s, kw, cur, 600) is None

    _exec(s, 2, "DEVICE_CHANGE", 60, customer=make_customer(), old_device_id="D-1", new_device_id="D-2")
    _login(s, 3, 120, success=False)
    _login(s, 4, 180, success=True)
    # Declined insufficient funds money-out STILL enters history!
    _transfer(s, 5, 240, amount=9999999)
    _exec(s, 6, "PASSWORD_RESET", 300, customer=make_customer(), device_id="D-2", method="SMS_OTP")
    _exec(s, 7, "SIM_SWAP", 360, customer=make_customer())

    assert _fact(s, "f.mins_since_device_change", cur, 600) == 9
    assert _fact(s, "f.mins_since_fail", cur, 600) == 8
    assert _fact(s, "f.mins_since_login", cur, 600) == 7
    assert _fact(s, "f.mins_since_out", cur, 600) == 6
    assert _fact(s, "f.mins_since_reset", cur, 600) == 5
    assert _fact(s, "f.mins_since_sim_swap", cur, 600) == 4


@pytest.mark.parametrize(
    ("kw", "window_m"),
    [
        ("f.out_count_10m", 10),
        ("f.out_count_15m", 15),
        ("f.out_count_20m", 20),
        ("f.out_count_25m", 25),
        ("f.out_count_30m", 30),
        ("f.out_cnt_60m", 60),
    ],
)
def test_feature_out_counts(kw: str, window_m: int):
    s = _new_session()
    _transfer(s, 2, 0, amount=100)
    _mfs(s, 3, 60, amount=200)
    _card(s, 4, 120, amount=300)
    _bill(s, 5, 180, amount=400)
    cur = make_transfer()
    w_s = window_m * 60
    assert _fact(s, kw, cur, w_s) == 4
    assert _fact(s, kw, cur, w_s + 1) == 3


@pytest.mark.parametrize(
    ("kw", "window_m"),
    [
        ("f.out_sum_15m", 15),
        ("f.out_sum_30m", 30),
        ("f.out_sum_60m", 60),
        ("f.out_sum_90m", 90),
    ],
)
def test_feature_out_sums_excl(kw: str, window_m: int):
    s = _new_session()
    _transfer(s, 2, 0, amount=1000)
    _bill(s, 3, 60, amount=2000)
    cur = make_transfer(amount=5000)
    w_s = window_m * 60
    assert _fact(s, kw, cur, w_s) == 3000
    assert _fact(s, kw, cur, w_s + 1) == 2000


def test_feature_out_sum_30m_inc_and_out_new_sum_90m_and_small_card_10m_and_tr_max_60m():
    s = _new_session()
    _transfer(s, 2, 0, amount=1200, first_seen=None)
    _transfer(s, 3, 60, amount=8000, first_seen="2026-10-01")  # not new payee
    _card(s, 4, 120, card_id="CARD-1", amount=100)
    _card(s, 5, 180, card_id="CARD-1", amount=101)

    cur_tr = make_transfer(amount=500)
    assert _fact(s, "f.out_sum_30m_inc", cur_tr, 1800) == 1200 + 8000 + 100 + 101 + 500
    assert _fact(s, "f.out_new_sum_90m", cur_tr, 5400) == 1200
    assert _fact(s, "f.out_new_sum_90m", cur_tr, 5401) == 0
    assert _fact(s, "f.tr_max_60m", cur_tr, 3600) == 8000
    assert _fact(s, "f.tr_max_60m", cur_tr, 3661) is None

    cur_card = {"type": "CARD_TXN", "card_id": "CARD-1"}
    assert _fact(s, "f.small_card_10m", cur_card, 600) == 1


def test_all_57_keywords_accounted_for():
    assert len(BUILTINS) == 8
    assert len(FEATURES) == 49
