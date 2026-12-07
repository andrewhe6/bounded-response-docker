# Warehouse lab changelog

Releases are tagged `warehouse-vMAJOR.MINOR.PATCH`. A breaking change to the API
in [contract/](contract/README.md) bumps MAJOR.

## warehouse-v3.5.0 (2026-12-06)

A MINOR release for the agent's area OPT (tasks OPT-2a and OPT-7, its decisions D74 and D81): three more controls
with their reversals, one change with no undo, and the adapter on agent contract 1.5.0. No existing route, key set,
event variant, status or message changes: the new controls are read back on a new route, `GET /more-controls`;
`/ready` reports `"contract_version": "3.5.0"`.

- **Added** `rate_limit_flow` on `workstation-07/warehouse-helper>archive.example.test` (reversal
  `lift_flow_rate_limit`): for five minutes (`RATE_LIMIT_SECONDS`, at most 300) the gateway holds the helper's
  uploads to 64 KiB a minute and lifts the limit itself, with a `control_changed` event from the coordinator.
- **Added** `quarantine_export` on `workstation-07/stock-export` (reversal `release_export`), and
  `end_sessions` on `svc-warehouse-helper@workstation-07` (reversal `allow_sessions`).
- **Added** `wipe_staged_export` on `workstation-07/stock-export`: deletes the quarantined export for good. It has
  no reversal, and answers `409 conflict` unless the export is quarantined and not yet wiped.
- **Added** the label `bounded-response.container: control` on the `workstation` service: the agent's
  container-level controls (its decision D80, task OPT-3) may disconnect it from `operations`, pause it or restart
  it, each only after a person approves it. No other service opts in, and nothing in the lab runs them.
- **Added** `GET /more-controls` (its schema in `contract/schemas/more-controls.schema.json`), the console's view
  of it, and `verify.py`'s group for the new controls in all three modes.
- **Changed** the adapter to agent contract 1.5.0 (the vendored `contract_kit`): the four new actions, the wipe
  with its `permanent_reason` and `requires` (`quarantine_export`, refused with `required_step_not_in_effect` until
  it holds) and its state in `/controls`.

## warehouse-v3.4.0 (2026-12-02)

A MINOR release for the agent's task SPEED-2 (its decision D72): the agent-contract adapter serves agent
contract 1.4.0. No route, key set, event variant, status or message of the lab's own API changes; `/ready` reports
`"contract_version": "3.4.0"`. It includes 3.3.1's label below.

- **Added** to the adapter: a read of `/events` may wait (`wait`, at most five seconds) for an event newer than
  `after`; the adapter checks the lab's `/events` four times a second, outside its lock, until one is there or
  the time is up. The agent sends `wait` only between its own scans, so it reads new events within a second.
- **Changed** the adapter's vendored `contract_kit` to the agent's 1.4.0 (with its types), so `/ready` on the
  adapter reports `"contract_version": "1.4.0"` (it reported 1.0.0); every answer it gave is still valid.
- `verify.py` checks a waiting read through the adapter, in all three modes.

## warehouse-v3.3.1 (unreleased)

A PATCH release: a Compose label only. The API, every route, key set, event variant, status and message is
unchanged, and `/ready` still reports `"contract_version": "3.3.0"`.

- **Added** the `bounded-response.attach` label on the agent-contract adapter,
  `contract:${WAREHOUSE_ADAPTER_PORT:-8769} exec:contract-control`: the agent's attach (its decision D67)
  then sends controls through `contract-control` in the adapter's container instead of over HTTP, with
  no question. A label adds no action, no automatic action and no pin.

## warehouse-v3.3.0 (2026-11-25)

API version 3.3.0, a MINOR release for the agent's section T (T5): one more step activity, modeled on a
technique the agent's coverage saw poorly (ATT&CK T1036.005, a borrowed name). Every existing route, key
set, event variant, status and message is unchanged. `/ready` reports `"contract_version": "3.3.0"`.

