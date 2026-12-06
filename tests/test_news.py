import socket
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import feedparser
import httpx
import pytest
import respx

from ministry_of_truth.sections import REGISTRY
from ministry_of_truth.sections.news import NO_SEEN, NewsSection, Seen, clean_text, parse_feed
from ministry_of_truth.store import Feed

TZ = ZoneInfo("America/Sao_Paulo")
NOW = datetime(2026, 11, 27, 4, 30, tzinfo=TZ)

RSS = b"""<?xml version="1.0"?>
<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><title>T</title>
<item><title>Fresh one</title><link>https://ok.example/a</link>
 <description>&lt;p&gt;Hello &lt;b&gt;world&lt;/b&gt; this is a long enough summary
  text.&lt;/p&gt;</description>
 <pubDate>Fri, 27 Nov 2026 06:00:00 +0000</pubDate></item>
<item><title>Content only</title><link>https://ok.example/b</link>
 <content:encoded>&lt;div&gt;Body from content encoded that is long
  enough.&lt;/div&gt;</content:encoded>
 <pubDate>Fri, 27 Nov 2026 05:00:00 +0000</pubDate></item>
<item><title>Paywalled</title><link>https://www.nytimes.com/x</link>
 <pubDate>Fri, 27 Nov 2026 07:00:00 +0000</pubDate></item>
<item><title>Too old</title><link>https://ok.example/old</link>
 <pubDate>Mon, 01 Jan 2026 07:00:00 +0000</pubDate></item>
<item><title>Fresh one</title><link>https://ok.example/dup</link>
 <pubDate>Fri, 27 Nov 2026 04:00:00 +0000</pubDate></item>
<item><title>Noisy</title><link>https://ok.example/noisy</link>
 <description>Comments</description>
 <pubDate>Fri, 27 Nov 2026 03:00:00 +0000</pubDate></item>
</channel></rss>"""


def feed(**kw):
    base = dict(
        id=1,
        name="Src",
        url="https://ok.example/rss",
        group="tech",
        lang="en",
        max_items=5,
        max_age_days=2,
        enabled=True,
    )
    return Feed(**{**base, **kw})


def test_clean_text_strips_tags_entities_and_truncates():
    assert clean_text("<p>Hi &amp; <b>bye</b></p>") == "Hi & bye"
    assert clean_text("word " * 100).endswith("…") and len(clean_text("word " * 100)) <= 221
    assert clean_text("<a>Comments</a>") == "Comments"


def test_parse_feed_filters_sorts_and_reads_content_encoded():
    items = parse_feed(RSS, feed(), NOW, {"nytimes.com"})
    assert [i.title for i in items] == ["Fresh one", "Content only", "Fresh one", "Noisy"]
    assert items[0].summary.startswith("Hello world")
    assert items[1].summary.startswith("Body from content encoded")
    assert items[3].summary == ""
    assert all("nytimes" not in i.link for i in items)
    assert items[0].source == "Src" and items[0].lang == "en"


def test_parse_feed_caps_items():
    assert len(parse_feed(RSS, feed(max_items=1), NOW, set())) == 1


def test_parse_feed_rejects_html():
    with pytest.raises(ValueError):
        parse_feed(b"<html><body>blocked</body></html>", feed(), NOW, set())


def test_blocked_domain_matches_host_not_substring():
    rss = b"""<rss version="2.0"><channel><title>T</title>
<item><title>Lookalike</title><link>https://notnytimes.com/x</link></item>
<item><title>Query</title><link>https://ok.example/p?u=nytimes.com</link></item>
<item><title>Sub</title><link>https://a.nytimes.com/x</link></item>
</channel></rss>"""
    items = parse_feed(rss, feed(max_age_days=None), NOW, {"nytimes.com"})
    assert [i.title for i in items] == ["Lookalike", "Query"]


def test_non_http_links_dropped():
    rss = b"""<rss version="2.0"><channel><title>T</title>
<item><title>Evil</title><link>javascript:alert(1)</link></item>
<item><title>Data</title><link>data:text/html,hi</link></item>
<item><title>Fine</title><link>http://ok.example/f</link></item>
</channel></rss>"""
    assert [i.title for i in parse_feed(rss, feed(max_age_days=None), NOW, set())] == ["Fine"]


