"""Figuras do artigo (05/12/2026), a partir de analysis/out/ e dos resultados brutos.

1. hlote_itl.pdf   ITL P99 por nível, C0L x C1L (H-lote), média e IC 95%
2. ttft_cdf_mc.pdf CDF do TTFT no nível mid para C1b, C2 e C3 (mesma carga ShareGPT)
3. rede.pdf        sobrecarga de rede P50 (TTFT cliente - TTFT servidor) da réplica local e da remota
4. custo_sens.pdf  razão de custo por mil pedidos C2/C1b na capacidade, sob quatro hipóteses de preço

Uso: python analysis/paper_figs.py [results] [--out paper/figs]
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import t as student_t

try:
    from analysis import load_results
    from analysis.figures import COLORS, COL_W, INK, INK_2, _save, plt, matplotlib
except ImportError:
    import load_results  # type: ignore
    from figures import COLORS, COL_W, INK, INK_2, _save, plt, matplotlib  # type: ignore

LEVELS = ["low", "mid", "high"]
PRICE = {"g6.xlarge": 0.8048, "g6.2xlarge": 0.9776, "gcp_use4_od": 0.7045, "gcp_use4_spot": 0.3925}


def fig_hlote(summary: pd.DataFrame, out: Path) -> None:
    s = summary[(summary.metric == "itl_p99_ms") & summary.scenario.isin(["C0L", "C1L"])]
    fig, ax = plt.subplots(figsize=(COL_W, 2.1))
    x = np.arange(len(LEVELS)); w = 0.34
    for i, sc in enumerate(["C0L", "C1L"]):
        d = s[s.scenario == sc].set_index("level").loc[LEVELS]
        m = d["mean"].to_numpy()
        ax.bar(x + (i - 0.5) * (w + 0.04), m, w, color=COLORS[sc], linewidth=0,
               label={"C0L": "C0L (4096 tokens/passo)", "C1L": "C1L (512 tokens/passo)"}[sc])
        ax.errorbar(x + (i - 0.5) * (w + 0.04), m, yerr=[m - d.ci_low, d.ci_high - m], fmt="none", ecolor=INK, elinewidth=1, capsize=2)
    ax.set_xticks(x, LEVELS)
    ax.set_ylabel("ITL P99 (ms)")
    ax.set_xlabel("Nível de carga (prompts longos)")
    ax.grid(axis="x", visible=False)
    ax.legend(frameon=False, loc="upper left")
    _save(fig, out, "hlote_itl")


def fig_ttft(reqs: pd.DataFrame, out: Path) -> None:
    r = reqs[(reqs.level == "mid") & reqs.ok & reqs.scenario.isin(["C1b", "C2", "C3"])]
    fig, ax = plt.subplots(figsize=(COL_W, 2.2))
    lab = {"C1b": "C1b: 2 AWS us-east-2", "C2": "C2: + GCP us-east4", "C3": "C3: + GCP us-west4"}
    for sc in ["C1b", "C2", "C3"]:
        v = np.sort(r[r.scenario == sc]["ttft_ms"].dropna().to_numpy())
        ax.plot(v, np.arange(1, len(v) + 1) / len(v), color=COLORS[sc], label=lab[sc], linewidth=1.6)
    ax.set_xscale("log")
    ax.xaxis.set_major_locator(matplotlib.ticker.LogLocator(base=10, subs=(1, 2, 5)))
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:g}"))
    ax.xaxis.set_minor_formatter(matplotlib.ticker.NullFormatter())
    ax.set_xlabel("TTFT (ms, escala log), nível mid, 5 repetições")
    ax.set_ylabel("Fração dos pedidos")
    ax.legend(frameon=False, loc="lower right")
    _save(fig, out, "ttft_cdf_mc")


def fig_rede(lvr: pd.DataFrame, out: Path) -> None:
    d = lvr[(lvr.level == "mid") & (lvr.metric == "net_overhead_p50_ms")].set_index("scenario").loc[["C1b", "C2", "C3"]]
    fig, ax = plt.subplots(figsize=(COL_W, 1.9))
    x = np.arange(3); w = 0.34
    ax.bar(x - (w + 0.04) / 2, d.local_ms, w, color="#9a9890", linewidth=0, label="réplica AWS us-east-2 (local)")
    ax.bar(x + (w + 0.04) / 2, d.remote_ms, w, color=[COLORS[s] for s in d.index], linewidth=0,
           label="2ª réplica (cor do cenário)")
    for xi, v in zip(x, d.remote_ms):
        ax.text(xi + (w + 0.04) / 2, v + 1.5, f"{v:.0f}", ha="center", va="bottom", fontsize=7)
    for xi, v in zip(x, d.local_ms):
        ax.text(xi - (w + 0.04) / 2, v + 1.5, f"{v:.0f}", ha="center", va="bottom", fontsize=7)
    ax.set_xticks(x, ["C1b\n(AWS us-east-2)", "C2\n(GCP us-east4)", "C3\n(GCP us-west4)"])
    ax.set_ylabel("Fora do servidor, P50 (ms)")
    ax.grid(axis="x", visible=False)
    ax.legend(frameon=False, loc="upper left")
    _save(fig, out, "rede")


def cost_sensitivity(results: Path) -> pd.DataFrame:
    a = pd.read_csv(results / "C1b/capacity_bisect.csv"); b = pd.read_csv(results / "C2/capacity_bisect.csv")
    cap = a.merge(b, on="rep", suffixes=("_a", "_b"))
    pa = 2 * PRICE["g6.xlarge"]
    cases = [("Regra D7/D10\n(g6.2xlarge + GCP sob demanda)", PRICE["g6.2xlarge"] + PRICE["gcp_use4_od"]),
             ("g6.xlarge + GCP sob demanda", PRICE["g6.xlarge"] + PRICE["gcp_use4_od"]),
             ("g6.2xlarge + GCP spot", PRICE["g6.2xlarge"] + PRICE["gcp_use4_spot"]),
             ("g6.xlarge + GCP spot", PRICE["g6.xlarge"] + PRICE["gcp_use4_spot"])]
    rows = []
    for name, pb in cases:
        l = np.log((pb / cap.capacity_rps_b) / (pa / cap.capacity_rps_a)); n = len(l)
        se = l.std(ddof=1) / np.sqrt(n); q = student_t.ppf(0.975, n - 1)
        rows.append({"caso": name, "usd_h_C1b": pa, "usd_h_C2": pb, "razao": np.exp(l.mean()),
                     "ic_baixo": np.exp(l.mean() - q * se), "ic_alto": np.exp(l.mean() + q * se),
                     "usd_1k_C1b": (pa / (cap.capacity_rps_a * 3.6)).mean(), "usd_1k_C2": (pb / (cap.capacity_rps_b * 3.6)).mean()})
    return pd.DataFrame(rows)


def fig_custo(cs: pd.DataFrame, out: Path) -> None:
    fig, ax = plt.subplots(figsize=(COL_W, 1.9))
    y = np.arange(len(cs))[::-1]
    ax.errorbar(cs.razao, y, xerr=[cs.razao - cs.ic_baixo, cs.ic_alto - cs.razao], fmt="o", color=COLORS["C2"],
                ecolor=INK, elinewidth=1, capsize=2, markersize=5)
    ax.axvline(1, color=INK_2, linewidth=0.8, linestyle=":")
    for yi, r in zip(y, cs.razao):
        ax.text(r, yi + 0.18, f"{r:.2f}".replace(".", ","), ha="center", va="bottom", fontsize=7)
    ax.set_yticks(y, [c.replace("\n", " ") for c in cs.caso], fontsize=6.5)
    ax.set_xlabel("Custo por mil pedidos na capacidade, C2 / C1b")
    ax.set_ylim(-0.6, len(cs) - 0.2)
    ax.grid(axis="y", visible=False)
    _save(fig, out, "custo_sens")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("results", nargs="?", default="results")
    ap.add_argument("--out", default="paper/figs")
    a = ap.parse_args()
    res, out = Path(a.results), Path(a.out)
    summary = pd.read_csv("analysis/out/summary.csv")
    lvr = pd.read_csv("analysis/out/local_vs_remote.csv")
    _, reqs = load_results.load(a.results)
    reqs = reqs[~reqs.level.str.startswith("cap")]
    fig_hlote(summary, out); fig_ttft(reqs, out); fig_rede(lvr, out)
    cs = cost_sensitivity(res); cs.to_csv("analysis/out/custo_sensibilidade.csv", index=False); fig_custo(cs, out)
    print(cs.drop(columns="caso").round(4).assign(caso=[c.replace("\n", " ") for c in cs.caso]).to_string(index=False))


if __name__ == "__main__":
    main()
