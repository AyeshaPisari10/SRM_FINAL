from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.skipif(
    not (ROOT / "Processed_data" / "supplier_material.csv").exists(),
    reason="Processed_data not present",
)
def test_alternate_suppliers_engine():
    from analytics.risk_api import RiskEngine

    eng = RiskEngine(ROOT)
    out = eng.get_alternate_suppliers("V001", limit=15)
    assert out["focal_supplier_id"] == "V001"
    assert "materials_considered" in out
    assert isinstance(out["alternates"], list)
    if out["alternates"]:
        a0 = out["alternates"][0]
        assert "supplier_id" in a0
        assert "shared_material_count" in a0


@pytest.mark.skipif(
    not (ROOT / "Processed_data" / "supplier_material.csv").exists(),
    reason="Processed_data not present",
)
def test_alternates_api(client):
    r = client.get("/api/supplier/V001/alternates?limit=5")
    assert r.status_code == 200
    j = r.get_json()
    assert j["focal_supplier_id"] == "V001"
    assert "ranking" in j
    if j.get("alternates"):
        assert j["ranking"].get("enabled") is True
    else:
        assert j["ranking"].get("enabled") is False
