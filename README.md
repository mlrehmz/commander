# Commander and HelpCat

Commander turns a plain-language request into a reviewed terminal command. It uses the
local model to choose from indexed command help, checks the resulting command against
that help, explains documented options, and waits for your confirmation before it runs
anything.

HelpCat is the parser underneath Commander. It turns CLI help text into validated JSON
catalogs while keeping source evidence for extracted fields.

## Try Commander

Requires Python 3.13, [uv](https://docs.astral.sh/uv/), and the CLI you want to
use. From a checkout, install the `cmd` and `commander` shortcuts:

```sh
uv tool install --editable .
```

Index a tool's installed help, then ask for a command:

```sh
cmd index docker
cmd "List all containers"
```

Commander prints the command and its help-backed notes. Type `y` and press Enter to run
it. Any other answer cancels. To preview without running:

```sh
cmd :: --preview "List all containers"
cmd explain docker container ls --flag=--all
```

Simple built-in requests can use the saved catalog directly. General requests need the
local model server from the [CPU Inference Lab](https://github.com/mlrehmz/cpu-inference-lab):

Start the model server in the CPU Inference Lab checkout:

```sh
bash scripts/practical-serve.sh
```

Then, from any directory, index Git and make a request:

```sh
cmd index git
cmd "Stage README.md and commit it with message 'Update docs'"
```

Commander connects to the server's loopback endpoint on port 8080 by default.

## How command generation works

1. Commander searches the local catalog for documented command forms. 2. The model fills
a constrained JSON plan using only those forms and offered options. 3. Commander checks
paths, options, arguments, required inputs, and documented conflicts, then quotes the
shell command. 4. Commander prints indexed help descriptions and waits for confirmation.

The model does not execute shell text. Unsupported or ambiguous plans are rejected or
ask for clarification. Only an explicit `y` or `yes` runs a suggestion.

Index other installed tools before using them. Docker indexing follows the advertised
built-in command tree; imported tools can be indexed by help path or from a captured
help file. Saved catalogs live in `${XDG_CACHE_HOME:-$HOME/.cache}/commander/`.

## Scope and limitations

Commander v0.1 is an experimental CLI assistant. Its deterministic compiler supports
documented usage forms that HelpCat can parse. This does not cover every CLI syntax or
every natural-language request. A tool must be installed and indexed, and general
planning needs the local model server. Plain terminals do not support mouse-hover
explanations, so Commander prints available help under the preview and provides `cmd
explain` for individual options.

The Docker Hub workflow can pull an official image, run it in a temporary container, and
remove the image only when the current run pulled it. Other conditional workflows are
rejected until Commander has a matching runtime state check.

## Research scope and limitations

Development measurements in this repository are descriptive; they do not establish independent evaluation or release accuracy. The documentation records the methods, data limitations, and results.

## Development checks

```sh
uv sync --locked --all-groups
make check
```

`make check` runs lint, formatting, tests, and the pilot-manifest validator.

## License

The project source is distributed under the MIT License. Captured help text remains
third-party material and is not relicensed by this project.