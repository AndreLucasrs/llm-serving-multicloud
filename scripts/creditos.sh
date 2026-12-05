#!/usr/bin/env bash
# Registra o saldo de créditos ANTES e DEPOIS de cada sessão de nuvem, para saber se o gasto
# saiu do crédito ou virou cobrança. Só lê. Uso: scripts/creditos.sh <rotulo>   (ex.: antes-piloto)
# Saída: uma linha por provedor em results/creditos.csv (data UTC, rótulo, provedor, plano, saldo).
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; OUT="$ROOT/results/creditos.csv"; mkdir -p "$ROOT/results"
[[ -f "$OUT" ]] || echo "utc,rotulo,provedor,plano,saldo,moeda,obs" > "$OUT"
TAG="${1:-sem-rotulo}"; NOW=$(date -u +%Y-%m-%dT%H:%M:%SZ)
export AWS_PROFILE="${AWS_PROFILE:-llm-serving-multicloud}"
if s=$(aws freetier get-account-plan-state --region us-east-1 --output json 2>/dev/null); then
  read -r plan amt cur < <(echo "$s" | python3 -c "import json,sys;d=json.load(sys.stdin);c=d.get('accountPlanRemainingCredits',{});print(d.get('accountPlanType'),c.get('amount'),c.get('unit'))")
  echo "$NOW,$TAG,aws,$plan,$amt,$cur," >> "$OUT"; echo "AWS: plano $plan, crédito restante $amt $cur"
  [[ "$plan" != "FREE" ]] && echo "  ATENÇÃO: plano pago — uso acima do crédito vira cobrança no cartão"
else echo "AWS: não consegui ler (aws login --profile $AWS_PROFILE?)"; fi
# GCP não expõe o saldo de crédito por CLI; o relatório de faturamento mostra "Créditos" por SKU
# (atraso de algumas horas). Registra o link para conferência manual.
P=$(gcloud config get-value project 2>/dev/null)
echo "$NOW,$TAG,gcp,(console),,,conferir https://console.cloud.google.com/billing/reports?project=$P agrupando por SKU e com créditos" >> "$OUT"
echo "GCP: conferir no relatório de faturamento (créditos por SKU): https://console.cloud.google.com/billing/reports?project=$P"
