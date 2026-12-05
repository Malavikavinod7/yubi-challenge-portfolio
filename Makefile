.PHONY: run test bench stress scale
run:
	docker build -t yubi-portfolio .
	docker run --rm -v "$(CURDIR)/results:/app/results" yubi-portfolio $(ARGS)

test:
	uv run --locked --group test python -m unittest discover -s tests -v

bench:
	PYTHONPATH=src python -m portfolio --bench

stress:
	uv run --locked -- python -m portfolio.stress

scale:
	uv run --locked -- python -m portfolio.scale
