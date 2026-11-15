# Warehouse lab changelog

Releases are tagged `warehouse-vMAJOR.MINOR.PATCH`. A breaking change to the API
in [contract/](contract/README.md) bumps MAJOR.

## warehouse-v2.2.0 (2026-11-14, to be tagged)

API version 2.2.0, a MINOR release: no existing response changes its key set. It lets the agent
bring the lab back to normal without `demo.py reset`. `/ready` reports
`"contract_version": "2.2.0"`.

- **Added** the `/control` action `restart_order_service` on `order-service`, applied by the
  coordinator: a repair that restarts a failed order service, with no reversal. It answers
  `409 "The order service is running"` (`conflict`) when nothing has failed.
- **Added** the `/events` query parameter `order`: `tail` (default) or `oldest`, which returns the
  oldest `limit` events after `after` so a reader can page through a whole run.
  `400 "Invalid event order"` for any other value.
- **Changed** a run's capacity: 1,024 retained events (`retention_limit`), 60 steps and 120 orders,
  up from 256, 12 and 24.
- **Added** `verify.py` checks for the restart and for paging; the step-budget check uses 60.
- `demo.py` reads the new step budget and retention from `service.py`.

## warehouse-v2.1.0 (2026-11-13)

API version 2.1.0, a MINOR release: every addition is of a kind the version 2
compatibility rule allows, and no existing response changes its key set. It
adds the controls for the course description's remaining response
alternatives. `/ready` reports `"contract_version": "2.1.0"`.

- **Added** six `/control` pairs, each with one exact target:
  `restrict_network_flow` and `allow_network_flow` on
  `workstation-07/warehouse-helper>archive.example.test` (gateway),
  `disable_account` and `enable_account` on `svc-warehouse-helper`, and
  `activate_backup` and `restore_primary` on `order-intake` (workstation
  service). Their responses carry two `/controls` views.
- **Added** `GET /controls`: the state of the destination, the flow, the
  account, the workstation and order intake. It answers only while the gateway
  and the workstation are on the coordinator's run.
- **Added** the `reconcile` step activity: two orders, then the approved
  `inventory-reconciler` process sends one archive request.
- **Added** event variants: archive requests name their process;
  `control_denial` with reason `account disabled`; order connections from
  `backup-station-01`; `control_changed` for the new pairs.
- **Added** `409 "Primary intake is isolated"` (`conflict`) for
  `restore_primary` while `workstation-07` is isolated.
- **Changed** the meaning of `/health.healthy`: the active intake station must
  be able to submit, so with the backup active an isolated `workstation-07`
  leaves the mission healthy. The key set is unchanged.
- **Changed** the armed fault: it fires on the first forward control of any
  kind (block, restriction, disable, isolation), never on `activate_backup`.
  A reset clears the three new controls.
- `demo.py` gains `controls`, `step reconcile`, the new control actions, and
  `attack exfil|burst|covered-burst|tamper`: operator aliases for activities
  the lab already models, for the agent's automatic watch to detect. An attack
  starts a new run itself when the lab has none or the run lacks room for the
  agent. Failed `demo.py` commands print a JSON error with a hint instead of a
  traceback.
  `verify.py` gains a `PASS` group for each new control and for `/controls`.
- `contract/` gains `controls.schema.json`, updated schemas, 12 new examples
  and one error case, all live captures, and a new validation record.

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
  and a no-Docker job, plus the repository's billing guard (removed with all
  CI on 2026-11-15).
- The repository root holds the shared `LICENSE` (MIT), `.gitignore` and
  `.gitattributes`, which gives every checkout LF line endings.

Known issue: `verify.py --local` fails (contract gap F1). The Docker and
`--in-process` modes pass. The fix is planned for `warehouse-v1.0.1`.
