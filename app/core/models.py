from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class RiskLevel(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class ReviewStatus(str, Enum):
    HIT = "hit"
    PARTIAL = "partial"
    NO_RISK = "no_risk"
    INSUFFICIENT = "insufficient"
    NOT_APPLICABLE = "not_applicable"


@dataclass
class Anchor:
    anchor_id: str
    section_label: str | None = None
    paragraph_index: int | None = None
    table_index: int | None = None
    cell_index: int | None = None


@dataclass
class ParagraphNode:
    text: str
    anchor: Anchor
    heading_level: int | None = None


@dataclass
class TableCellNode:
    text: str
    anchor: Anchor


@dataclass
class TableRowNode:
    cells: list[TableCellNode]


@dataclass
class TableNode:
    rows: list[TableRowNode]
    anchor: Anchor


@dataclass
class SectionNode:
    section_id: str
    heading_text: str
    heading_number: str | None = None
    heading_level: int = 1
    text: str = ""
    section_path: list[str] = field(default_factory=list)
    anchor_refs: list[str] = field(default_factory=list)


@dataclass
class ContractDocument:
    file_name: str
    paragraphs: list[ParagraphNode] = field(default_factory=list)
    tables: list[TableNode] = field(default_factory=list)
    sections: list[SectionNode] = field(default_factory=list)


@dataclass
class CategoryCandidate:
    category_id: str
    category_name: str
    reason: str


@dataclass
class ClassificationResult:
    category_id: str
    category_name: str
    reason: str
    confidence: float
    candidates: list[CategoryCandidate] = field(default_factory=list)


@dataclass
class RiskFinding:
    risk_point_name: str
    risk_level: RiskLevel
    status: ReviewStatus
    issue_description: str
    source_excerpt: str
    review_basis: str
    suggestion: str
    example_revision: str
    is_standard_risk: bool
    review_basis_summary: str
    anchor_refs: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class ReviewSummary:
    contract_name: str
    category_id: str
    category_name: str
    overall_risk_level: RiskLevel
    overall_conclusion: str
    findings: list[RiskFinding] = field(default_factory=list)
    uncertain_items_count: int = 0
    additional_risk_count: int = 0
    standard_risk_hits_count: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)
