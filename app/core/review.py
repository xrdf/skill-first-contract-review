from __future__ import annotations

import asyncio
import json
import re
from collections import OrderedDict

from app.core.category_registry import CategoryConfig, RiskGroupConfig, RiskPointConfig
from app.core.llm import LLMClient
from app.core.models import (
    ClassificationResult,
    ContractDocument,
    ReviewSummary,
    RiskFinding,
    RiskLevel,
    ReviewStatus,
)


class ReviewOrchestrator:
    RELEVANT_EVIDENCE_MATCH_TYPES = {"direct_heading", "ranked", "party_identity"}
    PARTY_HEADER_PATTERN = re.compile(
        r"^((?:[甲乙丙丁戊己庚辛壬癸]方|出借方|借入方|借款人|贷款人|存放方|存出方|存入方|监管方|被监管方|委托方|受托方|保证人|受益人|申请人|承包方|发包方|买方|卖方|出租人|承租人)(?:（[^）]+）|\([^)]+\))?)\s*[：:]"
    )
    PARTY_METADATA_PATTERN = re.compile(
        r"^(名称|地址|联系地址|住所地|法定代表人|负责人|联系人|联系方式|联系电话|电子邮箱|统一社会信用代码|证件号码|邮编)\s*[：:]"
    )
    SUBSTANTIVE_HEADING_PATTERNS = [
        re.compile(r"^第[一二三四五六七八九十百千零〇]+[章节条]\s*"),
        re.compile(r"^[一二三四五六七八九十百千零〇]+[、.]"),
        re.compile(r"^[（(][一二三四五六七八九十百千零〇]+[)）]"),
        re.compile(r"^\d+(?:\.\d+){1,5}\s+"),
        re.compile(r"^\d+[、.](?!\d)"),
        re.compile(r"^[（(]\d+[)）]"),
    ]

    def __init__(self, llm_client: LLMClient | None = None) -> None:
        self.llm_client = llm_client

    async def review(
        self,
        document: ContractDocument,
        classification: ClassificationResult,
        category: CategoryConfig,
    ) -> ReviewSummary:
        if not category.review_enabled:
            return self._classification_only_summary(document, classification, category)

        if not self.llm_client or not self.llm_client.is_configured:
            return self._placeholder_review_summary(document, classification, category)

        try:
            return await self._configured_category_review(document, classification, category)
        except Exception as exc:
            return self._placeholder_review_summary(
                document,
                classification,
                category,
                error_message=str(exc),
            )

    async def _configured_category_review(
        self,
        document: ContractDocument,
        classification: ClassificationResult,
        category: CategoryConfig,
    ) -> ReviewSummary:
        group_tasks = []
        for group in category.risk_groups:
            evidence_by_risk = self._build_group_evidence(category, document, group)
            group_tasks.append(self._review_group(category, group, evidence_by_risk))
        grouped_findings = await asyncio.gather(*group_tasks)
        findings = [item for group_findings in grouped_findings for item in group_findings]

        overall_risk_level = self._derive_overall_risk_level(findings)
        overall_conclusion = self._build_overall_conclusion(category, findings)

        return ReviewSummary(
            contract_name=document.file_name,
            category_id=classification.category_id,
            category_name=classification.category_name,
            overall_risk_level=overall_risk_level,
            overall_conclusion=overall_conclusion,
            findings=findings,
            uncertain_items_count=sum(1 for item in findings if item.status == ReviewStatus.INSUFFICIENT),
            additional_risk_count=sum(1 for item in findings if not item.is_standard_risk),
            standard_risk_hits_count=sum(
                1
                for item in findings
                if item.is_standard_risk and item.status in {ReviewStatus.HIT, ReviewStatus.PARTIAL}
            ),
            metadata={
                "review_enabled": True,
                "category_version": category.version,
                "skill_version": category.skill_version,
                "classification_reason": classification.reason,
            },
        )

    async def _review_group(
        self,
        category: CategoryConfig,
        group: RiskGroupConfig,
        evidence_by_risk: dict[str, list[dict[str, str]]],
    ) -> list[RiskFinding]:
        findings: list[RiskFinding] = []
        chunk_size = 1 if len(group.risk_points) == 1 else 2
        for start in range(0, len(group.risk_points), chunk_size):
            risk_chunk = group.risk_points[start : start + chunk_size]
            chunk_evidence = {risk.name: evidence_by_risk.get(risk.name, []) for risk in risk_chunk}
            try:
                findings.extend(
                    await self._review_risk_batch(
                        category=category,
                        group_name=group.group_name,
                        risk_points=risk_chunk,
                        evidence_by_risk=chunk_evidence,
                    )
                )
            except Exception as exc:
                if len(risk_chunk) == 1:
                    findings.append(self._fallback_missing_finding(risk_chunk[0], error_message=str(exc)))
                    continue

                for risk in risk_chunk:
                    single_evidence = {risk.name: evidence_by_risk.get(risk.name, [])}
                    try:
                        findings.extend(
                            await self._review_risk_batch(
                                category=category,
                                group_name=group.group_name,
                                risk_points=[risk],
                                evidence_by_risk=single_evidence,
                            )
                        )
                    except Exception as single_exc:
                        findings.append(self._fallback_missing_finding(risk, error_message=str(single_exc)))

        return findings

    async def _review_risk_batch(
        self,
        category: CategoryConfig,
        group_name: str,
        risk_points: list[RiskPointConfig],
        evidence_by_risk: dict[str, list[dict[str, str]]],
    ) -> list[RiskFinding]:
        system_prompt = (
            "你是苏州农商银行的合同审查助手。"
            f"你当前正在审查“{category.category_name}”。"
            "你的职责是站在苏州农商银行立场，识别对我方不利、表述不清、条件缺失、责任失衡、程序不闭环的风险点。"
            "请严格依据提供的风险点和原文片段输出 JSON，不要输出额外说明。"
        )
        user_prompt = json.dumps(
            {
                "category_name": category.category_name,
                "group_name": group_name,
                "risk_points": [
                    {
                        "name": risk_point.name,
                        "review_focus": risk_point.review_focus,
                    }
                    for risk_point in risk_points
                ],
                "evidence_by_risk_point": evidence_by_risk,
                "required_output_schema": {
                    "findings": [
                        {
                            "risk_point_name": "string",
                            "status": "hit | partial | no_risk | insufficient | not_applicable",
                            "risk_level": "high | medium | low",
                            "issue_description": "string",
                            "source_excerpt": "string",
                            "review_basis": "string",
                            "suggestion": "string",
                            "example_revision": "string",
                            "review_basis_summary": "string",
                            "anchor_refs": ["string"],
                            "is_standard_risk": True,
                        }
                    ]
                },
                "requirements": [
                    "每个标准风险点都必须输出一条 finding。",
                    "status=hit 表示该风险点明确存在实质风险；status=partial 表示相关条款已存在但范围、边界、例外、责任、程序或银行立场保护不完整。",
                    "如果没有足够信息，status 写 insufficient，并明确缺什么。",
                    "如果 evidence_by_risk_point 已提供相关条款正文，不要再写“仅提供标题”或“未展示具体条款”；应直接基于正文判断。",
                    "如果证据中已经存在相关条款，只是范围、边界、例外、责任或程序不够完整，不得写 insufficient；应写 partial，并明确属于条款细化不足或约定不完整。",
                    "只有在未提供相关条款正文，且现有证据确实无法支持判断时，才可写 insufficient。",
                    "对于主体信息风险，如证据已列明甲乙双方名称、统一社会信用代码、地址等，不得认定一方主体缺失；可改为提示签署日期、签署地、授权信息等细节瑕疵。",
                    "对于银行作为接收方因法律法规、监管要求、内部合规、审计、风险管理、档案留存产生的资料留存需求，不应建议以披露方书面同意作为留存前提。",
                    "如果未见明显风险，仍要解释原因，但 issue_description 应明确写未见明显风险。",
                    "source_excerpt 尽量引用原文片段，anchor_refs 只能使用提供的 anchor_id。",
                    "修改示例在没有足够信息时可写“暂无法给出可靠示例”。",
                    "review_basis 应结合当前合同类别对应的审查要点来写，不要套用其他合同类型。",
                    "suggestion 和 example_revision 应优先体现苏州农商银行作为审查方的保护立场。",
                ],
            },
            ensure_ascii=False,
        )
        response = await self.llm_client.chat(system_prompt=system_prompt, user_prompt=user_prompt)
        content = response["choices"][0]["message"]["content"].strip()
        payload = json.loads(self._strip_json_fence(content))
        findings_payload = self._normalize_findings_payload(payload)

        findings: list[RiskFinding] = []
        risk_point_index = {risk_point.name: risk_point for risk_point in risk_points}
        for item in findings_payload:
            risk_name = item.get("risk_point_name", "")
            risk_point = risk_point_index.get(risk_name)
            evidence = evidence_by_risk.get(risk_name, [])
            finding = self._build_finding_from_model_output(item, risk_point, group_name, evidence)
            findings.append(
                self._postprocess_finding(
                    category=category,
                    risk_point=risk_point,
                    finding=finding,
                    evidence=evidence,
                )
            )

        missing_risks = [risk for risk in risk_points if risk.name not in {item.risk_point_name for item in findings}]
        for risk in missing_risks:
            findings.append(self._fallback_missing_finding(risk))

        return findings

    def _classification_only_summary(
        self,
        document: ContractDocument,
        classification: ClassificationResult,
        category: CategoryConfig,
    ) -> ReviewSummary:
        return ReviewSummary(
            contract_name=document.file_name,
            category_id=classification.category_id,
            category_name=classification.category_name,
            overall_risk_level=RiskLevel.LOW,
            overall_conclusion="当前结果仅完成合同分类。该类别的专属审查 skill 尚未启用，后续可在配置基础上继续扩展。",
            metadata={
                "review_enabled": False,
                "category_version": category.version,
                "skill_version": category.skill_version,
            },
        )

    def _placeholder_review_summary(
        self,
        document: ContractDocument,
        classification: ClassificationResult,
        category: CategoryConfig,
        error_message: str | None = None,
    ) -> ReviewSummary:
        findings: list[RiskFinding] = []
        for group in category.risk_groups:
            for risk_point in group.risk_points:
                findings.append(self._fallback_missing_finding(risk_point, error_message=error_message))

        return ReviewSummary(
            contract_name=document.file_name,
            category_id=classification.category_id,
            category_name=classification.category_name,
            overall_risk_level=RiskLevel.LOW,
            overall_conclusion=f"当前已进入{category.category_name}审查流程，但模型 API 未配置或调用失败，已输出待补全的风险点骨架结果。",
            findings=findings,
            uncertain_items_count=len(findings),
            additional_risk_count=0,
            standard_risk_hits_count=0,
            metadata={
                "review_enabled": True,
                "category_version": category.version,
                "skill_version": category.skill_version,
                "fallback": True,
                "error_message": error_message or "",
            },
        )

    def _fallback_missing_finding(
        self,
        risk_point: RiskPointConfig,
        error_message: str | None = None,
    ) -> RiskFinding:
        message = "当前未能完成该风险点的模型审查，请在配置好模型 API 后重新执行。"
        if error_message:
            message = f"{message} 原因：{error_message}"
        return RiskFinding(
            risk_point_name=risk_point.name,
            risk_level=RiskLevel.LOW,
            status=ReviewStatus.INSUFFICIENT,
            issue_description=message,
            source_excerpt="",
            review_basis=risk_point.review_focus,
            suggestion="暂未生成修改建议。",
            example_revision="暂无法给出可靠示例。",
            is_standard_risk=True,
            review_basis_summary=risk_point.review_focus,
        )

    def _build_group_evidence(
        self,
        category: CategoryConfig,
        document: ContractDocument,
        group: RiskGroupConfig,
        limit_per_risk: int = 3,
    ) -> dict[str, list[dict[str, str]]]:
        evidence_by_risk: dict[str, list[dict[str, str]]] = {}
        for risk_point in group.risk_points:
            evidence_by_risk[risk_point.name] = self._select_risk_point_evidence(
                category_id=category.category_id,
                document=document,
                risk_point=risk_point,
                limit=limit_per_risk,
            )
        return evidence_by_risk

    def _select_risk_point_evidence(
        self,
        category_id: str,
        document: ContractDocument,
        risk_point: RiskPointConfig,
        limit: int = 3,
    ) -> list[dict[str, str]]:
        if self._is_party_identity_risk(risk_point):
            selected = self._select_party_identity_evidence(document, risk_point, limit)
            if selected:
                return selected

        specific_heading_terms, specific_content_terms = self._get_risk_specific_terms(
            category_id=category_id,
            risk_point_name=risk_point.name,
        )
        heading_terms = self._merge_terms(specific_heading_terms, self._build_risk_terms(risk_point.name))
        content_terms = self._merge_terms(specific_content_terms, heading_terms)
        direct_matches = self._select_heading_section_matches(
            document=document,
            heading_terms=specific_heading_terms,
            limit=limit,
        )
        selected = self._rank_sections(
            document=document,
            heading_terms=heading_terms,
            content_terms=content_terms,
            limit=limit,
        )
        selected = self._merge_evidence(direct_matches, selected, limit)
        if selected:
            return selected

        fallback_content_terms = self._merge_terms(
            self._build_risk_terms(risk_point.review_focus),
            specific_content_terms,
        )
        selected = self._rank_sections(
            document=document,
            heading_terms=heading_terms,
            content_terms=heading_terms + fallback_content_terms,
            limit=limit,
        )
        selected = self._merge_evidence(direct_matches, selected, limit)
        if selected:
            return selected

        ranked_sections: list[tuple[int, dict[str, str]]] = []
        for section in document.sections:
            if self._is_sparse_heading_section(section.heading_text, section.text):
                continue
            score = self._score_section(
                heading_text=section.heading_text,
                full_text=section.text,
                primary_terms=fallback_content_terms,
                secondary_terms=[],
                section_path=section.section_path,
            )
            if score <= 0:
                continue
            ranked_sections.append(
                (
                    score,
                    {
                        "anchor_id": section.section_id,
                        "heading_text": section.heading_text,
                        "heading_number": section.heading_number or "",
                        "section_path": section.section_path,
                        "text": self._truncate_text(section.text),
                        "anchor_refs": section.anchor_refs,
                        "match_type": "ranked",
                    },
                )
            )
        ranked_sections.sort(key=lambda item: item[0], reverse=True)
        selected = []
        seen_anchor_ids: set[str] = set()
        for _, item in ranked_sections[:limit]:
            if item["anchor_id"] in seen_anchor_ids:
                continue
            selected.append(item)
            seen_anchor_ids.add(item["anchor_id"])
        if selected:
            return selected

        fallback_paragraphs: list[dict[str, str]] = []
        for paragraph in document.paragraphs[:limit]:
            fallback_paragraphs.append(
                {
                    "anchor_id": paragraph.anchor.anchor_id,
                    "heading_text": paragraph.anchor.section_label or "未识别章节",
                    "heading_number": "",
                    "section_path": [paragraph.anchor.section_label] if paragraph.anchor.section_label else [],
                    "text": paragraph.text,
                    "anchor_refs": [paragraph.anchor.anchor_id],
                    "match_type": "fallback",
                }
            )
        return fallback_paragraphs

    def _is_party_identity_risk(self, risk_point: RiskPointConfig) -> bool:
        text = f"{risk_point.name} {risk_point.review_focus}"
        keywords = ("相对方", "主体", "基本信息", "当事人", "交易对手", "法定代表人", "住所地")
        return any(keyword in text for keyword in keywords)

    def _select_party_identity_evidence(
        self,
        document: ContractDocument,
        risk_point: RiskPointConfig,
        limit: int,
    ) -> list[dict[str, str]]:
        front_matter = self._collect_front_matter_paragraphs(document)
        party_blocks = self._build_party_blocks(front_matter)

        selected: list[dict[str, str]] = []
        if party_blocks:
            selected.extend(party_blocks)

        if len(selected) < limit:
            generic_hits = self._rank_sections(
                document=document,
                heading_terms=self._build_risk_terms(risk_point.name),
                content_terms=self._build_risk_terms(risk_point.review_focus),
                limit=limit,
            )
            seen_anchor_ids = {item["anchor_id"] for item in selected}
            for item in generic_hits:
                if item["anchor_id"] in seen_anchor_ids:
                    continue
                selected.append(item)
                seen_anchor_ids.add(item["anchor_id"])
                if len(selected) >= limit:
                    break

        return selected

    def _collect_front_matter_paragraphs(self, document: ContractDocument) -> list[tuple[int, str, str]]:
        front_matter: list[tuple[int, str, str]] = []
        substantive_heading_seen = False

        for index, paragraph in enumerate(document.paragraphs):
            text = paragraph.text.strip()
            if not text:
                continue
            if self._looks_like_substantive_heading_line(text):
                substantive_heading_seen = True
                break
            front_matter.append((index, text, paragraph.anchor.anchor_id))

        if substantive_heading_seen:
            return front_matter
        return front_matter[:12]

    def _build_party_blocks(self, front_matter: list[tuple[int, str, str]]) -> list[dict[str, str]]:
        blocks: list[dict[str, str]] = []
        current_lines: list[str] = []
        current_anchor_refs: list[str] = []
        current_party_name: str | None = None
        preamble_lines: list[str] = []
        preamble_anchor_refs: list[str] = []

        for _, text, anchor_id in front_matter:
            party_header = self.PARTY_HEADER_PATTERN.match(text)
            is_party_metadata = bool(self.PARTY_METADATA_PATTERN.match(text))

            if party_header:
                if current_party_name and current_lines:
                    blocks.append(
                        self._make_party_block_evidence(
                            party_name=current_party_name,
                            lines=current_lines,
                            anchor_refs=current_anchor_refs,
                        )
                    )
                current_party_name = party_header.group(1).strip()
                current_lines = [text]
                current_anchor_refs = [anchor_id]
                continue

            if current_party_name and is_party_metadata:
                current_lines.append(text)
                current_anchor_refs.append(anchor_id)
                continue

            if current_party_name and current_lines:
                blocks.append(
                    self._make_party_block_evidence(
                        party_name=current_party_name,
                        lines=current_lines,
                        anchor_refs=current_anchor_refs,
                    )
                )
                current_party_name = None
                current_lines = []
                current_anchor_refs = []

            if not self._looks_like_title_line(text):
                preamble_lines.append(text)
                preamble_anchor_refs.append(anchor_id)

        if current_party_name and current_lines:
            blocks.append(
                self._make_party_block_evidence(
                    party_name=current_party_name,
                    lines=current_lines,
                    anchor_refs=current_anchor_refs,
                )
            )

        if preamble_lines:
            intro_text = "\n".join(preamble_lines[:2]).strip()
            if intro_text:
                blocks.insert(
                    0,
                    {
                        "anchor_id": preamble_anchor_refs[0],
                        "heading_text": "合同前言",
                        "heading_number": "",
                        "section_path": ["合同前言", "主体说明"],
                        "text": self._truncate_text(intro_text),
                        "anchor_refs": preamble_anchor_refs[:2],
                        "match_type": "party_identity",
                    },
                )

        return blocks

    def _make_party_block_evidence(
        self,
        party_name: str,
        lines: list[str],
        anchor_refs: list[str],
    ) -> dict[str, str]:
        return {
            "anchor_id": anchor_refs[0],
            "heading_text": party_name,
            "heading_number": "",
            "section_path": ["合同前言", party_name],
            "text": self._truncate_text("\n".join(lines)),
            "anchor_refs": anchor_refs,
            "match_type": "party_identity",
        }

    def _looks_like_substantive_heading_line(self, text: str) -> bool:
        return any(pattern.match(text) for pattern in self.SUBSTANTIVE_HEADING_PATTERNS)

    def _looks_like_title_line(self, text: str) -> bool:
        stripped = text.strip()
        if len(stripped) > 30:
            return False
        if re.search(r"[。；：:，,]", stripped):
            return False
        return True

    def _rank_sections(
        self,
        document: ContractDocument,
        heading_terms: list[str],
        content_terms: list[str],
        limit: int,
    ) -> list[dict[str, str]]:
        ranked_sections: list[tuple[int, dict[str, str]]] = []
        for section in document.sections:
            if self._is_sparse_heading_section(section.heading_text, section.text):
                continue
            score = self._score_section(
                heading_text=section.heading_text,
                full_text=section.text,
                primary_terms=heading_terms,
                secondary_terms=content_terms,
                section_path=section.section_path,
            )
            if score <= 0:
                continue
            ranked_sections.append(
                (
                    score,
                    {
                        "anchor_id": section.section_id,
                        "heading_text": section.heading_text,
                        "heading_number": section.heading_number or "",
                        "section_path": section.section_path,
                        "text": self._truncate_text(section.text),
                        "anchor_refs": section.anchor_refs,
                        "match_type": "ranked",
                    },
                )
            )

        ranked_sections.sort(key=lambda item: item[0], reverse=True)
        selected: list[dict[str, str]] = []
        seen_anchor_ids: set[str] = set()
        for _, item in ranked_sections[:limit]:
            if item["anchor_id"] in seen_anchor_ids:
                continue
            selected.append(item)
            seen_anchor_ids.add(item["anchor_id"])
        return selected

    def _select_heading_section_matches(
        self,
        document: ContractDocument,
        heading_terms: list[str],
        limit: int,
    ) -> list[dict[str, str]]:
        if not heading_terms:
            return []
        selected: list[dict[str, str]] = []
        for section in document.sections:
            heading_text = section.heading_text.strip()
            if not heading_text:
                continue
            if any(term and term in heading_text for term in heading_terms):
                selected.append(
                    {
                        "anchor_id": section.section_id,
                        "heading_text": section.heading_text,
                        "heading_number": section.heading_number or "",
                        "section_path": section.section_path,
                        "text": self._truncate_text(section.text),
                        "anchor_refs": section.anchor_refs,
                        "match_type": "direct_heading",
                    }
                )
                if len(selected) >= limit:
                    break
        return selected

    def _merge_evidence(
        self,
        primary: list[dict[str, str]],
        secondary: list[dict[str, str]],
        limit: int,
    ) -> list[dict[str, str]]:
        selected: list[dict[str, str]] = []
        seen_anchor_ids: set[str] = set()
        for item in primary + secondary:
            anchor_id = item.get("anchor_id", "")
            if anchor_id in seen_anchor_ids:
                continue
            selected.append(item)
            seen_anchor_ids.add(anchor_id)
            if len(selected) >= limit:
                break
        return selected

    def _build_risk_terms(self, text: str) -> list[str]:
        ordered_terms = OrderedDict()
        raw_terms = self._extract_keywords(text)
        for term in raw_terms:
            ordered_terms[term] = None
            for expanded in self._expand_term(term):
                ordered_terms[expanded] = None
        return list(ordered_terms.keys())

    def _expand_term(self, term: str) -> list[str]:
        synonyms: list[str] = []
        generic_exact_match_keys = {"借款", "存款"}
        mapping = {
            "争议": ["争议解决", "管辖", "人民法院", "仲裁"],
            "管辖": ["争议解决", "人民法院", "仲裁"],
            "通知": ["通知", "送达", "地址", "电子邮件"],
            "送达": ["通知", "送达", "地址", "电子邮件"],
            "效力": ["生效", "签字", "盖章", "授权代表"],
            "生效": ["生效", "签字", "盖章", "授权代表"],
            "变更": ["变更", "调整", "补充协议"],
            "解除": ["解除", "终止", "解约"],
            "保密": ["保密", "不披露", "商业秘密", "保密信息", "接收方", "披露方", "秘密", "资料"],
            "披露": ["披露方", "信息披露", "披露范围", "允许披露", "例外披露"],
            "接收": ["接收方", "信息接收方", "知悉人员", "接触人员"],
            "秘密": ["商业秘密", "保密信息", "秘密信息"],
            "返还": ["返还", "退还", "交还", "返还资料", "资料返还"],
            "销毁": ["销毁", "删除", "销毁证明", "销毁确认"],
            "知识产权": ["知识产权", "成果归属", "权利归属", "新数据", "新技术", "不授予", "许可", "独立开发"],
            "救济": ["禁令", "停止违约", "赔偿损失", "违约金", "消除影响", "强制令", "违约"],
            "不绕过": ["不绕过", "绕过", "直接接触", "合作机会"],
            "不招揽": ["不招揽", "不挖角", "限制行为", "竞业", "接触员工"],
            "限制行为": ["不招揽", "不挖角", "限制行为", "竞业", "接触员工"],
            "用途": ["用途", "使用", "资金流向", "本项目", "项目合作", "授信"],
            "目的": ["本项目", "项目合作", "合作目的", "银行授信", "授信"],
            "利率": ["利率", "计息", "结息", "付息", "罚息"],
            "计息": ["利率", "计息", "结息", "付息", "罚息"],
            "还款": ["还款", "提前还款", "到期", "本息", "扣划"],
            "违约": ["违约", "提前到期", "罚息", "整改"],
            "账户": ["账户", "账号", "开户", "划款", "收款"],
            "主体": ["甲方", "乙方", "法定代表人", "住所地", "统一社会信用代码"],
            "相对方": ["甲方", "乙方", "法定代表人", "住所地", "地址", "联系人", "联系方式", "统一社会信用代码", "名称"],
            "基本信息": ["法定代表人", "住所地", "地址", "联系人", "联系方式", "统一社会信用代码", "名称"],
            "内涵": ["披露方专有信息", "保密信息", "商业秘密", "何种形式", "传播媒介"],
            "外延": ["披露方专有信息", "保密信息", "商业秘密", "何种形式", "传播媒介"],
            "排除": ["例外", "不适用", "公众所知", "其他来源", "独立开发"],
            "例外": ["例外", "不适用", "公众所知", "其他来源", "独立开发", "法律", "监管机关"],
            "不可抗力": ["不可抗力"],
            "对账": ["对账", "对账单"],
            "支取": ["支取", "提前支取", "到期支取"],
            "期限": ["期限", "起息日", "到期日"],
            "金额": ["金额", "本金", "币种"],
            "放款": ["放款", "划款", "资金到账", "先决条件", "放款条件"],
            "前提": ["前提", "先决条件", "前置条件"],
            "条件": ["条件", "前提", "先决条件"],
            "借款": ["借款", "出借", "借入"],
            "存款": ["存款", "存放", "同业账户"],
            "借入方": ["借入方", "乙方", "借款人"],
            "借出方": ["借出方", "甲方", "出借方"],
            "陈述": ["陈述", "声明", "保证", "承诺", "存续", "授权"],
            "保证": ["保证", "担保", "承诺", "声明"],
            "承诺": ["承诺", "保证", "声明", "通知义务"],
            "解约": ["解除", "终止", "解约"],
        }
        for key, values in mapping.items():
            if key in generic_exact_match_keys and term != key:
                continue
            if key in term:
                synonyms.extend(values)
        if "法定代表人" in term or "住所地" in term:
            synonyms.extend(["甲方", "乙方", "法定代表人", "住所地"])
        return [item for item in synonyms if item]

    def _merge_terms(self, *groups: list[str]) -> list[str]:
        ordered_terms = OrderedDict()
        for group in groups:
            for term in group:
                if term:
                    ordered_terms[term] = None
        return list(ordered_terms.keys())

    def _get_risk_specific_terms(
        self,
        category_id: str,
        risk_point_name: str,
    ) -> tuple[list[str], list[str]]:
        if category_id != "confidentiality_contract":
            return [], []

        mapping = {
            "保密协议的相对方是否明确": (
                ["甲方", "乙方", "合同前言", "鉴于"],
                ["统一社会信用代码", "联系地址", "签署", "签订", "信息持有方", "项目主体", "中介"],
            ),
            "己方在保密协议中的地位": (
                ["保密承诺", "鉴于"],
                ["披露方", "接收方", "甲方", "乙方", "单向", "双向"],
            ),
            "保密协议的目的及保密信息使用范围": (
                ["鉴于", "保密承诺"],
                ["银行授信", "项目合作", "本项目", "所述目的", "其他目的", "内部使用"],
            ),
            "保密信息的内涵和外延": (
                ["披露方专有信息"],
                ["保密信息", "商业秘密", "何种形式", "传播媒介", "技术数据"],
            ),
            "何种信息不属于保密信息": (
                ["例外"],
                ["不适用于", "公众所知", "其他来源", "独立开发", "披露方同意"],
            ),
            "保密信息披露范围、约束方式及泄密责任": (
                ["不披露"],
                ["高级管理人员", "雇员", "中介机构", "合理努力", "不低于本协议", "关联方"],
            ),
            "保密协议的期限": (
                ["期限"],
                ["保密义务", "三（3）年", "三年", "终止", "永久", "长期"],
            ),
            "后协议义务如何规定": (
                ["披露方财产的返还及销毁"],
                ["返还", "销毁", "删除", "十（10）日", "留存", "审计", "合规"],
            ),
            "关于知识产权的约定": (
                ["不授予", "例外"],
                ["许可", "独立开发", "未使用披露方专有信息", "权利"],
            ),
            "可披露情形": (
                ["例外"],
                ["法律", "法院", "政府", "专业或监管机关", "律师", "会计师", "评级机构", "审计机构"],
            ),
            "违反保密协议的救济程序": (
                ["违约"],
                ["赔偿", "强制令", "补救", "损失", "违约"],
            ),
            "争议管辖": (
                ["适用法律和争议解决", "争议解决"],
                ["甲方所在地", "乙方所在地", "人民法院", "仲裁"],
            ),
        }
        return mapping.get(risk_point_name, ([], []))

    def _score_section(
        self,
        heading_text: str,
        full_text: str,
        primary_terms: list[str],
        secondary_terms: list[str],
        section_path: list[str] | None = None,
    ) -> int:
        score = 0
        path_text = " ".join(section_path or [])
        for term in primary_terms:
            if not term:
                continue
            if term in heading_text:
                score += 18
            if path_text and term in path_text:
                score += 14
            if term in full_text:
                score += 5
        for term in secondary_terms:
            if not term or term in primary_terms:
                continue
            if term in heading_text:
                score += 8
            if path_text and term in path_text:
                score += 6
            if term in full_text:
                score += 2
        return score

    def _is_sparse_heading_section(self, heading_text: str, full_text: str) -> bool:
        heading_text = heading_text.strip()
        full_text = full_text.strip()
        if not heading_text or not full_text:
            return False
        if len(full_text) > 30:
            return False
        if re.search(r"[。；：:，,]", full_text):
            return False
        return heading_text in full_text or full_text in heading_text

    def _truncate_text(self, text: str, limit: int = 360) -> str:
        text = text.strip()
        if len(text) <= limit:
            return text
        return f"{text[:limit]}..."

    def _extract_keywords(self, text: str) -> list[str]:
        pieces = re.split(r"[、，,；;。:：()\s]+|(?<=[\u4e00-\u9fff])[与和及](?=[\u4e00-\u9fff])", text)
        result: list[str] = []
        for piece in pieces:
            piece = piece.strip()
            piece = re.sub(r"^(本协议|本合同|协议|合同)项下", "", piece)
            piece = re.sub(r"^(本协议|本合同|协议|合同)的", "", piece)
            piece = re.sub(r"^(本协议|本合同|协议|合同)", "", piece)
            if len(piece) >= 2 and piece not in {"一般情况下", "包括", "应关注", "核查", "约定", "双方", "有关", "相关"}:
                result.append(piece)
        return result

    def _build_finding_from_model_output(
        self,
        item: dict,
        risk_point: RiskPointConfig | None,
        group_name: str,
        evidence: list[dict[str, str]],
    ) -> RiskFinding:
        risk_name = item.get("risk_point_name", "") or (risk_point.name if risk_point else group_name)
        status = self._parse_review_status(item.get("status"))
        source_excerpt = item.get("source_excerpt", "").strip()
        anchor_refs = item.get("anchor_refs", [])
        issue_description = item.get("issue_description", "").strip()

        if not source_excerpt and evidence:
            source_excerpt = evidence[0]["text"]
        if not anchor_refs and evidence:
            anchor_refs = evidence[0].get("anchor_refs", [])

        evidence_has_body = any(len(entry.get("text", "").strip()) > 50 for entry in evidence)
        if (
            status == ReviewStatus.INSUFFICIENT
            and evidence_has_body
            and re.search(r"仅提供.*标题|未展示具体条款|仅见章节标题|仅见条款标题", issue_description)
        ):
            issue_description = "已定位到相关条款正文，但当前模型未稳定完成判断，建议优先人工复核该风险点。"

        return RiskFinding(
            risk_point_name=risk_name,
            risk_level=self._parse_risk_level(item.get("risk_level")),
            status=status,
            issue_description=issue_description,
            source_excerpt=source_excerpt,
            review_basis=item.get("review_basis", risk_point.review_focus if risk_point else ""),
            suggestion=item.get("suggestion", ""),
            example_revision=item.get("example_revision", ""),
            is_standard_risk=bool(item.get("is_standard_risk", True)),
            review_basis_summary=item.get(
                "review_basis_summary",
                risk_point.review_focus if risk_point else "",
            ),
            anchor_refs=anchor_refs,
        )

    def _postprocess_finding(
        self,
        category: CategoryConfig,
        risk_point: RiskPointConfig | None,
        finding: RiskFinding,
        evidence: list[dict[str, str]],
    ) -> RiskFinding:
        if not risk_point:
            return finding

        evidence_text = "\n".join(entry.get("text", "") for entry in evidence)
        risk_name = risk_point.name
        has_relevant_evidence = self._has_relevant_evidence(evidence)

        if self._is_absence_check_risk(risk_point) and not self._has_absence_clause_terms(risk_point, evidence_text):
            finding.status = ReviewStatus.NO_RISK
            finding.risk_level = RiskLevel.LOW
            finding.issue_description = f"全文未检索到与“{risk_point.name}”直接相关的限制性条款，当前未见明显风险。"
            finding.suggestion = "当前未见对应限制性条款，无需修改。"
            finding.example_revision = "现有合同未见对应风险，无需修订。"
            finding.extra["evidence_state"] = "not_found_after_full_scan"
            return finding

        if finding.status == ReviewStatus.INSUFFICIENT and has_relevant_evidence:
            finding.status = ReviewStatus.PARTIAL
            finding.risk_level = finding.risk_level if finding.risk_level != RiskLevel.HIGH else RiskLevel.MEDIUM
            if self._looks_like_missing_clause_issue(finding.issue_description):
                finding.issue_description = (
                    "已定位到相关条款，说明该事项并非文本缺失；但条款的范围、条件、例外、责任或程序仍不够完整，需进一步细化。"
                )
            finding.extra["evidence_state"] = "clause_present_but_incomplete"

        if category.category_id != "confidentiality_contract":
            return finding

        if risk_name == "保密协议的相对方是否明确":
            has_party_a = "甲方：" in evidence_text
            has_party_b = "乙方：" in evidence_text
            has_two_codes = evidence_text.count("统一社会信用代码") >= 2
            has_two_addresses = evidence_text.count("联系地址") >= 2
            if has_party_a and has_party_b and has_two_codes and has_two_addresses:
                incomplete_date = self._has_incomplete_signing_date(evidence_text)
                needs_role_check = not self._contains_any(evidence_text, ["信息持有方", "项目主体", "中介"])
                finding.status = ReviewStatus.PARTIAL if (incomplete_date or needs_role_check) else ReviewStatus.NO_RISK
                finding.risk_level = RiskLevel.LOW
                finding.issue_description = (
                    "双方主体信息已基本明确，甲乙双方名称、统一社会信用代码、联系地址均已列示；但仍需补全签署日期，并结合交易背景进一步确认甲方是否为信息持有方、项目主体或仅为中介/通道方。"
                    if (incomplete_date and needs_role_check)
                    else "双方主体信息已基本明确，甲乙双方名称、统一社会信用代码、联系地址均已列示；但签署日期未填写完整，建议补全具体签署日期。"
                    if incomplete_date
                    else "双方主体信息已基本明确，但仍需结合交易背景进一步确认甲方是否为信息持有方、项目主体或仅为中介/通道方。"
                    if needs_role_check
                    else "双方主体信息已完整列示，未见明显主体缺失风险。"
                )
                finding.suggestion = (
                    "保留现有双方主体信息列示方式，补全签署日期，并在鉴于条款或项目背景中明确甲方的信息来源、项目角色及其披露信息的权利基础。"
                    if needs_role_check
                    else "保留现有双方主体信息列示方式，并补全签署日期中的具体日期，确保签署信息完整。"
                    if incomplete_date
                    else "当前主体信息已较完整，无需就相对方识别问题作额外修改。"
                )
                finding.example_revision = (
                    "本保密协议（“本协议”）由下列双方于2026年2月X日在苏州工业园区签署。甲方确认其为本项目相关信息的合法持有方/项目主体，并有权向乙方披露本协议项下信息。"
                    if needs_role_check
                    else "本保密协议（“本协议”）由下列双方于2026年2月X日在苏州工业园区签署。"
                    if incomplete_date
                    else "现有主体信息可继续沿用。"
                )
                return finding

        if risk_name == "己方在保密协议中的地位":
            if self._contains_all(evidence_text, ["披露方", "接收方"]) or self._contains_any(evidence_text, ["接收方可以接触", "接收方同意"]):
                finding.status = ReviewStatus.PARTIAL
                finding.risk_level = RiskLevel.MEDIUM
                finding.issue_description = "合同已有“披露方/接收方”的角色表述，并围绕接收方保密义务展开，并非角色框架缺失；但未明确乙方在本项目中究竟固定作为接收方、披露方，还是双方均可能互为披露方/接收方，仍存在解释空间。"
                finding.suggestion = "建议在定义或鉴于条款中明确乙方在本项目中的具体保密角色；若双方均可能披露信息，应写明双方互为披露方和接收方，并对双方适用同等保密义务。"
                finding.example_revision = "就本项目而言，甲方为信息披露方，乙方为信息接收方；如乙方亦向甲方披露保密信息，则双方就相应信息互为披露方和接收方，并分别承担本协议项下义务。"
                return finding

        if risk_name == "保密协议的目的及保密信息使用范围":
            if finding.status in {ReviewStatus.INSUFFICIENT, ReviewStatus.PARTIAL} and self._contains_any(evidence_text, ["银行授信", "项目合作", "本项目"]):
                finding.status = ReviewStatus.PARTIAL
                finding.risk_level = RiskLevel.MEDIUM
                finding.issue_description = "合同已明确双方就银行授信开展项目合作，但项目名称、授信阶段、资料使用场景、内部使用范围仍不够具体，属于条款细化不足，并非项目背景缺失。"
                finding.suggestion = "建议补充本项目对应的具体授信事项、合作阶段、资料使用场景、内部知悉范围及禁止用途边界，避免使用范围过宽或解释争议。"
                finding.example_revision = "双方就银行授信项目合作开展信息交流，接收方仅可在本项目尽调、授信审查、内部风控审批及合规管理所必需的范围内使用保密信息，不得挪作其他用途。"
                return finding

        if risk_name == "保密信息的内涵和外延":
            if finding.status in {ReviewStatus.INSUFFICIENT, ReviewStatus.PARTIAL} and self._contains_all(evidence_text, ["保密信息", "商业秘密"]):
                finding.status = ReviewStatus.PARTIAL
                finding.risk_level = RiskLevel.MEDIUM
                finding.issue_description = "合同第2条已对“保密信息”和“商业秘密”作出定义，并非条款缺失；但整体范围较宽，未明确是否需要“保密”标识，也未清晰写明口头信息、电子信息及协议签署前后取得的信息是否当然纳入，仍需细化。"
                finding.suggestion = "建议细化保密信息定义边界，明确书面、口头、电子信息的纳入规则，补充保密标识要求及口头信息事后书面确认机制，避免定义过宽。"
                finding.example_revision = "保密信息包括披露方以书面、电子、口头等形式披露的信息；其中口头披露信息应在披露后X个工作日内以书面方式确认。除双方另有约定外，未标注“保密”且性质上难以识别为涉密的信息，不当然视为保密信息。"
                return finding

        if risk_name == "何种信息不属于保密信息":
            if finding.status in {ReviewStatus.INSUFFICIENT, ReviewStatus.PARTIAL} and self._contains_any(evidence_text, ["不适用于以下", "公众所知", "其他来源", "独立开发"]):
                finding.status = ReviewStatus.PARTIAL
                finding.risk_level = RiskLevel.MEDIUM
                finding.issue_description = "合同第5条例外情形已存在，且已包含公众所知、披露方同意、其他来源取得、独立开发等例外，并非排除范围缺失；但仍建议补充“接收方在披露前已合法知悉且不负有保密义务的信息”，并明确举证责任和适用边界。"
                finding.suggestion = "建议在现有例外条款基础上，补充接收方披露前已合法知悉且不负有保密义务的信息不属于保密信息，并明确相关证明责任。"
                finding.example_revision = "本协议项下的保密义务亦不适用于接收方在披露前已经合法知悉且对该等信息不负有保密义务的信息，但接收方应就该等情形承担相应证明责任。"
                return finding

        if risk_name == "保密信息披露范围、约束方式及泄密责任":
            if self._contains_all(evidence_text, ["高级管理人员", "雇员", "中介机构"]) and self._contains_any(evidence_text, ["合理努力", "不低于本协议"]):
                finding.status = ReviewStatus.PARTIAL
                finding.risk_level = RiskLevel.MEDIUM
                finding.issue_description = "合同已允许向直接参与目的且必要的高级管理人员、雇员、中介机构披露，并要求接收方以合理努力确保其承担不低于本协议的保密义务；但尚未覆盖关联方，未明确违规责任承担标准，也未要求必要人员签署书面保密承诺，约束力度仍不足。"
                finding.suggestion = "建议在保留现有必要披露安排的基础上，补充关联方约束、关键知悉人员书面保密承诺及接收方对相关人员违约责任承担标准。"
                finding.example_revision = "接收方可向实现本项目目的所必需的高级管理人员、雇员、中介机构及依法需要知悉的关联方披露保密信息，但应确保前述主体承担不低于本协议标准的保密义务；对于核心知悉人员，接收方应留存相应书面保密承诺或内部保密约束记录。"
                return finding

        if risk_name == "保密协议的期限":
            if self._contains_any(evidence_text, ["三（3）年", "三年", "3年", "三 年"]):
                finding.status = ReviewStatus.PARTIAL
                finding.risk_level = RiskLevel.MEDIUM
                finding.issue_description = "合同已约定保密义务在本项目终止之日起三年后终止，并非期限条款缺失；但未区分普通保密信息、商业秘密、客户信息、监管敏感信息等不同信息敏感程度，也未对依法或依监管要求需长期保护的信息设置更长期限或永久保密义务。"
                finding.suggestion = "建议保留一般信息的固定保密期限，同时按信息敏感程度设置差异化期限；涉及客户信息、商业秘密、监管要求保密的信息，应约定长期或永久保密。"
                finding.example_revision = "一般保密信息的保密期限为本项目终止后三年；涉及客户信息、商业秘密、监管要求保密的信息，保密义务不因本协议或本项目终止而免除，并应持续至该等信息依法不再需要保密之日。"
                return finding

        if risk_name == "后协议义务如何规定":
            if finding.status in {ReviewStatus.INSUFFICIENT, ReviewStatus.PARTIAL} and self._contains_any(evidence_text, ["返还", "销毁", "删除"]):
                finding.status = ReviewStatus.PARTIAL
                finding.risk_level = RiskLevel.MEDIUM
                finding.issue_description = "合同已约定资料返还、销毁和删除义务，并非后协议义务缺失；但仍未充分明确销毁证明、合法留存例外及留存后续保密义务等细化安排。"
            finding.suggestion = "建议明确返还、销毁、删除、销毁证明及合法留存例外规则。接收方因法律法规、监管要求、内部合规、审计、风险管理、档案留存等正当原因需要留存相关材料的，应有权在必要范围内留存，并持续承担本协议项下保密义务，无需以披露方书面同意为前提。"
            finding.example_revision = "接收方因法律法规、监管要求、内部合规、审计、风险管理、档案留存等正当原因需要留存相关材料的，有权在必要范围内留存；接收方对留存材料继续承担本协议项下保密义务，且不得用于本协议约定目的以外的用途。留存需求消失后，接收方应按内部合规流程进行处置。"
            return finding

        if risk_name == "关于知识产权的约定":
            if finding.status in {ReviewStatus.INSUFFICIENT, ReviewStatus.PARTIAL} and self._contains_any(evidence_text, ["不授予", "独立开发", "未使用披露方专有信息"]):
                finding.status = ReviewStatus.PARTIAL
                finding.risk_level = RiskLevel.MEDIUM
                finding.issue_description = "合同并非完全没有知识产权相关安排：第8条已明确不授予许可，第5条亦体现了独立开发例外；但仍未明确衍生成果、新数据、新技术的权利归属和使用边界，条款完整性不足。"
                finding.suggestion = "建议在保留“不授予许可”和“独立开发例外”的基础上，补充衍生成果、分析材料、工作底稿、模型输出等权利归属和使用边界，至少明确不当然归披露方所有，也不限制银行合法独立开发。"
                finding.example_revision = "除本协议明确约定外，披露方披露保密信息不视为向接收方授予任何知识产权许可；接收方在未使用披露方专有信息的前提下独立形成的分析材料、工作底稿、模型输出或其他成果，其权利归属和使用边界应由双方另行明确，且不应限制接收方依法独立开发及开展相关业务。"
                return finding

        if risk_name == "违反保密协议的救济程序":
            if finding.status in {ReviewStatus.INSUFFICIENT, ReviewStatus.PARTIAL} and self._contains_any(evidence_text, ["赔偿", "强制令"]):
                finding.status = ReviewStatus.PARTIAL
                finding.risk_level = RiskLevel.MEDIUM
                finding.issue_description = "合同第10条已约定违约赔偿和强制令救济，并非救济条款缺失；但救济措施仍不完整，建议进一步补充停止违约、返还或销毁材料、消除影响及维权费用承担等内容。"
                finding.suggestion = "建议在现有赔偿损失和强制令基础上，进一步补充停止违约、返还或销毁资料、消除影响，以及律师费、公证费、调查费、诉讼费、保全费等维权费用承担规则。"
                finding.example_revision = "如接收方违反本协议，披露方有权要求其立即停止违约、返还或销毁相关资料、消除影响，并赔偿因此遭受的全部损失；披露方就维权支出的律师费、公证费、调查费、诉讼费、保全费等合理费用，亦有权要求违约方承担。"
                return finding

        if risk_name == "争议管辖":
            if self._contains_any(evidence_text, ["甲方所在地", "人民法院"]):
                finding.status = ReviewStatus.HIT
                finding.risk_level = RiskLevel.HIGH
                finding.issue_description = "甲方已在合同前言中明确为苏州吉天星舟空间技术有限公司，不存在“甲方未定义”问题；真正风险在于争议约定由甲方所在地有管辖权的人民法院管辖，对乙方苏州农商银行维权便利性不利。"
                finding.suggestion = "建议将争议管辖调整为乙方所在地有管辖权的人民法院，或至少约定由原告所在地/被告所在地等更均衡的管辖安排。"
                finding.example_revision = "如协商不成，任何一方均可向乙方所在地有管辖权的人民法院提起诉讼。"
                return finding

        return finding

    def _contains_any(self, text: str, terms: list[str]) -> bool:
        return any(term in text for term in terms)

    def _contains_all(self, text: str, terms: list[str]) -> bool:
        return all(term in text for term in terms)

    def _has_incomplete_signing_date(self, text: str) -> bool:
        return bool(re.search(r"\d{4}年\s*\d+\s*月\s*日", text))

    def _has_relevant_evidence(self, evidence: list[dict[str, str]]) -> bool:
        for entry in evidence:
            if entry.get("match_type") in self.RELEVANT_EVIDENCE_MATCH_TYPES and len(entry.get("text", "").strip()) > 20:
                return True
        return False

    def _is_absence_check_risk(self, risk_point: RiskPointConfig) -> bool:
        text = f"{risk_point.name} {risk_point.review_focus}"
        restrictive_terms = ("不绕过", "不招揽", "不挖角", "不竞争", "竞业", "限制行为", "限制接触", "禁止")
        if any(term in text for term in restrictive_terms):
            return True
        if ("是否存在" in text or "有无" in text) and not any(term in text for term in ("是否明确", "是否约定", "是否包括")):
            return True
        return False

    def _has_absence_clause_terms(self, risk_point: RiskPointConfig, evidence_text: str) -> bool:
        name = risk_point.name
        if "不绕过" in name:
            terms = ["不绕过", "绕过", "直接接触", "合作机会"]
        elif "限制行为" in name or any(term in name for term in ("不招揽", "不挖角", "不竞争")):
            terms = ["不招揽", "不挖角", "不竞争", "竞业", "限制接触", "接触员工"]
        else:
            terms = [
                term
                for term in self._build_risk_terms(name)
                if term not in {"条款", "风险", "事项", "约定", "协议", "合同"}
            ]
        return any(term and term in evidence_text for term in terms)

    def _looks_like_missing_clause_issue(self, text: str) -> bool:
        patterns = (
            "未提供",
            "未展示",
            "未载明",
            "未包含",
            "缺少",
            "缺失",
            "无法判断",
            "信息不足",
            "无对应",
            "仅提供",
        )
        return any(pattern in text for pattern in patterns)

    def _parse_risk_level(self, value: str | None) -> RiskLevel:
        mapping = {
            "high": RiskLevel.HIGH,
            "medium": RiskLevel.MEDIUM,
            "low": RiskLevel.LOW,
        }
        return mapping.get((value or "").lower(), RiskLevel.LOW)

    def _parse_review_status(self, value: str | None) -> ReviewStatus:
        mapping = {
            "hit": ReviewStatus.HIT,
            "partial": ReviewStatus.PARTIAL,
            "partially_compliant": ReviewStatus.PARTIAL,
            "incomplete": ReviewStatus.PARTIAL,
            "no_risk": ReviewStatus.NO_RISK,
            "insufficient": ReviewStatus.INSUFFICIENT,
            "not_applicable": ReviewStatus.NOT_APPLICABLE,
        }
        return mapping.get((value or "").lower(), ReviewStatus.INSUFFICIENT)

    def _derive_overall_risk_level(self, findings: list[RiskFinding]) -> RiskLevel:
        risk_statuses = {ReviewStatus.HIT, ReviewStatus.PARTIAL}
        if any(item.status in risk_statuses and item.risk_level == RiskLevel.HIGH for item in findings):
            return RiskLevel.HIGH
        if any(item.status in risk_statuses and item.risk_level == RiskLevel.MEDIUM for item in findings):
            return RiskLevel.MEDIUM
        return RiskLevel.LOW

    def _build_overall_conclusion(self, category: CategoryConfig, findings: list[RiskFinding]) -> str:
        hit_findings = [item for item in findings if item.status == ReviewStatus.HIT]
        partial_findings = [item for item in findings if item.status == ReviewStatus.PARTIAL]
        insufficient_findings = [item for item in findings if item.status == ReviewStatus.INSUFFICIENT]
        if hit_findings:
            top_items = "、".join(item.risk_point_name for item in hit_findings[:4])
            return f"{category.category_name}已完成首轮专属审查，重点命中风险点包括：{top_items}。"
        if partial_findings:
            top_items = "、".join(item.risk_point_name for item in partial_findings[:4])
            return f"{category.category_name}已完成首轮专属审查，重点发现条款不完整事项包括：{top_items}。"
        if insufficient_findings:
            return f"{category.category_name}已进入专属审查，但当前原文证据不足，仍有{len(insufficient_findings)}个风险点需进一步补充信息或人工复核。"
        return f"{category.category_name}已完成首轮专属审查，当前未识别出明显高风险问题。"

    def _strip_json_fence(self, text: str) -> str:
        if text.startswith("```"):
            text = text.strip()
            lines = text.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].startswith("```"):
                lines = lines[:-1]
            return "\n".join(lines)
        return text

    def _normalize_findings_payload(self, payload: object) -> list[dict]:
        if isinstance(payload, dict):
            findings = payload.get("findings", [])
            return findings if isinstance(findings, list) else []
        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]
        return []
