# Scripts de orquestração usados nas execuções reais

Estes são os scripts que de fato subiram as VMs, rodaram os cenários e derrubaram tudo entre
28/11 e 05/12/2026. Ficam aqui como registro do procedimento, na ordem em que foram usados.
Os scripts reutilizáveis estão em `bench/`, `infra/` e `scripts/`; estes os chamam.

| Pasta | O que fez | Resultados |
|---|---|---|
| `0-teste-gcp/` | Primeiros testes de L4 no GCP (cota, org policy, falta de máquina) | evidências locais |
| `1-piloto/` | Piloto na AWS e no GCP: varredura de taxas, níveis de carga e SLO | `results/pilot*` |
| `2-hlote-C0L-C1L/` | H-lote: C0L (4096) e C1L (512) com prompts longos | `results/C0L`, `results/C1L` |
| `2b-hlote-retentativas-aws/` | Retentativas da H-lote quando faltou máquina | idem |
| `3-C1b-C2-C3-C4/` | H-lat e H-custo (C1b, C2, C3) e as 8 tentativas do C4 (SkyServe) | `results/C1b`, `C2`, `C3`, `C4/_falhas` |

Em cada pasta, `run*.sh` executa um cenário e `retry*.sh` repete o `run` até a nuvem entregar a
GPU, parando no prazo, no número de falhas ou no verificador de gasto (`scripts/aws_gasto.py`,
para quando a estimativa chega ao nível BLOQUEADO).

## Antes de rodar
- Credenciais: `aws login`, `gcloud auth application-default login`, `sky check`.
- `VLLM_API_KEY` no ambiente (nunca no código). Os scripts passam a chave ao SkyPilot com `--secret`.
- Scripts do GCP pedem `GCP_PROJECT` com o ID do projeto.
- Os scripts gravam estado (logs, `next.txt`, endereços) na própria pasta; esses arquivos não são versionados.

Desvios do plano e o que cada tentativa encontrou: `docs/DESVIOS.md`.
