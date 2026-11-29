"""Lê a varredura do piloto (bench/pilot_sweep.sh) e sugere os níveis de carga e o SLO.

* Saturação: a menor taxa oferecida em que a fila começa a crescer, isto é, o TTFT
  P50 passa de 3x o da menor taxa ou mais de 1% dos pedidos falha. A capacidade é a
  taxa oferecida anterior. (A vazão medida não serve de critério: a duração inclui a
  cauda dos pedidos que terminam depois da última chegada, então fica abaixo da taxa
  oferecida mesmo sem saturar.)
* Níveis: 30%, 60% e 90% da capacidade (baixa, média, perto da saturação).
* SLO (como no Sarathi-Serve, 5x o tempo sem interferência): TPOT <= 5x o ITL P50 na
  menor taxa; TTFT <= 5x o TTFT P50 na menor taxa.
* X da hipótese: com --rtt-ms (RTT medido entre o cliente e a região remota, ex.:
  `ping` us-east-2 -> GCP us-west1), mostra o aumento de TTFT que só a rede causaria em
  cada nível. X é decisão do autor: registrar no levels.env e justificar no artigo.

Uso: python analysis/pilot.py results [--rtt-ms 65]
"""

from __future__ import annotations

import argparse

try:
    from analysis import load_results
except ImportError:
    import load_results  # type: ignore


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("results", nargs="?", default="results")
    ap.add_argument("--scenario", default="pilot")
    ap.add_argument("--rtt-ms", type=float, default=None)
    a = ap.parse_args()

    runs, _ = load_results.load(a.results, include_pilot=True)
    r = runs[runs["scenario"] == a.scenario].groupby("rate", as_index=False).mean(numeric_only=True)
    if r.empty:
        raise SystemExit(f"sem execuções do cenário {a.scenario} em {a.results}")
    r = r.sort_values("rate")
    cols = ["rate", "req_per_s", "ttft_p50_ms", "ttft_p99_ms", "itl_p50_ms", "itl_p99_ms", "failure_rate", "util_mean"]
    print(r[[c for c in cols if c in r]].round(2).to_string(index=False), "\n")

    base = r.iloc[0]
    capacity, sat_rate = r["rate"].max(), None
    for _, row in r.iterrows():
        if row["ttft_p50_ms"] > 3 * base["ttft_p50_ms"] or row["failure_rate"] > 0.01:
            sat_rate = row["rate"]
            prev = r[r["rate"] < row["rate"]]
            capacity = prev["rate"].max() if not prev.empty else row["rate"]
            break
    print(f"saturação a partir de {sat_rate} req/s oferecidos" if sat_rate else
          "não saturou nas taxas testadas: aumente RATES")
    print(f"capacidade estimada: {capacity:.2f} req/s\n")

    levels = {"low": 0.3 * capacity, "mid": 0.6 * capacity, "high": 0.9 * capacity}
    slo_tpot = 5 * base["itl_p50_ms"]
    slo_ttft = 5 * base["ttft_p50_ms"]
    print("# --- sugestão para bench/levels.env ---")
    print('LEVELS="' + " ".join(f"{k}={v:.2f}" for k, v in levels.items()) + '"')
    print(f"SLO_TTFT_MS={slo_ttft:.0f}")
    print(f"SLO_TPOT_MS={slo_tpot:.0f}")
    print("# Opcional, recomendado: um 4º nível acima da capacidade de 1 réplica. Sem ele a 2ª réplica")
    print("# (C1b/C2/C3) nunca é exigida e a capacidade sob SLO de 1 e 2 réplicas sai igual. Rodar em C1 também.")
    print(f"# over={1.5 * capacity:.2f}")

    if a.rtt_ms is not None:
        print("\nAumento de TTFT P50 causado só pelo RTT (metade dos pedidos vai para a réplica remota):")
        for k, rate in levels.items():
            near = r.iloc[(r["rate"] - rate).abs().argsort().iloc[0]]
            print(f"  {k}: TTFT P50 ~{near['ttft_p50_ms']:.0f} ms -> +{a.rtt_ms / near['ttft_p50_ms'] * 100:.0f}% "
                  f"para pedidos remotos")


if __name__ == "__main__":
    main()
