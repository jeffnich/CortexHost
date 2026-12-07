.PHONY: eval eval-test eval-candidates

# Cortex eval harness. Env: see evals/README.md.
eval:
	python -m evals.run

eval-test:
	python -m pytest -q evals/tests

eval-candidates:
	python -m evals.gold_candidates
