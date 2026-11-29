#!/usr/bin/env bash
# Registra uso de GPU e memória a cada 1 s em CSV, com tempo em epoch (s).
# Sem nvidia-smi (ensaio local), registra CPU e memória da máquina no mesmo formato.
# Uso: bench/gpu_monitor.sh <saida.csv>      (roda até receber SIGTERM)
set -euo pipefail
OUT="${1:?uso: gpu_monitor.sh <saida.csv>}"
mkdir -p "$(dirname "$OUT")"
# acrescenta ao arquivo se já existir (a réplica é reiniciada entre C0 e C1)
[[ -s "$OUT" ]] || echo "epoch,util_pct,mem_used_mib,mem_total_mib,source" > "$OUT"

if command -v nvidia-smi >/dev/null 2>&1; then
  # -lms 1000 + epoch do date: evita converter o timestamp textual do nvidia-smi depois
  nvidia-smi --query-gpu=utilization.gpu,memory.used,memory.total \
    --format=csv,noheader,nounits -lms 1000 |
  while IFS=, read -r util used total; do
    echo "$(date +%s.%N),${util// /},${used// /},${total// /},gpu" >> "$OUT"
  done
else
  if [[ "$(uname)" == "Darwin" ]]; then
    total_mib=$(( $(sysctl -n hw.memsize) / 1048576 ))
  else
    total_mib=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
  fi
  ncpu=$(getconf _NPROCESSORS_ONLN)
  while true; do
    util=$(ps -A -o %cpu= | awk -v n="$ncpu" '{s+=$1} END {printf "%.1f", s/n}')
    if [[ "$(uname)" == "Darwin" ]]; then
      used=$(vm_stat | awk '/Pages active|Pages wired/ {gsub(/\./,"",$NF); s+=$NF} END {print int(s*16384/1048576)}')
    else
      used=$(awk '/MemTotal/ {t=$2} /MemAvailable/ {a=$2} END {print int((t-a)/1024)}' /proc/meminfo)
    fi
    echo "$(python3 -c 'import time;print(time.time())'),$util,$used,$total_mib,cpu" >> "$OUT"
    sleep 1
  done
fi
