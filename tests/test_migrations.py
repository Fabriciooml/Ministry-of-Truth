import asyncio

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, make_url, text
from sqlalchemy.ext.asyncio import create_async_engine

from ministry_of_truth import migrate
from ministry_of_truth.tables import metadata


@pytest.fixture
async def empty_database_url(database_url):
    admin = create_async_engine(database_url, isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        await conn.execute(text("DROP DATABASE IF EXISTS migration_test"))
        await conn.execute(text("CREATE DATABASE migration_test"))
    await admin.dispose()
    return (
        make_url(database_url).set(database="migration_test").render_as_string(hide_password=False)
    )


async def _inspect(url):
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            diff = await conn.run_sync(
                lambda c: compare_metadata(MigrationContext.configure(c), metadata)
            )
            names = await conn.run_sync(lambda c: set(inspect(c).get_table_names()))
    finally:
        await engine.dispose()
    return diff, names


async def test_upgrade_builds_the_schema_declared_in_tables(empty_database_url):
    await asyncio.to_thread(migrate.upgrade, empty_database_url)
    diff, names = await _inspect(empty_database_url)
    assert diff == []
    assert names == {*metadata.tables, "alembic_version"}


async def test_upgrade_is_idempotent(empty_database_url):
    await asyncio.to_thread(migrate.upgrade, empty_database_url)
    await asyncio.to_thread(migrate.upgrade, empty_database_url)
    diff, _ = await _inspect(empty_database_url)
    assert diff == []