def test_malformed_entry_does_not_drop_feed(monkeypatch):
    good = feedparser.FeedParserDict(
        title="Good", link="https://ok.example/g", published_parsed=(2026, 11, 27, 5, 0, 0, 0, 0, 0)
    )
    bad = feedparser.FeedParserDict(
        title="Bad", link="https://ok.example/b", published_parsed=(2026, 13, 45, 5, 0, 0, 0, 0, 0)
    )
    fake = SimpleNamespace(entries=[bad, good], bozo=0, feed={"title": "x"})
    monkeypatch.setattr(feedparser, "parse", lambda _c: fake)
    items = parse_feed(b"x", feed(), NOW, set())
    assert [i.title for i in items] == ["Good"]


def test_mixed_dated_and_undated_sort_without_error():
    rss = b"""<rss version="2.0"><channel><title>T</title>
<item><title>Undated</title><link>https://ok.example/u</link></item>
<item><title>Dated</title><link>https://ok.example/d</link>
 <pubDate>Fri, 27 Nov 2026 05:00:00 +0000</pubDate></item>
</channel></rss>"""
    items = parse_feed(rss, feed(max_age_days=None), NOW, set())
    assert [i.title for i in items] == ["Dated", "Undated"]


def public_resolver(host, port, **kw):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]


def mixed_resolver(host, port, **kw):
    ip = "169.254.169.254" if host == "169.254.169.254" else "93.184.216.34"
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]


def test_registered():
    assert "news" in REGISTRY


@respx.mock
async def test_fetch_groups_dedupes_and_survives_failed_feed(ctx):
    await ctx.store.set_json("blocked_domains", ["nytimes.com"])
    await ctx.store.add_feed("Good", "https://ok.example/rss", "tech", "en", 5, 2)
    await ctx.store.add_feed("Dead", "https://dead.example/rss", "tech", "en", 5, 2)
    await ctx.store.add_feed("Empty", "https://empty.example/rss", "games", "en", 5, 2)
    respx.get("https://ok.example/rss").mock(return_value=httpx.Response(200, content=RSS))
    respx.get("https://dead.example/rss").mock(return_value=httpx.Response(500, content=b"SECRET"))
    respx.get("https://empty.example/rss").mock(
        return_value=httpx.Response(200, content=b'<rss version="2.0"><channel/></rss>')
    )
    data = await NewsSection(resolver=public_resolver).fetch(ctx)
    assert [g["key"] for g in data["groups"]] == ["tech"]  # empty groups omitted
    titles = [i["title"] for i in data["groups"][0]["items"]]
    assert titles == ["Fresh one", "Content only", "Noisy"]  # duplicate title collapsed
    assert data["warnings"] == ["1/3 feeds failed: Dead"]
    assert all("SECRET" not in w for w in data["warnings"])
    assert set(data["groups"][0]["items"][0]) == {
        "title",
        "link",
        "summary",
        "source",
        "lang",
        "when",
    }


@respx.mock
async def test_all_feeds_failing_raises(ctx):
    await ctx.store.add_feed("Dead", "https://dead.example/rss", "tech")
    respx.get("https://dead.example/rss").mock(return_value=httpx.Response(500))
    with pytest.raises(RuntimeError):
        await NewsSection(resolver=public_resolver).fetch(ctx)


@respx.mock
async def test_public_redirect_is_followed(ctx):
    await ctx.store.add_feed("Good", "http://ok.example/rss", "tech", "en", 5, 2)
    respx.get("http://ok.example/rss").mock(
        return_value=httpx.Response(301, headers={"Location": "https://www.ok.example/feed"})
    )
    respx.get("https://www.ok.example/feed").mock(return_value=httpx.Response(200, content=RSS))
    data = await NewsSection(resolver=public_resolver).fetch(ctx)
    assert "Fresh one" in [i["title"] for i in data["groups"][0]["items"]]


