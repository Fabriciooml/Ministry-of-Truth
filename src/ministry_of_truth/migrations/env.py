from __future__ import annotations

import asyncio

from alembic import context
from postgres_component import PostgresComponent, create_migration_engine

from ministry_of_truth.tables import metadata


def _migrate(connection) -> None:
    context.configure(connection=connection, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()


async def _run() -> None:
    wiring = PostgresComponent(url=context.config.attributes["database_url"]).migration_wiring()
    engine = create_migration_engine(wiring)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_migrate)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    raise RuntimeError("offline migrations are not supported")
asyncio.run(_run())
