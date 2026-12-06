from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from ministry_of_truth.config import Settings, normalize_database_url


def env(**over):
    base = {
        "FERNET_KEY": Fernet.generate_key().decode(),
        "SESSION_SECRET": "s" * 32,
        "DATABASE_URL": "postgresql://u:p@db:5432/mot",
        "DATA_DIR": "/tmp/x",
    }
    return {**base, **over}


def test_from_env_reads_required_and_defaults():
    s = Settings.from_env(env())
    assert s.data_dir == Path("/tmp/x")
    assert s.database_url == "postgresql+asyncpg://u:p@db:5432/mot"
    assert s.timezone == "America/Sao_Paulo"
    assert s.admin_seed_password == "toor"
    assert s.sonarr_url == "http://sonarr.arr.svc.cluster.local:8989"
    assert s.editions_dir == Path("/tmp/x/editions")
    assert not hasattr(s, "db_path")


def test_from_env_requires_secrets():
    with pytest.raises(KeyError):
        Settings.from_env({"SESSION_SECRET": "s"})


def test_from_env_requires_database_url():
    e = env()
    del e["DATABASE_URL"]
    with pytest.raises(KeyError):
        Settings.from_env(e)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("postgresql://u:p@h/db", "postgresql+asyncpg://u:p@h/db"),
        ("postgres://u:p@h/db", "postgresql+asyncpg://u:p@h/db"),
        ("postgresql+asyncpg://u:p@h/db", "postgresql+asyncpg://u:p@h/db"),
    ],
)
def test_normalize_database_url(raw, expected):
    assert normalize_database_url(raw) == expected


def test_normalize_rejects_other_schemes_without_echoing_the_url():
    with pytest.raises(ValueError, match="DATABASE_URL") as err:
        normalize_database_url("mysql://user:hunter2@h/db")
    assert "hunter2" not in str(err.value)
