# Collection tooling
  
  This directory contains optional tools for preparing and validating collection
  inputs. A typical workflow reviews project identity, command scope, source family,
  and proposed split; captures help under the controls in [collection/README.md](../README.md);
  then validates source receipts, hashes, annotations, and manifests before use.
  
  Project plans, raw help captures, receipts, project-specific annotations, and
  collection manifests are not distributed in this repository. The synthetic fixture
  exists only to exercise parser and audit code; it is not suitable for training or
  evaluation. Collection requires independently authorized inputs and source-specific
  redistribution review. See the [collection design](../../docs/COLLECTION_DESIGN.md)
  and source-specific data contract.
  
  Run `make check` for repository checks. Collection also requires Podman and the
  collection-specific locked dependencies.
  