@respx.mock
async def test_redirect_to_internal_address_fails_without_request(ctx):
    await ctx.store.add_feed("Evil", "https://evil.example/rss", "tech")
    await ctx.store.add_feed("Good", "https://ok.example/rss", "tech", "en", 5, 2)
    respx.get("https://evil.example/rss").mock(
        return_value=httpx.Response(302, headers={"Location": "http://169.254.169.254/latest"})
    )
    internal = respx.get("http://169.254.169.254/latest").mock(
        return_value=httpx.Response(200, content=RSS)
    )
    respx.get("https://ok.example/rss").mock(return_value=httpx.Response(200, content=RSS))
    data = await NewsSection(resolver=mixed_resolver).fetch(ctx)
    assert not internal.called
    assert any("Evil" in w for w in data["warnings"])


@respx.mock
async def test_redirect_loop_fails(ctx):
    await ctx.store.add_feed("Loop", "https://loop.example/rss", "tech")
    route = respx.get("https://loop.example/rss").mock(
        return_value=httpx.Response(302, headers={"Location": "https://loop.example/rss"})
    )
    with pytest.raises(RuntimeError):
        await NewsSection(resolver=public_resolver).fetch(ctx)
    assert route.call_count <= 6


@respx.mock
async def test_oversized_feed_fails(ctx):
    await ctx.store.add_feed("Big", "https://big.example/rss", "tech")
    respx.get("https://big.example/rss").mock(
        return_value=httpx.Response(200, content=b"x" * (2 * 1024 * 1024 + 1))
    )
    with pytest.raises(RuntimeError):
        await NewsSection(resolver=public_resolver).fetch(ctx)


UNDATED = b"""<rss version="2.0"><channel><title>T</title>
<item><title>Undated</title><link>https://ok.example/u</link></item></channel></rss>"""


def test_undated_dropped_when_max_age_set_kept_when_none():
    assert parse_feed(UNDATED, feed(max_age_days=2), NOW, set()) == []
    assert len(parse_feed(UNDATED, feed(max_age_days=None), NOW, set())) == 1


def test_garbage_pubdate_via_feedparser_stays_undated():
    rss = b"""<rss version="2.0"><channel><title>T</title>
<item><title>G</title><link>https://ok.example/g</link><pubDate>not a date</pubDate></item>
</channel></rss>"""
    items = parse_feed(rss, feed(max_age_days=None), NOW, set())
    assert [i.published for i in items] == [None]
    assert parse_feed(rss, feed(max_age_days=2), NOW, set()) == []


def test_far_future_entries_dropped():
    rss = b"""<rss version="2.0"><channel><title>T</title>
<item><title>Future</title><link>https://ok.example/f</link>
 <pubDate>Mon, 30 Nov 2026 05:00:00 +0000</pubDate></item>
<item><title>Soon</title><link>https://ok.example/s</link>
 <pubDate>Fri, 27 Nov 2026 12:00:00 +0000</pubDate></item></channel></rss>"""
    assert [i.title for i in parse_feed(rss, feed(), NOW, set())] == ["Soon"]


def test_summary_falls_back_to_content_when_short():
    rss = b"""<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">
<channel><title>T</title><item><title>X</title><link>https://ok.example/x</link>
 <description>Comments</description>
 <content:encoded>&lt;p&gt;The real body is long enough here.&lt;/p&gt;</content:encoded>
 <pubDate>Fri, 27 Nov 2026 05:00:00 +0000</pubDate></item></channel></rss>"""
    assert parse_feed(rss, feed(), NOW, set())[0].summary == "The real body is long enough here."


def test_clean_text_space_at_limit_keeps_word():
    assert clean_text("aaaa bbbb cccc", limit=9) == "aaaa bbbb…"
    assert clean_text("aaaa bbbb cccc", limit=8) == "aaaa…"


async def _run_blocklist(ctx, entries):
    await ctx.store.set_json("blocked_domains", entries)
    await ctx.store.add_feed("Good", "https://ok.example/rss", "tech", "en", 5, 2)
    respx.get("https://ok.example/rss").mock(return_value=httpx.Response(200, content=RSS))
    data = await NewsSection(resolver=public_resolver).fetch(ctx)
    return [i["link"] for i in data["groups"][0]["items"]]


