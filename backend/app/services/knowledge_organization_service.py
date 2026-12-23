import re
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.document import Document, DocumentChunk
from app.models.knowledge import Chapter, Concept, SourceReference, Subject, Topic
from app.services.knowledge_provider import get_semantic_knowledge_provider

_TERM_DEF_RE = re.compile(r"^([A-Z][A-Za-z0-9 /\-]{2,60}):\s+(.{15,400})$")


def _normalize_label(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\s]+", " ", text.lower())
    return re.sub(r"\s+", " ", cleaned).strip() or "untitled"


def _find_chunk_for_block(
    chunks: list[DocumentChunk],
    *,
    page_number: int | None,
    snippet: str | None = None,
    section_title: str = "",
) -> DocumentChunk | None:
    if not chunks:
        return None
    if snippet:
        probe = re.sub(r"\s+", " ", snippet).strip()[:48]
        if probe:
            for chunk in chunks:
                compact = re.sub(r"\s+", " ", chunk.text)
                if probe in compact:
                    return chunk
    if section_title:
        for chunk in chunks:
            if any(section_title in s for s in (chunk.sections or [])):
                return chunk
    if page_number is not None:
        for chunk in chunks:
            if page_number in (chunk.source_pages or []):
                return chunk
    return chunks[0]


def _make_excerpt(text: str, limit: int = 320) -> str:
    compact = re.sub(r"\s+", " ", text).strip()
    if len(compact) <= limit:
        return compact
    return compact[: limit - 3].rstrip() + "..."


def _extract_explicit_definitions_from_blocks(
    section_blocks: list[dict[str, Any]],
    chunks: list[DocumentChunk],
    topic_title: str,
) -> list[dict[str, Any]]:
    """Conservatively capture explicit `Term: Definition` statements from a topic's own blocks.

    Anchoring to the topic's own blocks preserves exact section provenance even when a short
    document fits inside a single chunk. Does NOT invent definitions or merge similar terms.
    """
    found: list[dict[str, Any]] = []
    seen_per_topic: set[str] = set()
    noise_terms = {
        "note", "warning", "example", "tip", "date", "price",
        "total", "source", "figure", "table", "chapter", "section",
        "unit", "module",
    }

    for block in section_blocks:
        if block.get("type") not in {"paragraph", "list"}:
            continue
        page_num = int(block.get("page") or 1)
        source = block.get("source")
        for line in str(block.get("text", "")).splitlines():
            stripped = line.strip()
            match = _TERM_DEF_RE.match(stripped)
            if not match:
                continue
            term = match.group(1).strip()
            definition = match.group(2).strip()
            if term.lower() in noise_terms:
                continue
            norm = _normalize_label(term)
            if norm in seen_per_topic:
                continue
            seen_per_topic.add(norm)
            matched_chunk = _find_chunk_for_block(
                chunks,
                page_number=page_num,
                snippet=stripped,
                section_title=topic_title,
            )
            found.append(
                {
                    "name": term,
                    "normalized_name": norm,
                    "definition": definition,
                    "chunk": matched_chunk,
                    "page_number": page_num,
                    "excerpt": _make_excerpt(stripped),
                    "extraction_method": source or (matched_chunk.sources[0] if matched_chunk and matched_chunk.sources else None),
                }
            )
            if len(found) >= 12:
                return found
    return found


