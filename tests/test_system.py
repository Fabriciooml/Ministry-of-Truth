from dataclasses import replace

import pytest
from python_components import ComponentStartError

from ministry_of_truth.crypto import Crypto
from ministry_of_truth.seed import Seeder
from ministry_of_truth.system import build_system


async def test_seeder_component_seeds_on_start(store, settings):
    seeder = Seeder(Crypto(settings.fernet_key), settings)
    seeder.store = store
    assert seeder.dependencies == {"store": "store"}
    await seeder.start()
    assert await store.get_setting("seeded") == "1"
    await seeder.start()  # idempotent: a restart must not reseed or fail
    assert len(await store.list_feeds()) > 0


async def test_system_starts_in_dependency_order_and_seeds(settings):
    system = build_system(settings, Crypto(settings.fernet_key), enable_scheduler=False)
    assert system._initialization_order() == ["database", "store", "seed", "builder"]
    async with system:
        assert await system.get_component("store").get_setting("seeded") == "1"
    assert system.get_component("database").session_factory is None


async def test_scheduler_joins_the_system_when_enabled(settings):
    system = build_system(settings, Crypto(settings.fernet_key))
    assert system._initialization_order() == [
        "database",
        "store",
        "seed",
        "builder",
        "scheduler",
    ]


async def test_unreachable_database_refuses_to_start(settings):
    bad = replace(settings, database_url="postgresql+asyncpg://nobody:x@127.0.0.1:1/none")
    system = build_system(bad, Crypto(bad.fernet_key), enable_scheduler=False)
    with pytest.raises(ComponentStartError):
        await system.astart()
