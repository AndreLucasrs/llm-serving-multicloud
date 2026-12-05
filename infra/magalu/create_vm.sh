#!/usr/bin/env bash
# Cria a réplica de GPU na Magalu Cloud (BR-SE1) para o C5b.
#
# ANTES DE USAR (A4): conferir os nomes exatos, que mudam entre versões do mgc:
#   mgc auth login
#   mgc virtual-machine machine-types list   -> tipo com GPU (preço/h em R$)
#   mgc virtual-machine images list          -> Ubuntu 22.04/24.04 (de preferência já com driver NVIDIA)
#   mgc virtual-machine instances create --help
#   mgc network security-groups --help       -> liberar TCP 8000 só para o IP do cliente (GCP southamerica-east1)
# e ajustar as variáveis abaixo.
#
# Uso: VLLM_API_KEY=... CLIENT_IP=x.x.x.x infra/magalu/create_vm.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

: "${VLLM_API_KEY:?defina VLLM_API_KEY}"
NAME="${NAME:-tema7-c5b}"
REGION="${REGION:-br-se1}"
MACHINE_TYPE="${MACHINE_TYPE:?defina MACHINE_TYPE (ver machine-types list)}"
IMAGE="${IMAGE:?defina IMAGE (ver images list)}"
SSH_KEY_NAME="${SSH_KEY_NAME:?defina SSH_KEY_NAME (mgc virtual-machine ssh-keys / profile ssh-keys)}"

export MODEL="${MODEL:-Qwen/Qwen2.5-3B-Instruct}" VLLM_VERSION="${VLLM_VERSION:-0.33.0}"
export MAX_MODEL_LEN="${MAX_MODEL_LEN:-4096}" MAX_NUM_BATCHED_TOKENS="${MAX_NUM_BATCHED_TOKENS:-512}"
export MAX_NUM_SEQS="${MAX_NUM_SEQS:-64}" VLLM_API_KEY
export REPO_URL="${REPO_URL:?defina REPO_URL (repositório público do projeto)}"

RENDERED="$HERE/user-data.rendered.yaml"   # no .gitignore
envsubst '${MODEL} ${VLLM_VERSION} ${MAX_MODEL_LEN} ${MAX_NUM_BATCHED_TOKENS} ${MAX_NUM_SEQS} ${VLLM_API_KEY} ${REPO_URL}' \
  < "$HERE/cloud-init.yaml" > "$RENDERED"

date -u +"%Y-%m-%dT%H:%M:%SZ create $NAME" >> "$HERE/../../results/magalu_events.log"
mgc virtual-machine instances create \
  --name "$NAME" \
  --machine-type.name "$MACHINE_TYPE" \
  --image.name "$IMAGE" \
  --ssh-key-name "$SSH_KEY_NAME" \
  --user-data "$(base64 < "$RENDERED" | tr -d '\n')" \
  --region "$REGION"

echo "Criada. Acompanhe: mgc virtual-machine instances list --region $REGION"
echo "Depois: liberar a porta 8000 só para ${CLIENT_IP:-<IP do cliente>} e testar curl http://<ip>:8000/health"
echo "APAGAR AO FIM: mgc virtual-machine instances delete <id> --region $REGION (e registrar em results/magalu_events.log)"
