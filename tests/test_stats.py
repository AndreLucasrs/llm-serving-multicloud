import numpy as np
import pandas as pd

from analysis import stats


def test_bootstrap_ci_contains_mean_and_is_ordered():
    lo, hi = stats.bootstrap_ci([10, 11, 12, 13, 14])
    assert lo <= 12 <= hi
    assert lo < hi


def test_bootstrap_ci_degenerate_cases():
    assert stats.bootstrap_ci([5.0]) == (5.0, 5.0)
    assert all(np.isnan(stats.bootstrap_ci([])))


def _runs():
    rows = []
    for rep in ("rep1", "rep2"):
        for level, rate, att in (("low", 1.0, 1.0), ("mid", 2.0, 0.95), ("high", 3.0, 0.5)):
            rows.append({"scenario": "C1", "rep": rep, "level": level, "rate": rate, "slo_attainment": att,
                         "usd_per_hour_serving": 0.8})
    return pd.DataFrame(rows)


def test_capacity_is_highest_rate_meeting_slo():
    cap = stats.capacity(_runs(), mode="attainment").set_index("scenario")
    assert cap.loc["C1", "mean"] == 2.0
    # 0.8 US$/h / (2 req/s * 3600) * 1000
    assert abs(cap.loc["C1", "usd_per_1k_at_capacity"] - 0.8 / 7200 * 1000) < 1e-9


def test_compare_detects_clear_difference():
    a = [{"scenario": "C0", "level": "mid", "rep": f"r{i}", "itl_p99_ms": 100 + i} for i in range(5)]
    b = [{"scenario": "C1", "level": "mid", "rep": f"r{i}", "itl_p99_ms": 50 + i} for i in range(5)]
    comp = stats.compare(pd.DataFrame(a + b))
    row = comp[comp["metric"] == "itl_p99_ms"].iloc[0]
    assert row["p_value"] < 0.01
    assert row["effect_pct"] < -45


def test_capacity_sarathi_mode_uses_itl_p99_and_ttft():
    rows = [{"scenario": "C1", "rep": "rep1", "level": l, "rate": r, "itl_p99_ms": i, "ttft_p50_ms": t,
             "usd_per_hour_serving": 0.8}
            for l, r, i, t in (("low", 1, 40, 100), ("mid", 2, 90, 300), ("high", 3, 150, 400))]
    cap = stats.capacity(pd.DataFrame(rows), mode="sarathi", slo_tbt_ms=100).set_index("scenario")
    assert cap.loc["C1", "mean"] == 2


def test_holm_adjusts_in_order():
    adj = stats.holm([0.01, 0.04, 0.03])
    assert abs(adj[0] - 0.03) < 1e-12 and abs(adj[2] - 0.06) < 1e-12 and abs(adj[1] - 0.06) < 1e-12


def test_paired_ratio_and_noninferiority():
    rows = []
    for k, base in enumerate([100, 110, 95, 105, 102], start=1):
        rows.append({"scenario": "C1", "level": "mid", "rep": f"rep{k}", "ttft_p50_ms": base})
        rows.append({"scenario": "C2", "level": "mid", "rep": f"rep{k}", "ttft_p50_ms": base * 1.05})
    df = pd.DataFrame(rows)
    r = stats.paired_ratio(df, "C1", "C2", "ttft_p50_ms", "mid")
    assert abs(r["razao"] - 1.05) < 1e-9
    prim = stats.primary_tests(df, x_pct=20, primary=[("H-lat", "C1", "C2", "ttft_p50_ms", "mid", "nao_inferioridade")])
    assert bool(prim.iloc[0]["sustenta"]) is True
    prim = stats.primary_tests(df, x_pct=3, primary=[("H-lat", "C1", "C2", "ttft_p50_ms", "mid", "nao_inferioridade")])
    assert bool(prim.iloc[0]["sustenta"]) is False
