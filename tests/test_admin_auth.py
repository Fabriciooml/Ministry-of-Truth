import pytest
from fastapi.testclient import TestClient
from helpers import call, make_settings, store_of

from ministry_of_truth.web.app import create_app


def make_client(tmp_path, database_url):
    settings = make_settings(tmp_path, database_url)
    return TestClient(
        create_app(settings, enable_scheduler=False),
        base_url="https://testserver",
        follow_redirects=False,
    )


@pytest.fixture
def client(tmp_path, fresh_database):
    with make_client(tmp_path, fresh_database) as c:
        yield c


def csrf_from(html):
    return html.split('name="csrf" value="')[1].split('"')[0]


def login(client, password="toor"):
    token = csrf_from(client.get("/admin/login").text)
    return client.post("/admin/login", data={"password": password, "csrf": token})


def test_admin_requires_login(client):
    r = client.get("/admin")
    assert r.status_code == 303 and r.headers["location"] == "/admin/login"


def test_login_with_seeded_password_then_dashboard(client):
    r = login(client)
    assert r.status_code == 303 and r.headers["location"] == "/admin"
    assert client.get("/admin").status_code == 200


def test_wrong_password_401_and_no_session(client):
    assert login(client, "wrong").status_code == 401
    assert client.get("/admin").status_code == 303


def test_post_without_csrf_is_403(client):
    assert client.post("/admin/login", data={"password": "toor"}).status_code == 403


def test_login_rate_limited_after_five_failures(client):
    for _ in range(5):
        assert login(client, "bad").status_code == 401
    assert login(client, "toor").status_code == 429


def test_logout_clears_session_and_old_cookie_is_dead(client):
    login(client)
    old_cookie = client.cookies.get("session")
    token = csrf_from(client.get("/admin").text)
    assert client.post("/admin/logout", data={"csrf": token}).status_code == 303
    assert client.get("/admin").status_code == 303
    # replay the pre-logout cookie: signed cookies cannot be revoked client-side
    client.cookies.clear()
    client.cookies.set("session", old_cookie)
    r = client.get("/admin")
    assert r.status_code == 303 and r.headers["location"] == "/admin/login"


def test_session_cookie_flags(client):
    r = client.get("/admin/login")
    cookie = r.headers["set-cookie"].lower()
    assert "secure" in cookie and "httponly" in cookie and "samesite=lax" in cookie


def test_admin_headers_on_pages_and_redirects(client):
    r = client.get("/admin/login")
    assert r.headers["cache-control"] == "no-store"
    csp = r.headers["content-security-policy"]
    assert csp == (
        "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
        "base-uri 'none'; frame-ancestors 'none'"
    )
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "no-referrer"
    redirect = login(client)
    assert redirect.headers["cache-control"] == "no-store"
    assert redirect.headers["content-security-policy"] == csp
    assert client.get("/admin").headers["cache-control"] == "no-store"
    bad = client.post("/admin/logout", data={})
    assert bad.status_code == 403 and bad.headers["cache-control"] == "no-store"


def test_login_redirect_when_unauthenticated_has_admin_headers(client):
    r = client.get("/admin")
    assert r.headers["cache-control"] == "no-store"


def test_login_page_redirects_when_already_logged_in(client):
    login(client)
    r = client.get("/admin/login")
    assert r.status_code == 303 and r.headers["location"] == "/admin"


def test_missing_or_garbled_hash_same_401_as_wrong_password(tmp_path, fresh_database):
    with make_client(tmp_path, fresh_database) as c:
        wrong = login(c, "wrong")
        call(c, store_of(c).set_setting, "password_hash", "garbage")
        garbled = login(c, "toor")
        call(c, store_of(c).set_setting, "password_hash", "")
        missing = login(c, "toor")
    assert wrong.status_code == garbled.status_code == missing.status_code == 401
    assert wrong.text == garbled.text == missing.text


