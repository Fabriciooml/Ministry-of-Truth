from __future__ import annotations

import asyncio
import re
import secrets
import sqlite3

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from ..render import env
from ..sections.news import normalize_blocked
from ..security import (
    UnsafeUrl,
    assert_public_url,
    csrf_ok,
    hash_password,
    new_csrf_token,
    verify_password,
)
from ..seed import GROUPS
from ..store import Store

router = APIRouter(prefix="/admin")

# Admin pages: inline <style> and plain same-origin forms, no scripts, never cached.
ADMIN_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
        "base-uri 'none'; frame-ancestors 'none'"
    ),
}

# Verified against when no usable stored hash exists, so timing and text match a wrong password.
_DUMMY_HASH = hash_password(secrets.token_hex(16))


class LoginRequired(Exception):
    pass


def session_epoch(store: Store) -> str:
    """Server-side session generation. Signed cookies cannot be revoked, so every session
    carries the epoch it was issued under; bumping it invalidates all outstanding cookies."""
    epoch = store.get_setting("session_epoch")
    if not epoch:
        epoch = secrets.token_hex(16)
        store.set_setting("session_epoch", epoch)
    return epoch


def bump_session_epoch(store: Store) -> None:
    """Call on logout and on password change."""
    store.set_setting("session_epoch", secrets.token_hex(16))


def is_admin(request: Request) -> bool:
    session = request.session
    return bool(session.get("admin")) and secrets.compare_digest(
        str(session.get("epoch", "")), session_epoch(request.app.state.store)
    )


def require_admin(request: Request) -> None:
    if not is_admin(request):
        raise LoginRequired


MAX_FORM_BYTES = 65536


def _parsable_hash(stored: str) -> bool:
    try:
        scheme, salt_hex, dk_hex = stored.split("$")
        bytes.fromhex(salt_hex)
        bytes.fromhex(dk_hex)
    except ValueError:
        return False
    return scheme == "scrypt"


async def verify_csrf(request: Request) -> None:
    length = request.headers.get("content-length")
    if length is None or not length.isascii() or not length.isdigit():
        raise HTTPException(411, "content-length required", headers=ADMIN_HEADERS)
    if int(length) > MAX_FORM_BYTES:
        raise HTTPException(413, "body too large", headers=ADMIN_HEADERS)
    form = await request.form()
    if not csrf_ok(request.session.get("csrf"), str(form.get("csrf", ""))):
        raise HTTPException(403, "bad csrf token", headers=ADMIN_HEADERS)


def render_admin(request: Request, template: str, status_code: int = 200, **ctx) -> HTMLResponse:
    token = request.session.get("csrf") or new_csrf_token()
    request.session["csrf"] = token
    html = env.get_template(f"admin/{template}").render(
        request=request, csrf=token, is_admin=is_admin(request), **ctx
    )
    return HTMLResponse(html, status_code=status_code, headers=ADMIN_HEADERS)


def redirect(path: str) -> RedirectResponse:
    # Only ever called with fixed in-app paths, never a user-supplied URL.
    return RedirectResponse(path, status_code=303, headers=ADMIN_HEADERS)


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    if is_admin(request):
        return redirect("/admin")
    return render_admin(request, "login.html.j2")


@router.post("/login", dependencies=[Depends(verify_csrf)])
async def login(request: Request):
    password = str((await request.form()).get("password", ""))
    limiter, store = request.app.state.limiter, request.app.state.store
    # Keyed on the TCP peer. Behind Traefik every client shares the proxy IP, so the limit is
    # effectively global; acceptable for a single-user admin. X-Forwarded-For is deliberately
    # NOT honoured (it is client-controlled unless the proxy is trusted and strips it).
    key = request.client.host if request.client else "unknown"
    # Reserve the attempt atomically before the (expensive) scrypt; success resets it.
    if not limiter.try_acquire(key):
        return render_admin(request, "login.html.j2", 429, error="Too many attempts, wait a bit.")
    stored = store.get_setting("password_hash", "") or ""
    if _parsable_hash(stored):
        ok = await asyncio.to_thread(verify_password, password, stored)
    else:
        await asyncio.to_thread(
            verify_password, password, _DUMMY_HASH
        )  # same cost path as a wrong password
        ok = False
    if not ok:
        return render_admin(request, "login.html.j2", 401, error="Wrong password.")
    limiter.reset(key)
    request.session.clear()
    request.session["admin"] = True
    request.session["epoch"] = session_epoch(store)
    request.session["csrf"] = new_csrf_token()
    return redirect("/admin")


@router.post("/logout", dependencies=[Depends(require_admin), Depends(verify_csrf)])
def logout(request: Request):
    bump_session_epoch(request.app.state.store)
    request.session.clear()
    return redirect("/admin/login")


