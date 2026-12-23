"""Initial LearnShape schema (all core relational + JSONB tables).

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-22
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSONB = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
UUID = sa.Uuid(as_uuid=True)


def upgrade() -> None:
    # 1. Users & Auth
    op.create_table(
        "users",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("is_verified", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("email", name="uq_users_email"),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    op.create_table(
        "user_profiles",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("display_name", sa.String(120), nullable=False),
        sa.Column("bio", sa.Text(), nullable=True),
        sa.Column("education_level", sa.String(80), nullable=True),
        sa.Column("learning_goals", sa.Text(), nullable=True),
        sa.Column("preferred_difficulty", sa.String(32), nullable=False, server_default="adaptive"),
        sa.Column("timezone", sa.String(64), nullable=False, server_default="UTC"),
        sa.Column("preferences", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", name="uq_user_profiles_user_id"),
    )
    op.create_index("ix_user_profiles_user_id", "user_profiles", ["user_id"], unique=True)

    op.create_table(
        "revoked_tokens",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("jti", sa.String(64), nullable=False),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("jti", name="uq_revoked_tokens_jti"),
    )
    op.create_index("ix_revoked_tokens_jti", "revoked_tokens", ["jti"], unique=True)
    op.create_index("ix_revoked_tokens_user_id", "revoked_tokens", ["user_id"])
    op.create_index("ix_revoked_tokens_expires_at", "revoked_tokens", ["expires_at"])
    op.create_index("ix_revoked_tokens_user_expires", "revoked_tokens", ["user_id", "expires_at"])

    # 2. Documents & Processing
    op.create_table(
        "documents",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("original_filename", sa.String(255), nullable=False),
        sa.Column("content_type", sa.String(120), nullable=False, server_default="application/pdf"),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256_hash", sa.String(64), nullable=False),
        sa.Column("storage_backend", sa.String(32), nullable=False, server_default="local"),
        sa.Column("storage_key", sa.String(512), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="UPLOADED"),
        sa.Column("failed_stage", sa.String(32), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("page_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("block_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("chunk_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("processing_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("doc_metadata", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("storage_key", name="uq_documents_storage_key"),
        sa.CheckConstraint(
            "status IN ('UPLOADED','PROCESSING','EXTRACTED','ANALYZING','COMPLETED','FAILED')",
            name="ck_documents_status",
        ),
    )
    op.create_index("ix_documents_user_id", "documents", ["user_id"])
    op.create_index("ix_documents_sha256_hash", "documents", ["sha256_hash"])
    op.create_index("ix_documents_status", "documents", ["status"])
    op.create_index("ix_documents_user_created", "documents", ["user_id", "created_at"])
    op.create_index("ix_documents_user_status", "documents", ["user_id", "status"])
    op.create_index("ix_documents_user_hash", "documents", ["user_id", "sha256_hash"])

    op.create_table(
        "processing_jobs",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("document_id", UUID, sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("stage", sa.String(32), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="PENDING"),
        sa.Column("attempt_number", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("stage_details", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("stage IN ('UPLOAD','EXTRACTION','ANALYSIS')", name="ck_processing_jobs_stage"),
        sa.CheckConstraint("status IN ('PENDING','RUNNING','COMPLETED','FAILED')", name="ck_processing_jobs_status"),
    )
    op.create_index("ix_processing_jobs_document_id", "processing_jobs", ["document_id"])
    op.create_index("ix_processing_jobs_status", "processing_jobs", ["status"])

    op.create_table(
        "document_pages",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("document_id", UUID, sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("raw_text", sa.Text(), nullable=False),
        sa.Column("char_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("extraction_method", sa.String(16), nullable=False),
        sa.Column("page_metadata", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("document_id", "page_number", name="uq_document_pages_doc_page"),
        sa.CheckConstraint("extraction_method IN ('pymupdf','ocr')", name="ck_document_pages_method"),
    )
    op.create_index("ix_document_pages_document_id", "document_pages", ["document_id"])

    op.create_table(
        "document_blocks",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("document_id", UUID, sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("page_id", UUID, sa.ForeignKey("document_pages.id", ondelete="CASCADE"), nullable=True),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("block_index", sa.Integer(), nullable=False),
        sa.Column("block_type", sa.String(32), nullable=False),
        sa.Column("heading_level", sa.Integer(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("source", sa.String(32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("document_id", "block_index", name="uq_document_blocks_doc_index"),
    )
    op.create_index("ix_document_blocks_document_id", "document_blocks", ["document_id"])
    op.create_index("ix_document_blocks_page_id", "document_blocks", ["page_id"])
    op.create_index("ix_document_blocks_doc_page", "document_blocks", ["document_id", "page_number"])

    op.create_table(
        "document_chunks",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("document_id", UUID, sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("char_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("source_pages", JSONB, nullable=False),
        sa.Column("sections", JSONB, nullable=False),
        sa.Column("sources", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("document_id", "chunk_index", name="uq_document_chunks_doc_index"),
    )
    op.create_index("ix_document_chunks_document_id", "document_chunks", ["document_id"])

    # 3. Knowledge Model
    op.create_table(
        "subjects",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("document_id", UUID, sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("normalized_name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("order_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_subjects_document_id", "subjects", ["document_id"])
    op.create_index("ix_subjects_normalized_name", "subjects", ["normalized_name"])

    op.create_table(
        "chapters",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("subject_id", UUID, sa.ForeignKey("subjects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("order_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("start_page", sa.Integer(), nullable=True),
        sa.Column("end_page", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_chapters_subject_id", "chapters", ["subject_id"])

    op.create_table(
        "topics",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("chapter_id", UUID, sa.ForeignKey("chapters.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("difficulty", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("order_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("difficulty >= 1 AND difficulty <= 5", name="ck_topics_difficulty_range"),
    )
    op.create_index("ix_topics_chapter_id", "topics", ["chapter_id"])

    op.create_table(
        "concepts",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("document_id", UUID, sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("topic_id", UUID, sa.ForeignKey("topics.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("normalized_name", sa.String(255), nullable=False),
        sa.Column("definition", sa.Text(), nullable=True),
        sa.Column("explanation", sa.Text(), nullable=True),
        sa.Column("difficulty", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0.8"),
        sa.Column("order_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("has_conflict", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_duplicate_candidate", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("learning_elements", JSONB, nullable=False),
        sa.Column("conflict_notes", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("difficulty >= 1 AND difficulty <= 5", name="ck_concepts_difficulty_range"),
        sa.CheckConstraint("confidence >= 0.0 AND confidence <= 1.0", name="ck_concepts_confidence_range"),
    )
    op.create_index("ix_concepts_document_id", "concepts", ["document_id"])
    op.create_index("ix_concepts_topic_id", "concepts", ["topic_id"])
    op.create_index("ix_concepts_doc_normalized_name", "concepts", ["document_id", "normalized_name"])

    op.create_table(
        "concept_relationships",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("from_concept_id", UUID, sa.ForeignKey("concepts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("to_concept_id", UUID, sa.ForeignKey("concepts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("relation_type", sa.String(32), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("strength", sa.Float(), nullable=False, server_default="1.0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("from_concept_id", "to_concept_id", "relation_type", name="uq_concept_relationships_edge"),
        sa.CheckConstraint("from_concept_id != to_concept_id", name="ck_concept_rel_no_self_loop"),
        sa.CheckConstraint(
            "relation_type IN ('PREREQUISITE','RELATED','CONTRASTS','PART_OF','CONFLICTS')",
            name="ck_concept_rel_type",
        ),
    )
    op.create_index("ix_concept_relationships_from_concept_id", "concept_relationships", ["from_concept_id"])
    op.create_index("ix_concept_relationships_to_concept_id", "concept_relationships", ["to_concept_id"])

    op.create_table(
        "source_references",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("document_id", UUID, sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("chunk_id", UUID, sa.ForeignKey("document_chunks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("topic_id", UUID, sa.ForeignKey("topics.id", ondelete="CASCADE"), nullable=True),
        sa.Column("concept_id", UUID, sa.ForeignKey("concepts.id", ondelete="CASCADE"), nullable=True),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("excerpt", sa.Text(), nullable=True),
        sa.Column("extraction_method", sa.String(32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_source_references_document_id", "source_references", ["document_id"])
    op.create_index("ix_source_references_chunk_id", "source_references", ["chunk_id"])
    op.create_index("ix_source_references_topic_id", "source_references", ["topic_id"])
    op.create_index("ix_source_references_concept_id", "source_references", ["concept_id"])

    # 4. Learning Content, Sessions, Questions & Attempts
    op.create_table(
        "learning_content",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("concept_id", UUID, sa.ForeignKey("concepts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("representation_type", sa.String(40), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("difficulty", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("mastery_band", sa.String(40), nullable=True),
        sa.Column("body", JSONB, nullable=False),
        sa.Column("source_refs", JSONB, nullable=False),
        sa.Column("prompt_version", sa.String(32), nullable=False, server_default="v1"),
        sa.Column("ai_provider", sa.String(40), nullable=True),
        sa.Column("ai_model", sa.String(120), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("difficulty >= 1 AND difficulty <= 5", name="ck_learning_content_difficulty"),
        sa.CheckConstraint(
            "representation_type IN ("
            "'simple_explanation','detailed_explanation','real_world_example','analogy',"
            "'story','step_by_step','visual','interactive_activity','code_example')",
            name="ck_learning_content_type",
        ),
    )
    op.create_index("ix_learning_content_user_id", "learning_content", ["user_id"])
    op.create_index("ix_learning_content_concept_id", "learning_content", ["concept_id"])
    op.create_index("ix_learning_content_concept_type", "learning_content", ["concept_id", "representation_type"])

    op.create_table(
        "questions",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("concept_id", UUID, sa.ForeignKey("concepts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("question_type", sa.String(32), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("options", JSONB, nullable=False),
        sa.Column("correct_answer", JSONB, nullable=False),
        sa.Column("explanation", sa.Text(), nullable=True),
        sa.Column("hints", JSONB, nullable=False),
        sa.Column("difficulty", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("source_refs", JSONB, nullable=False),
        sa.Column("q_metadata", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("difficulty >= 1 AND difficulty <= 5", name="ck_questions_difficulty"),
        sa.CheckConstraint(
            "question_type IN ('mcq','multi_select','true_false','fill_blank','short_answer','conceptual','application')",
            name="ck_questions_type",
        ),
    )
    op.create_index("ix_questions_user_id", "questions", ["user_id"])
    op.create_index("ix_questions_concept_id", "questions", ["concept_id"])
    op.create_index("ix_questions_concept_diff_type", "questions", ["concept_id", "difficulty", "question_type"])

    op.create_table(
        "learning_sessions",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("document_id", UUID, sa.ForeignKey("documents.id", ondelete="SET NULL"), nullable=True),
        sa.Column("concept_id", UUID, sa.ForeignKey("concepts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("intention", sa.String(32), nullable=False),
        sa.Column("mode", sa.String(40), nullable=True),
        sa.Column("status", sa.String(24), nullable=False, server_default="ACTIVE"),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("session_data", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "intention IN ('LEARN_IT','CHECK_UNDERSTANDING','MASTER_IT','IM_STUCK')",
            name="ck_learning_sessions_intention",
        ),
        sa.CheckConstraint("status IN ('ACTIVE','COMPLETED','ABANDONED')", name="ck_learning_sessions_status"),
    )
    op.create_index("ix_learning_sessions_user_id", "learning_sessions", ["user_id"])
    op.create_index("ix_learning_sessions_document_id", "learning_sessions", ["document_id"])
    op.create_index("ix_learning_sessions_concept_id", "learning_sessions", ["concept_id"])
    op.create_index("ix_learning_sessions_user_created", "learning_sessions", ["user_id", "created_at"])

    op.create_table(
        "question_attempts",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("session_id", UUID, sa.ForeignKey("learning_sessions.id", ondelete="CASCADE"), nullable=True),
        sa.Column("question_id", UUID, sa.ForeignKey("questions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("concept_id", UUID, sa.ForeignKey("concepts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_answer", JSONB, nullable=False),
        sa.Column("is_correct", sa.Boolean(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("time_spent_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("difficulty", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("representation_used", sa.String(40), nullable=True),
        sa.Column("error_tags", JSONB, nullable=False),
        sa.Column("feedback", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("score >= 0.0 AND score <= 1.0", name="ck_question_attempts_score"),
    )
    op.create_index("ix_question_attempts_user_id", "question_attempts", ["user_id"])
    op.create_index("ix_question_attempts_session_id", "question_attempts", ["session_id"])
    op.create_index("ix_question_attempts_question_id", "question_attempts", ["question_id"])
    op.create_index("ix_question_attempts_concept_id", "question_attempts", ["concept_id"])
    op.create_index("ix_question_attempts_user_concept_created", "question_attempts", ["user_id", "concept_id", "created_at"])

    # 5. Game Center
    op.create_table(
        "game_sessions",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("document_id", UUID, sa.ForeignKey("documents.id", ondelete="SET NULL"), nullable=True),
        sa.Column("game_type", sa.String(32), nullable=False),
        sa.Column("difficulty", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("status", sa.String(24), nullable=False, server_default="IN_PROGRESS"),
        sa.Column("level_reached", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("score", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_score", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("correct_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("incorrect_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("config", JSONB, nullable=False),
        sa.Column("state", JSONB, nullable=False),
        sa.Column("summary", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "game_type IN ("
            "'quiz_challenge','car_racer','concept_defense','mystery_detective',"
            "'escape_room','boss_battle','build_it','concept_quest')",
            name="ck_game_sessions_type",
        ),
        sa.CheckConstraint("status IN ('IN_PROGRESS','COMPLETED','ABANDONED')", name="ck_game_sessions_status"),
    )
    op.create_index("ix_game_sessions_user_id", "game_sessions", ["user_id"])
    op.create_index("ix_game_sessions_document_id", "game_sessions", ["document_id"])
    op.create_index("ix_game_sessions_game_type", "game_sessions", ["game_type"])
    op.create_index("ix_game_sessions_user_created", "game_sessions", ["user_id", "created_at"])
    op.create_index("ix_game_sessions_user_type", "game_sessions", ["user_id", "game_type"])

    op.create_table(
        "game_attempts",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("game_session_id", UUID, sa.ForeignKey("game_sessions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("concept_id", UUID, sa.ForeignKey("concepts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("question_id", UUID, sa.ForeignKey("questions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("round_number", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("difficulty", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("is_correct", sa.Boolean(), nullable=False),
        sa.Column("points_earned", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("time_spent_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("action_payload", JSONB, nullable=False),
        sa.Column("outcome_feedback", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_game_attempts_user_id", "game_attempts", ["user_id"])
    op.create_index("ix_game_attempts_game_session_id", "game_attempts", ["game_session_id"])
    op.create_index("ix_game_attempts_concept_id", "game_attempts", ["concept_id"])
    op.create_index("ix_game_attempts_question_id", "game_attempts", ["question_id"])
    op.create_index("ix_game_attempts_user_concept_created", "game_attempts", ["user_id", "concept_id", "created_at"])

    # 6. Learner Model & Adaptive Engine
    op.create_table(
        "learner_mastery",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("concept_id", UUID, sa.ForeignKey("concepts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("level", sa.String(32), nullable=False, server_default="NOT_STARTED"),
        sa.Column("mastery_score", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("total_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("correct_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("recent_accuracy", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("avg_time_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_time_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("distinct_difficulties_passed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("distinct_activity_types", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("consecutive_incorrect", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("consecutive_correct", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_practiced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("representation_effectiveness", JSONB, nullable=False),
        sa.Column("common_errors", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "concept_id", name="uq_learner_mastery_user_concept"),
        sa.CheckConstraint("mastery_score >= 0.0 AND mastery_score <= 100.0", name="ck_mastery_score_range"),
        sa.CheckConstraint(
            "level IN ('NOT_STARTED','LEARNING','DEVELOPING','STRONG_UNDERSTANDING','NEEDS_REVISION')",
            name="ck_learner_mastery_level",
        ),
    )
    op.create_index("ix_learner_mastery_user_id", "learner_mastery", ["user_id"])
    op.create_index("ix_learner_mastery_concept_id", "learner_mastery", ["concept_id"])
    op.create_index("ix_learner_mastery_level", "learner_mastery", ["level"])
    op.create_index("ix_learner_mastery_user_level", "learner_mastery", ["user_id", "level"])

    op.create_table(
        "mastery_history",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("learner_mastery_id", UUID, sa.ForeignKey("learner_mastery.id", ondelete="CASCADE"), nullable=False),
        sa.Column("concept_id", UUID, sa.ForeignKey("concepts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("previous_level", sa.String(32), nullable=False),
        sa.Column("new_level", sa.String(32), nullable=False),
        sa.Column("previous_score", sa.Float(), nullable=False),
        sa.Column("new_score", sa.Float(), nullable=False),
        sa.Column("source_type", sa.String(32), nullable=False),
        sa.Column("source_id", UUID, nullable=True),
        sa.Column("delta_reason", sa.Text(), nullable=False),
        sa.Column("snapshot", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_mastery_history_user_id", "mastery_history", ["user_id"])
    op.create_index("ix_mastery_history_learner_mastery_id", "mastery_history", ["learner_mastery_id"])
    op.create_index("ix_mastery_history_concept_id", "mastery_history", ["concept_id"])
    op.create_index("ix_mastery_history_user_concept_created", "mastery_history", ["user_id", "concept_id", "created_at"])

    op.create_table(
        "adaptive_recommendations",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("concept_id", UUID, sa.ForeignKey("concepts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("action_type", sa.String(40), nullable=False),
        sa.Column("recommended_representation", sa.String(40), nullable=True),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("evidence", JSONB, nullable=False),
        sa.Column("is_resolved", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_adaptive_recommendations_user_id", "adaptive_recommendations", ["user_id"])
    op.create_index("ix_adaptive_recommendations_concept_id", "adaptive_recommendations", ["concept_id"])
    op.create_index("ix_adaptive_recommendations_is_resolved", "adaptive_recommendations", ["is_resolved"])
    op.create_index("ix_adaptive_recs_user_active", "adaptive_recommendations", ["user_id", "is_resolved", "priority"])


def downgrade() -> None:
    op.drop_table("adaptive_recommendations")
    op.drop_table("mastery_history")
    op.drop_table("learner_mastery")
    op.drop_table("game_attempts")
    op.drop_table("game_sessions")
    op.drop_table("question_attempts")
    op.drop_table("learning_sessions")
    op.drop_table("questions")
    op.drop_table("learning_content")
    op.drop_table("source_references")
    op.drop_table("concept_relationships")
    op.drop_table("concepts")
    op.drop_table("topics")
    op.drop_table("chapters")
    op.drop_table("subjects")
    op.drop_table("document_chunks")
    op.drop_table("document_blocks")
    op.drop_table("document_pages")
    op.drop_table("processing_jobs")
    op.drop_table("documents")
    op.drop_table("revoked_tokens")
    op.drop_table("user_profiles")
    op.drop_table("users")
