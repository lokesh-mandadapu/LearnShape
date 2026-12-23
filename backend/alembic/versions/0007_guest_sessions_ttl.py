"""add guest sessions, request quotas, and temporary document expiry

Revision ID: 0007_guest_sessions_ttl
Revises: 0006_question_bank_fingerprint
"""

import sqlalchemy as sa
from alembic import op


revision = "0007_guest_sessions_ttl"
down_revision = "0006_question_bank_fingerprint"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(
            sa.Column("is_guest", sa.Boolean(), server_default=sa.false(), nullable=False)
        )
        batch_op.add_column(sa.Column("guest_session_id", sa.Uuid(), nullable=True))
        batch_op.add_column(sa.Column("guest_last_activity_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("guest_ai_window_started_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(
            sa.Column("guest_ai_request_count", sa.Integer(), server_default="0", nullable=False)
        )
        batch_op.create_unique_constraint("uq_users_guest_session_id", ["guest_session_id"])

    with op.batch_alter_table("documents") as batch_op:
        batch_op.add_column(sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.create_index("ix_documents_expires_at", ["expires_at"])

    op.create_table(
        "guest_session_quotas",
        sa.Column("ip_hash", sa.String(length=64), primary_key=True),
        sa.Column("window_started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("session_count", sa.Integer(), nullable=False),
        sa.CheckConstraint("session_count >= 1", name="ck_guest_session_quotas_positive_count"),
    )
    op.create_index(
        "ix_guest_session_quotas_window_started_at",
        "guest_session_quotas",
        ["window_started_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_guest_session_quotas_window_started_at", table_name="guest_session_quotas")
    op.drop_table("guest_session_quotas")

    with op.batch_alter_table("documents") as batch_op:
        batch_op.drop_index("ix_documents_expires_at")
        batch_op.drop_column("expires_at")

    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_constraint("uq_users_guest_session_id", type_="unique")
        batch_op.drop_column("guest_ai_request_count")
        batch_op.drop_column("guest_ai_window_started_at")
        batch_op.drop_column("guest_last_activity_at")
        batch_op.drop_column("guest_session_id")
        batch_op.drop_column("is_guest")
