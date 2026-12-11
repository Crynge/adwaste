"""Terminal, Markdown, and JSON reports."""

from __future__ import annotations

import json

from .rules import Audit

_MARK = {"high": "HIGH  ", "medium": "MEDIUM", "low": "LOW   "}


def _money(amount: float, currency: str) -> str:
    return f"{currency}{amount:,.2f}"


def _evidence_line(ev: dict, currency: str) -> str:
    if "row_id" not in ev:  # pacing day totals
        return f"{ev.get('date')}: {_money(ev.get('spend', 0), currency)}"
    bits = [f"{ev['file']} line {ev['line']}"]
    if ev.get("date"):
        bits.append(ev["date"])
    bits.append(f"spend {_money(ev['spend'], currency)}")
    bits.append(f"{ev['clicks']} clicks")
    bits.append(f"{ev['impressions']:,} impr.")
    bits.append(f"{ev['conversions']:g} conv.")
    return ", ".join(bits)


def render_terminal(audit: Audit, currency: str = "$", evidence_limit: int = 3,
                    explanation: str | None = None) -> str:
    s = audit.summary()
    lines = [
        "adwaste audit",
        "=" * 13,
        f"Files: {', '.join(s['files'])}  ({s['rows']} rows, "
        f"{'/'.join(s['platforms'])})",
    ]
    if s["date_range"][0]:
        lines.append(f"Dates: {s['date_range'][0]} to {s['date_range'][1]}")
    lines += [
        f"Total spend:     {_money(s['total_spend'], currency)}",
        f"Spend to review: {_money(s['spend_to_review'], currency)} "
        f"({s['spend_to_review_pct']}% of spend, counted once per row — "
        "see README; this is spend to review, not promised savings)",
        f"Findings: {s['findings']} "
        f"({s['by_severity']['high']} high, {s['by_severity']['medium']} "
        f"medium, {s['by_severity']['low']} low)",
        "",
    ]
    if not audit.findings:
        lines.append("No findings at the current thresholds. "
                     "Lower them in a config file to look harder.")
    for i, f in enumerate(audit.findings, 1):
        tag = "" if f.category == "waste" else f" [{f.category}]"
        lines.append(f"{i}. [{_MARK[f.severity].strip()}] {f.rule}{tag} — "
                     f"{_money(f.amount_at_stake, currency)} at stake")
        lines.append(f"   {f.title}")
        lines.append(f"   Fix: {f.fix}")
        for ev in f.evidence[:evidence_limit]:
            lines.append(f"   evidence: {_evidence_line(ev, currency)}")
        if len(f.evidence) > evidence_limit:
            lines.append(f"   evidence: …and {len(f.evidence) - evidence_limit} "
                         "more row(s) (full list in --format json)")
        lines.append("")
    if explanation:
        lines += ["Client-ready summary (AI-drafted with your own key — "
                  "review before sending)", "-" * 13, explanation, ""]
    return "\n".join(lines).rstrip() + "\n"


def render_markdown(audit: Audit, currency: str = "$",
                    explanation: str | None = None) -> str:
    s = audit.summary()
    lines = [
        "# adwaste audit",
        "",
        f"- **Files:** {', '.join(s['files'])} ({s['rows']} rows, "
        f"{'/'.join(s['platforms'])})",
    ]
    if s["date_range"][0]:
        lines.append(f"- **Dates:** {s['date_range'][0]} to {s['date_range'][1]}")
    lines += [
        f"- **Total spend:** {_money(s['total_spend'], currency)}",
        f"- **Spend to review:** {_money(s['spend_to_review'], currency)} "
        f"({s['spend_to_review_pct']}%) — the per-row union of waste "
        "findings, so overlapping findings are counted once. Spend to "
        "review, not promised savings.",
        f"- **Findings:** {s['findings']} ({s['by_severity']['high']} high, "
        f"{s['by_severity']['medium']} medium, {s['by_severity']['low']} low)",
        "",
        "| # | Severity | Rule | At stake | Finding |",
        "|---|---|---|---:|---|",
    ]
    for i, f in enumerate(audit.findings, 1):
        title = f.title.replace("|", "\\|")
        lines.append(f"| {i} | {f.severity} | `{f.rule}` | "
                     f"{_money(f.amount_at_stake, currency)} | {title} |")
    lines.append("")
    for i, f in enumerate(audit.findings, 1):
        lines += [f"## {i}. {f.title}", "",
                  f"**Rule:** `{f.rule}` · **Severity:** {f.severity} · "
                  f"**Category:** {f.category} · **At stake:** "
                  f"{_money(f.amount_at_stake, currency)}", "",
                  f"**Fix:** {f.fix}", "", "**Evidence:**", ""]
        for ev in f.evidence:
            lines.append(f"- {_evidence_line(ev, currency)}")
        lines.append("")
    if not audit.findings:
        lines.append("No findings at the current thresholds.")
    if explanation:
        lines += ["", "## Client-ready summary", "",
                  "*AI-drafted from the findings above, using your own "
                  "key or local model — review before sending.*", "",
                  explanation]
    return "\n".join(lines).rstrip() + "\n"


def render_json(audit: Audit, currency: str = "$",
                explanation: str | None = None) -> str:
    report = {"tool": "adwaste", "currency": currency,
              "summary": audit.summary(),
              "findings": [f.to_dict() for f in audit.findings]}
    if explanation:
        report["explanation"] = explanation
    return json.dumps(report, indent=2, ensure_ascii=False) + "\n"


RENDERERS = {"terminal": render_terminal, "markdown": render_markdown,
             "json": render_json}
