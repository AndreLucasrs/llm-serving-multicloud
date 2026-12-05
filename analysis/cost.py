"""Custo por hora de cada cenário e custo por mil pedidos.

Metodologia (vai para o artigo):
  * custo/h do cenário = soma do preço/h (lista, convertido para US$) dos recursos com
    papel "serving" em scenario_resources.csv. A VM do cliente é instrumento de medida
    e fica fora do custo de servir, mas entra no gasto total.
  * custo por mil pedidos = custo/h / (pedidos atendidos por hora) x 1000, usando a
    vazão medida em cada execução (req_per_s). A variante "por mil pedidos dentro do
    SLO" usa o goodput no lugar da vazão.
  * gasto real: results/usage.csv (resource_id, hours, extra_usd, note) com as horas
    tiradas dos logs (sky status, consoles) e conferidas na fatura; extra_usd cobre
    disco, IP público e transferência.
Preços em BRL usam fx_to_usd de prices.csv; registrar a data do câmbio em checked_on.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).parent


def load_prices(path: Path = HERE / "prices.csv") -> pd.DataFrame:
    p = pd.read_csv(path)
    p["usd_per_hour"] = p["price"] * p["fx_to_usd"]
    return p.set_index("resource_id")


def scenario_cost_per_hour(prices: pd.DataFrame | None = None,
                           mapping: Path = HERE / "scenario_resources.csv") -> pd.DataFrame:
    prices = load_prices() if prices is None else prices
    m = pd.read_csv(mapping)
    m["usd_per_hour"] = m["resource_id"].map(prices["usd_per_hour"])
    missing = m[m["usd_per_hour"].isna()]["resource_id"].unique()
    if len(missing):
        raise ValueError(f"recursos sem preço em prices.csv: {list(missing)}")
    out = (m.pivot_table(index="scenario", columns="role", values="usd_per_hour", aggfunc="sum")
           .fillna(0.0).rename(columns=lambda c: f"usd_per_hour_{c}"))
    return out.reset_index()


def add_cost(runs: pd.DataFrame, prices: pd.DataFrame | None = None) -> pd.DataFrame:
    cph = scenario_cost_per_hour(prices)
    r = runs.merge(cph, on="scenario", how="left")
    served_per_hour = r["req_per_s"] * 3600
    r["usd_per_1k_req"] = np.where(served_per_hour > 0, r["usd_per_hour_serving"] / served_per_hour * 1000, np.nan)
    if "goodput_req_per_s" in r:
        good_per_hour = r["goodput_req_per_s"] * 3600
        r["usd_per_1k_slo_req"] = np.where(good_per_hour > 0,
                                           r["usd_per_hour_serving"] / good_per_hour * 1000, np.nan)
    return r


def actual_spend(usage_csv: Path = Path("results/usage.csv"), prices: pd.DataFrame | None = None) -> pd.DataFrame:
    """Gasto real por provedor a partir das horas registradas."""
    if not usage_csv.exists():
        return pd.DataFrame()
    prices = load_prices() if prices is None else prices
    u = pd.read_csv(usage_csv)
    u["usd_per_hour"] = u["resource_id"].map(prices["usd_per_hour"])
    u["provider"] = u["resource_id"].map(prices["provider"])
    u["usd"] = u["hours"] * u["usd_per_hour"] + u.get("extra_usd", 0).fillna(0)
    return u.groupby("provider", as_index=False)[["hours", "usd"]].sum()


if __name__ == "__main__":
    print(scenario_cost_per_hour().to_string(index=False))
    spend = actual_spend()
    if not spend.empty:
        print("\nGasto real:\n" + spend.to_string(index=False))
