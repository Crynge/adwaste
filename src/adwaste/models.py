"""Normalised data model and configuration for adwaste."""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass, field, fields
from datetime import date
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Row:
    """One normalised export row, whatever platform it came from.

    ``row_id`` is stable within a run (``<file name>:<CSV line>``) and is
    what the double-count guard keys on: a row flagged by three rules is
    still one row of spend.
    """

    row_id: str
    source_file: str
    platform: str  # "google" | "meta" | "generic"
    line_number: int
    campaign: str = ""
    ad_group: str = ""  # Google ad group, or Meta ad set
    keyword: str = ""
    search_term: str = ""
    ad: str = ""
    day: date | None = None
    spend: float = 0.0
    clicks: int = 0
    impressions: int = 0
    conversions: float = 0.0
    conversion_value: float = 0.0
    impression_share: float | None = None  # fraction, 0..1

    @property
    def level(self) -> str:
        if self.search_term:
            return "search_term"
        if self.keyword:
            return "keyword"
        if self.ad:
            return "ad"
        if self.ad_group:
            return "ad_group"
        return "campaign"

    @property
    def entity_key(self) -> tuple[str, ...]:
        """Identity of the thing being audited, ignoring the date."""
        return (
            self.platform,
            self.campaign,
            self.ad_group,
            self.keyword,
            self.search_term,
            self.ad,
        )

    @property
    def label(self) -> str:
        parts = [p for p in (self.campaign, self.ad_group) if p]
        leaf = self.search_term or self.keyword or self.ad
        if leaf:
            parts.append(leaf)
        return " › ".join(parts) or "(unnamed)"

    def evidence(self) -> dict[str, Any]:
        return {
            "row_id": self.row_id,
            "file": self.source_file,
            "line": self.line_number,
            "platform": self.platform,
            "date": self.day.isoformat() if self.day else None,
            "campaign": self.campaign,
            "ad_group": self.ad_group,
            "keyword": self.keyword,
            "search_term": self.search_term,
            "ad": self.ad,
            "spend": round(self.spend, 2),
            "clicks": self.clicks,
            "impressions": self.impressions,
            "conversions": self.conversions,
            "conversion_value": round(self.conversion_value, 2),
            "impression_share": self.impression_share,
        }


@dataclass
class Finding:
    """One audit finding, with the rows that prove it.

    ``row_amounts`` maps row_id -> the portion of that row's spend this
    finding puts in question (never more than the row's spend). The audit
    total takes, per row, the *largest* portion claimed by any single
    waste finding, so overlapping findings never double-count.
    Pacing and opportunity findings carry no ``row_amounts`` and are
    reported separately from "spend to review".
    """

    rule: str
    title: str
    severity: str  # "high" | "medium" | "low"
    amount_at_stake: float
    fix: str
    evidence: list[dict[str, Any]] = field(default_factory=list)
    row_amounts: dict[str, float] = field(default_factory=dict)
    category: str = "waste"  # "waste" | "pacing" | "opportunity"
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule": self.rule,
            "title": self.title,
            "severity": self.severity,
            "category": self.category,
            "amount_at_stake": round(self.amount_at_stake, 2),
            "fix": self.fix,
            "details": self.details,
            "evidence": self.evidence,
        }


@dataclass
class Thresholds:
    """Every rule threshold, all overridable from a config file."""

    zero_conversion_min_spend: float = 50.0
    search_term_min_spend: float = 25.0
    cpa_outlier_multiplier: float = 2.0
    cpa_min_spend: float = 50.0
    ctr_low_ratio: float = 0.4  # CTR below this fraction of the median
    ctr_min_impressions: int = 1000
    cvr_low_ratio: float = 0.4
    cvr_min_clicks: int = 100
    daily_anomaly_mad_threshold: float = 3.5  # modified z-score
    daily_anomaly_min_days: int = 5
    duplicate_keyword_min_spend: float = 10.0
    impression_share_max: float = 0.60
    high_performer_cpa_ratio: float = 0.8  # CPA at/below this x median
    pacing_tolerance: float = 0.05  # ignore projections within +/-5%
    severity_high_amount: float = 500.0
    severity_medium_amount: float = 100.0
    monthly_budget: float | None = None


@dataclass
class Config:
    thresholds: Thresholds = field(default_factory=Thresholds)
    # canonical field -> exact header name(s) to use, beating auto-detection
    columns: dict[str, list[str]] = field(default_factory=dict)


class ConfigError(ValueError):
    pass


def load_config(path: str | Path) -> Config:
    """Load a TOML or JSON config: ``[thresholds]`` and ``[columns]``."""
    p = Path(path)
    if not p.is_file():
        raise ConfigError(f"config file not found: {p}")
    raw: Any
    try:
        if p.suffix.lower() == ".json":
            raw = json.loads(p.read_text(encoding="utf-8"))
        elif p.suffix.lower() in (".toml", ".tml"):
            raw = tomllib.loads(p.read_text(encoding="utf-8"))
        else:
            raise ConfigError(
                f"unsupported config extension {p.suffix!r}; use .toml or .json"
            )
    except (json.JSONDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"could not parse {p}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{p}: top level must be a table/object")

    config = Config()
    known = {f.name for f in fields(Thresholds)}
    for key, value in (raw.get("thresholds") or {}).items():
        if key not in known:
            raise ConfigError(
                f"{p}: unknown threshold {key!r}. Known: {', '.join(sorted(known))}"
            )
        setattr(config.thresholds, key, value)
    canonical = {
        "campaign", "ad_group", "keyword", "search_term", "ad", "day",
        "spend", "clicks", "impressions", "conversions",
        "conversion_value", "impression_share",
    }
    for key, value in (raw.get("columns") or {}).items():
        if key not in canonical:
            raise ConfigError(
                f"{p}: unknown column field {key!r}. "
                f"Known: {', '.join(sorted(canonical))}"
            )
        config.columns[key] = [value] if isinstance(value, str) else list(value)
    unknown_sections = set(raw) - {"thresholds", "columns"}
    if unknown_sections:
        raise ConfigError(
            f"{p}: unknown section(s) {sorted(unknown_sections)}; "
            "expected [thresholds] and/or [columns]"
        )
    return config