- **Added** the `masquerade` step activity and `demo.py attack masquerade`: a process named like the approved
  `inventory-reconciler`, running as `svc-warehouse-helper`, starts on `workstation-07` and uploads twice to
  the archive on the reconciler's approved flow. Only the account its `process_start` names gives it away.
  The account disable stops it (it never starts), a block denies its uploads, and the flow restriction (the
  helper's flow only) doesn't. No read route names the activity.
- **Added** a `verify.py` group for it, in every mode.

## warehouse-v3.2.0

API version 3.2.0, a MINOR release: a scoped identity and an optional service; every existing route,
key set, event variant, status and message is unchanged, and the lab's own token reaches every route
it did. `/ready` reports `"contract_version": "3.2.0"`.

- **Added** the **scoped adapter identity**: with `ADAPTER_TOKEN_PATH` set (Compose sets it), the
  coordinator writes a second token at boot into the `adapter-identity` volume, which only it and the
  adapter mount. It reaches `POST /control` and the `helper`, `reconcile` and `orders` steps; any other
  control or operator route answers `403 "Forbidden for the adapter identity"` (code `forbidden`,
  added to the error schema) and changes nothing.
- **Added** the **agent-contract adapter**, `adapter/`, behind the `agent-contract` profile: built from
  the bounded response agent's adapter template with its own vendored `contract_kit` (SOURCE.json), it
  serves the agent's contract 1.0.0 over this API on `127.0.0.1:8769` (or `WAREHOUSE_ADAPTER_PORT`).
  Events keep their IDs, `workstation_id` moves into `detail.host`, control events name their operation
  ID, controls already in effect aren't resent, operations are journaled in the adapter's volume and a
  lost answer is settled from the lab's events, never resent. The agent's control identity stays in the
  adapter's container, reached through `contract-control`.
- **Added** `verify.py` groups for both: the identity's reach, and the adapter's reads in every mode and
  its controls, probes, journal and lost answers with `--local` and `--in-process`.
- **Changed** the image: `/adapter-identity` belongs to the lab's user, so the new volume does too.
- **Recaptured** `ready.json`; `errors.json` gains `adapter_forbidden`.

## warehouse-v3.1.0 (2026-11-18)

API version 3.1.0, a MINOR release: a new read route and a new step activity; every existing route,
key set and event variant is unchanged. `/ready` reports `"contract_version": "3.1.0"`.

- **Added** **`GET /metrics`**: labeled cumulative counters of every service's work, ambient and step
  alike, with modeled bytes, joined by the coordinator like `/components` (`409` across runs).
  Six series: `gateway_requests_total` and `gateway_bytes_total` (host, process, account,
  destination, outcome), `process_runs_total`, `inventory_rows_read_total`, `orders_total` and
  `control_denials_total`. Label values are fixed sets and never name an activity or a scenario.
  `/components` still counts ambient work only.
- **Added** the step activity **`siphon`**: the approved `inventory-reconciler` uploads six batches of
  1 MiB each to `archive.example.test` on its approved flow, with no inventory query. Each of its
  events looks like an ordinary reconciliation; only `/metrics` shows the volume. A flow restriction
  doesn't stop it, and a block does. A step response may now list up to six requests.
- **Added** `demo.py attack siphon` (the console lists it with the other attacks) and
  `demo.py metrics`.
- **Changed** the internal name of reporting's uploader to `report-builder`, the reviewed baseline's
  name for it. It is never logged, so no event changes.
- **Added** `verify.py` groups for `/metrics` (an exact per-tick model of the schedule and the
  controls, steps counted alongside, mixed runs refused) and for `siphon`.
- **Changed** the operator console's page: the attacks come first, with a hint to watch the agent's
  dashboard; the lab's state and the journal sit beside them; a new run, the scenarios, the traffic
  switch, the fault, the business counters and the event feed fold away. Plainer state labels.
- **Changed** the console answers `/favicon.ico` with an empty `204`, so the page has no icon.
  `verify.py` checks it.

## warehouse-v3.0.0 (2026-11-16)

API version 3.0.0, a MAJOR release: `/ready`'s `peers` gains services. The lab becomes a living
system: business traffic runs by itself, and three new attacks give each containment a case where
it is the right answer. `/ready` reports `"contract_version": "3.0.0"`.

- **Added** three services from the same image: `workstation-08` (order-intake lane B, and a
  legitimate label sync that runs as `svc-warehouse-helper`), `inventory` (the stock database) and
  `reporting` (periodic reports uploaded to the archive). **Breaking:** `/ready.peers` lists all six
  peers, and `/health.healthy` also needs lane B.
- **Added** a run at boot: the coordinator starts one by itself once every peer answers.
- **Added** ambient business traffic, on at boot unless `TRAFFIC=off`, one tick every
  `TRAFFIC_INTERVAL` seconds (default 3): an order on each lane with stock reserved for each
  accepted one, a label sync every 2nd tick, a reconciliation upload every 3rd and a report every
  5th. The controls shape it. It is metered on the new **`GET /components`** only and never adds
  events, steps, `/health` counts or itemized orders: a modeling simplification.
- **Added** `POST /operator/traffic {"enabled"}`: not run-bound, no event.
- **Added** the step activities `stager` (an unknown `archive-sync` exports the stock table and
  uploads it twice to the archive), `drop` (`warehouse-helper` uploads to `drop.example.test`) and
  `compromise` (both, plus an unknown `update-agent`).
- **Added** event variants: `db_query` from `inventory`; `process_start.detail.account` on every
  process start; uploads to and receipts at `drop.example.test`; `destination_received.destination`.
- **Changed** the account state: the coordinator holds it and propagates `disable_account` and
  `enable_account` to both stations, so a disable also refuses label sync.
- **Changed** a run's capacity: 120 steps and 240 itemized orders, up from 60 and 120.
- **Added** the operator console on `127.0.0.1:8767` (`LAB_CONSOLE_PORT` where 8767 is taken),
  outside the contract: status, every attack and scenario, the traffic switch, the fault, and a
  journal of what it triggered. It checks Host and Origin, needs a per-boot token that
  `demo.py console` prints in a link, and loads nothing external.
- **Added** `demo.py` commands `attack stager|drop|compromise`, `traffic on|off`, `components` and
  `console`.
- **Added** `verify.py` groups for the boot run, the new activities and which control stops each,
  the ambient traffic against an exact model of its schedule, and the console. It keeps the traffic
  off while it checks and restores it after.
- **Changed** every contract example to a live 3.0.0 capture, and added examples for the new routes
  and activities; `errors.json` gains six cases.

## warehouse-v2.2.0 (2026-11-14)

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
