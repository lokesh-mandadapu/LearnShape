import re
from typing import Any

_EXPLICIT_HEADING = re.compile(
    r"^(chapter|unit|module|section)\s+(\d+(?:\.\d+)*)\b", re.IGNORECASE
)
_NUMBERED_HEADING = re.compile(r"^(\d+(?:\.\d+)+(?:[.)])?|\d+[.)])\s+\S")
_DATE_OR_LABEL = re.compile(
    r"^(?:"
    r"\d{1,2}[/-]\d{1,2}[/-]\d{2,4}"
    r"|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}"
    r"|[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}"
    r"|(?:purchased|purchase date|price|service|date|sku|model|brand|"
    r"category|quantity|total)\s*[:\-]"
    r")",
    re.IGNORECASE,
)


def clean_page_text(text: str) -> str:
    text = text.replace("\x00", "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _is_date_or_label(line: str) -> bool:
    return bool(_DATE_OR_LABEL.match(line.strip()))


def detect_heading(line: str) -> bool:
    line = line.strip()
    if not line or len(line) > 100 or not any(char.isalnum() for char in line):
        return False
    if _is_date_or_label(line):
        return False
    if _EXPLICIT_HEADING.match(line):
        return True
    match = _NUMBERED_HEADING.match(line)
    if not match:
        return False

    number = match.group(1).rstrip(".)")
    if "." not in number and len(line.split()) < 3:
        return False
    return True


def get_heading_level(line: str) -> int:
    match = _EXPLICIT_HEADING.match(line.strip())
    if match:
        return match.group(2).count(".") + 1

    match = _NUMBERED_HEADING.match(line.strip())
    if match:
        number = match.group(1).rstrip(".)")
        return number.count(".") + 1

    return 1


def _looks_like_unnumbered_heading(
    lines: list[str], index: int, substantive_line: str
) -> bool:
    line = lines[index].strip()
    words = re.findall(r"[A-Za-z][A-Za-z'-]*", line)
    if len(line) < 12 or len(line) > 80 or len(words) < 2 or _is_date_or_label(line):
        return False

    if not (line.istitle() or line.isupper()):
        return False

    following_words = substantive_line.split()
    return len(substantive_line) >= 40 and len(following_words) >= 7


def detect_document_structure(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    blocks = []
    unnumbered_top_level = False

    for page in pages:
        page_number = page["page"]
        source = page.get("source") or page.get("extraction_method")
        lines = clean_page_text(page["text"]).split("\n")
        paragraph = []

        def save_paragraph() -> None:
            if paragraph:
                block = {
                    "type": "paragraph",
                    "text": " ".join(paragraph),
                    "page": page_number,
                }
                if source is not None:
                    block["source"] = source
                blocks.append(block)
                paragraph.clear()

        for index, raw_line in enumerate(lines):
            line = raw_line.strip()
            if not line:
                save_paragraph()
                continue

            explicit_heading = detect_heading(line)
            heading = explicit_heading
            if not heading and index == 0:
                next_content = next(
                    (
                        candidate.strip()
                        for candidate in lines[index + 1 :]
                        if candidate.strip()
                    ),
                    "",
                )
                heading = _looks_like_unnumbered_heading(lines, index, next_content)

            if not heading and index > 0 and not lines[index - 1].strip():
                next_content = next(
                    (
                        candidate.strip()
                        for candidate in lines[index + 1 :]
                        if candidate.strip()
                    ),
                    "",
                )
                heading = _looks_like_unnumbered_heading(lines, index, next_content)

            if heading:
                save_paragraph()
                if explicit_heading:
                    level = get_heading_level(line)
                    unnumbered_top_level = False
                elif line.isupper():
                    level = 1
                    unnumbered_top_level = True
                else:
                    level = 2 if unnumbered_top_level else 1
                block = {
                    "type": "heading",
                    "text": line,
                    "level": level,
                    "page": page_number,
                }
                if source is not None:
                    block["source"] = source
                blocks.append(block)
            else:
                paragraph.append(line)

        save_paragraph()

    return blocks


def _split_block(block: dict[str, Any], max_chars: int) -> list[dict[str, Any]]:
    text = block["text"]
    if len(text) <= max_chars:
        return [block]

    pieces = []
    start = 0
    while start < len(text):
        end = min(start + max_chars, len(text))
        if end < len(text):
            whitespace = text.rfind(" ", start, end)
            if whitespace > start:
                end = whitespace + 1
        pieces.append({**block, "text": text[start:end]})
        start = end
    return pieces


def _render_blocks(blocks: list[tuple[dict[str, Any], bool]]) -> str:
    return "\n\n".join(block["text"] for block, _ in blocks)


def _get_overlap(
    blocks: list[tuple[dict[str, Any], bool]], overlap_chars: int
) -> list[tuple[dict[str, Any], bool]]:
    if overlap_chars == 0:
        return []

    overlap = []
    remaining = overlap_chars
    for block, _ in reversed(blocks):
        if block["type"] != "paragraph":
            continue
        text = block["text"]
        take = min(len(text), remaining)
        if take:
            overlap.insert(0, ({**block, "text": text[-take:]}, True))
            remaining -= take
        if remaining == 0:
            break

    while overlap and len(_render_blocks(overlap)) > overlap_chars:
        first, _ = overlap[0]
        excess = len(_render_blocks(overlap)) - overlap_chars
        if len(first["text"]) <= excess:
            overlap.pop(0)
        else:
            overlap[0] = ({**first, "text": first["text"][excess:]}, True)
    return overlap


def create_chunks(
    blocks: list[dict[str, Any]], max_chars: int = 1500, overlap_chars: int = 200
) -> list[dict[str, Any]]:
    if max_chars <= 0:
        raise ValueError("max_chars must be greater than zero")
    if overlap_chars < 0:
        raise ValueError("overlap_chars must not be negative")
    overlap_chars = min(overlap_chars, max_chars - 1)

    chunks = []
    current: list[tuple[dict[str, Any], bool]] = []
    current_sections = []
    section_path = []

    def save_chunk() -> None:
        nonlocal current, current_sections
        if not current:
            return

        chunk_blocks = [block for block, _ in current]
        chunk = {
            "text": _render_blocks(current),
            "source_pages": sorted({block["page"] for block in chunk_blocks}),
            "sections": current_sections.copy(),
        }
        sources = list(
            dict.fromkeys(
                block["source"]
                for block in chunk_blocks
                if block.get("source") is not None
            )
        )
        if sources:
            chunk["sources"] = sources
        chunks.append(chunk)
        current = []
        current_sections = []

    for block in blocks:
        if "page" not in block or block["page"] is None:
            raise ValueError("Every block must have a valid page number")

        if block["type"] == "heading":
            level = block["level"]
            section_path[:] = section_path[: level - 1]
            section_path.append(block["text"])

        for piece in _split_block(block, max_chars):
            candidate = current + [(piece, False)]
            if current and len(_render_blocks(candidate)) > max_chars:
                previous = current[:]
                previous_sections = current_sections.copy()
                save_chunk()
                current = _get_overlap(previous, overlap_chars)
                current_sections = previous_sections if current else section_path.copy()

                while (
                    current
                    and len(_render_blocks(current + [(piece, False)])) > max_chars
                ):
                    current.pop(0)
                if not current:
                    current_sections = section_path.copy()

            if not current:
                current_sections = section_path.copy()
            current.append((piece, False))

    save_chunk()
    return chunks
