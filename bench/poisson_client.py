"""Gerador de carga de reserva, com saída no mesmo formato do `vllm bench serve --save-detailed`.

Nos experimentos de verdade usamos o `vllm bench serve` (CLIENT=vllm). Este cliente
existe para o ensaio local, onde o vLLM não instala (ex.: Mac ARM), e como plano B.
Diferenças conhecidas em relação ao vllm bench:
  * conta tokens por aproximação (palavras x 1,3), sem tokenizer;
  * a amostragem do ShareGPT é parecida, mas não idêntica (mesma semente != mesmos pedidos).
Por isso os dois clientes não devem ser misturados dentro de uma comparação.

Chaves do JSON: as do vllm bench (ttfts e itls em segundos; métricas agregadas em ms)
mais "start_times" e "e2els", que o vllm bench não salva.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import time
from datetime import datetime
from pathlib import Path

import httpx
import numpy as np


def approx_tokens(text: str) -> int:
    return max(1, int(len(text.split()) * 1.3))


def load_sharegpt(path: str, num: int, seed: int) -> list[tuple[str, int, int]]:
    """Mesmo filtro do vllm bench: 1ª fala humana como prompt, tamanho da resposta como max_tokens."""
    with open(path) as f:
        data = json.load(f)
    convs = [d["conversations"] for d in data if len(d.get("conversations", [])) >= 2]
    rng = random.Random(seed)
    rng.shuffle(convs)
    out = []
    for c in convs:
        prompt, completion = c[0]["value"], c[1]["value"]
        p_len, o_len = approx_tokens(prompt), approx_tokens(completion)
        if p_len < 4 or o_len < 4 or p_len > 1024 or p_len + o_len > 2048:
            continue
        out.append((prompt, p_len, o_len))
        if len(out) == num:
            break
    if len(out) < num:
        raise SystemExit(f"dataset tem só {len(out)} pedidos válidos (pedidos: {num})")
    return out


async def one_request(client: httpx.AsyncClient, url: str, model: str, prompt: str, max_tokens: int,
                      headers: dict) -> dict:
    payload = {"model": model, "prompt": prompt, "max_tokens": max_tokens, "temperature": 0.0,
               "stream": True, "ignore_eos": True, "stream_options": {"include_usage": True}}
    res = {"ttft": 0.0, "itl": [], "latency": 0.0, "output_len": 0, "error": "", "start": time.time()}
    t0 = time.perf_counter()
    last = t0
    try:
        async with client.stream("POST", url, json=payload, headers=headers) as r:
            if r.status_code != 200:
                res["error"] = f"HTTP {r.status_code}: {(await r.aread())[:200]!r}"
                return res
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                obj = json.loads(data)
                if obj.get("usage"):
                    res["output_len"] = obj["usage"].get("completion_tokens", res["output_len"])
                if not obj.get("choices"):
                    continue
                now = time.perf_counter()
                if res["ttft"] == 0.0:
                    res["ttft"] = now - t0
                else:
                    res["itl"].append(now - last)
                last = now
            res["latency"] = time.perf_counter() - t0
            if res["output_len"] == 0:
                res["output_len"] = len(res["itl"]) + (1 if res["ttft"] else 0)
    except Exception as e:  # noqa: BLE001 - registramos qualquer falha como erro do pedido
        res["error"] = repr(e)
    return res


def pct(values, q) -> float:
    return float(np.percentile(values, q)) if len(values) else 0.0


async def main(a: argparse.Namespace) -> None:
    reqs = load_sharegpt(a.dataset_path, a.num_prompts, a.seed)
    rng = np.random.default_rng(a.seed)
    gaps = np.zeros(len(reqs)) if a.request_rate == float("inf") else rng.exponential(1 / a.request_rate, len(reqs))
    url = a.base_url.rstrip("/") + a.endpoint
    api_key = os.environ.get("OPENAI_API_KEY")
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}

    limits = httpx.Limits(max_connections=None, max_keepalive_connections=None)
    async with httpx.AsyncClient(timeout=httpx.Timeout(a.timeout), limits=limits) as client:
        tasks = []
        t_bench = time.perf_counter()
        for (prompt, _p, o_len), gap in zip(reqs, gaps):
            await asyncio.sleep(gap)
            tasks.append(asyncio.create_task(one_request(client, url, a.model, prompt, o_len, headers)))
        results = await asyncio.gather(*tasks)
        duration = time.perf_counter() - t_bench

    ok = [r for r in results if not r["error"]]
    ttfts = [r["ttft"] * 1000 for r in ok]
    tpots = [(r["latency"] - r["ttft"]) / (r["output_len"] - 1) * 1000 for r in ok if r["output_len"] > 1]
    itls = [x * 1000 for r in ok for x in r["itl"]]
    e2els = [r["latency"] * 1000 for r in ok]
    in_tok = sum(p for (_, p, _), r in zip(reqs, results) if not r["error"])
    out_tok = sum(r["output_len"] for r in ok)

    out = {
        "date": datetime.now().strftime("%Y%m%d-%H%M%S"),
        "backend": "openai-poisson-client",
        "client": "poisson_client",
        "model_id": a.model,
        "num_prompts": a.num_prompts,
        "request_rate": a.request_rate if a.request_rate != float("inf") else "inf",
        "duration": duration,
        "completed": len(ok),
        "total_input_tokens": in_tok,
        "total_output_tokens": out_tok,
        "request_throughput": len(ok) / duration,
        "output_throughput": out_tok / duration,
        "total_token_throughput": (in_tok + out_tok) / duration,
    }
    for name, vals in (("ttft", ttfts), ("tpot", tpots), ("itl", itls), ("e2el", e2els)):
        out[f"mean_{name}_ms"] = float(np.mean(vals)) if vals else 0.0
        out[f"median_{name}_ms"] = pct(vals, 50)
        out[f"std_{name}_ms"] = float(np.std(vals)) if vals else 0.0
        for q in (50, 90, 99):
            out[f"p{q}_{name}_ms"] = pct(vals, q)
    out.update({
        "input_lens": [p for _, p, _ in reqs],
        "output_lens": [r["output_len"] for r in results],
        "ttfts": [r["ttft"] for r in results],
        "itls": [r["itl"] for r in results],
        "errors": [r["error"] for r in results],
        "start_times": [r["start"] for r in results],
        "e2els": [r["latency"] for r in results],
    })

    Path(a.result_dir).mkdir(parents=True, exist_ok=True)
    with open(Path(a.result_dir) / a.result_filename, "w") as f:
        json.dump(out, f)
    print(f"completed={len(ok)}/{len(reqs)} duration={duration:.1f}s req/s={out['request_throughput']:.2f} "
          f"ttft_p50={out['median_ttft_ms']:.0f}ms itl_p99={out['p99_itl_ms']:.0f}ms")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--base-url", required=True)
    p.add_argument("--endpoint", default="/v1/completions")
    p.add_argument("--model", required=True)
    p.add_argument("--dataset-path", required=True)
    p.add_argument("--num-prompts", type=int, default=500)
    p.add_argument("--request-rate", type=float, default=float("inf"))
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--timeout", type=float, default=600)
    p.add_argument("--result-dir", default=".")
    p.add_argument("--result-filename", default="bench.json")
    asyncio.run(main(p.parse_args()))
