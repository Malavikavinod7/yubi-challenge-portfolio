.PHONY: run test bench
run:
	docker build -t yubi-portfolio .
	docker run --rm -v "$(CURDIR)/results:/app/results" yubi-portfolio

test:
	python -m unittest discover -s tests -v

bench:
	PYTHONPATH=src python -m portfolio --bench
