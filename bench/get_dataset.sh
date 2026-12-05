#!/usr/bin/env bash
# Baixa o ShareGPT usado pelo vllm bench (~670 MB). Rodar na VM do cliente.
set -euo pipefail
mkdir -p data
URL="https://huggingface.co/datasets/anon8231489123/ShareGPT_Vicuna_unfiltered/resolve/main/ShareGPT_V3_unfiltered_cleaned_split.json"
[[ -f data/ShareGPT_V3_unfiltered_cleaned_split.json ]] || curl -L --fail -o data/ShareGPT_V3_unfiltered_cleaned_split.json "$URL"
sha256sum data/ShareGPT_V3_unfiltered_cleaned_split.json 2>/dev/null || shasum -a 256 data/ShareGPT_V3_unfiltered_cleaned_split.json
