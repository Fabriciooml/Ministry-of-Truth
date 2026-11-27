import logging

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from ministry_of_truth.config import Settings
from ministry_of_truth.web.app import create_app


@pytest.fixture
def settings(tmp_path):
    return Settings(
        data_dir=tmp_path, fernet_key=Fernet.generate_key().decode(), session_secret="s"
    )


@pytest.fixture
def client(settings):
    app = create_app(settings, enable_scheduler=False)
    with TestClient(app, base_url="https://testserver") as c:
        yield c


def put_edition(settings, day, body):
    d = settings.editions_dir / day
    d.mkdir(parents=True, exist_ok=True)
    (d / "index.html").write_text(body)
    link = settings.editions_dir / "latest"
    link.unlink(missing_ok=True)
    link.symlink_to(day)


def test_healthz(client):
    assert client.get("/healthz").json() == {"ok": True}


def test_no_edition_yet_is_503_page(client):
    r = client.get("/")
    assert r.status_code == 503 and "No edition yet" in r.text


def test_latest_and_dated_and_archive(client, settings):
    put_edition(settings, "2026-11-26", "<p>old</p>")
    put_edition(settings, "2026-11-27", "<p>new</p>")
    assert client.get("/").text == "<p>new</p>"
    assert client.get("/").headers["cache-control"] == "no-cache"
    assert client.get("/editions/2026-11-26").text == "<p>old</p>"
    archive = client.get("/archive").text
    assert archive.index("2026-11-27") < archive.index("2026-11-26")
    assert 'href="/editions/2026-11-27"' in archive


@pytest.mark.parametrize("bad", ["../etc", "2026-1-1", "latest", "2026-11-28"])
def test_bad_or_missing_edition_is_404(client, bad):
    assert client.get(f"/editions/{bad}").status_code == 404


@pytest.mark.parametrize(
    "bad",
    [
        "..%2f..%2fetc%2fpasswd",
        "%2e%2e%2fapp.db",
        "%2fetc%2fpasswd",
        "..%5capp.db",
        "2026-11-27%2f..%2f..",
        "2026-11-27/../../app.db",
        "2026-11-27%00",
    ],
)
def test_traversal_attempts_404(client, settings, bad):
    put_edition(settings, "2026-11-27", "<p>new</p>")
    (settings.data_dir / "secret.html").write_text("secret")
    r = client.get(f"/editions/{bad}")
    assert r.status_code == 404 and "secret" not in r.text


def test_dated_dir_symlinked_outside_is_404(client, settings, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    (outside / "index.html").write_text("leaked")
    settings.editions_dir.mkdir(parents=True, exist_ok=True)
    (settings.editions_dir / "2026-11-20").symlink_to(outside)
    assert client.get("/editions/2026-11-20").status_code == 404


def test_latest_symlink_outside_is_503(client, settings, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    (outside / "index.html").write_text("leaked")
    settings.editions_dir.mkdir(parents=True, exist_ok=True)
    (settings.editions_dir / "latest").symlink_to(outside)
    r = client.get("/")
    assert r.status_code == 503 and "leaked" not in r.text


def test_security_headers_on_public_pages(client, settings):
    put_edition(settings, "2026-11-27", "<p>new</p>")
    for path in ("/", "/archive", "/editions/2026-11-27"):
        h = client.get(path).headers
        assert h["x-content-type-options"] == "nosniff"
        assert h["referrer-policy"] == "no-referrer"
        csp = h["content-security-policy"]
        assert "default-src 'none'" in csp and "style-src 'unsafe-inline'" in csp
        assert "frame-ancestors 'none'" in csp


def test_httpx_logging_quiet(client):
    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING
    assert logging.getLogger("httpcore").getEffectiveLevel() >= logging.WARNING


def test_first_start_seeds_defaults(client):
    assert client.app.state.store.get_setting("seeded") == "1"


def test_404_carries_security_headers(client):
    for path in ("/editions/2026-11-28", "/editions/latest", "/editions/..%2fetc"):
        r = client.get(path)
        assert r.status_code == 404
        assert r.headers["x-content-type-options"] == "nosniff"
        assert "default-src 'none'" in r.headers["content-security-policy"]


def test_head_requests(client, settings):
    put_edition(settings, "2026-11-27", "<p>new</p>")
    for path in ("/", "/editions/2026-11-27", "/archive", "/healthz"):
        r = client.head(path)
        assert r.status_code == 200, path
    assert client.head("/").headers["cache-control"] == "no-cache"
    assert client.head("/archive").headers["x-content-type-options"] == "nosniff"


def test_503_page_is_proper_html_with_retry_after(client):
    r = client.get("/")
    assert r.status_code == 503
    assert r.headers["retry-after"] == "300"
    assert r.text.lower().startswith("<!doctype html>") and "<title>" in r.text
    assert client.head("/").status_code == 503


def test_archive_lists_only_days_with_an_index(client, settings):
    put_edition(settings, "2026-11-27", "<p>new</p>")
    (settings.editions_dir / "2026-11-26").mkdir()  # half-written / empty day folder
    archive = client.get("/archive").text
    assert "2026-11-27" in archive and "2026-11-26" not in archive
