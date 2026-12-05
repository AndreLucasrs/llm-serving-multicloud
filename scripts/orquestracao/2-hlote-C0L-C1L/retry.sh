#!/usr/bin/env bash
# Sobe a H-lote assim que houver L4 spot (us-west1 / us-east4 alternados, a cada 10 min).
S=$(cd "$(dirname "$0")" && pwd)
for i in $(seq 1 36); do
  R=$([ $((i % 2)) -eq 1 ] && echo us-west1 || echo us-east4)
  L=$S/try-$i-$R.txt
  echo "$(date '+%d/%m %H:%M') tentativa $i em $R"
  REGION=$R "$S/run.sh" > "$L" 2>&1; rc=$?
  if grep -q '== .* fim;' "$L"; then echo "HLOTE OK ($L)"; exit 0; fi
  if grep -qE 'ZONE_RESOURCE_POOL_EXHAUSTED|STOCKOUT' "$L" && ! grep -q 'pronto em' "$L"; then echo "  sem estoque"; sleep 600; continue; fi
  echo "FALHA (rc=$rc), ver $L"; exit 2
done
echo "36 tentativas sem estoque"; exit 1
