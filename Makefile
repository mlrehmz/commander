.PHONY: check synthetic-diagnostic assembler-gate final-evaluation
check:
	uv run --locked --group dev --group research --group neural ruff check src tests collection/*.py collection/expansion/prepare_dataset.py collection/expansion/prepare_experiment_manifest.py collection/expansion/evaluate_dev.py collection/expansion/calibrate_dev.py collection/expansion/cv_rules_backstop.py
	uv run --locked --group dev --group research --group neural ruff format --check src tests collection/*.py collection/expansion/prepare_dataset.py collection/expansion/prepare_experiment_manifest.py collection/expansion/evaluate_dev.py collection/expansion/calibrate_dev.py collection/expansion/cv_rules_backstop.py
	uv run --locked --group dev --group research --group neural pytest -q
	uv run --locked python -m helpcat.experiment validate --manifest examples/synthetic-corpus/manifest.json

assembler-gate:
	@test -n "$(MANIFEST)" || (echo "Set MANIFEST to an authorized corpus manifest" >&2; exit 2)
	uv run --locked python -m helpcat.experiment assembler-gate --manifest "$(MANIFEST)"

final-evaluation:
	uv run --locked python -m helpcat.experiment final

synthetic-diagnostic:
	uv run --locked python -m helpcat.experiment pilot-diagnostic --manifest examples/synthetic-corpus/manifest.json
