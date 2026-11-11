# Changelog

Versions are `vMAJOR.MINOR.PATCH`. A breaking change to the API in
[contract/](contract/README.md) bumps MAJOR.

## v1.0.0 (unreleased)

First release as its own repository. The lab behaves exactly like the code
extracted from the agent repository.

- **Extracted** from `andrewhe6/bounded-response-agent`, folder
  `environments/docker_demo`, with `git subtree split`. Lab commit `6ac60db` is
  agent commit `cb27139`, the code that produced warehouse evidence W01–W09.
  `service.py`, `demo.py`, `verify.py`, `compose.yaml`, `Dockerfile` and
  `.dockerignore` are byte-identical to it.
- **Added** `contract/`, the warehouse API v1 specification, with JSON Schemas
  and examples. Its file hashes are now LF-based; see its "Line endings" note.
- **Added** `LICENSE` (MIT), `.gitignore`, and `.gitattributes`, which gives
  every checkout LF line endings.
- **Rewrote** the README as a quick start and a short summary that run from the
  repository root. Its detailed operating notes moved to `docs/lab-guide.md`.
  Notes for agent developers moved to the agent repository's
  `docs/warehouse-integration.md`.
- **Added CI** on a self-hosted runner only: a Docker job and a no-Docker job,
  plus an offline check that no job can run on a GitHub-hosted runner. See
  [CI_SETUP.md](CI_SETUP.md).

Known issue: `verify.py --local` fails (contract gap F1). The Docker and
`--in-process` modes pass. The fix is planned for v1.0.1.
