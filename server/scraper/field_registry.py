"""Declarative Field Schema Registry (Tier 0 / Tier 1 / Tier 2) for extensible scraping."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class FieldSpec:
    name: str
    tier: int  # 0 = fast sync entry, 1 = standard enrich, 2 = scarce/brand-routed/plugin
    required_for_tier0: bool = False
    route_prefixes: tuple[str, ...] = field(default_factory=tuple)
    description: str = ""


class FieldRegistry:
    """Extensible registry declaring every metadata field's tier and routing constraints."""

    def __init__(self) -> None:
        self._fields: dict[str, FieldSpec] = {}
        self._register_builtins()

    def _register_builtins(self) -> None:
        builtins = [
            # Tier 0: Fast sync entry threshold
            FieldSpec("number", 0, required_for_tier0=True, description="标准化番号"),
            FieldSpec("title", 0, required_for_tier0=True, description="规范标题"),
            FieldSpec("poster_url", 0, required_for_tier0=False, description="高清主封面"),
            FieldSpec("actors", 0, required_for_tier0=False, description="已归一演员列表"),
            FieldSpec("release_date", 0, required_for_tier0=False, description="发售日"),
            FieldSpec("runtime_sec", 0, required_for_tier0=False, description="基础片长"),
            # Tier 1: Standard rich metadata
            FieldSpec("original_title", 1, description="日文原标题"),
            FieldSpec("plot", 1, description="剧情简介"),
            FieldSpec("fanart_url", 1, description="高清横版大图"),
            FieldSpec("extrafanart", 1, description="高清无字剧照群"),
            FieldSpec("studio", 1, description="片商"),
            FieldSpec("series", 1, description="系列"),
            FieldSpec("publisher", 1, description="发行厂牌"),
            FieldSpec("director", 1, description="导演"),
            FieldSpec("tags", 1, description="规范标签"),
            # Tier 2: Scarce / brand-routed / plugin-extensible
            FieldSpec("community_score", 2, description="社区评分与人气（如 JavDB）"),
            FieldSpec(
                "giga_tags",
                2,
                route_prefixes=(
                    "GIGA", "THP", "THPA", "THZ", "THZA", "GIGP",
                    "SPSA", "SPSB", "SPSC", "SPSD", "SPSE", "SPSF", "SPSG",
                    "GRET", "GHKR", "GHKO", "GHKP", "GHKQ", "GHPM", "GHTK", "GHNU", "GHOV", "GHLS", "GHMT", "GHOR",
                    "GINE", "GIRO", "GRED", "GSAD", "GTJ", "GTRL", "GVRD", "GGTB", "GEXP", "GPTM",
                    "ZMAR", "TBSS", "TBB", "TBW", "ZEAA", "MSZ", "JMSZ", "DHRY", "RYOJ", "MNFC", "HTB", "TNI", "TRE", "TGGP", "TDLN",
                ),
                description="GIGA 官网细粒度标签（仅按厂牌前缀触发）",
            ),
            FieldSpec("trailer_urls", 2, description="多源预告片流地址（默认隐藏开关控制）"),
        ]
        for spec in builtins:
            self._fields[spec.name] = spec

    def register(self, spec: FieldSpec) -> None:
        self._fields[spec.name] = spec

    def get(self, name: str) -> FieldSpec | None:
        return self._fields.get(name)

    def by_tier(self, tier: int) -> list[FieldSpec]:
        return [s for s in self._fields.values() if s.tier == tier]

    def all_specs(self) -> list[FieldSpec]:
        return list(self._fields.values())

    def applies_to(self, field_name: str, canonical_key: str) -> bool:
        spec = self._fields.get(field_name)
        if not spec or not spec.route_prefixes:
            return True
        upper = canonical_key.upper()
        prefix = upper.split("-", 1)[0]
        return prefix in spec.route_prefixes
