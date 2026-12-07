from __future__ import annotations

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    Identity,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
    text,
)

metadata = MetaData()

settings = Table(
    "settings",
    metadata,
    Column("key", Text, primary_key=True),
    Column("value", Text, nullable=False),
)

feeds = Table(
    "feeds",
    metadata,
    Column("id", Integer, Identity(), primary_key=True),
    Column("name", Text, nullable=False),
    Column("url", Text, nullable=False),
    Column("grp", Text, nullable=False),
    Column("lang", Text, nullable=False, server_default="pt"),
    Column("max_items", Integer, nullable=False, server_default="3"),
    Column("max_age_days", Integer),
    Column("enabled", Boolean, nullable=False, server_default=text("true")),
    UniqueConstraint("url", name="feeds_url_key"),
)

calendars = Table(
    "calendars",
    metadata,
    Column("id", Integer, Identity(), primary_key=True),
    Column("name", Text, nullable=False),
    Column("color", Text, nullable=False, server_default="#444444"),
    Column("url_enc", Text, nullable=False),
    Column("enabled", Boolean, nullable=False, server_default=text("true")),
    UniqueConstraint("name", name="calendars_name_key"),
)

sections = Table(
    "sections",
    metadata,
    Column("name", Text, primary_key=True),
    Column("position", Integer, nullable=False),
    Column("enabled", Boolean, nullable=False, server_default=text("true")),
)

runs = Table(
    "runs",
    metadata,
    Column("id", Integer, Identity(), primary_key=True),
    Column("edition_date", Text, nullable=False),
    Column("started_at", Text, nullable=False),
    Column("finished_at", Text),
    Column("trigger", Text, nullable=False),
)

section_status = Table(
    "section_status",
    metadata,
    Column("id", Integer, Identity(), primary_key=True),
    Column("run_id", Integer, nullable=False),
    Column("section", Text, nullable=False),
    Column("ok", Boolean, nullable=False),
    Column("error", Text),
    Column("duration_ms", Integer, nullable=False),
    Index("ix_section_status_run_id", "run_id"),
)

seen_news = Table(
    "seen_news",
    metadata,
    Column("id", Integer, Identity(), primary_key=True),
    Column("edition_date", Date, nullable=False),
    Column("link", Text, nullable=False),
    Column("title", Text, nullable=False),
    Index("ix_seen_news_edition_date", "edition_date"),
)

games = Table(
    "games",
    metadata,
    Column("id", Integer, Identity(), primary_key=True),
    Column("name", Text, nullable=False),
    Column("url", Text, nullable=False),
    Column("description", Text, nullable=False),
    Column("lang", Text, nullable=False, server_default="pt"),
    Column("position", Integer, nullable=False),
    Column("enabled", Boolean, nullable=False, server_default=text("true")),
    UniqueConstraint("url", name="games_url_key"),
)
