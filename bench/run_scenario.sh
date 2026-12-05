#!/usr/bin/env bash
# Executa um cenário: (1 aquecimento + REPS repetições) x níveis de carga.
# As repetições ficam no laço de fora e os níveis no de dentro, para que uma variação
# lenta da rede (ou da nuvem) se espalhe por todos os níveis em vez de cair num só.
#
# Uso:  bench/run_scenario.sh <cenario> <base_url>
#   ex: bench/run_scenario.sh C1 http://54.1.2.3:8000
#
# Variáveis (com padrão):
#   CLIENT=vllm          vllm (vllm bench serve) | poisson (bench/poisson_client.py)
#   MODEL=Qwen/Qwen2.5-3B-Instruct
#   DATASET=data/ShareGPT_V3_unfiltered_cleaned_split.json
#   DATASET_NAME=sharegpt  sharegpt | random (carga longa da H-lote: prompts sintéticos do próprio
#     vllm bench; só com CLIENT=vllm). RANDOM_INPUT_LEN=2048 RANDOM_OUTPUT_LEN=128 RANDOM_RANGE_RATIO=0.1
#   LEVELS_FILE=bench/levels.env   (LEVELS="low=1 mid=2 high=3", SLOs)
#   LEVELS=...           sobrescreve o que está no arquivo
#   REPS=5  NUM_PROMPTS=500  WARMUP_PROMPTS=50  SEED=42  COOLDOWN=15
#   A repetição k usa a semente SEED+k (rep1 = 43, rep2 = 44…), igual em todos os cenários:
#   a rep k do C1 e a do C2 recebem os mesmos pedidos (comparação pareada). Aquecimento: SEED+1000.
#   REP_FROM=1           (grade) começa na rep REP_FROM, com a mesma semente; o aquecimento roda sempre.
#     Serve para refazer as repetições perdidas quando a réplica cai.
#   Uma repetição só fica status=ok com falhas <= 1% dos pedidos (limite do PREREGISTRO). Se uma falhar e o servidor não
#   responder mais, o cenário pára com código 3.
#   RESULTS_DIR=results
#   PROXY_LOG=           se setado, recorta o log do proxy para cada execução
#   MONITOR=none         local: roda bench/gpu_monitor.sh nesta máquina durante o cenário
#   PYTHON=python3
#   VLLM_BENCH="vllm bench serve"   comando do cliente vllm (local: "scripts/local_vllm.sh bench")
#   OPENAI_API_KEY       repassado ao cliente (vllm serve --api-key)
#
# MODE=grid (padrão): os níveis de LEVELS. MODE=bisect: capacidade sob SLO por bisseção, em cada
# repetição (mesma semente SEED+k da grade, pareada entre cenários). Sondas viram níveis cap01, cap02…
# e o resultado vai para <cenario>/capacity_bisect.csv. Critério: analysis/probe_check.py.
#   BIS_LO=  taxa que cumpre o SLO (do piloto)     BIS_HI=  taxa que não cumpre (do piloto)
#   BIS_TOL=0.05  pára quando HI/LO <= 1+TOL        BIS_MAX=8  máximo de sondas por repetição
#   BIS_PROMPTS=300  mínimo de pedidos por sonda    BIS_SECONDS=90  duração mínima da chegada por
#     sonda: n = max(BIS_PROMPTS, taxa x BIS_SECONDS), para a fila ter tempo de crescer se a taxa
#     passar da capacidade          BIS_CHECK_ENDS=1  na rep1, confirma LO e HI
#   BIS_CONFIRM_FAIL=1  sonda que falha é repetida (mesma taxa e semente); só conta como falha se
#     falhar de novo. O ITL P99 tem picos isolados que, sem isso, derrubam a bisseção (ensaio local).
#     (se HI cumprir, dobra HI até 2 vezes; se LO falhar, divide LO por 2 até 2 vezes)
set -euo pipefail

SCENARIO="${1:?uso: run_scenario.sh <cenario> <base_url>}"
BASE_URL="${2:?uso: run_scenario.sh <cenario> <base_url>}"
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"

LEVELS_FILE="${LEVELS_FILE:-$HERE/levels.env}"
# variáveis já definidas no ambiente têm prioridade sobre o arquivo
_O_LEVELS="${LEVELS:-}" _O_TTFT="${SLO_TTFT_MS:-}" _O_TPOT="${SLO_TPOT_MS:-}"
# shellcheck disable=SC1090
source "$LEVELS_FILE"
LEVELS="${_O_LEVELS:-$LEVELS}" SLO_TTFT_MS="${_O_TTFT:-${SLO_TTFT_MS:-}}" SLO_TPOT_MS="${_O_TPOT:-${SLO_TPOT_MS:-}}"

