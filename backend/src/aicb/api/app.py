"""FastAPI application factory.

The API process never executes candidate code: it validates requests, reads and writes
the database and queues benchmark runs for the worker.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from aicb import __version__
from aicb.api import errors
from aicb.api.routers import auth, benchmark, misc, results, reviews, solutions, tasks
from aicb.config import get_settings
from aicb.db.bootstrap import create_schema

log = logging.getLogger(__name__)


def create_app() -> FastAPI:
    settings = get_settings()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        create_schema()
        stop = None
        if settings.embedded_worker:
            from aicb.worker import start_embedded_worker

            log.warning("embedded worker enabled (development only)")
            stop = start_embedded_worker()
        yield
        if stop is not None:
            stop.set()

    app = FastAPI(
        title="AI Coding Benchmark & Automated Code Reviewer",
        version=__version__,
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )
    errors.install(app)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Any) -> Response:
        response: Response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response

    api = APIRouter(prefix="/api/v1")
    for module in (auth, tasks, solutions, benchmark, results, reviews, misc):
        api.include_router(module.router)

    @api.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    app.include_router(api)
    return app
