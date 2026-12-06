#!/usr/bin/env bash
# C1b -> C2 -> C3 -> C4 (H-custo, H-lat, C4 exploratório). Cliente e réplica A na AWS us-east-2.
#   C1b: A + B (AWS)             C2: A + G (GCP us-east4)      C3: A + G (GCP us-west1)
#   C4: SkyServe (1 sob demanda + 1 spot; spot cai no GCP porque a conta AWS nega spot)
# GUARDRAIL: gasto AWS nunca passa de US$50. scripts/aws_gasto.py --check antes de cada fase
# (pára se >= US$42 ou desconhecido) e vigia a cada 5 min que derruba tudo se >= US$46.
# Retoma da fase em $S/next.txt. Sempre derruba tudo no fim (ou em erro).
set -uo pipefail
S=$(cd "$(dirname "$0")" && pwd)
cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
export AWS_PROFILE=llm-serving-multicloud AWS_PAGER=""
set -a; source .env; set +a
SKY=.venv-sky/bin/sky; G="python3 scripts/aws_gasto.py"
RA=r-a; RB=r-b; RG=r-g; CL=client-a; ZA=aws/us-east-2
PHASES=(C3:grid C2:grid C2:bisect C1b:grid C1b:bisect C4:grid)   # C1b depois: 2ª GPU AWS sem capacidade em 03/12 manhã
I=$(cat "$S/next.txt" 2>/dev/null || echo 0)
X="source ~/venv/bin/activate && cd ~/sky_workdir"
BIS="BIS_LO=4.5 BIS_HI=12.5"
REG_C2=$(cat "$S/reg_C2.txt" 2>/dev/null || echo us-east4)   # região GCP escolhida pelo retry.sh (desvio D9)
REG_C3=$(cat "$S/reg_C3.txt" 2>/dev/null || echo us-west1)   # 2 réplicas: LO ~ capacidade de 1 (piloto ~5 req/s), HI ~ 2,5x
WD=0; t0=$(date +%s)
log() { echo "== $(date '+%d/%m %H:%M') $*"; }

down() {
  [ "$WD" -gt 0 ] && { pkill -P $WD 2>/dev/null; kill $WD 2>/dev/null; }
  log "derrubando tudo"
  # antes de derrubar: traz tudo o que o cliente mediu (C*, _invalidas, logs do proxy)
  if is_up $CL; then
    for d in C1b C2 C3 C4 _invalidas; do ssh $CL "test -d ~/sky_workdir/results/$d" 2>/dev/null && rsync -az $CL:~/sky_workdir/results/$d/ results/$d/; done
    rsync -az --include='proxy_*' --exclude='*' $CL:~/sky_workdir/results/ results/ 2>/dev/null
    log "resultados do cliente copiados"
  fi
  $SKY serve down c4 -y 2>/dev/null
  $SKY down $RA $RB $RG $CL -y 2>/dev/null
  for c in $($SKY status 2>/dev/null | awk '/sky-serve-controller/{print $1}'); do $SKY down "$c" -y; done
  $SKY status
  aws ec2 describe-instances --region us-east-2 --filters Name=instance-state-name,Values=pending,running,stopping \
    --query 'Reservations[].Instances[].[InstanceId,InstanceType]' --output text | sed 's/^/AWS ainda ligada: /'
  gcloud compute instances list --format='value(name,zone,status)' 2>/dev/null | sed 's/^/GCP ainda ligada: /'
  $G; scripts/creditos.sh depois-aws4
}
trap down EXIT

# vigia: gasto (derruba em >= 46) e tempo (13 h)
(
  while sleep 300; do
    out=$($G 2>&1); e=$(echo "$out" | grep -oE 'estimativa US\$[0-9.]+' | grep -oE '[0-9.]+$')
    echo "[vigia $(date '+%H:%M')] $(echo "$out" | head -1)" >> "$S/gasto.log"
    if [ -n "$e" ] && awk -v e="$e" 'BEGIN{exit !(e >= 46)}'; then
      echo "== VIGIA: estimativa US\$$e >= 46, derrubando"; kill -TERM $$; exit
    fi
    [ $(( $(date +%s) - t0 )) -gt 46800 ] && { echo "== LIMITE 13h"; kill -TERM $$; exit; }
  done
) & WD=$!

