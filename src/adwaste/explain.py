"""Optional bring-your-own-key explanation of a finished audit.

This module is the *only* network code in adwaste, and the CLI imports
it only when the user passes ``--explain`` (or ``--ollama``). The audit
itself — ingestion, rules, totals, every report format — never needs a
key, an account, or a connection.

What ``--explain`` sends, and only to the endpoint the user configured:
the audit summary aggregates (totals, dates, platforms, counts) and up
to :data:`MAX_FINDINGS` findings (rule, severity, amount, title, fix,
rule details). It does **not** send the CSV, the evidence rows, or file
names. Finding titles do name campaigns, keywords, and search terms —
that is report data, so pointing this at a hosted endpoint is a
decision the user makes explicitly, per run. Local Ollama keeps even
that on the machine.

Configuration is environment-only, so a key never lands in a config
file, shell history flag, or the repo:

- ``ADWASTE_LLM_API_KEY`` (fallback ``OPENAI_API_KEY``) — your key.
- ``ADWASTE_LLM_BASE_URL`` — any OpenAI-compatible endpoint
  (default ``https://api.openai.com/v1``).
- ``ADWASTE_LLM_MODEL`` — model name at that endpoint.

No key and no local endpoint means "skip the explanation", never an
error: :func:`llm_config_from_env` returns ``None`` and the caller
prints one line and moves on with the complete audit.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from .rules import Audit

DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini"
OLLAMA_BASE_URL = "http://localhost:11434/v1"
OLLAMA_DEFAULT_MODEL = "llama3.1"
MAX_FINDINGS = 25
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}

# A transport takes the prepared request and a timeout, returns the
# response body. Tests inject a fake; nothing here needs a real network.
Transport = Callable[[urllib.request.Request, float], bytes]


class ExplainError(RuntimeError):
    """The optional explanation failed; the audit is unaffected."""


@dataclass(frozen=True)
class LLMConfig:
    base_url: str
    model: str
    api_key: str | None = None  # None only for local endpoints (Ollama)

    @property
    def is_local(self) -> bool:
        return urllib.parse.urlparse(self.base_url).hostname in _LOCAL_HOSTS


def llm_config_from_env(
    environ: Mapping[str, str] | None = None, ollama: bool = False
) -> LLMConfig | None:
    """Resolve BYOK settings, or ``None`` when no explanation is possible.

    ``None`` is the normal no-key case, not a failure. A key is not
    required for a local endpoint (``--ollama``, or a localhost
    ``ADWASTE_LLM_BASE_URL``), which is how Ollama and other local
    OpenAI-compatible servers work.
    """
    env = os.environ if environ is None else environ
    api_key = (env.get("ADWASTE_LLM_API_KEY") or env.get("OPENAI_API_KEY")
               or "").strip() or None
    base_url = (env.get("ADWASTE_LLM_BASE_URL") or "").strip().rstrip("/")
    if not base_url:
        base_url = OLLAMA_BASE_URL if ollama else DEFAULT_BASE_URL
    parsed = urllib.parse.urlparse(base_url)
    local = parsed.hostname in _LOCAL_HOSTS
    model = (env.get("ADWASTE_LLM_MODEL") or "").strip()
    if not model:
        model = (OLLAMA_DEFAULT_MODEL if ollama or parsed.port == 11434
                 else DEFAULT_MODEL)
    if api_key is None and not local:
        return None
    return LLMConfig(base_url=base_url, model=model, api_key=api_key)


def audit_payload(audit: Audit, currency: str = "$") -> dict[str, Any]:
    """The aggregates-and-findings view that may leave the machine.

    Deliberately narrower than the JSON report: no file names, no
    evidence rows, no row ids or line numbers, and findings capped so a
    huge audit cannot turn into a huge (or expensive) request.
    """
    summary = audit.summary()
    summary.pop("files", None)  # file names can name the client
    findings = [
        {
            "rule": f.rule,
            "severity": f.severity,
            "category": f.category,
            "amount_at_stake": round(f.amount_at_stake, 2),
            "title": f.title,
            "fix": f.fix,
            "details": f.details,
        }
        for f in audit.findings[:MAX_FINDINGS]
    ]
    payload: dict[str, Any] = {
        "currency": currency,
        "summary": summary,
        "findings": findings,
    }
    omitted = len(audit.findings) - len(findings)
    if omitted > 0:
        payload["findings_omitted"] = omitted
    return payload


_SYSTEM_PROMPT = """\
You are drafting the client-ready summary of an ad-account waste audit \
for the performance marketer who ran it. They will review and edit it \
before anyone else sees it.

Rules you must not break:
- Use only the numbers in the audit data. Never invent, extrapolate, \
or re-sum findings: findings overlap, and "spend to review" already \
counts each row once.
- Call it "spend to review", never savings, and never promise an \
outcome. Pacing and impression-share opportunity findings are not \
waste and are excluded from that total; keep them separate.
- Keep the innocent explanations visible where a finding mentions \
them (broken tracking looks like zero conversions, competitor CPAs \
run high, geo splits duplicate keywords on purpose).
- Nothing is auto-applied; phrase actions as recommendations to review.

Write, in plain English and the audit's currency:
1. A short opening summary (period, total spend, spend to review and \
its share, the two or three things that matter most).
2. "What we'd do first" — the findings as prioritised actions, grouped \
into pause/negate candidates, investigate first, and headroom to fund.
3. If (and only if) there are search_term_bleed findings, a "Negative \
keywords" section: each suggested negative with its match type and a \
one-line rationale a client can approve.
Keep it tight enough to paste into an email."""


def _urllib_transport(request: urllib.request.Request, timeout: float) -> bytes:
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def generate_explanation(
    audit: Audit,
    config: LLMConfig,
    currency: str = "$",
    transport: Transport | None = None,
    timeout: float = 60.0,
) -> str:
    """Ask the user's own endpoint to draft a summary of ``audit``.

    Raises :class:`ExplainError` with a one-line, key-free message on
    any failure; callers keep the audit and drop the explanation.
    """
    parsed = urllib.parse.urlparse(config.base_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ExplainError(
            f"ADWASTE_LLM_BASE_URL {config.base_url!r} is not an http(s) URL")
    if parsed.scheme == "http" and not config.is_local:
        # A key and a client's report data do not travel in clear text.
        raise ExplainError(
            "refusing plain http to a non-local endpoint; "
            "use https (http is fine for localhost/Ollama)")

    url = config.base_url.rstrip("/")
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"
    body = json.dumps({
        "model": config.model,
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(
                audit_payload(audit, currency), ensure_ascii=False)},
        ],
    }).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if config.api_key:
        headers["Authorization"] = f"Bearer {config.api_key}"
    request = urllib.request.Request(url, data=body, headers=headers,
                                     method="POST")
    try:
        raw = (transport or _urllib_transport)(request, timeout)
    except urllib.error.HTTPError as exc:
        # Status only: an error body can echo request data back.
        raise ExplainError(
            f"the LLM endpoint returned HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ExplainError(
            f"could not reach the LLM endpoint ({exc.__class__.__name__})"
        ) from exc

    try:
        content = json.loads(raw)["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise ExplainError(
            "the LLM endpoint did not return an OpenAI-compatible "
            "chat completion") from exc
    if isinstance(content, list):  # content-parts style responses
        content = "".join(
            part.get("text", "") for part in content
            if isinstance(part, dict))
    text = content.strip() if isinstance(content, str) else ""
    if not text:
        raise ExplainError("the LLM endpoint returned an empty explanation")
    return text
