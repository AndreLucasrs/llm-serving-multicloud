"""Estatística dos resultados: resumo com IC 95%, comparações e teste da hipótese.

* Resumo por cenário e nível: média, desvio e IC 95% da média por t de Student (principal;
  com n = 5 o bootstrap percentil tem só 126 reamostras distintas) e por bootstrap (secundário).
* Comparações primárias (PRIMARY, pré-registradas): razão B/A pareada por repetição (mesma
  semente), IC t em escala log, Holm. H-lat é de não inferioridade (limite superior < 1 + X).
* Comparações: Mann-Whitney U bilateral entre as repetições de dois cenários no mesmo
  nível, mais o tamanho do efeito em % ((B - A) / A). Com n = 5 por grupo, o menor
  p bilateral possível é 2/252 ~ 0,008.
* Capacidade sob SLO: em cada repetição, a maior taxa testada que cumpre o SLO (0 se
  nenhuma); média e IC entre repetições. Principal: critério do Sarathi-Serve (ITL P99 <=
  SLO_TBT e TTFT P50 <= 2 s). Secundário: >= 90% dos pedidos dentro do SLO por pedido.
* Hipótese, em duas partes (ver hypothesis()): H-lat, aumento do TTFT P50 com réplica
  remota < X%; H-custo, custo por mil pedidos na capacidade menor com outro provedor.

Uso: python analysis/stats.py [results] [--out analysis/out]
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import mannwhitneyu, t as student_t

try:
    from analysis import cost, load_results
except ImportError:  # rodando como script dentro de analysis/
    import cost  # type: ignore
    import load_results  # type: ignore

METRICS = ["ttft_mean_ms", "ttft_p50_ms", "ttft_p99_ms", "itl_p50_ms", "itl_p99_ms", "tpot_p99_ms", "e2el_p50_ms",
           "e2el_p99_ms", "req_per_s", "tok_per_s", "goodput_req_per_s", "slo_attainment", "failure_rate",
           "server_queue_p50_ms", "net_overhead_p50_ms", "util_mean", "mem_max_mib", "usd_per_1k_req", "usd_per_1k_slo_req"]

# (A, B, decisão, tipo, métricas) — desenho de 29/11/2026 (AWS só em us-east-2):
#   C1b = 2 L4 AWS us-east-2 (controle local); C2 = AWS us-east-2 + GCP us-east4 (outro provedor, perto);
#   C3 = AWS us-east-2 + GCP us-west1 (outro provedor, longe; executado em us-west4, D9). C2->C3 muda só a distância;
#   C1b->C2 muda só o provedor da 2ª réplica (a distância fica pequena).
COMPARISONS = [
    ("C0", "C1", "Montagem do lote (ShareGPT)", "Escalonamento", ["itl_p99_ms", "ttft_p50_ms", "goodput_req_per_s"]),
    ("C0L", "C1L", "Montagem do lote (prompts longos)", "Escalonamento", ["itl_p99_ms", "ttft_mean_ms", "goodput_req_per_s"]),
    ("C1", "C1b", "1 ou 2 réplicas (locais)", "Configuração", ["ttft_p99_ms", "req_per_s", "usd_per_1k_req"]),
    ("C1b", "C2", "Provedor da 2ª réplica (perto)", "Configuração", ["ttft_p50_ms", "ttft_p99_ms", "usd_per_1k_req"]),
    ("C2", "C3", "Distância da 2ª réplica (mesmo par de provedores)", "Escalonamento",
     ["ttft_mean_ms", "ttft_p50_ms", "ttft_p99_ms", "net_overhead_p50_ms"]),
    ("C1b", "C4", "Spot posicionada pelo SkyServe", "Config. + escalonamento",
     ["ttft_p99_ms", "failure_rate", "usd_per_1k_req"]),
    ("C5a", "C5b", "GPU nacional x réplica nos EUA", "Escalonamento + config.", ["ttft_p50_ms", "usd_per_1k_req"]),
]

SLO_ATTAINMENT_TARGET = 0.9


def bootstrap_ci(values, n_boot: int = 10_000, alpha: float = 0.05, seed: int = 0) -> tuple[float, float]:
    v = np.asarray([x for x in values if np.isfinite(x)], dtype=float)
    if len(v) == 0:
        return (np.nan, np.nan)
    if len(v) == 1:
        return (v[0], v[0])
    rng = np.random.default_rng(seed)
    means = rng.choice(v, size=(n_boot, len(v)), replace=True).mean(axis=1)
    return (float(np.quantile(means, alpha / 2)), float(np.quantile(means, 1 - alpha / 2)))


def t_ci(values, alpha: float = 0.05) -> tuple[float, float]:
    """IC da média por t de Student. Com n = 5 é o intervalo principal: o bootstrap percentil
    tem só 126 reamostras distintas e subestima a largura."""
    v = np.asarray([x for x in values if np.isfinite(x)], dtype=float)
    if len(v) < 2:
        return (np.nan, np.nan)
    h = student_t.ppf(1 - alpha / 2, len(v) - 1) * v.std(ddof=1) / np.sqrt(len(v))
    return (float(v.mean() - h), float(v.mean() + h))


# Comparações primárias — PRÉ-REGISTRAR (commit com tag) ANTES do piloto e não mudar depois.
# (parte, A, B, métrica, nível, tipo). tipo = "nao_inferioridade" (H-lat: limite superior do IC
# da razão B/A < 1 + X) ou "diferenca" (IC da razão B/A exclui 1). Comparação pareada por
# repetição: a rep k de todos os cenários usa a mesma semente (run_scenario.sh).
PRIMARY = [
    # TTFT MÉDIO, não P50: com round-robin entre réplica perto e longe a distribuição é bimodal e a
    # mediana cai na fronteira entre os modos (revisor de método). X = 20%, fixado antes do piloto.
    ("H-lat", "C2", "C3", "ttft_mean_ms", "mid", "nao_inferioridade"),
    # carga longa (prompts ~2048 tokens): onde o orçamento de 512 de fato corta o prefill;
    # no ShareGPT (prompt mediano ~64 tokens) a comparação C0 -> C1 fica exploratória
    ("H-lote", "C0L", "C1L", "itl_p99_ms", "mid", "diferenca"),
    # custo por mil pedidos operando na capacidade sob SLO da mesma repetição (bisseção)
    ("H-custo", "C1b", "C2", "usd_per_1k_at_capacity", "capacity", "diferenca"),
]


def paired_ratio(runs: pd.DataFrame, a: str, b: str, metric: str, level: str, alpha: float = 0.05) -> dict:
    """Razão B/A pareada por repetição, em escala log: média, IC t e valor-p bilateral (H0: razão = 1)."""
    ga = runs[(runs["scenario"] == a) & (runs["level"] == level)].set_index("rep")[metric]
    gb = runs[(runs["scenario"] == b) & (runs["level"] == level)].set_index("rep")[metric]
    common = ga.index.intersection(gb.index)
    lr = np.log(gb[common].astype(float) / ga[common].astype(float))
    lr = lr[np.isfinite(lr)]
    n = len(lr)
    out = {"n_pares": n, "razao": np.nan, "ic_baixo": np.nan, "ic_alto": np.nan, "p": np.nan, "t": np.nan}
    if n < 2:
        return out
    m, sd = lr.mean(), lr.std(ddof=1)
    se = sd / np.sqrt(n)
    h = student_t.ppf(1 - alpha / 2, n - 1) * se
    tt = m / se if se > 0 else np.inf * np.sign(m)
    out.update(razao=float(np.exp(m)), ic_baixo=float(np.exp(m - h)), ic_alto=float(np.exp(m + h)), t=float(tt),
               p=float(2 * student_t.sf(abs(tt), n - 1)) if np.isfinite(tt) else 0.0, _m=m, _se=se)
    return out


def holm(pvalues: list[float]) -> list[float]:
    """Correção de Holm-Bonferroni (valores-p ajustados)."""
    p = np.asarray(pvalues, dtype=float)
    order = np.argsort(p)
    adj = np.empty_like(p)
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, (len(p) - rank) * p[i])
        adj[i] = min(1.0, running)
    return adj.tolist()


def primary_tests(runs: pd.DataFrame, x_pct: float, primary=PRIMARY, alpha: float = 0.05) -> pd.DataFrame:
    rows = []
    for part, a, b, metric, level, kind in primary:
        if metric not in runs:
            continue
        r = paired_ratio(runs, a, b, metric, level)
        row = {"parte": part, "A": a, "B": b, "metrica": metric, "nivel": level, "tipo": kind,
               **{k: v for k, v in r.items() if not k.startswith("_")}}
        if kind == "nao_inferioridade" and r["n_pares"] >= 2:
            # H0: razão >= 1 + X  ->  p unilateral
            margin = np.log(1 + x_pct / 100)
            tt = (r["_m"] - margin) / r["_se"] if r["_se"] > 0 else -np.inf
            row["p"] = float(student_t.cdf(tt, r["n_pares"] - 1))
            row["limite"] = 1 + x_pct / 100
            row["sustenta"] = bool(r["ic_alto"] < 1 + x_pct / 100)
        elif r["n_pares"] >= 2:
            row["sustenta"] = bool(r["ic_baixo"] > 1 or r["ic_alto"] < 1)
        rows.append(row)
    df = pd.DataFrame(rows)
    if not df.empty and df["p"].notna().any():
        df["p_holm"] = holm(df["p"].fillna(1.0).tolist())
        df["significativo_holm"] = df["p_holm"] < alpha
    return df


def summarize(runs: pd.DataFrame) -> pd.DataFrame:
    rows = []
    metrics = [m for m in METRICS if m in runs]
    for (scen, level), g in runs.groupby(["scenario", "level"]):
        for m in metrics:
            v = g[m].dropna()
            if v.empty:
                continue
            lo, hi = t_ci(v)
            blo, bhi = bootstrap_ci(v)
            rows.append({"scenario": scen, "level": level, "rate": g["rate"].iloc[0], "metric": m, "n": len(v),
                         "mean": v.mean(), "std": v.std(ddof=1) if len(v) > 1 else 0.0, "ci_low": lo, "ci_high": hi,
                         "boot_low": blo, "boot_high": bhi})
    return pd.DataFrame(rows)


def run_meets_sarathi(runs: pd.DataFrame, slo_tbt_ms, max_ttft_p50_ms: float = 2000.0) -> pd.Series:
    """Critério do Sarathi-Serve (§5.1, p.10 do arXiv v3): a execução cumpre o SLO se o P99 do
    TBT (= nosso ITL P99) <= SLO_TBT, e a carga é sustentável se o atraso mediano de
    escalonamento <= 2 s; e no máximo 1% dos pedidos falha (mesmo critério de bench/probe_check.py).
    Com --enable-per-request-metrics usamos a fila medida no servidor
    (server_queue P50); sem ela, o TTFT P50 do cliente, que é uma aproximação conservadora."""
    delay = runs["ttft_p50_ms"]
    if "server_queue_p50_ms" in runs:  # atraso de escalonamento medido no servidor, quando houver
        delay = runs["server_queue_p50_ms"].where(runs["server_queue_p50_ms"].notna(), runs["ttft_p50_ms"])
    ok = (runs["itl_p99_ms"] <= slo_tbt_ms) & (delay <= max_ttft_p50_ms)
    if "failure_rate" in runs:
        ok &= runs["failure_rate"].fillna(0) <= 0.01
    return ok


def load_bisect(results_dir: str | Path) -> pd.DataFrame:
    """Capacidade por repetição medida por bisseção (bench/run_scenario.sh MODE=bisect)."""
    files = sorted(Path(results_dir).glob("*/capacity_bisect.csv"))
    if not files:
        return pd.DataFrame(columns=["scenario", "rep", "capacity_req_s", "censored", "monotonic"])
    b = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
    b = b.drop_duplicates(["scenario", "rep"], keep="last")  # rodada refeita substitui a anterior
    if "monotonic" not in b:
        b["monotonic"] = "sim"
    return b.rename(columns={"capacity_rps": "capacity_req_s"})[["scenario", "rep", "capacity_req_s", "censored", "monotonic"]]


def capacity_runs(per_rep: pd.DataFrame, runs: pd.DataFrame) -> pd.DataFrame:
    """Linhas no formato de `runs` (nível "capacity") para as comparações pareadas por repetição."""
    cph = runs.groupby("scenario")["usd_per_hour_serving"].first() if "usd_per_hour_serving" in runs else pd.Series(dtype=float)
    c = per_rep.copy()
    c["level"] = "capacity"
    c["usd_per_1k_at_capacity"] = [cph.get(sc, np.nan) / (v * 3600) * 1000 if v > 0 else np.nan
                                   for sc, v in zip(c["scenario"], c["capacity_req_s"])]
    return c


def capacity(runs: pd.DataFrame, target: float = SLO_ATTAINMENT_TARGET, mode: str = "sarathi",
             slo_tbt_ms: float | None = None, bisect: pd.DataFrame | None = None,
             return_per_rep: bool = False):
    """Capacidade sob SLO por repetição (maior taxa testada que cumpre o SLO) e o resumo por cenário.

    mode="sarathi" (principal): critério por execução do Sarathi-Serve, com SLO_TBT = SLO_TPOT_MS.
    mode="attainment": >= `target` dos pedidos com TTFT <= SLO_TTFT e TPOT <= SLO_TPOT.
    bisect: capacidade por repetição da bisseção; substitui a estimativa da grade nos cenários
    em que existe (método principal; a grade fica como conferência).
    """
    runs = runs.copy()
    if mode == "sarathi":
        # SLO registrado no meta.json de cada execução (o levels.env pode ter mudado depois)
        slo = slo_tbt_ms if slo_tbt_ms is not None else runs.get("slo_tpot_ms", pd.Series(np.nan, index=runs.index))
        runs["_meets"] = run_meets_sarathi(runs, slo)
    else:
        runs["_meets"] = runs["slo_attainment"] >= target
    per_rep = []
    for (scen, rep), g in runs.groupby(["scenario", "rep"]):
        ok = g[g["_meets"]]
        cap = ok["rate"].max() if not ok.empty else 0.0
        # censurada: cumpriu o SLO na maior taxa testada, então a capacidade é só um piso
        cens = "sim" if cap > 0 and cap >= g["rate"].max() else "nao"
        per_rep.append({"scenario": scen, "rep": rep, "capacity_req_s": cap, "censored": cens})
    per_rep = pd.DataFrame(per_rep, columns=["scenario", "rep", "capacity_req_s", "censored"])
    per_rep["method"] = "grade"
    if mode == "sarathi" and bisect is not None and not bisect.empty:
        per_rep = per_rep[~per_rep["scenario"].isin(set(bisect["scenario"]))]
        per_rep = pd.concat([per_rep, bisect.assign(method="bissecao")], ignore_index=True)
    rows = []
    for scen, g in per_rep.groupby("scenario"):
        lo, hi = t_ci(g["capacity_req_s"])
        blo, bhi = bootstrap_ci(g["capacity_req_s"])
        row = {"scenario": scen, "method": g["method"].iloc[0], "n": len(g), "mean": g["capacity_req_s"].mean(),
               "std": g["capacity_req_s"].std(ddof=1) if len(g) > 1 else 0.0, "ci_low": lo, "ci_high": hi,
               "boot_low": blo, "boot_high": bhi,
               "censored": int((g.get("censored", pd.Series(dtype=str)).fillna("nao") != "nao").sum()),
               "non_monotonic": int((g.get("monotonic", pd.Series(dtype=str)).fillna("sim") == "nao").sum())}
        # custo por mil pedidos operando NA capacidade: compara configurações com nº de
        # réplicas diferente de forma justa (à mesma taxa oferecida, 2 réplicas sempre custam o dobro)
        cph = runs[runs["scenario"] == scen].get("usd_per_hour_serving")
        if cph is not None and row["mean"] > 0:
            row["usd_per_1k_at_capacity"] = cph.iloc[0] / (row["mean"] * 3600) * 1000
        rows.append(row)
    return (pd.DataFrame(rows), per_rep) if return_per_rep else pd.DataFrame(rows)


def compare(runs: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for a, b, decision, kind, metrics in COMPARISONS:
        if a not in set(runs["scenario"]) or b not in set(runs["scenario"]):
            continue
        for level in sorted(set(runs[runs["scenario"] == a]["level"]) & set(runs[runs["scenario"] == b]["level"])):
            for m in metrics:
                if m not in runs:
                    continue
                va = runs[(runs["scenario"] == a) & (runs["level"] == level)][m].dropna()
                vb = runs[(runs["scenario"] == b) & (runs["level"] == level)][m].dropna()
                if len(va) < 2 or len(vb) < 2:
                    continue
                if va.nunique() == 1 and vb.nunique() == 1 and va.iloc[0] == vb.iloc[0]:
                    u, p = np.nan, 1.0
                else:
                    u, p = mannwhitneyu(va, vb, alternative="two-sided")
                effect = (vb.mean() - va.mean()) / va.mean() * 100 if va.mean() else np.nan
                rows.append({"A": a, "B": b, "decision": decision, "type": kind, "level": level, "metric": m,
                             "mean_A": va.mean(), "mean_B": vb.mean(), "effect_pct": effect, "U": u, "p_value": p,
                             "n_A": len(va), "n_B": len(vb), "significant_0.05": p < 0.05})
    return pd.DataFrame(rows)


def local_vs_remote(runs: pd.DataFrame, local: str = "local", remote: str = "remote") -> pd.DataFrame:
    """ΔTTFT entre réplica remota e local dentro do mesmo cenário (log do proxy)."""
    # preferimos a parcela de rede (TTFT do cliente − fila − TTFT do servidor): o round-robin manda
    # prompts diferentes a cada réplica, e o TTFT bruto mistura isso com a distância
    cl, cr = f"net_overhead_p50_ms_{local}", f"net_overhead_p50_ms_{remote}"
    if cl not in runs or cr not in runs or runs[[cl, cr]].isna().all().any():
        cl, cr = f"proxy_ttft_p50_ms_{local}", f"proxy_ttft_p50_ms_{remote}"
    if cl not in runs or cr not in runs:
        return pd.DataFrame()
    r = runs.dropna(subset=[cl, cr]).copy()
    r["delta_ttft_ms"] = r[cr] - r[cl]
    rows = []
    for (scen, level), g in r.groupby(["scenario", "level"]):
        lo, hi = bootstrap_ci(g["delta_ttft_ms"])
        rows.append({"scenario": scen, "level": level, "n": len(g), "metric": cl.rsplit("_", 1)[0],
                     "local_ms": g[cl].mean(), "remote_ms": g[cr].mean(), "delta_ms": g["delta_ttft_ms"].mean(),
                     "ci_low": lo, "ci_high": hi})
    return pd.DataFrame(rows)


def hypothesis(runs: pd.DataFrame, x_pct: float, cap: pd.DataFrame | None = None) -> pd.DataFrame:
    """H: servir de outra região/provedor aumenta o TTFT em < X% e reduz o custo por mil pedidos.

    Desenho de 29/11/2026 (AWS só em us-east-2). As metades usam pares diferentes:
      * latência (H-lat): mesmo par de provedores, só a distância muda -> C2->C3 (primária);
        C1b->C3 (distância + provedor) e C5a->C5b ficam como exploratórias.
        Critério: aumento do TTFT médio < X% (X = 20%, pré-registrado).
      * custo (H-custo): mesma topologia (2 réplicas perto), provedor da 2ª réplica diferente
        -> C1b->C2 (primária); C5a->C5b exploratória. Critério: custo por mil pedidos na
        capacidade sob SLO menor em B.
    Também sai o custo à mesma taxa oferecida (usd_per_1k_A/B), para referência.
    """
    cap = (capacity(runs) if cap is None else cap).set_index("scenario")
    cap_cost = cap["usd_per_1k_at_capacity"] if "usd_per_1k_at_capacity" in cap else pd.Series(dtype=float)
    rows = []
    for part, pairs in (("H-lat", [("C2", "C3"), ("C1b", "C3"), ("C5a", "C5b")]),
                        ("H-custo", [("C1b", "C2"), ("C5a", "C5b")])):
        for a, b in pairs:
            ga, gb = runs[runs["scenario"] == a], runs[runs["scenario"] == b]
            if ga.empty or gb.empty:
                continue
            for level in sorted(set(ga["level"]) & set(gb["level"])):
                la, lb = ga[ga["level"] == level], gb[gb["level"] == level]
                row = {"part": part, "A": a, "B": b, "level": level,
                       "ttft_mean_A": la["ttft_mean_ms"].mean(), "ttft_mean_B": lb["ttft_mean_ms"].mean(),
                       "usd_per_1k_A": la["usd_per_1k_req"].mean(), "usd_per_1k_B": lb["usd_per_1k_req"].mean(),
                       "usd_cap_A": cap_cost.get(a, np.nan), "usd_cap_B": cap_cost.get(b, np.nan)}
                row["ttft_increase_pct"] = (row["ttft_mean_B"] - row["ttft_mean_A"]) / row["ttft_mean_A"] * 100
                if part == "H-lat":
                    row["X_pct"] = x_pct
                    row["supports"] = bool(row["ttft_increase_pct"] < x_pct)
                else:
                    row["supports"] = bool(row["usd_cap_B"] < row["usd_cap_A"])
                rows.append(row)
    return pd.DataFrame(rows)


def results_table(summary: pd.DataFrame, level: str) -> pd.DataFrame:
    """Tabela do artigo: média [IC] por cenário num nível de carga."""
    cols = ["ttft_p50_ms", "ttft_p99_ms", "itl_p99_ms", "req_per_s", "slo_attainment", "usd_per_1k_req"]
    s = summary[(summary["level"] == level) & summary["metric"].isin(cols)].copy()
    s["cell"] = s.apply(lambda r: f"{r['mean']:.3g} [{r['ci_low']:.3g}, {r['ci_high']:.3g}]", axis=1)
    return s.pivot(index="scenario", columns="metric", values="cell")[[c for c in cols if c in set(s["metric"])]]


def read_env(path: str) -> dict:
    env = {}
    if os.path.exists(path):
        for line in open(path):
            line = line.split(" #", 1)[0].strip()  # comentário no fim da linha (como no bash)
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k] = v.strip().strip('"')
    return env


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("results", nargs="?", default="results")
    ap.add_argument("--out", default="analysis/out")
    ap.add_argument("--levels-env", default="bench/levels.env")
    a = ap.parse_args()

    env = read_env(a.levels_env)
    runs, _ = load_results.load(a.results)
    if runs.empty:
        raise SystemExit(f"nenhuma execução em {a.results}")
    runs = cost.add_cost(runs)
    bis = load_bisect(a.results)
    probes = runs[runs["level"].str.startswith("cap")]   # sondas da bisseção: só entram na capacidade
    runs = runs[~runs["level"].str.startswith("cap")]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    runs.to_csv(out / "runs.csv", index=False)
    summary = summarize(runs)
    summary.to_csv(out / "summary.csv", index=False)
    cap, cap_rep = capacity(pd.concat([runs, probes]), mode="sarathi", bisect=bis, return_per_rep=True)
    cap.to_csv(out / "capacity.csv", index=False)
    cap_rep.to_csv(out / "capacity_per_rep.csv", index=False)
    capacity(runs, mode="attainment").to_csv(out / "capacity_attainment.csv", index=False)
    comp = compare(runs)
    comp.to_csv(out / "comparisons.csv", index=False)
    lvr = local_vs_remote(runs)
    lvr.to_csv(out / "local_vs_remote.csv", index=False)
    hyp = hypothesis(runs, float(env.get("HYP_X_PCT", 20)), cap=cap)
    hyp.to_csv(out / "hypothesis.csv", index=False)
    prim = primary_tests(pd.concat([runs, capacity_runs(cap_rep, runs)], ignore_index=True),
                         float(env.get("HYP_X_PCT", 20)))
    prim.to_csv(out / "primary_tests.csv", index=False)

    pd.set_option("display.width", 200)
    print(f"{len(runs)} execuções | cenários: {sorted(runs['scenario'].unique())}\n")
    print("Capacidade sob SLO, critério Sarathi (req/s):\n" + cap.round(2).to_string(index=False) + "\n")
    for level in sorted(runs["level"].unique()):
        tbl = results_table(summary, level)
        tbl.to_csv(out / f"table_{level}.csv")
        print(f"Nível {level}:\n{tbl.to_string()}\n")
    if not comp.empty:
        cols = ["A", "B", "level", "metric", "effect_pct", "p_value", "significant_0.05"]
        print("Comparações (Mann-Whitney):\n" + comp[cols].round(4).to_string(index=False) + "\n")
    if not lvr.empty:
        print("Réplica remota x local (proxy):\n" + lvr.round(1).to_string(index=False) + "\n")
    if not prim.empty:
        print("Comparações primárias (pareadas, razão B/A, IC t 95%, Holm):\n" + prim.round(4).to_string(index=False) + "\n")
    if not hyp.empty:
        print("Hipótese:\n" + hyp.round(3).to_string(index=False))
    print(f"\nCSVs em {out}/")


if __name__ == "__main__":
    main()
