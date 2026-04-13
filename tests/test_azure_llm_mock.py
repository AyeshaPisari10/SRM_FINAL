from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest


@pytest.mark.skipif(
    not __import__("os").environ.get("AZURE_OPENAI_RUN_INTEGRATION"),
    reason="Set AZURE_OPENAI_RUN_INTEGRATION=1 to run live Azure tests",
)
def test_embed_integration():
    """Optional live call — requires real Azure credentials in environment."""
    from analytics import azure_llm

    if not azure_llm.embeddings_configured():
        pytest.skip("embeddings not configured")
    vecs = azure_llm.embed_texts(["hello", "world"], batch_size=2)
    assert len(vecs) == 2
    assert len(vecs[0]) > 10


def test_embed_texts_mocked(monkeypatch):
    from analytics import azure_llm

    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://test.openai.azure.com")
    monkeypatch.setenv("AZURE_OPENAI_EMBEDDING_DEPLOYMENT", "emb-deploy")

    row = MagicMock()
    row.index = 0
    row.embedding = [0.0, 1.0, 0.0]
    resp = MagicMock()
    resp.data = [row]

    fake_client = MagicMock()
    fake_client.embeddings.create.return_value = resp

    def fake_client_fn():
        return fake_client, None

    monkeypatch.setattr(azure_llm, "_client", fake_client_fn)
    out = azure_llm.embed_texts(["one"])
    assert out == [[0.0, 1.0, 0.0]]
    fake_client.embeddings.create.assert_called_once()
