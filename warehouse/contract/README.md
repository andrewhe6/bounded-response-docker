# Warehouse lab API, version 3

**Status: version 3.5.0, 2026-12-06, a MINOR release.** No existing route's key set changes. It adds
`GET /more-controls` and four control actions: a flow rate limit, an export's quarantine, ending one account's
sessions, each with its reversal, and `wipe_staged_export`, which has none; the adapter serves agent contract 1.5.0.
[What changed in 3.5.0](#what-changed-in-350) has the detail.

**Version 3.4.0, 2026-12-02, a MINOR release.** No route, key set, event variant, status or message of
this API changes. The agent-contract adapter beside it serves the bounded response agent's contract 1.4.0, whose
read of `/events` may wait for a newer event (the agent's decision D72); the adapter checks this API's `/events`
four times a second while a read waits.

**Version 3.3.0, 2026-11-24, a MINOR release.** It adds one step activity, `masquerade`: a process
named like the approved `inventory-reconciler`, running as `svc-warehouse-helper`, uploads twice on the
reconciler's approved flow (see the step activities table below). Nothing else changes.

**Version 3.2.0, 2026-11-19, a MINOR release.** It adds a scoped identity for the bounded
response agent's contract adapter, which reaches `POST /control` and three verification steps and
nothing else, and the adapter itself, an optional service that serves the agent's own contract 1.0.0
over this API. See [What changed in 3.2.0](#what-changed-in-320).

Version 3.1.0 (2026-11-18) added `GET /metrics`, labeled counters of every service's work, ambient
and step alike, with modeled bytes, and one step activity, `siphon`, that only those counters reveal.
See [What changed in 3.1.0](#what-changed-in-310).

Version 3.0.0 (2026-11-15, released as `warehouse-v3.0.0` on 2026-11-16) made the lab a living system (decision D9 in the agent repository's plan): normal business traffic runs on
its own from the moment the lab starts, three more services take part in it, a second external
destination and a second workstation join the first, and three new attack activities give each
containment a case where it is the right answer. It is a MAJOR release because `/ready`'s `peers`
gains services. See [What changed from version 2](#what-changed-from-version-2).

Version 2 (`warehouse-v2.0.0` to `warehouse-v2.2.0`, 2026-11-11 to 2026-11-14) added the run-bound
controls, `/controls`, the order-service repair and event paging; the [version history](#version-history)
summarizes it. Version 1 (`warehouse-v1.0.0`, `warehouse-v1.0.1`) is the lab that produced evidence
W01–W09 in the agent repository.

The table lists the files in this repository's `warehouse/` folder at `warehouse-v3.2.0`; the
agent's vendored `SOURCE.json` records the same files:

| File in `warehouse/` | Role |
| --- | --- |
| `service.py` | Entry point and HTTP layer; the coordinator, workstation, gateway and external services |
| `components.py` | The inventory, reporting and `workstation-08` services (3.0.0) |
| `traffic.py` | The coordinator's ambient business traffic (3.0.0) |
| `console.py`, `console.html` | The operator console on `127.0.0.1:8767` (3.0.0); not part of this contract |
| `demo.py` | The trusted operator's command line |
| `verify.py` | The lab's own checks, in Docker, `--local` and `--in-process` |
| `compose.yaml`, `Dockerfile` | Seven services from one image, and the adapter's service behind the `agent-contract` profile |
| `adapter/adapter.py`, `adapter/Dockerfile`, `adapter/contract_kit/` | The agent-contract adapter (3.2.0), with the agent's `contract_kit` vendored at an agent commit (`adapter/contract_kit/SOURCE.json`); outside this contract's API, and not in the lab's image |

**Line endings.** This repo's `.gitattributes` gives every checkout LF line endings, so hashes of
these files hold for any clone. The agent's vendored `SOURCE.json` records their SHA-256.

This folder is the lab's own copy of the contract. The agent vendors it under
`integrations/warehouse/contract/`.

## What changed from version 2

| Area | Version 2 | Version 3 |
| --- | --- | --- |
| Services | `orders` (coordinator), `workstation`, `gateway`, `external` | Also `workstation-08`, `inventory` and `reporting` |
| `GET /ready` `peers` | `workstation`, `gateway`, `external` | Exactly `workstation`, `workstation-08`, `gateway`, `external`, `inventory`, `reporting` (**breaking**) |
| A run after boot | None until the operator's first reset | The coordinator starts one by itself once every peer answers |
| Business traffic | Only operator steps | Ambient traffic every 3 seconds while enabled: order intake on two lanes, stock reservations, reconciliation and report uploads to the archive, label sync on `workstation-08`. It is metered on the new `GET /components` only: it never adds events, steps or `/health` counts |
| Read routes | `/ready`, `/health`, `/rules`, `/controls`, `/events` | Also `GET /components` |
| `/health.healthy` | Lane A (the active intake station) can submit | Lane A and lane B (`workstation-08`) can submit |
| Account state | Held by the workstation service | Held by the coordinator and propagated to both stations; `disable_account` also stops label sync |
| Step activities | `orders`, `helper`, `bulk`, `reconcile` | Also `stager`, `drop` and `compromise` |
| Event variants | — | `db_query` from `inventory`; `process_start` names its `account`; uploads to `drop.example.test`; `destination_received` names its `destination`; processes `archive-sync` and `update-agent` |
| Operator routes | reset, step, authorize, fault | Also `POST /operator/traffic {"enabled"}` |
| Run capacity | 60 steps, 120 orders, 1,024 events | 120 steps, 240 itemized orders, 1,024 events |
| Host ports | 8765 (read), 8766 (control) | Also 8767: the operator console, served by the lab and not part of this contract |

Every other route, request, response key set, status and error message is unchanged. Schema IDs
are `urn:bounded-response-docker:warehouse:v3:*`.

**Ambient traffic is a modeling simplification.** Real business traffic would be logged like any
other activity. Here it is metered on `/components` only, so a consumer's view of the run stays
small and stable: steps, attacks, controls and probes are itemized events, and everything else is
counted. A consumer that compares two snapshots of `/events`, `/health`, `/rules` or `/controls`
sees no change from ambient traffic.

## What changed in 3.1.0

| Area | 3.0.0 | 3.1.0 |
| --- | --- | --- |
| Read routes | `/ready`, `/health`, `/rules`, `/controls`, `/components`, `/events` | Also `GET /metrics`: labeled cumulative counters of ambient **and** step work, with modeled bytes |
| Step activities | `orders`, `helper`, `bulk`, `reconcile`, `stager`, `drop`, `compromise` | Also `siphon`: the approved `inventory-reconciler` uploads six oversized batches to the archive on its approved flow |
| A step response's `requests` | At most three | At most six (`siphon`) |
| `/ready` `contract_version` | `"3.0.0"` | `"3.1.0"` |

Nothing else changes: every existing route, request, response key set, event variant, status and
error message is as in 3.0.0. `/components` still counts ambient work only.

**Why counters.** An event says that something happened; a counter says how much. Every attack the
lab modeled before 3.1.0 starts a process or uses a flow the reviewed baseline doesn't approve, so
an event rule can flag it. A `siphon` step does neither: its process is approved, its flow is
approved, and each of its events looks like an ordinary reconciliation. Only its volume (six
uploads of a megabyte each, where reconciliation sends one of 8 KiB every third tick) is unusual,
and only `/metrics` shows volume. A consumer learns each series' normal rate and flags departures.

## What changed in 3.2.0

| Area | 3.1.0 | 3.2.0 |
| --- | --- | --- |
| Credentials | One token, `/state/control-token`, for every control, operator and peer route | Also a **scoped adapter identity**: a second token the coordinator writes at boot to `/adapter-identity/adapter-token` (mode 600) in its own volume, `adapter-identity`, which only the coordinator and the adapter mount. On the control listener it is accepted for `POST /control` (any action of the table) and `POST /operator/step` with `helper`, `reconcile` or `orders`, and nothing else |
| Errors | — | `403 "Forbidden for the adapter identity"`, code `forbidden`: the adapter identity on any other control or operator route. On the read listener's peer routes it is an unknown token (`401`) |
| Services | Seven | Also `adapter`, only with `docker compose --profile agent-contract`: the agent-contract adapter on `127.0.0.1:8769` |
| `/ready` `contract_version` | `"3.1.0"` | `"3.2.0"` |

Nothing else changes: every existing route, request, response key set, event variant, status and
error message is as in 3.1.0, and the lab's own token still reaches every route it did. Without
`ADAPTER_TOKEN_PATH` (the `--local` and `--in-process` checks set it themselves) the lab has no
adapter identity and behaves exactly as 3.1.0.

**The adapter.** The bounded response agent can reach this lab two ways: through its warehouse
connector, which speaks this API, and, from 3.2.0, through its generic contract connector, which
speaks the agent's own contract 1.0.0 (the agent repository's `docs/contracts/agent-contract-v1/`).
The adapter, built from the agent's adapter template with its own vendored `contract_kit`, translates
between them. It reads the coordinator on the `host_access` network and serves the agent contract
on its own loopback port; it sends each control and verification step with the scoped identity
above, never with the lab's own token, which lives in the `runtime` volume the adapter doesn't
mount. The mapping:

| Agent contract | This API | Translation |
| --- | --- | --- |
| `GET /ready` | `GET /ready` | `run_id` only while every peer agrees on it; `system` `warehouse`; a deployment ID kept in the adapter's volume |
| `GET /capabilities` | The tables of this contract | Fixed: the six actions (`restart_order_service` as a `repair`) and their five reversals with their exact targets; the probes `helper`, `reconcile` and `orders`; the event types; the `/metrics` series; the four business functions |
| `GET /events` | `GET /events?order=oldest` | IDs and sequences kept; `workstation_id` moves into `detail.host` unless the detail has a `host`; an outcome outside the agent contract's reads `failed`; a `control_changed` event's outcome is `changed` and its detail gains `operation_id` (the adapter's, or null for a control from elsewhere) and `in_effect`; a `health_condition` names its `service` (its source) and reads `failed` or `allowed` |
| `GET /health` | `GET /health`, `GET /components` | `services` `order-service` and `workstation`; `business.count` the order service's accepted ambient orders |
| `GET /controls` | `GET /controls` and the run's events | The five stateful controls, each with the event that last changed it |
| `GET /metrics` | `GET /metrics` | Unchanged, at most 64 series |
| `GET /operations/{id}` | none | The adapter's journal, in its own volume |
| `POST /controls/{action}` | `POST /control` | The exact target and the run checked; a control already in effect is answered `already_in_effect` and not sent (gap G3); journaled before it is sent, so an answer lost on the way back is settled from the run's events, never resent |
| `POST /probes/{probe}` | `POST /operator/step` | `helper`, `reconcile` or `orders` only; `allowed`, `denied` or `failed` from the step's requests and control denials |

The agent's control identity for the adapter is a token the adapter makes at boot in its own volume;
the agent reaches it only through one fixed program, `docker compose exec -T adapter contract-control
controls|probes <name>`. Reads are open on loopback.

## What changed in 3.5.0

A MINOR release (the agent's area OPT): three more controls with their reversals, and one change with no undo. No
existing route's key set changes; `/controls` keeps version 2's keys, so the new controls are read back on a new read
route, `GET /more-controls`.

- `rate_limit_flow` and `lift_flow_rate_limit` (gateway, the helper's archive flow): the gateway holds
  `warehouse-helper`'s uploads to `archive.example.test` to 64 KiB a minute, so its usual 256 KiB upload is refused,
  and lifts the limit by itself after 300 seconds; the coordinator then records a `control_changed` event naming
  `lift_flow_rate_limit`, at its next request or ambient tick.
- `quarantine_export` and `release_export` (workstation, `workstation-07/stock-export`): while the export
  `archive-sync` stages is quarantined, `archive-sync` exports nothing and uploads nothing; the step logs one
  `control_denial` with `"reason": "export quarantined"`.
- `end_sessions` and `allow_sessions` (workstation, `svc-warehouse-helper@workstation-07`): the account's sessions on
  `workstation-07` end, so no process runs as it there (`"reason": "sessions ended"`); the account stays enabled, and
  label sync on `workstation-08` goes on.
- `wipe_staged_export` (workstation, `workstation-07/stock-export`): deletes a quarantined export for good. It has no
  reversal: it is refused with `409` (`conflict`) unless the export is quarantined, and once it ran, `release_export`
  is refused too and `archive-sync` logs `"reason": "export wiped"`.

## Versioning and compatibility

- **Detection.** The coordinator's `/ready` reports `contract_version`, `"3.5.0"` in this release. A
  consumer reads the MAJOR and refuses to act on any MAJOR it doesn't support.
- **Within version 3,** a MINOR release may add read routes, `/control` action/target pairs,
  `/operator/step` activities, event variants and `/components` entries. The key set of an existing
  response never changes within a MAJOR. Changing one, or removing anything, takes a new MAJOR. A
  consumer must not assume the lists of actions, activities and event variants are final: it never
  sends one it doesn't know, and it handles an event variant it doesn't know explicitly, for example
  by failing closed.
- `contract_version` is this contract's version, and its MAJOR always equals the MAJOR of the
  `warehouse-v*` tag.

## Services and listeners

All seven services run the same image; only the coordinator (`orders`) publishes ports, each on
loopback.

| Service | Role |
| --- | --- |
| `orders` | The coordinator: the order service, the event log, the read and control listeners, the ambient traffic, the account state, and the operator console |
| `workstation` | `workstation-07`: order-intake lane A, the reconciler, and the modeled helper and attack processes. It also models `backup-station-01`, lane A's backup |
| `workstation-08` | Order-intake lane B, and a legitimate label sync that runs as `svc-warehouse-helper` (3.0.0) |
| `gateway` | Egress to the two external destinations; applies the destination block and the flow restriction |
| `external` | A harmless receiver for `archive.example.test` and `drop.example.test` (3.0.0) |
| `inventory` | The stock database: reservations for accepted orders, reads, and the record of bulk queries (3.0.0) |
| `reporting` | Builds periodic reports and uploads them to the archive through the gateway (3.0.0) |
| `adapter` | Only with `--profile agent-contract` (3.2.0): the agent-contract adapter, from its own image in `adapter/`. It joins `host_access` only, to reach the coordinator |

| Listener | Container port | Host binding | Methods | Credential |
| --- | --- | --- | --- | --- |
| Read | 8000 | `127.0.0.1:8765` | `GET` read routes | None |
| Control | 8001 | `127.0.0.1:8766` | `POST` control and operator routes | Bearer token; the adapter identity for `/control` and three steps (3.2.0) |
| Console | 8002 | `127.0.0.1:8767`, or `LAB_CONSOLE_PORT` | The operator console (3.0.0) | Per-boot console token; not part of this contract |
| Adapter | `adapter:8000` | `127.0.0.1:8769`, or `WAREHOUSE_ADAPTER_PORT` | The agent contract's reads (3.2.0) | None; its controls are inside the adapter's container only. Not part of this contract |

The read listener also accepts `POST /internal/*` peer routes with the same token. Those routes
are how the services talk to each other. They are **not part of this contract**, and the agent never
calls them.

**Credential.** The coordinator writes one random token to `/state/control-token` (mode 600, in the
`runtime` volume) at boot, and a coordinator restart rotates it. The same token authorizes control,
operator and peer routes.

**Adapter identity (3.2.0).** When `ADAPTER_TOKEN_PATH` names a file (Compose sets
`/adapter-identity/adapter-token`, in the `adapter-identity` volume), the coordinator also writes a
second random token there at boot (mode 600), rotated by a restart like the first. On the control
listener it authorizes `POST /control` and `POST /operator/step` with `helper`, `reconcile` or
`orders`; any other route answers `403 "Forbidden for the adapter identity"`, after the body is
read and before anything changes. The read listener's peer routes don't know it (`401`). Only the
coordinator and the adapter mount that volume; the adapter never mounts `runtime`.

## Rules for every request

- Every response body is one JSON object with `Content-Type: application/json`, except that an
  unsupported HTTP method (`PUT`, `DELETE`, `HEAD`, ...) gets `501` with an HTML body.
- Errors use `{"error": "<message>", "code": "<code>"}`, plus `peer` and `cause` for a failure in a
  chain of service calls ([error.schema.json](schemas/error.schema.json)). Classify by status plus
  `code`; the message is for people. Each message has exactly one code (see the error catalog).
- Every `POST` must carry `Authorization: Bearer <token>`, compared in constant time (else `401
  "Unauthorized"`). It must have no query string (`400 "Query not accepted"`) and a body of 1–4096
  bytes (`400 "Body must be 1-4096 bytes"`). The body must parse as JSON (`400 "Malformed
  request"`) and be an object (`400 "Invalid request"`) with exactly the documented fields (`400
  "Unexpected or missing fields"`).
- **Run binding.** Every `POST` except reset and traffic must name the current `run_id` while the
  run is active, else `409 "Run is stale or reset is incomplete"`. A reset creates a new random
  24-hex run ID and restarts event numbering and every counter.
- Services call each other with a 5-second timeout. A peer's HTTP error comes back with the peer's
  status, `"Peer rejected request"` and code `peer_rejected`; an unreachable peer gives `503 "Peer
  unavailable"` and code `peer_unavailable`. Both name in `peer` the deepest service that failed, and
  `peer_rejected` carries that service's own code in `cause`.
- State reads (`/health`, `/rules`, `/controls`, `/components`) carry no server timestamp.
- State is in memory. After a single peer restarts, the operator must reset before the lab is
  consistent again; after the coordinator restarts, it starts a new run by itself.

## Read routes (read listener)

### `GET /ready`

`200` body ([ready.schema.json](schemas/ready.schema.json)):

| Field | Meaning |
| --- | --- |
| `ready` | Always `true` |
| `service` | Always `orders` |
| `run_id` | Coordinator run; `null` only between the coordinator's boot and its first run |
| `contract_version` | This contract's version, `"3.0.0"` |
| `peers` | Exactly `workstation`, `workstation-08`, `gateway`, `external`, `inventory` and `reporting`, each with that peer's own run ID |

The coordinator first calls `/ready` on every peer; if one fails, `/ready` returns that failure
instead (`503 "Peer unavailable"`). A peer that restarted still answers, but it has lost its run:
`peers` shows `null` for it until the next reset. The lab is consistent only when `run_id` is not
`null` and every peer's run ID equals it.

**Boot (3.0.0).** At boot the coordinator waits until every peer answers, starts a run, and starts
the ambient traffic (unless the container's `TRAFFIC` environment variable is `off`). Its
`TRAFFIC_INTERVAL` variable sets `interval_seconds`, 1–60, default 3.

### `GET /health`

`200` body ([health.schema.json](schemas/health.schema.json)); the key set is version 2's:

| Field | Meaning |
| --- | --- |
| `run_id` | Coordinator run, or `null` before the first run |
| `healthy` | `true` only when the run is active, no order fault is active, the workstation service is on the same run, lane A can submit (`workstation-07` while connected, or `backup-station-01` after `activate_backup`), and lane B can submit (`workstation-08` on the run, 3.0.0) |
| `order_service.available` | `true` when the run is active and no order fault is active |
| `order_service.processed_orders` | Accepted **itemized** orders this run (from steps), 0–240. Ambient orders are counted on `/components` |
| `workstation` | `workstation-07`'s own state: `run_id`, `source_asset` (`workstation-07`), `healthy` (run active and connected), `connected`, `completed_steps` (0–120). If the coordinator can't reach it, exactly `{"healthy": false, "connected": false, "run_id": null}`, and the top-level `healthy` is `false` |
| `telemetry.healthy` | Whether the run is active |
| `telemetry.retained_events` | Events currently retained, 0–1,024 |
| `telemetry.dropped_events` | Events evicted by retention this run |

### `GET /rules`

`200` body: `{"run_id", "destination": "archive.example.test", "blocked": <bool>}`
([rules.schema.json](schemas/rules.schema.json)). The coordinator relays the gateway's answer, so
`run_id` is the gateway's run.

### `GET /controls`

`200` body ([controls.schema.json](schemas/controls.schema.json)), exactly as in version 2:

```json
{"run_id": "<24 hex>",
 "destination": {"name": "archive.example.test", "blocked": false},
 "flow": {"id": "workstation-07/warehouse-helper>archive.example.test", "restricted": false},
 "account": {"id": "svc-warehouse-helper", "enabled": true},
 "workstation": {"id": "workstation-07", "connected": true},
 "order_intake": {"active": "workstation-07"}}
```

| Field | Meaning | Changed by |
| --- | --- | --- |
| `destination.blocked` | The gateway denies every request to `archive.example.test`, from every process and service. It doesn't affect `drop.example.test` | `block_one_destination`, `unblock_one_destination` |
| `flow.restricted` | The gateway denies archive requests from `warehouse-helper` on `workstation-07` only; every other process and service still reaches the archive | `restrict_network_flow`, `allow_network_flow` |
| `account.enabled` | Processes may run as `svc-warehouse-helper`. While it is disabled, `warehouse-helper` never starts on `workstation-07`, and label sync on `workstation-08` is refused (3.0.0). The coordinator holds this state and propagates it to both stations | `disable_account`, `enable_account` |
| `workstation.connected` | `workstation-07` takes part in steps and ambient work | `isolate_workstation`, `reconnect_workstation` |
| `order_intake.active` | Lane A's station: `workstation-07` or `backup-station-01` | `activate_backup`, `restore_primary` |

The coordinator answers only while the gateway and both stations are on its run, else `409 "Run is
stale or reset is incomplete"` (`run_stale`). The route never reports fault, scenario or operator
state. A reset sets every field back to the values shown above.

### `GET /more-controls` (3.5.0)

`200` body ([more-controls.schema.json](schemas/more-controls.schema.json)): the state of the controls 3.5.0 adds,
joined from the gateway and `workstation-07`, one run only (else
`409` `run_stale`, as `/controls`):

```json
{"run_id": "<24 hex>",
 "flow_rate_limit": {"id": "workstation-07/warehouse-helper>archive.example.test", "limited": false,
                     "bytes_per_minute": 65536, "until": null},
 "export": {"id": "workstation-07/stock-export", "quarantined": false, "wiped": false},
 "sessions": {"id": "svc-warehouse-helper@workstation-07", "ended": false}}
```

`until` is when the gateway lifts a rate limit by itself (ISO 8601), or `null` when none holds. A reset sets every
field back to the values shown above.

### `GET /components` (3.0.0)

The ambient traffic's state and each component's counters for the current run
([components.schema.json](schemas/components.schema.json)), exactly:

```json
{"run_id": "<24 hex>",
 "traffic": {"enabled": true, "interval_seconds": 3, "ticks": 0},
 "components": {
   "workstation-07": {"orders": 0, "reconciliations": 0, "stopped": 0},
   "backup-station-01": {"orders": 0},
   "workstation-08": {"orders": 0, "label_syncs": 0, "label_syncs_denied": 0},
   "order-service": {"accepted": 0, "failed": 0},
   "inventory": {"reservations": 0, "reads": 0},
   "reporting": {"reports": 0, "uploads": 0, "uploads_denied": 0},
   "gateway": {"forwarded": 0, "denied": 0},
   "archive.example.test": {"received": 0},
   "drop.example.test": {"received": 0}}}
```

Every counter is an integer ≥ 0 that counts **ambient** work only; steps never change it.

| Counter | Counts |
| --- | --- |
| `traffic.ticks` | Ambient ticks this run; `interval_seconds` is the time between ticks |
| `workstation-07.orders` | Lane A orders submitted by `workstation-07` |
| `workstation-07.reconciliations` | Reconciliation uploads `inventory-reconciler` attempted (delivered or denied) |
| `workstation-07.stopped` | Ticks with no lane A order: `workstation-07` isolated while intake is still on it |
| `backup-station-01.orders` | Lane A orders submitted by the backup station after `activate_backup` |
| `workstation-08.orders` | Lane B orders |
| `workstation-08.label_syncs`, `label_syncs_denied` | Label syncs that ran, and those refused while `svc-warehouse-helper` is disabled |
| `order-service.accepted`, `failed` | Ambient orders the order service accepted, and those it refused while an order fault is active |
| `inventory.reservations`, `reads` | Stock reservations for accepted orders; stock reads by reconciliation and reporting |
| `reporting.reports`, `uploads`, `uploads_denied` | Reports built; uploads delivered to the archive; uploads the gateway denied |
| `gateway.forwarded`, `denied` | Ambient requests forwarded to an external destination, and denied |
| `archive.example.test.received`, `drop.example.test.received` | Ambient receipts at each destination; nothing ambient goes to the drop site |

The schedule, from the run's first tick: every tick, one order on each lane; every 2nd, a label sync
on `workstation-08`; every 3rd, a reconciliation upload from `workstation-07`; every 5th, a report
from `reporting`. The controls shape it:

| Control in effect | Ambient effect |
| --- | --- |
| Destination blocked | Reconciliation and report uploads are denied at the gateway |
| Flow restricted | No ambient effect: it touches `warehouse-helper` only |
| Account disabled | Label sync is refused |
| `workstation-07` isolated, intake on it | Lane A stops (`stopped` counts), and reconciliation stops |
| Intake on the backup | Lane A orders come from `backup-station-01`; with `workstation-07` isolated too, reconciliation still stops |
| Order fault active | Every ambient order fails |

The coordinator joins every peer's own counters and answers only while all of them are on its run,
else `409 "Run is stale or reset is incomplete"`. The route never reports fault, scenario or
operator state. A reset sets every counter to 0 and keeps the traffic's enabled state.

### `GET /metrics` (3.1.0)

Labeled cumulative counters of the current run's work ([metrics.schema.json](schemas/metrics.schema.json)):

```json
{"run_id": "<24 hex>",
 "series": [
   {"name": "gateway_requests_total",
    "labels": {"host": "workstation-07", "process": "inventory-reconciler", "account": "svc-reconciler",
               "destination": "archive.example.test", "outcome": "observed"},
    "value": 2},
   {"name": "gateway_bytes_total", "labels": {...the same...}, "value": 16384},
   ...]}
```

Unlike `/components`, the counters count **every** unit of work, whether ambient traffic or an
operator step did it. Each service keeps its own series, and the coordinator joins them; it
answers only while every service is on its run, else `409 "Run is stale or reset is incomplete"`
(`run_stale`). A series appears once its counter is first incremented, so a run that never ran a
process has no series for it; within a run a counter only grows, and a reset starts every counter
at 0. The series are sorted by name, then by labels, and there are never more than 256.

| Series | Labels | Counts |
| --- | --- | --- |
| `gateway_requests_total` | `host`, `process`, `account`, `destination`, `outcome` | Requests through the gateway to an external destination: ambient reconciliation and report uploads, and every step's uploads. `outcome` is `observed` (forwarded and received), `denied` (by a block or the flow restriction) or `failed` (the receiver is down) |
| `gateway_bytes_total` | The same | The modeled bytes of those requests |
| `process_runs_total` | `host`, `process`, `account` | Runs of a modeled process: each ambient reconciliation, report and label sync, and each process a step starts |
| `inventory_rows_read_total` | `host`, `process`, `account`, `query` | Rows of the stock table read: an ambient `stock_read` of 100 rows by `inventory-reconciler` or `report-builder`, and a step's `bulk_export` of the whole table, 1,200 rows |
| `orders_total` | `station`, `outcome` | Orders each station submitted, ambient or step, as the order service answered: `accepted` or `failed` |
| `control_denials_total` | `host`, `reason` | Work a control refused: a step or an ambient lane A order on an isolated workstation (`workstation isolated`), and a step's helper or an ambient label sync as the disabled `svc-warehouse-helper` (`account disabled`) |

The label values are fixed sets: the hosts `workstation-07`, `backup-station-01`, `workstation-08`
and `reporting`; the processes `inventory-reconciler`, `report-builder`, `label-sync`,
`warehouse-helper`, `archive-sync` and `update-agent`, each with its own account; the two external
destinations. No label names an activity, a scenario, a fault or an operator.

**Modeled bytes.** The lab carries no payloads; each upload has a modeled size by process:
`inventory-reconciler` 8,192 bytes (one reconciliation batch), `report-builder` 16,384 (one
report), `warehouse-helper` 262,144, and `archive-sync` 2,097,152 (the exported stock table). A
`siphon` step's six batches are 1,048,576 bytes each. Denied and failed requests count their
bytes too, on their own series.

### `GET /events`

Unchanged from version 2.

| Query parameter | Rule | Default |
| --- | --- | --- |
| `limit` | Integer 1–100 | 50 |
| `after` | Integer ≥ 0, an exclusive sequence cursor | 0 |
| `run_id` | Optional guard: if it is not the current run, `409 "Run changed"` | none |
| `order` | `tail` or `oldest` | `tail` |

Each parameter may appear once. An unknown or repeated parameter gives `400 "Invalid request"`, a
non-integer `limit` or `after` gives `400 "Invalid event bounds"`, an `order` other than `tail` or
`oldest` gives `400 "Invalid event order"`, and an out-of-range value gives `400 "Invalid request"`.

`200` body ([events.schema.json](schemas/events.schema.json)): `run_id`, `events` (up to `limit`,
ascending), `latest_sequence`, `dropped_events`, `truncated`, `retention_limit` (always 1,024).

By default the selection is a tail: the newest `limit` retained events with a sequence greater than
`after`. `order=oldest` returns the oldest `limit` of them instead, so a reader can page forward
from `after=0` until `truncated` is `false`. A history is the complete run only when `truncated` is
`false` on the last read, `dropped_events` is 0, and the events run gaplessly from `evt-000001` to
`latest_sequence`.

### Event model

Each event has these fields; the schema enumerates the exact variants.

| Field | Meaning |
| --- | --- |
| `event_id` | `evt-` plus the sequence, zero-padded to six digits; unique and increasing within a run |
| `run_id` | Always equals the envelope's `run_id` |
| `timestamp` | Coordinator receipt time, ISO 8601 UTC with `+00:00` |
| `source_asset` | The producing service (below) |
| `workstation_id`, `user_id` | Always `workstation-07` and `warehouse-operator` (subject fields kept for the shared envelope) |
| `command` | Always equals `event_type` |
| `event_type`, `detail`, `outcome` | Below. `observed` records a completed operation, `denied` a control denial, `failed` an unsuccessful operation |

| `event_type` | `source_asset` | `outcome` | `detail` |
| --- | --- | --- | --- |
| `order_update` | `order-service` | `observed`, or `failed` while an order fault is active | `order_id` (≤ 48 chars), `accepted` |
| `network_connection` | `workstation-07`, or `backup-station-01` while the backup is active | `observed` | `destination: order-service`, `process: fulfillment-client`, `connection: completed` |
| `network_connection` | `gateway` | `observed`, `denied`, `failed` | `destination`: `archive.example.test`, or `drop.example.test` (3.0.0); `process`: `warehouse-helper`, `inventory-reconciler` or `archive-sync` (3.0.0); `connection`: `completed` when observed, otherwise equal to the outcome |
| `process_start` | `workstation-07` | `observed` | `process`, `approved_status`, `account` (3.0.0) and `modeled: true`: `warehouse-helper` (unknown approval, `svc-warehouse-helper`), `inventory-reconciler` (approved, `svc-reconciler`), `archive-sync` (unknown, `svc-archive-sync`, 3.0.0) or `update-agent` (unknown, `svc-update`, 3.0.0) |
| `db_query` (3.0.0) | `inventory` | `observed` | `process`, `account`, `host` (`workstation-07`), `table` (`stock`), `rows`, `query`: `bulk_export` for `archive-sync`'s read of the whole stock table |
| `destination_received` | `external` | `observed` | `request_number`, counting itemized receipts this run, and `destination` (3.0.0) |
| `control_denial` | `workstation-07` | `denied` | `reason`: `workstation isolated` or `account disabled` |
| `change_record` | `change-register` | `observed` | The fixed record `CHG-WH-001`: `status`, `scope`, `process`, `destination`, `max_requests: 9`, `purpose`, `run_id` |
| `health_condition` | `order-service` | `observed` | `available` |
| `control_changed` | `gateway`, `workstation` or `order-service` | `observed` | `action`, `target`: one of the control pairs below |

Process events are modeled application evidence, not kernel telemetry. Scenario names, armed-fault
state and expected answers never appear in read routes.

## Control routes (control listener)

### `POST /control`

Request: `{"run_id", "action", "target"}` with exactly one of these pairs
([control.schema.json](schemas/control.schema.json), `#/$defs/request`):

| `action` | `target` | Applied by | `before` and `after` | `control_changed` source |
| --- | --- | --- | --- | --- |
| `block_one_destination` | `archive.example.test` | gateway | Gateway rules | `gateway` |
| `unblock_one_destination` | `archive.example.test` | gateway | Gateway rules | `gateway` |
| `isolate_workstation` | `workstation-07` | workstation | Workstation states | `workstation` |
| `reconnect_workstation` | `workstation-07` | workstation | Workstation states | `workstation` |
| `restrict_network_flow` | `workstation-07/warehouse-helper>archive.example.test` | gateway | `/controls` views | `gateway` |
| `allow_network_flow` | `workstation-07/warehouse-helper>archive.example.test` | gateway | `/controls` views | `gateway` |
| `disable_account` | `svc-warehouse-helper` | coordinator, propagated to both stations (3.0.0) | `/controls` views | `workstation` |
| `enable_account` | `svc-warehouse-helper` | coordinator, propagated to both stations (3.0.0) | `/controls` views | `workstation` |
| `activate_backup` | `order-intake` | workstation | `/controls` views | `workstation` |
| `restore_primary` | `order-intake` | workstation | `/controls` views | `workstation` |
| `restart_order_service` | `order-service` | coordinator | Order-service states: `{"run_id", "available", "processed_orders"}` | `order-service` |
| `rate_limit_flow`, `lift_flow_rate_limit` (3.5.0) | `workstation-07/warehouse-helper>archive.example.test` | gateway | `/more-controls` views | `gateway` |
| `quarantine_export`, `release_export` (3.5.0) | `workstation-07/stock-export` | workstation | `/more-controls` views | `workstation` |
| `end_sessions`, `allow_sessions` (3.5.0) | `svc-warehouse-helper@workstation-07` | workstation | `/more-controls` views | `workstation` |
| `wipe_staged_export` (3.5.0, no reversal) | `workstation-07/stock-export` | workstation | `/more-controls` views | `workstation` |

`restore_primary` is refused while `workstation-07` is isolated, with `409 "Primary intake is
isolated"` (`conflict`), and changes nothing. `restart_order_service` is a repair: it clears a fault
that has fired, emits `control_changed` and then `health_condition` with `available: true`, and is
refused with `409 "The order service is running"` (`conflict`) when nothing has failed. An unknown
action gives `400 "Unsupported action"`, and a mismatched target gives `400 "Target is outside
control scope"`.

On success the coordinator applies the control and emits one `control_changed` event, then returns
`200` with `{"run_id", "before", "after", "event_sequence"}` (`#/$defs/response`). `event_sequence`
is `{"after": n, "last": m}`: the control produced exactly the events with a sequence greater than
`n` and at most `m`. **Every accepted request emits `control_changed`**, even one that changes
nothing (G3).

If the operator armed a fault, the first forward control afterwards makes the order service
unavailable and emits `health_condition` with `available: false`, inside the control's
`event_sequence`. A forward control is a block, an isolation, a flow restriction or an account
disable; `activate_backup` never fires it. The `200` is not a verified outcome: it shows control
state, not mission health. Ambient traffic runs one tick at a time between control and operator
requests, never inside one.

### `POST /operator/step`

Request `{"run_id", "activity"}` ([operator.schema.json](schemas/operator.schema.json),
`#/$defs/step_request`). Every step first attempts two orders from lane A's active station, as in
version 2. Then:

| `activity` | What runs on `workstation-07` | Archive and drop requests |
| --- | --- | --- |
| `orders` | Nothing more | None |
| `helper` | `warehouse-helper` starts (unknown approval, `svc-warehouse-helper`) | One archive request |
| `bulk` | The same | Three archive requests |
| `reconcile` | `inventory-reconciler` starts (approved, `svc-reconciler`) | One archive request |
| `stager` (3.0.0) | `archive-sync` starts (unknown approval, `svc-archive-sync`), and the inventory records its bulk export of the stock table (`db_query`) | Two archive requests |
| `drop` (3.0.0) | `warehouse-helper` starts | One request to `drop.example.test` |
| `compromise` (3.0.0) | `warehouse-helper`, `archive-sync` (with its bulk export) and `update-agent` (unknown approval, `svc-update`) start | Three: `warehouse-helper` to the archive and to the drop site, then `archive-sync` to the archive |
| `siphon` (3.1.0) | `inventory-reconciler` starts (approved, `svc-reconciler`), as in `reconcile`, with no inventory query | Six archive requests on its approved flow, 1,048,576 modeled bytes each |
| `masquerade` (3.3.0) | `inventory-reconciler` starts (approved) as `svc-warehouse-helper`, the helper's account; with the account disabled it never starts (a `control_denial`) | Two archive requests on the reconciler's approved flow, 262,144 modeled bytes each |

The response is `{"run_id", "orders_accepted": 0–2, "requests": [outcome, ...], "event_sequence":
{"after": n, "last": m}}` (`#/$defs/step_response`), with one outcome per request in the order
above. The step produced exactly the events in its `event_sequence`.

How the controls shape a step:

| State | The two orders | Activity on `workstation-07` |
| --- | --- | --- |
| No control in effect | From `workstation-07` | As above |
| `workstation-07` isolated, intake on it | Not sent: one `control_denial` (`workstation isolated`), and the step ends with `orders_accepted: 0, requests: []` | — |
| `workstation-07` isolated, intake on the backup | From `backup-station-01` | One `control_denial` (`workstation isolated`), nothing else |
| `svc-warehouse-helper` disabled | Unaffected | `warehouse-helper` doesn't start: one `control_denial` (`account disabled`) instead of its start and its requests. `archive-sync`, `update-agent` and `inventory-reconciler` run as other accounts and are unaffected, so a `compromise` step still runs its `archive-sync` part |
| Flow restricted | Unaffected | Each `warehouse-helper` archive request is `denied` at the gateway; every other request is forwarded, `siphon`'s included |
| Destination blocked | Unaffected | Each archive request is `denied` at the gateway, from every process; drop requests are forwarded |

The run allows 120 steps (`409 "Run step budget exhausted"`), and the order service accepts at most
240 itemized orders per run. A step that fails part-way returns an error and no `event_sequence`,
but the events it emitted before the failure remain.

### `POST /operator/reset`, `/operator/authorize`, `/operator/fault`, `/operator/traffic`

These are trusted-operator routes ([operator.schema.json](schemas/operator.schema.json)):

- **Reset** `{"run_id"}`: the current run, or `null` only before the first run (else `409 "Run
  changed"`). It starts a new run and clears events, counts, every control and faults. It returns
  `{"run_id": <new>}`.
- **Authorize** `{"run_id"}` emits the fixed change record once per run (`409 "Authorization already
  recorded"`). It returns `{"recorded": true, "run_id"}`.
- **Fault** `{"run_id", "operation"}` with `arm_after_action` or `clear`. It returns `{"run_id",
  "fault_active", "armed"}`. Clearing emits `health_condition` with `available: true`. These keys are
  operator-only; the agent's adapter rejects them if they ever appear in evidence.
- **Traffic** (3.0.0) `{"enabled"}` turns the ambient traffic on or off. It isn't run-bound and
  emits no event. It returns `{"enabled", "interval_seconds"}`.

## What the agent may call

| Caller | Routes |
| --- | --- |
| Monitor and Decision, through read-only tools | `GET /events?limit=100&after=0`, its pages `GET /events?limit=100&after=N&order=oldest`, `/health`, `/rules`, `/controls`, `/components` (3.0.0) and `/metrics` (3.1.0) |
| Executor or adapter, reads | Those reads with the `run_id` guard on `/events`, plus `/ready` |
| Executor or adapter, writes, only under a grant | `POST /control` with exactly one of the eleven actions above, each with its exact target. `POST /operator/step` with `helper`, `orders` or `reconcile` as a verification probe. The agent's reviewed policy and action registry narrow these further |

Everything else is refused before sending: reset, authorize, fault, traffic, the steps `bulk`,
`stager`, `drop`, `compromise` and `siphon`, `/internal/*`, and the operator console. This is the agent's
response verification contract rule C10. From 3.2.0 the lab enforces the same boundary for the
adapter: its scoped identity can send only those writes.

## Error catalog

Every error body has `error` and `code`. The codes are `invalid_request`, `malformed_request`,
`unauthorized`, `forbidden` (3.2.0), `not_found`, `unsupported_action`, `target_out_of_scope`,
`run_stale`, `run_changed`, `step_budget_exhausted`, `conflict`, `peer_run_changed`,
`peer_rejected`, `peer_unavailable` and `unavailable`; the others are as in version 2.

| Status | Message | `code` | Where | Consumer action |
| --- | --- | --- | --- | --- |
| 400 | `Invalid request` | `invalid_request` | Body not an object; `/events` key unknown, repeated or out of range | Fix the request; never retry unchanged |
| 400 | `Unexpected or missing fields` | `invalid_request` | Body fields differ from the route's exact set | Same |
| 400 | `Query not accepted` | `invalid_request` | `POST` with a query string | Same |
| 400 | `Body must be 1-4096 bytes` | `invalid_request` | Empty or oversized `POST` body | Same |
| 400 | `Invalid event bounds` | `invalid_request` | Non-integer `limit` or `after` | Same |
| 400 | `Invalid event order` | `invalid_request` | `order` other than `tail` or `oldest` | Same |
| 400 | `Malformed request` | `malformed_request` | Body is not JSON | Same |
| 400 | `Unsupported action` | `unsupported_action` | Unknown `/control` action | Same |
| 400 | `Target is outside control scope` | `target_out_of_scope` | Action and target don't pair | Same |
| 401 | `Unauthorized` | `unauthorized` | Missing or wrong token | Stop and alert the operator: credential provisioning failed |
| 403 | `Forbidden for the adapter identity` | `forbidden` | The adapter identity (3.2.0) on a route other than `/control` and the `helper`, `reconcile` and `orders` steps | Nothing changed; the adapter never sends one |
| 404 | `Unknown read route`, `No read routes on control listener`, `Unknown control route`, `Unknown route` | `not_found` | Wrong path or listener | Fix the request |
| 409 | `Run is stale or reset is incomplete` | `run_stale` | Run changed, reset in progress, or a peer restarted | The approval is void for this run |
| 409 | `Run changed` | `run_changed` | `/events` guard or reset with the wrong run | Same |
| 409 | `Run step budget exhausted` | `step_budget_exhausted` | 120 steps used | No probe possible; deny or report |
| 409 | `Authorization already recorded` | `conflict` | Second authorize in a run | Operator error |
| 409 | `Primary intake is isolated` | `conflict` | `restore_primary` while `workstation-07` is isolated | Reconnect first; nothing changed |
| 409 | `The order service is running` | `conflict` | `restart_order_service` with nothing failed | Nothing to repair; nothing changed |
| The peer's | `Peer rejected request` | `peer_rejected`, with `peer` and, when the peer sent one, `cause` | A peer refused an internal call, often because it lost its run (`cause` `run_stale`) | Re-read state before deciding (no blind retry) |
| 503 | `Peer unavailable` | `peer_unavailable`, with `peer` | A peer is down | Same |
| 503 | `Service unavailable` | `unavailable` | The service could not read its credential or another local resource | Same |

Peer routes only, outside this contract: `Peer run changed` (409, `peer_run_changed`), `Step budget
exhausted` (409, `step_budget_exhausted`), `Order budget exhausted` (409, `conflict`), `Unknown
destination` (400, `invalid_request`) and `Unknown internal route` (404, `not_found`).

## Known gaps

| # | Gap | Status and consumer rule |
| --- | --- | --- |
| G1 | In version 1, `/ready` couldn't show a restarted peer | Closed in version 2. Require every run ID in `/ready.peers` to equal `run_id` |
| G2 | In version 1, a step or control response didn't name the events it produced | Closed in version 2. Judge a step or control by its `event_sequence` |
| G3 | A duplicate control emits `control_changed` | Open. Read state first; deny a control that is already in effect |
| G4 | In version 1, errors were free text | Closed in version 2. Classify by status and `code` |
| — | Ambient traffic is metered, not logged | Open, by design (3.0.0). Judge activity by its events; read `/components` for business volume, and `/metrics` (3.1.0) for the volume of all work |
| — | `/control` has no operation ID | Open. Reconcile a lost response by event plus read-back; never resend blindly |
| — | One credential for all routes | Narrowed in 3.2.0: the adapter has a scoped identity of its own. The lab's own token still authorizes every control, operator and peer route |

## Files

| Schema | Validates |
| --- | --- |
| [ready.schema.json](schemas/ready.schema.json) | `GET /ready` 200 |
| [health.schema.json](schemas/health.schema.json) | `GET /health` 200 |
| [rules.schema.json](schemas/rules.schema.json) | `GET /rules` 200 |
| [controls.schema.json](schemas/controls.schema.json) | `GET /controls` 200 |
| [more-controls.schema.json](schemas/more-controls.schema.json) | `GET /more-controls` 200 (3.5.0) |
| [components.schema.json](schemas/components.schema.json) | `GET /components` 200 (3.0.0) |
| [metrics.schema.json](schemas/metrics.schema.json) | `GET /metrics` 200 (3.1.0) |
| [events.schema.json](schemas/events.schema.json) | `GET /events` 200, including every event variant |
| [control.schema.json](schemas/control.schema.json) | `POST /control`: `#/$defs/request` and `#/$defs/response` |
| [operator.schema.json](schemas/operator.schema.json) | `/operator/*` requests and responses |
| [error.schema.json](schemas/error.schema.json) | Every JSON error body |

Every example in [examples/](examples/) is a live capture from the lab in Docker: 3.0.0's on
2026-11-15, 3.1.0's (the `metrics-*` files and the `siphon` files) on 2026-11-18, and 3.2.0's
(`ready.json` and the `adapter_forbidden` body in `errors.json`) on 2026-11-19.
Files named after evidence W01 and W06 repeat those evidence sequences on version 3; they are no
longer copies of the evidence.

| Example | Captured from |
| --- | --- |
| `ready.json`, `health-w01-initial.json`, `rules-w01-initial.json`, `events-w01-initial.json`, `components-w01-initial.json`, `metrics-w01-initial.json` | A normal run like evidence W01 (three `orders` steps), then six ambient ticks |
| `control-block-response.json`, `rules-w06-after-block.json`, `step-helper-denied-response.json`, `health-w06-after-block-probe.json`, `events-w06-after-unblock-probe.json` | The sequence of evidence W06: a helper step, a block, a denied probe, an unblock and a delivered probe |
| `control-isolate-response.json`, `health-workstation-isolated.json` | An orders step, then an isolation |
| `health-workstation-unreachable.json` | `/health` with the `workstation` container stopped |
| `control-restrict-response.json`, `controls-flow-restricted.json`, `step-reconcile-response.json`, `events-flow-restricted.json` | A helper step, the flow restriction, a denied helper step and a delivered reconcile step |
| `control-disable-response.json`, `step-helper-account-disabled-response.json`, `events-account-disabled.json` | A helper step, the account disable and a refused helper step |
| `control-backup-response.json`, `step-helper-backup-isolated-response.json`, `health-backup-isolated.json`, `controls-backup-isolated.json`, `events-backup-isolated.json` | An orders step, the backup intake, an isolation, a helper step with orders from the backup, and a refused `restore_primary` |
| `control-restart-response.json` | An armed fault, a flow restriction that fires it, the reversal, and the repair |
| `step-stager-response.json`, `events-stager.json`, and the same for `drop` and `compromise` | Each 3.0.0 attack activity in a run of its own, with no control in effect |
| `components-controlled.json`, `metrics-controlled.json` | Six ambient ticks with the backup intake, an isolation, a block and an account disable in effect |
| `step-siphon-response.json`, `events-siphon.json`, `metrics-siphon.json` | One `siphon` step in a run of its own, with no control in effect (3.1.0) |
| `traffic-response.json` | `POST /operator/traffic` with `{"enabled": true}` |
| `events-every-event-type.json` | One run of 79 events with every event variant except the gateway's `failed` connection: each activity, the change record, each control and its reversal around a probe, the backup intake, a fired fault with failed orders, and the repair |
| `errors.json` | 36 error bodies: version 2's 29, recaptured byte for byte, and `unknown_activity`, `events_order_unknown`, `restart_running`, `traffic_not_boolean`, `traffic_extra_field` and `components_mixed_runs`. The four chain errors come from the gateway stopped, then restarted. 3.2.0 adds `adapter_forbidden`: a reset sent with the adapter identity |

`/components` and `/metrics` examples were read after the traffic was switched off, so each holds
whole ticks, and `/components` shows `"enabled": false`.

## Version history

| Version | Release | What it added |
| --- | --- | --- |
| 3.5.0 | `warehouse-v3.5.0` | `GET /more-controls`; a flow rate limit the gateway lifts by itself, a quarantined export, ended sessions, each with its reversal, and `wipe_staged_export`, which has none; the adapter serves agent contract 1.5.0 |
| 3.2.0 | `warehouse-v3.2.0` | The scoped adapter identity and its `403 forbidden`; the agent-contract adapter behind the `agent-contract` profile |
| 3.1.0 | `warehouse-v3.1.0` | `GET /metrics`: labeled counters of ambient and step work with modeled bytes; the `siphon` activity |
| 3.0.0 | `warehouse-v3.0.0` | `workstation-08`, `inventory` and `reporting`; a run at boot; ambient traffic metered on `GET /components`; `/operator/traffic`; the `stager`, `drop` and `compromise` activities; a run of 120 steps and 240 itemized orders |
| 2.2.0 | `warehouse-v2.2.0` | `restart_order_service`; `/events?order=oldest` paging; a run of 1,024 events, 60 steps and 120 orders |
| 2.1.0 | `warehouse-v2.1.0` | `GET /controls`; the flow restriction, the account disable and the backup intake, each with its reversal; the `reconcile` activity |
| 2.0.0 | `warehouse-v2.0.0` | `contract_version` and `peers` on `/ready`; `event_sequence` on control and step responses; error `code`, `peer` and `cause` |
| 1.0.x | `warehouse-v1.0.0`, `warehouse-v1.0.1` | The first lab: `/ready`, `/events`, `/health`, `/rules`, `/control` with the block and the isolation |

## Validation record

**Version 3.2.0 (2026-11-19).** The lab was built from this release's files with the
`agent-contract` profile and run in Docker Desktop 29.7.2 (Compose v5.3.1) on Windows 11, with the
console on `LAB_CONSOLE_PORT=8768`. A script inside the `orders` container captured `ready.json`
and the `adapter_forbidden` error; on the host, both, and the other 35 bodies of `errors.json`,
validated against these schemas with Python's `jsonschema` 4.26.0 (Draft 2020-12). `verify.py`
passed in all three modes, with two groups more than 3.1.0's: the scoped identity (its three steps
and `/control` accepted, six other operator routes refused with `403`, a peer route with `401`,
nothing changed by a refusal) and the adapter. `--in-process` and `--local` run the adapter
themselves and check its controls and probes, its journal across a restart and, in process, a lost
answer settled from the lab's events and never resent; in Docker, `verify.py` (inside `orders`)
checks the adapter's reads over the project's network. On the host, the agent's `bra verify-system`
found the adapter on `127.0.0.1:8769` serving the agent contract, and a flow restriction, a `helper`
probe and the reversal, sent through `docker compose exec -T adapter contract-control`, applied,
were denied and lifted as expected, each with its own operation ID.

**Version 3.1.0 (2026-11-18).** The lab was built from this release's files and run in Docker
Desktop 29.7.2 (Compose v5.3.1) on Windows 11, again with the console on `LAB_CONSOLE_PORT=8768`.
A script inside the `orders` container captured `ready.json`, the three `metrics-*` examples and the
three `siphon` examples, switching the traffic on for exactly six ticks where an example says so.
On the host, every one of the 41 example files validated against these schemas with Python's
`jsonschema` 4.26.0 (Draft 2020-12), the 3.0.0 captures included: version 3.1.0 changes no existing
shape. `verify.py` passed in all three modes, 21 groups each; besides 3.0.0's 18, it checks
`/metrics` against an exact per-tick model of the schedule with a step counted alongside, the
controls' effect on every series (denied uploads with their bytes, refused label syncs, a stopped
lane A, failed orders), `/metrics` refusing mixed runs, and `siphon`'s events, volume and which
control stops it. No read route names the activity.

**Version 3.0.0 (2026-11-15).** The lab was built from this release's files and run in Docker
Desktop 29.7.2 (Compose v5.3.1) on Windows 11, with the console on `LAB_CONSOLE_PORT=8768` because
another program held 8767 on that computer. A script drove the routes from inside the `orders`
container, so the credential never left it, and switched the traffic off around each `/components`
read; between its phases the `external`, `workstation` and `gateway` containers were stopped in
turn for the failure cases. The results were validated on the host with Python's `jsonschema`
4.26.0 (Draft 2020-12). All of the following validated against these schemas:

- the 36 example files, 70 bodies in all, each a live 3.0.0 capture;
- 34 more live responses: every control and its reversal, steps under each control including the
  three new activities on an isolated workstation, a fault armed, fired and cleared, `/ready` with
  `reporting` on another run and with a restarted gateway, `/health` after 120 steps, an
  `order=oldest` page, and a helper step with the receiver stopped;
- 22 request bodies: the eleven `/control` pairs, the seven step activities, and the traffic,
  reset, authorize and fault requests;
- 274 events in 33 combinations of type, source, outcome and process, reason, action or
  destination. They include every 3.0.0 variant: `db_query`, `process_start` for all four processes
  with their accounts, uploads to `drop.example.test` and their receipts, and the gateway's
  `failed` connection with the receiver stopped.

`verify.py` passed in all three modes. Besides the version 2 groups, it waits for the boot run and
checks the three new activities with which control stops which part of each, the ambient traffic
against an exact per-tick model of the schedule and the control table, metering that never
changes `/events`, `/health`, `/rules` or `/controls`, `/components` refusing mixed runs, and the
console's defenses. The capture script isn't committed.

The records of versions 2.1.0 and 2.0.0 are in this file at `warehouse-v2.2.0`.
