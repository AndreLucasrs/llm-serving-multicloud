#!/usr/bin/env bash
# Gate G1, parte de nuvem: confere tudo o que precisa estar pronto ANTES de gastar.
# Só lê (não cria nada, não sobe VM). Uso: scripts/preflight.sh
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SKY="${SKY:-$ROOT/.venv-sky/bin/sky}"
export AWS_PROFILE="${AWS_PROFILE:-llm-serving-multicloud}"   # conta AWS: só us-east-2
ok()   { printf "  [ok]   %s\n" "$*"; }
bad()  { printf "  [FALTA] %s\n" "$*"; FAIL=1; }
warn() { printf "  [?]    %s\n" "$*"; }
FAIL=0

echo "== Chave da API do vLLM"
if [[ -f "$ROOT/.env" ]] && grep -q '^VLLM_API_KEY=.\{16,\}' "$ROOT/.env"; then ok ".env tem VLLM_API_KEY"
else bad ".env sem VLLM_API_KEY  ->  echo \"VLLM_API_KEY=\$(openssl rand -hex 16)\" > .env"; fi
git -C "$ROOT" check-ignore -q .env && ok ".env está no .gitignore" || bad ".env NÃO está no .gitignore"

echo "== AWS"
if ACCT=$(aws sts get-caller-identity --query Account --output text 2>/dev/null); then
  ok "credenciais válidas (conta ...${ACCT: -4})"
  # L-DB2E81BA = Running On-Demand G and VT instances (vCPUs); L-3819A6DF = All G and VT Spot Instance Requests
  for r in us-east-2; do
    v=$(aws service-quotas get-service-quota --service-code ec2 --quota-code L-DB2E81BA --region "$r" \
        --query 'Quota.Value' --output text 2>/dev/null || echo "?")
    if [[ "$v" == "?" ]]; then warn "cota G/VT sob demanda em $r: não consegui ler"
    elif awk "BEGIN{exit !($v >= 8)}"; then ok "cota G/VT sob demanda em $r = $v vCPUs (g6.xlarge usa 4)"
    else bad "cota G/VT sob demanda em $r = $v vCPUs (precisa >= 8 para o C1b; pedir no Service Quotas)"; fi
  done
  v=$(aws service-quotas get-service-quota --service-code ec2 --quota-code L-3819A6DF --region us-east-2 \
      --query 'Quota.Value' --output text 2>/dev/null || echo "?")
  [[ "$v" != "?" ]] && awk "BEGIN{exit !($v >= 4)}" && ok "cota spot G/VT em us-east-2 = $v" || warn "cota spot G/VT em us-east-2 = $v (só o C4 precisa)"
  plan=$(aws freetier get-account-plan-state --region us-east-1 --query '[accountPlanType,accountPlanRemainingCredits.amount]' --output text 2>/dev/null)
  [[ -n "$plan" ]] && ok "plano/crédito AWS: $plan USD (FREE = sem cobrança; conta fecha quando o crédito acaba)"
  n=$(aws budgets describe-budgets --account-id "$ACCT" --query 'length(Budgets)' --output text 2>/dev/null || echo 0)
  [[ "$n" != "None" && "$n" -ge 1 ]] 2>/dev/null && ok "AWS Budgets: $n orçamento(s) configurado(s)" || bad "nenhum AWS Budget (criar US\$ 30 e 50 com alerta por e-mail)"
  pending=$(aws service-quotas list-requested-service-quota-change-history --service-code ec2 --region us-east-2 \
      --query "RequestedQuotas[?Status=='PENDING' || Status=='CASE_OPENED'].[QuotaName,DesiredValue,Status]" --output text 2>/dev/null)
  [[ -n "$pending" ]] && warn "pedidos de cota em andamento (us-east-2):" && echo "$pending" | sed 's/^/           /'
else
  bad "sem credenciais AWS  ->  ! aws configure   (ou aws configure sso)"
fi

echo "== GCP"
if PROJ=$(gcloud config get-value project 2>/dev/null) && [[ -n "$PROJ" ]]; then
  ok "projeto: $PROJ"
  gcloud auth application-default print-access-token >/dev/null 2>&1 && ok "application-default credentials" \
    || bad "sem ADC  ->  ! gcloud auth application-default login"
  for r in us-east4 us-west1; do
    l4=$(gcloud compute regions describe $r --format=json 2>/dev/null | python3 -c "import json,sys;print(next((int(q['limit']) for q in json.load(sys.stdin)['quotas'] if q['metric']=='NVIDIA_L4_GPUS'),''))" 2>/dev/null)
    [[ -n "$l4" ]] && awk "BEGIN{exit !(${l4:-0} >= 1)}" && ok "cota NVIDIA_L4_GPUS em $r = $l4" || bad "cota NVIDIA_L4_GPUS em $r = ${l4:-?} (precisa >= 1)"
  done
  all=$(gcloud compute project-info describe --format=json 2>/dev/null | python3 -c "import json,sys;print(next((int(q['limit']) for q in json.load(sys.stdin)['quotas'] if q['metric']=='GPUS_ALL_REGIONS'),''))" 2>/dev/null)
  [[ -n "$all" ]] && awk "BEGIN{exit !(${all:-0} >= 1)}" && ok "cota GPUS_ALL_REGIONS = $all" || bad "cota GPUS_ALL_REGIONS = ${all:-?} (precisa >= 1: C2 e C3 usam uma L4 do GCP por vez)"
else
  bad "gcloud sem projeto  ->  ! gcloud auth login && gcloud config set project <id>"
fi

echo "== SkyPilot"
if [[ -x "$SKY" ]]; then
  out=$("$SKY" check aws gcp 2>&1)
  echo "$out" | grep -qiE "AWS: *enabled|AWS.*enabled" && ok "sky check: AWS enabled" || bad "sky check: AWS não habilitada"
  echo "$out" | grep -qiE "GCP: *enabled|GCP.*enabled" && ok "sky check: GCP enabled" || warn "sky check: GCP não habilitada (C2, C3 e C4 dependem)"
else bad "SkyPilot não instalado em $SKY"; fi

echo
if [[ $FAIL == 0 ]]; then echo "Gate G1 (nuvem): OK para o piloto."; else echo "Gate G1 (nuvem): há itens FALTANDO acima."; fi
exit $FAIL
