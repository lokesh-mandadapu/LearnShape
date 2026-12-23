from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import pymupdf
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.security import hash_password
from app.db.base import Base
from app.models.document import (
    Document,
    DocumentBlock,
    DocumentChunk,
    DocumentPage,
    DocumentStatus,
    ProcessingJob,
)
from app.models.knowledge import Chapter, Concept, SourceReference, Subject, Topic
from app.repositories.user_repo import UserRepository
from app.services import document_orchestrator
from app.services.chunking_service import build_intelligent_chunks
from app.services.document_orchestrator import process_document_pipeline
from app.services.extraction_service import extract_pdf_pages
from app.services.pdf_validation import (
    derive_document_title,
    inspect_pdf_file,
    sanitize_filename,
)
from app.services.structure_service import analyze_document_structure, build_section_tree
from app.storage.local import LocalDiskStorage
from app.core.exceptions import ValidationAppError

STRONG_PASSWORD = "StrongPassword!123"


def _make_digital_pdf(path: Path, pages_text: list[str], *, metadata: dict | None = None) -> Path:
    doc = pymupdf.open()
    for text in pages_text:
        page = doc.new_page()
        if text:
            page.insert_text((50, 72), text, fontsize=11)
    if metadata:
        doc.set_metadata(metadata)
    doc.save(path)
    doc.close()
    return path


def _make_image_only_page_pdf(path: Path, *, also_digital_text: str | None = None) -> Path:
    """Create a PDF with a blank/rasterized page (triggers OCR) and optional digital page."""
    doc = pymupdf.open()
    if also_digital_text:
        p1 = doc.new_page()
        p1.insert_text((50, 72), also_digital_text, fontsize=11)

    p2 = doc.new_page()
    # Draw a tiny dark rectangle so the page is visually non-empty but has zero text layer.
    p2.draw_rect(pymupdf.Rect(50, 50, 200, 100), color=(0, 0, 0), fill=(0.9, 0.9, 0.9))
    doc.save(path)
    doc.close()
    return path


def _make_encrypted_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 72), "Secret learning material", fontsize=11)
    doc.save(
        path,
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        user_pw="secret123",
        owner_pw="owner123",
    )
    doc.close()
    return path


def _register_and_auth(client: TestClient, email: str, name: str = "Student") -> tuple[dict[str, str], str]:
    resp = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": STRONG_PASSWORD, "display_name": name},
    )
    assert resp.status_code == 201
    data = resp.json()
    return {"Authorization": f"Bearer {data['access_token']}"}, data["user"]["id"]


def _pdf_bytes_from_pages(pages_text: list[str], tmp_path: Path, *, metadata: dict | None = None) -> bytes:
    p = tmp_path / f"{uuid4()}.pdf"
    _make_digital_pdf(p, pages_text, metadata=metadata)
    return p.read_bytes()


# ---------------------------------------------------------------------------
# Validation & Filename Sanitization
# ---------------------------------------------------------------------------

def test_filename_sanitization_and_title_derivation():
    assert sanitize_filename("../../etc/passwd") == "passwd.pdf"
    assert sanitize_filename("C:\\Users\\bob\\Java Notes!!.pdf") == "Java Notes_.pdf"
    assert sanitize_filename(None) == "document.pdf"
    assert derive_document_title("oop_notes-ch1.pdf") == "oop notes ch1"
    assert derive_document_title("raw.pdf", "  Custom Title  ") == "Custom Title"


def test_inspect_rejects_corrupted_and_encrypted_pdfs(tmp_path: Path):
    corrupt = tmp_path / "corrupt.pdf"
    corrupt.write_bytes(b"%PDF-1.7 not a real pdf structure")
    with pytest.raises(ValidationAppError):
        inspect_pdf_file(corrupt)

    encrypted = _make_encrypted_pdf(tmp_path / "encrypted.pdf")
    with pytest.raises(ValidationAppError, match="Password-protected"):
        inspect_pdf_file(encrypted)


# ---------------------------------------------------------------------------
# Extraction & Intelligent OCR Fallback
# ---------------------------------------------------------------------------

