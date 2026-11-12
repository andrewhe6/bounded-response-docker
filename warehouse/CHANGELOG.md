# Warehouse lab changelog

Releases are tagged `warehouse-vMAJOR.MINOR.PATCH`. A breaking change to the API
in [contract/](contract/README.md) bumps MAJOR.

## warehouse-v2.0.0 (2026-11-11)

API version 2. It adopts lab gaps G1, G2 and G4: lab pull request #4 merged
their code into `main` after `warehouse-v1.0.1`, and this release gives it a
contract. **Breaking** for every version 1 consumer that checks exact key sets.
The agent's warehouse code is one of them: use `warehouse-v1.0.1` with the agent
until its plan task C2 moves it to version 2.

- **Breaking:** `GET /ready` adds `contract_version` (`"2.0.0"`) and `peers`,
  each peer's run ID, `null` for a peer that restarted and has not been reset
  (G1).
- **Breaking:** `POST /control` and `POST /operator/step` responses add
  `event_sequence`, `{"after": n, "last": m}`, the range of events the call
  produced (G2).
- **Breaking:** every error body adds a machine-readable `code`, plus `peer` and
  `cause` for a failure in a chain of service calls (G4). Messages and statuses
  are unchanged.
- **Changed** `contract/` to version 2: schema IDs
  `urn:bounded-response-docker:warehouse:v2:*`, the four changed schemas, an
  error catalog with every code, the compatibility rule for 2.x releases,
  recaptured examples and a new validation record.
- **Added** drift checks to `verify.py`. It asserts the exact key sets of
  `/ready`, a `/control` response, a step response and an error body, in all
  three modes.
- Requests, routes, events, `/health`, `/rules` and `/events` are unchanged, and
  so are `demo.py`, `compose.yaml` and the `Dockerfile`.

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
