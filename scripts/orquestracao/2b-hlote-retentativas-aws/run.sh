#!/usr/bin/env bash
# C0/C1 (ShareGPT) intercalados na AWS us-east-2, sob demanda, mesmo esquema do D5.
# com ordem alternada (ímpar: C0L→C1L; par: C1L→C0L), assim o vLLM reinicia uma vez por rep.
# Retoma do passo em $S/next.txt. Sempre derruba no fim.
set -uo pipefail
S=$(cd "$(dirname "$0")" && pwd)
cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
export AWS_PROFILE=llm-serving-multicloud
set -a; source .env; set +a
SKY=.venv-sky/bin/sky; R=r-c01; CL=client-c01; Z=aws/us-east-2
STEPS=(1:C0 1:C1 2:C1 2:C0 3:C0 3:C1 4:C1 4:C0 5:C0 5:C1)
I=$(cat "$S/next.txt" 2>/dev/null || echo 0)
WD=0; CUR=""
down() { if [ "$WD" -gt 0 ]; then pkill -P $WD 2>/dev/null; kill $WD 2>/dev/null; fi
  echo "== $(date '+%H:%M') derrubando"; $SKY down $R $CL -y; $SKY status; scripts/creditos.sh depois-c01aws; }
trap down EXIT
( sleep 36000 && { echo "== LIMITE 10h"; kill -TERM $$; } ) & WD=$!
t0=$(date +%s)
X="source ~/venv/bin/activate && cd ~/sky_workdir"
budget() { [ "$1" = C0 ] && echo 4096 || echo 512; }

up_replica() {
  $SKY launch -c $R infra/replica.yaml --infra $Z --env MAX_NUM_BATCHED_TOKENS=$1 --secret VLLM_API_KEY -y -d
}
wait_health() {
  EP=$($SKY status --endpoint 8000 $R 2>/dev/null | tail -1); echo "endpoint $EP"
  [[ "$EP" =~ ^[0-9.]+:[0-9]+$ ]] || { echo "sem endpoint"; exit 1; }
  sleep 20
  for i in $(seq 1 180); do curl -sf "http://$EP/health" >/dev/null && break; sleep 10; done
  curl -sf "http://$EP/health" >/dev/null || { echo "réplica não respondeu"; exit 1; }
  echo "pronto em $(( $(date +%s) - t0 )) s desde o início"
}
fetch_replica() {  # $1 = cenário; gpu.csv acumula entre reinícios (filtrar por t_start/t_end)
  rsync -az $R:~/gpu.csv results/$1/gpu_$R.csv || echo "AVISO: sem gpu.csv"
  rsync -az $R:~/versions.txt results/$1/versions_$R.txt || echo "AVISO: sem versions"
}
switch_to() {  # $1 = orçamento
  [ "$CUR" = "$1" ] && return 0
  echo "== $(date '+%H:%M') vLLM com orçamento $1"
  if [ -n "$CUR" ]; then $SKY cancel $R -a -y || exit 1; fi
  up_replica $1; rc=$?; echo "launch réplica($1) rc=$rc"; [ $rc = 0 ] || exit 1
  wait_health
  b=$($SKY logs $R --no-follow 2>/dev/null | grep -m1 -oE "max_num_batched_tokens=[0-9]+")
  echo "orçamento visto no log: $b"
  if [ -z "$b" ]; then echo "AVISO: orçamento não achado no log"
  elif [ "$b" != "max_num_batched_tokens=$1" ]; then echo "orçamento errado no vLLM"; exit 1; fi
  CUR=$1
}

echo "== $(date '+%H:%M') início no passo $I (${STEPS[$I]}) em $Z"
first=${STEPS[$I]#*:}
switch_to $(budget $first)
$SKY launch -c $CL infra/client.yaml --infra $Z -i 60 --down -y > ~/.t7-client-c01.log 2>&1; rc=$?
echo "launch cliente rc=$rc"; [ $rc = 0 ] || { tail -5 ~/.t7-client-c01.log; exit 1; }

while [ $I -lt ${#STEPS[@]} ]; do
  k=${STEPS[$I]%%:*}; sc=${STEPS[$I]#*:}
  switch_to $(budget $sc)
  echo "== $(date '+%H:%M') passo $I: $sc rep$k"
  $SKY exec $CL --secret OPENAI_API_KEY="$VLLM_API_KEY" \
    "$X && LEVELS_FILE=bench/levels.env REP_FROM=$k REPS=$k bench/run_scenario.sh $sc http://$EP"
  rc=$?; echo "$sc rep$k rc=$rc"
  mkdir -p results/$sc
  rsync -az $CL:~/sky_workdir/results/$sc/ results/$sc/
  fetch_replica $sc
  echo "rep$k=$CUR $(date -u +%FT%TZ)" >> results/$sc/budget_$R.txt
  [ $rc = 0 ] || { echo "passo $I falhou; retomar em $I"; exit 1; }
  I=$((I + 1)); echo $I > "$S/next.txt"
done

kill $WD 2>/dev/null
echo "== $(date '+%H:%M') fim; total $(( $(date +%s) - t0 )) s"
