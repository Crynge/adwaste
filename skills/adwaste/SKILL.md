---
name: adwaste
description: Audit Google Ads or Meta Ads CSV exports for wasted spend — zero-conversion spend, search-term bleed with negative-keyword suggestions, CPA outliers, CTR/CVR anomalies, budget pacing, daily spend anomalies, duplicate keywords, starved high performers. Use when the user shares an ad platform CSV export, asks where ad budget is being wasted, wants an account audit, negative keywords, or a pacing check. Local only; no API keys or account access.
---

# adwaste

Run the local `adwaste` CLI (this repo) on the user's CSV export and
brief them from its JSON. Never eyeball a CSV and invent findings when
the tool can cite rows.

## Running it

From the repo root (no install or dependencies needed):

```bash
PYTHONPATH=src python3 -m adwaste audit <export.csv> --format json
# add when known:  --monthly-budget 20000  --currency '$'
# tune thresholds: --set zero_conversion_min_spend=200   (or --config adwaste.toml)
```

- Audit **one level at a time**. A keyword export and a search-terms
  export describe the same spend; running both in one command doubles
  totals. Run them separately and say so.
- If ingestion errors, it lists the headers seen. Fix with a `[columns]`
  mapping in a TOML config (see README), don't hand-edit the user's CSV.
- Pacing and daily anomalies need a daily breakdown in the export
  (Google: Segment → Day; Meta: Breakdown → By time → Day). If dates are
  missing, tell the user how to re-export rather than guessing.
- Threshold defaults assume a small-to-mid account in $/€/£. For ₹ or
  large accounts, scale thresholds and severity amounts via `--set`.

## Briefing the user

- Lead with total spend, **spend to review** (and its %), and the top
  findings by amount at stake. Cite the evidence (entity, dates, spend,
  clicks, conversions) — it is in every finding's `evidence`.
- Say "spend to review", never "savings" or "you'll save". The total is
  a per-row union of overlapping findings; pacing and impression-share
  opportunity findings are excluded from it. Don't re-sum findings.
- Group the fix list into: pause/negate candidates, investigate first
  (tracking, change history, lead quality), and headroom to fund.
  Search-term findings include a suggested negative and match type —
  present them as a table the user can paste after review.
- Flag the innocent explanations the findings themselves mention
  (competitor CPAs run high, geo splits duplicate keywords on purpose,
  broken tracking looks like zero conversions).

## Hard limits

- Never apply changes to an ad account, and don't ask for account
  access or API keys — the CSV is the whole point.
- Don't pass `--explain` on your own initiative: it sends the summary
  and findings to whatever endpoint the user's environment configures,
  and that opt-in is theirs to make, not yours. You're already the
  agent reading the JSON; brief from that. (`--ollama` is local-only,
  but still only when they ask for it.)
- Exports may be client-confidential: keep them local, don't paste raw
  files into external services, and don't commit them to git.