@router.get("", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def dashboard(request: Request):
    return render_admin(request, "dashboard.html.j2", **dashboard_context(request))


def dashboard_context(request: Request) -> dict:
    store = request.app.state.store
    runs = store.list_runs(1)
    return {
        "run": runs[0] if runs else None,
        "statuses": store.section_statuses(runs[0].id) if runs else [],
    }


COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
LANG_RE = re.compile(r"^[A-Za-z]{2,5}$")
_check_url = assert_public_url
# require_admin must run before verify_csrf so anonymous POSTs get the login redirect.
GUARD = [Depends(require_admin)]
WRITE = [Depends(require_admin), Depends(verify_csrf)]


class BadInput(ValueError):
    pass


def _int(value: str, low: int, high: int, label: str) -> int:
    try:
        n = int(value)
    except ValueError as exc:
        raise BadInput(f"{label} must be a number") from exc
    if not low <= n <= high:
        raise BadInput(f"{label} must be between {low} and {high}")
    return n


def _float(value: str, low: float, high: float, label: str) -> float:
    try:
        n = float(value)
    except ValueError as exc:
        raise BadInput(f"{label} must be a number") from exc
    if not low <= n <= high:  # also rejects nan
        raise BadInput(f"{label} must be between {low} and {high}")
    return n


def _field(form, key: str, default: str = "") -> str:
    value = form.get(key, default)
    return value if isinstance(value, str) else default


def _name(value: str) -> str:
    value = value.strip()
    if not 1 <= len(value) <= 80:
        raise BadInput("name must be 1-80 characters")
    return value


# feeds
def feeds_ctx(request: Request) -> dict:
    return {"feeds": request.app.state.store.list_feeds(), "groups": GROUPS}


@router.get("/feeds", response_class=HTMLResponse, dependencies=GUARD)
def feeds_page(request: Request):
    return render_admin(request, "feeds.html.j2", **feeds_ctx(request))


@router.post("/feeds", dependencies=WRITE)
async def feeds_add(request: Request):
    form = await request.form()
    name, url, group = _field(form, "name"), _field(form, "url"), _field(form, "group")
    lang = _field(form, "lang", "pt")
    max_items = _field(form, "max_items", "3")
    max_age_days = _field(form, "max_age_days")
    try:
        if group not in {g[0] for g in GROUPS}:
            raise BadInput("unknown group")
        name = _name(name)
        lang = lang.strip() or "pt"
        if not LANG_RE.fullmatch(lang):
            raise BadInput("language must be 2-5 letters")
        url = url.strip()
        if not url or len(url) > 2048:
            raise BadInput("URL must be 1-2048 characters")
        items = _int(max_items, 1, 20, "max items")
        age = _int(max_age_days, 1, 365, "max age") if max_age_days.strip() else None
        await asyncio.to_thread(_check_url, url)
        request.app.state.store.add_feed(name, url, group, lang, items, age)
    except (BadInput, UnsafeUrl) as exc:
        return render_admin(request, "feeds.html.j2", 400, error=str(exc), **feeds_ctx(request))
    except sqlite3.IntegrityError:
        return render_admin(
            request, "feeds.html.j2", 400, error="that URL is already a feed", **feeds_ctx(request)
        )
    return redirect("/admin/feeds")


@router.post("/feeds/{feed_id}/toggle", dependencies=WRITE)
def feeds_toggle(request: Request, feed_id: int):
    store = request.app.state.store
    for feed in store.list_feeds():
        if feed.id == feed_id:
            store.set_feed_enabled(feed_id, not feed.enabled)
    return redirect("/admin/feeds")


@router.post("/feeds/{feed_id}/delete", dependencies=WRITE)
def feeds_delete(request: Request, feed_id: int):
    request.app.state.store.delete_feed(feed_id)
    return redirect("/admin/feeds")


# calendars
def cals_ctx(request: Request) -> dict:
    return {"calendars": request.app.state.store.list_calendars()}


@router.get("/calendars", response_class=HTMLResponse, dependencies=GUARD)
def calendars_page(request: Request):
    return render_admin(request, "calendars.html.j2", **cals_ctx(request))


@router.post("/calendars", dependencies=WRITE)
async def calendars_add(request: Request):
    form = await request.form()
    name, url = _field(form, "name"), _field(form, "url")
    color = _field(form, "color", "#444444")
    store, crypto = request.app.state.store, request.app.state.crypto
    try:
        name = _name(name)
        if not COLOR_RE.fullmatch(color):
            raise BadInput("color must look like #aabbcc")
        url = url.strip()
        if not url or len(url) > 2048:
            raise BadInput("URL must be 1-2048 characters")
        allowed = tuple(store.get_json("calendar_allowed_hosts", ["calendar.google.com"]))
        await asyncio.to_thread(_check_url, url, allowed_hosts=allowed)
        store.add_calendar(name, color, crypto.encrypt(url))
    except (BadInput, UnsafeUrl) as exc:
        # The submitted URL is a secret: it is never echoed back.
        return render_admin(request, "calendars.html.j2", 400, error=str(exc), **cals_ctx(request))
    except sqlite3.IntegrityError:
        return render_admin(
            request, "calendars.html.j2", 400, error="that name already exists", **cals_ctx(request)
        )
    return redirect("/admin/calendars")


@router.post("/calendars/{cal_id}/toggle", dependencies=WRITE)
def calendars_toggle(request: Request, cal_id: int):
    store = request.app.state.store
    for cal in store.list_calendars():
        if cal.id == cal_id:
            store.set_calendar_enabled(cal_id, not cal.enabled)
    return redirect("/admin/calendars")


@router.post("/calendars/{cal_id}/delete", dependencies=WRITE)
def calendars_delete(request: Request, cal_id: int):
    request.app.state.store.delete_calendar(cal_id)
    return redirect("/admin/calendars")


# sections
@router.get("/sections", response_class=HTMLResponse, dependencies=GUARD)
def sections_page(request: Request):
    return render_admin(
        request, "sections.html.j2", sections=request.app.state.store.list_sections()
    )


@router.post("/sections", dependencies=WRITE)
async def sections_save(request: Request):
    store = request.app.state.store
    form = await request.form()
    try:
        # Only section names already in the store are read from the form.
        updates = [
            (
                sec.name,
                _int(
                    str(form.get(f"position_{sec.name}", sec.position)),
                    1,
                    99,
                    f"{sec.name} position",
                ),
                f"enabled_{sec.name}" in form,
            )
            for sec in store.list_sections()
        ]
    except BadInput as exc:
        return render_admin(
            request, "sections.html.j2", 400, error=str(exc), sections=store.list_sections()
        )
    for name, position, enabled in updates:
        store.set_section(name, position, enabled)
    return redirect("/admin/sections")


# settings
def settings_ctx(request: Request) -> dict:
    s = request.app.state.store
    return {
        "lat": s.get_setting("weather_lat"),
        "lon": s.get_setting("weather_lon"),
        "label": s.get_setting("weather_label"),
        "hour": s.get_setting("generate_hour"),
        "minute": s.get_setting("generate_minute"),
        "blocked": "\n".join(s.get_json("blocked_domains", [])),
        "timezone": request.app.state.settings.timezone,
    }


def _parse_blocked(text: str) -> list[str]:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) > 200:
        raise BadInput("at most 200 blocked domains")
    if any(len(ln) > 253 for ln in lines):
        raise BadInput("a blocked domain is longer than 253 characters")
    out: list[str] = []
    for ln in lines:
        for norm in normalize_blocked([ln]):
            if norm not in out:
                out.append(norm)
    return out


