"""Dois gráficos de visão rápida (05/12/2026), a partir de analysis/out/ e dos resultados brutos.

1. capacidade_cenarios.pdf  capacidade sob SLO por cenário, separando as duas cargas e marcando
                            os valores censurados (C1L e C3 passaram em todas as taxas testadas)
2. gpu_uso.pdf              uso da GPU (nvidia-smi) nas duas réplicas do C1b ao longo da repetição 1,
                            com os quatro níveis de carga em faixas: o medidor marca ~100% já no low

Uso: python analysis/extra_figs.py [results] [--out paper/figs]
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

try:
    from analysis.figures import COLORS, COL_W, INK, INK_2, GRID, _save, plt
except ImportError:
    from figures import COLORS, COL_W, INK, INK_2, GRID, _save, plt  # type: ignore

OUT = Path(__file__).parent / "out"
RATE = {"low": 1.5, "mid": 3.0, "high": 4.5, "over": 8.0}   # ShareGPT, pedidos/s (piloto)


def br(v: float, nd: int = 1) -> str:
    return f"{v:.{nd}f}".replace(".", ",")


def fig_capacidade(out: Path) -> None:
    cap = pd.read_csv(OUT / "capacity.csv").set_index("scenario")
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(COL_W, 2.3), gridspec_kw={"width_ratios": [2, 3]})
    painel = [
        (a1, ["C0L", "C1L"], "Prompts longos (1 réplica)", {"C0L": "4096", "C1L": "512"}),
        (a2, ["C1b", "C2", "C3"], "ShareGPT (2 réplicas)", {"C1b": "AWS", "C2": "GCP\nperto", "C3": "GCP\nlonge"}),
    ]
    # censurado = passou em todas as taxas testadas (o valor é um piso, não a capacidade)
    censurado = {"C1L": "maior taxa testada", "C3": "sem bisseção"}
    for ax, scs, titulo, sub in painel:
        x = np.arange(len(scs))
        top = max(cap.loc[s, "ci_high"] for s in scs) or 1
        for xi, s in zip(x, scs):
            m = cap.loc[s, "mean"]
            if s in censurado:
                ax.bar(xi, m, 0.6, color="none", edgecolor=COLORS[s], hatch="////", linewidth=1.2)
                ax.annotate("", xy=(xi, m + 0.16 * top), xytext=(xi, m), arrowprops=dict(arrowstyle="->", color=INK, lw=1))
                ax.text(xi, m + 0.19 * top, f"≥ {br(m)}", ha="center", va="bottom", fontsize=7)
                ax.text(xi, m / 2, censurado[s], ha="center", va="center", fontsize=5.5, color=INK_2, rotation=90, bbox=dict(facecolor="white", edgecolor="none", pad=0.6))
            else:
                ax.bar(xi, m, 0.6, color=COLORS[s], linewidth=0)
                if cap.loc[s, "ci_high"] > m:
                    ax.errorbar(xi, m, yerr=[[m - cap.loc[s, "ci_low"]], [cap.loc[s, "ci_high"] - m]],
                                fmt="none", ecolor=INK, elinewidth=1, capsize=2.5)
                lbl = br(m, 2 if m >= 10 else 1) if m > 0 else "0\n(nenhum nível\ncumpriu)"
                ax.text(xi, cap.loc[s, "ci_high"] + 0.03 * top, lbl, ha="center", va="bottom", fontsize=7 if m > 0 else 5.5)
        ax.set_xticks(x, [f"{s}\n{sub[s]}" for s in scs], fontsize=6.5)
        ax.set_title(titulo, fontsize=7.5, color=INK)
        ax.set_ylim(0, top * 1.45)
        ax.grid(axis="x", visible=False)
    a1.set_ylabel("Capacidade sob SLO (pedidos/s)")
    fig.tight_layout(w_pad=1.2)
    _save(fig, out, "capacidade_cenarios")


def fig_gpu(results: Path, out: Path, scenario: str = "C1b", rep: str = "rep1") -> None:
    runs = pd.read_csv(OUT / "runs.csv")
    r = runs[(runs.scenario == scenario) & (runs.rep == rep) & runs.level.isin(RATE) & runs.t_start.notna()].sort_values("t_start")
    t0, t1 = r.t_start.min(), r.t_end.max()
    capm = pd.read_csv(OUT / "capacity.csv").set_index("scenario").loc[scenario, "mean"]
    fig, ax = plt.subplots(figsize=(COL_W, 2.2))
    for _, run in r.iterrows():
        a, b = run.t_start - t0, run.t_end - t0
        ax.axvspan(a, b, color=GRID, alpha=0.55, linewidth=0)
        ax.text((a + b) / 2, 118, f"{run.level}\n{br(RATE[run.level])}/s", ha="center", va="center", fontsize=6, color=INK)
        ax.text((a + b) / 2, 4, f"{RATE[run.level] / capm:.0%}".replace("%", " %"), ha="center", va="bottom", fontsize=6, color=INK_2)
    ax.text(-3, 14, "carga ÷ capacidade:", ha="left", va="bottom", fontsize=5.5, color=INK_2)
    mem = []
    for csv, estilo, nome in [(f"gpu_r-a.csv", "-", "réplica 1"), (f"gpu_r-b.csv", "--", "réplica 2")]:
        g = pd.read_csv(results / scenario / csv)
        w = g[(g.epoch >= t0 - 5) & (g.epoch <= t1 + 5)].copy()
        w["t"] = w.epoch - t0
        s = w.set_index("t").util_pct.rolling(5, min_periods=1, center=True).mean()
        ax.plot(s.index, s.values, estilo, color=COLORS[scenario], linewidth=1.2, label=nome)
        mem.append(w.mem_used_mib.median() / 1024)
    ax.set_ylim(0, 130)
    ax.set_yticks([0, 25, 50, 75, 100])
    ax.set_xlim(-5, t1 - t0 + 5)
    ax.set_ylabel("Uso da GPU, nvidia-smi (%)")
    ax.set_xlabel(f"Tempo (s) — {scenario}, {rep} (capacidade: {br(capm, 1)} pedidos/s)")
    ax.legend(frameon=False, fontsize=6, loc="upper left", bbox_to_anchor=(0.0, -0.2), ncol=2, handlelength=2)
    ax.text(1.0, -0.36, f"memória: {br(np.mean(mem))} GiB fixos (o vLLM reserva no início)", transform=ax.transAxes,
            ha="right", va="top", fontsize=5.5, color=INK_2)
    ax.grid(axis="x", visible=False)
    _save(fig, out, "gpu_uso")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("results", nargs="?", default="results")
    ap.add_argument("--out", default="paper/figs")
    a = ap.parse_args()
    out = Path(a.out)
    fig_capacidade(out)
    fig_gpu(Path(a.results), out)
    print(f"gráficos em {out}/")


if __name__ == "__main__":
    main()
