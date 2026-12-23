"""align document page extraction enum with stored values

Revision ID: 0004_align_page_enum
Revises: 0003_document_intelligence
"""

from alembic import op


revision = "0004_align_page_enum"
down_revision = "0003_document_intelligence"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_document_pages_method", "document_pages", type_="check")
    op.create_check_constraint(
        "ck_document_pages_method",
        "document_pages",
        "extraction_method IN ('pymupdf','ocr')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_document_pages_method", "document_pages", type_="check")
