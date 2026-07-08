from __future__ import annotations

from pathlib import Path

from docx import Document

from app.core.models import ReviewSummary


class ReportGenerator:
    def generate_docx(self, summary: ReviewSummary, output_path: Path) -> None:
        document = Document()
        document.add_heading("合同审查报告", level=1)
        document.add_heading("一、审查概览", level=2)
        document.add_paragraph(f"合同名称：{summary.contract_name}")
        document.add_paragraph(f"合同类别：{summary.category_name}")
        document.add_paragraph(f"总体风险等级：{self._risk_level_label(summary.overall_risk_level.value)}")
        document.add_paragraph(f"总体结论：{summary.overall_conclusion}")
        document.add_paragraph(f"命中标准风险点数：{summary.standard_risk_hits_count}")
        document.add_paragraph(f"信息不足项数：{summary.uncertain_items_count}")
        document.add_paragraph(f"新增风险提示数：{summary.additional_risk_count}")

        document.add_heading("二、逐项审查结果", level=2)

        for index, finding in enumerate(self._sorted_findings(summary.findings), start=1):
            document.add_heading(
                f"{index}. {finding.risk_point_name}（{self._risk_level_label(finding.risk_level.value)}）",
                level=2,
            )
            document.add_paragraph(f"审查状态：{self._status_label(finding.status.value)}")
            document.add_paragraph(f"问题描述：{finding.issue_description}")
            document.add_paragraph(f"原文内容：{finding.source_excerpt}")
            document.add_paragraph(f"审查依据：{finding.review_basis}")
            document.add_paragraph(f"修改建议：{finding.suggestion}")
            document.add_paragraph(f"修改示例：{finding.example_revision}")

        document.save(str(output_path))

    def _risk_level_label(self, value: str) -> str:
        return {
            "high": "高风险",
            "medium": "中风险",
            "low": "低风险",
        }.get(value, value)

    def _status_label(self, value: str) -> str:
        return {
            "hit": "命中风险",
            "partial": "条款不完整",
            "no_risk": "未见明显风险",
            "insufficient": "信息不足",
            "not_applicable": "不适用",
        }.get(value, value)

    def _sorted_findings(self, findings: list) -> list:
        risk_order = {
            "high": 0,
            "medium": 1,
            "low": 2,
        }
        status_order = {
            "hit": 0,
            "partial": 1,
            "insufficient": 2,
            "no_risk": 3,
            "not_applicable": 4,
        }
        return sorted(
            findings,
            key=lambda item: (
                status_order.get(item.status.value, 9),
                risk_order.get(item.risk_level.value, 9),
                item.risk_point_name,
            ),
        )
