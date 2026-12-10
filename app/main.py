"""FastAPI application for Night Watch."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.compiler import RuleCompiler
from app.engine import execute_event
from app.sequencer import Sequencer
from app.validator import ValidationError, parse_raw_json, validate_event

_ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
if _ENV_PATH.exists():
    load_dotenv(_ENV_PATH)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("nightwatch.main")


def create_app(compiler: RuleCompiler | None = None) -> FastAPI:
    active_compiler = compiler or RuleCompiler()
    sequencer = Sequencer(compiler=active_compiler, execute_event=execute_event)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        await active_compiler.llm.close()

    fastapi_app = FastAPI(title="Night Watch", version="1.0.0", lifespan=lifespan)
    fastapi_app.state.compiler = active_compiler
    fastapi_app.state.sequencer = sequencer

    @fastapi_app.get("/health")
    async def health() -> JSONResponse:
        return JSONResponse({"status": "ok"}, status_code=200)

    @fastapi_app.post("/decide")
    async def decide(request: Request) -> JSONResponse:
        try:
            raw_bytes = await request.body()
            event = parse_raw_json(raw_bytes)
            sid = event.get("session_id")
            session = sequencer.get_session(sid) if type(sid) is str else None
            ts_dt = validate_event(
                event,
                session_exists=(session is not None),
                session_accounts=(session.account_ids if session is not None else None),
            )
            status, body = await sequencer.handle_valid_event(event, ts_dt)
            return JSONResponse(body, status_code=status)
        except ValidationError as exc:
            return JSONResponse({"error": exc.code}, status_code=400)
        except Exception as exc:
            logger.exception("Unhandled error in /decide: %s", exc)
            return JSONResponse({"error": "INTERNAL_ERROR"}, status_code=500)

    return fastapi_app


app = create_app()