def test_login_page_does_not_reveal_hash_state(tmp_path, fresh_database):
    with make_client(tmp_path, fresh_database) as c:
        before = c.get("/admin/login").text
        call(c, store_of(c).set_setting, "password_hash", "")
        after = c.get("/admin/login").text
    assert csrf_from(before) and csrf_from(after)
    assert before.replace(csrf_from(before), "X") == after.replace(csrf_from(after), "X")


@pytest.mark.parametrize("token", [None, "", "wrong"])
def test_verify_csrf_rejects_missing_and_wrong(client, token):
    login(client)
    data = {} if token is None else {"csrf": token}
    assert client.post("/admin/logout", data=data).status_code == 403
    assert client.get("/admin").status_code == 200


def test_verify_csrf_rejects_token_from_another_session(tmp_path, fresh_database):
    with make_client(tmp_path, fresh_database) as a, make_client(tmp_path, fresh_database) as b:
        login(a)
        login(b)
        other = csrf_from(b.get("/admin").text)
        assert a.post("/admin/logout", data={"csrf": other}).status_code == 403
        assert a.get("/admin").status_code == 200


def test_login_ignores_user_supplied_redirect(client):
    token = csrf_from(client.get("/admin/login").text)
    r = client.post(
        "/admin/login?next=https://evil.example",
        data={"password": "toor", "csrf": token, "next": "https://evil.example"},
    )
    assert r.status_code == 303 and r.headers["location"] == "/admin"


def test_anonymous_logout_does_not_kill_admin_session(tmp_path, fresh_database):
    with make_client(tmp_path, fresh_database) as admin_c:
        login(admin_c)
        anon = TestClient(admin_c.app, base_url="https://testserver", follow_redirects=False)
        token = csrf_from(anon.get("/admin/login").text)
        r = anon.post("/admin/logout", data={"csrf": token})
        assert r.status_code == 303 and r.headers["location"] == "/admin/login"
        assert admin_c.get("/admin").status_code == 200


def test_concurrent_wrong_passwords_are_capped(tmp_path, fresh_database):
    from concurrent.futures import ThreadPoolExecutor

    with make_client(tmp_path, fresh_database) as c:
        # One client (one portal, one event loop): the Postgres engine is bound to the app's loop.
        token = csrf_from(c.get("/admin/login").text)

        def attempt(i):
            return c.post("/admin/login", data={"password": "bad", "csrf": token}).status_code

        with ThreadPoolExecutor(16) as pool:
            codes = list(pool.map(attempt, range(16)))
    assert codes.count(401) <= 5 and codes.count(401) + codes.count(429) == 16


def test_login_handler_uses_try_acquire(client):
    calls = []
    limiter = client.app.state.limiter
    orig = limiter.try_acquire
    limiter.try_acquire = lambda k: calls.append(k) or orig(k)
    login(client, "bad")
    assert calls


def test_oversized_body_rejected_413(client):
    token = csrf_from(client.get("/admin/login").text)
    r = client.post("/admin/login", data={"password": "x" * 70000, "csrf": token})
    assert r.status_code == 413


def test_missing_content_length_rejected_411(client):
    token = csrf_from(client.get("/admin/login").text)

    def gen():
        yield f"csrf={token}&password=x".encode()

    r = client.post(
        "/admin/login",
        content=gen(),
        headers={"content-type": "application/x-www-form-urlencoded"},
    )
    assert r.status_code == 411


def test_partly_garbled_hash_same_401(tmp_path, fresh_database):
    with make_client(tmp_path, fresh_database) as c:
        wrong = login(c, "wrong")
        call(c, store_of(c).set_setting, "password_hash", "scrypt$zz")
        garbled = login(c, "toor")
    assert garbled.status_code == 401 and garbled.text == wrong.text


def test_stale_cookie_shows_no_admin_nav(client):
    from ministry_of_truth.web.admin import bump_session_epoch

    login(client)
    assert "Log out" in client.get("/admin").text
    call(client, bump_session_epoch, store_of(client))
    r = client.get("/admin/login")
    assert r.status_code == 200 and "Log out" not in r.text and "<nav>" not in r.text
