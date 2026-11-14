"""FastAPI application entry point (also imported by the Vercel function in /api/index.py)."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.db.base import init_db
from app.routes import incidents, system, webhooks

settings = get_settings()
logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    try:
        await init_db()
    except Exception:  # pragma: no cover - surfaced by /api/health instead
        logging.getLogger(__name__).exception("database initialisation failed")
    yield


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="Investigates CI/CD failures with a multi-agent LangGraph workflow, validates fixes in a sandbox "
                "and opens GitHub pull requests after human approval.",
    lifespan=lifespan,
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list or ["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def unhandled(_: Request, exc: Exception):  # pragma: no cover
    logging.getLogger(__name__).exception("unhandled error")
    return JSONResponse(status_code=500, content={"detail": f"Internal error: {type(exc).__name__}"})


app.include_router(system.router)
app.include_router(incidents.router)
app.include_router(webhooks.router)


@app.get("/api")
async def root():
    return {"name": settings.app_name, "docs": "/api/docs", "health": "/api/health"}
