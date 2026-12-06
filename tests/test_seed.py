from ministry_of_truth.crypto import Crypto
from ministry_of_truth.security import verify_password
from ministry_of_truth.seed import DEFAULT_FEEDS, GROUPS, HOLIDAYS_URL, seed_defaults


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
