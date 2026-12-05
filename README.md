# llm-serving-multicloud

Experimento sobre **como o escalonamento do lote na GPU e o posicionamento das réplicas
entre regiões e provedores de nuvem afetam a latência e o custo** ao servir um LLM.

Projeto prático da disciplina *Nuvem Computacional* (PPGI/UnB), Tema 7: escalonamento e
gerenciamento de recursos para servir LLMs.

> **Situação (05/12/2026):** experimento executado na AWS (us-east-2) e no GCP (us-east4,
> us-west4) entre 28/11 e 05/12/2026. Rodaram C0L, C1L (H-lote) e C1b, C2, C3 (H-lat e
> H-custo), com 5 repetições cada. O C4 (spot pelo SkyServe) não rodou: em 8 tentativas a
> nuvem não entregou duas L4 ao mesmo tempo. O C5 (Magalu) não rodou: a conta não tinha GPU.
> Os desvios do plano estão em `docs/DESVIOS.md`; o plano congelado, em `docs/PREREGISTRO.md`
> (tag `prereg-v1`).

## Resultados em uma linha cada
- **H-lote (sustentada):** orçamento 512 em vez de 4096 baixou o ITL P99 em 69% no nível médio;
  o TTFT subiu 25%.
- **H-lat (não sustentada):** a 2ª réplica no GCP somou cerca de 22 ms ao TTFT médio (+20,7%;
  o limite era 20%). Quase todo o acréscimo ocorre fora do servidor.
- **H-custo:** a capacidade sob SLO foi equivalente entre C1b e C2, então o custo por mil
  pedidos segue o preço por hora; o sinal depende da máquina e do modelo de cobrança.
- **Gasto real:** US$ 21,83 na AWS (faturamento em 05/12/2026; teto de US$ 50) e R$ 76,80 no GCP,
  coberto por créditos.

## Reproduzir a análise
```
make setup
.venv/bin/python analysis/stats.py results --out analysis/out   # tabelas e testes primários
.venv/bin/python analysis/paper_figs.py results --out paper/figs  # figuras do artigo
.venv/bin/python analysis/extra_figs.py results --out paper/figs  # capacidade por cenário e uso da GPU
```
Os arquivos grandes (`bench.json`, `*.jsonl`) estão comprimidos em `.gz`; a análise lê os dois
formatos. `results/_invalidas/` guarda execuções descartadas, com o motivo em `docs/DESVIOS.md`.
Os scripts que rodaram cada etapa na nuvem estão em `scripts/orquestracao/`.

## Pergunta

Como o orçamento de tokens por passo do vLLM e o lugar da segunda réplica (mesma região,
outro provedor perto, outro provedor longe, GPU nacional) mudam o TTFT, o ITL, a capacidade
sob SLO e o custo por mil pedidos, servindo o Qwen2.5-3B-Instruct em GPUs NVIDIA L4?

## Hipóteses

| ID | Hipótese | Comparação primária |
|---|---|---|
| H-lote | Orçamento de 512 tokens por passo (estilo Sarathi-Serve) reduz o ITL P99 em relação a 4096, com prompts longos | C0L → C1L |
| H-lat | Afastar a segunda réplica (mesmo par de provedores) aumenta o TTFT médio em menos de 20% | C2 → C3 |
| H-custo | Trocar o provedor da segunda réplica muda o custo por mil pedidos na capacidade sob SLO | C1b → C2 |

X = 20%, fixado antes do piloto (`docs/PREREGISTRO.md`). Comparações pareadas por
repetição (mesma semente), IC t da razão B/A em escala log, correção de Holm nas três
primárias; o resto é exploratório.

## Cenários

A conta AWS do projeto só permite a região us-east-2 (Ohio), então a variação de distância
é feita com o segundo provedor.

| ID | O que muda | Réplicas | Cliente |
|---|---|---|---|
| C0 | orçamento 4096 (baseline) | 1× L4 AWS us-east-2 | AWS us-east-2 |
| C1 | orçamento 512 | 1× L4 AWS us-east-2 | AWS us-east-2 |
| C0L / C1L | C0 e C1 com prompts longos (~2048 tokens) | mesma réplica | AWS us-east-2 |
| C1b | controle: 2 réplicas locais | 2× L4 AWS us-east-2, proxy round-robin | AWS us-east-2 |
| C2 | outro provedor, perto | L4 AWS us-east-2 + L4 GCP us-east4 | AWS us-east-2 |
| C3 | outro provedor, longe | L4 AWS us-east-2 + L4 GCP us-west1 | AWS us-east-2 |
| C4 | spot posicionada pelo SkyServe | 1 sob demanda + 1 spot | AWS us-east-2 |
| C5a/b | estudo de caso: GPU nacional × réplica nos EUA | L4 AWS us-east-2 × L40 Magalu Cloud BR-SE1 | GCP São Paulo |

O C5 muda provedor, GPU e região ao mesmo tempo; entra como estudo de caso descritivo.

## Pilha

vLLM 0.33.0 (V1, chunked prefill, prefix caching desligado), SkyPilot/SkyServe 0.14.3,
`vllm bench serve` com chegadas de Poisson sobre o ShareGPT, proxy round-robin próprio que
registra a réplica de cada pedido, análise em Python (pandas, SciPy, matplotlib).

## Estrutura

```
infra/      SkyPilot (réplica, cliente, serviço SkyServe), Magalu Cloud, roteiro de desligamento
proxy/      proxy round-robin com streaming
bench/      execução dos cenários e do piloto
mock/       servidor falso compatível com a API da OpenAI (ensaio sem custo)
analysis/   leitura dos resultados, estatística, custo, figuras
scripts/    ensaio local, vLLM real em CPU, checagem pré-nuvem, verificador de gasto,
            orquestração usada nas execuções reais
results/    dados brutos de todas as execuções (comprimidos)
paper/figs/ figuras do artigo
```

O código está na branch `feature/experimento-multicloud` até ser revisado; o passo a passo
de execução fica em `docs/EXECUCAO.md` nessa branch.
