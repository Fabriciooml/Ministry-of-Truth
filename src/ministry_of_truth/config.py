from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from cryptography.fernet import Fernet

MIN_SESSION_SECRET = 32

SONARR_URL = "http://sonarr.arr.svc.cluster.local:8989"
RADARR_URL = "http://radarr.arr.svc.cluster.local:7878"
PROMETHEUS_URL = "http://kube-prometheus-stack-prometheus.monitoring.svc.cluster.local:9090"


def normalize_database_url(url: str) -> str:
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+asyncpg://" + url.removeprefix(prefix)
    if url.startswith("postgresql+asyncpg://"):
        return url
    # Fixed text: the URL carries a password and must never be echoed.
    raise ValueError("DATABASE_URL must start with postgresql:// or postgresql+asyncpg://")


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    fernet_key: str
    session_secret: str
    database_url: str
    timezone: str = "America/Sao_Paulo"
    admin_seed_password: str = "toor"
    sonarr_url: str = SONARR_URL
    sonarr_key: str = ""
    radarr_url: str = RADARR_URL
    radarr_key: str = ""
    prometheus_url: str = PROMETHEUS_URL

    @property
    def editions_dir(self) -> Path:
        return self.data_dir / "editions"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        e = os.environ if env is None else env
        fernet_key, session_secret = e["FERNET_KEY"], e["SESSION_SECRET"]
        if len(session_secret) < MIN_SESSION_SECRET:
            raise ValueError(f"SESSION_SECRET must be at least {MIN_SESSION_SECRET} characters")
        try:
            Fernet(fernet_key)
        except (ValueError, TypeError):
            raise ValueError(
                "FERNET_KEY is not a valid Fernet key (32 url-safe base64 bytes)"
            ) from None
        return cls(
            data_dir=Path(e.get("DATA_DIR", "/data")),
            fernet_key=fernet_key,
            session_secret=session_secret,
            database_url=normalize_database_url(e["DATABASE_URL"]),
            timezone=e.get("TZ", "America/Sao_Paulo"),
            admin_seed_password=e.get("ADMIN_SEED_PASSWORD", "toor"),
            sonarr_url=e.get("SONARR_URL", SONARR_URL),
            sonarr_key=e.get("SONARR_KEY", ""),
            radarr_url=e.get("RADARR_URL", RADARR_URL),
            radarr_key=e.get("RADARR_KEY", ""),
            prometheus_url=e.get("PROMETHEUS_URL", PROMETHEUS_URL),
        )
