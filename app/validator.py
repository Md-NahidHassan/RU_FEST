"""Pure request parsing and validation for Night Watch (PS §7 & §8.4)."""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any

from app.keywords import (
    AGE_BANDS,
    ALL_REASONS,
    DECISIONS,
    ENTRY_MODES,
    EVENT_TYPES,
    MONEY_TYPES,
    RAILS,
    SEGMENTS,
    VERDICTS,
)

# §10.4 silent-spec decision switch: reject received_at earlier than ts as INVALID_FIELD.
REJECT_RECEIVED_BEFORE_TS = True

_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class ValidationError(Exception):
    """Raised when an incoming request fails a 400 validation check."""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}" if detail else code)


def _reject_json_constant(val: str) -> Any:
    raise ValueError(f"Invalid JSON constant: {val}")


def parse_raw_json(raw_bytes: bytes) -> dict[str, Any]:
    """Decode UTF-8 and parse strict JSON object (rejecting NaN/Infinity and non-objects)."""
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValidationError("MALFORMED_JSON", "Invalid UTF-8") from exc

    try:
        obj = json.loads(text, parse_constant=_reject_json_constant)
    except Exception as exc:
        raise ValidationError("MALFORMED_JSON", "Invalid JSON") from exc

    if not isinstance(obj, dict):
        raise ValidationError("MALFORMED_JSON", "Top-level JSON must be an object")
    return obj


def _require_present(obj: dict[str, Any], field: str) -> Any:
    if field not in obj or obj[field] is None:
        raise ValidationError("MISSING_FIELD", f"Missing or null field: {field}")
    return obj[field]


def _require_str(obj: dict[str, Any], field: str) -> str:
    val = _require_present(obj, field)
    if type(val) is not str:
        raise ValidationError("INVALID_FIELD", f"{field} must be a string")
    return val


def _require_int(obj: dict[str, Any], field: str, *, min_value: int | None = None) -> int:
    val = _require_present(obj, field)
    if type(val) is not int:
        raise ValidationError("INVALID_FIELD", f"{field} must be an integer")
    if min_value is not None and val < min_value:
        raise ValidationError("INVALID_FIELD", f"{field} must be >= {min_value}")
    return val


def _require_bool(obj: dict[str, Any], field: str) -> bool:
    val = _require_present(obj, field)
    if type(val) is not bool:
        raise ValidationError("INVALID_FIELD", f"{field} must be a boolean")
    return val


def _require_enum(obj: dict[str, Any], field: str, allowed: frozenset[str]) -> str:
    val = _require_str(obj, field)
    if val not in allowed:
        raise ValidationError("INVALID_FIELD", f"{field} has invalid value: {val!r}")
    return val


def _require_dict(obj: dict[str, Any], field: str) -> dict[str, Any]:
    val = _require_present(obj, field)
    if not isinstance(val, dict):
        raise ValidationError("INVALID_FIELD", f"{field} must be an object")
    return val


def _require_list(obj: dict[str, Any], field: str) -> list[Any]:
    val = _require_present(obj, field)
    if not isinstance(val, list):
        raise ValidationError("INVALID_FIELD", f"{field} must be an array")
    return val


def parse_timestamp(val: Any, field: str) -> datetime:
    if type(val) is not str or _TS_RE.fullmatch(val) is None:
        raise ValidationError("INVALID_FIELD", f"{field} must be YYYY-MM-DDTHH:MM:SS+06:00")
    try:
        return datetime.fromisoformat(val)
    except ValueError as exc:
        raise ValidationError("INVALID_FIELD", f"{field} is not a valid datetime") from exc


def _require_ts(obj: dict[str, Any], field: str) -> datetime:
    val = _require_present(obj, field)
    return parse_timestamp(val, field)


def _validate_optional_memo(obj: dict[str, Any]) -> None:
    if "memo" in obj and obj["memo"] is not None and type(obj["memo"]) is not str:
        raise ValidationError("INVALID_FIELD", "memo must be a string or null")


def _validate_customer(obj: dict[str, Any]) -> None:
    cust = _require_dict(obj, "customer")
    _require_str(cust, "id")
    _require_enum(cust, "segment", SEGMENTS)
    _require_enum(cust, "age_band", AGE_BANDS)
    _require_int(cust, "account_age_days", min_value=0)
    _require_int(cust, "last_active_days", min_value=0)
    _require_int(cust, "avg_monthly_out", min_value=0)
    _require_str(cust, "home_geo")


def _validate_ruleset(ruleset: dict[str, Any]) -> None:
    _require_str(ruleset, "version")
    default = _require_dict(ruleset, "default")
    _require_enum(default, "decision", DECISIONS)
    _require_enum(default, "reason", ALL_REASONS)
    rules = _require_list(ruleset, "rules")
    for idx, rule in enumerate(rules):
        if not isinstance(rule, dict):
            raise ValidationError("INVALID_FIELD", f"rules[{idx}] must be an object")
        _require_str(rule, "id")
        _require_int(rule, "priority")
        _require_bool(rule, "enabled")
        _require_str(rule, "text")


def _validate_config(config: dict[str, Any]) -> None:
    _require_ts(config, "night_start")
    _require_ts(config, "night_end")
    _require_int(config, "hold_capacity_per_hour", min_value=0)
    _require_int(config, "gap_timeout_ms", min_value=1)
    accounts = _require_list(config, "accounts")
    for idx, acc in enumerate(accounts):
        if not isinstance(acc, dict):
            raise ValidationError("INVALID_FIELD", f"accounts[{idx}] must be an object")
        _require_str(acc, "account_id")
        _require_str(acc, "customer_id")
        _require_int(acc, "balance", min_value=0)
    rules = _require_dict(config, "rules")
    _validate_ruleset(rules)


