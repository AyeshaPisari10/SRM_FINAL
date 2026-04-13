from __future__ import annotations


def test_get_store_snapshots_empty_ok(client):
    r = client.get("/api/store/snapshots?limit=10")
    assert r.status_code == 200
    j = r.get_json()
    assert "snapshots" in j
    assert j.get("count") == len(j["snapshots"])


def test_get_snapshot_trend(client):
    r = client.get("/api/store/snapshots/trend?limit_points=5")
    assert r.status_code == 200
    j = r.get_json()
    assert "points" in j


def test_cohort_trend_post(client):
    r = client.post(
        "/api/store/snapshots/cohort-trend",
        json={"supplier_ids": ["V001", "V002"], "critical_top_n": 5, "high_next_n": 5, "limit_batches": 3},
    )
    assert r.status_code == 200
    j = r.get_json()
    assert "points" in j
    assert isinstance(j["points"], list)


def test_cohort_trend_bad_body(client):
    r = client.post("/api/store/snapshots/cohort-trend", json={})
    assert r.status_code == 400


def test_metrics_query_store_health(client):
    r = client.post("/api/metrics/query", json={"query": "store_health", "params": {}})
    assert r.status_code == 200
    j = r.get_json()
    assert j["query"] == "store_health"
    assert "sqlite_path" in j["result"]


def test_metrics_query_portfolio_summary(client):
    r = client.post("/api/metrics/query", json={"query": "portfolio_summary", "params": {}})
    assert r.status_code == 200
    j = r.get_json()
    assert j["result"].get("supplier_count") is not None


def test_metrics_query_unknown(client):
    r = client.post("/api/metrics/query", json={"query": "drop_table_users", "params": {}})
    assert r.status_code == 400


def test_alert_not_found(client):
    r = client.get("/api/alerts/999999999")
    assert r.status_code == 404


def test_alert_detail_and_decisions(client):
    r = client.post(
        "/api/alerts",
        json={"title": "pytest alert", "body": "x", "alert_type": "MANUAL", "severity": "low"},
    )
    assert r.status_code == 201
    aid = r.get_json()["id"]
    r2 = client.get(f"/api/alerts/{aid}")
    assert r2.status_code == 200
    assert r2.get_json()["alert"]["id"] == aid
    r3 = client.get(f"/api/alerts/{aid}/decisions")
    assert r3.status_code == 200
    assert r3.get_json()["count"] == 0
