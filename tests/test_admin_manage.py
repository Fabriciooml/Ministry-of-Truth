import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from helpers import builder_of, call, make_settings, store_of

from ministry_of_truth.security import UnsafeUrl, verify_password
from ministry_of_truth.web import admin as admin_module
from ministry_of_truth.web.app import create_app


@pytest.fixture
def client(tmp_path, fresh_database, monkeypatch):
    monkeypatch.setattr(admin_module, "_check_url", lambda url, **kw: url)
    settings = make_settings(tmp_path, fresh_database)
    with TestClient(
        create_app(settings, enable_scheduler=False),
        base_url="https://testserver",
        follow_redirects=False,
    ) as c:
        page = c.get("/admin/login").text
        token = page.split('name="csrf" value="')[1].split('"')[0]
        c.post("/admin/login", data={"password": "toor", "csrf": token})
        builder_of(c).registry = {}
        yield c


def post(client, path, **data):
    page = client.get("/admin").text
    token = page.split('name="csrf" value="')[1].split('"')[0]
    return client.post(path, data={"csrf": token, **data})


def feed_form(**over):
    base = dict(
        name="x",
        url="https://m.example/rss",
        group="tech",
        lang="en",
        max_items="2",
        max_age_days="",
    )
    return {**base, **over}


def test_add_toggle_delete_feed(client):
    store = store_of(client)
    before = len(call(client, store.list_feeds))
    r = post(client, "/admin/feeds", **feed_form(name="Mine"))
    assert r.status_code == 303
    feed = call(client, store.list_feeds)[-1]
    assert (feed.name, feed.max_items, feed.max_age_days) == ("Mine", 2, None)
    assert "Mine" in client.get("/admin/feeds").text
    post(client, f"/admin/feeds/{feed.id}/toggle")
    assert not call(client, store.list_feeds)[-1].enabled
    post(client, f"/admin/feeds/{feed.id}/delete")
    assert len(call(client, store.list_feeds)) == before


def test_bad_feed_inputs_are_400(client, monkeypatch):
    assert post(client, "/admin/feeds", **feed_form(group="nope")).status_code == 400
    assert post(client, "/admin/feeds", **feed_form(max_items="99")).status_code == 400
    assert post(client, "/admin/feeds", **feed_form(name="  ")).status_code == 400
    assert post(client, "/admin/feeds", **feed_form(name="n" * 81)).status_code == 400
    assert post(client, "/admin/feeds", **feed_form(lang="p")).status_code == 400
    assert post(client, "/admin/feeds", **feed_form(lang="en1")).status_code == 400
    long_url = "https://m.example/" + "a" * 2048
    assert post(client, "/admin/feeds", **feed_form(url=long_url)).status_code == 400

    def refuse(url, **kw):
        raise UnsafeUrl("private")

    monkeypatch.setattr(admin_module, "_check_url", refuse)
    assert post(client, "/admin/feeds", **feed_form(url="http://10.0.0.1/rss")).status_code == 400


def test_feed_url_only_linked_when_http(client):
    store = store_of(client)
    call(client, store.add_feed, "Evil", "javascript:alert(1)", "tech")
    call(client, store.add_feed, "Good", "https://good.example/rss", "tech")
    page = client.get("/admin/feeds").text
    assert 'href="https://good.example/rss"' in page
    assert 'href="javascript:' not in page and "javascript:alert(1)" in page


def test_missing_ids_redirect_quietly(client):
    for path in (
        "feeds/9999/toggle",
        "feeds/9999/delete",
        "calendars/9999/toggle",
        "calendars/9999/delete",
    ):
        assert post(client, f"/admin/{path}").status_code == 303


def test_calendar_url_is_encrypted_and_never_shown(client):
    secret = "https://calendar.google.com/calendar/ical/me/private-abc123/basic.ics"
    r = post(client, "/admin/calendars", name="Personal", color="#112233", url=secret)
    assert r.status_code == 303
    cal = [c for c in call(client, store_of(client).list_calendars) if c.name == "Personal"][0]
    assert secret not in cal.url_enc
    assert client.app.state.crypto.decrypt(cal.url_enc) == secret
    page = client.get("/admin/calendars").text
    assert "Personal" in page and "private-abc123" not in page
    bad = post(client, "/admin/calendars", name="Bad", color="red", url=secret)
    assert bad.status_code == 400 and "private-abc123" not in bad.text
    assert 'name="url" type="password"' in page
    assert post(client, "/admin/calendars", name="", color="#112233", url=secret).status_code == 400
    assert (
        post(client, "/admin/calendars", name="n" * 81, color="#112233", url=secret).status_code
        == 400
    )