@pytest.mark.parametrize(
    "entry", ["NYTimes.com", "  nytimes.com ", "https://www.nytimes.com/", ".nytimes.com"]
)
@respx.mock
async def test_blocklist_normalised(ctx, entry):
    links = await _run_blocklist(ctx, [entry, None, 5, "  "])
    assert all("nytimes" not in link for link in links)


@respx.mock
async def test_blocklist_junk_entries_do_not_raise(ctx):
    links = await _run_blocklist(ctx, [None, 5, "", ["x"]])
    assert any("nytimes" in link for link in links)


@respx.mock
async def test_dedupe_punctuation_titles_and_utm_links(ctx):
    rss = b"""<rss version="2.0"><channel><title>T</title>
<item><title>!!!</title><link>https://ok.example/1</link>
 <pubDate>Fri, 27 Nov 2026 05:00:00 +0000</pubDate></item>
<item><title>???</title><link>https://ok.example/2</link>
 <pubDate>Fri, 27 Nov 2026 04:59:00 +0000</pubDate></item>
<item><title>Story A</title><link>https://ok.example/s/?utm_source=x&amp;id=1</link>
 <pubDate>Fri, 27 Nov 2026 04:58:00 +0000</pubDate></item>
<item><title>Other title</title><link>https://ok.example/s?id=1</link>
 <pubDate>Fri, 27 Nov 2026 04:57:00 +0000</pubDate></item>
<item><title>\xc3\x89COLE</title><link>https://ok.example/e1</link>
 <pubDate>Fri, 27 Nov 2026 04:56:00 +0000</pubDate></item>
<item><title>\xc3\xa9cole</title><link>https://ok.example/e2</link>
 <pubDate>Fri, 27 Nov 2026 04:55:00 +0000</pubDate></item></channel></rss>"""
    await ctx.store.add_feed("Good", "https://ok.example/rss", "tech", "en", 10, 2)
    respx.get("https://ok.example/rss").mock(return_value=httpx.Response(200, content=rss))
    data = await NewsSection(resolver=public_resolver).fetch(ctx)
    items = data["groups"][0]["items"]
    assert [i["title"] for i in items] == ["!!!", "???", "Story A", "ÉCOLE"]
    assert items[2]["link"] == "https://ok.example/s/?utm_source=x&id=1"


@respx.mock
async def test_relative_location_followed(ctx):
    await ctx.store.add_feed("Good", "https://ok.example/old", "tech", "en", 5, 2)
    respx.get("https://ok.example/old").mock(
        return_value=httpx.Response(302, headers={"Location": "/new/rss"})
    )
    respx.get("https://ok.example/new/rss").mock(return_value=httpx.Response(200, content=RSS))
    data = await NewsSection(resolver=public_resolver).fetch(ctx)
    assert data["groups"]


@respx.mock
async def test_303_followed(ctx):
    await ctx.store.add_feed("Good", "https://ok.example/old", "tech", "en", 5, 2)
    respx.get("https://ok.example/old").mock(
        return_value=httpx.Response(303, headers={"Location": "https://ok.example/n"})
    )
    respx.get("https://ok.example/n").mock(return_value=httpx.Response(200, content=RSS))
    assert (await NewsSection(resolver=public_resolver).fetch(ctx))["groups"]


@respx.mock
async def test_missing_location_fails(ctx):
    await ctx.store.add_feed("Bad", "https://bad.example/rss", "tech")
    respx.get("https://bad.example/rss").mock(return_value=httpx.Response(302))
    with pytest.raises(RuntimeError):
        await NewsSection(resolver=public_resolver).fetch(ctx)


@respx.mock
async def test_redirect_to_non_http_scheme_fails(ctx):
    await ctx.store.add_feed("Bad", "https://bad.example/rss", "tech")
    respx.get("https://bad.example/rss").mock(
        return_value=httpx.Response(302, headers={"Location": "file:///etc/passwd"})
    )
    with pytest.raises(RuntimeError):
        await NewsSection(resolver=public_resolver).fetch(ctx)


