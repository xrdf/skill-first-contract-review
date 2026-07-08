from __future__ import annotations

import re
from pathlib import Path

from docx import Document

from app.core.models import (
    Anchor,
    ContractDocument,
    ParagraphNode,
    SectionNode,
    TableCellNode,
    TableNode,
    TableRowNode,
)


class ContractParser:
    NUMBERED_HEADING_PATTERNS = [
        (re.compile(r"^(第[一二三四五六七八九十百千零〇]+章)\s*(.*)$"), 1),
        (re.compile(r"^(第[一二三四五六七八九十百千零〇]+节)\s*(.*)$"), 2),
        (re.compile(r"^(第[一二三四五六七八九十百千零〇]+条)\s*(.*)$"), 3),
        (re.compile(r"^([一二三四五六七八九十百千零〇]+[、.])\s*(.+)$"), 1),
        (re.compile(r"^([（(][一二三四五六七八九十百千零〇]+[)）])\s*(.+)$"), 2),
        (re.compile(r"^(\d+[、.])(?!\d)\s*(.+)$"), 2),
        (re.compile(r"^([（(]\d+[)）])\s*(.+)$"), 3),
    ]
    CLAUSE_PATTERN = re.compile(r"^(\d+(?:\.\d+){1,5})\s*(.+)$")
    STYLE_HEADING_PATTERN = re.compile(r"(?:Heading|标题)\s*([1-9]\d*)", re.IGNORECASE)
    SENTENCE_ENDING_PATTERN = re.compile(r"[。；！？]$")
    EXCLUDED_SHORT_HEADINGS = {"（以下无正文）", "以下无正文"}

    def parse(self, file_path: Path) -> ContractDocument:
        document = Document(str(file_path))
        parsed = ContractDocument(file_name=file_path.name)
        current_section: SectionNode | None = None
        heading_stack: list[tuple[int, str]] = []

        for index, paragraph in enumerate(document.paragraphs):
            text = paragraph.text.strip()
            if not text:
                continue
            style_name = getattr(getattr(paragraph, "style", None), "name", "") or ""
            heading = self._match_heading(text, style_name)
            section_label = current_section.heading_text if current_section else None
            if heading:
                heading_level, heading_number, heading_text = heading
                heading_stack = [item for item in heading_stack if item[0] < heading_level]
                heading_stack.append((heading_level, heading_text))
                current_section = SectionNode(
                    section_id=f"s-{len(parsed.sections)}",
                    heading_text=heading_text,
                    heading_number=heading_number,
                    heading_level=heading_level,
                    text=text,
                    section_path=[item[1] for item in heading_stack],
                    anchor_refs=[f"p-{index}"],
                )
                parsed.sections.append(current_section)
                section_label = heading_text
            elif current_section is None:
                current_section = SectionNode(
                    section_id="s-0",
                    heading_text="前言",
                    heading_number=None,
                    heading_level=0,
                    text=text,
                    section_path=["前言"],
                    anchor_refs=[f"p-{index}"],
                )
                parsed.sections.append(current_section)
                section_label = current_section.heading_text
            else:
                current_section.text = f"{current_section.text}\n{text}".strip()
                current_section.anchor_refs.append(f"p-{index}")

            parsed.paragraphs.append(
                ParagraphNode(
                    text=text,
                    anchor=Anchor(
                        anchor_id=f"p-{index}",
                        paragraph_index=index,
                        section_label=section_label,
                    ),
                    heading_level=heading[0] if heading else (current_section.heading_level if current_section else None),
                )
            )

        for table_index, table in enumerate(document.tables):
            rows: list[TableRowNode] = []
            for row_index, row in enumerate(table.rows):
                cells: list[TableCellNode] = []
                for cell_index, cell in enumerate(row.cells):
                    cells.append(
                        TableCellNode(
                            text=cell.text.strip(),
                            anchor=Anchor(
                                anchor_id=f"t-{table_index}-r-{row_index}-c-{cell_index}",
                                table_index=table_index,
                                cell_index=cell_index,
                                section_label=current_section.heading_text if current_section else None,
                            ),
                        )
                    )
                rows.append(TableRowNode(cells=cells))
            parsed.tables.append(
                TableNode(
                    rows=rows,
                    anchor=Anchor(anchor_id=f"t-{table_index}", table_index=table_index),
                )
            )

        return parsed

    def _match_heading(self, text: str, style_name: str = "") -> tuple[int, str | None, str] | None:
        numbered_heading = self._match_numbered_heading(text)
        style_level = self._extract_style_heading_level(style_name)

        if numbered_heading:
            heading_level, heading_number, heading_text = numbered_heading
            if style_level is not None and self._looks_like_heading(text):
                heading_level = min(heading_level, style_level)
            return heading_level, heading_number, heading_text

        if style_level is not None and self._looks_like_heading(text):
            return style_level, None, text

        if self._looks_like_short_heading(text):
            return 1, None, text

        return None

    def _match_numbered_heading(self, text: str) -> tuple[int, str | None, str] | None:
        for pattern, level in self.NUMBERED_HEADING_PATTERNS:
            match = pattern.match(text)
            if match:
                heading_number = match.group(1).strip()
                heading_text = (match.group(2) or "").strip() or heading_number
                return level, heading_number, heading_text

        clause_match = self.CLAUSE_PATTERN.match(text)
        if clause_match:
            heading_number = clause_match.group(1).strip()
            heading_text = clause_match.group(2).strip() or heading_number
            return heading_number.count(".") + 1, heading_number, heading_text

        return None

    def _extract_style_heading_level(self, style_name: str) -> int | None:
        if not style_name:
            return None
        match = self.STYLE_HEADING_PATTERN.search(style_name)
        if not match:
            return None
        return max(1, int(match.group(1)))

    def _looks_like_heading(self, text: str) -> bool:
        text = text.strip()
        if not text or text in self.EXCLUDED_SHORT_HEADINGS:
            return False
        if len(text) > 50:
            return False
        if "：" in text or ":" in text:
            return False
        if self.SENTENCE_ENDING_PATTERN.search(text):
            return False
        return True

    def _looks_like_short_heading(self, text: str) -> bool:
        text = text.strip()
        if not self._looks_like_heading(text):
            return False
        if len(text) > 24:
            return False
        if re.search(r"[，,；;]", text):
            return False
        if re.search(r"^(甲方|乙方|联系人|联系方式|地址|法定代表人)", text):
            return False
        return True
