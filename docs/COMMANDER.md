# Commander terminal guide

## Git demo

From the repository root, index the installed Git help and ask for a short
status. This example needs Git, Python 3.13, and uv.

```sh
uv run --locked --no-dev cmd index git
uv run --locked --no-dev cmd :: --preview "Show a short Git status"
uv run --locked --no-dev cmd run "Show a short Git status"
```

In this session with Git 2.56.1, pressing Enter at the prompt cancelled the run.
Help line numbers can vary with the installed Git version.

```text
── Suggested command
git status --short

── Indexed help
  git status — usage: git status [<options>] [--] [<pathspec>...]
  git status --short — “show status concisely” (git status -h, line 4)

Run this command? [y/N]
Cancelled
```

Commander indexes trusted installed tools by invoking their help commands in
a temporary directory with a reduced environment. HelpCat can also parse
supplied help text without invoking the tool. For model-assisted requests,
Commander sends the request and selected help context to the local server.
The form checks cover recognized syntax. Review the effect of the proposed
command and its arguments before confirming.

## Install for use from any directory

Install the two shortcuts once from the repository checkout:

```sh
uv tool install --editable .
```

Both `cmd --help` and `commander --help` work from any directory once the
uv tool directory is on your PATH. Use `uv tool uninstall helpcat` to remove
the installed commands. Use `cmd remove TOOL` before uninstalling to remove
individual saved catalogs.

## Docker examples

Index Docker once, list what Commander has saved, then try a request:

```sh
cmd index docker
cmd list
cmd "List all containers"
cmd :: --preview "List all containers"
cmd explain docker container ls --flag=--all
```

The Docker help catalog stays on disk between commands, so ordinary requests
do not re-index Docker. `cmd index docker` refreshes it when Docker is updated.

These commands run Commander on the host and read help from the installed
Docker client. Indexing, previews, and explanations work without daemon access
or a model. A natural-language request shows the proposed command, its
documented usage and option explanations, then asks `Run this command? [y/N]`
on the same screen. Type `y` and press Enter to run. An empty answer cancels.
The terminal preview groups the command and its help. Redirected previews
start with the command text for easy copying.
Confirmed Docker runs require access to the daemon. The two container listing
phrases use the catalog directly. Other requests can use the local model to
build a plan from indexed help:

```sh
cmd "Inspect the Docker image alpine:3.20"
```

The planner selects documented command paths and fills options and positional
arguments. Commander shows its current stage while it searches the catalog,
asks the model to fill a constrained plan, and checks every path, option, and
argument against indexed help. A live spinner shows elapsed planning time in an
interactive terminal. Help descriptions and usage are printed below the
command with their source line when available. To browse a command's indexed
options, run `cmd inspect docker container ls`. Hover over an option in a
terminal that reports mouse movement, or use the arrow keys. Click also
selects an option where mouse clicks are supported. Press Esc to close.
When the terminal cannot show the inspector, Commander prints the indexed
explanations. `cmd explain` looks up a specific option. For a sequence of explicit
recognized actions, such as pulling and then inspecting an image, each
instruction gets a required step.

This lookup runs in Commander before the model call. The model cannot search the
catalog or ask for more help. Read the [exact system prompts and context selection](MODEL_PROMPTS.md)
for the full request format and its limits.

The same confirmation applies to `cmd run`. Review output and confirmation
input must both be attached to a terminal. Use `cmd :: --preview "..."` to
show the validated command without asking to run it.
Progress and completion messages are colored when stderr is a terminal; use
`NO_COLOR=1` to disable colors.

Commander also supports a confirmed temporary container workflow for an
official Docker Hub image:

```sh
cmd run 'Pull the official docker.io/library/hello-world:latest image from Docker Hub. Run it once so I can see the hello message. Remove the temporary container after it exits, then remove the image only if this run pulled it for the first time.'
```

This workflow previews the plan, then checks local image state after
confirmation. It reuses an existing image for the conditional cleanup form.
After a new pull it runs the resolved image ID, removes the temporary container
on exit, and removes the tag only if the tag still resolves to that image.
Other conditional workflows need a corresponding runtime check before
Commander can preview or execute them.

Two shorter Docker requests also work with the saved catalog:

```sh
cmd :: --preview "docker pull hello-world image from Docker Hub then run it"
cmd :: --preview "docker delete the images in example/"
```

The first reuses the named image for both steps. The second reads the local
Docker image list and shows the exact tags under the requested namespace.
Run the request without `--preview` to review and confirm those commands.

To preview commands for another installed tool, index its help. For example:

```sh
cmd index uv cache dir
cmd "Show where uv stores its cache"
```

