"""Canonical keyword table and domain constants for Night Watch (RL §2)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

# ---------------------------------------------------------------------------
# Event types & domain enums
# ---------------------------------------------------------------------------

LIFECYCLE_TYPES = frozenset({"SESSION_START", "RULES_UPDATE", "SESSION_END"})
MONEY_IN_TYPES = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})
MONEY_OUT_TYPES = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
MONEY_TYPES = MONEY_IN_TYPES | MONEY_OUT_TYPES
NON_MONEY_TYPES = frozenset(
    {
        "SESSION_START",
        "RULES_UPDATE",
        "SESSION_END",
        "LOGIN",
        "DEVICE_CHANGE",
        "SIM_SWAP",
        "PASSWORD_RESET",
        "BENEFICIARY_ADD",
        "ANALYST_VERDICT",
    }
)
EVENT_TYPES = MONEY_TYPES | NON_MONEY_TYPES

# Domain event types documented in RL §2
RULE_EVENT_TYPES = (
    "LOGIN",
    "DEVICE_CHANGE",
    "SIM_SWAP",
    "PASSWORD_RESET",
    "BENEFICIARY_ADD",
    "TRANSFER",
    "MFS_CASHOUT",
    "CARD_TXN",
    "BILL_PAY",
    "SALARY_CREDIT",
    "REMITTANCE_IN",
    "ANALYST_VERDICT",
)

RAILS = frozenset({"NPSB", "BEFTN", "RTGS", "INTERNAL"})
SEGMENTS = frozenset(
    {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
)
AGE_BANDS = frozenset({"18-25", "26-35", "36-45", "46-59", "60+"})
ENTRY_MODES = frozenset({"ONLINE", "POS"})
VERDICTS = frozenset({"FRAUD", "LEGIT"})
DECISIONS = frozenset({"APPROVE", "HOLD", "DECLINE"})
FRAUD_REASONS = frozenset(
    {
        "ACCOUNT_TAKEOVER",
        "MULE_ACTIVITY",
        "SOCIAL_ENGINEERING_SCAM",
        "CARD_TESTING",
        "DORMANT_REACTIVATION",
    }
)
ALL_REASONS = FRAUD_REASONS | frozenset({"NONE"})
OPERATORS = frozenset(
    {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}
)

# ---------------------------------------------------------------------------
# Event fields (RL §2) - 36 documented keywords
# ---------------------------------------------------------------------------

EVENT_FIELDS: dict[str, str] = {
    "event.type": "The event type (LOGIN, DEVICE_CHANGE, SIM_SWAP, PASSWORD_RESET, BENEFICIARY_ADD, TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY, SALARY_CREDIT, REMITTANCE_IN, ANALYST_VERDICT).",
    "event.amount": "The amount in whole Taka (money events).",
    "event.account_id": "The customer's own account at the bank (money events).",
    "event.customer.id": "The customer.",
    "event.customer.segment": "The customer's segment: STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY or GENERAL.",
    "event.customer.age_band": "The customer's age band: 18-25, 26-35, 36-45, 46-59 or 60+.",
    "event.customer.account_age_days": "Days since the customer's account was opened.",
    "event.customer.last_active_days": "Days since the customer was last active before tonight.",
    "event.customer.avg_monthly_out": "The customer's average monthly outgoing amount in Taka.",
    "event.customer.home_geo": "The customer's usual city or district.",
    "event.geo": "Where this event was made (transfer, MFS cash-out, login).",
    "event.device_id": "The device used (transfer, login, password reset).",
    "event.rail": "The transfer rail: NPSB, BEFTN, RTGS or INTERNAL.",
    "event.memo": "Free text the customer wrote on a transfer or MFS cash-out; may be absent or null.",
    "event.counterparty.account_id": "The payee's account (transfer).",
    "event.counterparty.bank": "The payee's bank (transfer).",
    "event.counterparty.name": "The payee's name (transfer).",
    "event.counterparty.first_seen": "The date this customer first paid this payee, or null if never (transfer).",
    "event.agent_id": "The MFS agent who paid the cash out.",
    "event.card_id": "The card used (card payment).",
    "event.merchant.id": "The merchant (card payment).",
    "event.merchant.category": "What the merchant sells, e.g. GROCERY (card payment).",
    "event.merchant.country": "The merchant's country, e.g. BD (card payment).",
    "event.entry_mode": "How the card was used: ONLINE or POS.",
    "event.biller_category": "What kind of bill, e.g. ELECTRICITY (bill payment).",
    "event.source": "Who paid the salary (salary credit).",
    "event.source_country": "Where the remittance came from (incoming remittance).",
    "event.success": "Whether the login worked (login).",
    "event.old_device_id": "The device before the change (device change).",
    "event.new_device_id": "The device after the change (device change).",
    "event.method": "How the password was reset, e.g. SMS_OTP or CALL_CENTER (password reset).",
    "event.beneficiary.account_id": "The account saved as a payee (beneficiary add).",
    "event.beneficiary.bank": "The saved payee's bank (beneficiary add).",
    "event.beneficiary.name": "The saved payee's name (beneficiary add).",
    "event.ref_seq": "The seq of the earlier event the verdict is about (analyst verdict).",
    "event.verdict": "FRAUD or LEGIT (analyst verdict).",
}

# ---------------------------------------------------------------------------
# Built-in facts (RL §2) - 8 keywords
# ---------------------------------------------------------------------------

BUILTINS: dict[str, dict[str, str]] = {
    "account.balance": {
        "type": "integer",
        "meaning": "What the customer could still spend from account_id just before this event. Money-out events only.",
    },
    "txn.hour": {
        "type": "integer",
        "meaning": "The hour a clock in Dhaka showed when the event happened, 0-23. Money-out events only.",
    },
    "txn.geo_is_home": {
        "type": "boolean",
        "meaning": "Whether geo is exactly customer.home_geo. Money-out events that carry a geo (TRANSFER, MFS_CASHOUT); missing on the others.",
    },
    "txn.amount_pct_of_monthly_avg": {
        "type": "integer",
        "meaning": "floor(amount * 100 / max(1, avg_monthly_out)). Money-out events only.",
    },
    "counterparty.is_new": {
        "type": "boolean",
        "meaning": "Whether this is a transfer to a payee this customer has never paid before: first_seen is null. Transfers only; missing on every other event.",
    },
    "counterparty.first_seen_days": {
        "type": "integer",
        "meaning": "How many days ago, counted on a calendar in Dhaka, the customer first paid this payee. Missing if first_seen is null. Transfers only.",
    },
    "counterparty.confirmed_fraud": {
        "type": "boolean",
        "meaning": "Whether the bank's analysts have confirmed this payee as a fraudster (a FRAUD verdict on an earlier transfer to it). Transfers only.",
    },
    "counterparty.mins_since_beneficiary_add": {
        "type": "integer",
        "meaning": "Full minutes that had passed, when this event happened, since this customer last added this payee as a beneficiary (beneficiary.account_id equal to counterparty.account_id). Missing if never. Transfers only.",
    },
}

# ---------------------------------------------------------------------------
# Features (RL §2) - 49 concrete keywords across 39 families
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FeatureSpec:
    name: str
    measure: Literal["count", "sum", "max", "distinct", "mins_since", "latest"]
    event_types: tuple[str, ...]
    key: Literal["account_id", "customer.id", "card_id", "device_id", "counterparty.account_id"]
    window_minutes: int | None
    include_current: bool
    empty_value: int | None
    value_type: Literal["int", "str"]
    filter_name: str | None = None
    target_field: str | None = None
    meaning: str = ""


_OUT_TYPES = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")


def _build_features() -> dict[str, FeatureSpec]:
    specs: list[FeatureSpec] = [
        FeatureSpec(
            name="f.agents_90m",
            measure="distinct",
            event_types=("MFS_CASHOUT",),
            key="account_id",
            window_minutes=90,
            include_current=True,
            empty_value=0,
            value_type="int",
            target_field="agent_id",
            meaning="Number of different values of event.agent_id (values of different types differ) among the earlier MFS cash-outs (MFS_CASHOUT) of the same account (account_id), whose time is in the 90 minutes before this event (both ends included). Current event ALSO counts if it qualifies. 0 if none.",
        ),
        FeatureSpec(
            name="f.bills_20m",
            measure="count",
            event_types=("BILL_PAY",),
            key="account_id",
            window_minutes=20,
            include_current=False,
            empty_value=0,
            value_type="int",
            meaning="Number of earlier bill payments (BILL_PAY) of the same account (account_id), whose time is in the 20 minutes before this event (both ends included). Current event does NOT count. 0 if none.",
        ),
        FeatureSpec(
            name="f.card_30m",
            measure="count",
            event_types=("CARD_TXN",),
            key="card_id",
            window_minutes=30,
            include_current=False,
            empty_value=0,
            value_type="int",
            meaning="Number of earlier card payments (CARD_TXN) of the same card (card_id), whose time is in the 30 minutes before this event (both ends included). Current event does NOT count. 0 if none.",
        ),
        FeatureSpec(
            name="f.card_cnt_5m",
            measure="count",
            event_types=("CARD_TXN",),
            key="card_id",
            window_minutes=5,
            include_current=False,
            empty_value=0,
            value_type="int",
            meaning="Number of earlier card payments (CARD_TXN) of the same card (card_id), whose time is in the 5 minutes before this event (both ends included). Current event does NOT count. 0 if none.",
        ),
        FeatureSpec(
            name="f.card_count_10m",
            measure="count",
            event_types=("CARD_TXN",),
            key="card_id",
            window_minutes=10,
            include_current=False,
            empty_value=0,
            value_type="int",
            meaning="Number of earlier card payments (CARD_TXN) of the same card (card_id), whose time is in the 10 minutes before this event (both ends included). Current event does NOT count. 0 if none.",
        ),
        FeatureSpec(
            name="f.card_max_120m",
            measure="max",
            event_types=("CARD_TXN",),
            key="card_id",
            window_minutes=120,
            include_current=True,
            empty_value=None,
            value_type="int",
            target_field="amount",
            meaning="Largest event.amount among the earlier card payments (CARD_TXN) of the same card (card_id), whose time is in the 120 minutes before this event (both ends included). Current event ALSO counts if it qualifies. Missing if none.",
        ),
        FeatureSpec(
            name="f.card_max_30m",
            measure="max",
            event_types=("CARD_TXN",),
            key="card_id",
            window_minutes=30,
            include_current=False,
            empty_value=None,
            value_type="int",
            target_field="amount",
            meaning="Largest event.amount among the earlier card payments (CARD_TXN) of the same card (card_id), whose time is in the 30 minutes before this event (both ends included). Current event does NOT count. Missing if none.",
        ),
        FeatureSpec(
            name="f.card_txn_15m",
            measure="count",
            event_types=("CARD_TXN",),
            key="card_id",
            window_minutes=15,
            include_current=False,
            empty_value=0,
            value_type="int",
            meaning="Number of earlier card payments (CARD_TXN) of the same card (card_id), whose time is in the 15 minutes before this event (both ends included). Current event does NOT count. 0 if none.",
        ),
        FeatureSpec(
            name="f.cash_count_60m",
            measure="count",
            event_types=("MFS_CASHOUT",),
            key="customer.id",
            window_minutes=60,
            include_current=False,
            empty_value=0,
            value_type="int",
            meaning="Number of earlier MFS cash-outs (MFS_CASHOUT) of the same customer (customer.id), whose time is in the 60 minutes before this event (both ends included). Current event does NOT count. 0 if none.",
        ),
        FeatureSpec(
            name="f.cash_max_45m",
            measure="max",
            event_types=("MFS_CASHOUT",),
            key="account_id",
            window_minutes=45,
            include_current=False,
            empty_value=None,
            value_type="int",
            target_field="amount",
            meaning="Largest event.amount among the earlier MFS cash-outs (MFS_CASHOUT) of the same account (account_id), whose time is in the 45 minutes before this event (both ends included). Current event does NOT count. Missing if none.",
        ),
        FeatureSpec(
            name="f.cashouts_10m",
            measure="count",
            event_types=("MFS_CASHOUT",),
            key="account_id",
            window_minutes=10,
            include_current=False,
            empty_value=0,
            value_type="int",
            meaning="Number of earlier MFS cash-outs (MFS_CASHOUT) of the same account (account_id), whose time is in the 10 minutes before this event (both ends included). Current event does NOT count. 0 if none.",
        ),
        FeatureSpec(
            name="f.cp_senders_30m",
            measure="distinct",
            event_types=("TRANSFER",),
            key="counterparty.account_id",
            window_minutes=30,
            include_current=True,
            empty_value=0,
            value_type="int",
            target_field="account_id",
            meaning="Number of different values of event.account_id (values of different types differ) among the earlier transfers (TRANSFER) of the same payee account (counterparty.account_id), whose time is in the 30 minutes before this event (both ends included). Current event ALSO counts if it qualifies. 0 if none.",
        ),
        FeatureSpec(
            name="f.cust_amt_60m",
            measure="sum",
            event_types=("TRANSFER", "LOGIN"),
            key="customer.id",
            window_minutes=60,
            include_current=False,
            empty_value=0,
            value_type="int",
            target_field="amount",
            meaning="Sum of event.amount over the earlier transfers or logins (TRANSFER, LOGIN) of the same customer (customer.id), whose time is in the 60 minutes before this event (both ends included); events without event.amount are skipped. Current event does NOT count. 0 if none.",
        ),
        FeatureSpec(
            name="f.dev_big_60m",
            measure="count",
            event_types=("TRANSFER", "MFS_CASHOUT"),
            key="device_id",
            window_minutes=60,
            include_current=False,
            empty_value=0,
            value_type="int",
            filter_name="amount_gte_10000",
            meaning="Number of earlier transfers or MFS cash-outs (TRANSFER, MFS_CASHOUT) of the same device (device_id) whose event.amount is at least 10000, whose time is in the 60 minutes before this event (both ends included). Current event does NOT count. 0 if none.",
        ),
        FeatureSpec(
            name="f.dev_fail_30m",
            measure="count",
            event_types=("LOGIN",),
            key="device_id",
            window_minutes=30,
            include_current=False,
            empty_value=0,
            value_type="int",
            filter_name="success_false",
            meaning="Number of earlier logins (LOGIN) of the same device (device_id) whose event.success equals false, whose time is in the 30 minutes before this event (both ends included). Current event does NOT count. 0 if none.",
        ),
        FeatureSpec(
            name="f.dev_people_60m",
            measure="distinct",
            event_types=("LOGIN", "TRANSFER"),
            key="device_id",
            window_minutes=60,
            include_current=False,
            empty_value=0,
            value_type="int",
            target_field="customer.id",
            meaning="Number of different values of event.customer.id (values of different types differ) among the earlier logins or transfers (LOGIN, TRANSFER) of the same device (device_id), whose time is in the 60 minutes before this event (both ends included). Current event does NOT count. 0 if none.",
        ),
        FeatureSpec(
            name="f.devices_60m",
            measure="distinct",
            event_types=("LOGIN",),
            key="customer.id",
            window_minutes=60,
            include_current=False,
            empty_value=0,
            value_type="int",
            target_field="device_id",
            meaning="Number of different values of event.device_id (values of different types differ) among the earlier logins (LOGIN) of the same customer (customer.id), whose time is in the 60 minutes before this event (both ends included). Current event does NOT count. 0 if none.",
        ),
        FeatureSpec(
            name="f.failed_25m",
            measure="count",
            event_types=("LOGIN",),
            key="customer.id",
            window_minutes=25,
            include_current=False,
            empty_value=0,
            value_type="int",
            filter_name="success_false",
            meaning="Number of earlier logins (LOGIN) of the same customer (customer.id) whose event.success equals false, whose time is in the 25 minutes before this event (both ends included). Current event does NOT count. 0 if none.",
        ),
    ]

    for w in (20, 30, 45, 60):
        specs.append(
            FeatureSpec(
                name=f"f.failed_logins_{w}m",
                measure="count",
                event_types=("LOGIN",),
                key="customer.id",
                window_minutes=w,
                include_current=False,
                empty_value=0,
                value_type="int",
                filter_name="success_false",
                meaning=f"Number of earlier logins (LOGIN) of the same customer (customer.id) whose event.success equals false, whose time is in the {w} minutes before this event (both ends included). Current event does NOT count. 0 if none.",
            )
        )

    specs.extend(
        [
            FeatureSpec(
                name="f.last_memo",
                measure="latest",
                event_types=("TRANSFER",),
                key="account_id",
                window_minutes=None,
                include_current=False,
                empty_value=None,
                value_type="str",
                target_field="memo",
                meaning="The event.memo of the latest earlier event among the transfers (TRANSFER) of the same account (account_id). Missing if there is none, or if that event has no event.memo.",
            ),
            FeatureSpec(
                name="f.last_out_memo",
                measure="latest",
                event_types=("TRANSFER", "MFS_CASHOUT"),
                key="account_id",
                window_minutes=None,
                include_current=False,
                empty_value=None,
                value_type="str",
                target_field="memo",
                meaning="The event.memo of the latest earlier event among the transfers or MFS cash-outs (TRANSFER, MFS_CASHOUT) of the same account (account_id). Missing if there is none, or if that event has no event.memo.",
            ),
            FeatureSpec(
                name="f.last_reset_method",
                measure="latest",
                event_types=("PASSWORD_RESET",),
                key="customer.id",
                window_minutes=None,
                include_current=False,
                empty_value=None,
                value_type="str",
                target_field="method",
                meaning="The event.method of the latest earlier event among the password resets (PASSWORD_RESET) of the same customer (customer.id). Missing if there is none, or if that event has no event.method.",
            ),
            FeatureSpec(
                name="f.mins_since_device_change",
                measure="mins_since",
                event_types=("DEVICE_CHANGE",),
                key="customer.id",
                window_minutes=None,
                include_current=False,
                empty_value=None,
                value_type="int",
                meaning="Whole minutes, rounded down, from the latest earlier event among the device changes (DEVICE_CHANGE) of the same customer (customer.id) to this event. Missing if there is none.",
            ),
            FeatureSpec(
                name="f.mins_since_fail",
                measure="mins_since",
                event_types=("LOGIN",),
                key="customer.id",
                window_minutes=None,
                include_current=False,
                empty_value=None,
                value_type="int",
                filter_name="success_false",
                meaning="Whole minutes, rounded down, from the latest earlier event among the logins (LOGIN) of the same customer (customer.id) whose event.success equals false to this event. Missing if there is none.",
            ),
            FeatureSpec(
                name="f.mins_since_login",
                measure="mins_since",
                event_types=("LOGIN",),
                key="customer.id",
                window_minutes=None,
                include_current=False,
                empty_value=None,
                value_type="int",
                filter_name="success_true",
                meaning="Whole minutes, rounded down, from the latest earlier event among the logins (LOGIN) of the same customer (customer.id) whose event.success equals true to this event. Missing if there is none.",
            ),
            FeatureSpec(
                name="f.mins_since_out",
                measure="mins_since",
                event_types=_OUT_TYPES,
                key="account_id",
                window_minutes=None,
                include_current=False,
                empty_value=None,
                value_type="int",
                meaning="Whole minutes, rounded down, from the latest earlier event among the transfers, MFS cash-outs, card payments or bill payments (TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY) of the same account (account_id) to this event. Missing if there is none.",
            ),
            FeatureSpec(
                name="f.mins_since_reset",
                measure="mins_since",
                event_types=("PASSWORD_RESET",),
                key="customer.id",
                window_minutes=None,
                include_current=False,
                empty_value=None,
                value_type="int",
                meaning="Whole minutes, rounded down, from the latest earlier event among the password resets (PASSWORD_RESET) of the same customer (customer.id) to this event. Missing if there is none.",
            ),
            FeatureSpec(
                name="f.mins_since_sim_swap",
                measure="mins_since",
                event_types=("SIM_SWAP",),
                key="customer.id",
                window_minutes=None,
                include_current=False,
                empty_value=None,
                value_type="int",
                meaning="Whole minutes, rounded down, from the latest earlier event among the SIM swaps (SIM_SWAP) of the same customer (customer.id) to this event. Missing if there is none.",
            ),
            FeatureSpec(
                name="f.new_device",
                measure="latest",
                event_types=("DEVICE_CHANGE",),
                key="customer.id",
                window_minutes=None,
                include_current=False,
                empty_value=None,
                value_type="str",
                target_field="new_device_id",
                meaning="The event.new_device_id of the latest earlier event among the device changes (DEVICE_CHANGE) of the same customer (customer.id). Missing if there is none, or if that event has no event.new_device_id.",
            ),
            FeatureSpec(
                name="f.out_cnt_60m",
                measure="count",
                event_types=_OUT_TYPES,
                key="account_id",
                window_minutes=60,
                include_current=False,
                empty_value=0,
                value_type="int",
                meaning="Number of earlier transfers, MFS cash-outs, card payments or bill payments (TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY) of the same account (account_id), whose time is in the 60 minutes before this event (both ends included). Current event does NOT count. 0 if none.",
            ),
        ]
    )

    for w in (10, 15, 20, 25, 30):
        specs.append(
            FeatureSpec(
                name=f"f.out_count_{w}m",
                measure="count",
                event_types=_OUT_TYPES,
                key="account_id",
                window_minutes=w,
                include_current=False,
                empty_value=0,
                value_type="int",
                meaning=f"Number of earlier transfers, MFS cash-outs, card payments or bill payments (TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY) of the same account (account_id), whose time is in the {w} minutes before this event (both ends included). Current event does NOT count. 0 if none.",
            )
        )

    specs.extend(
        [
            FeatureSpec(
                name="f.out_new_sum_90m",
                measure="sum",
                event_types=("TRANSFER",),
                key="account_id",
                window_minutes=90,
                include_current=False,
                empty_value=0,
                value_type="int",
                filter_name="cp_first_seen_missing",
                target_field="amount",
                meaning="Sum of event.amount over the earlier transfers (TRANSFER) of the same account (account_id) whose event.counterparty.first_seen is missing or null, whose time is in the 90 minutes before this event (both ends included); events without event.amount are skipped. Current event does NOT count. 0 if none.",
            ),
            FeatureSpec(
                name="f.out_sum_30m_inc",
                measure="sum",
                event_types=_OUT_TYPES,
                key="account_id",
                window_minutes=30,
                include_current=True,
                empty_value=0,
                value_type="int",
                target_field="amount",
                meaning="Sum of event.amount over the earlier transfers, MFS cash-outs, card payments or bill payments (TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY) of the same account (account_id), whose time is in the 30 minutes before this event (both ends included); events without event.amount are skipped. Current event ALSO counts if it qualifies. 0 if none.",
            ),
        ]
    )

    for w in (15, 30, 60, 90):
        specs.append(
            FeatureSpec(
                name=f"f.out_sum_{w}m",
                measure="sum",
                event_types=_OUT_TYPES,
                key="account_id",
                window_minutes=w,
                include_current=False,
                empty_value=0,
                value_type="int",
                target_field="amount",
                meaning=f"Sum of event.amount over the earlier transfers, MFS cash-outs, card payments or bill payments (TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY) of the same account (account_id), whose time is in the {w} minutes before this event (both ends included); events without event.amount are skipped. Current event does NOT count. 0 if none.",
            )
        )

    specs.extend(
        [
            FeatureSpec(
                name="f.payers_60m",
                measure="distinct",
                event_types=("TRANSFER",),
                key="counterparty.account_id",
                window_minutes=60,
                include_current=False,
                empty_value=0,
                value_type="int",
                target_field="account_id",
                meaning="Number of different values of event.account_id (values of different types differ) among the earlier transfers (TRANSFER) of the same payee account (counterparty.account_id), whose time is in the 60 minutes before this event (both ends included). Current event does NOT count. 0 if none.",
            ),
            FeatureSpec(
                name="f.senders_15m",
                measure="distinct",
                event_types=("TRANSFER",),
                key="counterparty.account_id",
                window_minutes=15,
                include_current=True,
                empty_value=0,
                value_type="int",
                target_field="account_id",
                meaning="Number of different values of event.account_id (values of different types differ) among the earlier transfers (TRANSFER) of the same payee account (counterparty.account_id), whose time is in the 15 minutes before this event (both ends included). Current event ALSO counts if it qualifies. 0 if none.",
            ),
            FeatureSpec(
                name="f.senders_to_cp_60m",
                measure="distinct",
                event_types=("TRANSFER",),
                key="counterparty.account_id",
                window_minutes=60,
                include_current=True,
                empty_value=0,
                value_type="int",
                target_field="account_id",
                meaning="Number of different values of event.account_id (values of different types differ) among the earlier transfers (TRANSFER) of the same payee account (counterparty.account_id), whose time is in the 60 minutes before this event (both ends included). Current event ALSO counts if it qualifies. 0 if none.",
            ),
            FeatureSpec(
                name="f.small_card_10m",
                measure="count",
                event_types=("CARD_TXN",),
                key="card_id",
                window_minutes=10,
                include_current=False,
                empty_value=0,
                value_type="int",
                filter_name="amount_lte_100",
                meaning="Number of earlier card payments (CARD_TXN) of the same card (card_id) whose event.amount is at most 100, whose time is in the 10 minutes before this event (both ends included). Current event does NOT count. 0 if none.",
            ),
            FeatureSpec(
                name="f.tr_max_60m",
                measure="max",
                event_types=("TRANSFER",),
                key="account_id",
                window_minutes=60,
                include_current=False,
                empty_value=None,
                value_type="int",
                target_field="amount",
                meaning="Largest event.amount among the earlier transfers (TRANSFER) of the same account (account_id), whose time is in the 60 minutes before this event (both ends included). Current event does NOT count. Missing if none.",
            ),
        ]
    )
    return {spec.name: spec for spec in sorted(specs, key=lambda s: s.name)}


FEATURES: dict[str, FeatureSpec] = _build_features()
GRADED_FACTS: frozenset[str] = frozenset(BUILTINS.keys()) | frozenset(FEATURES.keys())
ALL_KEYWORDS: frozenset[str] = frozenset(EVENT_FIELDS.keys()) | GRADED_FACTS

assert len(FEATURES) == 49, f"Expected 49 features, got {len(FEATURES)}"
assert len(BUILTINS) == 8, f"Expected 8 built-ins, got {len(BUILTINS)}"
assert len(GRADED_FACTS) == 57, f"Expected 57 graded facts, got {len(GRADED_FACTS)}"


def render_keyword_table_for_prompt() -> str:
    """Generate the complete keyword table section for the compiler prompt from data."""
    lines: list[str] = []
    lines.append("### Event fields (event.<path>)")
    for kw, desc in EVENT_FIELDS.items():
        lines.append(f"- `{kw}`: {desc}")

    lines.append("\n### Built-in facts")
    for kw, info in BUILTINS.items():
        lines.append(f"- `{kw}` ({info['type']}): {info['meaning']}")

    lines.append("\n### Features (f.*)")
    for kw, spec in FEATURES.items():
        win = f"{spec.window_minutes}m" if spec.window_minutes is not None else "no window"
        inc = "INCLUDES current event" if spec.include_current else "EXCLUDES current event"
        empty = "0" if spec.empty_value == 0 else "missing (null)"
        filt = f", filter={spec.filter_name}" if spec.filter_name else ""
        lines.append(
            f"- `{kw}`: measure={spec.measure}, kinds={','.join(spec.event_types)}{filt}, "
            f"key={spec.key}, window={win}, {inc}, empty={empty} — {spec.meaning}"
        )
    return "\n".join(lines)