check_gasto() { $G > /dev/null; [ $? -ge 2 ] && { log "GUARDRAIL: gasto >= US\$42 ou desconhecido; parando antes de $1"; exit 4; }; return 0; }

is_up() { $SKY status "$1" 2>/dev/null | awk -v c="$1" '$1==c' | grep -q UP; }
endpoint() { $SKY status --endpoint 8000 "$1" 2>/dev/null | tail -1; }
wait_health() {  # $1 = cluster
  local ep; ep=$(endpoint "$1"); [[ "$ep" =~ ^[0-9.]+:[0-9]+$ ]] || { echo "sem-endpoint-$1"; return 1; }
  for i in $(seq 1 120); do curl -sf -m 5 "http://$ep/health" >/dev/null && { echo "$ep"; return; }; sleep 10; done
  echo "sem-saude-$1"; return 1
}
launch_aws() {  # $1 = cluster; capacidade sob demanda é intermitente: tenta até 15x (falha não custa)
  is_up "$1" && return
  check_gasto "launch $1"
  # g6.xlarge primeiro; g6.2xlarge (mesma L4, 8 vCPU, US$0,978/h) como reserva, autorizada pelo André em 04/12 (D10).
  # No C1b não: 2 réplicas AWS e a cota de 8 vCPU G só comporta 2x g6.xlarge.
  local types="g6.xlarge g6.2xlarge"; [ "${CUR_SC:-}" = C1b ] && types="g6.xlarge"
  for t in $(seq 1 15); do
    for it in $types; do
      $SKY launch -c "$1" infra/replica.yaml --infra $ZA --instance-type $it --env MAX_NUM_BATCHED_TOKENS=512 --secret VLLM_API_KEY -y -d \
        > "$S/launch_$1.log" 2>&1 && { echo $it > "$S/aws_type_$1_${CUR_SC:-x}.txt"; echo $it > "$S/aws_type_$1_cur.txt"; log "$1 no ar como $it (tentativa $t)"; return; }
      log "$1 sem capacidade $it (tentativa $t): $(grep -m1 -oE 'InsufficientInstanceCapacity|ResourcesUnavailable[^.]*' "$S/launch_$1.log")"
      $SKY down "$1" -y >/dev/null 2>&1
    done
    check_gasto "launch $1"; sleep 120
  done
  exit 1
}
launch_gcp() {  # $1 = região; sob demanda primeiro, spot se não houver (desvio registrado)
  if is_up $RG && [ "$(cat "$S/rg_region.txt" 2>/dev/null)" = "$1" ]; then return; fi
  $SKY down $RG -y >/dev/null 2>&1
  local mode
  for mode in ondemand spot spot spot spot spot spot spot spot spot spot; do
    flag=""; [ $mode = spot ] && flag="--use-spot"
    $SKY launch -c $RG infra/replica.yaml --infra gcp/$1 $flag --env MAX_NUM_BATCHED_TOKENS=512 --secret VLLM_API_KEY -y -d \
      > "$S/launch_rg_$1.log" 2>&1 && { echo "$1" > "$S/rg_region.txt"; echo "$mode" > "$S/rg_mode_$1.txt"; log "r-g em $1 ($mode)"; return; }
    log "r-g em $1 falhou ($mode)"; $SKY down $RG -y >/dev/null 2>&1; sleep 90
  done
  exit 1
}
ensure_client() { is_up $CL && return; check_gasto "cliente"
  $SKY launch -c $CL infra/client.yaml --infra $ZA -i 90 --down -y > "$S/launch_client.log" 2>&1 || { tail -5 "$S/launch_client.log"; exit 1; }; }
