#!/usr/bin/env bash
# Piloto N1: varre taxas de chegada numa réplica para achar a saturação.
# Uso: bench/pilot_sweep.sh <base_url>    (depois: python analysis/pilot.py results/pilot)
# RATES="0.5 1 2 3 4 6 8" NUM_PROMPTS=200 por padrão; 1 repetição por taxa.
# Carga longa da H-lote: PILOT_NAME=pilotL DATASET_NAME=random RATES="0.25 0.5 1 1.5 2 3" bench/pilot_sweep.sh <url>
#   e depois: python analysis/pilot.py results --scenario pilotL  -> bench/levels-long.env
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
RATES="${RATES:-0.5 1 2 3 4 6 8}"
levels=""
for r in $RATES; do levels+="r${r}=${r} "; done
LEVELS="${levels% }" REPS="${REPS:-1}" NUM_PROMPTS="${NUM_PROMPTS:-200}" COOLDOWN="${COOLDOWN:-10}" \
  "$HERE/run_scenario.sh" "${PILOT_NAME:-pilot}" "${1:?uso: pilot_sweep.sh <base_url>}"