CLIENT="${CLIENT:-vllm}"
MODEL="${MODEL:-Qwen/Qwen2.5-3B-Instruct}"
DATASET="${DATASET:-$ROOT/data/ShareGPT_V3_unfiltered_cleaned_split.json}"
DATASET_NAME="${DATASET_NAME:-sharegpt}"
RANDOM_INPUT_LEN="${RANDOM_INPUT_LEN:-2048}" RANDOM_OUTPUT_LEN="${RANDOM_OUTPUT_LEN:-128}" RANDOM_RANGE_RATIO="${RANDOM_RANGE_RATIO:-0.1}"
REPS="${REPS:-5}"
NUM_PROMPTS="${NUM_PROMPTS:-500}"
WARMUP_PROMPTS="${WARMUP_PROMPTS:-50}"
SEED="${SEED:-42}"
COOLDOWN="${COOLDOWN:-15}"
RESULTS_DIR="${RESULTS_DIR:-$ROOT/results}"
PROXY_LOG="${PROXY_LOG:-}"
MONITOR="${MONITOR:-none}"
PYTHON="${PYTHON:-python3}"
read -r -a VLLM_BENCH_CMD <<< "${VLLM_BENCH:-vllm bench serve}"

now() { "$PYTHON" -c 'import time; print(f"{time.time():.3f}")'; }
log() { echo "[$(date '+%H:%M:%S')] [$SCENARIO] $*"; }

if [[ "$DATASET_NAME" == "random" ]]; then
  [[ "$CLIENT" == "vllm" ]] || { echo "DATASET_NAME=random só com CLIENT=vllm"; exit 1; }
else
  [[ -f "$DATASET" ]] || { echo "dataset não encontrado: $DATASET (rode bench/get_dataset.sh)"; exit 1; }
fi

SCEN_DIR="$RESULTS_DIR/$SCENARIO"
mkdir -p "$SCEN_DIR"

MON_PID=""
if [[ "$MONITOR" == "local" ]]; then
  "$HERE/gpu_monitor.sh" "$SCEN_DIR/gpu_$(hostname -s).csv" & MON_PID=$!
fi
cleanup() { [[ -n "$MON_PID" ]] && kill "$MON_PID" 2>/dev/null || true; }
trap cleanup EXIT

# espera o servidor responder antes de começar
for i in $(seq 1 60); do
  if curl -sf ${OPENAI_API_KEY:+-H "Authorization: Bearer $OPENAI_API_KEY"} "$BASE_URL/v1/models" >/dev/null; then break; fi
  [[ $i == 60 ]] && { log "servidor não respondeu em $BASE_URL"; exit 1; }
  sleep 5
done

bench() {  # bench <rate> <num_prompts> <dir> <seed>
  local rate="$1" n="$2" dir="$3" seed="$4"
  mkdir -p "$dir"
  if [[ "$CLIENT" == "vllm" ]]; then
    local goodput=()
    [[ -n "${SLO_TTFT_MS:-}" && -n "${SLO_TPOT_MS:-}" ]] && goodput=(--goodput "ttft:$SLO_TTFT_MS" "tpot:$SLO_TPOT_MS")
    local data=(--dataset-name sharegpt --dataset-path "$DATASET")
    [[ "$DATASET_NAME" == "random" ]] && data=(--dataset-name random --random-input-len "$RANDOM_INPUT_LEN" \
      --random-output-len "$RANDOM_OUTPUT_LEN" --random-range-ratio "$RANDOM_RANGE_RATIO")
    "${VLLM_BENCH_CMD[@]}" --backend vllm --base-url "$BASE_URL" --endpoint /v1/completions \
      --model "$MODEL" "${data[@]}" \
      --num-prompts "$n" --request-rate "$rate" --seed "$seed" --ignore-eos \
      --percentile-metrics ttft,tpot,itl,e2el --metric-percentiles 50,90,99 ${goodput[@]+"${goodput[@]}"} \
      --save-result --save-detailed --result-dir "$dir" --result-filename bench.json \
      > "$dir/client.log" 2>&1
  else
    "$PYTHON" "$HERE/poisson_client.py" --base-url "$BASE_URL" --model "$MODEL" \
      --dataset-path "$DATASET" --num-prompts "$n" --request-rate "$rate" --seed "$seed" \
      --result-dir "$dir" --result-filename bench.json > "$dir/client.log" 2>&1
  fi
}

