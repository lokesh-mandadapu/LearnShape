import re
import unittest

from document_processing import (
    create_chunks,
    detect_document_structure,
    detect_heading,
)


class DocumentStructureTests(unittest.TestCase):
    def test_explicit_and_hierarchical_numbered_headings(self):
        pages = [
            {
                "page": 1,
                "text": (
                    "Chapter 1: Foundations\n"
                    "1.1 Key Ideas\n"
                    "Section 1.2 Applications\n"
                    "Unit 2\n"
                    "Module 3"
                ),
            }
        ]

        blocks = detect_document_structure(pages)
        headings = [block for block in blocks if block["type"] == "heading"]

        self.assertEqual(
            [block["text"] for block in headings],
            [
                "Chapter 1: Foundations",
                "1.1 Key Ideas",
                "Section 1.2 Applications",
                "Unit 2",
                "Module 3",
            ],
        )
        self.assertEqual(
            [block["level"] for block in headings],
            [1, 2, 2, 1, 1],
        )

    def test_contextual_unnumbered_heading(self):
        pages = [
            {
                "page": 1,
                "text": (
                    "ARTIFICIAL INTELLIGENCE\n\n"
                    "Artificial intelligence is a field of computer science "
                    "that studies how machines perform tasks."
                ),
            }
        ]

        blocks = detect_document_structure(pages)
        self.assertEqual(blocks[0]["type"], "heading")
        self.assertEqual(blocks[0]["text"], "ARTIFICIAL INTELLIGENCE")
        self.assertEqual(blocks[1]["type"], "paragraph")

    def test_unnumbered_heading_hierarchy_uses_available_context(self):
        pages = [
            {
                "page": 1,
                "text": (
                    "BIOLOGY AND LIFE\n\n"
                    "Biology is the scientific study of life and living "
                    "organisms, including their structure and behavior.\n\n"
                    "Cell Structure\n\n"
                    "Cells are the basic units of life and contain specialized "
                    "structures that perform important functions."
                ),
            }
        ]
        headings = [
            block
            for block in detect_document_structure(pages)
            if block["type"] == "heading"
        ]

        self.assertEqual(
            [(block["text"], block["level"]) for block in headings],
            [("BIOLOGY AND LIFE", 1), ("Cell Structure", 2)],
        )

    def test_product_names_labels_dates_and_ocr_noise_are_not_headings(self):
        content = (
            "Headphones\n\n"
            "Purchased: 12 Jan 2026\n\n"
            "Service\n\n"
            "05 Jul 2026\n\n"
            "SALE\n"
            "★\n"
            "Bluetooth 5.3\n"
            "Battery life: 30 hours"
        )
        blocks = detect_document_structure([{"page": 1, "text": content}])

        self.assertFalse(any(block["type"] == "heading" for block in blocks))
        self.assertEqual(len(create_chunks(blocks)), 1)
        combined = " ".join(block["text"] for block in blocks)
        for value in (
            "Headphones",
            "Purchased: 12 Jan 2026",
            "Service",
            "05 Jul 2026",
            "SALE",
            "★",
            "Bluetooth 5.3",
            "Battery life: 30 hours",
        ):
            self.assertIn(value, combined)

    def test_uppercase_paragraph_line_is_not_a_heading(self):
        blocks = detect_document_structure(
            [
                {
                    "page": 1,
                    "text": (
                        "The policy is important.\n"
                        "PAYMENT RECEIVED IN FULL\n"
                        "Please retain your receipt for your records."
                    ),
                }
            ]
        )
        self.assertFalse(any(block["type"] == "heading" for block in blocks))
        self.assertEqual(len(blocks), 1)

    def test_heading_detector_rejects_short_ambiguous_lines(self):
        for line in (
            "Headphones",
            "Purchased: 12 Jan 2026",
            "Service",
            "05 Jul 2026",
            "SALE",
            "★ ★ ★",
            "2. Headphones",
        ):
            with self.subTest(line=line):
                self.assertFalse(detect_heading(line))

    def test_paragraph_lines_are_grouped_without_losing_text(self):
        blocks = detect_document_structure(
            [
                {
                    "page": 1,
                    "text": (
                        "This paragraph begins on the first line\n"
                        "and continues on the second line.\n"
                        "A third line remains in the same paragraph."
                    ),
                }
            ]
        )
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0]["type"], "paragraph")
        self.assertEqual(
            blocks[0]["text"],
            "This paragraph begins on the first line and continues on the "
            "second line. A third line remains in the same paragraph.",
        )

    def test_page_and_extraction_source_are_preserved(self):
        pages = [
            {
                "page": 4,
                "text": "Chapter 2\nText extracted from a text PDF.",
                "extraction_method": "pymupdf",
            },
            {
                "page": 5,
                "text": "OCR output continues on the next page.",
                "extraction_method": "ocr",
            },
        ]
        blocks = detect_document_structure(pages)
        chunks = create_chunks(blocks, max_chars=200, overlap_chars=0)

        self.assertEqual([block["page"] for block in blocks], [4, 4, 5])
        self.assertEqual(blocks[0]["source"], "pymupdf")
        self.assertEqual(blocks[-1]["source"], "ocr")
        self.assertEqual(chunks[0]["source_pages"], [4, 5])
        self.assertEqual(set(chunks[0]["sources"]), {"pymupdf", "ocr"})

    def test_chunks_obey_limits_and_overlap_retains_page_references(self):
        blocks = [
            {
                "type": "paragraph",
                "text": f"Page one sentence {index}. " * 4,
                "page": 1,
                "source": "ocr",
            }
            for index in range(8)
        ]
        blocks.append(
            {
                "type": "paragraph",
                "text": "Page two contains additional connected material. " * 3,
                "page": 2,
                "source": "pymupdf",
            }
        )
        chunks = create_chunks(blocks, max_chars=120, overlap_chars=25)

        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk["text"]) <= 120 for chunk in chunks))
        self.assertTrue(all(chunk["source_pages"] for chunk in chunks))
        self.assertTrue(any(1 in chunk["source_pages"] for chunk in chunks))
        self.assertTrue(any(2 in chunk["source_pages"] for chunk in chunks))
        self.assertTrue(any(chunk.get("sources") for chunk in chunks))
        self.assertTrue(
            any(
                chunks[index - 1]["text"][-10:] in chunks[index]["text"]
                for index in range(1, len(chunks))
            )
        )

    def test_oversized_block_is_split_without_text_loss(self):
        text = "An oversized paragraph contains many related facts and details. " * 20
        blocks = [
            {
                "type": "paragraph",
                "text": text,
                "page": 9,
                "source": "ocr",
            }
        ]
        chunks = create_chunks(blocks, max_chars=73, overlap_chars=0)

        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk["text"]) <= 73 for chunk in chunks))
        reconstructed = re.sub(r"\s+", " ", " ".join(c["text"] for c in chunks))
        self.assertEqual(reconstructed, re.sub(r"\s+", " ", text))
        self.assertTrue(all(chunk["source_pages"] == [9] for chunk in chunks))

    def test_section_heading_is_not_repeated_as_overlap(self):
        blocks = [
            {
                "type": "heading",
                "text": "1.1 Methods",
                "level": 2,
                "page": 1,
            },
            {
                "type": "paragraph",
                "text": "A connected explanation of the method. " * 12,
                "page": 1,
            },
        ]
        chunks = create_chunks(blocks, max_chars=90, overlap_chars=20)

        self.assertGreater(len(chunks), 1)
        self.assertEqual(sum(chunk["text"].count("1.1 Methods") for chunk in chunks), 1)

    def test_chunking_does_not_drop_text_or_heading_context(self):
        pages = [
            {
                "page": 1,
                "text": (
                    "Chapter 1: Learning\n\n"
                    "The first paragraph explains a foundational concept in "
                    "enough detail to exercise splitting behavior. " * 3
                ),
            },
            {
                "page": 2,
                "text": (
                    "1.1 Applications\n\n"
                    "A second paragraph describes practical applications "
                    "across multiple subject areas."
                ),
            },
        ]
        blocks = detect_document_structure(pages)
        chunks = create_chunks(blocks, max_chars=115, overlap_chars=0)
        expected = " ".join(block["text"] for block in blocks)
        actual = " ".join(chunk["text"] for chunk in chunks)

        self.assertEqual(re.sub(r"\s+", " ", actual), re.sub(r"\s+", " ", expected))
        self.assertTrue(
            any("Chapter 1: Learning" in chunk["sections"] for chunk in chunks)
        )
        self.assertTrue(any("1.1 Applications" in chunk["text"] for chunk in chunks))
        self.assertTrue(all(chunk["source_pages"] for chunk in chunks))

    def test_invalid_chunk_limits_are_rejected(self):
        block = [{"type": "paragraph", "text": "Content", "page": 1}]
        with self.assertRaises(ValueError):
            create_chunks(block, max_chars=0)
        with self.assertRaises(ValueError):
            create_chunks(block, overlap_chars=-1)

    def test_blocks_without_page_numbers_are_rejected(self):
        with self.assertRaises(ValueError):
            create_chunks([{"type": "paragraph", "text": "Content"}])


if __name__ == "__main__":
    unittest.main()