def test_extract_digital_pdf_skips_ocr(tmp_path: Path, test_settings: Settings):
    pdf = _make_digital_pdf(
        tmp_path / "digital.pdf",
        [
            "Chapter 1: Foundations\n\nObject-oriented programming organizes software around objects and classes.",
            "1.1 Inheritance\n\nInheritance allows a child class to reuse attributes and methods from a parent class.",
        ],
        metadata={"title": "Java OOP Notes", "subject": "Programming"},
    )
    with patch("app.services.extraction_service._run_page_ocr") as mock_ocr:
        outcome = extract_pdf_pages(pdf, settings=test_settings)

    mock_ocr.assert_not_called()
    assert outcome.page_count == 2
    assert outcome.extracted_page_count == 2
    assert outcome.ocr_page_count == 0
    assert outcome.failed_page_count == 0
    assert outcome.pdf_metadata["title"] == "Java OOP Notes"
    assert all(p.extraction_method == "pymupdf" for p in outcome.pages)


def test_extract_scanned_and_mixed_pdf_triggers_ocr_only_where_needed(tmp_path: Path, test_settings: Settings):
    mixed = _make_image_only_page_pdf(
        tmp_path / "mixed.pdf",
        also_digital_text="Chapter 1: Digital Intro\n\nThis page has plenty of digital text to skip OCR completely.",
    )
    with patch("app.services.extraction_service._run_page_ocr", return_value="1.1 Scanned Section\n\nOCR extracted text from scanned page.") as mock_ocr:
        outcome = extract_pdf_pages(mixed, settings=test_settings)

    assert mock_ocr.call_count == 1
    assert outcome.page_count == 2
    assert outcome.extracted_page_count == 2
    assert outcome.ocr_page_count == 1
    assert outcome.pages[0].extraction_method == "pymupdf"
    assert outcome.pages[1].extraction_method == "ocr"
    assert "OCR extracted text" in outcome.pages[1].text


def test_extract_empty_page_and_page_level_ocr_failure(tmp_path: Path, test_settings: Settings):
    # Empty text page where OCR returns empty -> marked empty, not failed
    blank = _make_digital_pdf(tmp_path / "blank.pdf", [""])
    with patch("app.services.extraction_service._run_page_ocr", return_value=""):
        outcome = extract_pdf_pages(blank, settings=test_settings)
    assert outcome.empty_page_count == 1
    assert outcome.extracted_page_count == 0
    assert outcome.pages[0].status == "empty"

    # Mixed PDF where OCR fails on page 2 -> page 1 still succeeds!
    mixed = _make_image_only_page_pdf(
        tmp_path / "partial_fail.pdf",
        also_digital_text="Chapter 1: Healthy Page\n\nThis digital page must remain extracted even if page two OCR fails.",
    )
    with patch("app.services.extraction_service._run_page_ocr", side_effect=RuntimeError("tesseract crashed")):
        partial = extract_pdf_pages(mixed, settings=test_settings)

    assert partial.extracted_page_count == 1
    assert partial.failed_page_count == 1
    assert partial.pages[0].status == "ok"
    assert partial.pages[1].status == "failed"
    assert partial.pages[1].ocr_error is not None


# ---------------------------------------------------------------------------
# Structure Detection & Intelligent Chunking
# ---------------------------------------------------------------------------

def test_structure_detection_hierarchy_no_headings_and_special_blocks():
    pages = [
        {
            "page": 1,
            "text": (
                "Chapter 1: Object-Oriented Programming\n\n"
                "1.1 Inheritance\n\n"
                "Inheritance allows classes to share behavior cleanly.\n\n"
                "- Parent class defines base state\n"
                "- Child class extends functionality\n\n"
                "class Animal {\n"
                "  void speak() { return; }\n"
                "}\n\n"
                "Name | Role | Notes\n"
                "Animal | Base | Root class"
            ),
            "extraction_method": "pymupdf",
        }
    ]
    result = analyze_document_structure(pages, fallback_title="Notes")
    assert result["title"] == "Chapter 1: Object-Oriented Programming"
    assert result["section_count"] == 2
    assert result["block_type_counts"].get("heading") == 2
    assert result["block_type_counts"].get("list", 0) >= 1
    assert result["block_type_counts"].get("code", 0) >= 1
    assert result["block_type_counts"].get("table", 0) >= 1

    tree = build_section_tree(result["blocks"], total_pages=1)
    assert len(tree) == 1
    assert tree[0]["title"] == "Chapter 1: Object-Oriented Programming"
    assert tree[0]["children"][0]["title"] == "1.1 Inheritance"

    # No-heading document records honest limitation
    plain = analyze_document_structure(
        [{"page": 1, "text": "just some plain lowercase notes about photosynthesis and light reactions.", "extraction_method": "pymupdf"}],
        fallback_title="Plain Notes",
    )
    assert plain["section_count"] == 0
    assert any("No clear headings" in msg for msg in plain["limitations"])