fetch() {  # $1 = cenário; $2.. = clusters de réplica
  local sc=$1; shift; mkdir -p results/$sc
  rsync -az $CL:~/sky_workdir/results/$sc/ results/$sc/ || log "AVISO: rsync resultados $sc"
  rsync -az $CL:~/sky_workdir/results/proxy_$sc.jsonl results/$sc/ 2>/dev/null
  for r in "$@"; do
    rsync -az $r:~/gpu.csv results/$sc/gpu_$r.csv 2>/dev/null || log "AVISO: sem gpu.csv de $r"
    rsync -az $r:~/versions.txt results/$sc/versions_$r.txt 2>/dev/null
  done
}
run_pair() {  # $1 cenário  $2 modo  $3 réplica remota
  local sc=$1 mode=$2 rem=$3 epa epr extra=""
  epa=$(wait_health $RA); epr=$(wait_health $rem)
  [[ "$epa" =~ ^[0-9.]+:[0-9]+$ && "$epr" =~ ^[0-9.]+:[0-9]+$ ]] || { log "réplica sem saúde: '$epa' '$epr'"; return 1; }
  [ "$mode" = bisect ] && extra="MODE=bisect $BIS"
  log "$sc $mode: local=$epa remote=$epr"
  echo "$sc $mode local=$RA($epa) remote=$rem($epr) $(date -u +%FT%TZ)" >> "$S/placement.txt"
  local rf; rf=$(cat "$S/repfrom_${sc}_$mode" 2>/dev/null || echo 1); [ "$mode" = grid ] && extra="REP_FROM=$rf"
  ( while sleep 30; do curl -sf -m 10 "http://$epr/health" >/dev/null && continue; sleep 30
      curl -sf -m 10 "http://$epr/health" >/dev/null || { echo "== $(date '+%d/%m %H:%M') réplica remota $rem caiu (preempção?); cancelando a medição"; $SKY cancel $CL -a -y >/dev/null 2>&1; exit; }
    done ) & local RW=$!
  $SKY exec $CL --secret OPENAI_API_KEY="$VLLM_API_KEY" "$X && mkdir -p results && \
    (nohup python proxy/rr_proxy.py --port 9000 --log results/proxy_$sc.jsonl \
       --upstream local=http://$epa --upstream remote=http://$epr > results/proxy_$sc.out 2>&1 &) && sleep 5 && \
    PROXY_LOG=results/proxy_$sc.jsonl $extra bench/run_scenario.sh $sc http://127.0.0.1:9000; rc=\$?; \
    pkill -f rr_proxy.py; exit \$rc"
  local rc=$?; kill $RW 2>/dev/null; ssh $CL 'pkill -f rr_proxy.py; pkill -f run_scenario.sh; pkill -f "vllm bench"' 2>/dev/null
  fetch $sc $RA $rem; return $rc
}

invalidate_from() {  # $1 cenário, $2 rótulo: no cliente, move rep>=k (k = 1ª rep incompleta) para _invalidas
  local sc=$1 k rf; rf=$(cat "$S/repfrom_${sc}_grid" 2>/dev/null || echo 1)
  k=$(ssh $CL "cd ~/sky_workdir/results && python3 - $sc $rf" <<'PY'
import json,sys,glob,os
sc=sys.argv[1]; rf=int(sys.argv[2]); lv=[l.split('=')[0] for l in open(os.path.expanduser('~/sky_workdir/bench/levels.env')).read().split('LEVELS="')[1].split('"')[0].split()]
for k in range(rf,6):
    ok=all(json.load(open(f))['status']=='ok' if os.path.exists(f) else False for f in [f"{sc}/{l}/rep{k}/meta.json" for l in lv])
    if not ok: print(k); break
else: print(6)
PY
)
  [ -n "$k" ] || k=$rf
  ssh $CL "cd ~/sky_workdir/results && d=_invalidas/$sc-$2 && mkdir -p \$d && for r in \$(seq $k 5); do for l in $sc/*/rep\$r; do [ -d \$l ] && mkdir -p \$d/\$(dirname \$l) && mv \$l \$d/\$l; done; done; true"
  echo "$k" > "$S/repfrom_${sc}_grid"; log "$sc: reps $k..5 separadas em _invalidas/$sc-$2; retomar de rep$k"
}

gcp_phase() {  # $1 cenário $2 modo $3 região: refaz após preempção da spot (até 4 tentativas)
  local sc=$1 mode=$2 reg=$3 a
  for a in 1 2 3 4; do
    check_gasto "$sc $mode tentativa $a"; launch_gcp $reg
    run_pair $sc $mode $RG && return 0
    is_up $RG && curl -sf -m 10 "http://$(endpoint $RG)/health" >/dev/null && return 1   # falha que não é preempção
    log "$sc $mode: réplica GCP perdida (tentativa $a)"
    [ "$mode" = grid ] && invalidate_from $sc "preempcao-$(date +%d%b%H%M)"
    [ "$mode" = bisect ] && { log "bisseção perdida: refazendo inteira"; ssh $CL "cd ~/sky_workdir/results && mkdir -p _invalidas/$sc-bisect-$a && mv $sc/cap* $sc/capacity_bisect.csv _invalidas/$sc-bisect-$a/ 2>/dev/null; true"; }
    $SKY down $RG -y >/dev/null 2>&1; rm -f "$S/rg_region.txt"
  done
  return 1
}

