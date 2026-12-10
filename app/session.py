"""Per-session state, ledger, history, and indexes for Night Watch."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from app.keywords import GRADED_FACTS


@dataclass(frozen=True)
class CompiledRule:
    id: str
    priority: int
    enabled: bool
    when: dict[str, Any]
    decision: str
    reason: str
    freeze: bool
    stop: bool


@dataclass(frozen=True)
class CompiledRuleset:
    version: str
    default_decision: str
    default_reason: str
    rules: tuple[CompiledRule, ...]  # enabled rules sorted by (priority, id)
    active_facts: tuple[str, ...]  # sorted graded fact names read by enabled rules


def extract_facts_from_condition(cond: dict[str, Any], out: set[str]) -> None:
    if "fact" in cond:
        fact = cond["fact"]
        if fact in GRADED_FACTS:
            out.add(fact)
        return
    if "all" in cond:
        for child in cond["all"]:
            extract_facts_from_condition(child, out)
        return
    if "any" in cond:
        for child in cond["any"]:
            extract_facts_from_condition(child, out)
        return
    if "not" in cond:
        extract_facts_from_condition(cond["not"], out)


def collect_active_facts(rules: list[CompiledRule] | tuple[CompiledRule, ...]) -> tuple[str, ...]:
    facts: set[str] = set()
    for r in rules:
        if r.enabled:
            extract_facts_from_condition(r.when, facts)
    return tuple(sorted(facts))


@dataclass(frozen=True)
class HistoryEvent:
    seq: int
    type: str
    ts_dt: datetime
    ts_epoch: int
    event: dict[str, Any]


@dataclass
class HoldRecord:
    seq: int
    account_id: str
    amount: int
    rail: str
    counterparty_account_id: str | None
    open: bool = True


@dataclass
class InflightEntry:
    seq: int
    canon: str
    future: asyncio.Future[tuple[int, dict[str, Any]]]
    arrival_monotonic: float
    event: dict[str, Any]
    ts_dt: datetime
    compile_task: asyncio.Task[CompiledRuleset] | None = None
    executing: bool = False


@dataclass
class Session:
    session_id: str
    gap_timeout_ms: int
    hold_capacity_per_hour: int
    account_ids: frozenset[str]
    available: dict[str, int]
    default_decision: str
    default_reason: str
    ruleset: CompiledRuleset

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    next_expected: int = 1
    completed: dict[int, tuple[str, int, dict[str, Any]]] = field(default_factory=dict)
    skipped: set[int] = field(default_factory=set)
    inflight: dict[int, InflightEntry] = field(default_factory=dict)
    gap_timer_task: asyncio.Task[None] | None = None
    gap_timer_deadline: float | None = None
    drain_task: asyncio.Task[None] | None = None

    # Ledger & consequences
    frozen: set[str] = field(default_factory=set)
    holds: dict[int, HoldRecord] = field(default_factory=dict)
    holds_per_hour: dict[tuple[date, int], int] = field(default_factory=dict)
    confirmed_fraud_payees: set[str] = field(default_factory=set)
    transfers_by_seq: dict[int, str] = field(default_factory=dict)

    # History & indexes (all strictly ordered by seq / ts_epoch)
    history: list[HistoryEvent] = field(default_factory=list)
    by_account: dict[str, list[HistoryEvent]] = field(default_factory=dict)
    by_customer: dict[str, list[HistoryEvent]] = field(default_factory=dict)
    by_card: dict[str, list[HistoryEvent]] = field(default_factory=dict)
    by_device: dict[str, list[HistoryEvent]] = field(default_factory=dict)
    by_payee: dict[str, list[HistoryEvent]] = field(default_factory=dict)
    beneficiary_adds: dict[tuple[str, str], list[HistoryEvent]] = field(default_factory=dict)

    @property
    def gap_timeout_s(self) -> float:
        return self.gap_timeout_ms / 1000.0

    @classmethod
    def from_session_start(cls, event: dict[str, Any]) -> Session:
        config = event["config"]
        accounts_list = config["accounts"]
        available = {acc["account_id"]: acc["balance"] for acc in accounts_list}
        rules_obj = config["rules"]
        default_obj = rules_obj["default"]
        empty_ruleset = CompiledRuleset(
            version=rules_obj["version"],
            default_decision=default_obj["decision"],
            default_reason=default_obj["reason"],
            rules=(),
            active_facts=(),
        )
        return cls(
            session_id=event["session_id"],
            gap_timeout_ms=config["gap_timeout_ms"],
            hold_capacity_per_hour=config["hold_capacity_per_hour"],
            account_ids=frozenset(available.keys()),
            available=available,
            default_decision=default_obj["decision"],
            default_reason=default_obj["reason"],
            ruleset=empty_ruleset,
        )

    def append_history(self, he: HistoryEvent) -> None:
        self.history.append(he)
        ev = he.event

        acc_id = ev.get("account_id")
        if type(acc_id) is str:
            self.by_account.setdefault(acc_id, []).append(he)

        cust = ev.get("customer")
        cust_id = cust.get("id") if isinstance(cust, dict) else None
        if type(cust_id) is str:
            self.by_customer.setdefault(cust_id, []).append(he)

        card_id = ev.get("card_id")
        if type(card_id) is str:
            self.by_card.setdefault(card_id, []).append(he)

        device_id = ev.get("device_id")
        if type(device_id) is str:
            self.by_device.setdefault(device_id, []).append(he)

        cp = ev.get("counterparty")
        cp_id = cp.get("account_id") if isinstance(cp, dict) else None
        if type(cp_id) is str:
            self.by_payee.setdefault(cp_id, []).append(he)

        if he.type == "TRANSFER" and type(cp_id) is str:
            self.transfers_by_seq[he.seq] = cp_id

        if he.type == "BENEFICIARY_ADD" and type(cust_id) is str:
            ben = ev.get("beneficiary")
            ben_id = ben.get("account_id") if isinstance(ben, dict) else None
            if type(ben_id) is str:
                self.beneficiary_adds.setdefault((cust_id, ben_id), []).append(he)
