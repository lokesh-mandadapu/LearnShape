import re
from typing import Any

from document_processing import clean_page_text, detect_document_structure

_BULLET_LINE_RE = re.compile(r"^\s*(?:[-*•◦▪‣]|\d+[.)]|[a-zA-Z][.)])\s+\S")
_CODE_HINT_RE = re.compile(
    r"(?:^```|;\s*$|^\s*(?:def |class |public |private |import |from .+ import |function |const |let |var |for\s*\(|if\s*\(|return\b|#include))",
    re.MULTILINE,
)
_TABLE_PIPE_RE = re.compile(r"\|.+\|")
_MULTI_COLUMN_GAP_RE = re.compile(r"\S+\s{3,}\S+\s{3,}\S+")

LAYOUT_LIMITATIONS = [
    "Complex multi-column layouts, nested tables, diagrams, and handwritten math may lose exact spatial formatting during text extraction.",
]


def _classify_paragraph_block(text: str) -> str:
    """Conservatively classify non-heading blocks without altering their original text."""
    lines = [ln for ln in text.splitlines() if ln.strip()]

    # Explicit markdown fences or strong multi-line code indicators
    code_hits = len(_CODE_HINT_RE.findall(text))
    if text.strip().startswith("```") or code_hits >= 2 or (";" in text and "{" in text and "}" in text):
        return "code"

    # Pipe tables or multi-column aligned tabular rows
    if len(lines) >= 2 and sum(1 for ln in lines if _TABLE_PIPE_RE.search(ln)) >= 2:
        return "table"
    if len(lines) >= 2 and sum(1 for ln in lines if _MULTI_COLUMN_GAP_RE.search(ln)) >= 2:
        return "table"

    # Bullet/numbered lists (only when multiple items or clear bullet marker)
    if text.lstrip().startswith(("•", "◦", "▪", "‣", "- ")) and len(text.split()) >= 3:
        return "list"
    if len(lines) >= 2 and sum(1 for ln in lines if _BULLET_LINE_RE.match(ln)) >= 2:
        return "list"

    return "paragraph"


def _infer_document_title(
    blocks: list[dict[str, Any]],
    pdf_metadata: dict[str, str] | None,
    fallback_title: str,
) -> str:
    meta_title = (pdf_metadata or {}).get("title", "").strip()
    if meta_title and len(meta_title) >= 3 and meta_title.lower() not in {"untitled", "document"}:
        return meta_title[:255]

    for block in blocks:
        if block.get("type") == "heading" and block.get("page") == 1 and block.get("level") == 1:
            candidate = str(block.get("text", "")).strip()
            if 3 <= len(candidate) <= 180:
                return candidate[:255]

    return fallback_title[:255]


def _build_raw_line_segments(pages: list[dict[str, Any]]) -> dict[int, list[str]]:
    """Keep original multi-line paragraph segments per page for conservative block typing."""
    segments_by_page: dict[int, list[str]] = {}
    for page in pages:
        page_num = int(page["page"])
        cleaned = clean_page_text(str(page.get("text", "")))
        parts = [seg.strip() for seg in re.split(r"\n{2,}", cleaned) if seg.strip()]
        segments_by_page.setdefault(page_num, []).extend(parts)
    return segments_by_page


def _normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _find_raw_segment(
    normalized_block_text: str,
    raw_segments: list[str],
    used_indices: set[int],
) -> str | None:
    for idx, seg in enumerate(raw_segments):
        if idx in used_indices:
            continue
        if _normalize_ws(seg) == normalized_block_text:
            used_indices.add(idx)
            return seg
    return None


def analyze_document_structure(
    pages: list[dict[str, Any]],
    *,
    fallback_title: str,
    pdf_metadata: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Detect structured blocks on top of `document_processing.detect_document_structure`.

    Preserves original heading/paragraph detection behavior and enriches block types
    conservatively with `list`, `code`, and `table` tags where clearly detectable.
    Line breaks from raw page segments are preserved for code, list, and table blocks.
    """
    raw_blocks = detect_document_structure(pages)
    segments_by_page = _build_raw_line_segments(pages)
    used_by_page: dict[int, set[int]] = {}
    enriched_blocks: list[dict[str, Any]] = []
    type_counts: dict[str, int] = {}
    has_tables = False
    has_ocr = False

    for index, block in enumerate(raw_blocks):
        b_type = block["type"]
        b_text = block["text"]
        if b_type == "paragraph":
            page_num = int(block["page"])
            raw_seg = _find_raw_segment(
                _normalize_ws(b_text),
                segments_by_page.get(page_num, []),
                used_by_page.setdefault(page_num, set()),
            )
            candidate_text = raw_seg if raw_seg is not None else b_text
            b_type = _classify_paragraph_block(candidate_text)
            if b_type in {"list", "code", "table"} and raw_seg is not None:
                b_text = raw_seg

        if b_type == "table":
            has_tables = True
        if block.get("source") == "ocr":
            has_ocr = True

        type_counts[b_type] = type_counts.get(b_type, 0) + 1
        enriched_blocks.append(
            {
                "block_index": index,
                "type": b_type,
                "text": b_text,
                "page": block["page"],
                "level": block.get("level"),
                "source": block.get("source"),
            }
        )

    title = _infer_document_title(enriched_blocks, pdf_metadata, fallback_title)
    headings = [b for b in enriched_blocks if b["type"] == "heading"]

    limitations = list(LAYOUT_LIMITATIONS)
    if has_ocr:
        limitations.append("One or more pages used OCR; minor character recognition errors may exist.")
    if has_tables:
        limitations.append("Detected table-like blocks are stored as linearized text rather than structured cells.")
    if not headings:
        limitations.append("No clear headings were detected; document content is grouped sequentially.")

    return {
        "title": title,
        "blocks": enriched_blocks,
        "section_count": len(headings),
        "block_type_counts": type_counts,
        "limitations": limitations,
    }


def build_section_tree(blocks: list[Any], total_pages: int) -> list[dict[str, Any]]:
    """Convert ordered blocks/ORM block objects into a nested section tree."""
    headings: list[dict[str, Any]] = []
    for block in blocks:
        b_type = block.block_type if hasattr(block, "block_type") else block["type"]
        if b_type != "heading":
            continue
        title = block.text if hasattr(block, "text") else block["text"]
        level = (block.heading_level if hasattr(block, "heading_level") else block.get("level")) or 1
        start_page = block.page_number if hasattr(block, "page_number") else block["page"]
        block_index = block.block_index if hasattr(block, "block_index") else block.get("block_index", 0)
        source = block.source if hasattr(block, "source") else block.get("source")

        headings.append(
            {
                "title": title,
                "level": int(level),
                "start_page": int(start_page),
                "end_page": max(int(start_page), int(total_pages or start_page)),
                "source": source,
                "block_index": int(block_index),
                "children": [],
            }
        )

    # Tighten end_page of each heading based on the next heading of equal or higher level.
    for i, node in enumerate(headings):
        for nxt in headings[i + 1 :]:
            if nxt["level"] <= node["level"]:
                node["end_page"] = max(node["start_page"], nxt["start_page"])
                break

    roots: list[dict[str, Any]] = []
    stack: list[dict[str, Any]] = []
    for node in headings:
        while stack and stack[-1]["level"] >= node["level"]:
            stack.pop()
        if stack:
            stack[-1]["children"].append(node)
        else:
            roots.append(node)
        stack.append(node)
    return roots
