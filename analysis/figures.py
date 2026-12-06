"""Gera os 4 gráficos do artigo em paper/figs/ (PDF para o LaTeX e PNG para os slides).

1. capacity.pdf   capacidade sob SLO por cenário (barras com IC 95%)
2. ttft_cdf.pdf   CDF do TTFT por cenário num nível de carga
3. cost_vs_p99.pdf custo por mil pedidos x TTFT P99, um ponto por cenário
4. gpu_timeline.pdf uso de GPU e memória ao longo de uma execução (dois painéis, sem eixo duplo)

Cada cenário tem uma cor fixa (não muda se um cenário faltar); as barras e pontos
levam rótulo direto, então a identidade não depende só da cor.

Uso: python analysis/figures.py [results] [--level mid] [--out paper/figs]
"""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib
import matplotlib.ticker

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

try:
    from analysis import cost, load_results, stats
except ImportError:
    import cost  # type: ignore
    import load_results  # type: ignore
    import stats  # type: ignore

# paleta categórica validada (ordem fixa, cor segue o cenário)
COLORS = {"C0": "#2a78d6", "C1": "#eb6834", "C0L": "#5b8fd9", "C1L": "#f09a6b", "C1b": "#7a5c2e", "C2": "#1baf7a", "C3": "#eda100",
          "C4": "#e87ba4", "C5a": "#008300", "C5b": "#6250d6", "pilot": "#e34948"}
INK, INK_2, GRID = "#1f1f1e", "#5c5b55", "#e4e3de"

plt.rcParams.update({
    "font.size": 8, "axes.titlesize": 8, "axes.labelsize": 8, "xtick.labelsize": 7, "ytick.labelsize": 7,
    "legend.fontsize": 7, "axes.edgecolor": INK_2, "axes.labelcolor": INK, "xtick.color": INK_2,
    "ytick.color": INK_2, "text.color": INK, "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6, "axes.axisbelow": True,
    "lines.linewidth": 2, "savefig.bbox": "tight", "savefig.dpi": 200, "pdf.fonttype": 42,
})
# vírgula decimal nos eixos, como no texto em português
try:
    import locale
    locale.setlocale(locale.LC_NUMERIC, "pt_BR.UTF-8")
    plt.rcParams["axes.formatter.use_locale"] = True
except locale.Error:
    pass
COL_W = 3.5  # largura de uma coluna IEEE em polegadas


def _save(fig, out: Path, name: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for ext in ("pdf", "png"):
        fig.savefig(out / f"{name}.{ext}")
    plt.close(fig)


def _order(scenarios) -> list[str]:
    return [s for s in COLORS if s in set(scenarios)]


def fig_capacity(runs: pd.DataFrame, out: Path, bisect: pd.DataFrame | None = None) -> None:
    cap = stats.capacity(runs, bisect=bisect).set_index("scenario")
    order = _order(cap.index)
    fig, ax = plt.subplots(figsize=(COL_W, 2.2))
    x = np.arange(len(order))
    means = cap.loc[order, "mean"].to_numpy()
    lo = means - cap.loc[order, "ci_low"].to_numpy()
    hi = cap.loc[order, "ci_high"].to_numpy() - means
    ax.bar(x, means, width=0.62, color=[COLORS[s] for s in order], edgecolor="white", linewidth=2)
    ax.errorbar(x, means, yerr=[lo, hi], fmt="none", ecolor=INK, elinewidth=1, capsize=3)
    for xi, m, h in zip(x, means, hi):
        ax.text(xi, m + h + 0.02 * max(means.max(), 1e-9), f"{m:.2g}", ha="center", va="bottom", fontsize=7)
    ax.set_xticks(x, order)
    ax.set_ylabel("Capacidade sob SLO (req/s)")
    ax.grid(axis="x", visible=False)
    _save(fig, out, "capacity")


def fig_ttft_cdf(requests: pd.DataFrame, level: str, out: Path) -> None:
    r = requests[(requests["level"] == level) & requests["ok"]]
    fig, ax = plt.subplots(figsize=(COL_W, 2.3))
    for s in _order(r["scenario"].unique()):
        v = np.sort(r[r["scenario"] == s]["ttft_ms"].dropna().to_numpy())
        if len(v) == 0:
            continue
        y = np.arange(1, len(v) + 1) / len(v)
        ax.plot(v, y, color=COLORS[s], label=s, linewidth=1.6)
    ax.set_xscale("log")
    ax.xaxis.set_major_locator(matplotlib.ticker.LogLocator(base=10, subs=(1, 2, 5)))
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:g}"))
    ax.xaxis.set_minor_formatter(matplotlib.ticker.NullFormatter())
    ax.set_xlabel(f"TTFT (ms, escala log) — nível {level}")
    ax.set_ylabel("Fração dos pedidos")
    ax.axhline(0.99, color=INK_2, linewidth=0.6, linestyle=":")
    ax.text(ax.get_xlim()[0], 0.985, " P99", va="top", fontsize=6, color=INK_2)
    ax.legend(frameon=False, ncol=4, loc="lower center", bbox_to_anchor=(0.5, 1.0), handlelength=1.5)
    _save(fig, out, "ttft_cdf")


