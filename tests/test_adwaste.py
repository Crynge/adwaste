"""Tests for parsing edge cases, every rule, the double-count guard, CLI."""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from adwaste.cli import main  # noqa: E402
from adwaste.ingest import (  # noqa: E402
    IngestError, load_csv, parse_day, parse_number, parse_percent,
)
from adwaste.models import Config, Row, Thresholds, load_config  # noqa: E402
from adwaste.rules import run_audit  # noqa: E402

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def row(i, campaign="C", spend=100.0, clicks=100, impressions=2000,
        conversions=2.0, **kw):
    return Row(row_id=f"t.csv:{i}", source_file="t.csv", platform="google",
               line_number=i, campaign=campaign, spend=spend, clicks=clicks,
               impressions=impressions, conversions=conversions, **kw)


def rules_fired(audit):
    return {f.rule for f in audit.findings}


class Parsing(unittest.TestCase):
    def test_numbers(self):
        cases = {
            "$1,234.56": 1234.56, "£99": 99, "₹1,01,200": 101200,
            "1.234,56": 1234.56, "12,50": 12.50, "(12.5)": -12.5,
            "1.2K": 1200, "3M": 3_000_000, "USD 42.00": 42.0, "0": 0,
            "--": None, "": None, "n/a": None, "abc": None,
        }
        for text, expected in cases.items():
            self.assertEqual(parse_number(text), expected, text)

    def test_percents(self):
        self.assertAlmostEqual(parse_percent("45.2%"), 0.452)
        self.assertAlmostEqual(parse_percent("< 10%"), 0.10)
        self.assertAlmostEqual(parse_percent("0.45"), 0.45)
        self.assertIsNone(parse_percent("--"))

    def test_dates(self):
        for text in ("2026-12-01", "2026/12/01", "1 Dec 2026",
                     "Dec 1, 2026", "12/01/2026", "20261201",
                     "2026-12-01 - 2026-12-07"):
            self.assertEqual(parse_day(text), date(2026, 12, 1), text)
        self.assertIsNone(parse_day("not a date"))

    def test_google_sample(self):
        rows = load_csv(EXAMPLES / "google-ads-keywords.csv")
        self.assertEqual(len(rows), 49)  # title rows + Total row skipped
        self.assertTrue(all(r.platform == "google" for r in rows))
        self.assertTrue(all(r.day and r.keyword for r in rows))
        self.assertTrue(all(0 < (r.impression_share or 0) <= 1 for r in rows))

    def test_meta_sample(self):
        rows = load_csv(EXAMPLES / "meta-ads.csv")
        self.assertEqual(len(rows), 6)
        self.assertTrue(all(r.platform == "meta" and r.ad for r in rows))
        self.assertEqual(rows[0].ad_group, "Broad 25-44")  # ad set -> ad_group
        self.assertGreater(rows[0].conversions, 0)  # "Results"

    def test_unknown_headers_error_lists_them(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.csv"
            p.write_text("Foo,Bar\n1,2\n")
            with self.assertRaises(IngestError) as ctx:
                load_csv(p)
            self.assertIn("Foo", str(ctx.exception))
            self.assertIn("[columns]", str(ctx.exception))

    def test_column_mapping_override_and_semicolons(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "de.csv"
            p.write_text("Kampagne;Kosten;Klicks;Conversions\n"
                         "Marke;1.234,56;300;0\n", encoding="utf-8")
            cfg = Config(columns={"campaign": ["Kampagne"],
                                  "spend": ["Kosten"], "clicks": ["Klicks"]})
            rows = load_csv(p, cfg)
            self.assertEqual(rows[0].campaign, "Marke")
            self.assertAlmostEqual(rows[0].spend, 1234.56)

    def test_config_toml_and_json_and_bad_key(self):
        with tempfile.TemporaryDirectory() as d:
            toml = Path(d) / "c.toml"
            toml.write_text('[thresholds]\nzero_conversion_min_spend = 75\n'
                            '[columns]\nspend = "Kosten"\n')
            cfg = load_config(toml)
            self.assertEqual(cfg.thresholds.zero_conversion_min_spend, 75)
            self.assertEqual(cfg.columns["spend"], ["Kosten"])
            js = Path(d) / "c.json"
            js.write_text(json.dumps({"thresholds": {"monthly_budget": 9000}}))
            self.assertEqual(load_config(js).thresholds.monthly_budget, 9000)
            bad = Path(d) / "b.toml"
            bad.write_text("[thresholds]\nnope = 1\n")
            with self.assertRaises(ValueError):
                load_config(bad)


class Rules(unittest.TestCase):
    def test_zero_conversion_threshold(self):
        rows = [row(1, keyword="dead", spend=200, conversions=0),
                row(2, keyword="small", spend=20, conversions=0),
                row(3, keyword="alive", spend=200, conversions=5)]
        fired = [f for f in run_audit(rows).findings
                 if f.rule == "zero_conversion_spend"]
        self.assertEqual(len(fired), 1)
        self.assertEqual(fired[0].amount_at_stake, 200)
        self.assertEqual(fired[0].evidence[0]["line"], 1)

    def test_search_term_negatives(self):
        rows = [row(1, search_term="free shoes download", spend=80, conversions=0),
                row(2, search_term="rivalbrand returns policy", spend=60, conversions=0),
                row(3, search_term="buy shoes", spend=90, conversions=3)]
        fired = {f.details["search_term"]: f.details["negative"]
                 for f in run_audit(rows).findings if f.rule == "search_term_bleed"}
        self.assertEqual(fired["free shoes download"]["match_type"], "broad")
        self.assertEqual(fired["rivalbrand returns policy"],
                         {"match_type": "exact", "text": "rivalbrand returns policy"})
        self.assertNotIn("buy shoes", fired)

    def test_cpa_outlier_uses_median_excess(self):
        rows = [row(1, keyword="a", spend=100, conversions=5),   # CPA 20
                row(2, keyword="b", spend=110, conversions=5),   # CPA 22
                row(3, keyword="c", spend=120, conversions=5),   # CPA 24
                row(4, keyword="d", spend=400, conversions=2)]   # CPA 200
        fired = [f for f in run_audit(rows).findings if f.rule == "cpa_outlier"]
        self.assertEqual(len(fired), 1)
        self.assertEqual(fired[0].details["median_cpa"], 23.0)
        self.assertAlmostEqual(fired[0].amount_at_stake, 400 - 23 * 2)

    def test_ctr_and_cvr_anomalies(self):
        rows = [row(i, keyword=f"ok{i}", spend=100, clicks=100,
                    impressions=2000, conversions=5) for i in range(1, 5)]
        rows.append(row(9, keyword="invisible", spend=100, clicks=10,
                        impressions=20000, conversions=0))
        rows.append(row(10, keyword="leaky", spend=100, clicks=500,
                        impressions=10000, conversions=1))
        fired = rules_fired(run_audit(rows))
        self.assertIn("low_ctr", fired)
        self.assertIn("low_cvr", fired)

    def test_budget_pacing_over_and_under_and_aggregated(self):
        def days(spend):
            return [row(d, keyword="k", spend=spend, day=date(2026, 12, d))
                    for d in range(1, 8)]
        over = run_audit(days(300), Thresholds(monthly_budget=5000))
        f = [x for x in over.findings if x.rule == "budget_pacing"][0]
        self.assertEqual(f.details["direction"], "overspend")
        self.assertEqual(f.category, "pacing")
        under = run_audit(days(50), Thresholds(monthly_budget=5000))
        self.assertEqual([x for x in under.findings
                          if x.rule == "budget_pacing"][0].details["direction"],
                         "underspend")
        # one aggregated date cannot pace
        agg = run_audit([row(1, spend=3000, day=date(2026, 12, 1))],
                        Thresholds(monthly_budget=5000))
        self.assertNotIn("budget_pacing", rules_fired(agg))
        # no budget -> no pacing rule
        self.assertNotIn("budget_pacing", rules_fired(run_audit(days(300))))

    def test_daily_anomaly_mad(self):
        spends = [100, 105, 95, 102, 98, 101, 700]
        rows = [row(d, keyword="k", spend=s, conversions=3,
                    day=date(2026, 12, d))
                for d, s in enumerate(spends, 1)]
        fired = [f for f in run_audit(rows).findings
                 if f.rule == "daily_spend_anomaly"]
        self.assertEqual(len(fired), 1)
        self.assertEqual(fired[0].details["date"], "2026-12-07")
        self.assertAlmostEqual(fired[0].amount_at_stake, 700 - 101)

    def test_duplicate_keyword_keeps_best(self):
        rows = [row(1, campaign="Generic", keyword="shoes", spend=100, conversions=5),
                row(2, campaign="Sale", keyword="Shoes", spend=80, conversions=0),
                row(3, campaign="Generic", keyword="boots", spend=50, conversions=2)]
        fired = [f for f in run_audit(rows).findings
                 if f.rule == "duplicate_keyword"]
        self.assertEqual(len(fired), 1)
        self.assertEqual(fired[0].details["kept_campaign"], "Generic")
        self.assertEqual(fired[0].amount_at_stake, 80)

    def test_low_impression_share_winner_is_opportunity(self):
        rows = [row(1, keyword="starved", spend=100, conversions=10,
                    impression_share=0.4),
                row(2, keyword="b", spend=100, conversions=5, impression_share=0.9),
                row(3, keyword="c", spend=120, conversions=5, impression_share=0.8),
                row(4, keyword="d", spend=90, conversions=3)]  # no share column
        audit = run_audit(rows)
        fired = [f for f in audit.findings
                 if f.rule == "low_impression_share_winner"]
        self.assertEqual(len(fired), 1)
        self.assertEqual(fired[0].category, "opportunity")
        self.assertEqual(fired[0].row_amounts, {})  # never in waste total

    def test_double_count_guard(self):
        # One row that is zero-conversion, low-CVR, low-CTR and duplicated:
        # its spend must enter the total exactly once.
        rows = [row(i, keyword=f"ok{i}", spend=100, clicks=100,
                    impressions=2000, conversions=5) for i in range(1, 5)]
        rows.append(row(8, campaign="Generic", keyword="dup", spend=100,
                        clicks=100, impressions=2000, conversions=5))
        rows.append(row(9, campaign="Sale", keyword="dup", spend=300,
                        clicks=200, impressions=100000, conversions=0))
        audit = run_audit(rows)
        fired_on_row = [f.rule for f in audit.findings if "t.csv:9" in f.row_amounts]
        self.assertGreaterEqual(len(fired_on_row), 3, fired_on_row)
        naive = sum(f.amount_at_stake for f in audit.findings
                    if f.category == "waste")
        self.assertLess(audit.spend_to_review, naive)
        self.assertAlmostEqual(audit.spend_to_review, 300)

    def test_pacing_excluded_from_total(self):
        rows = [row(d, keyword="k", spend=300, conversions=10,
                    day=date(2026, 12, d)) for d in range(1, 8)]
        audit = run_audit(rows, Thresholds(monthly_budget=1000))
        self.assertIn("budget_pacing", rules_fired(audit))
        self.assertEqual(audit.spend_to_review, 0)

    def test_samples_trigger_every_rule(self):
        fired = set()
        for name in ("google-ads-keywords.csv", "google-ads-search-terms.csv",
                     "meta-ads.csv"):
            audit = run_audit(load_csv(EXAMPLES / name),
                              Thresholds(monthly_budget=5000))
            fired |= rules_fired(audit)
            for f in audit.findings:
                self.assertTrue(f.evidence and f.fix and f.severity)
        self.assertEqual(fired, {
            "zero_conversion_spend", "search_term_bleed", "cpa_outlier",
            "low_ctr", "low_cvr", "budget_pacing", "daily_spend_anomaly",
            "duplicate_keyword", "low_impression_share_winner"})


class Cli(unittest.TestCase):
    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_json_and_currency_and_gate(self):
        code, out, _ = self.run_cli(
            ["audit", str(EXAMPLES / "meta-ads.csv"),
             "--format", "json", "--currency", "£"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["currency"], "£")
        self.assertGreater(data["summary"]["spend_to_review"], 0)
        self.assertIn("not promised savings", data["summary"]["method"])

        code, _, err = self.run_cli(
            ["audit", str(EXAMPLES / "google-ads-keywords.csv"),
             "--fail-on", "high"])
        self.assertEqual(code, 2)
        self.assertIn("gate failed", err)

        code, _, _ = self.run_cli(
            ["audit", str(EXAMPLES / "google-ads-keywords.csv"),
             "--max-spend-to-review-pct", "99"])
        self.assertEqual(code, 0)

    def test_markdown_output_file_and_set_override(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / "audit.md"
            code, _, _ = self.run_cli(
                ["audit", str(EXAMPLES / "google-ads-search-terms.csv"),
                 "--format", "markdown", "-o", str(target),
                 "--set", "search_term_min_spend=1000"])
            self.assertEqual(code, 0)
            text = target.read_text()
            self.assertIn("# adwaste audit", text)
            self.assertNotIn("search_term_bleed", text)  # threshold raised

    def test_missing_file_is_clean_error(self):
        code, _, err = self.run_cli(["audit", "nope.csv"])
        self.assertEqual(code, 1)
        self.assertIn("not found", err)


if __name__ == "__main__":
    unittest.main()
