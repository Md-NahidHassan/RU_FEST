"""Live LLM compiler accuracy test against tests/rule_corpus.json."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from dotenv import load_dotenv

from app.compiler import RuleCompiler, canonicalize_ast
from app.llm import LLMClient, LLMConfig

_ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
if _ENV_PATH.exists():
    load_dotenv(_ENV_PATH)

CORPUS_PATH = Path(__file__).resolve().parent / "rule_corpus.json"


def _has_api_key() -> bool:
    return bool(os.getenv("LLM_API_KEY", "").strip())


@pytest.mark.skipif(not _has_api_key(), reason="LLM_API_KEY not set")
@pytest.mark.asyncio
async def test_live_compiler_corpus_accuracy():
    import asyncio
    import time

    corpus = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))
    cfg = LLMConfig.from_env()
    compiler = RuleCompiler(llm_client=LLMClient(cfg))
    is_gemini = cfg.provider == "gemini"
    sem = asyncio.Semaphore(1 if is_gemini else 6)

    async def eval_one(item: dict) -> tuple[str, bool, str | None, float]:
        name = item["name"]
        text = item["text"]
        expected = item["expected"]
        async with sem:
            t0 = time.perf_counter()
            for attempt in range(4):
                try:
                    actual = await compiler.compile_rule_text(text)
                    dt = time.perf_counter() - t0
                    if is_gemini:
                        await asyncio.sleep(max(0.0, 4.2 - dt))
                    if canonicalize_ast(actual) == canonicalize_ast(expected):
                        return name, True, None, dt
                    return (
                        name,
                        False,
                        f"{name}: AST mismatch\n  expected: {canonicalize_ast(expected)}\n  actual:   {canonicalize_ast(actual)}",
                        dt,
                    )
                except Exception as exc:
                    if ("429" in str(exc) or "503" in str(exc)) and attempt < 3:
                        await asyncio.sleep(15.0 * (attempt + 1))
                        continue
                    dt = time.perf_counter() - t0
                    return name, False, f"{name}: compilation error: {exc}", dt
            dt = time.perf_counter() - t0
            return name, False, f"{name}: exceeded retries", dt

    try:
        results = await asyncio.gather(*(eval_one(item) for item in corpus))
    finally:
        await compiler.llm.close()

    passed = sum(1 for _, ok, _, _ in results if ok)
    failures = [msg for _, ok, msg, _ in results if not ok and msg is not None]
    latencies = [dt for _, _, _, dt in results]
    total = len(corpus)
    acc = (passed / total) * 100.0
    print(
        f"\nLive compiler corpus accuracy: {passed}/{total} ({acc:.1f}%), "
        f"avg={sum(latencies)/len(latencies):.2f}s, max={max(latencies):.2f}s"
    )
    for f in failures:
        print("FAIL:", f)
    assert passed == total, f"Expected 100% accuracy, got {passed}/{total}"