def test_intelligent_chunking_merges_tiny_trailing_chunk_and_keeps_provenance():
    blocks = [
        {"type": "heading", "level": 1, "text": "Chapter 1: Physics", "page": 1, "source": "pymupdf"},
        {"type": "paragraph", "text": "Motion describes change in position over time. " * 10, "page": 1, "source": "pymupdf"},
        {"type": "paragraph", "text": "Velocity includes direction.", "page": 2, "source": "ocr"},
    ]
    chunks = build_intelligent_chunks(blocks, max_chars=800, overlap_chars=100, min_chars=120)
    assert len(chunks) == 1
    assert chunks[0]["chunk_index"] == 0
    assert chunks[0]["source_pages"] == [1, 2]
    assert set(chunks[0]["sources"]) == {"pymupdf", "ocr"}
    assert "Chapter 1: Physics" in chunks[0]["sections"]
    assert chunks[0]["char_count"] == len(chunks[0]["text"])


# ---------------------------------------------------------------------------
# Pipeline Reliability, Knowledge Organization, Provenance & Retries
# ---------------------------------------------------------------------------

def test_pipeline_organizes_knowledge_preserves_duplicates_and_is_retry_safe(
    db_session: Session,
    test_settings: Settings,
):
    storage = LocalDiskStorage(test_settings.resolved_storage_dir)
    user = UserRepository(db_session).create_with_profile(
        email="pipe@example.com",
        password_hash=hash_password(STRONG_PASSWORD),
        display_name="Pipe User",
    )
    pdf_path = _make_digital_pdf(
        test_settings.resolved_storage_dir / "oop.pdf",
        [
            (
                "Chapter 1: Object-Oriented Programming\n\n"
                "1.1 Inheritance Basics\n\n"
                "Polymorphism: The ability of different classes to respond to the same method call.\n\n"
                "Encapsulation: Bundling data and methods that operate on that data inside a single unit."
            ),
            (
                "Chapter 2: Advanced Concepts\n\n"
                "2.1 Runtime Dispatch\n\n"
                "Polymorphism: Runtime selection of an overridden method based on the actual object type."
            ),
        ],
        metadata={"subject": "Programming"},
    )
    doc = Document(
        user_id=user.id,
        title="OOP Notes",
        original_filename="oop.pdf",
        size_bytes=pdf_path.stat().st_size,
        sha256_hash="c" * 64,
        storage_backend="local",
        storage_key="oop.pdf",
        status=DocumentStatus.QUEUED,
        page_count=2,
    )
    db_session.add(doc)
    db_session.commit()

    processed = process_document_pipeline(db_session, doc.id, storage=storage, settings=test_settings)
    assert processed.status == DocumentStatus.COMPLETED
    assert processed.semantic_status == "PENDING_AI"
    assert processed.page_count == 2
    assert processed.extracted_page_count == 2
    assert processed.ocr_page_count == 0
    assert processed.section_count == 4
    assert processed.processing_attempts == 1

    # Duplicate normalized concepts across distinct sections MUST NOT be merged
    poly_concepts = list(
        db_session.scalars(
            select(Concept).where(Concept.document_id == doc.id, Concept.normalized_name == "polymorphism")
        ).all()
    )
    assert len(poly_concepts) == 2
    assert all(c.is_duplicate_candidate for c in poly_concepts)
    assert all(c.explanation is None for c in poly_concepts)  # Never fabricated when AI=none
    assert all(c.learning_elements["semantic_status"] == "PENDING_AI" for c in poly_concepts)

    # Every concept has real SourceReference pointing to a real chunk
    refs = list(db_session.scalars(select(SourceReference).where(SourceReference.document_id == doc.id)).all())
    assert len(refs) >= 2
    chunk_ids = set(db_session.scalars(select(DocumentChunk.id).where(DocumentChunk.document_id == doc.id)).all())
    assert all(ref.chunk_id in chunk_ids for ref in refs)

    # Chapter summaries remain None (never invented)
    chapters = list(db_session.scalars(select(Chapter)).all())
    assert len(chapters) == 2
    assert all(ch.summary is None for ch in chapters)

    # Retry must be idempotent (zero duplicate pages/blocks/chunks/subjects/concepts)
    counts_before = {
        "pages": db_session.scalar(select(func.count(DocumentPage.id)).where(DocumentPage.document_id == doc.id)),
        "blocks": db_session.scalar(select(func.count(DocumentBlock.id)).where(DocumentBlock.document_id == doc.id)),
        "chunks": db_session.scalar(select(func.count(DocumentChunk.id)).where(DocumentChunk.document_id == doc.id)),
        "subjects": db_session.scalar(select(func.count(Subject.id)).where(Subject.document_id == doc.id)),
        "concepts": db_session.scalar(select(func.count(Concept.id)).where(Concept.document_id == doc.id)),
        "refs": db_session.scalar(select(func.count(SourceReference.id)).where(SourceReference.document_id == doc.id)),
    }
    retried = process_document_pipeline(db_session, doc.id, storage=storage, settings=test_settings)
    assert retried.processing_attempts == 2
    assert retried.status == DocumentStatus.COMPLETED

    counts_after = {
        "pages": db_session.scalar(select(func.count(DocumentPage.id)).where(DocumentPage.document_id == doc.id)),
        "blocks": db_session.scalar(select(func.count(DocumentBlock.id)).where(DocumentBlock.document_id == doc.id)),
        "chunks": db_session.scalar(select(func.count(DocumentChunk.id)).where(DocumentChunk.document_id == doc.id)),
        "subjects": db_session.scalar(select(func.count(Subject.id)).where(Subject.document_id == doc.id)),
        "concepts": db_session.scalar(select(func.count(Concept.id)).where(Concept.document_id == doc.id)),
        "refs": db_session.scalar(select(func.count(SourceReference.id)).where(SourceReference.document_id == doc.id)),
    }
    assert counts_after == counts_before

    # Job audit history kept across attempts
    jobs = list(db_session.scalars(select(ProcessingJob).where(ProcessingJob.document_id == doc.id)).all())
    assert len(jobs) == 8  # 4 stages * 2 attempts


