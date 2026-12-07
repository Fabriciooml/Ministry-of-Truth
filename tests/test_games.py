import asyncio
import socket

import httpx
import respx

from ministry_of_truth.sections import REGISTRY
from ministry_of_truth.sections import games as games_module
from ministry_of_truth.sections.games import BUDGET_WARNING, GamesSection


def public_resolver(host, port, **kw):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("142.250.0.1", port))]


def section():
    return GamesSection(resolver=public_resolver)


def test_registered_with_title():
    assert isinstance(REGISTRY["games"], GamesSection)
    assert REGISTRY["games"].title == "Approved Deviations"


async def test_no_games_is_an_empty_box_not_an_error(ctx):
    assert await section().fetch(ctx) == {"games": [], "warnings": []}


@respx.mock
async def test_lists_enabled_games_in_position_order_and_alive_ones_warn_nothing(ctx):
    await ctx.store.add_game("B", "https://b.example/", "bee", "en", 2)
    await ctx.store.add_game("A", "https://a.example/", "a", "pt", 1)
    off = await ctx.store.add_game("Off", "https://off.example/", "o", "en", 3)
    await ctx.store.set_game_enabled(off, False)
    respx.head("https://a.example/").mock(return_value=httpx.Response(200))
    # 403 (bot wall) and 3xx are alive.
    respx.head("https://b.example/").mock(return_value=httpx.Response(403))
    data = await section().fetch(ctx)
    assert data["games"] == [
        {"name": "A", "url": "https://a.example/", "description": "a", "lang": "pt"},
        {"name": "B", "url": "https://b.example/", "description": "bee", "lang": "en"},
    ]
    assert data["warnings"] == []


@respx.mock
async def test_404_410_and_connection_errors_are_dead_but_stay_listed(ctx):
    for i, name in enumerate(["Gone", "Removed", "Down", "Moved"], start=1):
        await ctx.store.add_game(name, f"https://{name.lower()}.example/", "d", "en", i)
    respx.head("https://gone.example/").mock(return_value=httpx.Response(404))
    respx.head("https://removed.example/").mock(return_value=httpx.Response(410))
    respx.head("https://down.example/").mock(side_effect=httpx.ConnectError("refused"))
    respx.head("https://moved.example/").mock(
        return_value=httpx.Response(301, headers={"location": "http://169.254.169.254/"})
    )
    internal = respx.get("http://169.254.169.254/").mock(return_value=httpx.Response(200))
    data = await section().fetch(ctx)
    assert [g["name"] for g in data["games"]] == ["Gone", "Removed", "Down", "Moved"]
    assert data["warnings"] == [
        "Gone could not be reached. Its existence is under review.",
        "Removed could not be reached. Its existence is under review.",
        "Down could not be reached. Its existence is under review.",
    ]
    assert not internal.called  # redirects are never followed


@respx.mock
async def test_head_405_falls_back_to_get(ctx):
    await ctx.store.add_game("NoHead", "https://nohead.example/", "d", "en", 1)
    await ctx.store.add_game("NoHeadGone", "https://nohead-gone.example/", "d", "en", 2)
    respx.head("https://nohead.example/").mock(return_value=httpx.Response(405))
    get_ok = respx.get("https://nohead.example/").mock(return_value=httpx.Response(200))
    respx.head("https://nohead-gone.example/").mock(return_value=httpx.Response(405))
    respx.get("https://nohead-gone.example/").mock(return_value=httpx.Response(404))
    data = await section().fetch(ctx)
    assert get_ok.called
    assert data["warnings"] == ["NoHeadGone could not be reached. Its existence is under review."]


async def test_private_address_is_dead_and_never_requested(ctx):
    await ctx.store.add_game("Evil", "http://10.0.0.1/", "d", "en", 1)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.head("http://10.0.0.1/").mock(return_value=httpx.Response(200))
        data = await GamesSection().fetch(ctx)  # real resolver: 10.0.0.1 is private
    assert not route.called
    assert data["warnings"] == ["Evil could not be reached. Its existence is under review."]


async def test_slow_game_times_out_as_dead(ctx, monkeypatch):
    await ctx.store.add_game("Slow", "https://slow.example/", "d", "en", 1)
    await ctx.store.add_game("Fast", "https://fast.example/", "d", "en", 2)
    monkeypatch.setattr(games_module, "CHECK_TIMEOUT", 0.05)

    async def alive(self, ctx, url):
        if "slow" in url:
            await asyncio.sleep(1)
        return True

    monkeypatch.setattr(GamesSection, "_alive", alive)
    data = await section().fetch(ctx)
    assert data["warnings"] == ["Slow could not be reached. Its existence is under review."]


async def test_budget_exhausted_still_lists_games_with_one_correction(ctx, monkeypatch):
    await ctx.store.add_game("A", "https://a.example/", "d", "en", 1)
    await ctx.store.add_game("B", "https://b.example/", "d", "en", 2)
    monkeypatch.setattr(games_module, "CHECK_BUDGET", 0.05)

    async def alive(self, ctx, url):
        await asyncio.sleep(1)
        return True

    monkeypatch.setattr(GamesSection, "_alive", alive)
    data = await section().fetch(ctx)
    assert [g["name"] for g in data["games"]] == ["A", "B"]
    assert data["warnings"] == [BUDGET_WARNING]
