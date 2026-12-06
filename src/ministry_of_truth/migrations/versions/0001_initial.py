"""initial schema

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "settings",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False),
    )
    op.create_table(
        "feeds",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("grp", sa.Text(), nullable=False),
        sa.Column("lang", sa.Text(), nullable=False, server_default="pt"),
        sa.Column("max_items", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("max_age_days", sa.Integer()),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.UniqueConstraint("url", name="feeds_url_key"),
    )
    op.create_table(
        "calendars",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("color", sa.Text(), nullable=False, server_default="#444444"),
        sa.Column("url_enc", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.UniqueConstraint("name", name="calendars_name_key"),
    )
    op.create_table(
        "sections",
        sa.Column("name", sa.Text(), primary_key=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.create_table(
        "runs",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column("edition_date", sa.Text(), nullable=False),
        sa.Column("started_at", sa.Text(), nullable=False),
        sa.Column("finished_at", sa.Text()),
        sa.Column("trigger", sa.Text(), nullable=False),
    )
    op.create_table(
        "section_status",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("section", sa.Text(), nullable=False),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("error", sa.Text()),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
    )
    op.create_index("ix_section_status_run_id", "section_status", ["run_id"])
    op.create_table(
        "seen_news",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column("edition_date", sa.Date(), nullable=False),
        sa.Column("link", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
    )
    op.create_index("ix_seen_news_edition_date", "seen_news", ["edition_date"])


def downgrade() -> None:
    for name in (
        "seen_news",
        "section_status",
        "runs",
        "sections",
        "calendars",
        "feeds",
        "settings",
    ):
        op.drop_table(name)
