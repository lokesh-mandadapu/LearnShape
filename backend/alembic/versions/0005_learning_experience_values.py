"""add learning representation values

Revision ID: 0005_learning_experience
Revises: 0004_align_page_enum
"""

from alembic import op


revision = "0005_learning_experience"
down_revision = "0004_align_page_enum"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_learning_content_type", "learning_content", type_="check")
    op.create_check_constraint(
        "ck_learning_content_type",
        "learning_content",
        "representation_type IN ("
        "'simple_explanation','detailed_explanation','real_world_example','analogy','story','step_by_step','visual','interactive_activity','code_example','summary','revision_notes')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_learning_content_type", "learning_content", type_="check")
