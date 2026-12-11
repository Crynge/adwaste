"""Tolerant ingestion of Google Ads and Meta Ads CSV exports.

Real exports are messy: Google prepends title/date-range rows, Meta bakes
the currency into a header (``Amount spent (USD)``), numbers arrive as
``$1,234.56``, ``45.2%``, ``--`` or ``1.2K``, and dates in half a dozen
formats. All of that is handled here, with an explicit column-mapping
override for exports in other languages or with renamed columns.
"""

from __future__ import annotations

import csv
import re
from datetime import date, datetime
from pathlib import Path

from .models import Config, Row

# Canonical field -> accepted header spellings, in preference order.
# Headers are compared after normalisation (lowercase, punctuation and
# extra whitespace stripped), so "Conv. value" and "conv value" agree.
ALIASES: dict[str, list[str]] = {
    "campaign": ["campaign", "campaign name"],
    "ad_group": ["ad group", "ad group name", "ad set name", "ad set"],
    "keyword": ["keyword", "keyword text"],
    "search_term": ["search term", "search terms"],
    "ad": ["ad name", "ad"],
    "day": ["day", "date", "reporting starts", "date start", "start date"],
    "spend": ["cost", "amount spent", "spend", "total cost"],
    "clicks": ["clicks", "link clicks", "clicks all", "all clicks"],
    "impressions": ["impressions", "impr"],
    "conversions": ["conversions", "results", "conv", "purchases", "leads"],
    "conversion_value": [
        "conv value", "conversion value", "conversions value",
        "total conversion value", "purchase value", "revenue",
    ],
    "impression_share": [
        "search impr share", "search impression share", "impr share",
        "impression share",
    ],
}

REQUIRED = ("campaign", "spend")

_DATE_FORMATS = (
    "%Y-%m-%d", "%Y/%m/%d", "%d %b %Y", "%b %d %Y", "%B %d %Y",
    "%d %B %Y", "%d-%m-%Y", "%Y-%m-%d %H:%M:%S", "%m/%d/%Y", "%d/%m/%Y",
    "%m-%d-%Y", "%b %d, %Y", "%d %b, %Y", "%Y%m%d",
)

_BLANK = {"", "--", "-", "—", "n/a", "na", "null", "none"}


class IngestError(ValueError):
    pass


def normalise_header(header: str) -> str:
    h = header.strip().lower()
    h = re.sub(r"\((?:[a-z]{3}|[$€£₹])\)", "", h)  # "Amount spent (USD)"
    h = re.sub(r"[^a-z0-9 ]+", " ", h)
    return re.sub(r"\s+", " ", h).strip()


def parse_number(text: str | None) -> float | None:
    """Parse ``$1,234.56``, ``₹1,01,200``, ``(12.5)``, ``1.2K``, ``--``."""
    if text is None:
        return None
    s = str(text).strip()
    if s.lower() in _BLANK:
        return None
    negative = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    s = re.sub(r"[$€£₹¥\s]", "", s)
    s = re.sub(r"(?i)^(usd|eur|gbp|inr|rs\.?)", "", s)
    s = re.sub(r"(?i)(usd|eur|gbp|inr)$", "", s)
    multiplier = 1.0
    if s and s[-1] in "KkMm" and not s[-1].isdigit():
        multiplier = 1_000.0 if s[-1] in "Kk" else 1_000_000.0
        s = s[:-1]
    if "," in s and "." in s:
        # 1,234.56 (US) vs 1.234,56 (EU): the last separator is the decimal
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        # 1,234 / 1,01,200 are thousands; a lone comma with 1-2 trailing
        # digits (12,50) is a decimal comma
        head, _, tail = s.rpartition(",")
        s = s.replace(",", ".") if ("," not in head and len(tail) <= 2) else s.replace(",", "")
    try:
        value = float(s) * multiplier
    except ValueError:
        return None
    return -value if negative else value


def parse_percent(text: str | None) -> float | None:
    """``45.2%`` -> 0.452; ``< 10%`` -> 0.10; bare ``0.45`` stays 0.45."""
    if text is None:
        return None
    s = str(text).strip()
    if s.lower() in _BLANK:
        return None
    is_percent = "%" in s
    s = s.replace("%", "").replace("<", "").replace(">", "").strip()
    value = parse_number(s)
    if value is None:
        return None
    if is_percent or value > 1.0:
        value /= 100.0
    return value


