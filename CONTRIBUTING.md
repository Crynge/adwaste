# Contributing

Thanks for looking. adwaste is deliberately small: Python 3.11+,
standard library only, no account access, and an audit that runs fully
offline with no key. The sole network code is the opt-in, bring-your-
own-key `--explain` in `explain.py`, imported only when that flag is
passed. PRs that keep it that way are very welcome.

## Setup

```bash
git clone https://github.com/Crynge/adwaste.git
cd adwaste
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

No install step, no dev dependencies.

## Especially welcome

- **Export shapes from the wild** — TikTok, LinkedIn, Microsoft Ads,
  Amazon, non-English Google/Meta headers. Send a header row plus two or
  three *invented* data rows; never a real client export.
- **New rules**, if each finding cites its evidence rows, states an
  amount at stake, integrates with the per-row double-count guard
  (`row_amounts`), and comes with a test.
- Threshold feedback from real account sizes and currencies.

## Ground rules

- Language stays honest: "spend to review", never promised savings.
- The core stays free and keyless: no required API key, paid service,
  telemetry, or bundled keys, ever. AI is optional bring-your-own-key
  (or local Ollama), off unless the user passes the flag, and its
  absence or failure never degrades the audit.
- Nothing auto-applies changes to an ad account. Ever.
- Every rule needs a test; parsing changes need an edge-case test.
- Robust stats (median/MAD) over means, unless you argue otherwise.
