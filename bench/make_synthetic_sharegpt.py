"""Gera um arquivo no formato ShareGPT com textos sintéticos, só para o ensaio local.

Os tamanhos seguem distribuições log-normais parecidas com as do ShareGPT
(prompts medianos de ~200 tokens e respostas de ~250, com cauda longa); o
--scale encolhe as respostas para o ensaio terminar rápido. Nunca usar nos
experimentos reais: lá vai o ShareGPT de verdade (bench/get_dataset.sh).
"""

import argparse
import json

import numpy as np

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", default="data/synthetic_sharegpt.json")
    p.add_argument("--n", type=int, default=2000)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--scale", type=float, default=0.25, help="fator aplicado ao tamanho das respostas")
    a = p.parse_args()

    rng = np.random.default_rng(a.seed)
    prompt_words = np.clip(rng.lognormal(np.log(150), 0.9, a.n), 5, 700).astype(int)
    answer_words = np.clip(rng.lognormal(np.log(190), 0.7, a.n) * a.scale, 5, 600).astype(int)
    data = [{"id": f"syn-{i}", "conversations": [
        {"from": "human", "value": " ".join(["palavra"] * int(pw))},
        {"from": "gpt", "value": " ".join(["resposta"] * int(aw))},
    ]} for i, (pw, aw) in enumerate(zip(prompt_words, answer_words))]
    with open(a.out, "w") as f:
        json.dump(data, f)
    print(f"{a.out}: {a.n} conversas sintéticas")
