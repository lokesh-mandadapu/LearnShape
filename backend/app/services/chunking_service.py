from typing import Any

from document_processing import create_chunks


def build_intelligent_chunks(
    blocks: list[dict[str, Any]],
    *,
    max_chars: int = 1500,
    overlap_chars: int = 200,
    min_chars: int = 120,
) -> list[dict[str, Any]]:
    """Build ordered, provenance-preserving chunks on top of `document_processing.create_chunks`.

    Refinements:
    - Avoids leaving excessively small trailing chunks when they share the same section context
      and fit safely within `max_chars`.
    - Assigns sequential `chunk_index` while keeping `source_pages`, `sections`, and `sources`.
    """
    raw_chunks = create_chunks(
        blocks,
        max_chars=max_chars,
        overlap_chars=overlap_chars,
    )

    if not raw_chunks:
        return []

    merged: list[dict[str, Any]] = []
    for chunk in raw_chunks:
        text = chunk["text"].strip()
        if not text:
            continue

        if (
            merged
            and len(text) < min_chars
            and merged[-1].get("sections") == chunk.get("sections")
            and len(merged[-1]["text"]) + 2 + len(text) <= max_chars
        ):
            prev = merged[-1]
            prev["text"] = f"{prev['text']}\n\n{text}"
            prev["source_pages"] = sorted(
                set(prev.get("source_pages", [])) | set(chunk.get("source_pages", []))
            )
            combined_sources = list(
                dict.fromkeys(list(prev.get("sources", [])) + list(chunk.get("sources", [])))
            )
            if combined_sources:
                prev["sources"] = combined_sources
            continue

        merged.append(
            {
                "text": text,
                "source_pages": list(chunk.get("source_pages", [])),
                "sections": list(chunk.get("sections", [])),
                "sources": list(chunk.get("sources", [])),
            }
        )

    return [
        {
            "chunk_index": index,
            "text": item["text"],
            "char_count": len(item["text"]),
            "source_pages": item["source_pages"],
            "sections": item["sections"],
            "sources": item["sources"],
        }
        for index, item in enumerate(merged)
    ]