def validate_event(
    event: dict[str, Any],
    *,
    session_exists: bool,
    session_accounts: frozenset[str] | None = None,
) -> datetime:
    """Validate an event according to the strict 6-step order. Returns parsed `ts`.

    Pure function: mutates nothing.
    """
    # 2. Envelope
    _require_str(event, "session_id")
    _require_int(event, "seq", min_value=1)
    event_type = _require_str(event, "type")
    ts_dt = _require_ts(event, "ts")
    received_dt = _require_ts(event, "received_at")
    if REJECT_RECEIVED_BEFORE_TS and received_dt < ts_dt:
        raise ValidationError("INVALID_FIELD", "received_at cannot be earlier than ts")

    # 3. Known type
    if event_type not in EVENT_TYPES:
        raise ValidationError("UNKNOWN_TYPE", f"Unknown event type: {event_type!r}")

    # 4. Fields per type
    if event_type == "SESSION_START":
        config = _require_dict(event, "config")
        _validate_config(config)
    elif event_type == "RULES_UPDATE":
        rules = _require_dict(event, "rules")
        _validate_ruleset(rules)
    elif event_type == "SESSION_END":
        pass
    elif event_type == "LOGIN":
        _validate_customer(event)
        _require_str(event, "device_id")
        _require_str(event, "geo")
        _require_bool(event, "success")
    elif event_type == "DEVICE_CHANGE":
        _validate_customer(event)
        _require_str(event, "old_device_id")
        _require_str(event, "new_device_id")
    elif event_type == "SIM_SWAP":
        _validate_customer(event)
    elif event_type == "PASSWORD_RESET":
        _validate_customer(event)
        _require_str(event, "device_id")
        _require_str(event, "method")
    elif event_type == "BENEFICIARY_ADD":
        _validate_customer(event)
        ben = _require_dict(event, "beneficiary")
        _require_str(ben, "account_id")
        _require_str(ben, "bank")
        _require_str(ben, "name")
    elif event_type == "TRANSFER":
        _validate_customer(event)
        _require_str(event, "account_id")
        _require_int(event, "amount", min_value=1)
        _require_enum(event, "rail", RAILS)
        _require_str(event, "device_id")
        _require_str(event, "geo")
        cp = _require_dict(event, "counterparty")
        _require_str(cp, "account_id")
        _require_str(cp, "bank")
        _require_str(cp, "name")
        if "first_seen" not in cp:
            raise ValidationError("MISSING_FIELD", "Missing required key: counterparty.first_seen")
        fs = cp["first_seen"]
        if fs is not None:
            if type(fs) is not str or _DATE_RE.fullmatch(fs) is None:
                raise ValidationError("INVALID_FIELD", "counterparty.first_seen must be YYYY-MM-DD or null")
            try:
                date.fromisoformat(fs)
            except ValueError as exc:
                raise ValidationError("INVALID_FIELD", "counterparty.first_seen is not a valid date") from exc
        _validate_optional_memo(event)
    elif event_type == "MFS_CASHOUT":
        _validate_customer(event)
        _require_str(event, "account_id")
        _require_int(event, "amount", min_value=1)
        _require_str(event, "agent_id")
        _require_str(event, "geo")
        _validate_optional_memo(event)
    elif event_type == "CARD_TXN":
        _validate_customer(event)
        _require_str(event, "account_id")
        _require_int(event, "amount", min_value=1)
        _require_str(event, "card_id")
        merchant = _require_dict(event, "merchant")
        _require_str(merchant, "id")
        _require_str(merchant, "category")
        _require_str(merchant, "country")
        _require_enum(event, "entry_mode", ENTRY_MODES)
    elif event_type == "BILL_PAY":
        _validate_customer(event)
        _require_str(event, "account_id")
        _require_int(event, "amount", min_value=1)
        _require_str(event, "biller_category")
    elif event_type == "SALARY_CREDIT":
        _validate_customer(event)
        _require_str(event, "account_id")
        _require_int(event, "amount", min_value=1)
        _require_str(event, "source")
    elif event_type == "REMITTANCE_IN":
        _validate_customer(event)
        _require_str(event, "account_id")
        _require_int(event, "amount", min_value=1)
        _require_str(event, "source_country")
    elif event_type == "ANALYST_VERDICT":
        _require_int(event, "ref_seq", min_value=1)
        _require_enum(event, "verdict", VERDICTS)

    # 5. Session existence
    if event_type != "SESSION_START" and not session_exists:
        raise ValidationError("UNKNOWN_SESSION", f"Unknown session_id: {event['session_id']!r}")

    # 6. Account existence
    if event_type in MONEY_TYPES:
        accounts = session_accounts or frozenset()
        if event["account_id"] not in accounts:
            raise ValidationError("UNKNOWN_ACCOUNT", f"Unknown account_id: {event['account_id']!r}")
        if event_type == "TRANSFER" and event["rail"] == "INTERNAL":
            cp_acc = event["counterparty"]["account_id"]
            if cp_acc not in accounts:
                raise ValidationError("UNKNOWN_ACCOUNT", f"Unknown counterparty.account_id: {cp_acc!r}")

    return ts_dt
