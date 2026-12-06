from __future__ import annotations

import asyncio
import functools
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from cryptography.fernet import Fernet
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from ministry_of_truth.config import Settings
from ministry_of_truth.tables import metadata


def run_in_thread(fn, *args):
    """Run fn in a worker thread, so code that calls asyncio.run() never touches the event
    loop pytest-asyncio manages."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(fn, *args).result()


async def _truncate(url: str) -> None:
    engine = create_async_engine(url)
    names = ", ".join(table.name for table in metadata.sorted_tables)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"TRUNCATE {names} RESTART IDENTITY"))
    finally:
        await engine.dispose()


def reset_database(url: str) -> None:
    run_in_thread(asyncio.run, _truncate(url))


def make_settings(data_dir: Path, database_url: str, **over) -> Settings:
    over.setdefault("session_secret", "s")
    return Settings(
        data_dir=data_dir,
        fernet_key=Fernet.generate_key().decode(),
        database_url=database_url,
        **over,
    )


def store_of(client):
    return client.app.state.system.get_component("store")


def builder_of(client):
    return client.app.state.system.get_component("builder")


def call(client, fn, *args, **kwargs):
    """Run an async function on the application's own event loop (TestClient portal)."""
    return client.portal.call(functools.partial(fn, *args, **kwargs))
