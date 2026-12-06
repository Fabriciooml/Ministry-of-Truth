from __future__ import annotations

import asyncio
import html
import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import feedparser

from ..security import assert_public_url
from ..seed import GROUPS
from ..store import Feed
from .base import Context

log = logging.getLogger(__name__)
TAG_RE = re.compile(r"<[^>]+>")
MAX_BYTES = 2 * 1024 * 1024
MAX_HOPS = 5
FEED_TIMEOUT = 15.0  # per feed, covering DNS, redirect hops and the body
REDIRECTS = {301, 302, 303, 307, 308}
_EPOCH = datetime.min.replace(tzinfo=UTC)


@dataclass
class Item:
    title: str
    link: str
    summary: str
    published: datetime | None
    source: str
    lang: str


@dataclass(frozen=True)
class Seen:
    """Normalized links and titles already shown in an earlier edition."""

    links: frozenset[str] = frozenset()
    titles: frozenset[str] = frozenset()


NO_SEEN = Seen()


def clean_text(raw: str, limit: int = 220) -> str:
    text = " ".join(html.unescape(TAG_RE.sub(" ", raw or "")).split())
    if len(text) > limit:
        cut = text[: limit + 1]
        text = (cut.rsplit(" ", 1)[0] if " " in cut else cut[:limit]) + "…"
    return text


def _host_blocked(host: str, blocked: set[str]) -> bool:
    return any(host == b or host.endswith("." + b) for b in blocked)


def _parse_entry(entry, feed: Feed, now: datetime, blocked: set[str]) -> Item | None:
    link, title = (entry.get("link") or "").strip(), clean_text(entry.get("title") or "", 300)
    parts = urlsplit(link)
    host = (parts.hostname or "").lower().rstrip(".")
    if not title or parts.scheme not in {"http", "https"} or not host:
        return None
    if _host_blocked(host, blocked):
        return None
    stamp = entry.get("published_parsed")
    if stamp is None and "updated_parsed" in entry:
        stamp = entry["updated_parsed"]
    published = datetime(*stamp[:6], tzinfo=UTC) if stamp else None
    if feed.max_age_days is not None:
        if published is None or now - published > timedelta(days=feed.max_age_days):
            return None
    if published is not None and published > now + timedelta(days=1):
        return None
    candidates = [entry.get("summary") or ""]
    if entry.get("content"):
        candidates.append(entry.content[0].value or "")
    summary = ""
    for body in candidates:  # skip "Comments", bare link text and similar noise
        text = clean_text(body)
        if len(text) >= 25:
            summary = text
            break
    return Item(title, link, summary, published, feed.name, feed.lang)


def parse_feed(
    content: bytes, feed: Feed, now: datetime, blocked: set[str], seen: Seen = NO_SEEN
) -> list[Item]:
    parsed = feedparser.parse(content)
    if not parsed.entries and not parsed.get("version"):
        raise ValueError("not a feed")
    items = []
    for entry in parsed.entries:
        try:
            item = _parse_entry(entry, feed, now, blocked)
        except (ValueError, TypeError, OverflowError, IndexError, AttributeError):
            continue  # one malformed entry must not drop the whole feed
        # Filtered before sorting and the per-feed cap, so unseen items take the free slots.
        if item is not None and not _seen_before(item, seen):
            items.append(item)
    items.sort(key=lambda i: i.published or _EPOCH, reverse=True)
    return items[: feed.max_items]


def _seen_before(item: Item, seen: Seen) -> bool:
    return _norm_link(item.link) in seen.links or _norm(item.title) in seen.titles


def _norm(title: str) -> str:
    folded = unicodedata.normalize("NFKC", title).casefold()
    return re.sub(r"\W+", " ", folded).strip() or title.strip()


def _norm_link(link: str) -> str:
    parts = urlsplit(link)
    query = [(k, v) for k, v in parse_qsl(parts.query) if not k.lower().startswith("utm_")]
    path = parts.path.rstrip("/")
    return urlunsplit((parts.scheme, parts.netloc.lower(), path, urlencode(query), ""))


