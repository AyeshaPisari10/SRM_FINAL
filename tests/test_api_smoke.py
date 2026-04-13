from __future__ import annotations


def test_api_root(client):
    r = client.get("/")
    assert r.status_code == 200
    data = r.get_json()
    assert data.get("service")


def test_rag_status(client):
    r = client.get("/api/ai/rag/status")
    assert r.status_code == 200
    j = r.get_json()
    assert "chunks" in j
    assert "embeddings_configured" in j


def test_ai_status_shape(client):
    r = client.get("/api/ai/status")
    assert r.status_code == 200
    j = r.get_json()
    assert "azure_openai_configured" in j
    assert "rag_chunks" in j


def test_methodology_get(client):
    r = client.get("/api/methodology")
    assert r.status_code == 200
    j = r.get_json()
    assert "performance" in j
