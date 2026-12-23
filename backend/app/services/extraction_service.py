from dataclasses import dataclass, field
import io
import logging
import shutil
from pathlib import Path
from typing import Any

import pymupdf
import pytesseract
from PIL import Image

from app.core.config import Settings, get_settings
from app.core.exceptions import AppError, ValidationAppError
from document_processing import create_chunks, detect_document_structure

logger = logging.getLogger(__name__)


@dataclass
class ExtractedPageResult:
    page_number: int
    text: str
    extraction_method: str  # "pymupdf" | "ocr"
    status: str  # "ok" | "empty" | "failed"
    char_count: int
    ocr_triggered: bool = False
    ocr_error: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_processing_dict(self) -> dict[str, Any]:
        return {
            "page": self.page_number,
            "text": self.text,
            "extraction_method": self.extraction_method,
        }


@dataclass
class ExtractionOutcome:
    page_count: int
    pages: list[ExtractedPageResult]
    extracted_page_count: int
    ocr_page_count: int
    empty_page_count: int
    failed_page_count: int
    pdf_metadata: dict[str, str] = field(default_factory=dict)


def _configure_tesseract(settings: Settings) -> str | None:
    cmd = settings.tesseract_cmd.strip()
    if cmd:
        pytesseract.pytesseract.tesseract_cmd = cmd
        return cmd
    found = shutil.which("tesseract")
    if found:
        pytesseract.pytesseract.tesseract_cmd = found
        return found
    return None


def _run_page_ocr(page: pymupdf.Page, settings: Settings) -> str:
    pix = page.get_pixmap(
        dpi=settings.ocr_dpi,
        colorspace=pymupdf.csRGB,
        alpha=False,
    )
    img = Image.open(io.BytesIO(pix.tobytes("png")))
    return pytesseract.image_to_string(img, lang=settings.tesseract_lang).strip()


def extract_pdf_pages(
    file_path: Path,
    *,
    settings: Settings | None = None,
) -> ExtractionOutcome:
    """Extract PDF pages with PyMuPDF and intelligent page-level Tesseract OCR fallback.

    - Digital pages meeting `ocr_min_text_chars` skip OCR entirely.
    - Sparse/scanned pages trigger OCR preserving page number and method provenance.
    - OCR failures are isolated per page so healthy pages still succeed.
    """
    cfg = settings or get_settings()
    _configure_tesseract(cfg)

    pages: list[ExtractedPageResult] = []
    ocr_page_count = 0
    empty_page_count = 0
    failed_page_count = 0
    extracted_page_count = 0
    pdf_metadata: dict[str, str] = {}

    try:
        with pymupdf.open(file_path) as doc:
            if doc.is_encrypted or doc.needs_pass:
                raise ValidationAppError("Password-protected PDFs are not supported.")
            if doc.page_count == 0:
                raise ValidationAppError("The PDF contains no pages.")

            raw_meta = doc.metadata or {}
            pdf_metadata = {
                k: v.strip()
                for k, v in raw_meta.items()
                if isinstance(v, str) and v.strip()
            }

            for index, page in enumerate(doc):
                page_number = index + 1
                try:
                    digital_text = page.get_text("text", sort=True).strip()
                except Exception as exc:
                    logger.warning("PyMuPDF failed on page %s of %s: %s", page_number, file_path.name, exc)
                    failed_page_count += 1
                    pages.append(
                        ExtractedPageResult(
                            page_number=page_number,
                            text="",
                            extraction_method="pymupdf",
                            status="failed",
                            char_count=0,
                            metadata={"status": "failed", "error": "Digital text extraction failed on this page."},
                        )
                    )
                    continue

                text = digital_text
                method = "pymupdf"
                ocr_triggered = False
                ocr_error: str | None = None
                page_status = "ok"

                if len(digital_text) < cfg.ocr_min_text_chars:
                    ocr_triggered = True
                    try:
                        ocr_text = _run_page_ocr(page, cfg)
                        if len(ocr_text) >= len(digital_text):
                            text = ocr_text
                            method = "ocr"
                        if text:
                            ocr_page_count += 1 if method == "ocr" else 0
                    except pytesseract.TesseractNotFoundError:
                        ocr_error = "Tesseract OCR engine is not available."
                        logger.warning("Tesseract unavailable for page %s of %s", page_number, file_path.name)
                        if not digital_text:
                            page_status = "failed"
                            failed_page_count += 1
                    except Exception as exc:
                        ocr_error = "OCR failed on this page."
                        logger.warning("OCR error on page %s of %s: %s", page_number, file_path.name, exc)
                        if not digital_text:
                            page_status = "failed"
                            failed_page_count += 1

                if page_status != "failed":
                    if text:
                        extracted_page_count += 1
                    else:
                        page_status = "empty"
                        empty_page_count += 1

                meta: dict[str, Any] = {
                    "status": page_status,
                    "digital_char_count": len(digital_text),
                    "ocr_triggered": ocr_triggered,
                }
                if ocr_triggered:
                    meta["ocr_dpi"] = cfg.ocr_dpi
                    meta["ocr_lang"] = cfg.tesseract_lang
                if ocr_error:
                    meta["ocr_error"] = ocr_error

                pages.append(
                    ExtractedPageResult(
                        page_number=page_number,
                        text=text,
                        extraction_method=method,
                        status=page_status,
                        char_count=len(text),
                        ocr_triggered=ocr_triggered,
                        ocr_error=ocr_error,
                        metadata=meta,
                    )
                )
    except AppError:
        raise
    except Exception as exc:
        logger.exception("Failed to extract PDF at %s: %s", file_path.name, exc)
        raise ValidationAppError("Unable to read or process PDF.") from exc

    return ExtractionOutcome(
        page_count=len(pages),
        pages=pages,
        extracted_page_count=extracted_page_count,
        ocr_page_count=ocr_page_count,
        empty_page_count=empty_page_count,
        failed_page_count=failed_page_count,
        pdf_metadata=pdf_metadata,
    )


def extract_and_chunk_pdf(
    file_path: Path,
    *,
    settings: Settings | None = None,
    max_chars: int = 1500,
    overlap_chars: int = 200,
    require_non_empty: bool = False,
) -> dict[str, Any]:
    """Backward-compatible helper used by legacy `/extract/{file_id}` endpoint.

    Delegates heading detection and chunking directly to `document_processing`.
    """
    outcome = extract_pdf_pages(file_path, settings=settings)

    if require_non_empty and outcome.extracted_page_count == 0:
        raise ValidationAppError(
            "No readable text could be extracted from this PDF.",
            details={"page_count": outcome.page_count},
        )

    page_dicts = [p.to_processing_dict() for p in outcome.pages]
    blocks = detect_document_structure(page_dicts)
    chunks = create_chunks(blocks, max_chars=max_chars, overlap_chars=overlap_chars)

    return {
        "total_pages": outcome.page_count,
        "total_blocks": len(blocks),
        "total_chunks": len(chunks),
        "pages": page_dicts,
        "blocks": blocks,
        "chunks": chunks,
    }
