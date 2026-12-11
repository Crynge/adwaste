"""The ``adwaste`` command line."""

from __future__ import annotations

import argparse
import sys
from dataclasses import fields
from pathlib import Path

from . import __version__
from .ingest import IngestError, load_many
from .models import Config, ConfigError, Thresholds, load_config
from .report import RENDERERS
from .rules import run_audit

_SEVERITY_RANK = {"low": 1, "medium": 2, "high": 3}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="adwaste",
        description="Evidence-cited waste audit for Google Ads / Meta Ads "
                    "CSV exports. Local, no API keys, no account access.",
    )
    parser.add_argument("--version", action="version",
                        version=f"adwaste {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    audit = sub.add_parser("audit", help="audit one or more CSV exports")
    audit.add_argument("files", nargs="+", help="Google Ads / Meta Ads CSV export(s)")
    audit.add_argument("--format", choices=sorted(RENDERERS), default="terminal")
    audit.add_argument("--output", "-o", help="write the report here instead of stdout")
    audit.add_argument("--currency", default="$",
                       help="currency symbol/code for display, e.g. $ £ € ₹ 'AED ' (default $)")
    audit.add_argument("--config", help="TOML/JSON config: [thresholds] and [columns]")
    audit.add_argument("--monthly-budget", type=float,
                       help="enable the budget-pacing rule against this monthly budget")
    audit.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                       dest="overrides",
                       help="override one threshold, e.g. --set zero_conversion_min_spend=100 "
                            "(repeatable)")
    audit.add_argument("--fail-on", choices=["low", "medium", "high"],
                       help="exit 2 if any finding is at or above this severity (CI gate)")
    audit.add_argument("--max-spend-to-review-pct", type=float,
                       help="exit 2 if spend to review exceeds this %% of total spend")
    audit.add_argument("--explain", action="store_true",
                       help="optional: append an AI-drafted client-ready "
                            "summary using YOUR key (ADWASTE_LLM_API_KEY or "
                            "OPENAI_API_KEY; ADWASTE_LLM_BASE_URL/_MODEL for "
                            "any OpenAI-compatible endpoint). Sends the "
                            "summary and findings, never the CSV or evidence "
                            "rows. No key set = skipped, audit unchanged")
    audit.add_argument("--ollama", action="store_true",
                       help="like --explain, but against local Ollama "
                            "(http://localhost:11434/v1, no key, nothing "
                            "leaves the machine; ADWASTE_LLM_MODEL picks "
                            "the model)")
    return parser


def _apply_overrides(config: Config, overrides: list[str]) -> None:
    known = {f.name: f for f in fields(Thresholds)}
    for item in overrides:
        if "=" not in item:
            raise ConfigError(f"--set expects KEY=VALUE, got {item!r}")
        key, _, value = item.partition("=")
        key = key.strip()
        if key not in known:
            raise ConfigError(
                f"unknown threshold {key!r}. Known: {', '.join(sorted(known))}")
        try:
            parsed: float | int = float(value)
        except ValueError as exc:
            raise ConfigError(f"--set {key}: {value!r} is not a number") from exc
        if known[key].type in ("int", int):
            parsed = int(parsed)
        setattr(config.thresholds, key, parsed)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = load_config(args.config) if args.config else Config()
        _apply_overrides(config, args.overrides)
        if args.monthly_budget is not None:
            config.thresholds.monthly_budget = args.monthly_budget
        rows = load_many(args.files, config)
    except (ConfigError, IngestError) as exc:
        print(f"adwaste: {exc}", file=sys.stderr)
        return 1

    audit = run_audit(rows, config.thresholds)
    explanation = None
    skip_note = None
    if args.explain or args.ollama:
        # Imported here, not at module level: a plain audit never even
        # loads the one module that can touch a network.
        from .explain import (ExplainError, generate_explanation,
                              llm_config_from_env)
        llm = llm_config_from_env(ollama=args.ollama)
        if llm is None:
            skip_note = ("adwaste: --explain skipped (no API key set and "
                         "no local endpoint; the audit is complete without it)")
        else:
            try:
                explanation = generate_explanation(audit, llm,
                                                   currency=args.currency)
            except ExplainError as exc:
                # The explanation is garnish; it never takes the audit
                # (or a CI gate's exit code) down with it.
                skip_note = ("adwaste: --explain skipped "
                             f"({' '.join(str(exc).split())}; "
                             "the audit is complete without it)")
    text = RENDERERS[args.format](audit, currency=args.currency,
                                  explanation=explanation)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"wrote {args.output}", file=sys.stderr)
    else:
        sys.stdout.write(text)
    if skip_note:
        print(skip_note, file=sys.stderr)

    if args.fail_on and any(
        _SEVERITY_RANK[f.severity] >= _SEVERITY_RANK[args.fail_on]
        for f in audit.findings
    ):
        print(f"adwaste: gate failed — finding(s) at or above "
              f"'{args.fail_on}' severity", file=sys.stderr)
        return 2
    if args.max_spend_to_review_pct is not None:
        pct = audit.summary()["spend_to_review_pct"]
        if pct > args.max_spend_to_review_pct:
            print(f"adwaste: gate failed — spend to review is {pct}% "
                  f"(limit {args.max_spend_to_review_pct}%)", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
