"""The audit rules.

Every rule returns findings that cite the exact rows behind them and say
how much spend is in question. Nothing here promises savings: the output
is *spend to review*, with a plain-English next step a human applies (or
rejects) in the platform UI. adwaste never touches an ad account.

Robust statistics throughout: medians and MAD (median absolute
deviation), not means, because one runaway campaign should not move the
bar it is judged against.
"""

from __future__ import annotations

import calendar
import statistics
from collections import defaultdict
from dataclasses import dataclass

from .models import Finding, Row, Thresholds

# Search-term tokens that usually signal "not a buyer". A term containing
# one gets a broad-match negative suggestion for the token (words like
# 'how', 'cheap' and 'repair' are deliberately absent — they are buyer
# words in plenty of accounts); anything else
# gets an exact-match negative for the full term.
NON_BUYER_TOKENS = {
    "free", "job", "jobs", "salary", "career", "careers", "diy",
    "tutorial", "download", "torrent", "crack", "pdf", "wiki",
    "reddit", "login", "hiring", "internship",
}


@dataclass
class Entity:
    """Rows for one campaign/ad group/keyword/search term/ad, summed."""

    rows: list[Row]

    @property
    def first(self) -> Row:
        return self.rows[0]

    @property
    def label(self) -> str:
        return self.first.label

    @property
    def level(self) -> str:
        return self.first.level

    @property
    def spend(self) -> float:
        return sum(r.spend for r in self.rows)

    @property
    def clicks(self) -> int:
        return sum(r.clicks for r in self.rows)

    @property
    def impressions(self) -> int:
        return sum(r.impressions for r in self.rows)

    @property
    def conversions(self) -> float:
        return sum(r.conversions for r in self.rows)

    @property
    def cpa(self) -> float | None:
        return self.spend / self.conversions if self.conversions > 0 else None

    @property
    def ctr(self) -> float | None:
        return self.clicks / self.impressions if self.impressions else None

    @property
    def cvr(self) -> float | None:
        return self.conversions / self.clicks if self.clicks else None

    @property
    def impression_share(self) -> float | None:
        weighted = [(r.impression_share, r.impressions) for r in self.rows
                    if r.impression_share is not None]
        if not weighted:
            return None
        total = sum(w for _, w in weighted)
        if total == 0:
            return statistics.fmean(s for s, _ in weighted)
        return sum(s * w for s, w in weighted) / total

    def evidence(self) -> list[dict]:
        return [r.evidence() for r in self.rows]

    def row_amounts(self, total: float | None = None) -> dict[str, float]:
        """Allocate ``total`` (default: full spend) across rows by spend."""
        if total is None or self.spend <= 0:
            return {r.row_id: r.spend for r in self.rows}
        return {r.row_id: min(r.spend, total * r.spend / self.spend)
                for r in self.rows}


def entities(rows: list[Row]) -> list[Entity]:
    grouped: dict[tuple[str, ...], list[Row]] = defaultdict(list)
    for row in rows:
        grouped[row.entity_key].append(row)
    return [Entity(rs) for rs in grouped.values()]


def _severity(amount: float, t: Thresholds) -> str:
    if amount >= t.severity_high_amount:
        return "high"
    if amount >= t.severity_medium_amount:
        return "medium"
    return "low"


