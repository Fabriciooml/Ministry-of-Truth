from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest
from cryptography.fernet import Fernet

from ministry_of_truth.config import Settings
from ministry_of_truth.crypto import Crypto
from ministry_of_truth.sections.base import Context
from ministry_of_truth.store import Store

TZ = ZoneInfo("America/Sao_Paulo")


@pytest.fixture
def settings(tmp_path):
    return Settings(
        data_dir=tmp_path,
        fernet_key=Fernet.generate_key().decode(),
        session_secret="test-secret",
        sonarr_key="sk",
        radarr_key="rk",
    )


@pytest.fixture
async def ctx(settings):
    async with httpx.AsyncClient() as http:
        yield Context(
            Store(settings.db_path),
            Crypto(settings.fernet_key),
            settings,
            datetime(2026, 11, 27, 4, 30, tzinfo=TZ),
            http,
        )