Run the local model server before the last command. Indexing checks that
the usage line matches the supplied path. Indexing another path for the
same tool adds a page to its catalog. You can also supply captured help with
`--help-file PATH`. Name the tool in the request or use
`cmd :: --tool uv "Show where the cache is"` to select it explicitly.
Imported tools currently support previews from recognized usage forms.
When help lists alternate forms, Commander checks the flags and positional
arguments against the selected form and prints the matching synopsis. For
example, `wc --files0-from=F` takes its file list through the flag, while the
ordinary form takes filenames as positional arguments.
When the request does not name a tool, Commander can choose a clear match from
the indexed help catalogs. For example, this request selects `head` and its
documented line-count option:

```sh
cmd index head
cmd "Show the first 5 lines of data.txt"
```

For a direct replacement request, Commander builds a `sed` substitution
expression from the requested old and new text:

```sh
cmd index sed
cmd "Replace every occurrence of old with new in data.txt using sed."
```

For an ordered preview across indexed tools, name the tool in each step and
separate the steps with `then`.

```sh
cmd index wc
cmd index jq
cmd "Use wc to count only the lines in counts.txt, then use jq to output the raw value of filter '.name' from config.json."
```

Each step uses its own catalog and inputs. Commander validates every step
before showing the complete preview. The `&&` between commands runs the
next command only if the previous command succeeds when pasted into a shell.

Use “pipe its output into” when the next command should read from standard
input. Commander checks that the indexed help documents that input mode.
During a confirmed run, any failed stage makes the pipeline fail and stops
later steps.

```sh
cmd index base64
cmd "Encode payload.bin with base64, then pipe its output into wc to count its bytes."
```

If help requires a selection mode, Commander checks that the plan uses one
of the documented options. This example selects the second comma-delimited
field.

```sh
cmd index cut
cmd "Use cut to select field 2 with delimiter ',' from data.csv."
```

To index your installed Git version:

```sh
uv run --locked commander index git
```

Commander shows a colored progress bar in a terminal, the current discovery
depth, the number of pages processed in that batch, and the latest result.
Percentages restart for each depth as new paths are discovered. The summary
reports parsed pages, partial catalogs, option records, spellings, conflicts,
and skip counts. Any skipped help pages and their reasons appear after the
indexing summary, keeping the progress display readable. Use `NO_COLOR=1`
for a progress bar without colors. Piped logs stay plain.

The catalogs are separate files under
`${XDG_CACHE_HOME:-$HOME/.cache}/commander/`. Run the index again after updating
the tool. Use `cmd list` to see each catalog's tool version, page counts,
index or last-saved time, and disk size. Use `cmd remove docker` to remove one catalog;
Commander asks before deleting it. Add `--yes` only when removal is intentional
and non-interactive. `cmd --catalog PATH list` and
`cmd --catalog PATH remove --yes` manage a catalog at a custom path.

This saved help catalog is separate from model prompt caching. The catalog is
persistent on disk. Prompt reuse is a request to the local llama.cpp server to
reuse prompt tokens while that server stays running; it is not another catalog
file and it is lost when the server stops. `--no-prompt-cache` disables that
request for the current run.

The Git adapter reads root and built-in short help in a temporary directory
with Git configuration isolated. It records nested paths advertised in usage
lines. The Docker adapter follows advertised built-in commands and fetches a
separate help page for each discovered path. Entries marked as plugins, such as
Compose and Buildx, are omitted from the crawl. Both use up to four workers
by default. Use `--jobs 1` to process pages serially.

Inspect a command's documented conflicts directly from the saved catalog:

```sh
uv run --locked commander rules git commit
```

For example, a single usage form containing `[-F <file> | -m <msg>]` shows
that the two message sources are alternatives. Commander shows the original
line and checks extracted conflicts when both options appear in a plan. An
empty result means this extractor found no supported conflict pattern.

Start the [CPU Inference Lab server](https://github.com/mlrehmz/cpu-inference-lab)
with `bash scripts/practical-serve.sh` in its checkout. Commander uses its
loopback chat endpoint on port 8080 by default. Pass `--port PORT` after `::`
if the server uses another port.

Commander requests prompt reuse by default. Keep the same local server
running so it can reuse a common prompt prefix between requests. The lab's
pinned llama.cpp build honors Commander's request even when the server
defaults to no prompt reuse. To request a run without prompt reuse, pass
`--no-prompt-cache` after `::`.

```sh
uv run --locked commander :: "Show a short Git status"
uv run --locked commander :: 'Stage README.md and commit it with message "Update docs"'
```

The exact "Show a short Git status" request uses the catalog directly and
works with the model server stopped. Other supported Git requests use the
local model to propose a structured plan. Commander checks the plan against
the installed Git catalog and its supported command forms, quotes each shell
argument, and asks before execution. Flag explanations quote the help and
give a line number. The demo supports explicit paths or all changes for
staging, commits with a message, status, and plain commit history. Command
validation covers these forms. Use `--preview` to review without running.
