# Desvios do pré-registro e do plano de execução

`docs/PREREGISTRO.md` está congelado na tag `prereg-v1` (29/11/2026). Cada mudança posterior
fica registrada aqui, com data e motivo, e entra no artigo.

| # | Data | O que mudou | Motivo | Efeito esperado |
|---|---|---|---|---|
| D1 | 02/12/2026 | Piloto rodado no **GCP us-west1** (1× L4, g2-standard-4, **spot**), cliente na mesma região; o plano previa AWS us-east-2 sob demanda. | AWS us-east-2 sem capacidade de g6.xlarge sob demanda nas 3 zonas (dezenas de tentativas em 01–02/12); a conta AWS proíbe instâncias spot (política da organização). | Mesma GPU, mesmo vLLM e mesmos parâmetros; a rede cliente–réplica difere da prevista. Níveis e SLO valem para a L4. |
| D2 | 02/12/2026 | Capacidade de 1 réplica (ShareGPT) fixada em ~5 req/s combinando duas varreduras (0,5–8 req/s com 200 pedidos e 8–32 req/s com 500), e não pela saída automática do `pilot.py`. | Com 200 pedidos a fila não chegou a crescer até 8 req/s; na segunda varredura o `pilot.py` usa a menor taxa (8 req/s, já saturada) como linha de base e superestima capacidade e SLO. | Níveis 1,5/3,0/4,5 req/s e `over`=8; SLO de TTFT 405 ms e de TPOT 132 ms (5× os valores em 0,5 req/s). |
| D3 | 02/12/2026 | H-lote (C0, C1, C0L, C1L) passa a rodar no GCP (L4 spot), com o mesmo pareamento por repetição. | Mesmo motivo de D1. | A comparação C0L→C1L continua dentro do mesmo provedor e da mesma máquina. Repetição interrompida por preempção é refeita inteira. |
| D4 | 01/12/2026 | C4 (réplica spot via SkyServe na AWS) não pode rodar como desenhado. | A conta AWS nega `RunInstances` com mercado spot (política da organização). | Em aberto: retirar o C4 ou redesenhá-lo; decisão a registrar aqui. C4 é exploratório. |
