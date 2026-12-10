"""Exact replay of Night_Watch_Night_0.json using official ASTs (RL §1.7)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.conftest import make_asgi_client, make_offline_compiler
from tools.replay import replay_deliveries

NIGHT0_PATH = Path(__file__).resolve().parent.parent / "Night_Watch_Night_0.json"


def _official_night0_cache() -> dict[str, dict]:
    r_ato_02_ast = {
        "when": {
            "all": [
                {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                {"fact": "counterparty.is_new", "op": "eq", "value": True},
                {
                    "any": [
                        {"fact": "event.amount", "op": "gte", "value": 50000},
                        {"fact": "f.out_count_10m", "op": "gte", "value": 1},
                    ]
                },
            ]
        },
        "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True},
        "stop": True,
    }
    r_ato_03_ast = {
        "when": {
            "all": [
                {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
                {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
            ]
        },
        "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False},
        "stop": False,
    }

    data = json.loads(NIGHT0_PATH.read_text(encoding="utf-8"))
    d = data["deliveries"]
    r1_text = d[0]["event"]["config"]["rules"]["rules"][0]["text"]
    r2_text_1 = d[4]["event"]["rules"]["rules"][0]["text"]
    r2_text_2 = d[4]["event"]["rules"]["rules"][1]["text"]

    return {
        r1_text: r_ato_02_ast,
        r2_text_1: r_ato_02_ast,
        r2_text_2: r_ato_03_ast,
    }


@pytest.mark.asyncio
async def test_night0_exact_replay():
    data = json.loads(NIGHT0_PATH.read_text(encoding="utf-8"))
    compiler = make_offline_compiler(_official_night0_cache())
    async with make_asgi_client(compiler) as client:
        health = await client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok"}

        ok, diffs = await replay_deliveries(
            data["deliveries"], "http://test", client=client
        )
        assert ok, f"Night 0 diffs: {diffs}"
