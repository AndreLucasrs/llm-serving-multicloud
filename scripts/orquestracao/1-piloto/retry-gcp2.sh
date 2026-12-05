#!/usr/bin/env bash
# Piloto GCP spot a cada 10 min, alternando us-east4/us-west1, enquanto houver STOCKOUT (falha sem custo).
S=$(cd "$(dirname "$0")" && pwd); P=${GCP_PROJECT:?defina GCP_PROJECT com o ID do projeto GCP}
for i in $(seq 1 36); do
  R=$([ $((i % 2)) -eq 1 ] && echo us-west1 || echo us-east4)
  L=$S/gcp2-try-$i-$R.txt
  echo "$(date '+%d/%m %H:%M') tentativa $i em $R"
  REGION=$R "$S/run-gcp2.sh" > "$L" 2>&1; rc=$?
  n=$(gcloud compute instances list --project $P --filter='name~^r-e4|^client-e4' --format='value(name)' 2>/dev/null | wc -l | tr -d ' ')
  [ "$n" != 0 ] && echo "  ATENÇÃO: $n VM(s) r-e4/client-e4 ainda existem"
  if grep -q '== .* fim;' "$L"; then echo "PILOTO OK ($L)"; exit 0; fi
  if grep -qE 'ZONE_RESOURCE_POOL_EXHAUSTED|STOCKOUT' "$L" && ! grep -q 'cold start' "$L"; then echo "  sem estoque"; sleep 600; continue; fi
  echo "FALHA diferente (rc=$rc), ver $L"; exit 2
done
echo "36 tentativas sem estoque"; exit 1