def _median(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


# ---------------------------------------------------------------- rules

def zero_conversion_spend(ents: list[Entity], t: Thresholds) -> list[Finding]:
    out = []
    for e in ents:
        if e.level == "search_term":
            continue  # search terms get their own rule + negative suggestion
        if e.conversions == 0 and e.spend >= t.zero_conversion_min_spend:
            out.append(Finding(
                rule="zero_conversion_spend",
                title=f"{e.label}: {e.spend:,.2f} spent, 0 conversions "
                      f"({e.clicks} clicks)",
                severity=_severity(e.spend, t),
                amount_at_stake=e.spend,
                fix="Check tracking first (is the conversion tag firing on "
                    "this landing page?). If tracking is fine, pause it or "
                    "cut the bid/budget hard and re-test with new creative "
                    "or tighter targeting — it has had enough clicks to judge.",
                evidence=e.evidence(),
                row_amounts=e.row_amounts(),
                details={"spend": round(e.spend, 2), "clicks": e.clicks,
                         "impressions": e.impressions, "conversions": 0,
                         "threshold": t.zero_conversion_min_spend},
            ))
    return out


def search_term_bleed(ents: list[Entity], t: Thresholds) -> list[Finding]:
    out = []
    for e in ents:
        if e.level != "search_term":
            continue
        if e.conversions > 0 or e.spend < t.search_term_min_spend:
            continue
        term = e.first.search_term.lower()
        tokens = [w for w in term.replace("-", " ").split() if w in NON_BUYER_TOKENS]
        if tokens:
            suggestion = f"broad-match negative: {tokens[0]}"
            negative = {"match_type": "broad", "text": tokens[0]}
        else:
            suggestion = f"exact-match negative: [{term}]"
            negative = {"match_type": "exact", "text": term}
        out.append(Finding(
            rule="search_term_bleed",
            title=f"Search term '{e.first.search_term}' "
                  f"({e.first.campaign}): {e.spend:,.2f} spent, "
                  f"0 conversions — add {suggestion}",
            severity=_severity(e.spend, t),
            amount_at_stake=e.spend,
            fix=f"Add the {suggestion} at campaign or shared-list level, "
                "after eyeballing the term — if it is relevant but the "
                "landing page failed it, fix the page instead. Broad "
                "negatives block every query containing the word, so check "
                "the token is never a buyer word for you.",
            evidence=e.evidence(),
            row_amounts=e.row_amounts(),
            details={"search_term": e.first.search_term, "negative": negative,
                     "spend": round(e.spend, 2), "clicks": e.clicks},
        ))
    return out


def cpa_outliers(ents: list[Entity], t: Thresholds) -> list[Finding]:
    converting = [e for e in ents if e.cpa is not None and e.spend > 0]
    if len(converting) < 3:
        return []
    cpas = [e.cpa for e in converting if e.cpa is not None]
    median = statistics.median(cpas)
    mad = statistics.median([abs(c - median) for c in cpas])
    out = []
    for e in converting:
        assert e.cpa is not None
        if e.spend < t.cpa_min_spend or e.cpa < median * t.cpa_outlier_multiplier:
            continue
        excess = e.spend - median * e.conversions
        out.append(Finding(
            rule="cpa_outlier",
            title=f"{e.label}: CPA {e.cpa:,.2f} vs account median "
                  f"{median:,.2f} ({e.cpa / median:.1f}x); "
                  f"{excess:,.2f} above median cost for "
                  f"{e.conversions:g} conversions",
            severity=_severity(excess, t),
            amount_at_stake=excess,
            fix="Either this buys a more valuable customer (check revenue/"
                "lead quality before touching it) or it is overpriced: "
                "tighten targeting, cap the bid / tCPA near the median, "
                "and shift budget to the median-or-better entities.",
            evidence=e.evidence(),
            row_amounts=e.row_amounts(excess),
            details={"cpa": round(e.cpa, 2), "median_cpa": round(median, 2),
                     "mad_cpa": round(mad, 2), "multiplier": t.cpa_outlier_multiplier,
                     "conversions": e.conversions, "excess_spend": round(excess, 2)},
        ))
    return out


def ctr_cvr_anomalies(ents: list[Entity], t: Thresholds) -> list[Finding]:
    out: list[Finding] = []
    ctrs = [e.ctr for e in ents if e.ctr is not None and e.impressions > 0]
    cvrs = [e.cvr for e in ents if e.cvr is not None and e.clicks > 0]
    median_ctr = _median([c for c in ctrs if c is not None]) if len(ctrs) >= 3 else None
    median_cvr = _median([c for c in cvrs if c is not None]) if len(cvrs) >= 3 else None
    for e in ents:
        if (median_ctr and e.ctr is not None and e.spend > 0
                and e.impressions >= t.ctr_min_impressions
                and e.ctr < median_ctr * t.ctr_low_ratio):
            out.append(Finding(
                rule="low_ctr",
                title=f"{e.label}: CTR {e.ctr:.2%} vs median {median_ctr:.2%} "
                      f"on {e.impressions:,} impressions",
                severity=_severity(e.spend, t),
                amount_at_stake=e.spend,
                fix="The ad is being shown to people who do not want it, or "
                    "the creative loses the scroll. Check query/audience "
                    "relevance first, then test a new headline/hook; on "
                    "Google a chronically low CTR also drags Quality Score.",
                evidence=e.evidence(), row_amounts=e.row_amounts(),
                details={"ctr": round(e.ctr, 5), "median_ctr": round(median_ctr, 5),
                         "impressions": e.impressions},
            ))
        if (median_cvr and e.cvr is not None and e.spend > 0
                and e.clicks >= t.cvr_min_clicks
                and e.cvr < median_cvr * t.cvr_low_ratio):
            out.append(Finding(
                rule="low_cvr",
                title=f"{e.label}: conversion rate {e.cvr:.2%} vs median "
                      f"{median_cvr:.2%} on {e.clicks} clicks",
                severity=_severity(e.spend, t),
                amount_at_stake=e.spend,
                fix="Clicks arrive and do not convert: message-match between "
                    "ad and landing page, page speed, price/offer, or "
                    "broken tracking. Walk the funnel yourself on mobile "
                    "before spending more here.",
                evidence=e.evidence(), row_amounts=e.row_amounts(),
                details={"cvr": round(e.cvr, 5), "median_cvr": round(median_cvr, 5),
                         "clicks": e.clicks, "conversions": e.conversions},
            ))
    return out


def budget_pacing(rows: list[Row], t: Thresholds) -> list[Finding]:
    if not t.monthly_budget:
        return []
    dated = [r for r in rows if r.day is not None]
    if not dated:
        return []
    latest = max(r.day for r in dated if r.day)
    month_rows = [r for r in dated
                  if r.day and (r.day.year, r.day.month) == (latest.year, latest.month)]
    if len({r.day for r in month_rows}) < 2:
        return []  # one aggregated date (e.g. Meta "Reporting starts")
        # cannot pace a month; export with a daily breakdown instead
    spent = sum(r.spend for r in month_rows)
    days_in_month = calendar.monthrange(latest.year, latest.month)[1]
    elapsed = latest.day
    projected = spent / elapsed * days_in_month
    budget = t.monthly_budget
    if abs(projected - budget) <= budget * t.pacing_tolerance:
        return []
    over = projected > budget
    daily_needed = (budget - spent) / max(days_in_month - elapsed, 1)
    by_day: dict[str, float] = defaultdict(float)
    for r in month_rows:
        assert r.day
        by_day[r.day.isoformat()] += r.spend
    return [Finding(
        rule="budget_pacing",
        title=f"Pacing to {'overspend' if over else 'underspend'}: "
              f"{spent:,.2f} spent by day {elapsed} of {days_in_month}, "
              f"projected {projected:,.2f} vs monthly budget {budget:,.2f}",
        severity=_severity(abs(projected - budget), t),
        amount_at_stake=abs(projected - budget),
        category="pacing",
        fix=(f"To land on budget, average {daily_needed:,.2f}/day for the "
             f"remaining {days_in_month - elapsed} days. "
             + ("Trim the zero-conversion and CPA-outlier spend above first "
                "— that usually closes the gap without touching winners."
                if over else
                "If the budget is real, put the headroom into the "
                "low-impression-share high performers, not broad prospecting.")),
        evidence=[{"date": d, "spend": round(s, 2)}
                  for d, s in sorted(by_day.items())],
        details={"spent": round(spent, 2), "projected": round(projected, 2),
                 "monthly_budget": budget, "days_elapsed": elapsed,
                 "days_in_month": days_in_month,
                 "direction": "overspend" if over else "underspend",
                 "daily_average_needed": round(daily_needed, 2)},
    )]


def daily_spend_anomalies(rows: list[Row], t: Thresholds) -> list[Finding]:
    by_day: dict = defaultdict(list)
    for r in rows:
        if r.day is not None:
            by_day[r.day].append(r)
    if len(by_day) < t.daily_anomaly_min_days:
        return []
    totals = {d: sum(r.spend for r in rs) for d, rs in by_day.items()}
    median = statistics.median(totals.values())
    mad = statistics.median([abs(v - median) for v in totals.values()])
    out = []
    for day, total in sorted(totals.items()):
        if total <= median:
            continue
        if mad > 0:
            z = 0.6745 * (total - median) / mad  # modified z-score
            flagged = z >= t.daily_anomaly_mad_threshold
        else:
            z = float("inf") if total > median else 0.0
            flagged = median > 0 and total >= median * 1.5
        if not flagged:
            continue
        excess = total - median
        day_rows = by_day[day]
        row_amounts = {r.row_id: min(r.spend, excess * r.spend / total)
                       for r in day_rows} if total else {}
        biggest = max(day_rows, key=lambda r: r.spend)
        out.append(Finding(
            rule="daily_spend_anomaly",
            title=f"{day.isoformat()}: {total:,.2f} spent vs a "
                  f"{median:,.2f} median day "
                  f"({'flat baseline' if z == float('inf') else f'modified z {z:.1f}'}); "
                  f"biggest row: {biggest.label} "
                  f"at {biggest.spend:,.2f}",
            severity=_severity(excess, t),
            amount_at_stake=excess,
            fix="Find what changed that day — budget edit, bid-strategy "
                "learning reset, a broad match expansion, a promotion, or "
                "click fraud. Check the platform change history for the "
                "date before assuming demand did it.",
            evidence=[r.evidence() for r in
                      sorted(day_rows, key=lambda r: -r.spend)],
            row_amounts=row_amounts,
            details={"date": day.isoformat(), "spend": round(total, 2),
                     "median_daily_spend": round(median, 2),
                     "mad": round(mad, 2),
                     "modified_z": None if z == float("inf") else round(z, 2)},
        ))
    return out


def duplicate_keywords(ents: list[Entity], t: Thresholds) -> list[Finding]:
    by_keyword: dict[str, list[Entity]] = defaultdict(list)
    for e in ents:
        if e.first.keyword and e.level == "keyword":
            by_keyword[e.first.keyword.lower()].append(e)
    out = []
    for keyword, group in by_keyword.items():
        campaigns = {e.first.campaign for e in group}
        total = sum(e.spend for e in group)
        if len(campaigns) < 2 or total < t.duplicate_keyword_min_spend:
            continue
        # Keep the best converter (lowest CPA; non-converters last), put
        # the rest of the spend in question.
        ranked = sorted(group, key=lambda e: (e.cpa is None, e.cpa or 0.0))
        keeper, others = ranked[0], ranked[1:]
        at_stake = sum(e.spend for e in others)
        row_amounts: dict[str, float] = {}
        for e in others:
            row_amounts.update(e.row_amounts())
        out.append(Finding(
            rule="duplicate_keyword",
            title=f"Keyword '{keyword}' runs in {len(campaigns)} campaigns "
                  f"({', '.join(sorted(campaigns))}); {at_stake:,.2f} sits "
                  f"outside the best performer ({keeper.first.campaign})",
            severity=_severity(at_stake, t),
            amount_at_stake=at_stake,
            fix="You are bidding against yourself and splitting conversion "
                "history. Keep it in the campaign whose intent and landing "
                "page fit best, pause or negative it in the others — unless "
                "the split is deliberate (geo, device, budget ring-fence), "
                "in which case document why and ignore this.",
            evidence=[ev for e in group for ev in e.evidence()],
            row_amounts=row_amounts,
            details={"keyword": keyword, "campaigns": sorted(campaigns),
                     "kept_campaign": keeper.first.campaign,
                     "total_spend": round(total, 2)},
        ))
    return out


def low_impression_share_winners(ents: list[Entity], t: Thresholds) -> list[Finding]:
    converting = [e for e in ents if e.cpa is not None and e.spend > 0]
    if len(converting) < 3:
        return []
    median = statistics.median([e.cpa for e in converting if e.cpa is not None])
    out = []
    for e in converting:
        share = e.impression_share
        assert e.cpa is not None
        if share is None or share > t.impression_share_max:
            continue
        if e.cpa > median * t.high_performer_cpa_ratio:
            continue
        out.append(Finding(
            rule="low_impression_share_winner",
            title=f"{e.label}: CPA {e.cpa:,.2f} (median {median:,.2f}) but "
                  f"only {share:.0%} impression share — a winner being starved",
            severity=_severity(e.spend, t),
            amount_at_stake=e.spend,
            category="opportunity",
            fix="Check whether the lost share is budget or rank. Budget: "
                "move money here from the waste findings above. Rank: raise "
                "the bid/tCPA in small steps and watch CPA hold. This is "
                "headroom, not waste, so it is excluded from the "
                "spend-to-review total.",
            evidence=e.evidence(),
            details={"cpa": round(e.cpa, 2), "median_cpa": round(median, 2),
                     "impression_share": round(share, 4),
                     "current_spend": round(e.spend, 2)},
        ))
    return out


ALL_ENTITY_RULES = (
    zero_conversion_spend, search_term_bleed, cpa_outliers,
    ctr_cvr_anomalies, duplicate_keywords, low_impression_share_winners,
)


@dataclass
class Audit:
    rows: list[Row]
    findings: list[Finding]

    @property
    def total_spend(self) -> float:
        return sum(r.spend for r in self.rows)

    @property
    def spend_to_review(self) -> float:
        """Union of waste findings, counted once per row.

        For each row, take the largest portion any single waste finding
        claimed (capped at the row's spend), then sum rows. A keyword
        that is zero-conversion, duplicated *and* low-CVR contributes its
        spend once, not three times. Pacing projections and impression-
        share headroom are excluded — they are not spend that happened.
        """
        per_row: dict[str, float] = {}
        spend_by_id = {r.row_id: r.spend for r in self.rows}
        for f in self.findings:
            if f.category != "waste":
                continue
            for row_id, amount in f.row_amounts.items():
                capped = min(amount, spend_by_id.get(row_id, amount))
                per_row[row_id] = max(per_row.get(row_id, 0.0), capped)
        return sum(per_row.values())

    def summary(self) -> dict:
        total = self.total_spend
        review = self.spend_to_review
        return {
            "rows": len(self.rows),
            "files": sorted({r.source_file for r in self.rows}),
            "platforms": sorted({r.platform for r in self.rows}),
            "date_range": [
                min((r.day for r in self.rows if r.day), default=None)
                and min(r.day for r in self.rows if r.day).isoformat(),
                max((r.day for r in self.rows if r.day), default=None)
                and max(r.day for r in self.rows if r.day).isoformat(),
            ],
            "total_spend": round(total, 2),
            "spend_to_review": round(review, 2),
            "spend_to_review_pct": round(100 * review / total, 1) if total else 0.0,
            "findings": len(self.findings),
            "by_severity": {s: sum(1 for f in self.findings if f.severity == s)
                            for s in ("high", "medium", "low")},
            "by_rule": {rule: sum(1 for f in self.findings if f.rule == rule)
                        for rule in sorted({f.rule for f in self.findings})},
            "method": ("spend_to_review is the per-row union of waste "
                       "findings (largest claimed portion per row, capped "
                       "at row spend); pacing and opportunity findings are "
                       "excluded. It is spend to review, not promised savings."),
        }


_SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}


def run_audit(rows: list[Row], thresholds: Thresholds | None = None) -> Audit:
    t = thresholds or Thresholds()
    ents = entities(rows)
    findings: list[Finding] = []
    for rule in ALL_ENTITY_RULES:
        findings.extend(rule(ents, t))
    findings.extend(daily_spend_anomalies(rows, t))
    findings.extend(budget_pacing(rows, t))
    findings.sort(key=lambda f: (_SEVERITY_ORDER[f.severity], -f.amount_at_stake))
    return Audit(rows=rows, findings=findings)
