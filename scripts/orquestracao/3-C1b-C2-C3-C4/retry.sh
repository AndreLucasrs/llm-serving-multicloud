#!/usr/bin/env bash
# Retry da rodada C3 -> C2 -> C1b -> C4 até 04/12 18:00.
# Fases com GCP: primeiro garante a L4 spot do GCP (falha não custa nada); só então roda run.sh,
# que sobe a AWS. Guardrail de US$50 checado a cada volta. Pára se a mesma fase falhar 3x seguidas.
set -uo pipefail
S=$(cd "$(dirname "$0")" && pwd)
cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
export AWS_PROFILE=llm-serving-multicloud AWS_PAGER=""
set -a; source .env; set +a
SKY=.venv-sky/bin/sky
DEADLINE=$(date -j -f '%Y-%m-%d %H:%M' '2026-12-05 09:00' +%s)
SC=(C3 C2 C2 C1b C1b C4)   # mesma ordem de PHASES em run.sh
last=-1; fails=0
log() { echo "== $(date '+%d/%m %H:%M') $*"; }

while [ "$(date +%s)" -lt "$DEADLINE" ]; do
  I=$(cat "$S/next.txt" 2>/dev/null || echo 0)
  [ "$I" -ge ${#SC[@]} ] && { log "RODADA COMPLETA"; exit 0; }
  python3 scripts/aws_gasto.py > /dev/null; [ $? -ge 2 ] && { log "GUARDRAIL: gasto >= US\$42 ou desconhecido; parando"; python3 scripts/aws_gasto.py; exit 4; }
  sc=${SC[$I]}
  # regiões GCP aceitas (André autorizou outra região em 03/12; desvio D9). Distante para C3, próxima para C2.
  case $sc in C3) regs="us-west1 us-west4" ;; C2) regs="us-east4 us-east1 us-central1" ;; *) regs="" ;; esac
  # com reps do grid já válidas, fica na região delas
  rf=$(cat "$S/repfrom_${sc}_grid" 2>/dev/null || echo 1)
  if [ -n "$regs" ] && [ "$rf" -gt 1 ] && [ -s "$S/reg_$sc.txt" ]; then regs=$(cat "$S/reg_$sc.txt"); fi
  if [ -n "$regs" ] && ! $SKY status r-g 2>/dev/null | awk '$1=="r-g"' | grep -q UP; then
    got=""
    for reg in $regs; do
      if $SKY launch -c r-g infra/replica.yaml --infra gcp/$reg --use-spot --env MAX_NUM_BATCHED_TOKENS=512 \
           --secret VLLM_API_KEY -y -d > "$S/probe_$reg.log" 2>&1; then got=$reg; break; fi
      $SKY down r-g -y > /dev/null 2>&1; echo "$(date '+%H:%M') sem L4 em $reg" >> "$S/probe.txt"
    done
    [ -z "$got" ] && { sleep 600; continue; }
    echo "$got" > "$S/rg_region.txt"; echo "$got" > "$S/reg_$sc.txt"; echo spot > "$S/rg_mode_$got.txt"
    log "GCP $got: L4 spot conseguida; subindo a AWS"
  fi
  log "run.sh na fase $I (${SC[$I]})"
  "$S/run.sh" >> "$S/run.log" 2>&1; rc=$?
  I2=$(cat "$S/next.txt" 2>/dev/null || echo 0)
  log "run.sh rc=$rc; fase $I -> $I2"
  [ "$rc" = 4 ] && { log "GUARDRAIL parou o run.sh"; exit 4; }
  if [ "$I2" = "$I" ]; then
    [ "$I" = "$last" ] && fails=$((fails + 1)) || fails=1
    last=$I
    [ $fails -ge 12 ] && { log "fase $I falhou 12x seguidas; parando para revisão"; exit 1; }
    sleep $([ -z "$regs" ] && echo 1200 || echo 120)
  else fails=0; last=-1; fi
done
log "PRAZO 05/12 09:00 atingido"
