"""Computation of all 8 built-in facts and 49 f.* features (RL §1.5-1.6 & §2)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from app.keywords import BUILTINS, FEATURES, MONEY_OUT_TYPES, FeatureSpec
from app.session import HistoryEvent, Session


def _get_nested(obj: dict[str, Any], path: str) -> Any:
    cur: Any = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _extract_key(event: dict[str, Any], key: str) -> str | None:
    if key == "account_id":
        val = event.get("account_id")
    elif key == "customer.id":
        cust = event.get("customer")
        val = cust.get("id") if isinstance(cust, dict) else None
    elif key == "card_id":
        val = event.get("card_id")
    elif key == "device_id":
        val = event.get("device_id")
    elif key == "counterparty.account_id":
        cp = event.get("counterparty")
        val = cp.get("account_id") if isinstance(cp, dict) else None
    else:
        return None
    return val if type(val) is str else None


def _get_index_list(session: Session, key: str, key_val: str) -> list[HistoryEvent]:
    if key == "account_id":
        return session.by_account.get(key_val, [])
    if key == "customer.id":
        return session.by_customer.get(key_val, [])
    if key == "card_id":
        return session.by_card.get(key_val, [])
    if key == "device_id":
        return session.by_device.get(key_val, [])
    if key == "counterparty.account_id":
        return session.by_payee.get(key_val, [])
    return []


def _passes_filter(ev: dict[str, Any], filter_name: str | None) -> bool:
    if filter_name is None:
        return True
    if filter_name == "amount_gte_10000":
        amt = ev.get("amount")
        return type(amt) is int and amt >= 10000
    if filter_name == "amount_lte_100":
        amt = ev.get("amount")
        return type(amt) is int and amt <= 100
    if filter_name == "success_false":
        return ev.get("success") is False
    if filter_name == "success_true":
        return ev.get("success") is True
    if filter_name == "cp_first_seen_missing":
        cp = ev.get("counterparty")
        return isinstance(cp, dict) and cp.get("first_seen") is None
    return False


def compute_builtin(
    keyword: str,
    session: Session,
    event: dict[str, Any],
    ts_dt: datetime,
    ts_epoch: int,
) -> Any:
    ev_type = event["type"]
    is_money_out = ev_type in MONEY_OUT_TYPES

    if keyword == "account.balance":
        if not is_money_out:
            return None
        return session.available.get(event["account_id"])

    if keyword == "txn.hour":
        if not is_money_out:
            return None
        return ts_dt.hour

    if keyword == "txn.geo_is_home":
        if not is_money_out:
            return None
        geo = event.get("geo")
        cust = event.get("customer")
        home = cust.get("home_geo") if isinstance(cust, dict) else None
        if type(geo) is str and type(home) is str:
            return geo == home
        return None

    if keyword == "txn.amount_pct_of_monthly_avg":
        if not is_money_out:
            return None
        amt = event["amount"]
        avg = event["customer"]["avg_monthly_out"]
        return (amt * 100) // max(1, avg)

    if keyword == "counterparty.is_new":
        if ev_type != "TRANSFER":
            return None
        return event["counterparty"]["first_seen"] is None

    if keyword == "counterparty.first_seen_days":
        if ev_type != "TRANSFER":
            return None
        fs = event["counterparty"]["first_seen"]
        if fs is None:
            return None
        return (ts_dt.date() - date.fromisoformat(fs)).days

    if keyword == "counterparty.confirmed_fraud":
        if ev_type != "TRANSFER":
            return None
        return event["counterparty"]["account_id"] in session.confirmed_fraud_payees

    if keyword == "counterparty.mins_since_beneficiary_add":
        if ev_type != "TRANSFER":
            return None
        cust_id = event["customer"]["id"]
        cp_acc = event["counterparty"]["account_id"]
        adds = session.beneficiary_adds.get((cust_id, cp_acc))
        if not adds:
            return None
        return (ts_epoch - adds[-1].ts_epoch) // 60

    return None


def compute_feature(
    keyword: str,
    session: Session,
    event: dict[str, Any],
    ts_epoch: int,
) -> Any:
    spec: FeatureSpec = FEATURES[keyword]
    key_val = _extract_key(event, spec.key)
    if key_val is None:
        return None

    candidates = _get_index_list(session, spec.key, key_val)
    allowed_types = spec.event_types

    if spec.measure == "latest":
        for he in reversed(candidates):
            if he.type in allowed_types and _passes_filter(he.event, spec.filter_name):
                val = _get_nested(he.event, spec.target_field or "")
                return val if val is not None else None
        return None

    if spec.measure == "mins_since":
        for he in reversed(candidates):
            if he.type in allowed_types and _passes_filter(he.event, spec.filter_name):
                return (ts_epoch - he.ts_epoch) // 60
        return None

    assert spec.window_minutes is not None
    min_ts = ts_epoch - spec.window_minutes * 60

    if spec.measure == "count":
        count = 0
        for he in reversed(candidates):
            if he.ts_epoch < min_ts:
                break
            if he.type in allowed_types and _passes_filter(he.event, spec.filter_name):
                count += 1
        if spec.include_current and event["type"] in allowed_types and _passes_filter(event, spec.filter_name):
            count += 1
        return count

    if spec.measure == "sum":
        total = 0
        field = spec.target_field or "amount"
        for he in reversed(candidates):
            if he.ts_epoch < min_ts:
                break
            if he.type in allowed_types and _passes_filter(he.event, spec.filter_name):
                val = _get_nested(he.event, field)
                if type(val) is int:
                    total += val
        if spec.include_current and event["type"] in allowed_types and _passes_filter(event, spec.filter_name):
            val = _get_nested(event, field)
            if type(val) is int:
                total += val
        return total

    if spec.measure == "max":
        best: int | None = None
        field = spec.target_field or "amount"
        for he in reversed(candidates):
            if he.ts_epoch < min_ts:
                break
            if he.type in allowed_types and _passes_filter(he.event, spec.filter_name):
                val = _get_nested(he.event, field)
                if type(val) is int and (best is None or val > best):
                    best = val
        if spec.include_current and event["type"] in allowed_types and _passes_filter(event, spec.filter_name):
            val = _get_nested(event, field)
            if type(val) is int and (best is None or val > best):
                best = val
        return best

    if spec.measure == "distinct":
        seen: set[tuple[str, Any]] = set()
        field = spec.target_field or ""
        for he in reversed(candidates):
            if he.ts_epoch < min_ts:
                break
            if he.type in allowed_types and _passes_filter(he.event, spec.filter_name):
                val = _get_nested(he.event, field)
                if val is not None:
                    seen.add((type(val).__name__, val))
        if spec.include_current and event["type"] in allowed_types and _passes_filter(event, spec.filter_name):
            val = _get_nested(event, field)
            if val is not None:
                seen.add((type(val).__name__, val))
        return len(seen)

    return None


def compute_fact(
    keyword: str,
    session: Session,
    event: dict[str, Any],
    ts_dt: datetime,
    ts_epoch: int,
) -> Any:
    if keyword in BUILTINS:
        return compute_builtin(keyword, session, event, ts_dt, ts_epoch)
    if keyword in FEATURES:
        return compute_feature(keyword, session, event, ts_epoch)
    return None