def parse_day(text: str | None) -> date | None:
    if not text or str(text).strip().lower() in _BLANK:
        return None
    s = str(text).strip()
    s = s.split(" - ")[0].strip()  # "2026-12-01 - 2026-12-07" ranges
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def map_columns(headers: list[str], config: Config) -> dict[str, int]:
    """Canonical field -> column index. Config overrides beat aliases."""
    normalised = [normalise_header(h) for h in headers]
    mapping: dict[str, int] = {}
    for field_name, wanted in config.columns.items():
        for name in wanted:
            target = normalise_header(name)
            if target in normalised:
                mapping[field_name] = normalised.index(target)
                break
            if name in headers:  # exact, pre-normalisation match
                mapping[field_name] = headers.index(name)
                break
    for field_name, aliases in ALIASES.items():
        if field_name in mapping:
            continue
        for alias in aliases:
            if alias in normalised:
                idx = normalised.index(alias)
                if idx not in mapping.values():
                    mapping[field_name] = idx
                break
    return mapping


def detect_platform(headers: list[str]) -> str:
    joined = " | ".join(normalise_header(h) for h in headers)
    meta_signals = ("amount spent", "ad set", "campaign name", "reporting starts", "results")
    google_signals = ("ad group", "conv value", "search impr", "search term", "keyword", "cost")
    meta = sum(s in joined for s in meta_signals)
    google = sum(s in joined for s in google_signals)
    if meta == google == 0:
        return "generic"
    return "meta" if meta > google else "google"


def _read_grid(path: Path) -> list[list[str]]:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        text = path.read_text(encoding="utf-16")  # Google Ads Editor exports
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        raise IngestError(f"{path.name}: file is empty")
    # Delimiter: comma, tab (Editor), or semicolon (EU Excel). Judge by the
    # line with the most separators, since preamble lines have few.
    delimiter = max(",\t;", key=lambda d: max(ln.count(d) for ln in lines[:25]))
    return list(csv.reader(lines, delimiter=delimiter))


def load_csv(path: str | Path, config: Config | None = None) -> list[Row]:
    """Load one export. Skips Google's title rows and Total rows."""
    config = config or Config()
    p = Path(path)
    if not p.is_file():
        raise IngestError(f"file not found: {p}")
    grid = _read_grid(p)

    header_idx = None
    mapping: dict[str, int] = {}
    best_seen: list[str] = []
    for i, cells in enumerate(grid[:25]):
        candidate = map_columns(cells, config)
        if (len(candidate), len(cells)) > (len(mapping), len(best_seen)):
            mapping, best_seen = candidate, cells
        if all(f in candidate for f in REQUIRED):
            header_idx, mapping = i, candidate
            break
    if header_idx is None:
        missing = [f for f in REQUIRED if f not in mapping]
        raise IngestError(
            f"{p.name}: could not find required column(s) {missing} in any "
            f"of the first 25 rows.\n"
            f"  Headers seen (best candidate row): {best_seen}\n"
            f"  Mapped so far: {sorted(mapping)}\n"
            "  Fix: re-export with Campaign and Cost / Amount spent columns, "
            "or map your headers explicitly in a config file under "
            "[columns] (see README, 'Column mapping')."
        )

    headers = grid[header_idx]
    platform = detect_platform(headers)

    def cell(cells: list[str], field_name: str) -> str:
        idx = mapping.get(field_name)
        return cells[idx].strip() if idx is not None and idx < len(cells) else ""

    rows: list[Row] = []
    for offset, cells in enumerate(grid[header_idx + 1:], start=header_idx + 2):
        campaign = cell(cells, "campaign")
        if not campaign or campaign.lower().startswith(("total", "grand total")):
            continue
        if all(not c.strip() for c in cells):
            continue
        spend = parse_number(cell(cells, "spend"))
        if spend is None:
            continue  # footer / note rows have no spend
        rows.append(Row(
            row_id=f"{p.name}:{offset}",
            source_file=p.name,
            platform=platform,
            line_number=offset,
            campaign=campaign,
            ad_group=cell(cells, "ad_group"),
            keyword=cell(cells, "keyword").strip("[]\""),
            search_term=cell(cells, "search_term"),
            ad=cell(cells, "ad"),
            day=parse_day(cell(cells, "day")),
            spend=spend,
            clicks=int(round(parse_number(cell(cells, "clicks")) or 0)),
            impressions=int(round(parse_number(cell(cells, "impressions")) or 0)),
            conversions=parse_number(cell(cells, "conversions")) or 0.0,
            conversion_value=parse_number(cell(cells, "conversion_value")) or 0.0,
            impression_share=parse_percent(cell(cells, "impression_share")),
        ))
    if not rows:
        raise IngestError(
            f"{p.name}: header row found ({headers}) but no data rows with "
            "a campaign and a spend value followed it."
        )
    return rows


def load_many(paths: list[str | Path], config: Config | None = None) -> list[Row]:
    rows: list[Row] = []
    for path in paths:
        rows.extend(load_csv(path, config))
    return rows
