# adwaste

**Drop in a Google Ads or Meta Ads CSV export, get an evidence-cited waste audit — locally. No API keys, no account access, no SaaS seat.**

Every finding names the amount at stake, cites the exact export rows behind it (file, line, date, spend), and says what to do in plain English. The headline number is **spend to review**, counted once per row so overlapping findings never inflate it — not "savings", promised or otherwise. adwaste never touches your ad account; you apply (or reject) every fix yourself.

Built by a performance marketer who got tired of audit tools that want OAuth access to a client's account before they'll tell you a broad-match keyword ate the budget.

## Quick start

Requires Python 3.11+. No dependencies.

```bash
git clone https://github.com/Crynge/adwaste.git
cd adwaste
pip install -e .          # or skip this and use: PYTHONPATH=src python3 -m adwaste ...
adwaste audit examples/google-ads-keywords.csv --monthly-budget 5000
```

Then run it on your own export:

```bash
adwaste audit my-google-export.csv --monthly-budget 20000 --currency '$'
adwaste audit meta-export.csv --format markdown -o audit.md
adwaste audit search-terms.csv --format json | jq '.findings[].title'
```

## Getting the export (2 minutes, no API)

**Google Ads:** open the view you want audited (Keywords, Search terms, Campaigns, Ads) → set the date range → **Segment → Day** if you want pacing and daily-anomaly checks → make sure the columns include Campaign, Cost, Clicks, Impressions, Conversions (and *Search impr. share* if you want the starved-winner rule) → download icon → **.csv**. The title rows Google prepends and the Total row are handled for you.

**Meta Ads Manager:** pick the level (Campaigns / Ad sets / Ads) → set the date range → **Breakdown → By time → Day** for pacing/anomaly checks → columns should include Campaign name, Amount spent, Impressions, Link clicks, Results → **Export → Export table data (.csv)**.

One view per file, and audit one level at a time: a keyword export and a search-terms export describe the *same* spend from two angles, so feeding both at once would double your totals. Different accounts or platforms in one run is fine.

## What the output looks like

Real output from the synthetic sample in `examples/` (invented shoe store, labelled synthetic in the file; first four of twelve findings):

```text
adwaste audit
=============
Files: google-ads-keywords.csv  (49 rows, google)
Dates: 2026-12-01 to 2026-12-07
Total spend:     $2,441.80
Spend to review: $1,468.78 (60.2% of spend, counted once per row — see README; this is spend to review, not promised savings)
Findings: 12 (4 high, 8 medium, 0 low)

1. [HIGH] budget_pacing [pacing] — $5,813.69 at stake
   Pacing to overspend: 2,441.80 spent by day 7 of 31, projected 10,813.69 vs monthly budget 5,000.00
   Fix: To land on budget, average 106.59/day for the remaining 24 days. Trim the zero-conversion and CPA-outlier spend above first — that usually closes the gap without touching winners.
   evidence: 2026-12-01: $256.68
   evidence: 2026-12-02: $267.72
   evidence: 2026-12-03: $264.96
   evidence: …and 4 more row(s) (full list in --format json)

2. [HIGH] zero_conversion_spend — $811.20 at stake
   Generic - Shoes › Running › cheap trainers: 811.20 spent, 0 conversions (662 clicks)
   Fix: Check tracking first (is the conversion tag firing on this landing page?). If tracking is fine, pause it or cut the bid/budget hard and re-test with new creative or tighter targeting — it has had enough clicks to judge.
   evidence: google-ads-keywords.csv line 6, 2026-12-01, spend $31.20, 42 clicks, 4,160 impr., 0 conv.
   evidence: google-ads-keywords.csv line 13, 2026-12-02, spend $27.60, 37 clicks, 3,680 impr., 0 conv.
   evidence: google-ads-keywords.csv line 20, 2026-12-03, spend $30.00, 40 clicks, 4,000 impr., 0 conv.
   evidence: …and 4 more row(s) (full list in --format json)

3. [HIGH] low_cvr — $811.20 at stake
   Generic - Shoes › Running › cheap trainers: conversion rate 0.00% vs median 0.95% on 662 clicks
   Fix: Clicks arrive and do not convert: message-match between ad and landing page, page speed, price/offer, or broken tracking. Walk the funnel yourself on mobile before spending more here.
   evidence: google-ads-keywords.csv line 6, 2026-12-01, spend $31.20, 42 clicks, 4,160 impr., 0 conv.
   evidence: google-ads-keywords.csv line 13, 2026-12-02, spend $27.60, 37 clicks, 3,680 impr., 0 conv.
   evidence: google-ads-keywords.csv line 20, 2026-12-03, spend $30.00, 40 clicks, 4,000 impr., 0 conv.
   evidence: …and 4 more row(s) (full list in --format json)

4. [HIGH] daily_spend_anomaly — $606.92 at stake
   2026-12-07: 870.12 spent vs a 263.20 median day (modified z 90.6); biggest row: Generic - Shoes › Running › cheap trainers at 630.00
   Fix: Find what changed that day — budget edit, bid-strategy learning reset, a broad match expansion, a promotion, or click fraud. Check the platform change history for the date before assuming demand did it.
   evidence: google-ads-keywords.csv line 48, 2026-12-07, spend $630.00, 420 clicks, 31,000 impr., 0 conv.
   evidence: google-ads-keywords.csv line 46, 2026-12-07, spend $58.32, 130 clicks, 2,160 impr., 3 conv.
   evidence: google-ads-keywords.csv line 47, 2026-12-07, spend $50.00, 75 clicks, 2,500 impr., 2 conv.
   evidence: …and 4 more row(s) (full list in --format json)
…8 more findings: a starved brand winner at 45% impression share, a
competitor keyword at 6x median CPA, a duplicated keyword, low CTR/CVR.
```

