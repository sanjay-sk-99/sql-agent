"""FastAPI entrypoint. Run with: uv run uvicorn api.main:app --reload --port 8000

No route logic lives here -- it stays a stable, rarely-touched wrapper around
CORS config and router registration.
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.routes import chat
from sqlagent.config import settings

app = FastAPI(title="SQL Agent API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.frontend_origin_list,
    allow_methods=["POST", "DELETE"],
    allow_headers=["Content-Type"],
)

app.include_router(chat.router)