def normalize_blocked(entries) -> set[str]:
    out = set()
    for d in entries if isinstance(entries, list) else []:
        if not isinstance(d, str):
            continue
        d = d.strip().lower()
        for prefix in ("https://", "http://"):
            d = d.removeprefix(prefix)
        d = d.split("/")[0].lstrip(".").removeprefix("www.")
        if d:
            out.add(d)
    return out


class NewsSection:
    name = "news"
    title = "News"
    timeout = 60.0

    def __init__(self, resolver=None) -> None:
        self._resolver = resolver

    async def _download(self, ctx: Context, url: str) -> bytes:
        """Fetch with manual redirects so every hop is checked against the SSRF guard."""
        for _ in range(MAX_HOPS + 1):
            await asyncio.to_thread(assert_public_url, url, resolver=self._resolver)
            async with ctx.http.stream(
                "GET",
                url,
                headers={"Accept-Encoding": "identity"},  # no decompression bombs
                follow_redirects=False,
            ) as response:
                if response.status_code in REDIRECTS:
                    location = response.headers.get("location")
                    if not location:
                        raise ValueError("redirect without location")
                    url = urljoin(url, location)
                    continue
                response.raise_for_status()
                declared = response.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > MAX_BYTES:
                    raise ValueError("feed too large")
                buf = bytearray()
                async for chunk in response.aiter_bytes():
                    buf.extend(chunk)
                    if len(buf) > MAX_BYTES:
                        raise ValueError("feed too large")
                return bytes(buf)
        raise ValueError("too many redirects")

    async def fetch(self, ctx: Context) -> dict:
        feeds = await ctx.store.list_feeds(enabled_only=True)
        blocked = normalize_blocked(await ctx.store.get_json("blocked_domains", []))
        shown_links, shown_titles = await ctx.store.load_seen_news(ctx.now.date())
        seen = Seen(frozenset(shown_links), frozenset(shown_titles))
        gate = asyncio.Semaphore(8)

        async def fetch_one(feed: Feed) -> list[Item]:
            content = await self._download(ctx, feed.url)
            return await asyncio.to_thread(
                parse_feed, content, feed, ctx.now.astimezone(UTC), blocked, seen
            )

        async def one(feed: Feed) -> list[Item]:
            async with gate:
                return await asyncio.wait_for(fetch_one(feed), FEED_TIMEOUT)

        results = await asyncio.gather(*(one(f) for f in feeds), return_exceptions=True)
        failed = []
        for feed, result in zip(feeds, results, strict=True):
            if isinstance(result, BaseException):
                failed.append(feed.name)
                log.warning("feed %s failed: %s", feed.name, type(result).__name__)
        if feeds and len(failed) == len(feeds):
            raise RuntimeError("all feeds failed")
        by_group: dict[str, list[Item]] = {}
        for feed, result in zip(feeds, results, strict=True):
            if not isinstance(result, BaseException):
                by_group.setdefault(feed.group, []).extend(result)
        tz = ctx.now.tzinfo
        shown: list[tuple[str, str]] = []
        groups = []
        for key, title, limit in GROUPS:
            seen_links, seen_titles, picked = set(), set(), []
            ordered = sorted(
                by_group.get(key, []), reverse=True, key=lambda i: i.published or _EPOCH
            )
            for item in ordered:
                if _norm_link(item.link) in seen_links or _norm(item.title) in seen_titles:
                    continue
                seen_links.add(_norm_link(item.link))
                seen_titles.add(_norm(item.title))
                when = (
                    item.published.astimezone(tz).strftime("%b %d, %H:%M") if item.published else ""
                )
                picked.append(
                    {
                        "title": item.title,
                        "link": item.link,
                        "summary": item.summary,
                        "source": item.source,
                        "lang": item.lang,
                        "when": when,
                    }
                )
                shown.append((_norm_link(item.link), _norm(item.title)))
                if len(picked) == limit:
                    break
            if picked:
                groups.append({"key": key, "title": title, "items": picked})
        await ctx.store.record_seen_news(ctx.now.date(), shown)
        warnings = (
            [f"{len(failed)}/{len(feeds)} feeds failed: {', '.join(failed)}"] if failed else []
        )
        return {"groups": groups, "warnings": warnings}
