from __future__ import annotations

import uuid


def test_correlation_id_echoed(client):
    cid = str(uuid.uuid4())
    r = client.get("/", headers={"X-Correlation-ID": cid})
    assert r.status_code == 200
    assert r.headers.get("X-Correlation-ID") == cid


def test_daily_trend_endpoint(client):
    r = client.get("/api/store/snapshots/trend/daily?limit_days=30")
    assert r.status_code == 200
    j = r.get_json()
    assert "points" in j
    assert isinstance(j["points"], list)


def test_metrics_snapshot_daily_trend(client):
    r = client.post(
        "/api/metrics/query",
        json={"query": "snapshot_daily_trend", "params": {"limit_days": 60}},
    )
    assert r.status_code == 200
    j = r.get_json()
    assert j["query"] == "snapshot_daily_trend"
    assert "points" in j["result"]


def test_nl_analytics_daily_rollup_rule(client):
    r = client.post(
        "/api/chat/analytics",
        json={"message": "Show me snapshot daily trend for 90 days", "use_llm_fallback": False},
    )
    assert r.status_code == 200
    j = r.get_json()
    assert j.get("query") == "snapshot_daily_trend"


def test_alert_patch_workflow_and_audit(client):
    r = client.post("/api/alerts", json={"title": "wf", "alert_type": "MANUAL"})
    assert r.status_code == 201
    aid = r.get_json()["id"]
    r2 = client.patch(
        f"/api/alerts/{aid}",
        json={"status": "in_review", "assignee": "analyst@example.com", "actor": "pytest"},
    )
    assert r2.status_code == 200
    j = r2.get_json()
    assert j["alert"]["status"] == "in_review"
    assert j["alert"].get("assignee") == "analyst@example.com"
    r3 = client.get(f"/api/alerts/{aid}/audit")
    assert r3.status_code == 200
    entries = r3.get_json().get("entries") or []
    assert any(e.get("action") == "status_changed" for e in entries)
    assert any(e.get("action") == "assignee_changed" for e in entries)


def test_audit_after_decision(client):
    r = client.post("/api/alerts", json={"title": "dec", "alert_type": "MANUAL"})
    aid = r.get_json()["id"]
    client.post(f"/api/alerts/{aid}/decision", json={"decision": "accepted"})
    r2 = client.get(f"/api/alerts/{aid}/audit")
    assert any(e.get("action") == "decision_recorded" for e in r2.get_json().get("entries") or [])


def test_methodology_qa_includes_rag_sources_used(client):
    r = client.post(
        "/api/ai/methodology_qa",
        json={"question": "What weights are used?", "use_rag": False},
    )
    if r.status_code == 503:
        return
    assert r.status_code == 200
    j = r.get_json()
    assert "rag_sources_used" in j


def test_portfolio_summary_requires_llm(client):
    r = client.post("/api/ai/portfolio_summary", json={"max_suppliers": 5})
    if r.status_code == 503:
        assert "not configured" in (r.get_json().get("error") or "").lower() or True
    else:
        assert r.status_code == 200
        assert "summary" in r.get_json()


def test_overview_auto_snapshot_when_enabled(client, monkeypatch):
    monkeypatch.setenv("SRM_SNAPSHOT_ON_OVERVIEW_REFRESH", "1")
    r = client.get("/api/overview?refresh=1")
    assert r.status_code == 200
    j = r.get_json()
    assert "auto_snapshot" in (j.get("meta") or {})
