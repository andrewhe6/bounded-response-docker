# Warehouse lab changelog

Releases are tagged `warehouse-vMAJOR.MINOR.PATCH`. A breaking change to the API
in [contract/](contract/README.md) bumps MAJOR.

## warehouse-v1.0.1 (2026-11-10)

- **Fixed** `verify.py --local` (contract gap F1). The verifying process now
  receives the local peer URLs, so its stale-write checks reach the local
  services instead of Docker host names. Only the test harness changed; the
  services behave exactly as in `warehouse-v1.0.0`.

## warehouse-v1.0.0 (2026-11-10)

First release in its own repository, bounded-response-docker, in the
`warehouse/` folder. The lab behaves exactly like the code extracted from the
agent repository.

- **Extracted** from `andrewhe6/bounded-response-agent`, folder
  `environments/docker_demo`, with `git subtree split`. Lab commit `6ac60db` is
  agent commit `cb27139`, the code that produced warehouse evidence W01–W09. It
  joined the repository's initial commit at the root, then moved into
  `warehouse/`. `service.py`, `demo.py`, `verify.py`, `compose.yaml`,
  `Dockerfile` and `.dockerignore` are byte-identical to it.
- **Added** `contract/`, the warehouse API v1 specification, with JSON Schemas
  and examples. Its file hashes are LF-based, and its schema IDs are
  `urn:bounded-response-docker:warehouse:v1:*`.
- **Rewrote** the README as a quick start and a short summary that run from
  this folder. Its detailed operating notes moved to `docs/lab-guide.md`. Notes
  for agent developers moved to the agent repository's
  `docs/warehouse-integration.md`.
- **Added CI** on a self-hosted runner only: `warehouse.yml`, with a Docker job
  and a no-Docker job, plus the repository's billing guard. See
  [CI_SETUP.md](../CI_SETUP.md).
- The repository root holds the shared `LICENSE` (MIT), `.gitignore` and
  `.gitattributes`, which gives every checkout LF line endings.

Known issue: `verify.py --local` fails (contract gap F1). The Docker and
`--in-process` modes pass. The fix is planned for `warehouse-v1.0.1`.
