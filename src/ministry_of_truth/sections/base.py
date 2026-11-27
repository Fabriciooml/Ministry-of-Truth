from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

import httpx

from ..config import Settings
from ..crypto import Crypto
from ..store import Store


@dataclass
class Context:
    store: Store
    crypto: Crypto
    settings: Settings
    now: datetime
    http: httpx.AsyncClient


class Section(Protocol):
    name: str
    title: str
    timeout: float

    async def fetch(self, ctx: Context) -> dict: ...


@dataclass
class Outcome:
    name: str
    title: str
    ok: bool
    data: dict | None
    error: str | None
    duration_ms: int
    # Sanitised text safe for the unauthenticated public page (never str(exc)).
    public_error: str | None = None