def test_pipeline_partial_ocr_failure_and_total_failure(db_session: Session, test_settings: Settings):
    storage = LocalDiskStorage(test_settings.resolved_storage_dir)
    user = UserRepository(db_session).create_with_profile(
        email="partial@example.com",
        password_hash=hash_password(STRONG_PASSWORD),
        display_name="Partial User",
    )

    mixed = _make_image_only_page_pdf(
        test_settings.resolved_storage_dir / "mixed.pdf",
        also_digital_text="Chapter 1: Digital Content\n\nHealthy digital text page should survive page two OCR error.",
    )
    doc_partial = Document(
        user_id=user.id,
        title="Mixed",
        original_filename="mixed.pdf",
        size_bytes=mixed.stat().st_size,
        sha256_hash="d" * 64,
        storage_backend="local",
        storage_key="mixed.pdf",
        status=DocumentStatus.QUEUED,
        page_count=2,
    )
    db_session.add(doc_partial)
    db_session.commit()

    with patch("app.services.extraction_service._run_page_ocr", side_effect=RuntimeError("ocr boom")):
        res = process_document_pipeline(db_session, doc_partial.id, storage=storage, settings=test_settings)
    assert res.status == DocumentStatus.PARTIALLY_COMPLETED
    assert res.extracted_page_count == 1
    assert res.chunk_count >= 1

    scanned_only = _make_image_only_page_pdf(test_settings.resolved_storage_dir / "scan_fail.pdf")
    doc_fail = Document(
        user_id=user.id,
        title="Scan Fail",
        original_filename="scan_fail.pdf",
        size_bytes=scanned_only.stat().st_size,
        sha256_hash="e" * 64,
        storage_backend="local",
        storage_key="scan_fail.pdf",
        status=DocumentStatus.QUEUED,
        page_count=1,
    )
    db_session.add(doc_fail)
    db_session.commit()

    with patch("app.services.extraction_service._run_page_ocr", side_effect=RuntimeError("ocr boom")):
        res_fail = process_document_pipeline(db_session, doc_fail.id, storage=storage, settings=test_settings)
    assert res_fail.status == DocumentStatus.FAILED
    assert res_fail.failed_stage == "EXTRACTION"
    assert "ocr boom" not in (res_fail.error_message or "")  # No internal details leaked


# ---------------------------------------------------------------------------
# Authenticated API, Isolation, Pagination, Retry & Legacy Compatibility
# ---------------------------------------------------------------------------

