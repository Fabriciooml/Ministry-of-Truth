from ministry_of_truth.crypto import Crypto
from ministry_of_truth.seed import Seeder


async def test_seeder_component_seeds_on_start(store, settings):
    seeder = Seeder(Crypto(settings.fernet_key), settings)
    seeder.store = store
    assert seeder.dependencies == {"store": "store"}
    await seeder.start()
    assert await store.get_setting("seeded") == "1"
    await seeder.start()  # idempotent: a restart must not reseed or fail
    assert len(await store.list_feeds()) > 0
