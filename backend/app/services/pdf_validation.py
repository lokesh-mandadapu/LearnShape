import hashlib
import logging
from pathlib import Path
import re
from typing import BinaryIO
from uuid import uuid4

import pymupdf

from app.core.config import Settings
from app.core.exceptions import PayloadTooLargeError, ValidationAppError
from app.storage.base import StorageBackend

logger = logging.getLogger(__name__)

_PDF_MAGIC = b"%PDF-"
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_UNSAFE_NAME_RE = re.compile(r"[^\w.\- ()]+")


def sanitize_filename(raw_filename: str | None) -> str:
    """Sanitize a client-supplied filename without trusting path components."""
    if not raw_filename:
        return "document.pdf"
    base = Path(raw_filename.replace("\\", "/")).name
    base = _CONTROL_CHARS_RE.sub("", base).strip()
    base = _UNSAFE_NAME_RE.sub("_", base).strip(" ._")
    if not base:
        return "document.pdf"
    if not base.lower().endswith(".pdf"):
        base = f"{base}.pdf"
    return base[:255]


def derive_document_title(sanitized_filename: str, explicit_title: str | None = None) -> str:
    if explicit_title and explicit_title.strip():
        cleaned = _CONTROL_CHARS_RE.sub("", explicit_title).strip()
        if cleaned:
            return cleaned[:255]
    stem = Path(sanitized_filename).stem.replace("_", " ").replace("-", " ").strip()
    return (stem or "Untitled Document")[:255]


def validate_pdf_header_and_extension(filename: str | None, header: bytes) -> None:
    if not filename or Path(filename.replace("\\", "/")).suffix.lower() != ".pdf":
        raise ValidationAppError("Only PDF files (.pdf) are allowed.")
    if not header.startswith(_PDF_MAGIC):
        raise ValidationAppError("Invalid PDF file signature.")


def store_and_hash_pdf_stream(
    stream: BinaryIO,
    *,
    storage: StorageBackend,
    settings: Settings,
) -> tuple[str, int, str]:
    """Stream upload into storage using a server-generated UUID key and compute SHA-256."""
    storage_key = f"{uuid4()}.pdf"
    hasher = hashlib.sha256()

    class _HashingReader:
        def __init__(self, inner: BinaryIO) -> None:
            self._inner = inner

        def read(self, size: int = -1) -> bytes:
            chunk = self._inner.read(size)
            if chunk:
                hasher.update(chunk)
            return chunk

    try:
        size_bytes = storage.save_stream(
            storage_key,
            _HashingReader(stream),  # type: ignore[arg-type]
            max_bytes=settings.max_upload_size_bytes,
            content_type="application/pdf",
        )
    except PayloadTooLargeError:
        raise
    except Exception as exc:
        storage.delete(storage_key)
        logger.exception("Failed while storing uploaded PDF: %s", exc)
        raise ValidationAppError("Unable to store uploaded PDF.") from exc

    if size_bytes == 0:
        storage.delete(storage_key)
        raise ValidationAppError("Uploaded PDF file is empty.")

    return storage_key, size_bytes, hasher.hexdigest()


def inspect_pdf_file(file_path: Path) -> dict:
    """Validate structural readability, encryption status, page count, and metadata."""
    try:
        with pymupdf.open(file_path) as doc:
            if doc.is_encrypted or doc.needs_pass:
                raise ValidationAppError(
                    "Password-protected PDFs are not supported. Please unlock the PDF and retry."
                )
            if doc.page_count == 0:
                raise ValidationAppError("The PDF contains zero pages.")

            raw_meta = doc.metadata or {}
            metadata = {
                k: v.strip()
                for k, v in raw_meta.items()
                if isinstance(v, str) and v.strip()
            }
            return {
                "page_count": doc.page_count,
                "pdf_metadata": metadata,
            }
    except ValidationAppError:
        raise
    except Exception as exc:
        logger.warning("Corrupted or unreadable PDF %s: %s", file_path.name, exc)
        raise ValidationAppError("The uploaded file is corrupted or cannot be read as a valid PDF.") from exc
