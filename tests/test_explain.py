"""Optional BYOK --explain: no-key path, mocked transport, Ollama.

No test touches a network or a real key: the transport is injected (or
patched to blow up if called), and every key below is a fake string.
"""

import io
import json
import os
import sys
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from adwaste import explain as explain_mod  # noqa: E402
from adwaste.cli import main  # noqa: E402
from adwaste.explain import (  # noqa: E402
    ExplainError, LLMConfig, audit_payload, generate_explanation,
    llm_config_from_env,
)
from adwaste.ingest import load_csv  # noqa: E402
from adwaste.models import Thresholds  # noqa: E402
from adwaste.report import render_json, render_markdown, render_terminal  # noqa: E402
from adwaste.rules import run_audit  # noqa: E402

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
SAMPLE = str(EXAMPLES / "google-ads-keywords.csv")


def sample_audit():
    return run_audit(load_csv(SAMPLE), Thresholds(monthly_budget=5000))


def run_cli(argv, env):
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.dict(os.environ, env, clear=True):
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
    return code, out.getvalue(), err.getvalue()


def fake_response(text="Draft summary."):
    return json.dumps(
        {"choices": [{"message": {"content": text}}]}).encode()


class ConfigResolution(unittest.TestCase):
    def test_no_key_no_local_endpoint_is_none_not_an_error(self):
        self.assertIsNone(llm_config_from_env({}))
        self.assertIsNone(llm_config_from_env(
            {"ADWASTE_LLM_BASE_URL": "https://llm.example.com/v1"}))

    def test_own_key_wins_openai_key_is_the_fallback(self):
        cfg = llm_config_from_env({"OPENAI_API_KEY": "fake-fallback"})
        self.assertEqual(cfg.api_key, "fake-fallback")
        self.assertEqual(cfg.base_url, "https://api.openai.com/v1")
        cfg = llm_config_from_env({
            "ADWASTE_LLM_API_KEY": "fake-own",
            "OPENAI_API_KEY": "fake-fallback",
            "ADWASTE_LLM_BASE_URL": "https://llm.example.com/v1/",
            "ADWASTE_LLM_MODEL": "some-model",
        })
        self.assertEqual(
            (cfg.api_key, cfg.base_url, cfg.model),
            ("fake-own", "https://llm.example.com/v1", "some-model"))

    def test_ollama_and_local_endpoints_need_no_key(self):
        cfg = llm_config_from_env({}, ollama=True)
        self.assertEqual((cfg.base_url, cfg.model, cfg.api_key),
                         ("http://localhost:11434/v1", "llama3.1", None))
        cfg = llm_config_from_env({
            "ADWASTE_LLM_BASE_URL": "http://127.0.0.1:11434/v1",
            "ADWASTE_LLM_MODEL": "qwen3",
        })
        self.assertEqual((cfg.model, cfg.api_key), ("qwen3", None))


class MockedTransport(unittest.TestCase):
    def test_request_shape_and_aggregates_only_payload(self):
        seen = {}

        def transport(request, timeout):
            seen["url"] = request.full_url
            seen["auth"] = request.get_header("Authorization")
            seen["body"] = json.loads(request.data)
            return fake_response("Spend to review is the headline.")

        cfg = LLMConfig("https://llm.example.com/v1", "some-model", "fake-key")
        text = generate_explanation(sample_audit(), cfg, currency="$",
                                    transport=transport)
        self.assertEqual(text, "Spend to review is the headline.")
        self.assertEqual(seen["url"],
                         "https://llm.example.com/v1/chat/completions")
        self.assertEqual(seen["auth"], "Bearer fake-key")
        self.assertEqual(seen["body"]["model"], "some-model")
        system, user = (m["content"] for m in seen["body"]["messages"])
        self.assertIn("spend to review", system)
        self.assertIn("never savings", system)
        payload = json.loads(user)
        self.assertIn("spend_to_review", payload["summary"])
        self.assertTrue(payload["findings"])
        # Report aggregates go out; the export itself never does.
        for leaked in ("evidence", "row_id", "google-ads-keywords.csv",
                       '"files"', '"line"'):
            self.assertNotIn(leaked, user)

    def test_ollama_request_carries_no_authorization(self):
        seen = {}

        def transport(request, timeout):
            seen["url"] = request.full_url
            seen["auth"] = request.get_header("Authorization")
            return fake_response()

        generate_explanation(sample_audit(), llm_config_from_env({}, ollama=True),
                             transport=transport)
        self.assertEqual(seen["url"],
                         "http://localhost:11434/v1/chat/completions")
        self.assertIsNone(seen["auth"])

    def test_findings_are_capped_with_the_omission_counted(self):
        audit = sample_audit()
        audit.findings = audit.findings * 4  # well past the cap
        payload = audit_payload(audit)
        self.assertEqual(len(payload["findings"]), explain_mod.MAX_FINDINGS)
        self.assertEqual(payload["findings_omitted"],
                         len(audit.findings) - explain_mod.MAX_FINDINGS)

    def test_plain_http_to_a_remote_endpoint_is_refused_unsent(self):
        def transport(request, timeout):  # pragma: no cover - must not run
            raise AssertionError("transport called for clear-text remote")

        cfg = LLMConfig("http://llm.example.com/v1", "m", "fake-key")
        with self.assertRaises(ExplainError):
            generate_explanation(sample_audit(), cfg, transport=transport)

    def test_endpoint_failures_are_one_line_and_key_free(self):
        cfg = LLMConfig("https://llm.example.com/v1", "m", "fake-secret")

        def http_error(request, timeout):
            raise urllib.error.HTTPError(request.full_url, 401, "no", {}, None)

        def unreachable(request, timeout):
            raise urllib.error.URLError("connection refused")

        for transport, needle in ((http_error, "HTTP 401"),
                                  (unreachable, "could not reach"),
                                  (lambda r, t: b"not json", "OpenAI-compatible"),
                                  (lambda r, t: fake_response("  "), "empty")):
            with self.assertRaises(ExplainError) as caught:
                generate_explanation(sample_audit(), cfg, transport=transport)
            self.assertIn(needle, str(caught.exception))
            self.assertNotIn("fake-secret", str(caught.exception))
            self.assertNotIn("\n", str(caught.exception))


