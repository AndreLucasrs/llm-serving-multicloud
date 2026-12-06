# Execução passo a passo

Cada cenário: 3 níveis de carga (Poisson) × 5 repetições × 500 pedidos do ShareGPT, mais 1
execução de aquecimento descartada. A repetição k de todos os cenários usa a semente SEED+k
(comparação pareada).

## 1. Ensaio local (custo zero)

```bash
make setup     # .venv com uv
make test
make dryrun    # ~2,5 min: cenários falsos em paralelo -> .dryrun/{results,analysis,figs}
```

O ensaio sobe servidores falsos e proxies, roda `run_scenario.sh` com o cliente de reserva e
gera tabelas, testes e gráficos. Os números são inventados; o que se valida é o caminho
cliente → proxy → servidor → JSON → análise → gráfico.

### 1b. Teste local com o vLLM real (CPU, sem custo)

Mesma versão do vLLM da nuvem (imagem `vllm/vllm-openai-cpu:v0.33.0-arm64`), modelo
Qwen2.5-0.5B. Valida flags, o JSON real do `vllm bench serve` e a decomposição do TTFT.
Os números são de CPU e não entram no artigo como resultado.

```bash
scripts/local_vllm.sh up loc 8001 512          # réplica real (orçamento 512)
# caminho "remoto": relé TCP com 35 ms em cada sentido (+70 ms de RTT) na frente da mesma réplica
IP=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' t7-loc)
docker run -d --name t7-relay --label tema7=1 -p 8002:8000 --cap-add NET_ADMIN alpine:3.20 \
  sh -c "apk add -q socat iproute2 && tc qdisc add dev eth0 root netem delay 35ms && socat TCP-LISTEN:8000,fork,reuseaddr TCP:$IP:8000"
.venv/bin/python proxy/rr_proxy.py --host 0.0.0.0 --port 9000 --log .localtest/proxy.jsonl \
  --upstream local=http://127.0.0.1:8001 --upstream remote=http://127.0.0.1:8002 &
source .env; OPENAI_API_KEY=$VLLM_API_KEY PYTHON=.venv/bin/python CLIENT=vllm \
  VLLM_BENCH="scripts/local_vllm.sh bench" MODEL=Qwen/Qwen2.5-0.5B-Instruct \
  DATASET=data/synthetic_sharegpt.json RESULTS_DIR=.localtest/results REPS=2 NUM_PROMPTS=30 \
  LEVELS="low=0.5" PROXY_LOG=.localtest/proxy.jsonl bench/run_scenario.sh L-c2 http://127.0.0.1:9000
scripts/local_vllm.sh down all
```

Duas réplicas reais lado a lado precisam de ~10 GB no Docker Desktop.

As réplicas rodam com `--enable-per-request-metrics`: o servidor devolve a fila e o TTFT dele
em cada pedido, e a análise calcula `net_overhead` = TTFT do cliente − fila − TTFT do servidor,
atribuído a cada réplica pelo log do proxy. Essa parcela inclui a rede **e** o frontend HTTP;
o piloto mede a linha de base com cliente e réplica na mesma região.

## 2. Nuvem: preparação (uma vez)

```bash
uv venv .venv-sky && uv pip install --python .venv-sky/bin/python "skypilot[aws,gcp]==0.14.3" "botocore[crt]"
aws login --profile llm-serving-multicloud          # conta AWS: só us-east-2
gcloud auth login && gcloud auth application-default login
export AWS_PROFILE=llm-serving-multicloud
echo "VLLM_API_KEY=$(openssl rand -hex 16)" > .env  # .env está no .gitignore
scripts/preflight.sh                                # credenciais, cotas, orçamento, sky check (só lê)
scripts/creditos.sh antes-<sessao>                  # saldo de créditos antes e depois de cada sessão
```

`.sky.yaml` prende os controladores do SkyPilot em aws/us-east-2. A porta 8000 das réplicas
fica aberta (0.0.0.0/0), mas o vLLM exige a API key em `/v1/*`.

## 3. Piloto (1 réplica us-east-2)

```bash
time sky launch -c r-use2 infra/replica.yaml --infra aws/us-east-2 \
     --env MAX_NUM_BATCHED_TOKENS=512 --secret VLLM_API_KEY -y        # anotar o cold start
sky launch -c client-use2 infra/client.yaml --infra aws/us-east-2 -y
EP=$(sky status --endpoint 8000 r-use2)

sky exec client-use2 --secret OPENAI_API_KEY="$VLLM_API_KEY" \
  "source ~/venv/bin/activate && cd ~/sky_workdir && bench/pilot_sweep.sh http://$EP"
rsync -avz client-use2:~/sky_workdir/results/ results/
python analysis/pilot.py results          # sugere LEVELS, SLO_TTFT_MS e SLO_TPOT_MS
```

Copiar a sugestão para `bench/levels.env` e fazer commit **antes** do C0. Repetir para a carga
longa da H-lote (C0L/C1L):

```bash
sky exec client-use2 --secret OPENAI_API_KEY="$VLLM_API_KEY" \
  "source ~/venv/bin/activate && cd ~/sky_workdir && PILOT_NAME=pilotL DATASET_NAME=random RATES='0.25 0.5 1 1.5 2 3' bench/pilot_sweep.sh http://$EP"
python analysis/pilot.py results --scenario pilotL    # -> bench/levels-long.env
``` Medir o RTT do
cliente até cada região do GCP pelo tempo de conexão TCP (o ICMP costuma estar bloqueado):