def test_sections_reorder_and_disable(client):
    r = post(
        client,
        "/admin/sections",
        position_news="1",
        enabled_news="on",
        position_weather="2",
        position_agenda="3",
        enabled_agenda="on",
        position_releases="4",
        enabled_releases="on",
        position_status="5",
        enabled_status="on",
    )
    assert r.status_code == 303
    secs = {s.name: s for s in call(client, store_of(client).list_sections)}
    assert secs["news"].position == 1 and secs["weather"].enabled is False


def test_sections_reject_bad_positions_and_unknown_names(client):
    store = store_of(client)
    names = {s.name for s in call(client, store.list_sections)}
    assert post(client, "/admin/sections", position_news="0").status_code == 400
    assert post(client, "/admin/sections", position_news="100").status_code == 400
    post(client, "/admin/sections", position_bogus="3", enabled_bogus="on")
    assert {s.name for s in call(client, store.list_sections)} == names


def settings_form(**over):
    base = dict(
        weather_lat="0",
        weather_lon="0",
        weather_label="x",
        generate_hour="5",
        generate_minute="0",
        blocked_domains="",
    )
    return {**base, **over}


def test_settings_update_and_password_change(client):
    r = post(
        client,
        "/admin/settings",
        **settings_form(
            weather_lat="-1.5",
            weather_lon="2.5",
            weather_label="Here",
            blocked_domains="Paywall.example\n\nother.example ",
            new_password="hunter2hunter2",
        ),
    )
    assert r.status_code == 303
    store = store_of(client)
    assert call(client, store.get_setting, "weather_label") == "Here"
    assert (
        call(client, store.get_setting, "generate_hour"),
        call(client, store.get_setting, "generate_minute"),
    ) == ("5", "0")
    assert call(client, store.get_json, "blocked_domains", []) == [
        "paywall.example",
        "other.example",
    ]
    assert verify_password("hunter2hunter2", call(client, store.get_setting, "password_hash"))
    assert post(client, "/admin/settings", **settings_form(weather_lat="999")).status_code == 400
    assert post(client, "/admin/settings", **settings_form(new_password="short")).status_code == 400
    assert (
        post(client, "/admin/settings", **settings_form(weather_label="l" * 81)).status_code == 400
    )


def test_blocked_domains_normalised_and_capped(client):
    store = store_of(client)
    post(
        client,
        "/admin/settings",
        **settings_form(blocked_domains="https://www.Foo.example/path\n.bar.example"),
    )
    assert call(client, store.get_json, "blocked_domains", []) == ["foo.example", "bar.example"]
    many = "\n".join(f"d{i}.example" for i in range(201))
    assert post(client, "/admin/settings", **settings_form(blocked_domains=many)).status_code == 400
    assert (
        post(client, "/admin/settings", **settings_form(blocked_domains="a" * 254)).status_code
        == 400
    )


def test_password_change_keeps_this_session_and_kills_others(client):
    old_cookies = dict(client.cookies)
    r = post(client, "/admin/settings", **settings_form(new_password="hunter2hunter2"))
    assert r.status_code == 303
    assert client.get("/admin/settings").status_code == 200
    assert post(client, "/admin/settings", **settings_form()).status_code == 303
    client.cookies.clear()
    for k, v in old_cookies.items():
        client.cookies.set(k, v)
    r = client.get("/admin/settings")
    assert r.status_code in (302, 303) and r.headers["location"] == "/admin/login"


def test_settings_ignores_extra_fields_and_never_exposes_hash(client):
    store = store_of(client)
    epoch = call(client, store.get_setting, "session_epoch")
    pw = call(client, store.get_setting, "password_hash")
    r = post(
        client,
        "/admin/settings",
        **settings_form(password_hash="evil", session_epoch="evil", seeded="0"),
    )
    assert r.status_code == 303
    assert call(client, store.get_setting, "session_epoch") == epoch
    assert call(client, store.get_setting, "password_hash") == pw
    assert call(client, store.get_setting, "seeded") != "0"
    page = client.get("/admin/settings").text
    assert pw not in page and epoch not in page


def test_regenerate_now_runs_a_build(client):
    r = post(client, "/admin/run")
    assert r.status_code == 303 and r.headers["location"] == "/admin/runs"
    assert call(client, store_of(client).list_runs)[0].trigger == "manual"
    assert "manual" in client.get("/admin/runs").text


