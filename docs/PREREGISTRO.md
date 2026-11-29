# Pré-registro das análises primárias

Fixado em 29/11/2026, **antes do piloto e de qualquer execução na nuvem**. Este arquivo e o
código que ele cita ficam congelados na tag Git `prereg-v1`. Qualquer mudança depois disso
entra no artigo como desvio do pré-registro, com o motivo.

## Unidade e pareamento

- 5 repetições por cenário, número fixado agora; não se acrescentam repetições depois de ver dados.
- A repetição k de todos os cenários usa a semente SEED+k (SEED = 42): os mesmos pedidos, nas
  mesmas chegadas de Poisson, em todos os cenários. As comparações são pareadas por repetição.
- Prefix caching desligado nas réplicas (`--disable-prefix-caching`).

## Comparações primárias (3)

Estatística: razão B/A pareada por repetição, em escala log; IC t de 95% da média do log;
valores-p corrigidos por Holm entre as três.

| Parte | A → B | Métrica | Nível | Teste | Sustenta se |
|---|---|---|---|---|---|
| H-lote | C0L → C1L (carga longa) | ITL P99 por execução | `mid` | diferença | IC da razão exclui 1 |
| H-lat | C2 → C3 | TTFT **médio** por execução | `mid` | não inferioridade, X = 20% | limite superior do IC da razão < 1,20 |
| H-custo | C1b → C2 | custo por mil pedidos na capacidade sob SLO da mesma repetição | capacidade | diferença | IC da razão exclui 1 |

- **X = 20%** é critério do autor, fixado antes de qualquer dado. Não é derivado do RTT nem
  do piloto, para a hipótese não ser decidida pela própria conta do RTT, e não há fonte
  verificada que o justifique como limiar de percepção.
- **TTFT médio, não P50:** com round-robin entre réplica perto e longe a distribuição é bimodal
  e a mediana cai na fronteira entre os modos. O TTFT de cada réplica é relatado à parte
  (o proxy registra o destino de cada pedido).
- **Carga longa (C0L, C1L):** prompts sintéticos do `vllm bench serve --dataset-name random`,
  2048 tokens de entrada (±10%) e 128 de saída, mesma réplica e sessão do C0/C1. Motivo: no
  ShareGPT o prompt mediano tem ~64 tokens e o orçamento de 512 quase nunca corta um prefill
  (teste local: 7 de 40 prompts acima de 512), então o efeito tenderia a nulo por construção.
  C0 → C1 no ShareGPT fica exploratória e mostra se o efeito aparece numa carga realista.
- **Nível `mid`:** 60% da capacidade de 1 réplica estimada no piloto (`analysis/pilot.py`).
  A taxa exata sai do piloto e é registrada em `bench/levels.env` antes do C0; para a carga
  longa, do piloto `pilotL` em `bench/levels-long.env`.

## Capacidade sob SLO

Bisseção por repetição (`MODE=bisect` em `bench/run_scenario.sh`): maior taxa de Poisson em que
ITL P99 ≤ SLO_TBT, atraso mediano de fila no último quarto dos pedidos ≤ 2 s (critério do
Sarathi-Serve, §5.1) e falhas ≤ 1%; tolerância HI/LO ≤ 1,05; sonda com ≥ 90 s de chegadas; falha
confirmada por segunda sonda. SLO_TBT = 5× o ITL P50 sem interferência, medido no piloto.

## Exploratório (sem correção, relatado como tal)

C0 → C1 (ShareGPT), C1 → C1b, C1b → C2 (latência), C1b → C3, C1b → C4, C5a → C5b, todas as outras métricas e
níveis, e os testes de Mann-Whitney.

## Código

`analysis/stats.py` (`PRIMARY`, `primary_tests`, `paired_ratio`, `holm`, `capacity`),
`analysis/probe_check.py`, `bench/run_scenario.sh`.
