from __future__ import annotations

import asyncio
import logging

from ..security import assert_public_url
from .base import Context

log = logging.getLogger(__name__)

CHECK_TIMEOUT = 5.0  # per game
CHECK_BUDGET = 8.0  # all games together; stays under the section timeout
DEAD_STATUSES = {404, 410}
DEAD_WARNING = "{name} could not be reached. Its existence is under review."
BUDGET_WARNING = "The Ministry could not verify today's deviations."


class GamesSection:
    name = "games"
    title = "Approved Deviations"
    timeout = 10.0

    def __init__(self, resolver=None) -> None:
        self._resolver = resolver

    async def _alive(self, ctx: Context, url: str) -> bool:
        await asyncio.to_thread(assert_public_url, url, resolver=self._resolver)
        # Never follow redirects: the target would bypass assert_public_url. A 3xx is alive.
        response = await ctx.http.head(url, follow_redirects=False)
        status = response.status_code
        if status == 405:
            async with ctx.http.stream("GET", url, follow_redirects=False) as streamed:
                status = streamed.status_code  # body is never read
        return status not in DEAD_STATUSES

    async def _check(self, ctx: Context, url: str) -> bool:
        try:
            return await asyncio.wait_for(self._alive(ctx, url), CHECK_TIMEOUT)
        except Exception as exc:  # noqa: BLE001 - unreachable, unsafe or slow means dead
            log.info("game link check failed for %s: %s", url, type(exc).__name__)
            return False

    async def fetch(self, ctx: Context) -> dict:
        rows = await ctx.store.list_games(enabled_only=True)
        games = [
            {"name": g.name, "url": g.url, "description": g.description, "lang": g.lang}
            for g in rows
        ]
        warnings: list[str] = []
        if rows:
            try:
                results = await asyncio.wait_for(
                    asyncio.gather(*(self._check(ctx, g.url) for g in rows)), CHECK_BUDGET
                )
            except TimeoutError:
                warnings.append(BUDGET_WARNING)
            else:
                warnings += [
                    DEAD_WARNING.format(name=g.name)
                    for g, alive in zip(rows, results, strict=True)
                    if not alive
                ]
        return {"games": games, "warnings": warnings}
