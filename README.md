# HelpCat

Experimental evidence-based parsing of **supplied CLI help**. This implements the parser
and training-pilot stages of [the research protocol](docs/SPEC.md); the full model See
the comparison report for methods and documented results.md) for remaining gates.

Python 3.13 and uv are required.

```sh
uv sync --locked
uv run helpcat parse help.txt --command tar
cat help.txt | uv run helpcat parse - --command git --command commit
uv run helpcat query catalog.json --flag=-x
```

```python
from helpcat import ParserEngine, parse_help

engine = ParserEngine() # Load once and reuse. catalog = parse_help("Options:\n -v,
--verbose Details\n", command_path=("demo",), engine=engine) ```

JSON goes to stdout; diagnostics go to stderr. Parse exit codes: 0 for ok/partial, 1 for
failed extraction, 2 for invalid arguments/unreadable inputs. Query returns found,
not_found, or ambiguous; input catalogs must validate. Command scope is the supplied
invocation; no subcommand hierarchy is invented and no commands run.

Source fields have value, literal, evidence (line/start/end), rule and provenance. Lines
are one-based and columns are half-open zero-based Unicode characters. Null means
unknown. `takes_value` is null when arity is unknown. The schema ships inside the
package. Tabs stay in canonical text. Failed contract inputs have no canonical
interpretation and use an empty canonical text plus a diagnostic.

```sh
make check                         # Tests, properties, style, manifest validation
make synthetic-diagnostic              # Training-only regression report; no qualification
make assembler-gate                
make final-evaluation              
uv run --group research python -m helpcat.experiment train-crf
```

The last command requires the complete manifest and a passed assembler gate. For
exploratory CRF or neural parsing, use `--engine crf` or `--engine neural` with `--model
PATH --policy POLICY.json`; the policy must explicitly be experimental (`calibrated:
false`) and name engine `crf` or `neural` as selected. No trained weights are bundled.
Runtime rules do not import CRF or neural libraries. Calibrated release artifacts will
need a separate validated loader.

The repository includes a small, source-audited, agent-annotated training pilot. It does
not provide a full independent evaluation dataset.

Project documentation is maintained in this repository.

The repository includes a small, source-audited, agent-annotated training pilot. It does
not provide a full independent evaluation dataset.