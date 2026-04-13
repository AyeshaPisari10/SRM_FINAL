from __future__ import annotations

from analytics import ai_input


def test_root_cause_pct_sums_when_scores_present(tmp_path):
    row = {
        "performance_risk_score": 60,
        "financial_risk_score": 40,
        "geopolitical_risk_score": 20,
        "dependency_risk_score": 80,
    }
    out = ai_input.compute_root_cause_contribution_pct(row, tmp_path)
    pct = out.get("contribution_pct") or {}
    s = sum(v for v in pct.values() if v is not None)
    assert 99.0 <= s <= 101.0


def test_metrics_supplier_risk_trend_requires_id(client):
    r = client.post("/api/metrics/query", json={"query": "supplier_risk_trend", "params": {}})
    assert r.status_code == 400


def test_metrics_supplier_risk_trend_shape(client):
    r = client.post(
        "/api/metrics/query",
        json={"query": "supplier_risk_trend", "params": {"supplier_id": "V001", "limit_points": 5}},
    )
    assert r.status_code == 200
    j = r.get_json()["result"]
    assert j.get("supplier_id") == "V001"
    assert "trend_direction" in j
