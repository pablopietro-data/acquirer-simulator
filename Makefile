.PHONY: demo test api

demo:
	python3 scripts/run_all.py

test:
	python3 -m unittest discover -s tests -t . -v

api:
	python3 -m acquirer --port 8080
