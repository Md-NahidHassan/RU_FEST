"""Shared fixtures and event builders for Night Watch test suite."""

from __future__ import annotations

from typing import Any

import httpx

from app.compiler import RuleCompiler
from app.llm import LLMClient, LLMConfig
from app.main import create_app


def make_customer(
    cid: str = "C-1",
    segment: str = "SALARIED",
    age_band: str = "26-35",
    account_age_days: int = 365,
    last_active_days: int = 1,
    avg_monthly_out: int = 20000,
    home_geo: str = "Dhaka",
) -> dict[str, Any]:
    return {
        "id": cid,
        "segment": segment,
        "age_band": age_band,
        "account_age_days": account_age_days,
        "last_active_days": last_active_days,
        "avg_monthly_out": avg_monthly_out,
        "home_geo": home_geo,
    }


def make_session_start(
    session_id: str = "S-1",
    seq: int = 1,
    ts: str = "2026-12-10T22:00:00+06:00",
    accounts: list[dict[str, Any]] | None = None,
    rules: dict[str, Any] | None = None,
    hold_capacity_per_hour: int = 5,
    gap_timeout_ms: int = 1500,
) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "SESSION_START",
        "ts": ts,
        "received_at": ts,
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": hold_capacity_per_hour,
            "gap_timeout_ms": gap_timeout_ms,
            "accounts": accounts
            if accounts is not None
            else [
                {"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
                {"account_id": "A-2", "customer_id": "C-2", "balance": 50000},
            ],
            "rules": rules
            if rules is not None
            else {
                "version": "R-0",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [],
            },
        },
    }


def make_transfer(
    session_id: str = "S-1",
    seq: int = 2,
    ts: str = "2026-12-10T22:05:00+06:00",
    account_id: str = "A-1",
    customer_id: str = "C-1",
    amount: int = 1000,
    rail: str = "NPSB",
    device_id: str = "D-1",
    geo: str = "Dhaka",
    cp_account: str = "X-1",
    cp_bank: str = "BRAC",
    cp_name: str = "Test Payee",
    first_seen: str | None = None,
    memo: str | None = "rent",
    customer: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ev: dict[str, Any] = {
        "session_id": session_id,
        "seq": seq,
        "type": "TRANSFER",
        "ts": ts,
        "received_at": ts,
        "customer": customer or make_customer(cid=customer_id),
        "account_id": account_id,
        "amount": amount,
        "rail": rail,
        "device_id": device_id,
        "geo": geo,
        "counterparty": {
            "account_id": cp_account,
            "bank": cp_bank,
            "name": cp_name,
            "first_seen": first_seen,
        },
    }
    if memo is not None:
        ev["memo"] = memo
    return ev


def make_offline_compiler(cache: dict[str, dict[str, Any]] | None = None) -> RuleCompiler:
    cfg = LLMConfig(
        provider="openai",
        model="mock",
        api_key="",
        base_url="http://localhost",
        timeout_s=1.0,
        second_model="",
        compile_samples=1,
    )
    return RuleCompiler(llm_client=LLMClient(cfg), initial_cache=cache)


def make_asgi_client(compiler: RuleCompiler | None = None) -> httpx.AsyncClient:
    app = create_app(compiler=compiler or make_offline_compiler())
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://test")
