#!/usr/bin/env bash
# Réplicas vLLM REAIS em CPU, em contêiner, para testes locais (sem nuvem, sem custo).
# Mesma versão do vLLM da nuvem; modelo menor (Qwen2.5-0.5B) porque é CPU.
# Os números medidos aqui são de CPU/Mac: servem para validar o método e as flags,
# não substituem os cenários na nuvem.
#
#   scripts/local_vllm.sh up <nome> <porta> [orcamento=512] [atraso_ms=0]
#   scripts/local_vllm.sh down [nome|all]
#   scripts/local_vllm.sh logs <nome>
#   scripts/local_vllm.sh bench <args do vllm bench serve...>   (cliente vllm real, em contêiner)
#
# atraso_ms > 0 aplica netem na saída do contêiner da réplica (emula uma réplica remota:
# cada resposta chega atraso_ms depois, como um RTT maior).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
IMAGE="${VLLM_CPU_IMAGE:-vllm/vllm-openai-cpu:v0.33.0-arm64}"
MODEL="${LOCAL_MODEL:-Qwen/Qwen2.5-0.5B-Instruct}"
HF_CACHE="${HF_CACHE:-$HOME/.cache/huggingface}"
KV_GB="${VLLM_CPU_KVCACHE_SPACE:-2}"
THREADS="${THREADS:-6}"
mkdir -p "$HF_CACHE"
[[ -f "$ROOT/.env" ]] && source "$ROOT/.env"
API_KEY="${VLLM_API_KEY:-local-test-key}"

cmd="${1:-}"; shift || true
case "$cmd" in
  up)
    name="$1"; port="$2"; budget="${3:-512}"; delay="${4:-0}"
    docker rm -f "t7-$name" >/dev/null 2>&1 || true
    docker run -d --name "t7-$name" --label tema7=1 -p "$port:8000" \
      --cap-add NET_ADMIN --shm-size 2g \
      -v "$HF_CACHE:/root/.cache/huggingface" \
      -e VLLM_CPU_KVCACHE_SPACE="$KV_GB" -e VLLM_CPU_OMP_THREADS_BIND=auto -e OMP_NUM_THREADS="$THREADS" \
      --cpus "$THREADS" \
      --entrypoint vllm "$IMAGE" serve "$MODEL" --host 0.0.0.0 --port 8000 \
        --api-key "$API_KEY" --max-model-len 4096 --max-num-batched-tokens "$budget" \
        --max-num-seqs 64 --seed 42 --enable-per-request-metrics --disable-log-requests ${PREFIX_CACHE_FLAG:---disable-prefix-caching} >/dev/null
    echo "t7-$name: porta $port, orçamento $budget, atraso ${delay} ms — subindo (pode levar 1–3 min)"
    for i in $(seq 1 120); do
      if curl -sf "http://127.0.0.1:$port/health" >/dev/null; then echo "t7-$name pronto"; break; fi
      if ! docker ps -q -f name="^t7-$name$" | grep -q .; then echo "contêiner morreu:"; docker logs --tail 40 "t7-$name"; exit 1; fi
      sleep 3
    done
    if [[ "$delay" != "0" ]]; then
      # netem num contêiner auxiliar que compartilha a rede da réplica (a imagem do vLLM não traz tc)
      docker run --rm --network "container:t7-$name" --cap-add NET_ADMIN alpine:3.20 \
        sh -c "apk add -q iproute2 >/dev/null && tc qdisc replace dev eth0 root netem delay ${delay}ms && tc qdisc show dev eth0"
    fi
    docker exec "t7-$name" sh -c 'vllm --version 2>/dev/null || python3 -c "import vllm;print(vllm.__version__)"' \
      | tail -1 | sed "s/^/t7-$name vllm /"
    ;;
  down)
    target="${1:-all}"
    if [[ "$target" == all ]]; then docker ps -aq --filter label=tema7=1 | xargs -r docker rm -f >/dev/null; echo "réplicas locais removidas"
    else docker rm -f "t7-$target" >/dev/null && echo "t7-$target removida"; fi
    ;;
  logs) docker logs --tail "${2:-50}" "t7-$1" ;;
  bench)
    # vllm bench serve real dentro da mesma imagem; o repositório é montado no mesmo caminho,
    # e 127.0.0.1/localhost viram host.docker.internal para alcançar as portas publicadas.
    args=()
    for a in "$@"; do args+=("$(echo "$a" | sed -E 's#//(127\.0\.0\.1|localhost)#//host.docker.internal#')"); done
    docker run --rm --label tema7=1 -v "$ROOT:$ROOT" -w "$PWD" -v "$HF_CACHE:/root/.cache/huggingface" \
      -e OPENAI_API_KEY="${OPENAI_API_KEY:-$API_KEY}" --add-host host.docker.internal:host-gateway \
      --entrypoint vllm "$IMAGE" bench serve "${args[@]}"
    ;;
  *) sed -n '2,14p' "$0"; exit 1 ;;
esac