run_one() {  # run_one <level> <rate> <rep> <num_prompts> <seed>
  local level="$1" rate="$2" rep="$3" n="$4" seed="$5"
  local dir="$SCEN_DIR/$level/$rep"
  local t0 t1 status=ok
  t0="$(now)"
  bench "$rate" "$n" "$dir" "$seed" || status=failed
  t1="$(now)"
  # o vllm bench sai com 0 mesmo quando os pedidos falham (ex.: réplica spot preemptada):
  # a repetição só vale com falhas <= 1% dos pedidos (mesmo limite do PREREGISTRO)
  local done_n
  done_n=$("$PYTHON" -c "import json,sys;print(json.load(open(sys.argv[1])).get('completed',0))" "$dir/bench.json" 2>/dev/null || echo 0)
  awk -v d="$done_n" -v n="$n" 'BEGIN{exit !(d >= 0.99*n)}' || status=failed
  cat > "$dir/meta.json" <<JSON
{"scenario": "$SCENARIO", "level": "$level", "rate": $rate, "rep": "$rep", "num_prompts": $n,
 "seed": $seed, "client": "$CLIENT", "model": "$MODEL", "base_url": "$BASE_URL",
 "dataset": "$DATASET_NAME", "random_input_len": $([[ "$DATASET_NAME" == random ]] && echo "$RANDOM_INPUT_LEN" || echo null),
 "t_start": $t0, "t_end": $t1, "status": "$status", "host": "$(hostname -s)",
 "git_commit": "$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo none)",
 "slo_ttft_ms": ${SLO_TTFT_MS:-null}, "slo_tpot_ms": ${SLO_TPOT_MS:-null}}
JSON
  if [[ -n "$PROXY_LOG" && -f "$PROXY_LOG" ]]; then
    "$PYTHON" "$HERE/slice_jsonl.py" "$PROXY_LOG" "$t0" "$t1" "$dir/proxy.jsonl" >/dev/null
  fi
  log "$level rate=$rate $rep -> $status (completed=$done_n/$n)"
  if [[ "$status" != ok ]] && ! curl -sf -m 10 ${OPENAI_API_KEY:+-H "Authorization: Bearer $OPENAI_API_KEY"} "$BASE_URL/v1/models" >/dev/null; then
    log "servidor não responde em $BASE_URL; parando o cenário (refazer a partir de $rep com REP_FROM)"
    exit 3
  fi
  sleep "$COOLDOWN"
}

fmul() { awk -v a="$1" -v b="$2" 'BEGIN{printf "%.4g", a*b}'; }
probe() {  # probe <nome> <rate> <rep> <seed> -> 0 cumpre, 1 não cumpre (sonda inválida conta como não)
  local name="$1" rate="$2" rep="$3" seed="$4" r n rc
  n=$(awk -v r="$rate" -v s="$BIS_SECONDS" -v m="$BIS_PROMPTS" 'BEGIN{x=int(r*s+0.999); print (x>m?x:m)}')
  run_one "$name" "$rate" "$rep" "$n" "$seed"
  r=$("$PYTHON" "$ROOT/analysis/probe_check.py" "$SCEN_DIR/$name/$rep") && rc=0 || rc=$?
  log "  sonda $name rate=$rate -> $r"
  echo "$r" > "$SCEN_DIR/$name/$rep/probe.json"
  if [[ $rc != 0 && "$BIS_CONFIRM_FAIL" == 1 ]]; then
    run_one "${name}b" "$rate" "$rep" "$n" "$seed"
    r=$("$PYTHON" "$ROOT/analysis/probe_check.py" "$SCEN_DIR/${name}b/$rep") && rc=0 || rc=$?
    log "  confirmação ${name}b rate=$rate -> $r"
    echo "$r" > "$SCEN_DIR/${name}b/$rep/probe.json"
    # a sonda original passa a valer o resultado da confirmação (a falha isolada fica registrada)
    "$PYTHON" -c "import json,sys;p=sys.argv[1];d=json.load(open(p));d['confirmed_fail']=(sys.argv[2]!='0');json.dump(d,open(p,'w'))" "$SCEN_DIR/$name/$rep/probe.json" "$rc"
  fi
  return $(( rc == 0 ? 0 : 1 ))
}

