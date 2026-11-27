from cryptography.fernet import Fernet

from ministry_of_truth.config import Settings
from ministry_of_truth.crypto import Crypto
from ministry_of_truth.security import verify_password
from ministry_of_truth.seed import DEFAULT_FEEDS, GROUPS, HOLIDAYS_URL, seed_defaults
from ministry_of_truth.store import Store


def make(tmp_path):
    key = Fernet.generate_key().decode()
    settings = Settings(data_dir=tmp_path, fernet_key=key, session_secret="s")
    return Store(settings.db_path), Crypto(key), settings


def test_seed_populates_once(tmp_path):
    store, crypto, settings = make(tmp_path)
    assert seed_defaults(store, crypto, settings) is True
    assert seed_defaults(store, crypto, settings) is False
    assert len(store.list_feeds()) == len(DEFAULT_FEEDS)
    assert {f.group for f in store.list_feeds()} <= {g[0] for g in GROUPS}
    assert [s.name for s in store.list_sections()] == [
        "weather",
        "agenda",
        "releases",
        "status",
        "news",
    ]
    cal = store.list_calendars()[0]
    assert cal.name == "Feriados" and crypto.decrypt(cal.url_enc) == HOLIDAYS_URL
    assert verify_password("toor", store.get_setting("password_hash"))
    assert store.get_setting("weather_lat") == "-19.92606067940352"
    assert (store.get_setting("generate_hour"), store.get_setting("generate_minute")) == (
        "4",
        "30",
    )
    assert store.get_json("calendar_allowed_hosts", []) == ["calendar.google.com"]


def test_no_paywalled_or_dead_feeds_seeded(tmp_path):
    urls = " ".join(f[1] for f in DEFAULT_FEEDS)
    for banned in ("folha", "nature.com", "lwn.net", "otempo", "itatiaia", "datahackers"):
        assert banned not in urls
    assert "adrenaline.com.br/feed" in urls
