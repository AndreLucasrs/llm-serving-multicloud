#!/usr/bin/env bash
# Tenta o piloto a cada 10 min enquanto a AWS estiver sem capacidade de g6.xlarge (falha sem custo).
S=$(dirname "$0")
DEADLINE=$(date -j -f "%Y-%m-%d %H:%M" "2026-12-03 12:00" +%s)
for i in $(seq 1 130); do
  [ $(date +%s) -lt $DEADLINE ] || { echo "prazo 03/12 12:00"; exit 1; }
  echo "$(date '+%d/%m %H:%M') tentativa $i"
  "$S/run.sh" > "$S/try-$i.txt" 2>&1; rc=$?
  if grep -q '== .* fim;' "$S/try-$i.txt"; then echo "PILOTO OK (try-$i)"; exit 0; fi
  if grep -qE 'InsufficientInstanceCapacity|Failed to acquire resources' "$S/try-$i.txt" && ! grep -q 'cold start' "$S/try-$i.txt"; then echo "  sem capacidade"; sleep 600; continue; fi
  echo "FALHA diferente (rc=$rc), ver $S/try-$i.txt"; exit 2
done
echo "130 tentativas sem capacidade"; exit 1