def test_document_api_end_to_end_and_isolation(
    client: TestClient,
    db_engine,
    tmp_path: Path,
):
    test_factory = sessionmaker(bind=db_engine, autoflush=False, autocommit=False, expire_on_commit=False)

    with patch.object(document_orchestrator, "get_session_factory", return_value=test_factory):
        # Unauthenticated rejected
        assert client.get("/api/v1/documents").status_code == 401
        assert client.post("/api/v1/documents", files={"file": ("a.pdf", b"%PDF-1.7", "application/pdf")}).status_code == 401

        alice_headers, _ = _register_and_auth(client, "alice.doc@example.com", "Alice")
        bob_headers, _ = _register_and_auth(client, "bob.doc@example.com", "Bob")

        # Invalid signature rejected
        bad = client.post(
            "/api/v1/documents",
            headers=alice_headers,
            files={"file": ("fake.pdf", b"NOT_A_PDF", "application/pdf")},
        )
        assert bad.status_code == 400

        # Non-PDF rejected
        txt = client.post(
            "/api/v1/documents",
            headers=alice_headers,
            files={"file": ("notes.txt", b"%PDF-1.7", "text/plain")},
        )
        assert txt.status_code == 400

        # Upload real PDF with malicious client filename path
        pdf_bytes = _pdf_bytes_from_pages(
            [
                "Chapter 1: Networking\n\n1.1 HTTP Basics\n\nProtocol: A set of rules defining message exchange between client and server.",
                "1.2 Status Codes\n\nHTTP status codes indicate whether a request succeeded or failed.",
            ],
            tmp_path,
            metadata={"subject": "Computer Networks"},
        )
        upload = client.post(
            "/api/v1/documents",
            headers=alice_headers,
            data={"title": "Networking Notes"},
            files={"file": ("../../evil/notes.pdf", pdf_bytes, "application/pdf")},
        )
        assert upload.status_code == 201
        created = upload.json()
        doc_id = created["id"]
        assert created["original_filename"] == "notes.pdf"
        assert created["title"] == "Networking Notes"

        # Background task executed against isolated test DB
        status_resp = client.get(f"/api/v1/documents/{doc_id}/status", headers=alice_headers)
        assert status_resp.status_code == 200
        st = status_resp.json()
        assert st["status"] == "COMPLETED"
        assert st["semantic_status"] == "PENDING_AI"
        assert st["page_count"] == 2
        assert st["chunk_count"] >= 1
        assert len(st["jobs"]) == 4

        # List + pagination
        listing = client.get("/api/v1/documents?limit=1&offset=0", headers=alice_headers)
        assert listing.status_code == 200
        assert listing.json()["total"] == 1
        assert len(listing.json()["items"]) == 1

        # Detail, structure, knowledge, pages, chunks
        assert client.get(f"/api/v1/documents/{doc_id}", headers=alice_headers).status_code == 200
        struct = client.get(f"/api/v1/documents/{doc_id}/structure", headers=alice_headers)
        assert struct.status_code == 200
        assert struct.json()["section_count"] == 3
        assert len(struct.json()["sections"]) == 1

        knowledge = client.get(f"/api/v1/documents/{doc_id}/knowledge", headers=alice_headers)
        assert knowledge.status_code == 200
        k = knowledge.json()
        assert k["semantic_extraction"]["status"] == "PENDING_AI"
        assert k["totals"]["subjects"] == 1
        assert k["totals"]["source_references"] >= 1

        assert len(client.get(f"/api/v1/documents/{doc_id}/pages", headers=alice_headers).json()) == 2
        assert len(client.get(f"/api/v1/documents/{doc_id}/chunks", headers=alice_headers).json()) >= 1

        # Retry succeeds without duplicating records
        retry = client.post(f"/api/v1/documents/{doc_id}/retry", headers=alice_headers)
        assert retry.status_code == 200
        assert client.get(f"/api/v1/documents/{doc_id}/knowledge", headers=alice_headers).json()["totals"] == k["totals"]

        # Strict cross-user isolation (Bob gets 404 on every endpoint)
        assert client.get("/api/v1/documents", headers=bob_headers).json()["total"] == 0
        for suffix in ("", "/status", "/structure", "/knowledge", "/pages", "/chunks"):
            assert client.get(f"/api/v1/documents/{doc_id}{suffix}", headers=bob_headers).status_code == 404
        assert client.post(f"/api/v1/documents/{doc_id}/retry", headers=bob_headers).status_code == 404

        # Nonexistent document -> 404
        assert client.get(f"/api/v1/documents/{uuid4()}", headers=alice_headers).status_code == 404


def test_legacy_upload_and_extract_endpoints_are_disabled(client: TestClient, tmp_path: Path):
    pdf_bytes = _pdf_bytes_from_pages(
        ["Chapter 1: Legacy Check\n\nBackward compatibility must remain intact for existing prototype routes."],
        tmp_path,
    )
    up = client.post("/upload", files={"file": ("legacy.pdf", pdf_bytes, "application/pdf")})
    assert up.status_code == 404

    ex = client.get("/extract/00000000-0000-0000-0000-000000000000")
    assert ex.status_code == 404
