"""面向多用户并发的高频查询复合索引。

Revision ID: 0007_scale_indexes
Revises: 0006_platform_admin
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import inspect


revision = "0007_scale_indexes"
down_revision = "0006_platform_admin"
branch_labels = None
depends_on = None


_INDEXES = (
    ("jobs", "ix_jobs_user_engine_created", ["user_id", "engine", "created_at"]),
    ("jobs", "ix_jobs_engine_created", ["engine", "created_at"]),
    ("jobs", "ix_jobs_status_created", ["status", "created_at"]),
    ("jobs", "ix_jobs_batch_status", ["batch_id", "status"]),
    ("batches", "ix_batches_user_type_created", ["user_id", "batch_type", "created_at"]),
    ("platform_audit_logs", "ix_audit_created_at", ["created_at"]),
    ("platform_audit_logs", "ix_audit_action_created", ["action", "created_at"]),
)


def upgrade() -> None:
    bind = op.get_bind()
    insp = inspect(bind)
    for table, name, columns in _INDEXES:
        if not insp.has_table(table):
            continue
        existing = {idx["name"] for idx in insp.get_indexes(table)}
        if name not in existing:
            op.create_index(name, table, columns, unique=False)


def downgrade() -> None:
    bind = op.get_bind()
    insp = inspect(bind)
    for table, name, _columns in reversed(_INDEXES):
        if not insp.has_table(table):
            continue
        existing = {idx["name"] for idx in insp.get_indexes(table)}
        if name in existing:
            op.drop_index(name, table_name=table)
