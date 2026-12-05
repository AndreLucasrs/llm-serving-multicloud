#!/usr/bin/env bash
# Piloto no GCP us-east4: 1 réplica L4 SPOT (orçamento 512) + cliente na mesma região. Sempre derruba no fim.
# Desvio declarado: H-lote no GCP por falta de L4 sob demanda na AWS us-east-2 (conta proíbe spot).
set -uo pipefail
cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
export AWS_PROFILE=llm-serving-multicloud
set -a; source .env; set +a
SKY=.venv-sky/bin/sky; R=r-e4; CL=client-e4; Z=gcp/${REGION:-us-east4}
WD=0
down() { if [ "$WD" -gt 0 ]; then pkill -P $WD 2>/dev/null; kill $WD 2>/dev/null; fi
  echo "== $(date '+%H:%M') derrubando"; $SKY down $R $CL -y; $SKY status; scripts/creditos.sh depois-piloto-gcp; }
trap down EXIT
( sleep 10800 && { echo "== LIMITE 3h"; kill -TERM $$; } ) & WD=$!
scripts/creditos.sh antes-piloto-gcp
t0=$(date +%s)
echo "== $(date '+%H:%M') launch réplica spot em $Z"
$SKY launch -c $R infra/replica.yaml --infra $Z --env MAX_NUM_BATCHED_TOKENS=512 --use-spot --secret VLLM_API_KEY -y -d
rc=$?; echo "launch réplica rc=$rc em $(( $(date +%s) - t0 )) s"; [ $rc = 0 ] || exit 1
$SKY launch -c $CL infra/client.yaml --infra $Z -i 60 --down -y > ~/.t7-client-e4.log 2>&1; rc=$?
echo "launch cliente rc=$rc"; tail -3 ~/.t7-client-e4.log; [ $rc = 0 ] || exit 1
EP=$($SKY status --endpoint 8000 $R 2>/dev/null | tail -1); echo "endpoint $EP"
[[ "$EP" =~ ^[0-9.]+:[0-9]+$ ]] || { echo "sem endpoint"; exit 1; }
for i in $(seq 1 180); do curl -sf "http://$EP/health" >/dev/null && break; sleep 10; done
echo "cold start até /health: $(( $(date +%s) - t0 )) s"
curl -s -o /dev/null -w "sem chave: HTTP %{http_code}\n" "http://$EP/v1/models"
X="source ~/venv/bin/activate && cd ~/sky_workdir"
echo "== $(date '+%H:%M') varredura curta"
$SKY exec $CL --secret OPENAI_API_KEY="$VLLM_API_KEY" "$X && PILOT_NAME=pilot-gcp bench/pilot_sweep.sh http://$EP"
echo "varredura curta rc=$?"
echo "== $(date '+%H:%M') varredura longa"
$SKY exec $CL --secret OPENAI_API_KEY="$VLLM_API_KEY" "$X && PILOT_NAME=pilotL-gcp DATASET_NAME=random RATES='0.25 0.5 1 1.5 2 3' bench/pilot_sweep.sh http://$EP"
echo "varredura longa rc=$?"
echo "== $(date '+%H:%M') trazendo resultados"
mkdir -p results/pilot_meta
rsync -az $CL:~/sky_workdir/results/ results/
rsync -az $R:~/versions.txt results/pilot_meta/versions_$R.txt
rsync -az $R:~/gpu.csv results/pilot_meta/gpu_$R.csv
.venv/bin/python analysis/pilot.py results --scenario pilot-gcp
.venv/bin/python analysis/pilot.py results --scenario pilotL-gcp
echo "== $(date '+%H:%M') fim; total $(( $(date +%s) - t0 )) s"