log "início na fase $I (${PHASES[$I]}); $($G | head -1)"
while [ $I -lt ${#PHASES[@]} ]; do
  sc=${PHASES[$I]%%:*}; mode=${PHASES[$I]#*:}
  check_gasto "$sc $mode"
  log "fase $I: $sc $mode"; CUR_SC=$sc
  case $sc in
    C1b) $SKY down $RG -y >/dev/null 2>&1
         is_up $RA && [ "$(cat "$S/aws_type_${RA}_cur.txt" 2>/dev/null)" != g6.xlarge ] && { log "r-a é $(cat "$S/aws_type_${RA}_cur.txt"); C1b exige g6.xlarge: derrubando"; $SKY down $RA -y >/dev/null 2>&1; }
         launch_aws $RA; launch_aws $RB; ensure_client; run_pair C1b $mode $RB ;;
    C2)  $SKY down $RB -y >/dev/null 2>&1; launch_aws $RA; ensure_client; gcp_phase C2 $mode $REG_C2 ;;
    C3)  launch_aws $RA; launch_gcp $REG_C3; ensure_client
         # RTT cliente -> cada réplica (conexão TCP), para o artigo; uma vez só
         [ -s "$S/rtt_C3_$REG_C3.txt" ] || $SKY exec $CL "for h in $(endpoint $RA) $(endpoint $RG); do echo \$h; for i in \$(seq 10); do curl -so /dev/null -w '%{time_connect}\n' http://\$h/health; done; done" > "$S/rtt_C3_$REG_C3.txt" 2>&1
         gcp_phase C3 $mode $REG_C3 ;;
    C4)  $SKY down $RA $RB $RG -y >/dev/null 2>&1
         $SKY serve up -n c4 infra/service-c4.yaml --secret VLLM_API_KEY -y > "$S/serve_c4.log" 2>&1 || { tail -20 "$S/serve_c4.log"; exit 1; }
         ok4=""; for i in $(seq 1 120); do $SKY serve status c4 2>/dev/null | grep -qE 'c4 .*READY' && \
           [ "$($SKY serve status c4 2>/dev/null | grep -c ' READY')" -ge 3 ] && { ok4=1; break; }; sleep 30; done
         $SKY serve status c4 -a > "$S/serve_c4_status_inicio.txt" 2>&1
         if [ -z "$ok4" ]; then  # sem 2 réplicas prontas em 60 min: guarda a evidência e não mede
           mkdir -p results/C4/_falhas; cp "$S/serve_c4_status_inicio.txt" results/C4/_falhas/status_$(date +%H%M).txt
           timeout 120 $SKY serve logs c4 --controller --no-follow > results/C4/_falhas/controller_$(date +%H%M).log 2>&1
           log "C4: réplicas não ficaram prontas em 60 min; sem medição"; exit 1
         fi
         ensure_client   # só agora: o cliente tem autostop de 90 min e caiu esperando em 04/12 14:20
         EP4=$($SKY serve status c4 --endpoint 2>/dev/null | tail -1); log "C4 endpoint $EP4"
         $SKY exec $CL --secret OPENAI_API_KEY="$VLLM_API_KEY" "$X && bench/run_scenario.sh C4 http://${EP4#http://}"
         rc=$?; fetch C4; $SKY serve status c4 -a > results/C4/serve_status_fim.txt 2>&1
         $SKY serve logs c4 --controller --no-follow > results/C4/serve_controller.log 2>&1 &
         sleep 60; kill %1 2>/dev/null
         [ $rc = 0 ] || false ;;
  esac
  rc=$?; log "$sc $mode rc=$rc; $($G | head -1)"
  [ $rc = 0 ] || { log "fase $I falhou; retomar em $I"; exit 1; }
  I=$((I + 1)); echo $I > "$S/next.txt"
done
kill $WD 2>/dev/null
log "fim; total $(( ($(date +%s) - t0) / 60 )) min"
