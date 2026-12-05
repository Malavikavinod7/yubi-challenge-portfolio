.PHONY: run test bench stress scale
run:
	docker build -t yubi-portfolio .
	docker run --rm -v "$(CURDIR)/results:/app/results" yubi-portfolio $(ARGS)

test:
	UV_PROJECT_ENVIRONMENT=.venv/ci uv run --locked --group test --python 3.11 pytest -v

bench:
	PYTHONPATH=src python -m portfolio --bench

stress:
	UV_PROJECT_ENVIRONMENT=.venv/ci uv run --locked --python 3.11 python -m portfolio.stress

scale:
	UV_PROJECT_ENVIRONMENT=.venv/ci uv run --locked --python 3.11 python -m portfolio.scale
