#!/usr/bin/env bash
# Teste de 1 L4 no GCP: sobe a réplica, mede cold start, faz 1 pedido, derruba. Sempre derruba no fim.
set -uo pipefail
cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
export AWS_PROFILE=llm-serving-multicloud
set -a; source .env; set +a
SKY=.venv-sky/bin/sky; C=t7-gcptest
trap 'echo "== derrubando"; $SKY down $C -y; $SKY status' EXIT
scripts/creditos.sh antes-teste-gcp
t0=$(date +%s)
timeout 2400 $SKY launch -c $C infra/replica.yaml --infra gcp/${REGION:-us-east4} --secret VLLM_API_KEY ${SPOT:+--use-spot} -i 15 --down -y -d
echo "launch rc=$? em $(( $(date +%s) - t0 )) s"
EP=$($SKY status --endpoint 8000 $C 2>/dev/null | tail -1); echo "endpoint $EP"; [[ "$EP" =~ ^[0-9.]+:[0-9]+$ ]] || { echo "sem endpoint, abortando"; exit 1; }
for i in $(seq 1 180); do curl -sf "http://$EP/health" >/dev/null && break; sleep 10; done
echo "pronto (health) em $(( $(date +%s) - t0 )) s desde o launch"
curl -s "http://$EP/v1/completions" -H "Authorization: Bearer $VLLM_API_KEY" -H 'Content-Type: application/json' \
  -d '{"model":"Qwen/Qwen2.5-3B-Instruct","prompt":"A capital do Brasil é","max_tokens":12,"temperature":0}' | head -c 400; echo
echo "sem chave (esperado 401): $(curl -s -o /dev/null -w '%{http_code}' http://$EP/v1/models)"
$SKY exec $C "cat ~/versions.txt | head -25; tail -3 ~/gpu.csv" 2>&1 | tail -30
echo "fim do teste em $(( $(date +%s) - t0 )) s"
