#!/usr/bin/env bash
# L10 — Ensaio completo local (Gate G1): cliente -> proxy -> servidores falsos -> JSON -> análise -> gráficos.
# Custo zero. Os números são de mentira; o que se valida é o pipeline.
#
# Cada cenário vira uma configuração do servidor falso:
#   C0  1 réplica, orçamento 4096                        (prefill domina o passo)
#   C1  1 réplica, orçamento 512                          (estilo Sarathi)
#   C2  proxy -> local (RTT 2 ms) + remota (RTT 70 ms)    (no desenho real: outro provedor, perto — GCP us-east4)
#   C3  proxy -> local + remota (RTT 75 ms, passo 10% mais lento)  (no desenho real: outro provedor, longe — GCP us-west1)
#   (os RTTs do ensaio são ilustrativos; o C1b não está no ensaio)
#   C5a cliente em SP -> réplica nos EUA (RTT 120 ms)
#   C5b cliente em SP -> GPU nacional (RTT 8 ms, passo 40% mais lento)
# Os cenários rodam em paralelo, em portas diferentes.
#
# Uso: scripts/dryrun_local.sh            (REPS, NUM_PROMPTS, LEVELS podem ser sobrescritos)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
PY="${PYTHON:-$ROOT/.venv/bin/python}"
OUT="${DRYRUN_RESULTS:-$ROOT/.dryrun/results}"
LOGS="$ROOT/.dryrun/logs"
rm -rf "$OUT" "$LOGS" && mkdir -p "$OUT" "$LOGS"

export PYTHON="$PY" CLIENT=poisson DATASET="$ROOT/data/synthetic_sharegpt.json"
export REPS="${REPS:-5}" NUM_PROMPTS="${NUM_PROMPTS:-100}" WARMUP_PROMPTS=10 COOLDOWN=0
export LEVELS="${LEVELS:-low=18 mid=36 high=54 over=90}" RESULTS_DIR="$OUT"
export SLO_TTFT_MS=150 SLO_TPOT_MS=46    # têm prioridade sobre o levels.env

[[ -f "$DATASET" ]] || "$PY" bench/make_synthetic_sharegpt.py --out "$DATASET"

PIDS=()
cleanup() { kill "${PIDS[@]}" 2>/dev/null || true; wait 2>/dev/null || true; }
trap cleanup EXIT

mock() {  # mock <port> <name> [args...]
  local port="$1" name="$2"; shift 2
  "$PY" mock/fake_openai.py --port "$port" --name "$name" "$@" > "$LOGS/mock_$name.log" 2>&1 &
  PIDS+=($!)
}
proxy() {  # proxy <port> <log> <upstream>...
  local port="$1" log="$2"; shift 2
  local args=(); for u in "$@"; do args+=(--upstream "$u"); done
  "$PY" proxy/rr_proxy.py --port "$port" --log "$log" "${args[@]}" > "$LOGS/proxy_$port.log" 2>&1 &
  PIDS+=($!)
}

mock 9100 c0      --budget 4096
mock 9110 c1      --budget 512
mock 9121 c2-loc  --budget 512 --rtt-ms 2
mock 9122 c2-rem  --budget 512 --rtt-ms 70
mock 9131 c3-loc  --budget 512 --rtt-ms 2
mock 9132 c3-rem  --budget 512 --rtt-ms 75 --step-base-ms 8.8 --per-token-us 22
mock 9151 c5a     --budget 512 --rtt-ms 120
mock 9152 c5b     --budget 512 --rtt-ms 8 --step-base-ms 11.2 --per-token-us 28
proxy 9120 "$LOGS/proxy_c2.jsonl" local=http://127.0.0.1:9121 remote=http://127.0.0.1:9122
proxy 9130 "$LOGS/proxy_c3.jsonl" local=http://127.0.0.1:9131 remote=http://127.0.0.1:9132
sleep 3

run() {  # run <cenario> <url> [proxy_log]
  PROXY_LOG="${3:-}" bench/run_scenario.sh "$1" "$2" > "$LOGS/run_$1.log" 2>&1
}
MONITOR=local run C0 http://127.0.0.1:9100 & R=($!)
run C1  http://127.0.0.1:9110 & R+=($!)
run C2  http://127.0.0.1:9120 "$LOGS/proxy_c2.jsonl" & R+=($!)
run C3  http://127.0.0.1:9130 "$LOGS/proxy_c3.jsonl" & R+=($!)
run C5a http://127.0.0.1:9151 & R+=($!)
run C5b http://127.0.0.1:9152 & R+=($!)
fail=0
for p in "${R[@]}"; do wait "$p" || fail=1; done
[[ $fail == 0 ]] || { echo "algum cenário falhou; veja $LOGS/run_*.log"; tail -n 5 "$LOGS"/run_*.log; exit 1; }

"$PY" analysis/stats.py "$OUT" --out "$ROOT/.dryrun/analysis"
"$PY" analysis/figures.py "$OUT" --out "$ROOT/.dryrun/figs" --level mid --gpu-scenario C0
echo
echo "Ensaio local OK: resultados em $OUT, tabelas em .dryrun/analysis, gráficos em .dryrun/figs"
