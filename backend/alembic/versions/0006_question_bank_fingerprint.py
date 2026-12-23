"""persist unique question-bank fingerprints

Revision ID: 0006_question_bank_fingerprint
Revises: 0005_learning_experience
"""

import sqlalchemy as sa
from alembic import op


revision = "0006_question_bank_fingerprint"
down_revision = "0005_learning_experience"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("questions") as batch_op:
        batch_op.add_column(sa.Column("fingerprint", sa.String(length=64), nullable=True))
        batch_op.create_unique_constraint(
            "uq_questions_user_concept_fingerprint",
            ["user_id", "concept_id", "fingerprint"],
        )


def downgrade() -> None:
    with op.batch_alter_table("questions") as batch_op:
        batch_op.drop_constraint("uq_questions_user_concept_fingerprint", type_="unique")
        batch_op.drop_column("fingerprint")
