"""Langfuse local mode must keep everything on the laptop (no server, no model calls, no network)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

pytest.importorskip("langfuse")
from common.langfuse_setup import server_settings, start_langfuse  # noqa: E402


@pytest.fixture
def no_langfuse_keys(monkeypatch):
    for name in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_BASE_URL", "LANGFUSE_HOST"):
        monkeypatch.delenv(name, raising=False)


def test_placeholder_keys_count_as_missing(monkeypatch):
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "<your-public-key>")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "<your-secret-key>")
    monkeypatch.setenv("LANGFUSE_BASE_URL", "http://localhost:3000/")
    pk, sk, base = server_settings()
    assert (pk, sk, base) == ("", "", "http://localhost:3000")


def test_local_mode_records_in_memory_and_sends_nothing(no_langfuse_keys):
    client, spans, mode = start_langfuse()
    assert mode.mode == "local" and not mode.online
    with client.start_as_current_observation(name="unit-test", as_type="span", input={"q": "x"}):
        pass
    client.create_score(trace_id="0" * 32, name="key_facts", value=1.0)   # would be uploaded in server mode
    client.flush()
    assert any(s.name == "unit-test" for s in spans.get_finished_spans())
    assert mode.blocked, "the score upload should have been attempted and refused"
    assert all("127.0.0.1:9" in r for r in mode.blocked)