```bash
sky exec client-use2 "for i in \$(seq 10); do curl -so /dev/null -w '%{time_connect}\n' http://<ip-gcp>:8000/health; done"
python analysis/pilot.py results --rtt-ms <rtt medido>
```

Se `vllm bench serve` não rodar na VM sem GPU, use `CLIENT=poisson` em **todos** os cenários.

## 4. Cenários

Em todos: `sky exec client-… --secret OPENAI_API_KEY="$VLLM_API_KEY" "source ~/venv/bin/activate && cd ~/sky_workdir && <comando>"`.

| Cenário | Subir | Comando no cliente |
|---|---|---|
| C0 | `sky launch -c r-use2 infra/replica.yaml --infra aws/us-east-2 --env MAX_NUM_BATCHED_TOKENS=4096 --secret VLLM_API_KEY -y` | `bench/run_scenario.sh C0 http://$EP` |
| C1 | mesma VM: `sky cancel r-use2 -a -y` e o mesmo `sky launch` com `MAX_NUM_BATCHED_TOKENS=512` | `bench/run_scenario.sh C1 http://$EP` |
| C0L / C1L | mesma réplica do C0 / C1, logo depois | `LEVELS_FILE=bench/levels-long.env bench/run_scenario.sh C0L http://$EP` (e `C1L`) |
| C1b | + `sky launch -c r-use2b infra/replica.yaml --infra aws/us-east-2 --secret VLLM_API_KEY -y` | `nohup python proxy/rr_proxy.py --port 9000 --log results/proxy_C1b.jsonl --upstream local=http://$EP --upstream remote=http://$EP_B &` e `PROXY_LOG=results/proxy_C1b.jsonl bench/run_scenario.sh C1b http://127.0.0.1:9000` |
| C2 | troque a 2ª: `sky launch -c r-gcp-e4 infra/replica.yaml --infra gcp/us-east4 --secret VLLM_API_KEY -y` | igual ao C1b, com `remote=http://$EP_E4` e `C2` |
| C3 | troque a 2ª: `sky launch -c r-gcp-w4 infra/replica.yaml --infra gcp/us-west4 --secret VLLM_API_KEY -y` (plano: us-west1; D9) | igual ao C1b, com `remote=http://$EP_W4` e `C3` |
| C4 | `sky serve up -n c4 infra/service-c4.yaml --secret VLLM_API_KEY -y` | `bench/run_scenario.sh C4 http://$(sky serve status c4 --endpoint)` |
| C5a | cliente `sky launch -c client-sae1 infra/client.yaml --infra gcp/southamerica-east1 -y` + réplica C1 | `bench/run_scenario.sh C5a http://$EP` |
| C5b | `infra/magalu/create_vm.sh` (ler o cabeçalho) | `bench/run_scenario.sh C5b http://<ip-magalu>:8000` |

Nos cenários com 2 réplicas, acrescentar um nível acima da capacidade de 1 réplica (o
`pilot.py` sugere `over=…`), rodando-o também no C1.

### Capacidade sob SLO por bisseção (C0, C1, C1b, C2, C3)

Depois da grade, no mesmo cenário e com a mesma réplica no ar:

```bash
MODE=bisect BIS_LO=<taxa que cumpre> BIS_HI=<taxa que não cumpre> bench/run_scenario.sh C1 http://$EP
```

`BIS_LO`/`BIS_HI` saem do piloto (para 2 réplicas, `BIS_HI` ≈ 2,5× a capacidade de 1). Cada
repetição k usa a semente SEED+k e busca a maior taxa que cumpre o critério do Sarathi-Serve
(ITL P99 ≤ SLO, atraso mediano de fila ≤ 2 s no último quarto dos pedidos, falhas ≤ 1%) até
HI/LO ≤ 1,05. Toda sonda que falha é repetida e só conta se falhar de novo. Resultado em
`results/<cenário>/capacity_bisect.csv`, com as colunas `censored` e `monotonic`; a análise usa
a bisseção no lugar da grade e calcula o custo por mil pedidos na capacidade de cada repetição.

Estimativa (não medida): sonda de ~90 s de chegada + esvaziamento + 15 s de pausa ≈ 2 min;
5 a 8 sondas por repetição; ~1 h por cenário com 5 repetições.

Ao fim de cada dia: `infra/SHUTDOWN.md` e `scripts/creditos.sh depois-<sessao>`.

## 5. Análise

```bash
make analyze            # analysis/out/: runs, summary, capacity, comparisons, primary_tests, hypothesis
make figures LEVEL=mid  # paper/figs/
make cost
```

**Estatística:** IC t de 95% como intervalo principal (bootstrap como secundário); três
comparações primárias pareadas (razão B/A em log, Holm); Mann-Whitney só exploratório.

**Custo:** custo/h dos recursos de serviço (`analysis/prices.csv` × `analysis/scenario_resources.csv`)
÷ pedidos atendidos por hora × 1000, à mesma carga e na capacidade sob SLO. **Os preços em
`prices.csv` são estimativas a confirmar na véspera.**
