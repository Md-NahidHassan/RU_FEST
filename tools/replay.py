"""Replay any Night Watch scenario JSON against a running service and diff responses."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

import httpx

GRADED_FIELDS = ("decision", "reason_codes", "matched_rules", "actions", "balance_after", "facts")


def compare_response(
    seq: int,
    expected_status: int,
    expected_body: dict[str, Any],
    actual_status: int,
    actual_body: dict[str, Any],
) -> list[str]:
    diffs: list[str] = []
    if actual_status != expected_status:
        diffs.append(f"seq {seq}: status expected {expected_status}, got {actual_status} ({actual_body})")
        return diffs

    if expected_status != 200:
        if actual_body.get("error") != expected_body.get("error"):
            diffs.append(f"seq {seq}: error expected {expected_body!r}, got {actual_body!r}")
        return diffs

    for field in GRADED_FIELDS:
        if field in expected_body:
            if field not in actual_body:
                diffs.append(f"seq {seq}: missing field {field!r}")
            elif actual_body[field] != expected_body[field]:
                diffs.append(
                    f"seq {seq}: field {field!r} expected {expected_body[field]!r}, got {actual_body[field]!r}"
                )
        elif field == "facts" and "facts" in actual_body and actual_body["facts"]:
            # Responses that did not reach step 4 may omit facts or send {}
            diffs.append(f"seq {seq}: unexpected non-empty facts {actual_body['facts']!r}")

    if "balance_after" in expected_body and "explanation" not in actual_body:
        diffs.append(f"seq {seq}: missing required 'explanation' on money event")

    return diffs


async def replay_deliveries(
    deliveries: list[dict[str, Any]],
    base_url: str,
    client: httpx.AsyncClient | None = None,
) -> tuple[bool, list[str]]:
    url = base_url.rstrip("/") + "/decide"
    owns_client = client is None
    if client is None:
        client = httpx.AsyncClient(timeout=10.0)

    all_diffs: list[str] = []
    try:
        i = 0
        while i < len(deliveries):
            d = deliveries[i]
            if d.get("wave") == "ooo":
                block_id = d.get("block")
                block: list[dict[str, Any]] = []
                while i < len(deliveries) and deliveries[i].get("wave") == "ooo" and deliveries[i].get("block") == block_id:
                    block.append(deliveries[i])
                    i += 1

                async def _send_staggered(idx: int, item: dict[str, Any]) -> tuple[dict[str, Any], int, dict[str, Any], float]:
                    if idx > 0:
                        await asyncio.sleep(0.05 * idx)
                    t0 = time.monotonic()
                    resp = await client.post(url, json=item["event"])
                    dt_ms = (time.monotonic() - t0) * 1000
                    return item, resp.status_code, resp.json(), dt_ms

                results = await asyncio.gather(
                    *(_send_staggered(idx, item) for idx, item in enumerate(block))
                )
                for item, status, body, dt_ms in results:
                    seq = item["event"]["seq"]
                    diffs = compare_response(seq, item["status"], item["body"], status, body)
                    all_diffs.extend(diffs)
                    tag = "PASS" if not diffs else "FAIL"
                    print(f"[{tag}] seq={seq} (ooo) status={status} decision={body.get('decision')} ({dt_ms:.1f}ms)")
            else:
                t0 = time.monotonic()
                resp = await client.post(url, json=d["event"])
                dt_ms = (time.monotonic() - t0) * 1000
                body = resp.json()
                seq = d["event"]["seq"]
                diffs = compare_response(seq, d["status"], d["body"], resp.status_code, body)
                all_diffs.extend(diffs)
                tag = "PASS" if not diffs else "FAIL"
                print(f"[{tag}] seq={seq} (seq) status={resp.status_code} decision={body.get('decision')} ({dt_ms:.1f}ms)")
                i += 1
    finally:
        if owns_client:
            await client.aclose()

    return len(all_diffs) == 0, all_diffs


def main() -> int:
    if len(sys.argv) < 3:
        print("Usage: python tools/replay.py <night.json> <base_url>")
        return 2
    path = Path(sys.argv[1])
    base_url = sys.argv[2]
    data = json.loads(path.read_text(encoding="utf-8"))
    ok, diffs = asyncio.run(replay_deliveries(data["deliveries"], base_url))
    if ok:
        print(f"\nALL {len(data['deliveries'])} DELIVERIES MATCHED 100%.")
        return 0
    print(f"\nFAILED with {len(diffs)} diff(s):")
    for diff in diffs:
        print(" -", diff)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
