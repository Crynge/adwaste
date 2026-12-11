# Changelog

## 0.2.0 — 2026-12-11

- Optional bring-your-own-key `--explain`: appends an AI-drafted,
  client-ready summary (opening summary, prioritised actions, negative-
  keyword rationale for search-term findings) to any report format,
  using the user's own key at any OpenAI-compatible endpoint
  (`ADWASTE_LLM_API_KEY`, fallback `OPENAI_API_KEY`;
  `ADWASTE_LLM_BASE_URL`; `ADWASTE_LLM_MODEL`), stdlib `urllib` only.
  `--ollama` does the same against local Ollama with no key at all.
- The audit is unchanged and stays the product: free, MIT, offline, no
  key, account, paid service, dependencies, telemetry, or bundled keys.
  `explain.py` is the only network code and is imported only when the
  flag is passed; it sends summary aggregates and up to 25 findings,
  never the CSV, evidence rows, or file names, and only to the endpoint
  the user configured. No key, a down endpoint, or a rejected key means
  one skip line and the complete audit, exit code untouched. Plain
  http to a remote endpoint is refused.
- 14 new tests (36 total): no-key paths, mocked transport (no real
  network or keys), Ollama/local endpoints, payload narrowing, failure
  isolation, and rendering in every format.

## 0.1.0 — 2026-12-11

First release.

- Tolerant CSV ingestion for Google Ads and Meta Ads exports: title and
  Total rows, currency symbols and thousands separators (US, EU, Indian
  grouping), percentages, `--`, tab/semicolon files, UTF-16, a dozen
  date formats, explicit `[columns]` mapping override in TOML/JSON, and
  errors that list the headers actually seen.
- Nine rules with configurable thresholds: zero-conversion spend,
  search-term bleed with negative-keyword match-type suggestions, CPA
  outliers vs the account median, low CTR, low CVR, budget pacing vs a
  monthly budget, MAD daily-spend anomalies, duplicate keywords across
  campaigns, and low-impression-share high performers.
- Every finding carries amount at stake, cited evidence rows, severity,
  and a plain-English fix. Spend to review is a per-row union — no
  double-counting; pacing and opportunity findings excluded.
- Terminal, Markdown, and JSON reports; `--currency`; `--fail-on` and
  `--max-spend-to-review-pct` exit-code gates for scheduled checks.
- Synthetic Google keyword, Google search-term, and Meta sample exports,
  and a bundled Agent Skill (`skills/adwaste/SKILL.md`).