@respx.mock
async def test_internal_first_url_never_requested(ctx):
    await ctx.store.add_feed("Bad", "http://169.254.169.254/rss", "tech")
    route = respx.get("http://169.254.169.254/rss").mock(
        return_value=httpx.Response(200, content=RSS)
    )
    with pytest.raises(RuntimeError):
        await NewsSection(resolver=mixed_resolver).fetch(ctx)
    assert not route.called


def _chain(n):
    for i in range(n):
        respx.get(f"https://h.example/{i}").mock(
            return_value=httpx.Response(302, headers={"Location": f"https://h.example/{i + 1}"})
        )
    respx.get(f"https://h.example/{n}").mock(return_value=httpx.Response(200, content=RSS))


@respx.mock
async def test_five_hops_ok_six_rejected(ctx):
    await ctx.store.add_feed("Hops", "https://h.example/0", "tech", "en", 5, 2)
    _chain(5)
    assert (await NewsSection(resolver=public_resolver).fetch(ctx))["groups"]
    respx.reset()
    _chain(6)
    with pytest.raises(RuntimeError):
        await NewsSection(resolver=public_resolver).fetch(ctx)


@respx.mock
async def test_content_length_over_cap_rejected_and_identity_encoding(ctx):
    await ctx.store.add_feed("Big", "https://big.example/rss", "tech")
    route = respx.get("https://big.example/rss").mock(
        return_value=httpx.Response(
            200, content=RSS, headers={"Content-Length": str(3 * 1024 * 1024)}
        )
    )
    with pytest.raises(RuntimeError):
        await NewsSection(resolver=public_resolver).fetch(ctx)
    assert route.calls[0].request.headers["accept-encoding"] == "identity"


@respx.mock
async def test_failures_logged_by_class_name_only(ctx, caplog):
    await ctx.store.add_feed("Good", "https://ok.example/rss", "tech", "en", 5, 2)
    await ctx.store.add_feed("Dead", "https://dead.example/rss", "tech", "en", 5, 2)
    respx.get("https://ok.example/rss").mock(return_value=httpx.Response(200, content=RSS))
    respx.get("https://dead.example/rss").mock(return_value=httpx.Response(500, content=b"SECRET"))
    with caplog.at_level("WARNING"):
        data = await NewsSection(resolver=public_resolver).fetch(ctx)
    assert "feed Dead failed: HTTPStatusError" in caplog.text
    assert "SECRET" not in caplog.text
    assert data["warnings"] == ["1/2 feeds failed: Dead"]


@respx.mock
async def test_hanging_feed_is_a_partial_failure_not_a_blank_section(ctx, monkeypatch):
    import asyncio

    monkeypatch.setattr("ministry_of_truth.sections.news.FEED_TIMEOUT", 0.2)
    await ctx.store.add_feed("Good", "https://ok.example/rss", "tech", "en", 5, 2)
    await ctx.store.add_feed("Hang", "https://hang.example/rss", "tech", "en", 5, 2)
    respx.get("https://ok.example/rss").mock(return_value=httpx.Response(200, content=RSS))

    async def hang(request):
        await asyncio.sleep(30)
        return httpx.Response(200, content=RSS)

    respx.get("https://hang.example/rss").mock(side_effect=hang)
    data = await NewsSection(resolver=public_resolver).fetch(ctx)
    assert "Fresh one" in [i["title"] for i in data["groups"][0]["items"]]
    assert data["warnings"] == ["1/2 feeds failed: Hang"]


@respx.mock
async def test_feed_parsing_runs_off_the_event_loop(ctx, monkeypatch):
    import threading

    from ministry_of_truth.sections import news as news_mod

    seen = []
    real = news_mod.parse_feed

    def spy(*a, **kw):
        seen.append(threading.current_thread())
        return real(*a, **kw)

    monkeypatch.setattr(news_mod, "parse_feed", spy)
    await ctx.store.add_feed("Good", "https://ok.example/rss", "tech", "en", 5, 2)
    respx.get("https://ok.example/rss").mock(return_value=httpx.Response(200, content=RSS))
    await NewsSection(resolver=public_resolver).fetch(ctx)
    assert seen and all(t is not threading.main_thread() for t in seen)


