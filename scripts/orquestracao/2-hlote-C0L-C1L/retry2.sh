#!/usr/bin/env bash
# H-lote intercalada: sobe quando houver L4 spot (us-west1/us-east4 alternados) e retoma
# do passo salvo em next.txt depois de preempção. Máx 30 tentativas.
S=$(cd "$(dirname "$0")" && pwd)
for i in $(seq 1 30); do
  R=$([ $((i % 2)) -eq 1 ] && echo us-west1 || echo us-east4)
  L=$S/run2-$i-$R.txt
  echo "$(date '+%d/%m %H:%M') tentativa $i em $R, passo $(cat $S/next.txt 2>/dev/null || echo 0)"
  REGION=$R "$S/run2.sh" > "$L" 2>&1; rc=$?
  if grep -q '== .* fim;' "$L"; then echo "HLOTE OK ($L)"; exit 0; fi
  if grep -qE 'orçamento errado|LIMITE 9h' "$L"; then echo "FALHA grave (rc=$rc), ver $L"; exit 2; fi
  if grep -qE 'ZONE_RESOURCE_POOL_EXHAUSTED|STOCKOUT' "$L" && ! grep -q 'pronto em' "$L"; then
    echo "  sem estoque"; sleep 600; continue; fi
  echo "  interrompida (rc=$rc), próximo passo $(cat $S/next.txt 2>/dev/null || echo 0); relança em 2 min"
  sed 's/\x1b\[[0-9;]*m//g' "$L" | grep -E "rc=|falhou|não respond|preempt" | tail -3
  sleep 120
done
echo "30 tentativas"; exit 1
