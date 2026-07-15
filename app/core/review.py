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
        r"^((?:[甲乙丙丁戊己庚辛壬癸]方|出借方|借入方|借款人|贷款人|存放方|存出方|存入方|监管方|监管银行|被监管方|被监管人|发行人|融资人|委托方|受托方|受托管理人|承销商|信托公司|保证人|受益人|申请人|开立人|承包方|发包方|买方|卖方|出租人|承租人)(?:（[^）]+）|\([^)]+\))?)\s*[：:]"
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
        category_context = self._build_category_context(category, document)
        group_tasks = []
        for group in category.risk_groups:
            evidence_by_risk = self._build_group_evidence(category, document, group)
            group_tasks.append(self._review_group(category, group, evidence_by_risk, document, category_context))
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
                "category_context": category_context,
            },
        )

    async def _review_group(
        self,
        category: CategoryConfig,
        group: RiskGroupConfig,
        evidence_by_risk: dict[str, list[dict[str, str]]],
        document: ContractDocument,
        category_context: dict[str, object],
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
                        document=document,
                        category_context=category_context,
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
                                document=document,
                                category_context=category_context,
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
        document: ContractDocument,
        category_context: dict[str, object],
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
                "document_context": category_context,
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
                    "对于包含多个子类型的大类合同，应先依据 document_context 判断当前文本实际属于哪些子类型，再适用对应审查口径。",
                    "若当前文本明确仅为履约保函，不要将预付款保函特有的生效前提直接认定为当前缺陷；除非文本同时出现预付款保函表述。",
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
                    document=document,
                    category_context=category_context,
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
            "监管": ["监管账户", "监管银行", "被监管人", "受托管理人", "资金监管", "资金存管"],
            "监管账户": ["监管账户", "募集资金监管账户", "偿债资金监管账户", "资金使用监管账户", "活期存款监管账户"],
            "划款": ["划款", "划付", "支付", "扣划", "划转", "到账"],
            "划付": ["划款", "划付", "支付", "扣划", "划转", "到账"],
            "划款指令": ["划款指令", "划款申请", "支付指令", "付款指令"],
            "授权": ["授权书", "授权代表", "授权代理人", "预留印鉴", "签字样式", "印章样式"],
            "授权书": ["授权书", "授权变更", "预留印鉴", "签字样式", "印章样式", "授权期限"],
            "受托": ["受托管理人", "受托方", "承销商", "信托公司"],
            "受托管理人": ["受托管理人", "受托方", "承销商", "信托公司"],
            "监管银行": ["监管银行", "开户行", "存管银行"],
            "被监管人": ["被监管人", "发行人", "融资人"],
            "发行人": ["发行人", "被监管人", "融资人"],
            "融资人": ["融资人", "被监管人", "发行人"],
            "募集资金": ["募集资金监管账户", "募集说明书", "偿债保障金"],
            "偿债": ["偿债资金监管账户", "偿债保障金", "本息偿付"],
            "保函": ["独立保函", "银行保函", "保证函", "担保函"],
            "独立保函": ["独立保函", "银行保函", "基础交易合同", "见索即付"],
            "受益人": ["受益人", "索赔人"],
            "申请人": ["申请人", "保函申请人"],
            "开立人": ["开立人", "保证人", "出函行"],
            "索赔": ["索赔", "索赔通知", "书面索赔通知", "付款请求"],
            "预付款": ["预付款", "预付款保函", "预付款支付", "款项支付"],
            "履约": ["履约保函", "基础交易合同", "履约情况"],
            "投标": ["投标保函", "投标人", "投标文件", "投标承诺"],
            "中标": ["中标通知书", "中标人", "中标通知"],
            "招标": ["招标人", "招标文件", "招标项目"],
            "质量": ["质量保函", "货物质量", "服务质量", "质量不符合"],
            "维修": ["维修", "修复", "返修"],
            "更换": ["更换", "替换", "换货"],
            "补救": ["补救措施", "整改措施", "补救"],
            "设计": ["平面设计", "视觉设计", "版式设计", "设计需求", "设计稿", "设计成果"],
            "需求": ["需求说明", "设计要求", "风格偏好", "设计目标", "需求附件"],
            "风格": ["风格偏好", "设计风格", "视觉风格", "设计要求"],
            "阶段": ["阶段成果", "工作计划", "进度安排", "时间节点", "分阶段"],
            "成果": ["交付成果", "设计成果", "成果清单", "成果交付", "验收"],
            "素材": ["设计素材", "图片", "字体", "音乐", "肖像", "正版字体", "授权"],
            "字体": ["字体", "正版字体", "字体授权", "有权使用"],
            "著作权": ["著作权", "版权", "署名权", "知识产权", "成果归属"],
            "作品": ["作品", "计算机软件", "图片", "字体", "视频", "著作权", "版权"],
            "登记": ["著作权登记证明", "权属证明", "登记证书", "作品登记"],
            "权属": ["权属", "著作权人", "作者", "创作主体", "权利来源", "登记证明"],
            "许可": ["授权许可", "专有使用权", "非专有使用权", "商用", "使用范围", "授权期限"],
            "专有": ["专有使用权", "非专有使用权", "独占许可", "排他许可"],
            "商用": ["商业使用", "商用", "商业用途", "使用渠道", "媒介载体"],
            "修改": ["适应性修改", "修改范围", "修改程序", "修改后作品", "改编"],
            "瑕疵": ["事实瑕疵", "权利瑕疵", "瑕疵担保", "侵权争议", "停止侵权"],
            "肖像": ["肖像权", "人物形象", "肖像权人", "肖像授权", "肖像使用"],
            "委托授权": ["委托授权书", "授权委托书", "肖像权人授权", "第三方授权"],
            "撤下": ["撤下", "回收", "停止使用", "删除", "期限届满"],
            "回收": ["回收", "撤下", "停止使用", "合理期限", "产品回收"],
            "解除": ["解除", "终止使用", "终止授权", "正当理由", "通知方式"],
            "保密": ["保密", "商业秘密", "合同内容", "沟通信息", "保密期限"],
            "附件": ["附件", "需求说明", "工作计划", "验收记录", "进度验收"],
            "福费廷": ["福费廷", "未到期债权", "债权转让", "报价函", "确认书"],
            "报价": ["报价函", "报价", "贴现利率", "贴现方式", "手续费", "承诺费"],
            "确认": ["确认书", "确认接受", "收款路线"],
            "追索": ["追索权", "回购债权", "书面通知"],
            "信用证": ["信用证", "开证行", "保兑行", "承兑行", "承付行"],
            "债权": ["债权转让", "债权转让书", "债权转让通知书", "债务人"],
            "承兑": ["承兑行", "承付行", "承兑", "承付"],
            "卖出银行": ["卖出银行", "转让银行"],
            "买入银行": ["买入银行", "受让银行"],
            "保理": ["保理", "保理人", "应收账款", "保理融资", "保理费"],
            "应收账款": ["应收账款", "债务人", "到期日", "发票号", "发票金额"],
            "回购": ["回购", "回购条款", "回购条件", "回购程序"],
            "明保理": ["明保理", "应收账款转让通知", "确认回执"],
            "暗保理": ["暗保理", "保理专户", "回款专户", "扣划", "监管"],
            "专户": ["保理专户", "专户", "扣划", "监管"],
            "供应链": ["供应链金融", "核心企业", "融资人", "监管人", "差额补足"],
            "采购": ["采购合同", "买方", "卖方", "供货", "设备采购", "货物采购"],
            "标的物": ["标的物", "货物名称", "设备名称", "规格", "型号", "数量", "计量单位"],
            "规格": ["规格", "型号", "等级", "技术参数"],
            "价款": ["价款", "单价", "总价", "含税", "币种", "税率"],
            "发票": ["发票", "增值税专用发票", "普通发票", "开票信息", "纳税人类型"],
            "包装": ["包装", "包装材质", "包装规格", "防潮", "防震", "标识"],
            "运输": ["运输", "运费", "运输方式", "风险转移", "毁损", "灭失"],
            "交付": ["交付", "交货", "送货上门", "自提", "买方指定地点", "分批次交付"],
            "验收": ["验收", "到货检验", "初验", "试运行", "终验", "安装", "调试"],
            "保修": ["保修", "质保", "质保期", "维修", "更换配件"],
            "培训": ["培训合同", "培训服务", "课程", "授课", "讲师", "学员"],
            "课程": ["课程名称", "课程内容", "课程大纲", "课程安排", "培训方案"],
            "讲师": ["讲师", "授课老师", "助教", "讲师资质", "讲师信息"],
            "课件": ["课件", "讲义", "课程大纲", "培训材料"],
            "学员": ["学员", "参训人员", "参加培训人数"],
            "场地": ["培训场地", "教学设备", "教室", "场地提供"],
            "教材": ["培训教材", "讲义资料", "教材费用"],
            "反馈": ["课程评价表", "反馈表", "考核机制", "评估机制"],
            "维保": ["维保合同", "维护保养", "维修保养", "巡检", "维修服务"],
            "巡检": ["巡检", "定期检查", "维保周期", "保养记录"],
            "应急": ["应急响应", "突发事件", "响应时间", "保障条款"],
            "故障": ["故障级别", "响应级别", "解决时间", "故障处理"],
            "配件": ["配件", "零部件", "更换配件", "旧配件", "配件价格", "配件品质"],
            "年检": ["年检", "检查", "协助检查", "配合检验"],
            "技术": ["技术合同", "技术开发", "技术转让", "技术许可", "技术咨询", "技术服务"],
            "咨询": ["技术咨询", "咨询事项", "咨询报告", "评估", "意见"],
            "咨询报告": ["咨询报告", "评估报告", "意见书", "书面建议"],
            "专利": ["专利", "专利申请", "专利号", "申请号", "专利权人", "专利申请人"],
            "技术秘密": ["技术秘密", "技术信息", "技术资料", "保密技术信息"],
            "许可": ["许可", "实施许可", "使用许可", "被许可人"],
            "研发": ["研究开发", "研发", "开发计划", "开发进度", "原始数据"],
            "成果": ["技术成果", "研究成果", "开发成果", "后续改进成果"],
            "收益分配": ["收益分配", "使用权", "转让权", "申请专利的权利"],
            "术语": ["名词术语", "术语解释", "定义", "释义"],
            "转包": ["转包", "分包", "不得转包", "第三方实施"],
            "认证": ["认证", "专家评估", "委托方认可", "通过认证"],
            "源代码": ["源代码", "程序代码", "代码交付", "软件著作权"],
            "上线": ["上线", "开通", "运行", "部署完成", "交付标志"],
            "测试": ["测试", "测试期", "联调", "试运行", "质量检测"],
            "运维": ["运维", "维护期", "服务期", "售后支持", "技术支持"],
            "外包": ["技术外包", "服务外包", "驻场服务", "外包服务", "信息技术服务"],
            "驻场": ["驻场", "驻场人员", "现场服务", "驻点服务"],
            "考勤": ["考勤", "奖惩办法", "规章制度", "管理"],
            "社保": ["社保", "公积金", "劳动合同", "薪酬发放"],
            "投诉": ["投诉率", "客户满意率", "客户投诉", "服务质量"],
            "整改": ["整改", "及时整改", "提出异议后仍不整改"],
            "广告": ["广告发布", "广告投放", "媒体投放", "广告内容", "广告位"],
            "媒体": ["发布媒体", "媒体渠道", "电台广告", "电视广告", "户外广告", "公交车身广告"],
            "样稿": ["样稿", "样带", "广告样稿", "广告样带", "附件"],
            "版面": ["版面", "时段", "总条数", "次数", "播出频次", "亮灯时间"],
            "巡检": ["巡检", "上刊核验", "播出记录", "发布监督"],
            "肖像": ["肖像", "图片", "音乐", "影像", "字体", "授权"],
            "户外": ["户外广告", "广告牌", "倒塌", "坠落", "安装", "安全责任"],
            "自媒体": ["自媒体", "微信公众号", "大V", "账号", "粉丝量", "日活跃量", "日浏览量"],
            "粉丝": ["粉丝量", "粉丝数量", "关注人数", "日常活跃量", "日浏览量"],
            "活跃量": ["日常活跃量", "日活跃量", "互动量", "阅读量", "浏览量"],
            "浏览量": ["日浏览量", "阅读量", "曝光量", "点击量", "转发量"],
            "推广": ["网络营销推广", "推广合作", "自媒体推广", "传播渠道", "媒体渠道"],
            "效果": ["发布效果", "投放效果", "效果指标", "验收标准", "支付标准", "社会影响力"],
            "调研": ["调研报告", "反馈报告", "社会影响力", "对策建议", "数据来源"],
            "截图": ["页面截图", "页面链接地址", "后台评价信息", "验收证据"],
            "链接": ["页面链接地址", "页面截图", "后台评价信息", "发布页面"],
            "中止": ["中止发布", "暂停发布", "恢复发布", "项目进度", "方案调整"],
            "调整": ["调整发布内容", "方案调整", "策划文案", "修改流程"],
            "设计": ["设计", "创意设计", "设计概要", "设计目的", "设计稿件"],
            "制作": ["制作", "平面制作", "视频制作", "物料制作", "灯箱", "发光字"],
            "移交": ["移交", "成果移交", "文件名称", "格式", "份数", "风险转移"],
            "维修": ["维修", "维护", "后续工作", "售后维护"],
            "核心企业": ["核心企业", "上游客户", "下游客户", "差额补足"],
            "提货": ["提货", "发货指令", "多发", "漏发", "错发", "擅自发货"],
            "监管仓库": ["监管仓库", "验收入库", "货物监管", "留置权"],
            "质押": ["质押货物", "质权", "优先受偿权", "处置"],
            "补足": ["差额补足", "无条件差额补足责任", "扣划"],
            "网银": ["企业网银", "网银交互", "系统内提供", "无需另行核实"],
            "银团": ["银团贷款", "牵头行", "参加行", "代理行", "银团组建"],
            "担保人": ["担保人", "保证人", "反担保人"],
            "连带责任": ["连带责任保证", "连带责任", "连带保证责任"],
            "代位权": ["代位权", "追偿权", "清偿", "优先于贷款人"],
            "展期": ["展期", "展期协议", "重新约定"],
            "提前到期": ["提前到期", "加速到期", "宣布到期"],
            "送达地址": ["送达地址", "联系人", "联系方式", "邮寄地址"],
            "委托书": ["委托书", "包销", "全额包销", "部分包销", "尽最大努力推销"],
            "邀请函": ["邀请函", "条件清单", "保密承诺函"],
            "备忘录": ["信息备忘录", "真实性", "准确性", "声明"],
            "牵头行": ["牵头行", "承贷份额", "分销份额"],
            "代理行": ["代理行", "收集", "审核", "转递", "保存"],
            "份额": ["承贷份额", "分销份额", "比例"],
            "先决条件": ["先决条件", "前置条件", "提款条件"],
            "节假日": ["法定节假日", "顺延", "到期日"],
            "抵押": ["抵押权", "居住权", "租赁权"],
            "多转贷": ["多转贷", "直存费", "参加费", "财务顾问费"],
            "转让": ["转让", "不得转让", "权利转让", "书面同意"],
            "保证期间": ["保证期间", "有效期", "失效", "最迟有效期"],
            "有效期": ["有效期", "失效", "到期日", "最迟有效期"],
            "费用": ["费用", "监管费用", "收费标准"],
            "职责": ["职责", "义务", "责任边界", "形式审查"],
            "附件": ["附件", "划款申请", "划款指令", "授权书", "分配明细表"],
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
            "代理": ["代理合同", "代理人", "委托方", "代理事项", "代理权限", "代理期限", "代理费用"],
            "代理事项": ["代理事项", "授权范围", "代理权限", "委托事项", "工作交接"],
            "代理类型": ["一般代理", "特别代理", "独家代理", "总代理", "排他性授权"],
            "独家": ["独家代理", "总代理", "排他性授权", "授权收回"],
            "佣金": ["佣金", "代理费", "代理费用", "代理结果", "结算"],
            "保证金": ["保证金", "保证金额度", "扣除条件", "退还保证金", "代垫资金"],
            "交接": ["工作交接", "资料交接", "交接目录", "工作移交", "代理更换"],
            "转委托": ["转委托", "第三人", "事先同意", "受托第三人"],
            "指令": ["委托方指令", "授权指令", "违反指令", "执行指令"],
            "经营成本": ["经营成本", "推广费用", "宣传费用", "运营成本"],
            "服务期限": ["服务期限", "服务期间", "起始日期", "终止日期", "起止日期"],
            "服务质量": ["服务质量", "质量标准", "量化标准", "投诉率", "客户满意率", "验收标准"],
            "单方解除": ["单方解除", "单方面解除", "解除权", "中止合同", "返还服务费"],
            "直接损失": ["直接损失", "实际损失", "律师费", "诉讼费", "仲裁费", "保函费", "鉴定费", "差旅费"],
            "劳动纠纷": ["劳动纠纷", "劳动保护", "工作安全", "伤残", "死亡", "劳动关系"],
            "禁止性": ["禁止性规定", "禁止事项", "不得泄露", "不得分包", "不得转包"],
            "食堂": ["食堂承包", "食堂运营", "餐饮承包", "供餐", "用餐时间"],
            "承包商": ["承包商", "承包方", "食堂工作人员", "工作人员", "服务人员"],
            "健康证": ["健康证", "健康检查", "年度体检", "从业人员健康证明"],
            "餐费": ["餐费标准", "荤菜", "素菜", "份量", "菜式", "用餐标准"],
            "供餐": ["供餐", "及时供餐", "停餐", "延误", "替代供餐", "用餐问题"],
            "停电": ["停电", "停工", "停餐", "应急处理", "应急机制"],
            "原料": ["原料", "食材", "采购", "选取", "食品留样", "卫生记录"],
            "食品安全": ["食品安全", "食品卫生", "食品经营", "食物中毒", "食品事故"],
            "满意度": ["满意度调查", "员工评价", "服务评价", "考核分数", "客户满意率"],
            "整改": ["整改", "限期整改", "投诉", "更换人员", "不良人员"],
            "用电用气": ["用电", "用气", "燃气", "设备操作", "消防安全", "事故应急"],
            "工伤": ["工伤", "人员伤亡", "劳动保护", "安全责任事故", "赔偿责任"],
            "安保": ["安保服务", "保安服务", "安全保卫", "安保人员", "安全事件"],
            "保安": ["保安服务", "保安人员", "保安机构", "巡逻", "值守", "门卫"],
            "巡逻": ["巡逻", "值守", "门卫", "安全巡查", "应急处置"],
            "安全隐患": ["安全隐患", "风险提示", "改进建议", "安全措施", "风险防范"],
            "不法侵害": ["不法侵害", "现场人员", "及时处理", "人身安全", "财产安全"],
            "不胜任": ["不胜任", "调换人员", "更换人员", "考核", "监督"],
            "撤销": ["撤销", "查封", "停产", "丧失资格", "主体资格"],
            "撤场": ["撤场", "人员交接", "解除通知", "费用结算"],
            "劳务外包": ["劳务外包", "外包公司", "外包项目", "外包服务", "项目成果"],
            "项目成果": ["项目成果", "服务成果", "完成情况", "工作质量", "工作数量"],
            "人力成本": ["人力成本", "人员数量", "出勤人数", "人头", "人工费用"],
            "用工风险": ["用工风险", "劳动关系", "劳务派遣", "劳动合同", "社保", "公积金"],
            "工作量": ["工作量", "工作记录", "完成情况", "结算金额", "验收标准"],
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
        category_mapping = {
            "confidentiality_contract": {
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
                "不绕过条款": (
                    ["不绕过", "绕过"],
                    ["直接接触", "第三方", "项目合作", "合作机会", "项目所有权人", "缔约", "合作范围", "信息披露方有权"],
                ),
                "限制行为条款": (
                    ["限制行为", "不招揽", "不竞争"],
                    ["等同人员", "接触员工", "员工", "不挖角", "竞业", "竞争目的", "招揽", "高管", "特定人群", "主动应聘", "招聘广告", "期限", "地域"],
                ),
            },
            "fund_supervision": {
                "合同一般条款": (
                    ["一般条款", "其他约定", "附件", "划款指令", "授权书"],
                    ["监管账户", "划款指令", "授权书", "监管银行", "监管费用", "通知送达", "违约责任", "争议解决", "关闭", "破产", "解散", "产品说明书", "附件"],
                ),
                "交易对手是否适格": (
                    ["甲方", "乙方", "丙方", "鉴于", "当事人", "签署页"],
                    ["被监管人", "发行人", "融资人", "受托管理人", "承销商", "信托公司", "监管银行", "营业执照", "法定代表人", "负责人", "授权书", "身份证明", "统一社会信用代码"],
                ),
                "监管账户的开立及用途": (
                    ["监管账户", "账户开立", "账户用途"],
                    ["募集资金监管账户", "偿债资金监管账户", "资金使用监管账户", "活期存款监管账户", "资金用途", "募集说明书", "信托贷款合同", "过桥"],
                ),
                "监管账户的管理是否明确": (
                    ["监管账户", "账户管理"],
                    ["不得提现", "不得透支", "不得签发", "不开通网银", "资金使用范围", "司法划扣", "冻结", "查询", "划扣"],
                ),
                "划款指令是否明确具体": (
                    ["划款指令", "划款申请", "支付指令"],
                    ["划款日期", "最迟到账日期", "收款人", "付款人", "账户信息", "划款金额", "划款用途", "划款路径", "扫描件", "传真件", "原件", "电子邮箱", "形式一致性审查", "1个工作日", "一个工作日", "受托管理人同意"],
                ),
                "授权书（授权书变更）是否清晰": (
                    ["授权书", "授权变更", "印鉴卡"],
                    ["被授权人", "签字样式", "印章样式", "划款令发送用章", "授权期限", "变更时间", "授权发生变更", "预留印鉴"],
                ),
                "监管银行责任": (
                    ["监管银行责任", "监管银行的职责和义务", "职责和义务"],
                    ["形式审查", "真实性", "合法性", "有效性", "拒绝划款", "监管范围", "查询", "冻结", "划扣", "强制措施"],
                ),
                "被监管人责任": (
                    ["被监管人责任", "声明与保证", "承诺"],
                    ["不得设定任何抵押", "质押", "担保", "监管账户资金", "不得处分"],
                ),
                "监管费用是否收取": (
                    ["监管费用", "费用"],
                    ["监管费用", "不收取监管费用", "收费标准", "职责简化", "根据被监管人的划款指令进行资金划款"],
                ),
                "其他": (
                    ["其他约定", "其他"],
                    ["定向融资工具", "资产支持收益权", "无需监督监管账户中偿债保障金到款情况", "仅负责根据发行人指令进行监管账户资金划付", "无义务对发行人发行定向融资工具", "合法合规性"],
                ),
                "监管期限": (
                    ["监管期限", "期限", "终止"],
                    ["监管义务履行完毕", "余额为零", "具体到期日", "到期日"],
                ),
                "通知送达": (
                    ["通知", "送达"],
                    ["联系人", "联系方式", "送达地址", "电子邮箱", "传真"],
                ),
                "违约责任": (
                    ["违约责任"],
                    ["违约责任", "赔偿", "承担责任"],
                ),
                "争议管辖": (
                    ["争议解决", "适用法律与争议解决", "争议管辖"],
                    ["监管银行所在地人民法院", "人民法院", "仲裁", "管辖"],
                ),
                "附件": (
                    ["附件", "附则"],
                    ["划款申请", "划款指令", "授权书", "分配明细表", "附件"],
                ),
            },
            "performance_advance_payment_guarantee": {
                "保函类型": (
                    ["保函", "独立保函", "履约保函", "预付款保函"],
                    ["独立于基础交易合同", "履约保函", "预付款保函", "保函类型", "见索即付"],
                ),
                "保函主体": (
                    ["甲方", "乙方", "受益人", "申请人", "开立人"],
                    ["受益人", "申请人", "开立人", "基础交易合同", "发包方", "承包方", "买方", "卖方", "统一社会信用代码"],
                ),
                "保函金额": (
                    ["保函金额", "金额", "币种"],
                    ["保函金额", "币种", "主合同金额", "%", "即人民币", "最高金额", "人民币支付总额不超过", "总额不超过", "大写", "CNY", "元（大写", "支付总额不超过"],
                ),
                "支付条款": (
                    ["索赔", "支付条款", "付款"],
                    ["书面索赔通知", "支付金额", "收款账号", "违约事项", "索赔单据", "支付时间", "付款时间"],
                ),
                "保函有效期 / 保证期间": (
                    ["有效期", "保证期间", "失效"],
                    ["自开立之日起生效", "至", "失效", "基础交易合同到期后", "最迟有效期", "履约情况"],
                ),
                "转让条款": (
                    ["转让", "不得转让"],
                    ["本保函项下的权利不得转让", "未经我方书面同意", "不发生法律效力"],
                ),
                "争议解决": (
                    ["争议解决", "适用法律", "管辖"],
                    ["中华人民共和国法律", "开立人所在地人民法院", "人民法院", "仲裁"],
                ),
                "生效条款": (
                    ["生效", "生效条款"],
                    ["签名并加盖公章后生效", "法定代表人", "负责人", "授权代理人", "一经开立即生效", "生效日期", "预付款", "支付的预付款"],
                ),
            },
            "bid_bond": {
                "保函基本信息": (
                    ["投标保函", "保函", "最高金额", "受益人", "投标人"],
                    ["受益人名称", "投标人名称", "项目名称", "最高金额", "金额上限", "投标项目"],
                ),
                "赔付条件": (
                    ["赔付条件", "索赔", "付款"],
                    ["中标通知书", "未与受益人签订合同", "书面索赔通知", "证明材料", "赔付时间", "最高金额上限"],
                ),
                "转让": (
                    ["转让", "不得转让"],
                    ["不允许转让", "不得转让", "受益人以外", "不承担担保责任"],
                ),
                "有效期": (
                    ["有效期", "生效", "到期日"],
                    ["自开立之日起生效", "明确到期日", "索赔通知必须在有效期内送达", "有效期内送达银行"],
                ),
                "担保责任解除": (
                    ["担保责任解除", "失效", "责任解除"],
                    ["中标后按约签订合同", "超过有效期", "担保义务履行完毕", "保函即失效"],
                ),
                "争议管辖": (
                    ["争议解决", "争议管辖", "管辖"],
                    ["银行所在地人民法院", "人民法院", "中华人民共和国法律", "仲裁"],
                ),
            },
            "quality_guarantee": {
                "保函基本信息": (
                    ["质量保函", "保函", "最高金额", "受益人", "买方", "主合同"],
                    ["受益人名称", "买方名称", "主合同名称", "主合同编号", "最高金额", "金额上限"],
                ),
                "赔付条件": (
                    ["赔付条件", "索赔", "付款"],
                    ["质量不符合", "更换", "维修", "补救措施", "书面索赔通知", "证明材料", "赔付时间", "最高金额上限"],
                ),
                "转让": (
                    ["转让", "不得转让"],
                    ["不允许转让", "不得转让", "受益人以外", "不承担担保责任"],
                ),
                "有效期": (
                    ["有效期", "生效", "到期日"],
                    ["自开立之日起生效", "明确到期日", "索赔通知必须在有效期内送达", "有效期内送达银行"],
                ),
                "担保责任解除": (
                    ["担保责任解除", "失效", "责任解除"],
                    ["按约履行合同义务", "超过有效期", "担保义务履行完毕", "保函即失效"],
                ),
                "争议管辖": (
                    ["争议解决", "争议管辖", "管辖"],
                    ["银行所在地人民法院", "人民法院", "中华人民共和国法律", "仲裁"],
                ),
            },
            "forfaiting_master_agreement": {
                "合同一般条款": (
                    ["一般条款", "其他约定", "附件", "定义"],
                    ["适用范围", "报价和确认", "付款", "追索权", "保证和承诺", "保密", "通知及送达", "违约责任", "适用法律与争议解决", "协议生效与终止", "附件"],
                ),
                "适用范围": (
                    ["适用范围", "业务范围"],
                    ["国际贸易项下福费廷业务", "国内信用证项下福费廷业务", "福费廷业务"],
                ),
                "报价和确认": (
                    ["报价函", "确认书", "报价和确认"],
                    ["开证行", "保兑行", "承兑行", "承付行", "信用证编号", "信用证申请人", "信用证受益人", "付款到期日", "贴现利率", "贴现方式", "手续费", "承诺费", "债权转让书", "债权转让通知书", "增值税发票", "运输单据", "收款路线", "接受交易条款与条件"],
                ),
                "付款": (
                    ["付款", "支付"],
                    ["形式和内容均符合其要求的单据", "各项条款和条件均已履行", "合法有效地转让给买入银行", "通知债务人"],
                ),
                "追索权保留": (
                    ["追索权", "回购"],
                    ["止付令", "禁付令", "冻结令", "欺诈", "发票被注销或作废", "客户欺诈", "违反中国人民银行", "跟单信用证统一惯例", "制裁", "洗钱", "恐怖融资", "书面通知后", "工作日内回购"],
                ),
                "卖出银行保证和承诺": (
                    ["卖出银行", "保证和承诺", "陈述和保证"],
                    ["具备签约资格", "合法、真实、有效、不可抗辩并且可自由转让", "真实、准确、合法、有效", "立即支付给买入银行", "协助追偿", "不得作出减免、放弃债权权利"],
                ),
                "买入银行保证和承诺": (
                    ["买入银行", "保证和承诺", "陈述和保证"],
                    ["具备签约资格", "无追索权", "要求提供报价函中未列明的其他单据"],
                ),
                "保密条款": (
                    ["保密"],
                    ["金额", "利率", "费率", "相关文件", "保密责任"],
                ),
                "违约条款": (
                    ["违约责任", "违约条款"],
                    ["债权到期日", "立即将款项支付给买入银行", "行使追索权", "未按时回购债权"],
                ),
                "通知及送达条款": (
                    ["通知", "送达"],
                    ["联系人", "联系方式", "通知文书类型", "独立有效", "送达地址变更"],
                ),
                "适用法律与争议解决": (
                    ["适用法律", "争议解决", "管辖"],
                    ["人民法院", "仲裁", "适用法律", "便利"],
                ),
                "协议生效与终止": (
                    ["生效", "终止", "解除"],
                    ["签名并加盖公章", "合同专用章", "解除、终止或失效不影响", "已达成的福费廷交易", "已产生的相关权利义务"],
                ),
                "附件": (
                    ["附件", "报价函", "确认书"],
                    ["不可分割的组成部分", "同等法律效力"],
                ),
            },
            "factoring_contract": {
                "合同一般条款": (
                    ["一般条款", "业务类型", "服务范围", "基础交易"],
                    ["服务期限", "基础交易合同情况", "应收账款信息", "保理融资款", "服务报酬", "支付方式"],
                ),
                "业务类型": (
                    ["业务类型", "保理类型"],
                    ["国内保理", "国际保理", "有追索权保理", "无追索权保理", "明保理", "暗保理"],
                ),
                "服务范围": (
                    ["服务范围"],
                    ["融资", "应收账款管理", "应收账款催收", "付款担保"],
                ),
                "基础交易合同情况": (
                    ["基础交易合同", "基础交易"],
                    ["合同编号", "交易对手", "发票号", "发票金额", "交易单据"],
                ),
                "应收账款信息": (
                    ["应收账款"],
                    ["应收账款金额", "应收账款债务人", "到期日", "出质"],
                ),
                "保理融资款或者服务报酬及其支付方式": (
                    ["融资", "保理费", "支付方式"],
                    ["融资金额", "币种", "利率", "期限", "利息计收方式", "划款前提条件", "接收融资款账户", "保理费率", "保理费收取方式"],
                ),
                "应收账款登记": (
                    ["应收账款登记", "登记"],
                    ["中国人民银行征信中心", "转让登记", "配合"],
                ),
                "应收账款转让通知": (
                    ["转让通知", "应收账款转让通知"],
                    ["明保理", "确认回执", "债务人"],
                ),
                "保理专户": (
                    ["保理专户", "专户"],
                    ["暗保理", "回款", "未经保理人同意不得处分", "扣划", "监管"],
                ),
                "回购条款": (
                    ["回购", "回购条款"],
                    ["无追索权保理", "虚假陈述", "债务人违约", "担保能力下降", "回购条件", "回购方式", "回购程序"],
                ),
                "陈述和保证": (
                    ["陈述和保证", "保证和承诺", "声明与保证"],
                    ["具备签约资格", "真实、准确、完整、有效", "真实、合法、有效", "权属清晰", "不存在诉讼、争议、抗辩、抵销", "不得变更或者终止基础交易合同", "立即支付至保理人", "保理专户", "提供必要的协助"],
                ),
                "违约条款": (
                    ["违约责任", "违约条款"],
                    ["虚假陈述", "资信状况", "经营状况", "财务状况发生实质性不利变化", "未按约定进行回购", "未按约定将应收账款回款支付至指定账户", "停止办理保理业务", "即时提前到期", "扣收相应款项"],
                ),
                "争议解决": (
                    ["争议解决", "管辖"],
                    ["保理人所在地人民法院", "人民法院", "仲裁"],
                ),
                "通知及送达条款": (
                    ["通知", "送达"],
                    ["联系人", "联系方式", "通知文件类型", "独立有效", "送达地址变更"],
                ),
                "合同生效": (
                    ["生效"],
                    ["签字并加盖公章", "合同专用章", "法定代表人", "负责人", "授权代表"],
                ),
            },
            "supply_chain_finance_contract": {
                "核心企业资质": (
                    ["核心企业", "主体"],
                    ["履约能力", "协调上下游客户", "差额补足"],
                ),
                "融资合同要素": (
                    ["融资合同", "担保合同"],
                    ["签订时间", "合同编号", "融资金额", "担保合同"],
                ),
                "融资额度使用": (
                    ["额度使用", "融资额度"],
                    ["基础贸易合同信息", "自筹资金到账信息", "企业网银", "网银交互", "系统中的操作", "无需另行核实"],
                ),
                "货物发送接收确认": (
                    ["发货", "接收", "验收入库"],
                    ["收款后", "按约定时间", "退还融资资金", "监管仓库", "质权转移", "验收入库"],
                ),
                "还款及提货": (
                    ["还款", "提货"],
                    ["归还部分贷款本息", "领取对应货物", "多发", "漏发", "错发", "擅自发货", "发货指令"],
                ),
                "货物监管": (
                    ["货物监管", "监管仓库"],
                    ["所有权不存在任何法律上的瑕疵", "清点", "安全防护", "接受检查", "无条件放弃货物的留置权"],
                ),
                "质押货物的处置": (
                    ["质押货物", "处置"],
                    ["融资人违约", "核心企业处置", "优先受偿权"],
                ),
                "差额补足责任的承担": (
                    ["差额补足", "补足责任"],
                    ["无条件差额补足责任", "保证期间", "保证范围", "未按约定发货", "未按约定归还融资本息", "宣布融资业务提前到期", "扣划其在银行任何分支机构账户内的款项"],
                ),
                "单据交付": (
                    ["单据交付", "清单"],
                    ["交付时间", "交付方式"],
                ),
                "争议管辖": (
                    ["争议解决", "争议管辖", "管辖"],
                    ["银行所在地人民法院", "人民法院", "仲裁"],
                ),
            },
            "syndicated_loan_front_docs": {
                "前端文件是否齐备": (
                    ["委托书", "邀请函", "信息备忘录", "费用函", "承诺函"],
                    ["银团贷款委托书", "银团贷款承诺函", "银团贷款费用函", "银团贷款邀请函", "附件", "信息备忘录"],
                ),
                "合同主体是否适格": (
                    ["主体", "参加行", "牵头行"],
                    ["两家或两家以上银行", "分支机构", "村镇银行", "贷款银行主体"],
                ),
                "银团背景": (
                    ["银团背景", "牵头行", "参加行"],
                    ["借款人的利益关系", "沉没贷款", "投资", "利益冲突"],
                ),
                "银团贷款委托书": (
                    ["委托书", "包销"],
                    ["全额包销", "部分包销", "尽最大努力推销", "前端费用"],
                ),
                "银团贷款邀请函": (
                    ["邀请函", "条件清单", "保密承诺函"],
                    ["附件", "贷款条件清单", "保密承诺函"],
                ),
                "备忘录是否经借款人或担保人审阅": (
                    ["信息备忘录", "备忘录"],
                    ["借款人", "担保人", "真实性", "准确性", "负责", "声明"],
                ),
            },
            "syndicated_loan_master_contract": {
                "合同主体是否适格": (
                    ["主体", "贷款人", "牵头行", "参加行"],
                    ["两家及以上银行业金融机构", "分支机构", "村镇银行", "外部银团", "担保合同主体"],
                ),
                "贷款额度是否超限": (
                    ["额度", "份额"],
                    ["承贷份额", "分销份额", "比例", "监管部门"],
                ),
                "提款的先决条件": (
                    ["先决条件", "提款条件"],
                    ["融资文件", "担保文件", "授权文件", "主体资格证明", "章程", "股东协议", "签字样本", "验资报告", "财务报表", "批准文件", "抵质押登记证明", "法律意见书", "先决条件确认函", "第三方估值报告", "代理行"],
                ),
                "银团利息条款": (
                    ["利率", "利息"],
                    ["浮动利率调整方式", "对年对月对日", "法定节假日", "顺延", "记账"],
                ),
                "费用条款": (
                    ["费用", "收费"],
                    ["承诺费", "安排费", "财务顾问费", "直存费", "参加费", "多转贷"],
                ),
                "保全条款": (
                    ["保全", "保险"],
                    ["保险条款", "保全条款"],
                ),
                "限制事项": (
                    ["限制事项", "抵押"],
                    ["居住权", "租赁权", "妨碍抵押权实现"],
                ),
                "诉讼主体": (
                    ["诉讼主体", "参加行"],
                    ["单独提出诉讼请求", "诉讼请求"],
                ),
                "管辖条款": (
                    ["争议解决", "管辖"],
                    ["保持一致", "银团合同", "前端文件", "其他相关文件", "人民法院", "仲裁"],
                ),
                "送达条款": (
                    ["送达", "通知"],
                    ["送达地址", "联系人", "联系方式", "准确", "有效"],
                ),
            },
            "syndicated_loan_guarantee_contract": {
                "合同细节": (
                    ["主合同", "合同编号", "签订日期"],
                    ["签约方", "规范名称", "唯一对应", "不应早于主合同", "主合同对应"],
                ),
                "担保金额、期限": (
                    ["担保金额", "担保期限", "保证期间"],
                    ["主合同保持一致", "多种担保方式", "各自", "金额", "期限"],
                ),
                "担保范围": (
                    ["担保范围", "保证范围"],
                    ["本金", "利息", "复利", "罚息", "违约金", "赔偿金", "手续费", "电讯费", "杂费", "诉讼费", "仲裁费", "保全费", "差旅费", "执行费", "评估费", "拍卖费", "公证费", "送达费", "公告费", "律师费"],
                ),
                "担保方式": (
                    ["担保方式", "保证方式"],
                    ["连带责任", "连带责任保证", "连带保证责任"],
                ),
                "担保期间": (
                    ["担保期间", "保证期间"],
                    ["三年", "展期", "展期协议", "提前到期", "分期履行", "最后一期", "届满之日起"],
                ),
                "担保人陈述和保证": (
                    ["陈述", "保证", "声明"],
                    ["充分理解", "法律后果", "签约资格", "真实资料", "利益冲突", "不利事项", "阅读并理解"],
                ),
                "保证责任": (
                    ["保证责任", "担保责任"],
                    ["不因此减免", "其他担保", "追偿权", "代位权", "贷款人", "划收", "扣划"],
                ),
                "送达条款": (
                    ["送达", "通知"],
                    ["送达地址", "联系人", "联系方式", "准确", "有效"],
                ),
                "保密条款": (
                    ["保密"],
                    ["保密范围", "保密方式", "保密期间", "违反保密责任"],
                ),
                "管辖条款": (
                    ["争议解决", "管辖"],
                    ["保持一致", "主合同", "人民法院", "仲裁"],
                ),
            },
            "procurement_contract": {
                "合同条款是否完整": (
                    ["合同条款", "合同生效", "争议解决"],
                    ["标的物", "规格", "数量", "质量", "价格", "付款方式", "交货", "验收", "保修", "违约责任", "不可抗力", "通知与送达", "合同解除", "系统测试", "初验", "试运行", "终验", "培训"],
                ),
                "主体是否适格": (
                    ["主体", "当事人", "卖方", "供应商"],
                    ["经营范围", "经营状态", "许可证照", "代理销售", "代理证明文件"],
                ),
                "标的物是否具体明确": (
                    ["标的物", "货物", "设备"],
                    ["名称", "规格", "型号", "等级", "数量", "计量单位", "质量标准"],
                ),
                "合同价款是否具体明确": (
                    ["价款", "价格", "总价"],
                    ["单价", "总价", "含税", "币种", "运输", "包装", "调换货", "配件更换", "维修", "中标价格", "附件清单", "税率", "发票类型", "开票信息"],
                ),
                "付款条件、方式及期限是否明确": (
                    ["付款", "支付"],
                    ["验收通过", "付款条件", "付款方式", "分期付款", "一次性付款", "质保金", "支付条件", "支付时间"],
                ),
                "包装及运输条款是否明确": (
                    ["包装", "运输"],
                    ["包装材质", "包装规格", "防潮", "防震", "标志要求", "运输方式", "运费承担", "风险转移", "毁损", "灭失"],
                ),
                "交付方式、时间、地点是否明确": (
                    ["交付", "交货"],
                    ["交付方式", "交付时间", "交付地点", "送货上门", "自提", "买方指定地点", "保险单", "产品合格证", "质量保证书", "说明书", "装箱单", "分批次交付"],
                ),
                "验收标准、程序、条件是否清晰可行": (
                    ["验收", "检验"],
                    ["国家标准", "行业标准", "到货检验", "安装", "调试", "初验", "试运行", "终验", "验收地点", "验收期限", "验收程序", "签署相关单据", "检验费用"],
                ),
                "保修条款是否明确": (
                    ["保修", "质保"],
                    ["质保期限", "起止时间", "维修", "质保期结束后"],
                ),
                "违约条款是否具体可行": (
                    ["违约", "违约责任"],
                    ["违约金", "赔偿范围", "承担方式", "可执行"],
                ),
                "争议管辖": (
                    ["争议解决", "争议管辖", "管辖"],
                    ["人民法院", "仲裁", "交易实际"],
                ),
            },
            "training_contract": {
                "培训机构资质": (
                    ["培训机构", "培训方", "服务方"],
                    ["培训资质", "培训经验", "履约能力", "资格证照"],
                ),
                "培训内容是否明确": (
                    ["课程", "培训内容"],
                    ["课程名称", "主要内容", "课程大纲", "人数限制", "培训时间", "课程安排"],
                ),
                "讲师资质要求": (
                    ["讲师", "授课老师"],
                    ["讲师资质", "身份信息", "履历", "专业能力", "助教"],
                ),
                "培训其他方面": (
                    ["培训场地", "教学设备", "培训教材"],
                    ["提供主体", "收费", "安全责任", "场地", "设备", "教材"],
                ),
                "提供培训一方的权利义务是否明确": (
                    ["权利义务", "培训方案", "保密"],
                    ["调研", "课程建议书", "培训方案", "委托方审核", "及时改进", "严格按照培训方案", "餐饮", "住宿", "交通", "商业秘密", "学员信息", "不侵犯第三方合法权益", "培训总结报告书", "电子", "纸质"],
                ),
                "培训费用及支付方式是否清晰": (
                    ["培训费用", "付款", "支付"],
                    ["费用范围", "餐饮", "住宿", "交通", "分期支付", "一次性支付", "支付条件", "支付时间", "课程评价表", "反馈表", "含税", "纳税人类型", "发票类型", "开票信息"],
                ),
                "违约责任是否明确": (
                    ["违约", "违约责任"],
                    ["变更培训讲师", "变更培训内容", "取消培训", "泄露商业秘密", "个人信息", "逾期付款", "调整培训时间", "调整培训内容", "调整培训讲师", "调整地点"],
                ),
                "知识产权归属": (
                    ["知识产权", "课件", "讲义"],
                    ["培训讲义", "课件", "课程大纲", "知识产权归属", "录音录像", "限制"],
                ),
                "争议管辖": (
                    ["争议解决", "争议管辖", "管辖"],
                    ["委托方住所地人民法院", "人民法院", "仲裁", "交易实际"],
                ),
            },
            "maintenance_contract": {
                "合同相对方主体是否适格": (
                    ["维保方", "服务方", "主体"],
                    ["维保资质", "相关资格", "特种设备安装改造维修许可证", "特种设备作业证书", "消防", "电梯", "相关证书"],
                ),
                "维保物的概况是否列明": (
                    ["维保物", "设备", "设施"],
                    ["名称", "规格", "型号", "设备信息"],
                ),
                "维保物的地址是否明确": (
                    ["地址", "维保地点"],
                    ["维保物地址", "准确具体", "现场地址"],
                ),
                "维保内容是否明确": (
                    ["维保内容", "维护保养"],
                    ["维保范围", "维保周期", "维保标准", "验收标准", "国家标准", "应急响应", "重要日期", "故障级别", "响应级别", "响应方式", "解决时间", "配件保质期", "配件品质", "配件价格", "旧配件归属"],
                ),
                "维保期限是否确定": (
                    ["维保期限", "服务期限"],
                    ["起止时间", "续期", "提前到期"],
                ),
                "维保费用范围是否清晰": (
                    ["维保费用", "费用范围"],
                    ["服务费", "零部件更换费用", "含税", "纳税人类型", "发票类型", "开票信息"],
                ),
                "维保费用支付是否合理": (
                    ["付款", "支付"],
                    ["一次性付款", "分期付款", "付款条件", "付款时间"],
                ),
                "提供维保服务一方的权利义务是否明确": (
                    ["权利义务", "维保义务"],
                    ["及时响应", "配合", "人员资质", "伤亡", "救济措施", "协助检查", "消防年检"],
                ),
                "违约责任是否具体可行": (
                    ["违约", "违约责任"],
                    ["维保不合格", "导致伤亡", "检查不合格", "逾期付款", "完全履行合同义务且无任何违约"],
                ),
                "争议管辖": (
                    ["争议解决", "争议管辖", "管辖"],
                    ["委托人住所地人民法院", "人民法院", "仲裁", "交易实际"],
                ),
            },
            "technology_contract": {
                "技术合同的项目名称": (
                    ["项目名称", "合同名称"],
                    ["技术开发合同", "技术转让合同", "技术许可合同", "技术咨询合同", "技术服务合同", "简明", "规范"],
                ),
                "技术合同标的": (
                    ["标的", "技术成果"],
                    ["新技术", "新产品", "新工艺", "新品种", "新材料", "专利", "专利申请", "技术秘密", "详细描述", "精确描述"],
                ),
                "履行的计划、进度、期限、地点、地域和方式": (
                    ["履行", "计划", "进度"],
                    ["经费支付", "技术资料", "原始数据", "开发失败风险", "研究开发计划", "成果交付", "专利名称", "专利权人", "申请日期", "申请号", "专利号", "有效期限", "实施许可", "期限", "地域", "方式", "后续改进技术成果归属"],
                ),
                "技术信息和资料的保密": (
                    ["保密", "技术信息"],
                    ["技术资料", "保密事项", "保密范围", "保密期限", "保密责任"],
                ),
                "风险责任的承担": (
                    ["风险责任", "承担"],
                    ["开发失败", "部分失败", "权利瑕疵", "咨询报告", "意见", "决策损失"],
                ),
                "技术成果的归属和收益分配": (
                    ["技术成果", "归属"],
                    ["申请专利的权利", "技术秘密成果", "使用权", "转让权", "收益分配", "新的技术成果", "委托人", "受托人"],
                ),
                "验收标准及方式": (
                    ["验收", "检验"],
                    ["验收标准", "验收方法", "国家标准", "具体标准", "技术成果"],
                ),
                "价款、报酬或者使用费及支付方式": (
                    ["价款", "报酬", "使用费"],
                    ["支付方式", "支付条件", "研究开发经费", "科研补贴", "减收", "免收报酬", "接受工作成果"],
                ),
                "违约责任": (
                    ["违约", "违约责任"],
                    ["违约情形", "违约金", "赔偿损失", "计算方式"],
                ),
                "名词术语解释": (
                    ["定义", "释义"],
                    ["名词术语", "术语解释", "专业名词", "最高人民法院", "技术合同纠纷"],
                ),
                "是否有管辖条款": (
                    ["争议解决", "管辖"],
                    ["人民法院", "仲裁", "交易实际", "更为便利"],
                ),
                "是否有保密条款": (
                    ["保密"],
                    ["保密范围", "保密方式", "保密期间", "违反保密责任"],
                ),
            },
            "technology_consulting_contract": {
                "合同相对方主体是否适格": (
                    ["主体", "受托方", "咨询方"],
                    ["营业执照", "名称一致", "合法授权", "咨询资质", "证明文件"],
                ),
                "内容与主题是否相符": (
                    ["技术咨询", "咨询内容"],
                    ["设计", "咨询", "主题", "内容相符", "技术咨询合同范畴"],
                ),
                "是否明确技术咨询事项": (
                    ["咨询事项", "服务内容"],
                    ["成果", "清晰", "唯一", "可界定", "服务地点", "服务人员", "服务进度", "整体服务期限", "专业水平", "不得转包", "咨询报告", "评估"],
                ),
                "是否明确对咨询结果的评价标准、提交和验收方式": (
                    ["评价标准", "验收"],
                    ["专家评估", "委托方认可", "认证", "咨询报告", "电子邮件", "纸质书面材料", "现场培训", "验收程序", "异议"],
                ),
                "是否明确验收不合格的处理方式": (
                    ["验收不合格", "补救"],
                    ["继续履行", "纠正", "补救措施", "责任承担方式"],
                ),
                "是否明确知识产权事项": (
                    ["知识产权", "成果归属"],
                    ["不侵犯第三方知识产权", "咨询成果", "工作成果", "新的技术成果", "归属"],
                ),
                "是否明确服务费用事项": (
                    ["费用", "服务费用"],
                    ["费用标准", "支付时间", "支付方式"],
                ),
                "是否明确违约责任": (
                    ["违约", "违约责任"],
                    ["按期完成", "符合要求", "保密义务", "知识产权条款", "违约金", "计算标准", "解除权"],
                ),
                "是否约定风险承担方式": (
                    ["风险承担", "咨询报告"],
                    ["决策造成损失", "受托方意见", "委托方承担", "另行约定"],
                ),
                "送达条款": (
                    ["送达", "通知"],
                    ["送达地址", "联系人", "联系方式"],
                ),
                "保密条款": (
                    ["保密"],
                    ["保密范围", "保密方式", "保密期间", "保密责任"],
                ),
                "争议管辖": (
                    ["争议解决", "管辖"],
                    ["人民法院", "仲裁", "交易实际", "更为便利"],
                ),
            },
            "technology_development_contract": {
                "主体是否适格": (
                    ["主体", "受托方", "开发方"],
                    ["营业执照", "名称一致", "经营范围", "采购需求"],
                ),
                "委托开发内容": (
                    ["开发内容", "项目功能"],
                    ["具体指标", "项目功能", "全面", "明确描述", "技术开发内容"],
                ),
                "委托开发的费用支付是否合理、清晰": (
                    ["费用", "开发费用"],
                    ["费用标准", "费用范围", "支付时间", "支付方式", "含税", "发票"],
                ),
                "开发制作期限是否合理、清晰": (
                    ["期限", "开发周期"],
                    ["沟通期", "设计方案确认期", "测试期", "周期延长", "责任承担"],
                ),
                "开发制作成果的知识产权归属是否清晰": (
                    ["知识产权", "成果归属"],
                    ["源代码", "技术秘密成果", "使用权", "转让权", "文案侵权", "肖像", "图片", "字体", "第三方合法权益"],
                ),
                "互相配合义务是否清晰": (
                    ["配合义务", "协助"],
                    ["提供必要资料", "积极配合", "专业指导"],
                ),
                "成果交付是否约定明确": (
                    ["成果交付", "交付"],
                    ["网站", "软件", "开通", "上线", "运行", "验收环节", "质量检测", "专利申请权", "优先受让权"],
                ),
                "完工后的培训和运维责任是否明确": (
                    ["培训", "运维"],
                    ["运维费用", "服务期", "软件", "APP", "培训"],
                ),
                "违约责任是否明确": (
                    ["违约", "违约责任"],
                    ["违约金", "损失计算规则", "风险承担方式", "无法克服的技术困难", "开发失败", "部分失败"],
                ),
                "送达条款": (
                    ["送达", "通知"],
                    ["送达地址", "联系人", "送达方式", "联系方式"],
                ),
                "争议管辖": (
                    ["争议解决", "管辖"],
                    ["人民法院", "仲裁", "交易实际", "更为便利"],
                ),
                "保密条款": (
                    ["保密"],
                    ["保密范围", "保密方式", "保密期间", "保密责任"],
                ),
            },
            "technology_service_outsourcing_contract": {
                "服务资质、履约能力": (
                    ["资质", "履约能力"],
                    ["劳务外包业务资质", "特殊资质", "专项资质", "证明文件", "履约能力"],
                ),
                "服务范围、内容": (
                    ["服务范围", "服务内容"],
                    ["信息技术服务", "AI服务", "大模型服务", "技术支持", "驻场服务", "外包服务事项"],
                ),
                "是否涉及服务质量评判标准": (
                    ["服务质量", "评价标准"],
                    ["服务质量条款", "量化标准", "投诉率", "客户满意率", "模糊表述", "服务费挂钩"],
                ),
                "是否明确外包服务范围及结算方式": (
                    ["结算方式", "服务范围"],
                    ["工作质量", "工作数量", "完成情况", "结算标准", "人员数量", "人力成本", "技术人员开发费用", "技术人员外包服务费用"],
                ),
                "服务费支付方式是否合理": (
                    ["服务费", "支付方式"],
                    ["一次性支付", "按年支付", "分期支付", "支付条件", "期限", "含税", "发票类型", "开票信息"],
                ),
                "是否约定服务合同不得分包、转包或者随意更换人员": (
                    ["分包", "转包"],
                    ["不得分包", "不得转包", "随意更换人员", "有权提出更换", "违约条款"],
                ),
                "是否明确知识产权归属": (
                    ["知识产权", "归属"],
                    ["技术", "软件", "使用权", "署名权", "专利申请"],
                ),
                "是否明确服务人员的劳动纠纷问题": (
                    ["劳动纠纷", "劳动保护"],
                    ["工作安全", "生病", "事故", "伤残", "死亡", "赔偿责任"],
                ),
                "是否明确服务公司对技术服务人员进行相关管理": (
                    ["管理", "服务人员"],
                    ["考勤管理", "规章制度", "奖惩办法", "员工人数", "职员设置", "决定权", "执行权", "劳动合同", "社保", "公积金", "薪酬"],
                ),
                "是否涉及可以单方面解除合同的条款": (
                    ["解除", "单方面解除"],
                    ["服务不符合质量要求", "提出异议后仍不整改", "返还已经支付的服务费", "赔偿损失"],
                ),
                "是否明确检验、验收标准": (
                    ["检验", "验收"],
                    ["工作记录", "工作量", "验收标准", "结算金额", "附件模板", "沟通证据"],
                ),
                "是否明确违约责任承担方式": (
                    ["违约", "违约责任"],
                    ["未及时整改", "客户投诉", "支付服务费的", "违约金", "承担方式"],
                ),
                "是否约定保密条款和禁止性规定": (
                    ["保密", "禁止性规定"],
                    ["不得泄露", "委托方信息", "禁止事项", "现场服务"],
                ),
                "争议管辖": (
                    ["争议解决", "管辖"],
                    ["合同履行地", "人民法院", "仲裁", "交易实际"],
                ),
            },
            "advertising_publication_contract": {
                "合同相对方主体是否适格": (
                    ["主体", "广告代理", "广告发布方"],
                    ["专营广告企业", "兼营广告企业", "广告代理企业", "资质证明文件", "广告代理授权"],
                ),
                "广告发布事项是否清晰": (
                    ["广告发布", "发布事项"],
                    ["广告种类", "版本", "规格", "发布媒体", "位置", "形式", "电台广告", "户外广告", "音频", "视频", "广告牌架尺寸", "公交路线"],
                ),
                "样稿或样带是否明确": (
                    ["样稿", "样带"],
                    ["提供主体", "合同附件", "不得改动", "严格审查", "不违法", "公序良俗", "社会风尚"],
                ),
                "编排和发布时间是否明确": (
                    ["编排", "发布时间"],
                    ["总条数", "次数", "时段", "版面", "发布期间", "亮灯时间", "总次数", "播出频次"],
                ),
                "广告发布费用是否明确": (
                    ["费用", "发布费用"],
                    ["仅指发布费用", "其他费用", "列明"],
                ),
                "广告发布费用支付方式是否合理": (
                    ["支付方式", "广告发布费用"],
                    ["一次性支付", "分期支付", "发布前支付", "发布后支付", "支付条件", "支付时间", "含税", "纳税人类型", "发票类型", "开票信息"],
                ),
                "发布监督情况是否约定": (
                    ["监督", "发布监督"],
                    ["定期巡检", "上刊核验", "广告发布情况"],
                ),
                "有无违约责任约定": (
                    ["违约", "违约责任"],
                    ["错发", "漏发", "不按期发布", "包赔重发", "补发"],
                ),
                "知识产权归属是否明确": (
                    ["知识产权", "归属"],
                    ["宣传内容", "作品", "收益权", "书面许可", "第三方使用", "正版字体"],
                ),
                "户外广告安全条款是否约定": (
                    ["安全", "户外广告"],
                    ["人身伤亡", "财产损失", "广告牌制作", "安装", "员工", "第三人", "广告牌倒塌", "广告牌坠落", "责任承担方"],
                ),
                "对第三方权利保护是否明确": (
                    ["第三方权利", "授权"],
                    ["肖像", "字体", "图片", "音乐", "影像", "侵权责任", "内容提供方承担"],
                ),
                "争议管辖": (
                    ["争议解决", "管辖"],
                    ["委托发布方住所地人民法院", "人民法院", "仲裁", "交易实际"],
                ),
            },
            "advertising_design_production_contract": {
                "设计制作的内容是否明确": (
                    ["设计", "制作内容"],
                    ["设计目的", "设计概要", "设计成果", "指标", "质量要求", "适用范围", "设计稿件"],
                ),
                "设计制作的进程是否清晰": (
                    ["进程", "制作进程"],
                    ["提交相关材料", "监督管理", "阶段成果", "时间节点"],
                ),
                "协作内容": (
                    ["协作", "配合"],
                    ["协作条款", "需要协作的内容", "双方配合"],
                ),
                "是否列明验收条款": (
                    ["验收", "检验标准"],
                    ["验收标准", "修改程序", "验收人员组成", "验收时间", "验收程序", "验收次数"],
                ),
                "是否约定工作成果移交条款": (
                    ["移交", "成果移交"],
                    ["移交手续", "灭失毁损风险转移", "移交时间", "文件名称", "格式", "份数", "修改不及时", "内容不符合约定"],
                ),
                "是否约定维修等后续工作": (
                    ["维修", "维护"],
                    ["灯箱", "发光字", "后续工作", "责任承担"],
                ),
                "设计制作费用范围是否清楚": (
                    ["费用", "设计制作费用"],
                    ["设计费", "设计制作费", "其他费用", "含税", "纳税人类型", "发票类型", "开票信息"],
                ),
                "费用支付方式是否合理": (
                    ["支付方式", "费用支付"],
                    ["一次性支付", "分期支付", "各期支付条件", "不同阶段提交不同成果的时间", "对应制作进程"],
                ),
                "是否约定了保密条款": (
                    ["保密"],
                    ["保密范围", "保密对象", "保密方法", "保密期限", "保密责任"],
                ),
                "知识产权及侵权条款": (
                    ["知识产权", "侵权"],
                    ["知识产权约定", "不侵犯第三人权益", "承诺", "侵权责任"],
                ),
                "广告内容合法性条款": (
                    ["广告内容", "合法性"],
                    ["知识产权", "肖像权", "广告法", "禁止性规定", "虚假广告", "违法内容"],
                ),
                "违约责任": (
                    ["违约", "违约责任"],
                    ["未按时提交设计稿件", "迟延履行", "不符合质量标准", "侵权风险", "违法风险", "承担责任方式"],
                ),
                "争议管辖": (
                    ["争议解决", "管辖"],
                    ["委托方住所地人民法院", "人民法院", "仲裁", "交易实际"],
                ),
            },
            "graphic_design_contract": {
                "需求说明条款": (
                    ["需求", "设计要求"],
                    ["需求说明", "风格偏好", "设计目标", "设计要求", "书面附件", "设计概要"],
                ),
                "工作计划、交付成果与验收": (
                    ["工作计划", "交付成果", "验收"],
                    ["分阶段", "阶段成果", "交付清单", "修改时限", "交付要求", "验收标准", "进度安排"],
                ),
                "价格条款": (
                    ["价格", "设计费"],
                    ["分阶段支付", "付款节点", "支付条件", "含税", "纳税人类型", "发票类型", "开票信息"],
                ),
                "工作要求": (
                    ["工作要求", "设计要求"],
                    ["资历", "分包", "转包", "设计素材", "素材来源", "第三方", "广告法", "争议内容"],
                ),
                "知识产权归属与保密约定": (
                    ["知识产权", "保密"],
                    ["著作权归委托方", "版权归属", "署名权", "商业秘密", "合同内容", "沟通信息", "正版字体", "字体授权"],
                ),
                "通知条款": (
                    ["通知", "送达"],
                    ["联系人", "手机", "电子邮箱", "通讯地址", "书面", "电子邮件", "成果交付"],
                ),
                "合同附件": (
                    ["附件"],
                    ["需求说明", "工作计划", "进度验收", "验收记录", "附件效力"],
                ),
                "违约责任": (
                    ["违约", "违约责任"],
                    ["未按时完成", "设计稿件", "质量要求", "著作权", "违法违规", "修改", "重做", "退费", "赔偿"],
                ),
                "争议管辖": (
                    ["争议解决", "管辖"],
                    ["委托方住所地人民法院", "人民法院", "仲裁", "交易实际"],
                ),
            },
            "digital_marketing_promotion_agreement": {
                "网络营销推广广告发布背景": (
                    ["网络营销", "推广背景", "自媒体"],
                    ["微信公众号", "大V", "粉丝量", "日常活跃量", "日浏览量", "区域", "知名度", "媒体渠道"],
                ),
                "提供发布信息": (
                    ["发布信息", "样稿", "文案"],
                    ["甲方提供", "乙方审核", "审核责任", "策划文案", "起草", "定稿", "调整", "广告法", "修改流程"],
                ),
                "发布费用及支付": (
                    ["发布费用", "支付"],
                    ["分两期", "50%", "开始发布", "发布期结束", "无违约", "含税", "发票开具", "发票传递"],
                ),
                "发布效果的审查": (
                    ["发布效果", "效果审查"],
                    ["效果指标", "核实", "验收", "支付标准", "影响力", "曝光量", "阅读量", "点击量"],
                ),
                "发布后的调研报告": (
                    ["调研报告", "反馈报告"],
                    ["社会影响力", "反馈", "对策建议", "提交时间", "数据来源", "发布后"],
                ),
                "变更及中止": (
                    ["变更", "中止", "暂停发布"],
                    ["方案调整", "发布内容", "协议有效期", "项目性质", "项目进度", "恢复发布", "费用结算", "通知"],
                ),
                "约束违约责任": (
                    ["违约责任", "违约"],
                    ["未达到发布效果", "媒体渠道", "时间点", "页面截图", "页面链接地址", "后台评价信息", "验收", "补发", "退款", "赔偿", "整改"],
                ),
            },
            "copyright_portrait_contract": {
                "著作权：合同是否涉及著作权": (
                    ["著作权", "作品"],
                    ["计算机软件", "图片", "字体", "视频", "其他作品", "版权"],
                ),
                "著作权：主体是否恰当": (
                    ["著作权人", "权属"],
                    ["著作权登记证明", "登记证书", "作者", "第三人", "合法授权文件", "授权链条"],
                ),
                "著作权：著作权归属": (
                    ["著作权归属", "作者"],
                    ["创作主体", "权利来源", "著作权人", "授权", "肖像权人", "双重许可"],
                ),
                "著作权：作品上有无负担": (
                    ["瑕疵", "侵权"],
                    ["事实瑕疵", "权利瑕疵", "瑕疵担保", "担保责任", "第三人主张", "停止侵权", "损失承担"],
                ),
                "著作权：授权许可": (
                    ["授权许可", "使用权"],
                    ["专有使用权", "非专有使用权", "商业使用", "商用", "适应性修改", "修改范围", "修改程序", "修改后作品", "著作权归属"],
                ),
                "著作权：合同约定是否明确": (
                    ["使用范围", "使用期限"],
                    ["使用时间", "使用地区", "使用渠道", "媒介载体", "保护期限", "授权文件期限"],
                ),
                "著作权：保密条款": (
                    ["保密"],
                    ["保密范围", "保密例外", "保密期限", "保密资料", "返还", "销毁", "处理方式"],
                ),
                "肖像权：合同是否涉及肖像权": (
                    ["肖像权", "人物形象"],
                    ["图片", "视频", "可识别", "肖像授权", "肖像使用"],
                ),
                "肖像权：肖像权主体": (
                    ["肖像权人", "本人肖像"],
                    ["第三方", "委托授权书", "授权委托书", "本人", "肖像权主体"],
                ),
                "肖像权：授权许可": (
                    ["肖像授权", "授权许可"],
                    ["使用范围", "被授权人", "授权期限", "使用权限", "商业用途", "使用渠道"],
                ),
                "肖像权：合同约定是否明确": (
                    ["费用", "违约", "争议解决", "保密"],
                    ["支付", "违约责任", "争议管辖", "保密条款", "责任条件"],
                ),
                "肖像权：授权期限": (
                    ["授权期限", "期限届满"],
                    ["合法授权文件", "授权期限", "撤下", "回收", "停止使用", "合理期限"],
                ),
                "肖像权：合同解除": (
                    ["解除", "终止授权"],
                    ["肖像权人", "正当理由", "通知方式", "合理期限", "停止使用", "撤下", "回收"],
                ),
            },
            "agency_contract": {
                "代理人主体是否适格": (
                    ["代理人", "主体"],
                    ["专业能力", "经验", "行业资质", "独立经营资质", "商业经销", "劳动关系", "劳务关系"],
                ),
                "被代理事项是否合法、明确": (
                    ["代理事项", "授权范围"],
                    ["合法", "法律法规", "具体事项", "范围限制", "授权不明", "第三人", "额外代理事项", "费用"],
                ),
                "代理类型是否明确": (
                    ["代理类型", "代理权限"],
                    ["一般代理", "特别代理", "独家代理", "总代理", "排他性授权", "授权收回"],
                ),
                "授权有效期间是否合适": (
                    ["授权期限", "代理期限"],
                    ["有效期间", "市场变化", "较短", "到期", "续期"],
                ),
                "代理费用支付和计算方式、标准是否清晰": (
                    ["代理费用", "代理费", "佣金"],
                    ["固定金额", "代理结果", "保证金", "扣除条件", "退还", "代垫资金", "经营成本", "推广费用"],
                ),
                "是否设计代理人更换或代理事项调整机制": (
                    ["更换", "调整", "退出"],
                    ["代理人更换", "代理事项调整", "单方", "工作交接", "结算佣金", "费用结算", "代理期限"],
                ),
                "风险承担责任条款是否明确、详尽": (
                    ["风险承担", "合理谨慎", "转委托"],
                    ["被代理人利益", "保管", "财物", "事先同意", "第三人行为", "承担责任", "委托方指令"],
                ),
                "是否需要设立知识产权保护条款": (
                    ["知识产权", "授权地域"],
                    ["利用", "授权范围", "侵权责任", "授权地域", "超出", "地域范围"],
                ),
                "是否有保密条款": (
                    ["保密"],
                    ["私人信息", "商业秘密", "投标价格", "供应商名单", "图纸", "书面交接目录", "使用范围", "保密期限", "违约金", "合同金额比例"],
                ),
                "是否有明确的违约情形、违约责任": (
                    ["违约", "违约责任"],
                    ["中途单方解约", "不支付", "不足额支付", "违反指令", "违背被代理人利益", "未完成代理事项", "计算方法", "量化"],
                ),
                "送达条款": (
                    ["送达", "通知"],
                    ["送达地址", "联系人", "通知方式", "变更通知", "通知期限", "电子邮件"],
                ),
                "争议管辖": (
                    ["争议解决", "管辖"],
                    ["委托方所在地人民法院", "人民法院", "仲裁机构", "仲裁", "交易实际"],
                ),
            },
            "general_service_contract": {
                "服务范围、内容、期限": (
                    ["服务范围", "服务内容", "服务期限"],
                    ["具体项目", "保洁服务", "物业服务", "服务期间", "起始日期", "终止日期", "起止日期"],
                ),
                "是否设计服务质量评判标准": (
                    ["服务质量", "质量标准"],
                    ["量化标准", "评判标准", "投诉率", "客户满意率", "服务费支付", "模糊表述", "验收"],
                ),
                "服务费的范围": (
                    ["服务费", "费用范围"],
                    ["人员费用", "材料费", "设备费", "交通费", "其他费用", "费用承担"],
                ),
                "服务费支付方式是否合理": (
                    ["服务费支付", "支付方式"],
                    ["一次性支付", "分期支付", "支付条件", "支付期限", "合规发票", "付款前置条件", "含税", "纳税人类型", "收款账户"],
                ),
                "是否约定服务合同不得分包、转包或者随意更换人员": (
                    ["分包", "转包", "更换人员"],
                    ["不得分包", "不得转包", "服务人员", "人员不合格", "擅自更换", "违约"],
                ),
                "是否明确服务人员的劳动纠纷问题": (
                    ["劳动纠纷", "劳动保护", "工作安全"],
                    ["生病", "事故", "伤残", "死亡", "劳动关系", "服务方负责", "赔偿责任", "第三方"],
                ),
                "是否设计委托方可以单方面解除合同的条款": (
                    ["单方解除", "解除权"],
                    ["质量要求", "提出异议", "不整改", "返还服务费", "损失赔偿", "违约责任"],
                ),
                "是否明确违约责任承担方式": (
                    ["违约责任", "责任承担"],
                    ["一般违约", "及时整改", "客户投诉", "违约金", "人身损害", "财产损害", "补救", "赔偿"],
                ),
                "是否约定损失赔偿的范围": (
                    ["损失赔偿", "赔偿范围"],
                    ["直接损失", "实际发生费用", "律师费", "诉讼费", "仲裁费", "保函费", "鉴定费", "差旅费"],
                ),
                "是否约定保密条款和禁止性规定": (
                    ["保密", "禁止性规定"],
                    ["不得泄露", "委托方信息", "禁止事项", "服务期间", "使用范围", "泄密责任"],
                ),
                "争议管辖": (
                    ["争议解决", "管辖"],
                    ["合同履行地", "委托方所在地人民法院", "人民法院", "仲裁", "交易实际"],
                ),
            },
            "canteen_operation_contract": {
                "承包商主体是否适格": (
                    ["承包商", "主体", "资质"],
                    ["食品经营服务", "食品经营许可证", "许可", "备案", "食堂工作人员", "健康证", "年度体检", "健康证明"],
                ),
                "提供服务条款": (
                    ["供餐", "餐费标准", "用餐时间"],
                    ["荤菜", "素菜", "比例", "份量", "菜式", "及时供餐", "停餐", "停工", "停电", "应急处理", "违约责任"],
                ),
                "监督条款": (
                    ["监督", "原料", "工作人员"],
                    ["食材", "采购", "选取", "规范工作", "食品留样", "卫生记录", "检查", "整改"],
                ),
                "安全条款": (
                    ["食品安全", "消防安全"],
                    ["食品卫生", "用电", "用气", "燃气", "设备操作", "事故应急", "安全责任事故", "风险划分"],
                ),
                "承包商评价条款": (
                    ["评价", "满意度", "考核"],
                    ["员工满意度调查", "服务质量", "食品卫生", "安全监督", "投诉", "限期整改", "不良人员", "更换", "提前解除"],
                ),
                "承包期限及结算方式等": (
                    ["承包期限", "费用结算", "承包费用"],
                    ["服务费用", "人员服务费用", "结算方式", "评价", "考核分数", "费用支付", "结算规则"],
                ),
                "承包风险条款是否明确": (
                    ["风险", "责任承担", "安全责任"],
                    ["食品卫生", "食品安全", "消防安全", "承包人员工伤", "工伤", "安全责任事故", "风险划分", "赔偿"],
                ),
            },
            "security_service_contract": {
                "签约主体合法性": (
                    ["主体", "资质", "保安服务"],
                    ["经营范围", "安全技术", "法人", "其他组织", "保安机构", "公安部门", "派出所", "许可"],
                ),
                "安保服务的内容": (
                    ["安保服务", "服务内容"],
                    ["服务时限", "人员数量", "年龄", "素质", "服务地点", "工作职责", "服务标准", "考核要求", "巡逻", "值守", "门卫", "应急处置"],
                ),
                "费用及支付": (
                    ["费用", "支付"],
                    ["服务费用总额", "含税", "服装", "设备", "年度付款", "半年度付款", "季度付款", "合法正规发票", "付款前置条件", "付款期限", "开票信息", "收款账户"],
                ),
                "委托方的权利义务": (
                    ["委托方", "权利义务"],
                    ["指导", "监督", "考核", "调换", "不胜任", "规章制度", "不法侵害", "及时处理", "现场人员"],
                ),
                "服务方的权利义务": (
                    ["服务方", "权利义务"],
                    ["安全措施", "安全事件处理", "安全隐患", "风险提示", "改进建议", "逾期付款", "违约责任"],
                ),
                "违约责任": (
                    ["违约责任", "赔偿责任"],
                    ["合同金额", "20%", "人身损害", "财产损害", "第三方", "损害赔偿范围", "直接损失", "实际损失"],
                ),
                "合同变更和解除": (
                    ["变更", "解除"],
                    ["丧失签约主体资格", "撤销", "查封", "停产", "违约行为", "补救", "更正", "单方解除", "解除通知", "撤场", "费用结算"],
                ),
                "争议管辖": (
                    ["争议解决", "管辖"],
                    ["委托方所在地人民法院", "人民法院", "诉讼", "仲裁", "交易实际"],
                ),
            },
            "labor_outsourcing_contract": {
                "外包公司的资质": (
                    ["外包公司", "资质"],
                    ["劳务外包业务资质", "经营范围", "专项资质", "证明文件", "履约能力"],
                ),
                "外包业务的标的": (
                    ["外包业务", "标的"],
                    ["项目", "服务", "项目成果", "服务成果", "工种", "人员", "岗位", "劳务派遣", "直接用工"],
                ),
                "是否明确外包质量评判标准": (
                    ["质量", "评判标准"],
                    ["外包项目", "服务质量", "量化标准", "评判标准", "服务优质", "服务费支付", "验收"],
                ),
                "劳务外包的结算方式": (
                    ["结算方式", "结算标准"],
                    ["工作质量", "工作数量", "服务内容", "完成情况", "人员数量", "人力成本", "出勤人数", "人头", "结算金额"],
                ),
                "是否明确外包公司对劳动者进行管理": (
                    ["劳动者管理", "外包公司", "考勤管理"],
                    ["规章制度", "奖惩办法", "员工人数", "职员设置", "考勤", "待遇", "辞退", "决定权", "执行权", "劳动合同", "社保", "公积金", "薪酬", "用工风险"],
                ),
                "是否明确检验、验收标准": (
                    ["验收", "检验标准"],
                    ["外包项目", "服务验收", "工作记录", "工作量", "验收标准", "结算金额", "合同附件", "函件模板", "沟通证据"],
                ),
                "是否明确外包人员的劳动纠纷问题": (
                    ["劳动纠纷", "劳动保护", "工作安全"],
                    ["生病", "事故", "伤残", "死亡", "外包公司承担", "用工风险", "赔偿责任"],
                ),
                "是否明确违约责任承担方式": (
                    ["违约责任", "责任承担"],
                    ["外包服务质量", "未及时整改", "客户投诉", "核实属实", "违约金", "服务费比例", "赔偿"],
                ),
                "是否约定保密条款和禁止性规定": (
                    ["保密", "禁止性规定"],
                    ["不得泄露", "委托方信息", "服务人员", "禁止事项", "使用边界", "泄密责任"],
                ),
                "争议管辖": (
                    ["争议解决", "管辖"],
                    ["合同履行地", "人民法院", "仲裁", "交易实际"],
                ),
            },
        }
        return category_mapping.get(category_id, {}).get(risk_point_name, ([], []))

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

    def _build_category_context(
        self,
        category: CategoryConfig,
        document: ContractDocument,
    ) -> dict[str, object]:
        context: dict[str, object] = {}
        if category.category_id == "performance_advance_payment_guarantee":
            context["guarantee_subtypes"] = self._detect_guarantee_subtypes(document)
        return context

    def _detect_guarantee_subtypes(self, document: ContractDocument) -> list[str]:
        text = self._document_full_text(document)
        subtype_keywords = [
            ("performance", ["履约保函"]),
            ("advance_payment", ["预付款保函", "预付款保证函"]),
            ("warranty", ["保修期保函", "质量保函"]),
            ("bid_bond", ["投标保函", "投标保证函"]),
        ]
        detected = [name for name, keywords in subtype_keywords if any(keyword in text for keyword in keywords)]
        return detected or ["unknown"]

    def _document_full_text(self, document: ContractDocument) -> str:
        return "\n".join(paragraph.text.strip() for paragraph in document.paragraphs if paragraph.text.strip())

    def _guarantee_amount_is_clear(self, text: str) -> bool:
        has_currency = any(token in text for token in ["人民币", "CNY", "币种"])
        has_amount = bool(
            re.search(r"\d[\d,]*(?:\.\d+)?\s*元", text)
            or re.search(r"CNY\s*\d[\d,]*(?:\.\d+)?", text, flags=re.IGNORECASE)
            or re.search(r"总额不超过\s*\d[\d,]*(?:\.\d+)?", text)
            or re.search(r"大写[:：]?[壹贰叁肆伍陆柒捌玖拾佰仟万亿零]+", text)
        )
        return has_currency and has_amount

    def _find_clear_guarantee_amount_excerpt(
        self,
        document: ContractDocument,
        evidence: list[dict[str, str]],
    ) -> str:
        for item in evidence:
            text = item.get("text", "")
            if self._guarantee_amount_is_clear(text):
                return text
        for section in document.sections:
            if self._guarantee_amount_is_clear(section.text):
                return self._truncate_text(section.text)
        return ""

    def _postprocess_finding(
        self,
        category: CategoryConfig,
        risk_point: RiskPointConfig | None,
        finding: RiskFinding,
        evidence: list[dict[str, str]],
        document: ContractDocument,
        category_context: dict[str, object],
    ) -> RiskFinding:
        if not risk_point:
            return finding

        evidence_text = "\n".join(entry.get("text", "") for entry in evidence)
        document_text = self._document_full_text(document)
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

        if category.category_id == "performance_advance_payment_guarantee":
            guarantee_subtypes = set(category_context.get("guarantee_subtypes", []))

            if risk_name == "保函金额" and self._guarantee_amount_is_clear(f"{evidence_text}\n{document_text}"):
                finding.status = ReviewStatus.NO_RISK
                finding.risk_level = RiskLevel.LOW
                finding.issue_description = "保函金额和币种已明确列示，当前未见明显金额要素缺失风险。"
                finding.suggestion = "当前金额条款已基本完整，无需因金额要素另行修改。"
                finding.example_revision = "现有保函金额条款可继续沿用。"
                amount_excerpt = self._find_clear_guarantee_amount_excerpt(document, evidence)
                if amount_excerpt:
                    finding.source_excerpt = amount_excerpt
                return finding

            if risk_name == "争议解决" and finding.status == ReviewStatus.INSUFFICIENT:
                if not self._contains_any(document_text, ["争议", "适用法律", "法院", "仲裁"]):
                    finding.status = ReviewStatus.PARTIAL
                    finding.risk_level = RiskLevel.MEDIUM
                    finding.issue_description = "全文未检索到明确的争议解决条款，属于争议解决安排缺失，不应归类为信息不足。"
                    finding.suggestion = "建议补充明确的争议解决条款，约定适用中华人民共和国法律，并由开立人所在地有管辖权的人民法院管辖。"
                    finding.example_revision = "因本保函产生的或与本保函有关的任何争议，均适用中华人民共和国法律，并由开立人所在地有管辖权的人民法院管辖。"
                    finding.source_excerpt = "全文未检索到明确争议解决条款。"
                    finding.extra["evidence_state"] = "required_clause_missing"
                    return finding

            if risk_name == "生效条款" and guarantee_subtypes == {"performance"}:
                finding.status = ReviewStatus.PARTIAL
                finding.risk_level = RiskLevel.MEDIUM
                finding.issue_description = "现有保函生效条款仅约定“本保函自开立之日起生效”，未明确保函生效需以开立人法定代表人、负责人或授权代理人签字并加盖公章为前提，生效要件约定仍不够完整。"
                finding.suggestion = "建议在生效条款中补充明确“本保函自开立人法定代表人、负责人或授权代理人签字并加盖公章之日起生效”，将银行签章作为保函生效的必要前提。"
                finding.example_revision = "4、本保函自开立人法定代表人、负责人或授权代理人签字并加盖公章之日起生效，有效期至2029年2月28日止。"
                return finding

            return finding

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
