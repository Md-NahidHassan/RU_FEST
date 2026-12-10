"""Validation tests: all six 400 error codes, edge cases, and non-consumption of seq."""

from __future__ import annotations

import copy
import pytest

from tests.conftest import make_asgi_client, make_session_start, make_transfer


@pytest.mark.asyncio
async def test_malformed_json_cases():
    async with make_asgi_client() as client:
        # Invalid JSON syntax
        r = await client.post("/decide", content=b"{bad json")
        assert r.status_code == 400
        assert r.json() == {"error": "MALFORMED_JSON"}

        # Top-level array
        r = await client.post("/decide", content=b"[1, 2, 3]")
        assert r.status_code == 400
        assert r.json() == {"error": "MALFORMED_JSON"}

        # NaN constant
        r = await client.post("/decide", content=b'{"seq": NaN}')
        assert r.status_code == 400
        assert r.json() == {"error": "MALFORMED_JSON"}

        # Infinity constant
        r = await client.post("/decide", content=b'{"seq": Infinity}')
        assert r.status_code == 400
        assert r.json() == {"error": "MALFORMED_JSON"}

        # Invalid UTF-8
        r = await client.post("/decide", content=b"\xff\xfe\x00")
        assert r.status_code == 400
        assert r.json() == {"error": "MALFORMED_JSON"}


@pytest.mark.asyncio
async def test_missing_and_invalid_envelope_and_unknown_type():
    async with make_asgi_client() as client:
        base = make_session_start()

        # Missing required envelope field
        ev = copy.deepcopy(base)
        del ev["seq"]
        r = await client.post("/decide", json=ev)
        assert r.status_code == 400
        assert r.json() == {"error": "MISSING_FIELD"}

        # Null required envelope field -> MISSING_FIELD
        ev = copy.deepcopy(base)
        ev["session_id"] = None
        r = await client.post("/decide", json=ev)
        assert r.status_code == 400
        assert r.json() == {"error": "MISSING_FIELD"}

        # Bool for int on seq
        ev = copy.deepcopy(base)
        ev["seq"] = True
        r = await client.post("/decide", json=ev)
        assert r.status_code == 400
        assert r.json() == {"error": "INVALID_FIELD"}

        # Float for int on seq
        ev = copy.deepcopy(base)
        ev["seq"] = 1.0
        r = await client.post("/decide", json=ev)
        assert r.status_code == 400
        assert r.json() == {"error": "INVALID_FIELD"}

        # seq: 0
        ev = copy.deepcopy(base)
        ev["seq"] = 0
        r = await client.post("/decide", json=ev)
        assert r.status_code == 400
        assert r.json() == {"error": "INVALID_FIELD"}

        # Unknown type
        ev = copy.deepcopy(base)
        ev["type"] = "WIRE_TRANSFER"
        r = await client.post("/decide", json=ev)
        assert r.status_code == 400
        assert r.json() == {"error": "UNKNOWN_TYPE"}


@pytest.mark.asyncio
async def test_timestamps_and_received_before_ts():
    async with make_asgi_client() as client:
        base = make_session_start()

        for bad_ts in (
            "2026-12-10T22:00:00+05:00",
            "2026-12-10T22:00:00Z",
            "2026-02-30T22:00:00+06:00",
            "2026-12-10 22:00:00+06:00",
            "2026-12-10T22:00:00+06:00\n",
        ):
            ev = copy.deepcopy(base)
            ev["ts"] = bad_ts
            ev["received_at"] = "2026-12-11T00:00:00+06:00"
            r = await client.post("/decide", json=ev)
            assert r.status_code == 400
            assert r.json() == {"error": "INVALID_FIELD"}, f"Failed on {bad_ts!r}"

        # received_at < ts -> INVALID_FIELD
        ev = copy.deepcopy(base)
        ev["ts"] = "2026-12-10T22:10:00+06:00"
        ev["received_at"] = "2026-12-10T22:09:59+06:00"
        r = await client.post("/decide", json=ev)
        assert r.status_code == 400
        assert r.json() == {"error": "INVALID_FIELD"}


@pytest.mark.asyncio
async def test_unknown_session_unknown_account_and_type_fields():
    async with make_asgi_client() as client:
        # UNKNOWN_SESSION before SESSION_START
        tr = make_transfer(session_id="S-NEW", seq=2)
        r = await client.post("/decide", json=tr)
        assert r.status_code == 400
        assert r.json() == {"error": "UNKNOWN_SESSION"}

        # Start session S-1
        r = await client.post("/decide", json=make_session_start(session_id="S-1"))
        assert r.status_code == 200

        # Invalid event does NOT consume seq 2: amount: 0 -> 400 INVALID_FIELD
        bad = make_transfer(session_id="S-1", seq=2, amount=0)
        r = await client.post("/decide", json=bad)
        assert r.status_code == 400
        assert r.json() == {"error": "INVALID_FIELD"}

        # Nested block not an object -> INVALID_FIELD
        bad = make_transfer(session_id="S-1", seq=2)
        bad["customer"] = 5
        r = await client.post("/decide", json=bad)
        assert r.status_code == 400
        assert r.json() == {"error": "INVALID_FIELD"}

        # Missing sub-field inside nested block -> MISSING_FIELD
        bad = make_transfer(session_id="S-1", seq=2)
        del bad["customer"]["home_geo"]
        r = await client.post("/decide", json=bad)
        assert r.status_code == 400
        assert r.json() == {"error": "MISSING_FIELD"}

        # first_seen key absent -> MISSING_FIELD
        bad = make_transfer(session_id="S-1", seq=2)
        del bad["counterparty"]["first_seen"]
        r = await client.post("/decide", json=bad)
        assert r.status_code == 400
        assert r.json() == {"error": "MISSING_FIELD"}

        # first_seen invalid date -> INVALID_FIELD
        bad = make_transfer(session_id="S-1", seq=2, first_seen="2026-02-29")
        r = await client.post("/decide", json=bad)
        assert r.status_code == 400
        assert r.json() == {"error": "INVALID_FIELD"}

        # Bad enum -> INVALID_FIELD
        bad = make_transfer(session_id="S-1", seq=2, rail="SWIFT")
        r = await client.post("/decide", json=bad)
        assert r.status_code == 400
        assert r.json() == {"error": "INVALID_FIELD"}

        # UNKNOWN_ACCOUNT (source)
        bad = make_transfer(session_id="S-1", seq=2, account_id="A-999")
        r = await client.post("/decide", json=bad)
        assert r.status_code == 400
        assert r.json() == {"error": "UNKNOWN_ACCOUNT"}

        # UNKNOWN_ACCOUNT (INTERNAL counterparty)
        bad = make_transfer(session_id="S-1", seq=2, rail="INTERNAL", cp_account="X-999")
        r = await client.post("/decide", json=bad)
        assert r.status_code == 400
        assert r.json() == {"error": "UNKNOWN_ACCOUNT"}

        # Now send VALID seq 2 with memo: null -> MUST succeed (seq 2 was not consumed!)
        good = make_transfer(session_id="S-1", seq=2, memo=None)
        good["memo"] = None
        r = await client.post("/decide", json=good)
        assert r.status_code == 200
        assert r.json()["decision"] == "APPROVE"
        assert r.json()["balance_after"] == 99000
