# Desvios do pré-registro e do plano de execução

`docs/PREREGISTRO.md` está congelado na tag `prereg-v1` (29/11/2026). Cada mudança posterior
fica registrada aqui, com data e motivo, e entra no artigo.

| # | Data | O que mudou | Motivo | Efeito esperado |
|---|---|---|---|---|
| D1 | 02/12/2026 | Piloto rodado no **GCP us-west1** (1× L4, g2-standard-4, **spot**), cliente na mesma região; o plano previa AWS us-east-2 sob demanda. | AWS us-east-2 sem capacidade de g6.xlarge sob demanda nas 3 zonas (dezenas de tentativas em 01–02/12); a conta AWS proíbe instâncias spot (política da organização). | Mesma GPU, mesmo vLLM e mesmos parâmetros; a rede cliente–réplica difere da prevista. Níveis e SLO valem para a L4. |
| D2 | 02/12/2026 | Capacidade de 1 réplica (ShareGPT) fixada em ~5 req/s combinando duas varreduras (0,5–8 req/s com 200 pedidos e 8–32 req/s com 500), e não pela saída automática do `pilot.py`. | Com 200 pedidos a fila não chegou a crescer até 8 req/s; na segunda varredura o `pilot.py` usa a menor taxa (8 req/s, já saturada) como linha de base e superestima capacidade e SLO. | Níveis 1,5/3,0/4,5 req/s e `over`=8; SLO de TTFT 405 ms e de TPOT 132 ms (5× os valores em 0,5 req/s). |
| D3 | 02/12/2026 | H-lote (C0, C1, C0L, C1L) passa a rodar no GCP (L4 spot), com o mesmo pareamento por repetição. | Mesmo motivo de D1. | A comparação C0L→C1L continua dentro do mesmo provedor e da mesma máquina. Repetição interrompida por preempção é refeita inteira. |
| D4 | 01/12/2026 | C4 (réplica spot via SkyServe na AWS) não pode rodar como desenhado. | A conta AWS nega `RunInstances` com mercado spot (política da organização). | **Redesenhado em 03/12/2026:** mesmo `infra/service-c4.yaml` (SkyServe, 1 sob demanda + 1 spot). Como a AWS nega spot, a réplica spot cai no GCP e a sob demanda fica na AWS us-east-2; o C4 passa a ser multinuvem. Onde cada réplica caiu fica em `results/C4/serve_status_*.txt`. C4 continua exploratório. |
| D5 | 02/12/2026 | Na H-lote longa (C0L/C1L), as repetições passam a ser intercaladas na mesma VM: para cada rep k roda C0L (orçamento 4096) e C1L (512), em ordem alternada (ímpar C0L→C1L, par C1L→C0L), reiniciando o vLLM entre eles. O plano previa o bloco C0L inteiro e depois o C1L. | Na 1ª tentativa (02/12) a réplica spot foi preemptada no meio do C0L (mid/rep3), e o relaunch não achou L4 na região: o C1L não rodou e o par ficaria em VMs diferentes. As reps 1–2 já feitas foram arquivadas sem uso (`results/_invalidas/`). | Cada par rep k fica na mesma máquina, e a ordem alternada espalha a deriva entre os dois orçamentos. Uma preempção perde no máximo um passo, que é refeito inteiro (aquecimento + 3 níveis). Pares de reps diferentes podem cair em VMs diferentes; a análise pareada usa a diferença dentro de cada rep. |
| D6 | 02/12/2026 | C5a/C5b (estudo de caso: L40 da Magalu Cloud × L4 da AWS) retirado. | O catálogo da conta Magalu (br-se1 e br-ne1) não oferece nenhum tipo de máquina com GPU; decisão do autor. | C5 era descritivo e não entra em nenhuma hipótese primária. Sai do artigo como cenário; a falta de GPU na nuvem nacional entra em limitações. |
| D7 | 03/12/2026 | Em C2 e C3 a réplica do GCP tenta primeiro sob demanda e, sem capacidade, sobe **spot** (us-east4 no C2, us-west1 no C3). O modo usado em cada cenário fica registrado. O custo por mil pedidos continua calculado com o preço sob demanda de `analysis/prices.csv`. | Desde 01/12 o GCP não tem L4 sob demanda nessas regiões (stockout), e a cota de GPU do projeto é 1. | A latência medida não depende do modelo de cobrança. Uma preempção derruba a fase, e a repetição é refeita inteira (como em D3). |
| D8 | 03/12/2026 | Teto de gasto AWS de **US$50**, com guardrail automático (`scripts/aws_gasto.py`): nada novo é lançado a partir de US$42 e tudo é derrubado a partir de US$46. O limite do AWS Settings ficou sem as proteções antecipadas. | A proteção "Stop new resource launches" bloqueia por previsão de gasto e barrou todos os lançamentos com o limite de US$40. | Orçamento total segue dentro da proposta (~US$49). |

## D9 — Região GCP alternativa em C2/C3 (03/12/2026, autorizado pelo André)

