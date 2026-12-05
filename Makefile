PY := .venv/bin/python
RESULTS ?= results
LEVEL ?= mid

.PHONY: setup test dryrun analyze figures cost clean-dryrun

setup:            ## cria o ambiente local (uv)
	uv venv --python 3.12 .venv
	uv pip install --python $(PY) fastapi uvicorn httpx numpy pandas scipy matplotlib pytest

test:             ## testes da análise
	$(PY) -m pytest -q

dryrun:           ## L10: ensaio completo local com servidores falsos (Gate G1)
	scripts/dryrun_local.sh

analyze:          ## tabelas, comparações e hipótese -> analysis/out/
	$(PY) analysis/stats.py $(RESULTS) --out analysis/out

figures:          ## 4 gráficos do artigo -> paper/figs/
	$(PY) analysis/figures.py $(RESULTS) --level $(LEVEL) --out paper/figs

cost:             ## custo/h por cenário e gasto real (results/usage.csv)
	$(PY) analysis/cost.py

clean-dryrun:
	rm -rf .dryrun
