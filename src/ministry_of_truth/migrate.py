from __future__ import annotations

import os
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config

from .config import normalize_database_url

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def alembic_config(url: str) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.attributes["database_url"] = url
    return config


def upgrade(url: str, revision: str = "head") -> None:
    """Blocking: env.py calls asyncio.run, so this must not run inside an event loop."""
    command.upgrade(alembic_config(url), revision)


def main() -> None:
    try:
        url = normalize_database_url(os.environ["DATABASE_URL"])
    except KeyError:
        sys.exit("DATABASE_URL is not set")
    except ValueError as exc:
        sys.exit(str(exc))
    upgrade(url)


if __name__ == "__main__":
    main()
