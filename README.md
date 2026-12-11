# Commander

Commander turns supported plain language requests into terminal commands and shows the
local help behind each suggestion. You can preview the command and check its options
before deciding whether to run it.

[Quick start](#quick-start) · [How it works](#how-it-works) · [Docker preview](docs/DOCKER.md) · [CI checks](docs/CI.md) · [Research scope and limitations](#research-scope-and-limitations) · [Docs](#documentation)

## Quick start

From the repository root, with Git, Python 3.13, and [uv](https://docs.astral.sh/uv/),
index Git help and preview a command. This example needs no model server.

```sh
uv run --locked --no-dev cmd index git
uv run --locked --no-dev cmd :: --preview "Show a short Git status"
```

Excerpt from the preview with Git 2.56.1. Help line numbers vary by version.

```text
git status --short
  git status --short — “show status concisely” (git status -h, line 4)
```

See the [interactive review and cancellation](docs/COMMANDER.md#git-demo) or [install Commander for use from any directory](docs/COMMANDER.md#install-for-use-from-any-directory).

## How it works

1. **Index.** HelpCat turns help text into a validated catalog. Each extracted
   value retains its source text and span. See the [sample input](examples/demo-help.txt)
   and [resulting catalog](examples/demo-catalog.json).
2. **Propose and validate.** Commander uses built-in recipes for some requests
   and a local model for other supported requests. It checks proposals against
   recognized usage forms in the saved help. Read the
   [model prompts and context selection](docs/MODEL_PROMPTS.md) for what the model sees.
3. **Review.** Commander shows the command and supporting help. Running a
   suggested command requires confirmation in the terminal.

Start with the [architecture and diagrams](docs/ARCHITECTURE.md) or [try the HelpCat parser on its own](examples/README.md#try-helpcat).

## Research scope and limitations

HelpCat uses a deterministic parser by default. Experimental CRF and CPU neural taggers
share its assembler. The research reports describe a training-only pilot and later
development comparisons; they are not independent release evaluations. Captured help,
annotations, manifests, and model weights are not included in this publication. The only
corpus fixture is synthetic. See the [comparison report](docs/COMPARISON.md) and
[dataset notes](docs/DATASHEET.md).

## Documentation

- [Commander guide](docs/COMMANDER.md) for supported Git and Docker examples, cache management, and local model setup.
- [Continuous integration](docs/CI.md) for the GitLab pipeline and local checks.
- [Documentation index](docs/README.md) for the catalog format, collection and research methods.
- [Reproduction and checks](#reproduction-and-checks) for maintainers.

### Reproduction and checks

Run `uv sync --locked --all-groups`, then `make check` for lint, tests, and validation
against the synthetic fixture. `make synthetic-diagnostic` exercises the same fixture
and is not a historical pilot result. Reproducing the research reports requires
separately authorized inputs. See the [dependency profiles](docs/DEPENDENCIES.md).

## Licensing and data

The source code is covered by the repository's [MIT license](LICENSE). Captured help,
annotations, and dependency packages are not relicensed by it. This publication includes
no captured corpus or trained model. See the [data policy](docs/DATA_SAFETY.md) and
[third-party notices](collection/licenses.json).