if [[ "${MODE:-grid}" == "bisect" ]]; then
  BIS_LO="${BIS_LO:?MODE=bisect precisa de BIS_LO (taxa que cumpre o SLO)}"
  BIS_HI="${BIS_HI:?MODE=bisect precisa de BIS_HI (taxa que não cumpre)}"
  BIS_TOL="${BIS_TOL:-0.05}"; BIS_MAX="${BIS_MAX:-8}"; BIS_PROMPTS="${BIS_PROMPTS:-300}"; BIS_SECONDS="${BIS_SECONDS:-90}"; BIS_CONFIRM_FAIL="${BIS_CONFIRM_FAIL:-1}"
  BIS_CHECK_ENDS="${BIS_CHECK_ENDS:-1}"
  [[ -n "${SLO_TPOT_MS:-}" ]] || { log "MODE=bisect precisa de SLO_TPOT_MS"; exit 1; }
  CSV="$SCEN_DIR/capacity_bisect.csv"
  [[ -f "$CSV" ]] || echo "scenario,rep,capacity_rps,lo,hi,probes,censored,monotonic,tol,bis_prompts" > "$CSV"
  log "bisseção: LO=$BIS_LO HI=$BIS_HI TOL=$BIS_TOL MAX=$BIS_MAX prompts/sonda=$BIS_PROMPTS"
  run_one "_warmup" "$BIS_LO" "warmup" "$WARMUP_PROMPTS" "$((SEED + 1000))"
  for k in $(seq 1 "$REPS"); do
    rep="rep$k"; seed=$((SEED + k)); lo="$BIS_LO"; hi="$BIS_HI"; n=0; censored=""; min_fail=""
    if [[ "$k" == 1 && "$BIS_CHECK_ENDS" == 1 ]]; then
      for t in 1 2 3; do  # HI precisa falhar
        n=$((n + 1)); if probe "$(printf 'cap%02d' $n)" "$hi" "$rep" "$seed"; then
          lo="$hi"; hi=$(fmul "$hi" 2); [[ $t == 3 ]] && censored="acima"; else min_fail="$hi"; break; fi
      done
      if [[ -z "$censored" ]]; then
        for t in 1 2 3; do  # LO precisa cumprir
          n=$((n + 1)); if probe "$(printf 'cap%02d' $n)" "$lo" "$rep" "$seed"; then break
          else min_fail="$lo"; hi="$lo"; lo=$(fmul "$lo" 0.5); [[ $t == 3 ]] && censored="abaixo"; fi
        done
      fi
      BIS_LO="$lo"; BIS_HI="$hi"   # as próximas repetições partem dos limites confirmados na rep1
    fi
    while [[ -z "$censored" && $n -lt $BIS_MAX ]] && awk -v l="$lo" -v h="$hi" -v t="$BIS_TOL" 'BEGIN{exit !(h/l > 1+t)}'; do
      mid=$(awk -v l="$lo" -v h="$hi" 'BEGIN{printf "%.4g", sqrt(l*h)}')   # meio geométrico
      n=$((n + 1))
      if probe "$(printf 'cap%02d' $n)" "$mid" "$rep" "$seed"; then lo="$mid"; else hi="$mid"; min_fail="$mid"; fi
    done
    # critério não monótono: alguma sonda falhou abaixo da capacidade final (ruído do ITL P99)
    mono=sim
    for f in "$SCEN_DIR"/cap*/"$rep"/probe.json; do
      [[ -f "$f" ]] || continue
      "$PYTHON" -c "import json,sys;d=json.load(open(sys.argv[1]));sys.exit(0 if (not d.get('meets') and d.get('confirmed_fail', True) and d.get('rate') is not None and float(d['rate'])<float(sys.argv[2])) else 1)" "$f" "$lo" && mono=nao
    done
    echo "$SCENARIO,$rep,$lo,$lo,$hi,$n,${censored:-nao},$mono,$BIS_TOL,$BIS_PROMPTS" >> "$CSV"
    log "$rep: capacidade = $lo req/s (entre $lo e $hi; $n sondas${censored:+; censurada $censored}; monótono=$mono)"
  done
  log "fim. capacidade por repetição em $CSV"
  exit 0
fi

log "níveis: $LEVELS | reps=$REPS | prompts=$NUM_PROMPTS | cliente=$CLIENT | url=$BASE_URL"
for rep in warmup $(seq -f "rep%g" "${REP_FROM:-1}" "$REPS"); do
  for lv in $LEVELS; do
    level="${lv%%=*}"; rate="${lv#*=}"
    if [[ "$rep" == "warmup" ]]; then
      # aquecimento: só no 1º nível, descartado na análise (pasta _warmup)
      [[ "$lv" == "${LEVELS%% *}" ]] || continue
      run_one "_warmup" "$rate" "warmup" "$WARMUP_PROMPTS" "$((SEED + 1000))"
    else
      run_one "$level" "$rate" "$rep" "$NUM_PROMPTS" "$((SEED + ${rep#rep}))"
    fi
  done
done
log "fim. resultados em $SCEN_DIR"