class CliPaths(unittest.TestCase):
    def test_plain_audit_never_touches_the_network(self):
        with mock.patch("urllib.request.urlopen",
                        side_effect=AssertionError("network in core audit")):
            code, out, err = run_cli(
                ["audit", SAMPLE, "--monthly-budget", "5000"],
                {"ADWASTE_LLM_API_KEY": "fake-key"})  # key set, no --explain
        self.assertEqual(code, 0)
        self.assertIn("Spend to review:", out)
        self.assertEqual(err, "")

    def test_explain_without_a_key_skips_in_one_line(self):
        code, out, err = run_cli(
            ["audit", SAMPLE, "--monthly-budget", "5000", "--explain"], {})
        self.assertEqual(code, 0)
        self.assertIn("Spend to review:", out)
        self.assertNotIn("Client-ready summary", out)
        self.assertEqual(len(err.strip().splitlines()), 1)
        self.assertIn("--explain skipped (no API key set", err)

    def test_explain_without_a_key_keeps_json_parseable(self):
        code, out, err = run_cli(
            ["audit", SAMPLE, "--format", "json", "--explain"], {})
        self.assertEqual(code, 0)
        report = json.loads(out)  # the skip note went to stderr, not here
        self.assertNotIn("explanation", report)
        self.assertTrue(report["findings"])

    def test_explain_failure_never_takes_the_audit_or_gate_down(self):
        with mock.patch.object(explain_mod, "generate_explanation",
                               side_effect=ExplainError("endpoint is down")):
            code, out, err = run_cli(
                ["audit", SAMPLE, "--explain", "--fail-on", "high"],
                {"ADWASTE_LLM_API_KEY": "fake-key"})
        self.assertEqual(code, 2)  # the CI gate's verdict, not the LLM's
        self.assertIn("Spend to review:", out)
        self.assertIn("--explain skipped (endpoint is down;", err)

    def test_explain_success_appends_the_draft(self):
        with mock.patch.object(explain_mod, "generate_explanation",
                               return_value="Dear client, here is the draft."):
            code, out, err = run_cli(["audit", SAMPLE, "--explain"],
                                     {"ADWASTE_LLM_API_KEY": "fake-key"})
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Client-ready summary (AI-drafted with your own key", out)
        self.assertTrue(out.rstrip().endswith("Dear client, here is the draft."))


class Rendering(unittest.TestCase):
    def test_every_format_carries_the_explanation_only_when_present(self):
        audit = sample_audit()
        self.assertIn("## Client-ready summary",
                      render_markdown(audit, explanation="Draft."))
        self.assertIn("review before sending",
                      render_terminal(audit, explanation="Draft."))
        self.assertEqual(
            json.loads(render_json(audit, explanation="Draft."))["explanation"],
            "Draft.")
        self.assertNotIn("explanation", json.loads(render_json(audit)))
        self.assertNotIn("Client-ready", render_markdown(audit))


if __name__ == "__main__":
    unittest.main()