def organize_document_knowledge(
    db: Session,
    document: Document,
    *,
    blocks: list[dict[str, Any]],
    chunks: list[DocumentChunk],
    pdf_metadata: dict[str, str] | None,
    settings: Settings,
) -> dict[str, Any]:
    """Deterministically persist structural hierarchy and source provenance.

    Hierarchy:
        Document -> Subject -> Chapter (level 1) -> Topic (level 2+) -> Concept (structural anchor / explicit def)

    Guarantees:
    - Never fabricates summaries or AI concepts when AI is disabled.
    - Never merges uncertain concepts; flags normalized-name collisions as `is_duplicate_candidate=True`.
    - Links every Topic and Concept to real `SourceReference` rows pointing to `document_chunks`.
    """
    semantic_provider = get_semantic_knowledge_provider(settings)
    semantic_result = semantic_provider.extract_semantics(
        document_title=document.title,
        chunks=[
            {
                "id": str(c.id),
                "text": c.text,
                "source_pages": c.source_pages,
                "sections": c.sections,
            }
            for c in chunks
        ],
    )

    subject_name = (
        (pdf_metadata or {}).get("subject", "").strip()
        or document.title
        or "General Material"
    )[:200]

    subject = Subject(
        document_id=document.id,
        name=subject_name,
        normalized_name=_normalize_label(subject_name)[:200],
        description=None,  # Never fabricate descriptions without AI.
        order_index=0,
    )
    db.add(subject)
    db.flush()

    headings = [b for b in blocks if b["type"] == "heading"]
    chapters_created = 0
    topics_created = 0
    concepts_created = 0
    source_refs_created = 0
    seen_concept_names: dict[str, list[UUID]] = {}

    def _register_concept(
        *,
        topic: Topic,
        name: str,
        order_index: int,
        origin: str,
        definition: str | None,
        chunk: DocumentChunk | None,
        page_number: int,
        excerpt: str | None,
        extraction_method: str | None,
    ) -> None:
        nonlocal concepts_created, source_refs_created
        norm = _normalize_label(name)[:255]
        is_dup = norm in seen_concept_names

        concept = Concept(
            document_id=document.id,
            topic_id=topic.id,
            name=name[:255],
            normalized_name=norm,
            definition=definition,
            explanation=None,  # Reserved for Prompt 6 grounded AI generation.
            difficulty=2,
            confidence=0.9 if origin == "explicit_definition" else 0.65,
            order_index=order_index,
            has_conflict=False,
            is_duplicate_candidate=is_dup,
            learning_elements={
                "origin": origin,
                "semantic_status": semantic_result.status,
                "ai_generated": False,
            },
            conflict_notes=[],
        )
        db.add(concept)
        db.flush()
        concepts_created += 1

        if is_dup:
            # Mark prior concepts with same normalized name as candidates WITHOUT merging.
            for existing_id in seen_concept_names[norm]:
                existing_obj = db.get(Concept, existing_id)
                if existing_obj is not None:
                    existing_obj.is_duplicate_candidate = True
            seen_concept_names[norm].append(concept.id)
        else:
            seen_concept_names[norm] = [concept.id]

        if chunk is not None:
            db.add(
                SourceReference(
                    document_id=document.id,
                    chunk_id=chunk.id,
                    topic_id=topic.id,
                    concept_id=concept.id,
                    page_number=page_number,
                    excerpt=excerpt,
                    extraction_method=extraction_method,
                )
            )
            source_refs_created += 1

    # Group ordered blocks into Chapters (level 1) and Topics (level 2+), keeping body blocks attached.
    chapter_groups: list[dict[str, Any]] = []
    current_chapter: dict[str, Any] | None = None
    current_topic_entry: dict[str, Any] | None = None

    for block in blocks:
        if block["type"] == "heading":
            level = int(block.get("level") or 1)
            if level == 1 or current_chapter is None:
                current_chapter = {
                    "title": block["text"][:255],
                    "start_page": int(block["page"]),
                    "end_page": int(block["page"]),
                    "source": block.get("source"),
                    "body_blocks": [],
                    "subheadings": [],
                }
                chapter_groups.append(current_chapter)
                current_topic_entry = None
            else:
                current_topic_entry = {
                    "text": block["text"],
                    "page": int(block["page"]),
                    "source": block.get("source"),
                    "body_blocks": [],
                }
                current_chapter["subheadings"].append(current_topic_entry)
                current_chapter["end_page"] = max(current_chapter["end_page"], int(block["page"]))
        else:
            if current_chapter is None:
                current_chapter = {
                    "title": "Document Content",
                    "start_page": int(block["page"]),
                    "end_page": int(block["page"]),
                    "source": block.get("source"),
                    "body_blocks": [],
                    "subheadings": [],
                }
                chapter_groups.append(current_chapter)
            current_chapter["end_page"] = max(current_chapter["end_page"], int(block["page"]))
            if current_topic_entry is not None:
                current_topic_entry["body_blocks"].append(block)
            else:
                current_chapter["body_blocks"].append(block)

    # Documents with no detectable headings or blocks get one honest structural container.
    if not chapter_groups and chunks:
        all_pages = [p for c in chunks for p in (c.source_pages or [])]
        chapter_groups.append(
            {
                "title": "Document Content",
                "start_page": min(all_pages) if all_pages else 1,
                "end_page": max(all_pages) if all_pages else 1,
                "source": chunks[0].sources[0] if chunks[0].sources else None,
                "body_blocks": [],
                "subheadings": [],
            }
        )

    for c_idx, ch_data in enumerate(chapter_groups):
        chapter = Chapter(
            subject_id=subject.id,
            title=ch_data["title"],
            summary=None,  # Never fabricate chapter summaries.
            order_index=c_idx,
            start_page=ch_data["start_page"],
            end_page=ch_data["end_page"],
        )
        db.add(chapter)
        db.flush()
        chapters_created += 1

        topic_entries = ch_data["subheadings"] or [
            {
                "text": ch_data["title"],
                "page": ch_data["start_page"],
                "source": ch_data["source"],
                "body_blocks": ch_data["body_blocks"],
            }
        ]

        for t_idx, t_data in enumerate(topic_entries):
            t_title = str(t_data["text"])[:255]
            t_page = int(t_data["page"])
            topic_blocks = list(t_data.get("body_blocks", []))
            matched_chunk = _find_chunk_for_block(
                chunks,
                page_number=t_page,
                snippet=topic_blocks[0]["text"] if topic_blocks else t_title,
                section_title=t_title,
            )

            topic = Topic(
                chapter_id=chapter.id,
                title=t_title,
                summary=None,  # Never fabricate topic summaries.
                difficulty=2,
                order_index=t_idx,
            )
            db.add(topic)
            db.flush()
            topics_created += 1

            if matched_chunk is not None:
                db.add(
                    SourceReference(
                        document_id=document.id,
                        chunk_id=matched_chunk.id,
                        topic_id=topic.id,
                        concept_id=None,
                        page_number=t_page,
                        excerpt=_make_excerpt(topic_blocks[0]["text"] if topic_blocks else matched_chunk.text),
                        extraction_method=t_data.get("source") or (matched_chunk.sources[0] if matched_chunk.sources else None),
                    )
                )
                source_refs_created += 1

            # Explicit grounded `Term: Definition` lines from this topic's own blocks
            explicit_defs = _extract_explicit_definitions_from_blocks(topic_blocks, chunks, t_title)
            if explicit_defs:
                for d_idx, item in enumerate(explicit_defs):
                    _register_concept(
                        topic=topic,
                        name=item["name"],
                        order_index=d_idx,
                        origin="explicit_definition",
                        definition=item["definition"],
                        chunk=item["chunk"],
                        page_number=item["page_number"],
                        excerpt=item["excerpt"],
                        extraction_method=item["extraction_method"],
                    )
            else:
                # Structural anchor concept (clearly marked deterministic_structure + PENDING_AI)
                _register_concept(
                    topic=topic,
                    name=t_title,
                    order_index=0,
                    origin="structural_heading",
                    definition=None,
                    chunk=matched_chunk,
                    page_number=t_page,
                    excerpt=_make_excerpt(matched_chunk.text) if matched_chunk else None,
                    extraction_method=t_data.get("source") or (matched_chunk.sources[0] if matched_chunk and matched_chunk.sources else None),
                )

    db.flush()
    return {
        "semantic_status": semantic_result.status,
        "semantic_provider": semantic_result.provider,
        "semantic_message": semantic_result.message,
        "subjects": 1,
        "chapters": chapters_created,
        "topics": topics_created,
        "concepts": concepts_created,
        "source_references": source_refs_created,
    }
