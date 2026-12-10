"""AST evaluator, rule combination, 7-step pipeline, ledger, and analyst verdicts."""

from __future__ import annotations

import unicodedata
from datetime import datetime
from typing import Any

from app.features import compute_fact
from app.keywords import MONEY_IN_TYPES, MONEY_TYPES
from app.session import CompiledRule, HistoryEvent, HoldRecord, Session

# §10.1 silent-spec decision switch: severity order DECLINE > HOLD > APPROVE vs last-match-wins.
LAST_MATCH_WINS = False

_DECISION_SEVERITY = {
    "APPROVE": 1,
    "HOLD": 2,
    "DECLINE": 3,
}

_MISSING = object()


def _resolve_event_path(event: dict[str, Any], dotted_path: str) -> Any:
    """Resolve `event.<path>` on the current event dict. Returns _MISSING if absent/null."""
    if not dotted_path.startswith("event."):
        return _MISSING
    cur: Any = event
    for part in dotted_path[6:].split("."):
        if not isinstance(cur, dict) or part not in cur:
            return _MISSING
        cur = cur[part]
    if cur is None:
        return _MISSING
    return cur


def _eval_leaf(fact_val: Any, op: str, value: Any) -> bool:
    is_missing = fact_val is _MISSING or fact_val is None
    if op == "is_missing":
        return is_missing
    if is_missing:
        return False

    if op == "eq":
        return type(fact_val) is type(value) and fact_val == value

    if op == "neq":
        return type(fact_val) is type(value) and fact_val != value

    if op in ("gt", "gte", "lt", "lte"):
        if type(fact_val) is not int or type(value) is not int:
            return False
        if op == "gt":
            return fact_val > value
        if op == "gte":
            return fact_val >= value
        if op == "lt":
            return fact_val < value
        return fact_val <= value

    if op == "in":
        if not isinstance(value, list):
            return False
        return any(type(elem) is type(fact_val) and elem == fact_val for elem in value)

    if op == "not_in":
        if not isinstance(value, list):
            return False
        return not any(type(elem) is type(fact_val) and elem == fact_val for elem in value)

    if op == "contains_any":
        if type(fact_val) is not str or not isinstance(value, list):
            return False
        if not all(type(elem) is str for elem in value):
            return False
        norm_fact = unicodedata.normalize("NFC", fact_val).lower()
        return any(unicodedata.normalize("NFC", elem).lower() in norm_fact for elem in value)

    return False


def eval_condition(
    cond: dict[str, Any],
    facts: dict[str, Any],
    event: dict[str, Any],
) -> bool:
    if "fact" in cond:
        kw = cond["fact"]
        if kw.startswith("event."):
            fact_val = _resolve_event_path(event, kw)
        elif kw in facts:
            fact_val = facts[kw]
        else:
            fact_val = _MISSING
        return _eval_leaf(fact_val, cond["op"], cond.get("value"))

    if "all" in cond:
        return all(eval_condition(child, facts, event) for child in cond["all"])

    if "any" in cond:
        return any(eval_condition(child, facts, event) for child in cond["any"])

    if "not" in cond:
        return not eval_condition(cond["not"], facts, event)

    return False


def combine(matched_rules: list[CompiledRule]) -> tuple[str, list[str]]:
    """Combine >= 1 matched rules into (decision, reason_codes) per §10.1-10.2."""
    if LAST_MATCH_WINS:
        decision = matched_rules[-1].decision
    else:
        decision = max(matched_rules, key=lambda r: _DECISION_SEVERITY[r.decision]).decision

    reasons: list[str] = []
    seen: set[str] = set()
    for rule in matched_rules:
        if rule.reason != "NONE" and rule.reason not in seen:
            seen.add(rule.reason)
            reasons.append(rule.reason)
    if not reasons:
        reasons = ["NONE"]
    return decision, reasons


def _apply_analyst_verdict(session: Session, event: dict[str, Any]) -> None:
    ref_seq: int = event["ref_seq"]
    verdict: str = event["verdict"]

    hold: HoldRecord | None = session.holds.get(ref_seq)
    if hold is not None and hold.open:
        if verdict == "FRAUD":
            session.available[hold.account_id] += hold.amount
        elif verdict == "LEGIT":
            if hold.rail == "INTERNAL" and hold.counterparty_account_id is not None:
                session.available[hold.counterparty_account_id] += hold.amount
        hold.open = False

    if verdict == "FRAUD":
        payee = session.transfers_by_seq.get(ref_seq)
        if payee is not None:
            session.confirmed_fraud_payees.add(payee)


