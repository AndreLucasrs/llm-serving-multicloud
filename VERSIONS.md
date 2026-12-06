# Versões fixadas

Coluna "medido" preenchida em 05/12/2026 a partir de `~/versions.txt` de cada réplica
(`results/<cenario>/versions_<cluster>.txt`). Se algo mudar no meio dos experimentos,
registrar aqui com a data e citar como ameaça à validade.

| Componente | Fixado em | Medido | Onde é fixado |
|---|---|---|---|
| SkyPilot | 0.14.3 (YAMLs validados localmente com esta versão) | 0.14.3 | `pip install skypilot[aws,gcp]==…` na máquina local |
| vLLM (servidor e `vllm bench`) | 0.33.0 (02/11/2026; mesma versão no teste local em CPU, imagem `vllm/vllm-openai-cpu:v0.33.0-arm64`) | 0.33.0 em todas as 11 réplicas (C0L, C1L, C1b, C2, C3 e pilotos) | `VLLM_VERSION` em `infra/*.yaml` e `infra/magalu/create_vm.sh` |
| Python das réplicas e do cliente | 3.12 (uv) | 3.12 (fixado pelo `uv venv --python 3.12`; não gravado no `versions.txt`) | `infra/*.yaml` |
| PyTorch / CUDA | o que o vLLM puxar | torch 2.14.0+cu130, CUDA 13.0 (todas as réplicas) | `versions.txt` |
| Driver NVIDIA | o da imagem de cada nuvem | 580.178.04 (AWS e GCP, todas as réplicas) | `versions.txt` (nvidia-smi) |
| Modelo | `Qwen/Qwen2.5-3B-Instruct` | revisão (commit HF): não registrada (baixada a versão mais recente no setup de cada réplica, 02 a 04/12/2026) | `MODEL` |
| Dataset | ShareGPT_V3_unfiltered_cleaned_split.json (641 MB) | sha256: 35f0e213ce091ed9b9af2a1f0755e9d39f9ccec34ab281cd4ca60d70f6479ba4 (baixado em 28/11/2026) | `bench/get_dataset.sh` |
| GPU | NVIDIA L4 24 GB (AWS g6.xlarge, GCP g2-standard-4) | Magalu não usada (C5 não executado). L4 nas duas nuvens; AWS g6.2xlarge em C2/C3 (D10) | `resources.accelerators` |
| Parâmetros do vLLM | `--max-model-len 4096 --max-num-seqs 64 --seed 42`; orçamento 4096 (C0) / 512 | os fixados, mais prefix caching desligado e métricas por pedido; commit do código gravado em cada `meta.json` | `infra/replica.yaml` |
| Cliente | `vllm bench serve`, ShareGPT, `--seed 42 --ignore-eos`, 500 pedidos | 500 pedidos; semente 42+k na repetição k (`meta.json`) | `bench/run_scenario.sh` |
| Ambiente local da análise | Python 3.12, pandas, scipy, matplotlib (ver `.venv`) | ver `pyproject.toml` e `.venv` | `pyproject.toml` |

Para trocar a versão do vLLM: mudar `VLLM_VERSION` nos três YAMLs e no script da
Magalu **antes** do C0 e nunca depois.
