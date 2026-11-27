from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from ..config import Settings
from ..crypto import Crypto
from ..edition import DAY_RE, EditionBuilder
from ..render import env, render_edition
from ..scheduler import SchedulerService
from ..sections import REGISTRY
from ..security import RateLimiter
from ..seed import seed_defaults
from ..store import Store
from . import admin

NO_CACHE = {"Cache-Control": "no-cache"}

# Headers for the public (read-only) pages. The edition uses an inline <style> and inline SVG;
# links to other sites are plain <a>, which CSP does not restrict. Admin pages get their own.
PUBLIC_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; "
        "form-action 'none'; frame-ancestors 'none'"
    ),
}
NO_EDITION_HTML = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8">'
    "<title>No edition yet · Ministry of Truth</title></head><body>"
    "<h1>No edition yet</h1><p>The first one is generated at 04:30, "
    "or use the admin page.</p></body></html>"
)
PUBLIC_HEADERS = {**NO_CACHE, **PUBLIC_SECURITY_HEADERS}


def contained_page(root: Path, *parts: str) -> Path | None:
    """Resolve root/<parts> and return it only if it is a file inside root (symlinks included)."""
    base = root.resolve()
    page = base.joinpath(*parts).resolve()
    if page.is_relative_to(base) and page.is_file():
        return page
    return None


def create_app(settings: Settings | None = None, *, enable_scheduler: bool = True) -> FastAPI:
    settings = settings or Settings.from_env()
    if not logging.getLogger().handlers:
        logging.basicConfig(
            level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
        )
    # The calendar URL is a secret; httpx logs request URLs at INFO (keep after basicConfig).
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    store = Store(settings.db_path)
    crypto = Crypto(settings.fernet_key)
    builder = EditionBuilder(store, crypto, settings, REGISTRY, render_edition)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        seed_defaults(store, crypto, settings)
        scheduler = SchedulerService(store, builder, settings) if enable_scheduler else None
        app.state.scheduler = scheduler
        if scheduler is not None:
            scheduler.start()
            # Background task: must not delay startup. Keep a reference so it is not GC'd.
            app.state.catch_up_task = asyncio.create_task(scheduler.catch_up())
        try:
            yield
        finally:
            task = app.state.catch_up_task
            if task is not None and not task.done():
                task.cancel()
            if scheduler is not None:
                scheduler.shutdown()

    app = FastAPI(
        title="Ministry of Truth",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings, app.state.store, app.state.crypto = settings, store, crypto
    app.state.builder, app.state.limiter = builder, RateLimiter()
    app.state.scheduler = None
    app.state.catch_up_task = None

    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret,
        https_only=True,
        same_site="lax",
        max_age=14 * 24 * 3600,
    )
    app.include_router(admin.router)

    @app.exception_handler(admin.LoginRequired)
    def login_required(request: Request, exc: admin.LoginRequired):
        return RedirectResponse("/admin/login", status_code=303, headers=admin.ADMIN_HEADERS)

    @app.exception_handler(StarletteHTTPException)
    async def public_errors(request: Request, exc: StarletteHTTPException):
        # Router-level 404s (e.g. "..%2f" never matches {day}) bypass the route; cover them here.
        if request.url.path.startswith("/editions/"):
            exc.headers = {**PUBLIC_SECURITY_HEADERS, **(exc.headers or {})}
        return await http_exception_handler(request, exc)

    @app.api_route("/healthz", methods=["GET", "HEAD"])
    def healthz() -> dict:
        return {"ok": True}

    @app.api_route("/", methods=["GET", "HEAD"])
    def latest():
        page = contained_page(settings.editions_dir, "latest", "index.html")
        if page is None:
            return HTMLResponse(
                NO_EDITION_HTML,
                status_code=503,
                headers={**PUBLIC_HEADERS, "Retry-After": "300"},
            )
        return FileResponse(page, media_type="text/html", headers=PUBLIC_HEADERS)

    @app.api_route("/editions/{day}", methods=["GET", "HEAD"])
    def edition(day: str):
        page = (
            contained_page(settings.editions_dir, day, "index.html")
            if DAY_RE.fullmatch(day)
            else None
        )
        if page is None:
            raise HTTPException(404, headers=PUBLIC_SECURITY_HEADERS)
        return FileResponse(page, media_type="text/html", headers=PUBLIC_HEADERS)

    @app.api_route("/archive", methods=["GET", "HEAD"])
    def archive() -> HTMLResponse:
        root = settings.editions_dir
        days = (
            sorted(
                (
                    d.name
                    for d in root.iterdir()
                    if d.is_dir()
                    and not d.is_symlink()
                    and DAY_RE.fullmatch(d.name)
                    and (d / "index.html").is_file()
                ),
                reverse=True,
            )
            if root.exists()
            else []
        )
        html = env.get_template("archive.html.j2").render(days=days)
        return HTMLResponse(html, headers=PUBLIC_HEADERS)

    return app
