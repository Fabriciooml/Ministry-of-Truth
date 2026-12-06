from __future__ import annotations

from postgres_component import PostgresComponent
from python_components import Component, System

from .config import Settings
from .crypto import Crypto
from .edition import EditionBuilder
from .render import render_edition
from .scheduler import SchedulerService
from .sections import REGISTRY
from .seed import Seeder
from .store import Store


def build_system(settings: Settings, crypto: Crypto, *, enable_scheduler: bool = True) -> System:
    """Components in dependency order: database -> store -> seed -> builder -> scheduler."""
    components: dict[str, Component] = {
        # pool_pre_ping: the service idles for hours between builds.
        "database": PostgresComponent(url=settings.database_url, pool_pre_ping=True),
        "store": Store(),
        "seed": Seeder(crypto, settings),
        "builder": EditionBuilder(crypto, settings, REGISTRY, render_edition),
    }
    if enable_scheduler:
        components["scheduler"] = SchedulerService(settings)
    return System(components)
