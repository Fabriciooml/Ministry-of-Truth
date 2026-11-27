from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from ministry_of_truth.config import Settings


def test_from_env_reads_required_and_defaults():
    s = Settings.from_env(
        {
            "FERNET_KEY": Fernet.generate_key().decode(),
            "SESSION_SECRET": "s" * 32,
            "DATA_DIR": "/tmp/x",
        }
    )
    assert s.data_dir == Path("/tmp/x")
    assert s.timezone == "America/Sao_Paulo"
    assert s.admin_seed_password == "toor"
    assert s.sonarr_url == "http://sonarr.arr.svc.cluster.local:8989"
    assert s.editions_dir == Path("/tmp/x/editions")
    assert s.db_path == Path("/tmp/x/app.db")


def test_from_env_requires_secrets():
    with pytest.raises(KeyError):
        Settings.from_env({"SESSION_SECRET": "s"})
