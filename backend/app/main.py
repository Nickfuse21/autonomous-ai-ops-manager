from __future__ import annotations

import os
import uuid
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.requests import Request

from app import __version__
from app.api.routes import router
from app.core.logging import bind_request_trace_id, configure_logging, reset_request_trace_id
from app.core.settings import Settings

configure_logging()
settings = Settings.from_env()

app = FastAPI(
    title="Ops Manager",
    version=__version__,
    description="SKU-level stock, pricing and promotion decisions with guardrails, approvals and measured outcomes.",
)
app.include_router(router)


@app.middleware("http")
async def trace_id_middleware(request: Request, call_next):
    raw = request.headers.get("x-request-id") or request.headers.get("x-correlation-id")
    tid = (raw or "").strip()[:128] or str(uuid.uuid4())
    token = bind_request_trace_id(tid)
    try:
        response = await call_next(request)
        response.headers["X-Request-ID"] = tid
        return response
    finally:
        reset_request_trace_id(token)


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    # Credentials with a wildcard origin are rejected by browsers; only allow them
    # when origins are listed explicitly.
    allow_credentials=settings.cors_origins != ["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# Serve the built console from the same origin when it is available
# (frontend/dist after `npm run build`, or OPS_STATIC_DIR in a container).
_static = Path(os.environ.get("OPS_STATIC_DIR") or Path(__file__).resolve().parents[2] / "frontend" / "dist")
if (_static / "index.html").exists():
    app.mount("/", StaticFiles(directory=_static, html=True), name="console")
