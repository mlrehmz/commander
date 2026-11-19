.PHONY: check assembler-gate final-evaluation
check:
	uv run --locked --group dev --group research ruff check src tests
	uv run --locked --group dev --group research ruff format --check src tests
	uv run --locked --group dev --group research pytest -q
	uv run --locked python -m helpcat.experiment validate --manifest examples/synthetic-corpus/manifest.json

assembler-gate:
	@test -n "$(MANIFEST)" || (echo "Set MANIFEST to an authorized corpus manifest" >&2; exit 2)
	uv run --locked python -m helpcat.experiment assembler-gate --manifest "$(MANIFEST)"

final-evaluation:
	uv run --locked python -m helpcat.experiment final
