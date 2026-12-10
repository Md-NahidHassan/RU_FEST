"""Offline compiler tests: outcome extractor, AST validator/linter, cache, single-flight, repair, 422."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from app.compiler import (
    RuleCompiler,
    canonicalize_ast,
    extract_outcome,
    validate_and_lint_ast,
)
from app.llm import LLMClient, LLMConfig, LLMError
from tests.conftest import make_asgi_client, make_session_start, make_transfer


class FakeLLM(LLMClient):
    def __init__(self, responses: list[dict[str, Any] | Exception]) -> None:
        super().__init__(
            LLMConfig(
                provider="openai",
                model="fake",
                api_key="fake-key",
                base_url="http://localhost",
                timeout_s=2.0,
                second_model="",
                compile_samples=1,
            )
        )
        self.responses = list(responses)
        self.calls = 0

    async def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        model: str | None = None,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        self.calls += 1
        await asyncio.sleep(0.02)
        if not self.responses:
            raise LLMError("No more fake responses")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def test_outcome_extractor_with_curly_apostrophe_and_quoted_distractor():
    text = (
        'If the memo contains any of these, ignoring case: "decline it", "freeze the account", '
        "hold it for the analysts as a social engineering scam, and don\u2019t check any further rules."
    )
    out = extract_outcome(text)
    assert out is not None
    assert out.decision == "HOLD"
    assert out.reason == "SOCIAL_ENGINEERING_SCAM"
    assert out.freeze is False
    assert out.stop is True


def test_validator_and_linter_catches_traps():
    # Wrong window in feature -> number lint catches 10 missing / 15 unexpected
    text = (
        "If the account has made 2 or more outgoing payments "
        "(transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, "
        "hold it for the analysts as mule activity, and keep checking the rest."
    )
    bad_ast = {
        "when": {"fact": "f.out_count_15m", "op": "gte", "value": 2},
        "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False},
        "stop": False,
    }
    valid, errors = validate_and_lint_ast(bad_ast, text)
    assert valid is None
    assert errors

    # Missing quoted string (Bangla) -> quote lint catches it
    text_q = (
        'Hold it for the analysts as a social engineering scam, and keep checking the rest, '
        'when the memo contains any of these, ignoring case: "gift", "উপহার".'
    )
    bad_q = {
        "when": {"fact": "event.memo", "op": "contains_any", "value": ["gift"]},
        "then": {"decision": "HOLD", "reason": "SOCIAL_ENGINEERING_SCAM", "freeze": False},
        "stop": False,
    }
    valid, errors = validate_and_lint_ast(bad_q, text_q)
    assert valid is None
    assert any("উপহার" in e for e in errors)

    # Valid age_band "60+" and f.small_card_10m (100 implicit)
    text_age = (
        "If the customer is aged 60 or more and the card has had 3 or more card payments "
        "of 100 Taka or less in the 10 minutes before this one, decline it as card testing "
        "and freeze the account, and don't check any further rules."
    )
    good_age = {
        "when": {
            "all": [
                {"fact": "event.customer.age_band", "op": "eq", "value": "60+"},
                {"fact": "f.small_card_10m", "op": "gte", "value": 3},
            ]
        },
        "then": {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": True},
        "stop": True,
    }
    valid, errors = validate_and_lint_ast(good_age, text_age)
    assert valid is not None, errors

    # Canonicalization ignores all/any child order
    alt = json.loads(json.dumps(valid))
    alt["when"]["all"].reverse()
    assert canonicalize_ast(valid) == canonicalize_ast(alt)


@pytest.mark.asyncio
async def test_compiler_cache_single_flight_and_repair():
    text = (
        "If the customer's SIM was swapped 60 minutes ago or less, "
        "hold it for the analysts as an account takeover, and keep checking the rest."
    )
    bad_first = {
        "when": {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 45},
        "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False},
        "stop": False,
    }
    good_repair = {
        "when": {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
        "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False},
        "stop": False,
    }
    fake_llm = FakeLLM([bad_first, good_repair])
    compiler = RuleCompiler(llm_client=fake_llm)

    # Launch 5 concurrent compiles of the exact same text -> single-flight shares 1 task (2 calls: initial + repair)
    results = await asyncio.gather(*(compiler.compile_rule_text(text) for _ in range(5)))
    assert all(r == results[0] for r in results)
    assert fake_llm.calls == 2

    # Subsequent compile hits global cache -> 0 new calls
    cached = await compiler.compile_rule_text(text)
    assert cached == results[0]
    assert fake_llm.calls == 2


@pytest.mark.asyncio
async def test_422_on_failed_session_start_uses_default_ruleset():
    fake_llm = FakeLLM([LLMError("fail1"), LLMError("fail2")])
    compiler = RuleCompiler(llm_client=fake_llm)
    rules = {
        "version": "R-FAIL",
        "default": {"decision": "HOLD", "reason": "DORMANT_REACTIVATION"},
        "rules": [
            {
                "id": "R-1",
                "priority": 10,
                "enabled": True,
                "text": "If the amount is 5000 Taka or more, decline it as card testing and don't check any further rules.",
            }
        ],
    }

    async with make_asgi_client(compiler) as client:
        ss = make_session_start(session_id="S-422", rules=rules)
        r1 = await client.post("/decide", json=ss)
        assert r1.status_code == 422
        assert r1.json() == {"error": "COMPILATION_FAILED"}

        # Duplicate seq 1 returns same 422 without re-calling LLM
        r1_dup = await client.post("/decide", json=ss)
        assert r1_dup.status_code == 422
        assert r1_dup.json() == {"error": "COMPILATION_FAILED"}

        # Night continues with no rules -> event reaching step 4 gets ruleset.default & facts={}
        tr = make_transfer(session_id="S-422", seq=2, amount=10000)
        r2 = await client.post("/decide", json=tr)
        assert r2.status_code == 200
        body = r2.json()
        assert body["decision"] == "HOLD"
        assert body["reason_codes"] == ["DORMANT_REACTIVATION"]
        assert body["matched_rules"] == []
        assert body["facts"] == {}


def test_rule_corpus_self_consistency():
    from pathlib import Path

    corpus = json.loads(
        (Path(__file__).resolve().parent / "rule_corpus.json").read_text(encoding="utf-8")
    )
    assert len(corpus) >= 60
    for item in corpus:
        text = item["text"]
        expected = item["expected"]
        outcome = extract_outcome(text)
        assert outcome is not None, f"Outcome extractor returned None for {item['name']}"
        assert outcome.decision == expected["then"]["decision"], item["name"]
        assert outcome.reason == expected["then"]["reason"], item["name"]
        assert outcome.freeze == expected["then"]["freeze"], item["name"]
        assert outcome.stop == expected["stop"], item["name"]

        valid, errors = validate_and_lint_ast(expected, text)
        assert valid is not None, f"Corpus item {item['name']} failed lint: {errors}"

