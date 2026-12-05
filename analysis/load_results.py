"""Junta os JSONs do benchmark, os CSVs do monitor e os logs do proxy em DataFrames.

Estrutura esperada:
    results/<cenario>/<nivel>/<rep>/bench.json   (vllm bench serve --save-detailed ou poisson_client)
    results/<cenario>/<nivel>/<rep>/meta.json    (run_scenario.sh)
    results/<cenario>/<nivel>/<rep>/proxy.jsonl  (opcional; C1b, C2, C3)
    results/<cenario>/gpu_<replica>.csv          (opcional; gpu_monitor.sh)

bench.json e proxy.jsonl podem estar comprimidos (.gz): é assim que ficam no repositório.

Todas as métricas são recalculadas a partir dos dados por pedido, para que os dois
clientes (vllm e poisson) passem pela mesma conta. Com o servidor em
--enable-per-request-metrics, o TTFT do cliente se decompõe em fila no servidor +
TTFT no servidor + sobrecarga de rede (net_overhead = o resto).
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import numpy as np
import pandas as pd

SKIP_LEVELS = {"_warmup"}


def resolve(path: Path) -> Path:
    """Devolve path ou, se ele não existir, a versão comprimida path.gz."""
    gz = path.with_name(path.name + ".gz")
    return gz if not path.exists() and gz.exists() else path


def read_text(path: Path) -> str:
    """Lê um arquivo de texto, comprimido (.gz) ou não."""
    path = resolve(path)
    if path.suffix == ".gz":
        with gzip.open(path, "rt") as f:
            return f.read()
    return path.read_text()


def _pct(values, q):
    return float(np.percentile(values, q)) if len(values) else np.nan


def _requests_from_bench(bench: dict) -> tuple[pd.DataFrame, list[float]]:
    n = len(bench["ttfts"])
    errors = bench.get("errors") or [""] * n
    itls = bench.get("itls") or [[] for _ in range(n)]
    out_lens = bench.get("output_lens") or [0] * n
    in_lens = bench.get("input_lens") or [0] * n
    e2els = bench.get("e2els")
    # --enable-per-request-metrics (vLLM >= 0.33): fila e TTFT medidos no servidor
    s_queue = bench.get("server_queue_times") or [None] * n
    s_ttft = bench.get("server_ttfts") or [None] * n
    rows, all_itl = [], []
    for i in range(n):
        ok = not errors[i] and bench["ttfts"][i] > 0
        ttft = bench["ttfts"][i] * 1000
        itl = [x * 1000 for x in (itls[i] or [])]
        # o vllm bench não salva a latência por pedido: e2el = ttft + soma dos ITLs
        e2el = e2els[i] * 1000 if e2els else ttft + sum(itl)
        out_len = out_lens[i]
        tpot = (e2el - ttft) / (out_len - 1) if ok and out_len > 1 else np.nan
        if ok:
            all_itl.extend(itl)
        sq = s_queue[i] * 1000 if ok and s_queue[i] is not None else np.nan
        st = s_ttft[i] * 1000 if ok and s_ttft[i] is not None else np.nan
        # o que o cliente espera além do servidor: rede (RTT + handshake), HTTP e proxy
        net = ttft - st - sq if ok and np.isfinite(st) and np.isfinite(sq) else np.nan
        rows.append({"idx": i, "ok": ok, "ttft_ms": ttft if ok else np.nan, "tpot_ms": tpot,
                     "server_queue_ms": sq, "server_ttft_ms": st, "net_overhead_ms": net,
                     "e2el_ms": e2el if ok else np.nan, "itl_max_ms": max(itl) if ok and itl else np.nan,
                     "input_len": in_lens[i], "output_len": out_len})
    return pd.DataFrame(rows), all_itl


def _monitor_stats(scen_dir: Path, t0: float, t1: float) -> dict:
    out = {}
    for csv in sorted(scen_dir.glob("gpu_*.csv")):
        try:
            df = pd.read_csv(csv)
        except (pd.errors.EmptyDataError, pd.errors.ParserError):
            continue
        w = df[(df["epoch"] >= t0) & (df["epoch"] <= t1)]
        if w.empty:
            continue
        name = csv.stem.removeprefix("gpu_")
        out[f"util_mean_{name}"] = w["util_pct"].mean()
        out[f"mem_max_mib_{name}"] = w["mem_used_mib"].max()
    utils = [v for k, v in out.items() if k.startswith("util_mean_")]
    out["util_mean"] = float(np.mean(utils)) if utils else np.nan
    mems = [v for k, v in out.items() if k.startswith("mem_max_mib_")]
    out["mem_max_mib"] = float(np.max(mems)) if mems else np.nan
    return out


def load_proxy(run_dir: Path) -> pd.DataFrame:
    path = resolve(run_dir / "proxy.jsonl")
    if not path.exists() or path.stat().st_size == 0:
        return pd.DataFrame()
    return pd.read_json(path, lines=True)  # pandas descomprime .gz pela extensão


def load(results_dir: str | Path = "results", include_pilot: bool = False,
         slo_ttft_ms: float | None = None, slo_tpot_ms: float | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Retorna (runs, requests). runs: 1 linha por execução; requests: 1 linha por pedido."""
    results_dir = Path(results_dir)
    run_rows, req_frames = [], []
    bench_paths = {p.parent: p for p in results_dir.glob("*/*/*/bench.json.gz")}
    bench_paths.update({p.parent: p for p in results_dir.glob("*/*/*/bench.json")})
    for run_dir, bench_path in sorted(bench_paths.items()):
        level_dir = run_dir.parent
        scen_dir = level_dir.parent
        if level_dir.name in SKIP_LEVELS or (scen_dir.name.startswith("pilot") and not include_pilot):
            continue
        meta_path = run_dir / "meta.json"
        meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
        bench = json.loads(read_text(bench_path))
        reqs, all_itl = _requests_from_bench(bench)

        s_ttft = slo_ttft_ms or meta.get("slo_ttft_ms")
        s_tpot = slo_tpot_ms or meta.get("slo_tpot_ms")
        if s_ttft and s_tpot:
            # pedidos com 1 token não têm TPOT: contam só pelo TTFT
            meets = reqs["ok"] & (reqs["ttft_ms"] <= s_ttft) & (reqs["tpot_ms"].fillna(0) <= s_tpot)
        else:
            meets = pd.Series(np.nan, index=reqs.index)
        reqs["meets_slo"] = meets

        key = {"scenario": scen_dir.name, "level": level_dir.name, "rep": run_dir.name,
               "rate": float(meta.get("rate", bench.get("request_rate", np.nan)))}
        reqs = reqs.assign(**key)
        req_frames.append(reqs)

        ok = reqs[reqs["ok"]]
        duration = float(bench["duration"])
        row = {**key, "client": meta.get("client", bench.get("client", "vllm")),
               "num_prompts": len(reqs), "completed": int(reqs["ok"].sum()),
               "failure_rate": 1 - reqs["ok"].mean(), "duration_s": duration,
               "req_per_s": len(ok) / duration,
               "out_tok_per_s": ok["output_len"].sum() / duration,
               "tok_per_s": (ok["output_len"].sum() + ok["input_len"].sum()) / duration,
               "slo_attainment": float(meets.mean()) if s_ttft else np.nan,
               "goodput_req_per_s": float(meets.sum()) / duration if s_ttft else np.nan,
               "t_start": meta.get("t_start"), "t_end": meta.get("t_end"),
               "slo_ttft_ms": s_ttft if s_ttft else np.nan, "slo_tpot_ms": s_tpot if s_tpot else np.nan}
        for m in ("ttft_ms", "tpot_ms", "e2el_ms"):
            row[f"{m[:-3]}_p50_ms"] = _pct(ok[m].dropna(), 50)
            row[f"{m[:-3]}_p99_ms"] = _pct(ok[m].dropna(), 99)
            row[f"{m[:-3]}_mean_ms"] = ok[m].mean()
        for m in ("server_queue_ms", "server_ttft_ms", "net_overhead_ms"):
            row[f"{m[:-3]}_p50_ms"] = _pct(ok[m].dropna(), 50)
        row["itl_p50_ms"] = _pct(all_itl, 50)
        row["itl_p99_ms"] = _pct(all_itl, 99)

        if meta.get("t_start") and meta.get("t_end"):
            row.update(_monitor_stats(scen_dir, meta["t_start"], meta["t_end"]))

        proxy = load_proxy(run_dir)
        # liga cada pedido do cliente à réplica que o atendeu: ordem de envio do cliente
        # (start_times) = ordem de chegada no proxy (t_start). Só quando as contagens batem.
        starts = bench.get("start_times")
        if not proxy.empty and starts and len(starts) == len(proxy) == len(reqs):
            order = np.argsort(starts)
            replica = np.empty(len(reqs), dtype=object)
            replica[order] = proxy.sort_values("t_start")["replica"].to_numpy()
            reqs["replica"] = replica
            req_frames[-1] = reqs
            okr = reqs[reqs["ok"]]
            for name, g in okr.groupby("replica"):
                row[f"ttft_p50_ms_{name}"] = _pct(g["ttft_ms"].dropna(), 50)
                row[f"ttft_mean_ms_{name}"] = g["ttft_ms"].mean()
                row[f"net_overhead_p50_ms_{name}"] = _pct(g["net_overhead_ms"].dropna(), 50)
        if not proxy.empty:
            for name, g in proxy.groupby("replica"):
                row[f"proxy_ttft_p50_ms_{name}"] = g["ttft_ms"].median()
                row[f"proxy_ttft_p99_ms_{name}"] = _pct(g["ttft_ms"].dropna(), 99)
                row[f"proxy_share_{name}"] = len(g) / len(proxy)
        run_rows.append(row)

    runs = pd.DataFrame(run_rows)
    requests = pd.concat(req_frames, ignore_index=True) if req_frames else pd.DataFrame()
    return runs, requests


if __name__ == "__main__":
    import sys

    runs, reqs = load(sys.argv[1] if len(sys.argv) > 1 else "results")
    cols = ["scenario", "level", "rep", "rate", "req_per_s", "ttft_p50_ms", "ttft_p99_ms", "itl_p99_ms",
            "slo_attainment", "failure_rate"]
    print(runs[[c for c in cols if c in runs]].to_string(index=False))
    print(f"\n{len(runs)} execuções, {len(reqs)} pedidos")
