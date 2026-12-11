# HelpCat documentation

For a quick overview, start with the [project README](../README.md), then see the
[architecture](ARCHITECTURE.md) and [development results](COMPARISON.md).

## Use the parser

- [Project overview, installation, and examples](../README.md)
- [Dependencies and install profiles](DEPENDENCIES.md)
- [Catalog and parsing specification](SPEC.md)

## Use Commander

- [Terminal assistant, indexed-help cache, and command review flow](COMMANDER.md)
- [Exact model prompts and catalog context selection](MODEL_PROMPTS.md)
- [GitLab CI pipeline and local checks](CI.md)
- [Source modules and their responsibilities](../src/helpcat/README.md)

## Understand the design and research

- [Architecture and component boundaries](ARCHITECTURE.md)
- [Registered experiment protocol](PREREGISTRATION.md)
- [Historical development comparison](COMPARISON.md)

## Work with data

- [Data safety, contracts, and lineage](DATA_SAFETY.md)
- [Collection design](COLLECTION_DESIGN.md)
- [Collection tools](../collection/README.md)
- [Manifest pipeline](../collection/expansion/README.md)
- [Annotation guidelines](ANNOTATION_GUIDELINES.md)
- [Dataset datasheet](DATASHEET.md)

## Model and results artifacts

- [Model card](MODEL_CARD.md)
- [Semantic inference rules](SEMANTIC_RULES.md)
- [Pilot-only diagnostic](PILOT_DIAGNOSTIC.json)

The pilot diagnostic is a historical training regression artifact, not an
evaluation report and not reproducible from the included synthetic fixture.