NEW_POSTS = [
    "/admin/feeds",
    "/admin/feeds/1/toggle",
    "/admin/feeds/1/delete",
    "/admin/calendars",
    "/admin/calendars/1/toggle",
    "/admin/calendars/1/delete",
    "/admin/sections",
    "/admin/settings",
    "/admin/run",
]


@pytest.mark.parametrize("path", NEW_POSTS)
def test_anonymous_post_redirects_to_login(client, path):
    client.cookies.clear()
    r = client.post(path, data={"x": "y"})
    assert r.status_code in (302, 303) and r.headers["location"] == "/admin/login"


@pytest.mark.parametrize("path", ["feeds", "calendars", "sections", "settings", "runs"])
def test_anonymous_get_redirects_to_login(client, path):
    client.cookies.clear()
    r = client.get(f"/admin/{path}")
    assert r.status_code in (302, 303) and r.headers["location"] == "/admin/login"


def test_admin_templates_have_no_inline_handlers_or_scripts():
    root = Path(admin_module.__file__).parents[1] / "templates" / "admin"
    files = list(root.glob("*.j2"))
    assert files
    for f in files:
        text = f.read_text()
        assert not re.search(r"\son[a-z]+=", text, re.I), f
        assert "<script" not in text.lower(), f


BODY_ROUTES = ["/admin/feeds", "/admin/calendars", "/admin/settings", "/admin/login"]


@pytest.mark.parametrize("path", BODY_ROUTES)
def test_anonymous_big_body_never_parsed(client, monkeypatch, path):
    from starlette.requests import Request

    calls = []
    orig = Request.form

    def spy(self, *a, **kw):
        calls.append(path)
        return orig(self, *a, **kw)

    monkeypatch.setattr(Request, "form", spy)
    client.cookies.clear()
    r = client.post(
        path,
        content=b"a=" + b"x" * 500_000,
        headers={"content-type": "application/x-www-form-urlencoded"},
    )
    if path == "/admin/login":
        assert r.status_code == 413
    else:
        assert r.status_code in (302, 303) and r.headers["location"] == "/admin/login"
    assert calls == []


@pytest.mark.parametrize("path", BODY_ROUTES[:3])
def test_authenticated_oversized_body_is_413(client, path):
    page = client.get("/admin").text
    token = page.split('name="csrf" value="')[1].split('"')[0]
    r = client.post(path, data={"csrf": token, "pad": "x" * 70_000})
    assert r.status_code == 413


def test_password_change_keeps_csrf_token(client):
    before = client.get("/admin").text.split('name="csrf" value="')[1].split('"')[0]
    post(client, "/admin/settings", **settings_form(new_password="hunter2hunter2"))
    after = client.get("/admin").text.split('name="csrf" value="')[1].split('"')[0]
    assert before == after


def test_color_with_trailing_newline_rejected(client):
    r = post(
        client,
        "/admin/calendars",
        name="N",
        color="#aabbcc\n",
        url="https://calendar.google.com/x.ics",
    )
    assert r.status_code == 400


def test_max_blocked_domains_submission_fits(client):
    lines = "\n".join(f"{i:03d}-" + "a" * 50 + ".example" for i in range(200))
    r = post(client, "/admin/settings", **settings_form(blocked_domains=lines))
    assert r.status_code == 303
    assert len(call(client, store_of(client).get_json, "blocked_domains", [])) == 200


def test_feed_link_has_noopener(client):
    call(client, store_of(client).add_feed, "Good", "https://good.example/rss", "tech")
    assert 'rel="noopener noreferrer"' in client.get("/admin/feeds").text


def _on_loop_thread() -> bool:
    import asyncio

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def test_blocking_work_runs_off_the_event_loop(client, monkeypatch):
    seen = {}
    real_hash, real_verify = admin_module.hash_password, admin_module.verify_password

    def check(url, **kw):
        seen["url"] = _on_loop_thread()
        return url

    def hashing(pw):
        seen["hash"] = _on_loop_thread()
        return real_hash(pw)

    def verifying(pw, stored):
        seen["verify"] = _on_loop_thread()
        return real_verify(pw, stored)

    monkeypatch.setattr(admin_module, "_check_url", check)
    monkeypatch.setattr(admin_module, "hash_password", hashing)
    monkeypatch.setattr(admin_module, "verify_password", verifying)
    post(client, "/admin/feeds", **feed_form(url="https://z.example/rss"))
    seen_feed = seen.pop("url")
    post(
        client,
        "/admin/calendars",
        name="C",
        color="#112233",
        url="https://calendar.google.com/x.ics",
    )
    post(client, "/admin/settings", **settings_form(new_password="hunter2hunter2"))
    client.cookies.clear()
    token = client.get("/admin/login").text.split('name="csrf" value="')[1].split('"')[0]
    client.post("/admin/login", data={"password": "hunter2hunter2", "csrf": token})
    assert (seen_feed, seen["url"], seen["hash"], seen["verify"]) == (False,) * 4


