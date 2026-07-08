from __future__ import annotations

import json
import re

from app.core.category_registry import CategoryConfig, CategoryRegistry
from app.core.llm import LLMClient
from app.core.models import CategoryCandidate, ClassificationResult, ContractDocument


class ContractClassifier:
    RECALL_LIMIT = 5

    def __init__(self, registry: CategoryRegistry, llm_client: LLMClient | None = None) -> None:
        self.registry = registry
        self.llm_client = llm_client

    async def classify(self, document: ContractDocument) -> ClassificationResult:
        configs = self.registry.list_configs()
        if not configs:
            raise RuntimeError("No category configs loaded")

        scored = self._score_configs(document, configs)
        recalled = self._recall_configs(scored)

        if self.llm_client and self.llm_client.is_configured:
            try:
                return await self._llm_classify(document, recalled, scored)
            except Exception:
                pass

        return self._heuristic_result(scored)

    async def _llm_classify(
        self,
        document: ContractDocument,
        configs: list[CategoryConfig],
        scored: list[tuple[CategoryConfig, int, list[str]]],
    ) -> ClassificationResult:
        scored_reason_map = {
            config.category_id: self._candidate_reason(config, matches, score)
            for config, score, matches in scored
        }
        category_list = []
        for config in configs:
            category_list.append(
                {
                    "category_id": config.category_id,
                    "category_name": config.category_name,
                    "classification_description": config.classification_description,
                    "contract_description": config.contract_description,
                    "major_terms": config.major_terms,
                    "aliases": config.aliases,
                    "classification_keywords": config.classification_keywords,
                    "rule_recall_reason": scored_reason_map.get(config.category_id, ""),
                }
            )

        system_prompt = (
            "你是银行合同分类助手。"
            "你只能在给定的合同类别中做判断，不得发明新类别。"
            "你会先收到规则召回出的少量候选类别，请在这些候选中做最终判断。"
            "输出必须是 JSON，包含 category_id、category_name、reason、confidence、candidates。"
        )
        user_prompt = json.dumps(
            {
                "categories": category_list,
                "title_text": self._title_text(document),
                "leading_text": self._leading_text(document),
                "contract_text": self._document_text(document)[:18000],
            },
            ensure_ascii=False,
        )
        response = await self.llm_client.chat(system_prompt=system_prompt, user_prompt=user_prompt)
        content = response["choices"][0]["message"]["content"].strip()
        content = self._strip_json_fence(content)
        payload = json.loads(content)

        candidates = [
            CategoryCandidate(
                category_id=item["category_id"],
                category_name=item["category_name"],
                reason=item["reason"],
            )
            for item in payload.get("candidates", [])
        ]
        valid_category_ids = {config.category_id for config in configs}
        if payload["category_id"] not in valid_category_ids:
            raise RuntimeError("Model returned category outside recalled candidates")
        return ClassificationResult(
            category_id=payload["category_id"],
            category_name=payload["category_name"],
            reason=payload["reason"],
            confidence=float(payload.get("confidence", 0.0)),
            candidates=candidates,
        )

    def _heuristic_result(
        self,
        scored: list[tuple[CategoryConfig, int, list[str]]],
    ) -> ClassificationResult:
        best_config, best_score, best_matches = scored[0]
        second_score = scored[1][1] if len(scored) > 1 else 0
        confidence = self._heuristic_confidence(best_score, second_score)

        candidates = [
            CategoryCandidate(
                category_id=config.category_id,
                category_name=config.category_name,
                reason=self._candidate_reason(config, matches, score),
            )
            for config, score, matches in scored[:3]
        ]

        return ClassificationResult(
            category_id=best_config.category_id,
            category_name=best_config.category_name,
            reason=self._candidate_reason(best_config, best_matches, best_score),
            confidence=round(confidence, 2),
            candidates=candidates,
        )

    def _score_configs(self, document: ContractDocument, configs: list[CategoryConfig]) -> list[tuple[CategoryConfig, int, list[str]]]:
        title_text = self._title_text(document)
        leading_text = self._leading_text(document)
        full_text = self._document_text(document)
        title_lower = title_text.lower()
        leading_lower = leading_text.lower()
        full_lower = full_text.lower()

        scored: list[tuple[CategoryConfig, int, list[str]]] = []
        for config in configs:
            score = 0
            matches: list[str] = []

            for alias in self._dedupe([config.category_name, *config.aliases]):
                alias_lower = alias.lower()
                if alias_lower and alias_lower in title_lower:
                    score += 14
                    matches.append(f"标题:{alias}")
                elif alias_lower and alias_lower in leading_lower:
                    score += 9
                    matches.append(f"前文:{alias}")
                elif alias_lower and alias_lower in full_lower:
                    score += 5
                    matches.append(alias)

            for keyword in self._dedupe(config.classification_keywords):
                keyword_lower = keyword.lower()
                if keyword_lower and keyword_lower in title_lower:
                    score += 8
                    matches.append(f"标题关键词:{keyword}")
                elif keyword_lower and keyword_lower in leading_lower:
                    score += 5
                    matches.append(f"前文关键词:{keyword}")
                elif keyword_lower and keyword_lower in full_lower:
                    score += 2
                    matches.append(keyword)

            for term in self._split_terms(config.major_terms):
                term_lower = term.lower()
                if term_lower and term_lower in title_lower:
                    score += 4
                    matches.append(f"标题条款:{term}")
                elif term_lower and term_lower in leading_lower:
                    score += 2
                    matches.append(f"前文条款:{term}")
                elif term_lower and term_lower in full_lower:
                    score += 1
                    matches.append(term)

            scored.append((config, score, self._dedupe(matches)))

        scored.sort(key=lambda item: item[1], reverse=True)
        return scored

    def _recall_configs(self, scored: list[tuple[CategoryConfig, int, list[str]]]) -> list[CategoryConfig]:
        positive = [config for config, score, _ in scored if score > 0][: self.RECALL_LIMIT]
        if positive:
            return positive
        return [config for config, _, _ in scored[: self.RECALL_LIMIT]]

    def _title_text(self, document: ContractDocument) -> str:
        for paragraph in document.paragraphs[:5]:
            text = paragraph.text.strip()
            if text:
                return text
        return ""

    def _leading_text(self, document: ContractDocument, limit: int = 18) -> str:
        parts: list[str] = []
        for paragraph in document.paragraphs[:limit]:
            text = paragraph.text.strip()
            if text:
                parts.append(text)
        return "\n".join(parts)

    def _heuristic_confidence(self, best_score: int, second_score: int) -> float:
        if best_score <= 0:
            return 0.0
        margin = best_score - second_score
        margin_ratio = margin / max(best_score, 1)
        base = 0.45
        score_bonus = min(best_score / 40, 0.28)
        margin_bonus = min(max(margin_ratio, 0.0) * 0.25, 0.22)
        return min(base + score_bonus + margin_bonus, 0.98)

    def _document_text(self, document: ContractDocument) -> str:
        parts = [paragraph.text for paragraph in document.paragraphs]
        for table in document.tables:
            for row in table.rows:
                row_text = " | ".join(cell.text for cell in row.cells if cell.text)
                if row_text:
                    parts.append(row_text)
        return "\n".join(parts)

    def _split_terms(self, text: str) -> list[str]:
        return [item.strip() for item in re.split(r"[、，,；;。/\s]+", text) if item.strip()]

    def _candidate_reason(self, config: CategoryConfig, matches: list[str], score: int) -> str:
        if matches:
            return (
                f"命中关键词/短语：{', '.join(matches[:8])}；"
                f"结合类别描述“{config.contract_description}”判断为{config.category_name}。"
            )
        return f"当前文本与{config.category_name}的类别描述最接近，但未命中明确关键词，建议人工复核。"

    def _dedupe(self, items: list[str]) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for item in items:
            if item not in seen:
                result.append(item)
                seen.add(item)
        return result

    def _strip_json_fence(self, text: str) -> str:
        if text.startswith("```"):
            text = text.strip("`")
            lines = text.splitlines()
            if lines and lines[0].lower() == "json":
                lines = lines[1:]
            return "\n".join(lines)
        return text