Sem L4 no GCP em us-west1 (C3) e us-east4 (C2) durante a tarde de 03/12, o André autorizou outra região.
C3 (réplica distante) aceita us-west1 ou us-west4; C2 (réplica próxima) aceita us-east4, us-east1 ou us-central1,
nessa ordem de preferência. A região usada fica em `reg_<cenário>.txt` e o RTT medido em `rtt_C3_<região>.txt`;
todas as reps de um cenário ficam na mesma região. A réplica AWS continua em us-east-2: a política da
organização nega qualquer outra região (testado em us-east-1, us-west-2 e ca-central-1).

## D10 — g6.2xlarge como reserva da réplica AWS em C2/C3 (04/12/2026, autorizado pelo André)

Sem capacidade de g6.xlarge em us-east-2 (3 zonas, 30 tentativas em 03/12), a réplica AWS de C2 e C3 passa a
aceitar g6.2xlarge: mesma GPU L4 (24 GB), 8 vCPU e 32 GB em vez de 4 vCPU e 16 GB, US$0,978/h em vez de US$0,805/h.
O tipo usado fica em `aws_type_<cluster>_<cenário>.txt`. O custo por 1k requisições (H-custo) usa o preço do tipo
efetivamente usado. A GPU é a mesma, mas a CPU e a memória a mais podem mexer um pouco na latência de
tokenização e escalonamento; isso será citado como ameaça à validade. O C1b continua só com g6.xlarge,
porque a cota de 8 vCPU G não comporta duas g6.2xlarge.

## D11 — C2 grid executado duas vezes; bisseção do C2 refeita (04/12/2026)

Bug no orquestrador: a função que sobe a réplica GCP reutilizava a variável `mode` de quem a chamou (escopo
dinâmico do bash). Por isso, depois da preempção da spot às 04:01, a refação da bisseção do C2 rodou o grid de novo
(04:25–05:40, nova VM GCP em us-east4, 5 reps × 4 níveis, todas válidas). Os arquivos sobrescreveram os do
primeiro grid (02:29–03:44). Fica valendo o segundo grid. As médias de TTFT do primeiro diferiam menos de 1%.
A bisseção parcial e preemptada está em `results/_invalidas/C2-bisect-*`. O bug foi corrigido
(`local mode`) e a bisseção do C2 foi refeita em seguida. Os grids de C3 e C2 não dependiam dessa variável
(REP_FROM padrão = 1), então continuam válidos.

## D12 — C4: atraso de prontidão do SkyServe (04/12)
A 1ª tentativa do C4 (04/12 11:49–12:50) não mediu nada: `initial_delay_seconds: 300` em `infra/service-c4.yaml` é menor que o setup da réplica (instalar vLLM + baixar o modelo), e as duas réplicas que subiram ficaram `FAILED_INITIAL_DELAY`. As réplicas spot no GCP também falharam pela cota global `GPUS_ALL_REGIONS = 1` (a réplica sob demanda caiu no GCP após falta de g6.xlarge na AWS e ocupou a única GPU). Correção: `initial_delay_seconds: 1800` e espera de até 60 min pelo serviço pronto. Onde cada réplica cair (AWS/GCP, spot/sob demanda) é registrado em `results/C4/serve_status_*.txt`; o C4 continua exploratório.

## D13 — C4 não executado por falta de capacidade (04/12)
Três tentativas do C4 em 04/12 (11:49, 12:59 e 14:23), cada uma esperando até 60–80 min, não conseguiram 2 réplicas L4 prontas ao mesmo tempo. Na última, o SkyServe tentou 20 réplicas spot (AWS us-east-2 e GCP us-east4/us-west1), todas encerradas por falha de disponibilidade spot, e a réplica sob demanda só foi alocada (GCP us-east4) após ~80 min. Evidência: `results/C4/_falhas/controller_1545.log` e `status_1545.txt`. Nenhuma medição de latência ou custo do C4 foi feita; o C4 aparece no artigo como não executado, e a dificuldade de obter L4 spot é relatada como observação qualitativa, não como resultado medido.
Atualização (05/12 00:16): a pedido do André, o C4 seguiu tentando de 04/12 16:11 a 23:55 (mais 5 tentativas: 16:11, 17:55, 19:56, 21:41, 23:25), todas sem 2 réplicas prontas em 60 min. O vigia de gasto derrubou tudo às 23:55 quando a estimativa conservadora (Cost Explorer + registro local, somados) chegou a US$47,73, e o guardrail bloqueou novas tentativas. Total: 8 tentativas do C4 sem medição.

## D14 — Comparações exploratórias C0→C1 (ShareGPT) e C1→C1b não executadas (05/12, registro)
O pré-registro listava C0→C1 no ShareGPT e C1→C1b como exploratórias. C0 e C1 (uma réplica, ShareGPT) não foram executados: a H-lote foi feita só com a carga longa (C0L/C1L, D3/D5) e o tempo de GPU foi para C1b, C2 e C3. Sem C1, a comparação de 1 para 2 réplicas também não existe. A capacidade de uma réplica citada no artigo vem só do piloto (GCP, critério de vazão, D1), não de uma bisseção comparável.
