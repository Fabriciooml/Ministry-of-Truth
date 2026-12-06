from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest
from helpers import make_settings, reset_database, run_in_thread
from postgres_component import PostgresComponent
from testcontainers.community.postgres import PostgresContainer

from ministry_of_truth import migrate
from ministry_of_truth.crypto import Crypto
from ministry_of_truth.sections.base import Context
from ministry_of_truth.store import Store

TZ = ZoneInfo("America/Sao_Paulo")


@pytest.fixture(scope="session")
def postgres_container():
    with PostgresContainer("postgres:16-alpine") as container:
        yield container


@pytest.fixture(scope="session")
def database_url(postgres_container) -> str:
    url = postgres_container.get_connection_url(driver="asyncpg")
    run_in_thread(migrate.upgrade, url)
    return url


@pytest.fixture
def fresh_database(database_url) -> str:
    reset_database(database_url)
    return database_url


@pytest.fixture
def settings(tmp_path, fresh_database):
    return make_settings(
        tmp_path, fresh_database, session_secret="test-secret", sonarr_key="sk", radarr_key="rk"
    )


@pytest.fixture
async def db(settings):
    component = PostgresComponent(url=settings.database_url)
    await component.start()
    yield component
    await component.shutdown()


@pytest.fixture
async def store(db):
    s = Store()
    s.database = db
    return s


@pytest.fixture
async def ctx(settings, store):
    async with httpx.AsyncClient() as http:
        yield Context(
            store,
            Crypto(settings.fernet_key),
            settings,
            datetime(2026, 11, 27, 4, 30, tzinfo=TZ),
            http,
        )
