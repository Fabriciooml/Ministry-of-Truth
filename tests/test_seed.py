from ministry_of_truth.crypto import Crypto
from ministry_of_truth.security import verify_password
from ministry_of_truth.seed import (
    DEFAULT_FEEDS,
    DEFAULT_GAMES,
    GROUPS,
    HOLIDAYS_URL,
    seed_defaults,
    seed_games,
)


async def test_seed_populates_once(store, settings):
    crypto = Crypto(settings.fernet_key)
    assert await seed_defaults(store, crypto, settings) is True
    assert await seed_defaults(store, crypto, settings) is False
    feeds = await store.list_feeds()
    assert len(feeds) == len(DEFAULT_FEEDS)
    assert {f.group for f in feeds} <= {g[0] for g in GROUPS}
    assert [s.name for s in await store.list_sections()] == [
        "weather",
        "agenda",
        "games",
        "releases",
        "status",
        "news",
    ]
    cal = (await store.list_calendars())[0]
    assert cal.name == "Feriados" and crypto.decrypt(cal.url_enc) == HOLIDAYS_URL
    assert verify_password("toor", await store.get_setting("password_hash"))
    assert await store.get_setting("weather_lat") == "-19.92606067940352"
    assert (
        await store.get_setting("generate_hour"),
        await store.get_setting("generate_minute"),
    ) == ("4", "30")
    assert await store.get_json("calendar_allowed_hosts", []) == ["calendar.google.com"]


def test_no_paywalled_or_dead_feeds_seeded():
    urls = " ".join(f[1] for f in DEFAULT_FEEDS)
    for banned in ("folha", "nature.com", "lwn.net", "otempo", "itatiaia", "datahackers"):
        assert banned not in urls
    assert "adrenaline.com.br/feed" in urls


async def test_seed_games_on_fresh_database_keeps_section_order(store, settings):
    await seed_defaults(store, Crypto(settings.fernet_key), settings)
    assert await seed_games(store) is True
    assert await seed_games(store) is False
    games = await store.list_games()
    assert [(g.name, g.position) for g in games] == [
        (name, i) for i, (name, *_rest) in enumerate(DEFAULT_GAMES, start=1)
    ]
    names = [s.name for s in await store.list_sections()]
    assert names == ["weather", "agenda", "games", "releases", "status", "news"]


async def test_seed_games_upgrades_an_already_seeded_database(store):
    # Sections as the live DB has them, from before this feature; one disabled, one reordered.
    for name, position, enabled in [
        ("weather", 1, True),
        ("agenda", 2, True),
        ("releases", 3, False),
        ("status", 4, True),
        ("news", 7, True),
    ]:
        await store.set_section(name, position, enabled)
    await store.set_setting("seeded", "1")
    assert await seed_games(store) is True
    sections = {s.name: (s.position, s.enabled) for s in await store.list_sections()}
    assert sections == {
        "weather": (1, True),
        "agenda": (2, True),
        "games": (3, True),
        "releases": (4, False),
        "status": (5, True),
        "news": (8, True),
    }
    assert len(await store.list_games()) == len(DEFAULT_GAMES)


async def test_seed_games_without_agenda_appends_at_the_end(store):
    await store.set_section("weather", 1, True)
    await store.set_section("news", 5, True)
    await seed_games(store)
    assert [(s.name, s.position) for s in await store.list_sections()] == [
        ("weather", 1),
        ("news", 5),
        ("games", 6),
    ]


async def test_seed_games_recovers_from_a_partial_previous_run(store):
    # A crash mid-loop leaves some games inserted but games_seeded unset.
    name, url, description, lang = DEFAULT_GAMES[0]
    await store.add_game(name, url, description, lang, 1)
    assert await seed_games(store) is True
    games = await store.list_games()
    assert len(games) == len(DEFAULT_GAMES)
    assert len({g.url for g in games}) == len(DEFAULT_GAMES)


def test_default_games_are_valid_and_prefer_portuguese():
    assert len(DEFAULT_GAMES) == 10
    assert len({g[1] for g in DEFAULT_GAMES}) == len(DEFAULT_GAMES)
    for name, url, description, lang in DEFAULT_GAMES:
        assert url.startswith("https://") and 1 <= len(name) <= 80
        assert 1 <= len(description) <= 200 and lang in {"pt", "en"}
    langs = [g[3] for g in DEFAULT_GAMES]
    assert langs == sorted(langs, key=lambda lang: lang != "pt")  # pt first
    assert "https://www.coquetel.com.br/jogos/palavras-cruzadas" in {g[1] for g in DEFAULT_GAMES}
