#!/usr/bin/env bash
# Teste 1xL4 no GCP a cada 30 min, alternando us-east4 / us-west1; em cada rodada tenta sob demanda
# e, se faltar estoque, spot. Para no 1º sucesso. Máx 24 rodadas (~12 h).
# Depois de cada tentativa apaga qualquer VM t7-gcptest que tenha sobrado (trava de custo).
D=$(cd "$(dirname "$0")" && pwd); P=${GCP_PROJECT:?defina GCP_PROJECT com o ID do projeto GCP}
cleanup() { gcloud compute instances list --project $P --filter='name~^t7-gcptest' --format='value(name,zone.basename())' 2>/dev/null |
  while read n z; do echo "TRAVA: apagando $n ($z)"; gcloud compute instances delete $n --zone $z --project $P -q; done; }
trap cleanup EXIT
for i in $(seq 1 24); do
  R=$([ $((i % 2)) -eq 1 ] && echo us-east4 || echo us-west1)
  for M in ondemand spot; do
    L=$D/try-$i-$R-$M.txt
    echo "$(date '+%d/%m %H:%M') tentativa $i em $R ($M)"
    if [ $M = spot ]; then SP=1; else SP=; fi
    ( SPOT=$SP REGION=$R "$D/run.sh" > "$L" 2>&1 ) & pid=$!
    ( sleep 2700 && kill $pid 2>/dev/null ) & wd=$!
    wait $pid; pkill -P $wd 2>/dev/null; kill $wd 2>/dev/null
    cleanup
    if grep -q '"choices"' "$L"; then echo "SUCESSO em $R $M ($L)"; grep -E 'pronto|sem chave|fim do teste|crédito' "$L"; exit 0; fi
    if grep -qE 'STOCKOUT|RESOURCE_POOL_EXHAUSTED' "$L"; then echo "  sem estoque"; else
      echo "  falhou por outro motivo, parando:"; sed 's/\x1b\[[0-9;]*m//g' "$L" | grep -v allowed_clouds | tail -5; exit 2; fi
  done
  sleep 1800
done
echo "24 rodadas sem estoque"; exit 1