THREE = b"""<rss version="2.0"><channel><title>T</title>
<item><title>Story A</title><link>https://ok.example/a</link>
 <pubDate>Fri, 27 Nov 2026 07:00:00 +0000</pubDate></item>
<item><title>Story B</title><link>https://ok.example/b</link>
 <pubDate>Fri, 27 Nov 2026 06:00:00 +0000</pubDate></item>
<item><title>Story C</title><link>https://ok.example/c</link>
 <pubDate>Fri, 27 Nov 2026 05:00:00 +0000</pubDate></item></channel></rss>"""


def on_day(ctx, days):
    return replace(ctx, now=ctx.now + timedelta(days=days))


def titles_of(data):
    return [i["title"] for g in data["groups"] for i in g["items"]]


async def add_ok_feed(ctx, max_items, route_content=THREE):
    await ctx.store.add_feed("Good", "https://ok.example/rss", "tech", "en", max_items, 3)
    return respx.get("https://ok.example/rss").mock(
        return_value=httpx.Response(200, content=route_content)
    )


def test_parse_feed_skips_seen_before_applying_the_item_cap():
    seen = Seen(frozenset({"https://ok.example/a"}), frozenset())
    items = parse_feed(THREE, feed(max_items=2, max_age_days=3), NOW, set(), seen)
    assert [i.title for i in items] == ["Story B", "Story C"]
    assert NO_SEEN == Seen(frozenset(), frozenset())


@respx.mock
async def test_items_shown_on_an_earlier_day_are_hidden(ctx):
    await add_ok_feed(ctx, 5)
    section = NewsSection(resolver=public_resolver)
    assert titles_of(await section.fetch(ctx)) == ["Story A", "Story B", "Story C"]
    tomorrow = await section.fetch(on_day(ctx, 1))
    assert tomorrow["groups"] == []


@respx.mock
async def test_hidden_items_free_their_slot_for_unseen_ones(ctx):
    await add_ok_feed(ctx, 2)
    section = NewsSection(resolver=public_resolver)
    assert titles_of(await section.fetch(ctx)) == ["Story A", "Story B"]
    assert titles_of(await section.fetch(on_day(ctx, 1))) == ["Story C"]


@respx.mock
async def test_rebuilding_the_same_day_keeps_the_news(ctx):
    await add_ok_feed(ctx, 2)
    section = NewsSection(resolver=public_resolver)
    first = titles_of(await section.fetch(ctx))
    assert titles_of(await section.fetch(ctx)) == first == ["Story A", "Story B"]


@respx.mock
async def test_an_item_stays_hidden_on_the_third_day(ctx):
    await add_ok_feed(ctx, 2)
    section = NewsSection(resolver=public_resolver)
    await section.fetch(ctx)  # shows A, B
    await section.fetch(on_day(ctx, 1))  # shows C
    assert (await section.fetch(on_day(ctx, 2)))["groups"] == []


@respx.mock
async def test_a_republished_title_or_link_is_still_hidden(ctx):
    route = await add_ok_feed(ctx, 5)
    section = NewsSection(resolver=public_resolver)
    await section.fetch(ctx)
    same_title = THREE.replace(b"https://ok.example/a", b"https://ok.example/a2")
    same_link = THREE.replace(b"Story B", b"Story B (updated)")
    route.mock(
        return_value=httpx.Response(
            200,
            content=same_title.replace(b"Story C", b"Z").replace(b"ok.example/c", b"ok.example/z"),
        )
    )
    assert titles_of(await section.fetch(on_day(ctx, 1))) == ["Z"]  # A hidden by title
    route.mock(return_value=httpx.Response(200, content=same_link))
    # B hidden by link although its title changed; the retitled A and C are hidden too.
    assert "Story B (updated)" not in titles_of(await section.fetch(on_day(ctx, 1)))


@respx.mock
async def test_hidden_across_groups(ctx):
    await add_ok_feed(ctx, 5)
    section = NewsSection(resolver=public_resolver)
    await section.fetch(ctx)
    await ctx.store.add_feed("Other", "https://other.example/rss", "games", "en", 5, 3)
    respx.get("https://other.example/rss").mock(return_value=httpx.Response(200, content=THREE))
    assert (await section.fetch(on_day(ctx, 1)))["groups"] == []
