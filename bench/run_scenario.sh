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
#   LEVELS_FILE=bench/levels.env   (LEVELS="low=1 mid=2 high=3", SLOs)
#   LEVELS=...           sobrescreve o que está no arquivo
#   REPS=5  NUM_PROMPTS=500  WARMUP_PROMPTS=50  SEED=42  COOLDOWN=15
#   A repetição k usa a semente SEED+k (rep1 = 43, rep2 = 44…), igual em todos os cenários:
#   a rep k do C1 e a do C2 recebem os mesmos pedidos (comparação pareada). Aquecimento: SEED+1000.
#   RESULTS_DIR=results
#   PROXY_LOG=           se setado, recorta o log do proxy para cada execução
#   MONITOR=none         local: roda bench/gpu_monitor.sh nesta máquina durante o cenário
#   PYTHON=python3
#   VLLM_BENCH="vllm bench serve"   comando do cliente vllm (local: "scripts/local_vllm.sh bench")
#   OPENAI_API_KEY       repassado ao cliente (vllm serve --api-key)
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

[[ -f "$DATASET" ]] || { echo "dataset não encontrado: $DATASET (rode bench/get_dataset.sh)"; exit 1; }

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
    "${VLLM_BENCH_CMD[@]}" --backend vllm --base-url "$BASE_URL" --endpoint /v1/completions \
      --model "$MODEL" --dataset-name sharegpt --dataset-path "$DATASET" \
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
  cat > "$dir/meta.json" <<JSON
{"scenario": "$SCENARIO", "level": "$level", "rate": $rate, "rep": "$rep", "num_prompts": $n,
 "seed": $seed, "client": "$CLIENT", "model": "$MODEL", "base_url": "$BASE_URL",
 "t_start": $t0, "t_end": $t1, "status": "$status", "host": "$(hostname -s)",
 "git_commit": "$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo none)",
 "slo_ttft_ms": ${SLO_TTFT_MS:-null}, "slo_tpot_ms": ${SLO_TPOT_MS:-null}}
JSON
  if [[ -n "$PROXY_LOG" && -f "$PROXY_LOG" ]]; then
    "$PYTHON" "$HERE/slice_jsonl.py" "$PROXY_LOG" "$t0" "$t1" "$dir/proxy.jsonl" >/dev/null
  fi
  log "$level rate=$rate $rep -> $status ($(tail -n 1 "$dir/client.log" 2>/dev/null | cut -c1-120))"
  sleep "$COOLDOWN"
}

log "níveis: $LEVELS | reps=$REPS | prompts=$NUM_PROMPTS | cliente=$CLIENT | url=$BASE_URL"
for rep in warmup $(seq -f "rep%g" 1 "$REPS"); do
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
