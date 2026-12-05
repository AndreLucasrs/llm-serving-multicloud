import json

from analysis import load_results


def test_vllm_style_bench_without_e2els(tmp_path):
    run = tmp_path / "C1" / "mid" / "rep1"
    run.mkdir(parents=True)
    bench = {"duration": 10.0, "ttfts": [0.1, 0.2, 0.0], "itls": [[0.01, 0.01], [0.02], []],
             "output_lens": [3, 2, 0], "input_lens": [10, 20, 30], "errors": ["", "", "timeout"]}
    (run / "bench.json").write_text(json.dumps(bench))
    (run / "meta.json").write_text(json.dumps({"rate": 2.0, "slo_ttft_ms": 150, "slo_tpot_ms": 15}))
    runs, reqs = load_results.load(tmp_path)
    r = runs.iloc[0]
    assert r["completed"] == 2 and abs(r["failure_rate"] - 1 / 3) < 1e-9
    ok = reqs[reqs["ok"]].set_index("idx")
    assert abs(ok.loc[0, "e2el_ms"] - 120) < 1e-6   # ttft + soma dos ITLs
    assert abs(ok.loc[0, "tpot_ms"] - 10) < 1e-6
    # pedido 1: TTFT 200 ms > SLO 150 -> não cumpre; pedido 2 falhou -> não cumpre
    assert abs(r["slo_attainment"] - 1 / 3) < 1e-9


def test_warmup_is_skipped(tmp_path):
    run = tmp_path / "C1" / "_warmup" / "warmup"
    run.mkdir(parents=True)
    (run / "bench.json").write_text(json.dumps({"duration": 1, "ttfts": [0.1], "itls": [[]], "output_lens": [1]}))
    runs, _ = load_results.load(tmp_path)
    assert runs.empty