def _format_explanation(
    decision: str,
    reason_codes: list[str],
    matched_ids: list[str],
    facts: dict[str, Any] | None = None,
) -> str:
    reasons_str = ", ".join(reason_codes)
    if matched_ids:
        base = f"{decision} by {', '.join(matched_ids)} ({reasons_str})"
    else:
        base = f"{decision} ({reasons_str})"
    if facts:
        fact_parts = ", ".join(
            f"{k}={'null' if v is None else ('true' if v is True else ('false' if v is False else v))}"
            for k, v in facts.items()
        )
        return f"{base}; facts: {fact_parts}."
    return f"{base}."


def execute_event(
    session: Session,
    event: dict[str, Any],
    ts_dt: datetime,
) -> tuple[int, dict[str, Any]]:
    """Execute a single valid, in-order event synchronously under session.lock."""
    ev_type: str = event["type"]
    ts_epoch = int(ts_dt.timestamp())
    he = HistoryEvent(
        seq=event["seq"],
        type=ev_type,
        ts_dt=ts_dt,
        ts_epoch=ts_epoch,
        event=event,
    )

    if ev_type not in MONEY_TYPES:
        if ev_type == "ANALYST_VERDICT":
            _apply_analyst_verdict(session, event)
        session.append_history(he)
        return 200, {
            "decision": "ACK",
            "reason_codes": ["NONE"],
            "matched_rules": [],
            "actions": [],
        }

    account_id: str = event["account_id"]
    amount: int = event["amount"]

    # Step 1: Money coming in
    if ev_type in MONEY_IN_TYPES:
        session.available[account_id] += amount
        balance_after = session.available[account_id]
        session.append_history(he)
        return 200, {
            "decision": "APPROVE",
            "reason_codes": ["NONE"],
            "matched_rules": [],
            "actions": [],
            "balance_after": balance_after,
            "explanation": _format_explanation("APPROVE", ["NONE"], []),
        }

    # Step 2: Frozen account
    if account_id in session.frozen:
        balance_after = session.available[account_id]
        session.append_history(he)
        return 200, {
            "decision": "DECLINE",
            "reason_codes": ["ACCOUNT_FROZEN"],
            "matched_rules": [],
            "actions": [],
            "balance_after": balance_after,
            "explanation": _format_explanation("DECLINE", ["ACCOUNT_FROZEN"], []),
        }

    # Step 3: Funds
    if session.available[account_id] < amount:
        balance_after = session.available[account_id]
        session.append_history(he)
        return 200, {
            "decision": "DECLINE",
            "reason_codes": ["INSUFFICIENT_FUNDS"],
            "matched_rules": [],
            "actions": [],
            "balance_after": balance_after,
            "explanation": _format_explanation("DECLINE", ["INSUFFICIENT_FUNDS"], []),
        }

    # Step 4: Rule engine
    ruleset = session.ruleset
    facts_dict: dict[str, Any] = {
        kw: compute_fact(kw, session, event, ts_dt, ts_epoch)
        for kw in ruleset.active_facts
    }

    matched: list[CompiledRule] = []
    for rule in ruleset.rules:
        if eval_condition(rule.when, facts_dict, event):
            matched.append(rule)
            if rule.stop:
                break

    if not matched:
        decision = ruleset.default_decision
        reason_codes = [ruleset.default_reason]
        matched_ids: list[str] = []
    else:
        decision, reason_codes = combine(matched)
        matched_ids = [r.id for r in matched]

    # Step 5: Hold capacity
    if decision == "HOLD":
        hour_key = (ts_dt.date(), ts_dt.hour)
        used = session.holds_per_hour.get(hour_key, 0)
        if used >= session.hold_capacity_per_hour:
            decision = "APPROVE"
            reason_codes = ["HOLD_CAPACITY_EXCEEDED"]
        else:
            session.holds_per_hour[hour_key] = used + 1

    # Step 6: Freeze
    if decision == "DECLINE" and any(r.decision == "DECLINE" and r.freeze for r in matched):
        actions = [{"type": "FREEZE", "account_id": account_id}]
        session.frozen.add(account_id)
    else:
        actions = []

    # Step 7: Apply and store
    if decision == "APPROVE":
        session.available[account_id] -= amount
        if ev_type == "TRANSFER" and event["rail"] == "INTERNAL":
            session.available[event["counterparty"]["account_id"]] += amount
    elif decision == "HOLD":
        session.available[account_id] -= amount
        cp_acc = event["counterparty"]["account_id"] if ev_type == "TRANSFER" else None
        session.holds[event["seq"]] = HoldRecord(
            seq=event["seq"],
            account_id=account_id,
            amount=amount,
            rail=event.get("rail", ""),
            counterparty_account_id=cp_acc,
            open=True,
        )

    balance_after = session.available[account_id]
    session.append_history(he)

    return 200, {
        "decision": decision,
        "reason_codes": reason_codes,
        "matched_rules": matched_ids,
        "actions": actions,
        "balance_after": balance_after,
        "facts": facts_dict,
        "explanation": _format_explanation(decision, reason_codes, matched_ids, facts_dict),
    }