def fig_cost_vs_p99(runs: pd.DataFrame, level: str, out: Path) -> None:
    r = runs[runs["level"] == level].groupby("scenario")[["usd_per_1k_req", "ttft_p99_ms"]].mean()
    fig, ax = plt.subplots(figsize=(COL_W, 2.3))
    for s in _order(r.index):
        c, p = r.loc[s, "usd_per_1k_req"], r.loc[s, "ttft_p99_ms"]
        ax.scatter(p, c, s=40, color=COLORS[s], edgecolor="white", linewidth=1.5, zorder=3)
        ax.annotate(s, (p, c), xytext=(5, 3), textcoords="offset points", fontsize=7)
    ax.set_xlabel(f"TTFT P99 (ms) — nível {level}")
    ax.set_ylabel("Custo por mil pedidos (US$)")
    ax.set_ylim(bottom=0)
    ax.set_xlim(left=0)
    _save(fig, out, "cost_vs_p99")


def fig_gpu_timeline(results_dir: Path, runs: pd.DataFrame, out: Path, scenario: str | None, level: str) -> None:
    cands = runs[(runs["level"] == level) & runs["t_start"].notna()]
    if scenario:
        cands = cands[cands["scenario"] == scenario]
    for _, run in cands.sort_values(["scenario", "rep"]).iterrows():
        csvs = sorted((results_dir / run["scenario"]).glob("gpu_*.csv"))
        frames = []
        for csv in csvs:
            df = pd.read_csv(csv)
            w = df[(df["epoch"] >= run["t_start"]) & (df["epoch"] <= run["t_end"])].copy()
            if not w.empty:
                w["t"] = w["epoch"] - run["t_start"]
                w["name"] = csv.stem.removeprefix("gpu_")
                frames.append(w)
        if not frames:
            continue
        fig, (a1, a2) = plt.subplots(2, 1, figsize=(COL_W, 2.8), sharex=True)
        styles = ["-", "--", ":"]
        for i, w in enumerate(frames):
            src = w["source"].iloc[0].upper()
            a1.plot(w["t"], w["util_pct"], color=COLORS[run["scenario"]], linestyle=styles[i % 3],
                    linewidth=1.4, label=w["name"].iloc[0])
            a2.plot(w["t"], w["mem_used_mib"] / 1024, color=COLORS[run["scenario"]], linestyle=styles[i % 3],
                    linewidth=1.4)
        a1.set_ylabel(f"Uso de {src} (%)")
        a1.set_ylim(0, 105)
        a2.set_ylabel("Memória (GiB)")
        a2.set_xlabel(f"Tempo desde o início (s) — {run['scenario']}, {level}, {run['rep']}")
        if len(frames) > 1:
            a1.legend(frameon=False, loc="lower right")
        _save(fig, out, "gpu_timeline")
        return
    print("gpu_timeline: nenhum CSV de monitor encontrado para o nível", level)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("results", nargs="?", default="results")
    ap.add_argument("--level", default="mid", help="nível usado na CDF, no custo x P99 e na linha do tempo")
    ap.add_argument("--gpu-scenario", default=None)
    ap.add_argument("--out", default="paper/figs")
    a = ap.parse_args()

    runs, reqs = load_results.load(a.results)
    if runs.empty:
        raise SystemExit(f"nenhuma execução em {a.results}")
    runs = cost.add_cost(runs)
    out = Path(a.out)
    fig_capacity(runs, out, stats.load_bisect(a.results))
    runs = runs[~runs["level"].str.startswith("cap")]          # sondas da bisseção só entram na capacidade
    reqs = reqs[~reqs["level"].str.startswith("cap")]
    fig_ttft_cdf(reqs, a.level, out)
    fig_cost_vs_p99(runs, a.level, out)
    fig_gpu_timeline(Path(a.results), runs, out, a.gpu_scenario, a.level)
    print(f"gráficos em {out}/")


if __name__ == "__main__":
    main()
