"""Cross-platform resource reporting for the offline RAG comparison runner."""

import importlib.util
from pathlib import Path


_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "rag_relevance_research.py"
_SPEC = importlib.util.spec_from_file_location("rag_relevance_research", _SCRIPT)
_MODULE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)


def test_peak_rss_uses_os_specific_units():
    expected = 400
    assert _MODULE._rss_mb(expected * 1024 * 1024, "darwin") == expected
    assert _MODULE._rss_mb(expected * 1024, "linux") == expected
