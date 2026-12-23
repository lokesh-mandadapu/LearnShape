"""Extend document processing statuses and summary tracking columns.

Revision ID: 0003_document_intelligence
Revises: 0002_add_user_token_version
Create Date: 2026-12-22
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0003_document_intelligence"
down_revision: Union[str, None] = "0002_add_user_token_version"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Add summary/progress columns safely with server defaults for existing rows.
    op.add_column(
        "documents",
        sa.Column("extracted_page_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "documents",
        sa.Column("ocr_page_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "documents",
        sa.Column("section_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "documents",
        sa.Column("semantic_status", sa.String(32), nullable=False, server_default="PENDING_AI"),
    )
    op.add_column(
        "documents",
        sa.Column("processing_started_at", sa.DateTime(timezone=True), nullable=True),
    )

    # Expand status and processing stage CHECK constraints while keeping all existing values.
    op.drop_constraint("ck_documents_status", "documents", type_="check")
    op.create_check_constraint(
        "ck_documents_status",
        "documents",
        "status IN ("
        "'UPLOADED','QUEUED','PROCESSING','EXTRACTING','EXTRACTED',"
        "'STRUCTURING','CHUNKING','ORGANIZING','ANALYZING',"
        "'COMPLETED','PARTIALLY_COMPLETED','FAILED')",
    )

    op.drop_constraint("ck_processing_jobs_stage", "processing_jobs", type_="check")
    op.create_check_constraint(
        "ck_processing_jobs_stage",
        "processing_jobs",
        "stage IN ('UPLOAD','EXTRACTION','STRUCTURING','CHUNKING','ORGANIZATION','ANALYSIS')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_processing_jobs_stage", "processing_jobs", type_="check")
    op.create_check_constraint(
        "ck_processing_jobs_stage",
        "processing_jobs",
        "stage IN ('UPLOAD','EXTRACTION','ANALYSIS')",
    )

    op.drop_constraint("ck_documents_status", "documents", type_="check")
    op.create_check_constraint(
        "ck_documents_status",
        "documents",
        "status IN ('UPLOADED','PROCESSING','EXTRACTED','ANALYZING','COMPLETED','FAILED')",
    )

    op.drop_column("documents", "processing_started_at")
    op.drop_column("documents", "semantic_status")
    op.drop_column("documents", "section_count")
    op.drop_column("documents", "ocr_page_count")
    op.drop_column("documents", "extracted_page_count")
