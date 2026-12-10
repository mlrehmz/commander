# Collection design

The collection pipeline accepts a reviewed plan, starts a constrained runtime,
captures selected help output, and writes a receipt containing the source,
command, runtime, exit status, and content hash. It never runs harvested
executables directly on the host.

The normal path is:

1. Validate a plan that identifies the source, image, command, output stream, and
   accepted exit codes.
2. Build a fixed argument vector for the container runtime.
3. Capture output with bounded time and size limits.
4. Store the selected bytes and a receipt atomically.
5. Verify the receipt and source-specific redistribution terms before using or
   publishing the capture.

On timeout, output overflow, or runtime failure, the collector stops the
container and records a failed attempt without treating partial output as a
usable capture. A retry does not overwrite different bytes. The container runs
offline, without root privileges, with a read-only root and explicit resource
limits. Image and wheel downloads happen during environment preparation.

The receipt shape is defined by the [capture receipt schema](../corpus/contracts/capture-receipt.schema.json).
The repository includes collection code and the schema, but no source plans,
captured help pages, or receipt records. Reusing the pipeline requires authorized
inputs and a reviewed container image.