Note the total: the findings above overlap heavily (that $811 keyword is also the low-CVR finding and most of the anomaly day), yet spend to review counts each row once. See [How the total works](#how-the-total-works).

## The rules

| Rule | Fires when | Amount at stake |
|---|---|---|
| `zero_conversion_spend` | entity spent ≥ threshold, 0 conversions | its spend |
| `search_term_bleed` | search term spent ≥ threshold, 0 conversions; suggests a negative (broad for non-buyer tokens like *free/jobs/tutorial*, exact otherwise) | its spend |
| `cpa_outlier` | CPA ≥ 2× the account **median** CPA (medians/MAD, so one runaway doesn't move the bar) | spend above median cost for its conversions |
| `low_ctr` | CTR < 40% of median, on ≥1,000 impressions | its spend |
| `low_cvr` | conversion rate < 40% of median, on ≥100 clicks | its spend |
| `daily_spend_anomaly` | a day's spend is a MAD outlier (modified z ≥ 3.5, ≥5 days of data) | excess over the median day |
| `duplicate_keyword` | same keyword in ≥2 campaigns | spend outside the best performer |
| `budget_pacing` | month-to-date projection misses `--monthly-budget` by >5% | projected over/underspend *(pacing — excluded from the total)* |
| `low_impression_share_winner` | CPA ≤ 0.8× median but impression share ≤60% (needs the share column) | current spend *(opportunity — excluded from the total)* |

Rules that lack their inputs stay silent: no date column, no pacing; no impression-share column, no starved-winner rule; fewer than three converting entities, no median to judge against.

## How the total works

Each waste finding claims a portion of specific rows (a CPA outlier claims only the excess, a zero-conversion finding claims the lot). **Spend to review = for each row, the largest portion any single finding claimed, capped at that row's spend, summed over rows.** A keyword that is zero-conversion, duplicated *and* low-CVR contributes its spend once. Pacing projections and impression-share headroom are excluded — they aren't spend that happened. There's a test (`test_double_count_guard`) that would fail if this ever regressed.

## Configuration

Thresholds via config file or `--set key=value` (repeatable):

```toml
# adwaste.toml  (JSON works too)
[thresholds]
zero_conversion_min_spend = 75
search_term_min_spend = 20
cpa_outlier_multiplier = 2.0
cpa_min_spend = 50
ctr_low_ratio = 0.4
ctr_min_impressions = 1000
cvr_low_ratio = 0.4
cvr_min_clicks = 100
daily_anomaly_mad_threshold = 3.5
daily_anomaly_min_days = 5
duplicate_keyword_min_spend = 10
impression_share_max = 0.60
high_performer_cpa_ratio = 0.8
pacing_tolerance = 0.05
severity_high_amount = 500
severity_medium_amount = 100
monthly_budget = 5000
```

```bash
adwaste audit export.csv --config adwaste.toml
adwaste audit export.csv --set zero_conversion_min_spend=200 --set cpa_outlier_multiplier=3
```

Thresholds are in your account's currency — the defaults assume a small-to-mid account in dollars/euros/pounds; for ₹ or large accounts, raise them (and the severity amounts).

### Column mapping

Google and Meta headers are auto-detected, including `Amount spent (USD)`, `Conv. value`, `Search impr. share`, `$1,234.56`, `₹1,01,200`, `1.234,56`, `45.2%`, `< 10%`, `--`, tab/semicolon files, and a dozen date formats. For renamed or non-English columns, map them explicitly:

```toml
[columns]
campaign = "Kampagne"
spend = "Kosten"
clicks = "Klicks"
conversions = "Conversions"
```

Canonical fields: `campaign, ad_group, keyword, search_term, ad, day, spend, clicks, impressions, conversions, conversion_value, impression_share`. If a file can't be read, the error lists the headers it saw and what was missing — no guessing.

## Reports and CI gates

`--format terminal` (default), `markdown` (client-ready, evidence included), or `json` (every finding, every evidence row, rule details — built for agents and pipelines). `--currency` takes any symbol or code (`$ £ € ₹ 'AED '`).

Scheduled export + a gate makes a cheap account watchdog:

```bash
adwaste audit weekly.csv --monthly-budget 20000 --fail-on high          # exit 2 on high findings
adwaste audit weekly.csv --max-spend-to-review-pct 15                   # exit 2 above 15%
```

## Free, and bring your own key

adwaste is free and MIT-licensed, full stop. The whole audit — every rule, the double-count guard, terminal/Markdown/JSON, the CI gates — runs offline with **no API key, no account, no paid service, no dependencies, no telemetry, and no bundled keys**. There is no hosted tier the free version is a funnel for; a plain `adwaste audit` never even loads the one module that can touch a network.

The single optional extra is `--explain`: after the audit, it asks a model **you** choose to draft the client-ready summary you'd otherwise write by hand — the opening summary, findings as prioritised actions (pause/negate, investigate first, headroom to fund), and, for search-term findings, each suggested negative keyword with a one-line rationale a client can approve. The prompt holds the same lines the tool does: only the audit's numbers, "spend to review" never savings, innocent explanations kept visible. It's a draft labelled as one; you review it before it goes anywhere.

You bring the key, via environment only (never a config file or a flag):

| Variable | What |
|---|---|
| `ADWASTE_LLM_API_KEY` | your key (`OPENAI_API_KEY` works as a fallback) |
| `ADWASTE_LLM_BASE_URL` | any OpenAI-compatible endpoint (default `https://api.openai.com/v1`) |
| `ADWASTE_LLM_MODEL` | model at that endpoint (default `gpt-4o-mini`) |

```bash
ADWASTE_LLM_API_KEY=... adwaste audit export.csv --monthly-budget 20000 --explain
ADWASTE_LLM_BASE_URL=https://your-provider.example/v1 ADWASTE_LLM_MODEL=their-model \
  ADWASTE_LLM_API_KEY=... adwaste audit export.csv --format markdown -o audit.md --explain
```

**Or keep it entirely local with [Ollama](https://ollama.com)** — no key, no cost, nothing leaves the machine:

```bash
ollama pull llama3.1
adwaste audit export.csv --ollama            # http://localhost:11434/v1
ADWASTE_LLM_MODEL=qwen3 adwaste audit export.csv --ollama
```

Any localhost `ADWASTE_LLM_BASE_URL` likewise needs no key. Plain `http` to a *remote* endpoint is refused outright — your key and a client's report don't travel in clear text.

**What `--explain` sends, exactly.** Only when you pass the flag, and only to the endpoint you configured: the summary aggregates (totals, dates, platforms, counts) and up to 25 findings (rule, severity, amount, title, fix, rule details). It never sends the CSV, the evidence rows, row ids, or file names. Finding titles do name campaigns, keywords, and search terms — that is real report data, so sending it to a hosted provider is your call to make per run, under your agreement with them and your client. If that call is ever "no", `--ollama` or no flag at all loses you nothing but the draft.

**No key? Nothing happens.** `--explain` with no key and no local endpoint prints one line saying it was skipped and hands you the complete audit, exit code unchanged. Same if the endpoint is down or rejects the key: the explanation is garnish, and it never takes the audit — or a CI gate's verdict — down with it. If you do use a hosted model, that request is billed to your key at your provider's rates; adwaste adds nothing on top and has no way to.

## Use it from an AI agent

`skills/adwaste/SKILL.md` is a bundled Agent Skill: point Claude Code, Codex, or any skill-aware agent at it and it can run audits, read the JSON, and brief you — with instructions to keep the "spend to review, not savings" framing and never apply changes.

## FAQ

**Is my data uploaded anywhere?** Not by the audit — it's a local script with no dependencies, and a plain run makes no network calls at all. The one exception is the opt-in `--explain` flag, which sends the summary aggregates and findings (never the CSV or evidence rows) to the endpoint *you* configured with *your* key; `--ollama` keeps even that on your machine. See [Free, and bring your own key](#free-and-bring-your-own-key).

**Why not the Google/Meta APIs?** API access means developer tokens, app review, and a client granting account access to a tool. A CSV takes two minutes and works for accounts you'll never get API access to — audits, pitches, handovers.

**It flagged something that's actually fine.** Expected, sometimes: a competitor campaign *should* have a worse CPA, a geo split *should* duplicate keywords. Findings say what to check before acting, and thresholds are yours to tune. It's a review list with receipts, not an autopilot.

**Conversions look wrong.** adwaste audits the export you gave it. If tracking is broken, zero-conversion findings will be loud about exactly that — the first fix line tells you to check the tag.

**Ambiguous dates?** ISO and named-month dates are exact. `01/12/2026` is read as US `MM/DD/YYYY`; export in ISO if your account isn't US-formatted.

**Multiple currencies in one run?** Don't. Amounts are summed as plain numbers; audit each currency separately.

## Non-goals

Platform APIs, auto-applying changes, bid management, and guaranteed savings. If a tool promises you a savings number from a CSV, it's selling something.

## Development

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

Standard library only, Python 3.11+. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT © 2026 Sameer Alam.
