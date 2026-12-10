# Night Watch — Real-Time Fraud Rule Engine

Real-time fraud rule engine for **RUET CSE Fest 2K27 BYTE CITY AI Hackathon (Mission 01)**.

## Architecture

- **`app/main.py`**: FastAPI ASGI app (`GET /health`, `POST /decide`) with raw-body JSON parsing (`parse_constant` rejecting `NaN`/`Infinity`).
- **`app/validator.py`**: Pure, stateless 6-step validation (`MALFORMED_JSON`, `MISSING_FIELD`, `INVALID_FIELD`, `UNKNOWN_TYPE`, `UNKNOWN_SESSION`, `UNKNOWN_ACCOUNT`) run before sequencing so invalid events never consume a `seq`.
- **`app/sequencer.py`**: Per-session `asyncio.Lock` sequencer supporting out-of-order buffering, `gap_timeout_ms` deadline skipping, `STALE_SEQ`, duplicate idempotency (`PAYLOAD_MISMATCH` on differing payloads), in-flight future sharing, and non-blocking background rule compilation.
- **`app/session.py`**: Isolated per-session ledger, holds, frozen accounts, confirmed fraud payees, history, and per-key indexes (`by_account`, `by_customer`, `by_card`, `by_device`, `by_payee`, `beneficiary_adds`).
- **`app/keywords.py`**: Single source of truth for all 36 `event.*` fields, 8 built-in facts, and 49 `f.*` features (39 families), used by both runtime computation and compiler prompt generation.
- **`app/features.py`**: O(events-in-window) computation of all 8 built-ins and 49 features, respecting exact window endpoints `[t - W*60, t]`, current-event inclusion rules, missing keys, and latest-memo null semantics.
- **`app/engine.py`**: Strict-type AST evaluator, rule combination, and 7-step decision pipeline (money-in, frozen, funds, rule engine, hold capacity, freeze, apply & store) plus `ANALYST_VERDICT` handling.
- **`app/compiler.py` & `app/llm.py`**: Provider-agnostic async LLM rule compiler (`anthropic` | `openai` | `gemini`) with global text cache, single-flight deduplication, deterministic regex outcome extraction, AST/number/quote linter, single-shot repair, and 5 s compile deadline.

## Silent-Spec Decisions (§10)

Each design choice where the specification is silent is isolated behind a single named constant or function:

1. **Combining multiple matched rules** (`app/engine.py`: `combine()` and `LAST_MATCH_WINS = False`): Most severe decision wins (`DECLINE > HOLD > APPROVE`). Set `LAST_MATCH_WINS = True` to flip to last-match-wins.
2. **Combining `reason_codes`** (`app/engine.py`: `combine()`): Matched rule reasons in evaluation order, dropping `NONE` and deduplicating while preserving first occurrence (`["NONE"]` if none remain).
3. **Duplicate payload comparison** (`app/sequencer.py`: `IGNORE_RECEIVED_AT_ON_DUPLICATE = True`): Excludes `received_at` from canonical JSON comparison while keeping every other field (including extra fields) and distinguishing `1`, `1.0`, and `true`.
4. **`received_at < ts` validation** (`app/validator.py`: `REJECT_RECEIVED_BEFORE_TS = True`): Rejects `received_at` earlier than `ts` with `400 INVALID_FIELD`.
5. **Gap-timer deadline** (`app/sequencer.py`: `_pump_locked` / `_arm_gap_timer_locked`): Deadline is `min(arrival_monotonic of buffered events) + gap_timeout_ms`, ensuring no buffered event waits longer than `gap_timeout_ms` and executing `RULES_UPDATE` compiles are never gapped.

## Environment Variables

Copy `.env.example` to `.env`:

- `LLM_PROVIDER`: `openai` | `anthropic` | `gemini`
- `LLM_MODEL`: Model name (e.g. `gpt-4o-mini`, `claude-3-5-haiku-latest`, `gemini-2.5-flash`)
- `LLM_API_KEY`: Provider API key
- `LLM_BASE_URL`: Optional custom endpoint base URL
- `LLM_TIMEOUT_S`: Per-call timeout in seconds (default `3.5`)
- `LLM_SECOND_MODEL`: Optional second model for dual-sample verification
- `COMPILE_SAMPLES`: `1` or `2` (default `1`)

## Run & Test Locally

```bash
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

Run offline tests (all suites except live LLM test):

```bash
pytest -v
```

Run Night 0 replay against a running server:

```bash
python tools/replay.py Night_Watch_Night_0.json http://127.0.0.1:8000
```

Run live compiler accuracy test against `tests/rule_corpus.json` (requires `LLM_API_KEY`):

```bash
pytest tests/test_compiler_live.py -v -s
```

## Deploy on Ubuntu 24.04 (systemd + nginx)

```bash
git clone <repo-url> ~/night-watch && cd ~/night-watch
python3.11 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env && nano .env
sudo cp deploy/nightwatch.service /etc/systemd/system/
sudo systemctl enable --now nightwatch
sudo cp deploy/nginx.conf /etc/nginx/sites-available/nightwatch
sudo ln -s /etc/nginx/sites-available/nightwatch /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d nightwatch.algoritmitech.com
curl https://nightwatch.algoritmitech.com/health
python tools/replay.py Night_Watch_Night_0.json https://nightwatch.algoritmitech.com
```
