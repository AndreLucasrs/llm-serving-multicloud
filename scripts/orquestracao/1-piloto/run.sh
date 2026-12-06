#!/usr/bin/env bash
# Piloto: 1 réplica L4 (orçamento 512) + cliente em aws/us-east-2. Sempre derruba no fim.
set -uo pipefail
cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
export AWS_PROFILE=llm-serving-multicloud
set -a; source .env; set +a
SKY=.venv-sky/bin/sky; R=r-use2; CL=client-use2
down() { if [ "$WD" -gt 0 ]; then pkill -P $WD 2>/dev/null; kill $WD 2>/dev/null; fi; echo "== $(date '+%H:%M') derrubando"; $SKY down $R $CL -y; $SKY status; scripts/creditos.sh depois-piloto; }
WD=0; trap down EXIT
( sleep 10800 && { echo "== LIMITE 3h"; kill -TERM $$; } ) & WD=$!
scripts/creditos.sh antes-piloto
t0=$(date +%s)
echo "== $(date '+%H:%M') launch réplica e cliente"
$SKY launch -c $R infra/replica.yaml --infra aws/us-east-2 --env MAX_NUM_BATCHED_TOKENS=512 --secret VLLM_API_KEY -y -d
rc=$?; echo "launch réplica rc=$rc em $(( $(date +%s) - t0 )) s"; [ $rc = 0 ] || exit 1
$SKY launch -c $CL infra/client.yaml --infra aws/us-east-2 -i 60 --down -y > ~/.t7-client-launch.log 2>&1; echo "launch cliente rc=$?"; tail -3 ~/.t7-client-launch.log
EP=$($SKY status --endpoint 8000 $R 2>/dev/null | tail -1); echo "endpoint $EP"
[[ "$EP" =~ ^[0-9.]+:[0-9]+$ ]] || { echo "sem endpoint"; exit 1; }
for i in $(seq 1 180); do curl -sf "http://$EP/health" >/dev/null && break; sleep 10; done
echo "cold start até /health: $(( $(date +%s) - t0 )) s"
curl -s -o /dev/null -w "sem chave: HTTP %{http_code}\n" "http://$EP/v1/models"
X="source ~/venv/bin/activate && cd ~/sky_workdir"
echo "== $(date '+%H:%M') varredura curta"
$SKY exec $CL --secret OPENAI_API_KEY="$VLLM_API_KEY" "$X && bench/pilot_sweep.sh http://$EP"
echo "== $(date '+%H:%M') varredura longa"
$SKY exec $CL --secret OPENAI_API_KEY="$VLLM_API_KEY" "$X && PILOT_NAME=pilotL DATASET_NAME=random RATES='0.25 0.5 1 1.5 2 3' bench/pilot_sweep.sh http://$EP"
echo "== $(date '+%H:%M') trazendo resultados"
mkdir -p results/pilot_meta
rsync -az $CL:~/sky_workdir/results/ results/
rsync -az $R:~/versions.txt results/pilot_meta/versions_$R.txt
rsync -az $R:~/gpu.csv results/pilot_meta/gpu_$R.csv
.venv/bin/python analysis/pilot.py results
.venv/bin/python analysis/pilot.py results --scenario pilotL
kill $WD 2>/dev/null
echo "== $(date '+%H:%M') fim; total $(( $(date +%s) - t0 )) s"
