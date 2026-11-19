# Collection pipeline

The collection tools acquire help text from reviewed source and command plans,
preserve the original bytes, and write a receipt with source, command, runtime,
and content hash. They invoke harvested tools only inside the constrained runtime,
not directly on the host.

Python sources use isolated, hash-locked environments. Container collection is
offline, non-root, and bounded by runtime and output limits. The
[collection design](../docs/COLLECTION_DESIGN.md) describes the isolation and
receipt requirements.

The public repository excludes captured help, annotation packets, project plans,
and research manifests. Supply data only when you have the right to collect and
use it, and review source-specific redistribution terms before publishing captures.
