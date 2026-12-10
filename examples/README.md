# HelpCat example

[demo-help.txt](demo-help.txt) is a short, synthetic help page.
[demo-catalog.json](demo-catalog.json) shows the resulting catalog with exact
source spans.

## Try HelpCat

Run from the repository root with Python 3.13 and uv.

```sh
uv run --locked --no-dev helpcat parse examples/demo-help.txt --command helpecho > /tmp/helpcat-demo.json
uv run --locked --no-dev helpcat query /tmp/helpcat-demo.json --flag=--output
```

The query returns the matching option and its evidence. The example uses
the default rules parser.
