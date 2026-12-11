"""adwaste — evidence-cited waste audits for Google Ads / Meta Ads CSV exports.

Local, standard-library only, no API keys, no account access. The output
is spend to review, never promised savings, and nothing is auto-applied.
The one optional extra, ``--explain``, lives in :mod:`adwaste.explain`
and runs on the user's own key or local Ollama; it is not imported here.
"""

from .ingest import IngestError, load_csv, load_many
from .models import Config, Finding, Row, Thresholds, load_config
from .rules import Audit, run_audit

__version__ = "0.2.0"
__all__ = [
    "Audit", "Config", "Finding", "IngestError", "Row", "Thresholds",
    "load_config", "load_csv", "load_many", "run_audit", "__version__",
]