@router.get("/settings", response_class=HTMLResponse, dependencies=GUARD)
def settings_page(request: Request):
    return render_admin(request, "settings.html.j2", **settings_ctx(request))


@router.post("/settings", dependencies=WRITE)
async def settings_save(request: Request):
    form = await request.form()
    weather_lat, weather_lon = _field(form, "weather_lat"), _field(form, "weather_lon")
    weather_label = _field(form, "weather_label")
    generate_hour, generate_minute = _field(form, "generate_hour"), _field(form, "generate_minute")
    blocked_domains = _field(form, "blocked_domains")
    new_password = _field(form, "new_password")
    store = request.app.state.store
    try:
        lat = _float(weather_lat, -90, 90, "latitude")
        lon = _float(weather_lon, -180, 180, "longitude")
        hour = _int(generate_hour, 0, 23, "hour")
        minute = _int(generate_minute, 0, 59, "minute")
        label = weather_label.strip()
        if len(label) > 80:
            raise BadInput("weather label must be at most 80 characters")
        blocked = _parse_blocked(blocked_domains)
        if new_password and not 8 <= len(new_password) <= 256:
            raise BadInput("new password must be 8-256 characters")
    except BadInput as exc:
        return render_admin(
            request, "settings.html.j2", 400, error=str(exc), **settings_ctx(request)
        )
    store.set_setting("weather_lat", str(lat))
    store.set_setting("weather_lon", str(lon))
    store.set_setting("weather_label", label)
    store.set_setting("generate_hour", str(hour))
    store.set_setting("generate_minute", str(minute))
    store.set_json("blocked_domains", blocked)
    if new_password:
        store.set_setting("password_hash", await asyncio.to_thread(hash_password, new_password))
        # Invalidate every other session, then keep this one logged in.
        bump_session_epoch(store)
        request.session["epoch"] = session_epoch(store)
    scheduler = getattr(request.app.state, "scheduler", None)
    if scheduler is not None:
        scheduler.reschedule()
    return redirect("/admin/settings")


# runs
@router.get("/runs", response_class=HTMLResponse, dependencies=GUARD)
def runs_page(request: Request):
    store = request.app.state.store
    runs = store.list_runs(20)
    # Fixed notice text only; the flag's value is never rendered.
    notice = "A build is already running" if request.query_params.get("busy") == "1" else None
    return render_admin(
        request,
        "runs.html.j2",
        notice=notice,
        runs=[(r, store.section_statuses(r.id)) for r in runs],
    )


@router.post("/run", dependencies=WRITE)
def run_now(request: Request, background: BackgroundTasks):
    builder = request.app.state.builder
    if builder.is_building:
        return redirect("/admin/runs?busy=1")
    background.add_task(builder.build, "manual")
    return redirect("/admin/runs")
