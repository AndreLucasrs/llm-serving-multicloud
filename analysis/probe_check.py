"""Decide se uma execução (pasta com bench.json e meta.json) cumpre o SLO de capacidade.

Usado pela bisseção da capacidade (bench/run_scenario.sh, MODE=bisect) entre uma sonda e a
próxima. Critério do Sarathi-Serve (stats.run_meets_sarathi), mais falhas <= 1%:
  ITL P99 <= SLO_TPOT_MS  e  atraso mediano de fila <= 2000 ms  e  falhas <= 1%.
O atraso é medido no ÚLTIMO QUARTO dos pedidos (ordem de chegada): numa sonda curta e
sobrecarregada a fila não tem tempo de crescer, e a mediana de todos os pedidos esconde a
sobrecarga (visto no ensaio com o servidor falso: 586 req/s oferecidos, 40 atendidos, e a
mediana geral ainda abaixo de 2 s). Fila no servidor quando houver; senão, TTFT do cliente.

Saída: uma linha JSON com as métricas; código 0 se cumpre, 1 se não cumpre, 2 se não deu para ler.
Uso: python analysis/probe_check.py <pasta_da_execucao> [--slo-tbt-ms 100]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

try:
    from analysis.load_results import _requests_from_bench, read_text
except ImportError:  # rodando como script dentro de analysis/
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from load_results import _requests_from_bench, read_text  # type: ignore

MAX_DELAY_MS = 2000.0
MAX_FAILURE = 0.01


def check(run_dir: Path, slo_tbt_ms: float | None = None) -> dict:
    bench = json.loads(read_text(run_dir / "bench.json"))
    meta_path = run_dir / "meta.json"
    meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
    slo = slo_tbt_ms if slo_tbt_ms is not None else meta.get("slo_tpot_ms")
    if slo is None:
        raise ValueError("sem SLO_TPOT_MS (meta.json ou --slo-tbt-ms)")
    reqs, all_itl = _requests_from_bench(bench)
    starts = bench.get("start_times")
    if starts and len(starts) == len(reqs):
        reqs = reqs.assign(_t=starts).sort_values("_t")
    tail = reqs.iloc[int(len(reqs) * 0.75):]           # último quarto em ordem de chegada
    ok, tail_ok = reqs[reqs["ok"]], tail[tail["ok"]]
    itl_p99 = float(np.percentile(all_itl, 99)) if all_itl else np.nan
    queue = tail_ok["server_queue_ms"].dropna()
    delay = float(queue.median()) if len(queue) else float(tail_ok["ttft_ms"].median()) if len(tail_ok) else np.inf
    delay_all = float(ok["server_queue_ms"].dropna().median()) if ok["server_queue_ms"].notna().any() else float(ok["ttft_ms"].median())
    rate = meta.get("rate")
    served = len(ok) / float(bench["duration"]) if bench.get("duration") else np.nan
    failure = float(1 - reqs["ok"].mean()) if len(reqs) else 1.0
    meets = bool(np.isfinite(itl_p99) and itl_p99 <= slo and delay <= MAX_DELAY_MS and failure <= MAX_FAILURE)
    return {"rate": rate, "served_req_s": round(served, 3), "itl_p99_ms": round(itl_p99, 2),
            "delay_p50_tail_ms": round(delay, 2), "delay_p50_all_ms": round(delay_all, 2),
            "delay_source": "server_queue" if len(queue) else "client_ttft",
            "failure_rate": round(failure, 4), "slo_tbt_ms": slo, "meets": meets}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir", type=Path)
    ap.add_argument("--slo-tbt-ms", type=float)
    a = ap.parse_args()
    try:
        r = check(a.run_dir, a.slo_tbt_ms)
    except Exception as e:  # noqa: BLE001 — a bisseção trata como sonda inválida
        print(json.dumps({"error": str(e)}))
        return 2
    print(json.dumps(r))
    return 0 if r["meets"] else 1


if __name__ == "__main__":
    sys.exit(main())
