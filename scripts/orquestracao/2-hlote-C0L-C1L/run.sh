#!/usr/bin/env bash
# H-lote no GCP (desvio D3): 1 réplica L4 spot + cliente na mesma região.
# C0L (orçamento 4096, bloco inteiro) -> reinicia vLLM com 512 -> C1L (bloco inteiro). Sempre derruba no fim.
set -uo pipefail
cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
export AWS_PROFILE=llm-serving-multicloud
set -a; source .env; set +a
SKY=.venv-sky/bin/sky; R=r-hl; CL=client-hl; Z=gcp/${REGION:-us-west1}
WD=0
down() { if [ "$WD" -gt 0 ]; then pkill -P $WD 2>/dev/null; kill $WD 2>/dev/null; fi
  echo "== $(date '+%H:%M') derrubando"; $SKY down $R $CL -y; $SKY status; scripts/creditos.sh depois-hlote; }
trap down EXIT
( sleep 21600 && { echo "== LIMITE 6h"; kill -TERM $$; } ) & WD=$!
scripts/creditos.sh antes-hlote
t0=$(date +%s)
X="source ~/venv/bin/activate && cd ~/sky_workdir"

up_replica() {  # $1 = orçamento
  $SKY launch -c $R infra/replica.yaml --infra $Z --env MAX_NUM_BATCHED_TOKENS=$1 --use-spot --secret VLLM_API_KEY -y -d
}
wait_health() {
  EP=$($SKY status --endpoint 8000 $R 2>/dev/null | tail -1); echo "endpoint $EP"
  [[ "$EP" =~ ^[0-9.]+:[0-9]+$ ]] || { echo "sem endpoint"; exit 1; }
  sleep 20
  for i in $(seq 1 180); do curl -sf "http://$EP/health" >/dev/null && break; sleep 10; done
  curl -sf "http://$EP/health" >/dev/null || { echo "réplica não respondeu"; exit 1; }
  echo "pronto em $(( $(date +%s) - t0 )) s desde o início"
}
run_scen() {  # $1 = cenário
  echo "== $(date '+%H:%M') $1"
  $SKY exec $CL --secret OPENAI_API_KEY="$VLLM_API_KEY" "$X && LEVELS_FILE=bench/levels-long.env bench/run_scenario.sh $1 http://$EP"
  rc=$?; echo "$1 rc=$rc"
  mkdir -p results/$1
  rsync -az $CL:~/sky_workdir/results/$1/ results/$1/
  rsync -az $R:~/gpu.csv results/$1/gpu_$R.csv
  rsync -az $R:~/versions.txt results/$1/versions_$R.txt
  $SKY logs $R --no-follow 2>/dev/null | grep -m2 -oE "max_num_batched_tokens=[0-9]+" > results/$1/budget_$R.txt
  echo "orçamento visto no log: $(cat results/$1/budget_$R.txt | tr '\n' ' ')"
  [ $rc = 0 ] || exit 1
}

echo "== $(date '+%H:%M') launch réplica spot (4096) em $Z"
up_replica 4096; rc=$?; echo "launch réplica rc=$rc em $(( $(date +%s) - t0 )) s"; [ $rc = 0 ] || exit 1
$SKY launch -c $CL infra/client.yaml --infra $Z -i 60 --down -y > ~/.t7-client-hl.log 2>&1; rc=$?
echo "launch cliente rc=$rc"; [ $rc = 0 ] || { tail -5 ~/.t7-client-hl.log; exit 1; }
wait_health
run_scen C0L

echo "== $(date '+%H:%M') reinicia vLLM com orçamento 512 (mesma VM)"
$SKY cancel $R -a -y
up_replica 512; rc=$?; echo "relaunch rc=$rc"; [ $rc = 0 ] || exit 1
wait_health
run_scen C1L

kill $WD 2>/dev/null
echo "== $(date '+%H:%M') fim; total $(( $(date +%s) - t0 )) s"
