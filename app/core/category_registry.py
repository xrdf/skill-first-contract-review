from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass
class RiskPointConfig:
    name: str
    review_focus: str


@dataclass
class RiskGroupConfig:
    group_id: str
    group_name: str
    risk_points: list[RiskPointConfig]


@dataclass
class CategoryConfig:
    category_id: str
    version: str
    skill_version: str
    category_name: str
    aliases: list[str]
    classification_description: str
    contract_description: str
    major_terms: str
    classification_keywords: list[str]
    review_enabled: bool
    risk_groups: list[RiskGroupConfig]


class CategoryRegistry:
    def __init__(self, root: Path) -> None:
        self.root = root

    def list_configs(self) -> list[CategoryConfig]:
        configs: list[CategoryConfig] = []
        for path in sorted(self.root.glob("*.yaml")):
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
            risk_groups = [
                RiskGroupConfig(
                    group_id=group["group_id"],
                    group_name=group["group_name"],
                    risk_points=[
                        RiskPointConfig(
                            name=risk_point["name"],
                            review_focus=risk_point["review_focus"],
                        )
                        for risk_point in group.get("risk_points", [])
                    ],
                )
                for group in raw.get("risk_groups", [])
            ]
            configs.append(
                CategoryConfig(
                    category_id=raw["category_id"],
                    version=raw["version"],
                    skill_version=raw.get("skill_version", "v0"),
                    category_name=raw["category_name"],
                    aliases=raw.get("aliases", []),
                    classification_description=raw["classification_description"],
                    contract_description=raw.get("contract_description", raw["classification_description"]),
                    major_terms=raw.get("major_terms", ""),
                    classification_keywords=raw.get("classification_keywords", []),
                    review_enabled=raw.get("review_enabled", False),
                    risk_groups=risk_groups,
                )
            )
        return configs

    def get(self, category_id: str) -> CategoryConfig | None:
        for config in self.list_configs():
            if config.category_id == category_id:
                return config
        return None
