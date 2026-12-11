# What the command model receives

Commander uses a local model to propose structured command arguments. It validates
the proposal before showing it for approval. A **plan** means command paths, option
values, operands, and step order. It is not a project plan or an autonomous agent's
work list.

## The request sent to the server

[`model_client.py`](../src/helpcat/model_client.py) sends two messages to the loopback
endpoint `127.0.0.1:PORT/v1/chat/completions`:

```json
{
  "messages": [
    {"role": "system", "content": "Instructions below plus selected catalog JSON"},
    {"role": "user", "content": "The user's request"}
  ],
  "temperature": 0,
  "max_tokens": 384,
  "cache_prompt": true,
  "response_format": {
    "type": "json_schema",
    "json_schema": {"name": "command_plan", "schema": "The request-specific schema"}
  }
}
```

The strings above are explanatory placeholders. The real `schema` is an object that
limits command paths, options, and input values. `--no-prompt-cache` sets `cache_prompt`
to false. The client sends no tool definitions, tool calls, conversation history,
directory listing, or file contents. Values written in the request and selected help
descriptions can be part of the model context.

This describes the Commander client payload. The server applies its model's chat
template. Token caching can reuse a prompt prefix; it does not add Commander chat
history.

## How help is selected

Commander performs this lookup in Python **before** calling the model:

1. Load the saved tool snapshot and read supported usage forms.
2. Match request words against command paths and descriptions. Add a small set of
   related words, such as `list` and `ls`.
3. Rank at most seven command forms per instruction. Prefer one exact nested command
   phrase when the request names it clearly.
4. Start with up to four matching options per form. Bind explicit values, such as a
   line count; add their options even if they were outside those four. Remove options
   that conflict with the bindings.
5. Build a JSON schema for the remaining choices. Send usage forms and shortened
   descriptions rather than every complete help page.

For example, “Show the first 5 lines of counts.txt using head” selects `head`, can bind
its documented line-count option to `5`, and keeps `counts.txt` as a supplied input.
The model fills the offered shape. The compiler checks the result against the saved
form and the request. Explanations shown to the user come from the saved help, with
source lines where available.

This is rule-based word matching. There is no vector search and no model-driven
catalog lookup. A missed candidate cannot be recovered by the model asking for more
help. Naming a tool or indexing a specific subcommand can make the choice clearer.

## Exact system prompt templates

These templates live in [`model_prompts.py`](../src/helpcat/model_prompts.py).
Placeholders below are filled for each request. The JSON schema is sent separately
from the system text.

### General command request

```text
Return JSON, not prose. For a clear request fill steps, in order, and leave question empty. Example shape: {example}. Use the full catalog key as path. Copy input values verbatim. Options map flag names to null for switches or to the user-supplied string value. Include any option needed for the requested output format or mode. Leave unrelated options out and include every input file requested for each step. {generated_script_note}Use a documented switch that handles cleanup as part of an operation when available. If information is missing, use empty steps and ask one short question. Your plan must cover the requested actions in order: {actions}. Catalog: {catalog_json}
```

A single-command example shape is:

```json
{"steps":[{"path":"tool action","args":["input"],"options":{}}],"question":""}
```

For multiple recognized actions, `steps` has required keys such as `step_1` and
`step_2`. `{actions}` lists the recognized actions. `{generated_script_note}` is empty
unless Commander supplies the supported literal `sed` expression; then it is:

```text
Use the supplied sed substitution expression and keep it before input files.
```

### Explicit ordered steps or a pipeline

```text
Return JSON. Map step_1, step_2, etc. to the instructions in order. Use the catalog path, exact inputs, and only the requested options. A switch maps to null. Include every named input file for its step. Leave question empty for a complete plan. Catalog: {catalog_json}
```

Each step receives its own selected catalog. A pipe receiver must have a documented
standard-input form. The full workflow is checked before execution.

### Git recipe request

```text
Return a JSON plan using only catalog commands and flags. Short status: {"steps":[{"command":"status","options":{"--short":null},"paths":[]}]}. Use one step, or two steps for add followed by commit. For add, copy each requested filename into paths. For commit, copy the requested message into options under -m. Use null for valueless flags and empty paths for other commands. Use -A only for an explicit request to stage everything, with no paths. For unclear requests ask a specific question, e.g. {"question":"Which file should I stage?"}. Catalog: {catalog_json}
```

Fixed recipes, such as the exact short-status request, can use saved help directly
without contacting the model.

## Limits and execution

Prompts and schemas do not establish that a command has the user's intended effect.
Commander checks offered paths, documented flags, argument counts, explicit inputs,
supported conflicts, and recognized action order. Unknown syntax or conditional
workflows without a supported state check are rejected.

`--preview` ends after review output. A confirmed run requires terminal input and
output and an inline `y` or `yes`. Execution uses argv directly. A printed shell
string is for review; it is not passed to a shell. Pipeline execution waits for every
stage and stops later `&&` groups after a failure.

See the [terminal guide](COMMANDER.md) for supported requests and the
[package guide](../src/helpcat/README.md) for the code path.
