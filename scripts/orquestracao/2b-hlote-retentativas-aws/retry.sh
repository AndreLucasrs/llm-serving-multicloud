#!/usr/bin/env bash
# C0/C1 na AWS: tenta a cada 10 min até 03/12 12:00; após interrupção retoma do passo em next.txt.
S=$(cd "$(dirname "$0")" && pwd)
DEADLINE=$(date -j -f "%Y-%m-%d %H:%M" "2026-12-03 12:00" +%s)
for i in $(seq 1 100); do
  [ $(date +%s) -lt $DEADLINE ] || { echo "prazo 03/12 12:00"; exit 1; }
  L=$S/run-$i.txt
  echo "$(date '+%d/%m %H:%M') tentativa $i, passo $(cat $S/next.txt 2>/dev/null || echo 0)"
  "$S/run.sh" > "$L" 2>&1; rc=$?
  if grep -q '== .* fim;' "$L"; then echo "C01 OK ($L)"; exit 0; fi
  if grep -qE 'orçamento errado|LIMITE 10h' "$L"; then echo "FALHA grave (rc=$rc), ver $L"; exit 2; fi
  if grep -qE 'LoginRefreshRequired|expired' "$L"; then echo "LOGIN AWS EXPIROU, ver $L"; exit 3; fi
  if grep -qE 'InsufficientInstanceCapacity|Failed to acquire resources' "$L" && ! grep -q 'pronto em' "$L"; then
    echo "  sem capacidade"; sleep 600; continue; fi
  echo "  interrompida (rc=$rc), próximo passo $(cat $S/next.txt 2>/dev/null || echo 0); relança em 2 min"
  sleep 120
done