def test_regenerate_while_building_shows_notice_and_starts_nothing(client, monkeypatch):
    from ministry_of_truth.edition import EditionBuilder

    monkeypatch.setattr(EditionBuilder, "is_building", property(lambda self: True))
    before = len(call(client, store_of(client).list_runs))
    r = post(client, "/admin/run")
    assert r.status_code == 303 and r.headers["location"] == "/admin/runs?busy=1"
    assert len(call(client, store_of(client).list_runs)) == before
    assert "A build is already running" in client.get("/admin/runs?busy=1").text
    assert "A build is already running" not in client.get("/admin/runs").text
    assert "A build is already running" not in client.get("/admin/runs?busy=<b>x</b>").text


def test_builder_is_building_reflects_the_lock(client):
    builder = builder_of(client)
    assert builder.is_building is False


def test_settings_legend_shows_configured_timezone(tmp_path, fresh_database):
    settings = make_settings(tmp_path, fresh_database, timezone="Europe/Lisbon")
    with TestClient(
        create_app(settings, enable_scheduler=False), base_url="https://testserver"
    ) as c:
        token = c.get("/admin/login").text.split('name="csrf" value="')[1].split('"')[0]
        c.post("/admin/login", data={"password": "toor", "csrf": token})
        page = c.get("/admin/settings").text
    assert "Europe/Lisbon" in page and "America/Sao_Paulo" not in page


def game_form(**over):
    base = dict(
        name="Mine",
        url="https://g.example/",
        description="Play or be vaporised.",
        lang="en",
        position="50",
    )
    return {**base, **over}


def test_games_page_lists_seeded_games(client):
    page = client.get("/admin/games")
    assert page.status_code == 200
    assert "Termo" in page.text and "Globle" in page.text
    assert 'href="/admin/games"' in page.text  # nav link


def test_add_toggle_reposition_delete_game(client):
    store = store_of(client)
    before = len(call(client, store.list_games))
    assert post(client, "/admin/games", **game_form()).status_code == 303
    game = call(client, store.list_games)[-1]
    assert (game.name, game.description, game.lang, game.position) == (
        "Mine",
        "Play or be vaporised.",
        "en",
        50,
    )
    post(client, f"/admin/games/{game.id}/toggle")
    assert not call(client, store.list_games)[-1].enabled
    post(client, f"/admin/games/{game.id}/position", position="1")
    games = call(client, store.list_games)
    moved = next(g for g in games if g.id == game.id)
    assert moved.position == 1
    assert [g.name for g in games].index("Mine") < [g.name for g in games].index("Dueto")
    post(client, f"/admin/games/{game.id}/delete")
    assert len(call(client, store.list_games)) == before


def test_bad_game_inputs_are_400(client, monkeypatch):
    for bad in (
        game_form(name="  "),
        game_form(name="n" * 81),
        game_form(description=" "),
        game_form(description="d" * 201),
        game_form(lang="p"),
        game_form(position="0"),
        game_form(position="100"),
        game_form(url="https://g.example/" + "a" * 2048),
        game_form(url="https://term.ooo/"),  # duplicate of a seeded game
    ):
        assert post(client, "/admin/games", **bad).status_code == 400, bad
    game = call(client, store_of(client).list_games)[0]
    assert post(client, f"/admin/games/{game.id}/position", position="x").status_code == 400

    def refuse(url, **kw):
        raise UnsafeUrl("private")

    monkeypatch.setattr(admin_module, "_check_url", refuse)
    assert post(client, "/admin/games", **game_form(url="http://10.0.0.1/")).status_code == 400


def test_games_routes_require_login(tmp_path, fresh_database):
    settings = make_settings(tmp_path, fresh_database)
    with TestClient(
        create_app(settings, enable_scheduler=False),
        base_url="https://testserver",
        follow_redirects=False,
    ) as anon:
        for response in (anon.get("/admin/games"), anon.post("/admin/games", data=game_form())):
            assert response.status_code == 303
            assert response.headers["location"] == "/admin/login"
