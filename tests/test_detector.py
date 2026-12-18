"""Tests for Stage A statistical + SLA anomaly detector."""

from __future__ import annotations

from pulserca.agent.detector import detect_incident
from pulserca.config import get_scenario_paths


def test_detector_finds_all_six_incidents() -> None:
    for sid in range(1, 7):
        paths = get_scenario_paths(sid)
        inc = detect_incident(paths.db_path, scenario_id=sid)
        assert inc is not None, f"Detector missed scenario {sid}"
        assert len(inc.signals) >= 1
        assert inc.primary_component
        assert inc.start_ts

    # Scenario-specific sanity checks on detected signals
    s1 = detect_incident(get_scenario_paths(1).db_path, scenario_id=1)
    assert s1 is not None
    assert any(s.component == "stg_orders" and s.metric == "null_rate_customer_id" for s in s1.signals)

    s2 = detect_incident(get_scenario_paths(2).db_path, scenario_id=2)
    assert s2 is not None
    assert any(s.component == "fct_orders" and s.metric == "duplicate_rate" for s in s2.signals)

    s3 = detect_incident(get_scenario_paths(3).db_path, scenario_id=3)
    assert s3 is not None
    assert any("orders_raw" in s.component and "lag" in s.metric for s in s3.signals)

    s5 = detect_incident(get_scenario_paths(5).db_path, scenario_id=5)
    assert s5 is not None
    assert any(s.component == "warehouse" for s in s5.signals)
