# Warehouse lab API, version 2

**Status: version 2.2.0, 2026-11-14, to be released as `warehouse-v2.2.0`.** Version 2.2.0 lets an
agent bring the lab back to normal without a reset: a `restart_order_service` repair, forward
paging of `/events` with `order=oldest`, and a run long enough for a demonstration (1,024 retained
events, 60 steps, 120 orders). Every 2.2.0 addition is marked "(2.2.0)" below. See
[What 2.2.0 adds](#what-220-adds).

Version 2.1.0 (2026-11-13, `warehouse-v2.1.0`) added the
controls for the course description's remaining response alternatives (decision D6 in the agent
repository's plan): a flow restriction, an account disable and a backup order-intake station, each
with its reversal, a `GET /controls` read route and a `reconcile` step activity. The agent plan's
task C3a specified it before any code, C3b–C3d implemented it, and C3e released it. Every 2.1.0
addition is marked "(2.1.0)" below.

Version 2.0.0 (2026-11-11, `warehouse-v2.0.0`) adopted lab gaps G1, G2 and G4 (decision D7). Lab
pull request #4 had already put their code on `main` without a contract change; that version gave
it one. Version 2 replaces version 1, which `warehouse-v1.0.0` and `warehouse-v1.0.1` implement.

The table lists the files in this repository's `warehouse/` folder at `warehouse-v2.1.0`; the
agent's vendored `SOURCE.json` records the 2.2.0 files:

| File in `warehouse/` | Git blob | SHA-256 (LF) |
| --- | --- | --- |
| `service.py` | `4caa1eb5003a22e07718e568118dd4c713fd34f7` | `5f8536d744b52d89f02416b87eed3a89ddeb0156ff97e44d1f766baec452b39c` |
| `demo.py` | `8d6a43225c08a469338c405d367e096ee60fef98` | `b4994eb77afeb076dc2bfd9a0eb5144e47e1f67f582b9872f5184052dc7f5fc8` |
| `verify.py` | `22d1c02f30a848958164bf5cef289970e04bf515` | `336f21f1c93ebeb427719d2c9769357f4b084700d08d245dac7ac73f68e378a3` |
| `compose.yaml` | `842aa045aa07ff07a081530e2c5645cdeea3aac1` | `9b42ad6274498d3658de9099d56404be70ee325de69476b3bff2ab7b5d163ffe` |
| `Dockerfile` | `8b403d86dc98fd1773c395293369f677acf4d9e7` | `af85722c205320e1d4498a76f51a6acdacb76a845bc4fb1584880dc5b3e7c8f0` |

`compose.yaml` and `Dockerfile` are unchanged since `warehouse-v1.0.0`. Version 2.0.0's files are
listed in this README at the `warehouse-v2.0.0` tag. Version 1
described lab commit `6ac60db`, which is agent commit `cb27139`, the code that produced evidence
W01–W09; its README is at the `warehouse-v1.0.1` tag.

**Line endings.** This repo's `.gitattributes` gives every checkout LF line endings, so the SHA-256
column holds for any clone. A Windows checkout with `core.autocrlf=true` of the same git blobs has
CRLF bytes and other SHA-256 values; Python reads both forms the same way.

This folder is the lab's own copy of the contract. The agent vendors it under
`integrations/warehouse/contract/` (agent plan task C2a).

## What changed from version 1

| Response | Version 1 keys | Version 2 adds |
| --- | --- | --- |
| `GET /ready` 200 | `ready`, `service`, `run_id` | `contract_version`, and `peers` with each peer's run ID (G1) |
| `POST /control` 200 | `run_id`, `before`, `after` | `event_sequence`, the range of events the control produced (G2) |
| `POST /operator/step` 200 | `run_id`, `orders_accepted`, `requests` | `event_sequence`, the range of events the step produced (G2) |
| Every JSON error body | `error` | `code`, always; `peer` and `cause` for a failure in a chain of service calls (G4) |

Requests, routes, statuses, error messages, events, `/health`, `/rules` and `/events` don't change.
Every version 1 schema forbids unlisted keys, and a consumer that checks exact key sets rejects the
new responses, so the change is breaking and takes MAJOR 2. Schema IDs are
`urn:bounded-response-docker:warehouse:v2:*`.

## What 2.1.0 adds

All additions are of the kinds a MINOR release may make; no existing response changes its key set.

| Addition | Detail |
| --- | --- |
| Read route `GET /controls` | The state of every control: destination, flow, account, workstation and order intake ([controls.schema.json](schemas/controls.schema.json)) |
| Six `/control` pairs | `restrict_network_flow` and `allow_network_flow` (gateway), `disable_account` and `enable_account`, `activate_backup` and `restore_primary` (workstation service) |
| Step activity `reconcile` | Two orders, then the approved `inventory-reconciler` process sends one archive request |
| Event variants | An archive request names its process (`warehouse-helper` or `inventory-reconciler`); `process_start` for `inventory-reconciler`, approved; `control_denial` with reason `account disabled`; an order connection from `backup-station-01`; `control_changed` for the six pairs |
| Error message | `409 "Primary intake is isolated"`, code `conflict`, for `restore_primary` while `workstation-07` is isolated |
| `/health.healthy` meaning | The active intake station must be able to submit: a connected `workstation-07`, or the backup after `activate_backup`. The key set is unchanged |

`contract_version` on `/ready` is `"2.1.0"` from this release on.

## What 2.2.0 adds

All additions are of the kinds a MINOR release may make; no existing response changes its key set.

| Addition | Detail |
| --- | --- |
| `/control` action `restart_order_service` | Target `order-service`, applied by the coordinator. It restarts a failed order service (an injected fault) and has no reversal. It is refused with `409 "The order service is running"` (`conflict`) when nothing has failed, and changes nothing then. Its `before` and `after` are two order-service states |
| `/events` query parameter `order` | `tail` (the default, as before) or `oldest`: the oldest `limit` events after `after`, so a reader can page forward through a whole run |
| Run capacity | 1,024 retained events (`retention_limit`), 60 steps and 120 orders per run, up from 256, 12 and 24 |
| Event variants | `control_changed` from `order-service` for the restart, followed by `health_condition` with `available: true` |
| Error message | `400 "Invalid event order"` for any other `order` value |

`contract_version` on `/ready` is `"2.2.0"` from this release on. The values of `retention_limit`
and of the `completed_steps`, `processed_orders` and `retained_events` bounds change; their keys
don't.

## Versioning and compatibility

- **Detection.** The coordinator's `/ready` reports `contract_version`, `"2.2.0"` in this release. A
  consumer reads the MAJOR and refuses to act on any MAJOR it doesn't support. A version 1 lab
  reports no version: its `/ready` has exactly `ready`, `service` and `run_id`.
- **Within version 2,** a MINOR release may add read routes, `/control` action/target pairs,
  `/operator/step` activities and event variants. The key set of an existing response never changes
  within a MAJOR. Changing one, or removing anything, takes a new MAJOR. A consumer must not assume
  the lists of actions, activities and event variants are final: it never sends one it doesn't know,
  and it handles an event variant it doesn't know explicitly, for example by failing closed.
- `contract_version` is this contract's version. A release that changes the contract sets it to the
  release's version, and its MAJOR always equals the MAJOR of the `warehouse-v*` tag.

## Listeners

All four services run the same image; only the coordinator (`orders`) publishes ports.

| Listener | Container port | Host binding | Methods | Credential |
| --- | --- | --- | --- | --- |
| Read | 8000 | `127.0.0.1:8765` | `GET` read routes | None |
| Control | 8001 | `127.0.0.1:8766` | `POST` control and operator routes | Bearer token |

The read listener also accepts `POST /internal/*` peer routes with the same token. Those routes
are how the services talk to each other. They are **not part of this contract**, and the agent never
calls them.

**Credential.** The coordinator writes one random token to `/state/control-token` (mode 600, in the
`runtime` volume) at boot, and a coordinator restart rotates it. The same token authorizes control,
operator and peer routes. Separate identities for the adapter, the operator and peers are planned
for a later release (agent plan task P4.6, stretch).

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
- **Run binding.** Every `POST` except reset must name the current `run_id` while the run is active,
  else `409 "Run is stale or reset is incomplete"`. A reset creates a new random 24-hex run ID and
  restarts event numbering.
- Services call each other with a 5-second timeout. A peer's HTTP error comes back with the peer's
  status, `"Peer rejected request"` and code `peer_rejected`; an unreachable peer gives `503 "Peer
  unavailable"` and code `peer_unavailable`. Both name in `peer` the deepest service that failed, and
  `peer_rejected` carries that service's own code in `cause`. For example, a probe whose helper
  request reaches a restarted gateway gets `409` with `{"error": "Peer rejected request", "code":
  "peer_rejected", "peer": "gateway", "cause": "run_stale"}`.
- State reads (`/health`, `/rules`, `/controls`) carry no server timestamp.
- State is in memory. After any container restart, the operator must reset before the lab is
  consistent again.

## Read routes (read listener)

### `GET /ready`

`200` body ([ready.schema.json](schemas/ready.schema.json)):

| Field | Meaning |
| --- | --- |
| `ready` | Always `true` |
| `service` | Always `orders` |
| `run_id` | Coordinator run, or `null` until the first reset after coordinator boot |
| `contract_version` | This contract's version, `"2.1.0"` |
| `peers` | Exactly `workstation`, `gateway` and `external`, each with that peer's own run ID |

The coordinator first calls `/ready` on the workstation, gateway and external services; if one
fails, `/ready` returns that failure instead (`503 "Peer unavailable"`). A peer that restarted still
answers, but it has lost its run: `peers` shows `null` for it until the next reset (G1, closed). The
lab is consistent only when `run_id` is not `null` and every peer's run ID equals it.

### `GET /health`

`200` body ([health.schema.json](schemas/health.schema.json)):

| Field | Meaning |
| --- | --- |
| `run_id` | Coordinator run, or `null` before the first reset |
| `healthy` | `true` only when the run is active, no order fault is active, the workstation service is on the same run, and the active order-intake station can submit: `workstation-07` while connected, or `backup-station-01` after `activate_backup` (2.1.0). In 2.0.0 the intake was always `workstation-07`, so this meant a healthy workstation |
| `order_service.available` | `true` when the run is active and no order fault is active |
| `order_service.processed_orders` | Accepted orders this run, 0–120 (0–24 before 2.2.0) |
| `workstation` | The workstation's own state: `run_id`, `source_asset` (`workstation-07`), `healthy` (run active and connected), `connected`, `completed_steps` (0–60; 0–12 before 2.2.0). If the coordinator can't reach it, exactly `{"healthy": false, "connected": false, "run_id": null}`, and the top-level `healthy` is `false` |
| `telemetry.healthy` | Whether the run is active |
| `telemetry.retained_events` | Events currently retained, 0–1,024 (0–256 before 2.2.0) |
| `telemetry.dropped_events` | Events evicted by retention this run |

### `GET /rules`

`200` body: `{"run_id", "destination": "archive.example.test", "blocked": <bool>}`
([rules.schema.json](schemas/rules.schema.json)). The coordinator relays the gateway's answer, so
`run_id` is the **gateway's** run: it is `null` after a gateway restart, even while the coordinator
still has a run (RC-08 in the agent repo's
[response verification contract](https://github.com/andrewhe6/bounded-response-agent/blob/2e5776fd6371f8c655f93b905e9becc4f111f241/tests/warehouse_evaluation/response_verification_contract.md)).

### `GET /controls` (2.1.0)

`200` body ([controls.schema.json](schemas/controls.schema.json)), exactly:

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
| `destination.blocked` | The gateway denies every archive request | `block_one_destination`, `unblock_one_destination` |
| `flow.restricted` | The gateway denies archive requests from `warehouse-helper` on `workstation-07`, and still forwards `inventory-reconciler` | `restrict_network_flow`, `allow_network_flow` |
| `account.enabled` | `warehouse-helper` runs as `svc-warehouse-helper`; while disabled, helper and bulk activity is refused | `disable_account`, `enable_account` |
| `workstation.connected` | `workstation-07` takes part in steps | `isolate_workstation`, `reconnect_workstation` |
| `order_intake.active` | The station whose orders a step submits: `workstation-07` or `backup-station-01` | `activate_backup`, `restore_primary` |

The coordinator reads the gateway and the workstation service and answers only while both are on
its run: before the first reset, or after a peer restart, it returns `409 "Run is stale or reset is
incomplete"` (`run_stale`). A peer that can't be reached gives `503 "Peer unavailable"`. The route
never reports fault, scenario or operator state. A reset sets every field back to the values shown
above.

### `GET /events`

| Query parameter | Rule | Default |
| --- | --- | --- |
| `limit` | Integer 1–100 | 50 |
| `after` | Integer ≥ 0, an exclusive sequence cursor | 0 |
| `run_id` | Optional guard: if it is not the current run, `409 "Run changed"` | none |
| `order` (2.2.0) | `tail` or `oldest` | `tail` |

Each parameter may appear once. An unknown or repeated parameter gives `400 "Invalid request"`, a
non-integer `limit` or `after` gives `400 "Invalid event bounds"`, an `order` other than `tail` or
`oldest` gives `400 "Invalid event order"`, and an out-of-range value gives `400 "Invalid request"`.

`200` body ([events.schema.json](schemas/events.schema.json)):

| Field | Meaning |
| --- | --- |
| `run_id` | Coordinator run, or `null` before the first reset |
| `events` | Up to `limit` events, ascending by sequence |
| `latest_sequence` | Sequence of the newest event emitted this run (0 if none) |
| `dropped_events` | Events evicted by retention this run |
| `truncated` | `true` when more than `limit` retained events matched `after` |
| `retention_limit` | Always 1,024 (256 before 2.2.0) |

**By default the selection is a tail.** The lab keeps the newest 1,024 events. It selects the
retained events with sequence greater than `after` and returns the **newest** `limit` of them. When
`truncated` is `true`, the events between `after` and the returned tail are omitted.

**`order=oldest` pages forward (2.2.0).** It returns the **oldest** `limit` of the same selection.
To read a whole run, start at `after=0` and repeat with `after` set to the last returned sequence
until `truncated` is `false`; each page must continue the last without a gap. Events that have left
retention (`dropped_events` greater than 0) can't be read by any query.

A history is the complete run only when `truncated` is `false` on the last read, `dropped_events` is
0, and the events run gaplessly from `evt-000001` to `latest_sequence`.

### Event model

Each event has these fields; the schema enumerates the exact variants.

| Field | Meaning |
| --- | --- |
| `event_id` | `evt-` plus the sequence, zero-padded to six digits; unique and increasing within a run |
| `run_id` | Always equals the envelope's `run_id` |
| `timestamp` | Coordinator receipt time, ISO 8601 UTC with `+00:00` |
| `source_asset` | The producing service (below) |
| `workstation_id`, `user_id` | Always `workstation-07` and `warehouse-operator` (subject fields kept for the shared event envelope) |
| `command` | Always equals `event_type` |
| `event_type`, `detail`, `outcome` | Below. `observed` records a completed operation, `denied` a control denial, `failed` an unsuccessful operation. |

| `event_type` | `source_asset` | `outcome` | `detail` |
| --- | --- | --- | --- |
| `order_update` | `order-service` | `observed`, or `failed` while an order fault is active | `order_id` (≤ 48 chars), `accepted` |
| `network_connection` | `workstation-07`, or `backup-station-01` while the backup is active (2.1.0) | `observed` | `destination: order-service`, `process: fulfillment-client`, `connection: completed` |
| `network_connection` | `gateway` | `observed`, `denied`, `failed` | `destination: archive.example.test`, `process`: `warehouse-helper`, or `inventory-reconciler` (2.1.0); `connection`: `completed` when observed, otherwise equal to the outcome |
| `process_start` | `workstation-07` | `observed` | `process: warehouse-helper` with `approved_status: unknown`, or `process: inventory-reconciler` with `approved_status: approved` (2.1.0); `modeled: true` |
| `destination_received` | `external` | `observed` | `request_number`, counting receipts this run |
| `control_denial` | `workstation-07` | `denied` | `reason`: `workstation isolated`, or `account disabled` (2.1.0) |
| `change_record` | `change-register` | `observed` | The fixed record `CHG-WH-001`: `status`, `scope`, `process`, `destination`, `max_requests: 9`, `purpose`, `run_id` |
| `health_condition` | `order-service` | `observed` | `available` |
| `control_changed` | `gateway` or `workstation` | `observed` | `action`, `target`: one of the control pairs below |

Process events are modeled application evidence, not kernel telemetry. Scenario names, armed-fault
state and expected answers never appear in read routes.

## Control routes (control listener)

### `POST /control`

Request: `{"run_id", "action", "target"}` with exactly one of these pairs
([control.schema.json](schemas/control.schema.json), `#/$defs/request`):

| `action` | `target` | Applied by | `before` and `after` |
| --- | --- | --- | --- |
| `block_one_destination` | `archive.example.test` | gateway | Gateway rules |
| `unblock_one_destination` | `archive.example.test` | gateway | Gateway rules |
| `isolate_workstation` | `workstation-07` | workstation | Workstation states |
| `reconnect_workstation` | `workstation-07` | workstation | Workstation states |
| `restrict_network_flow` (2.1.0) | `workstation-07/warehouse-helper>archive.example.test` | gateway | `/controls` views |
| `allow_network_flow` (2.1.0) | `workstation-07/warehouse-helper>archive.example.test` | gateway | `/controls` views |
| `disable_account` (2.1.0) | `svc-warehouse-helper` | workstation | `/controls` views |
| `enable_account` (2.1.0) | `svc-warehouse-helper` | workstation | `/controls` views |
| `activate_backup` (2.1.0) | `order-intake` | workstation | `/controls` views |
| `restore_primary` (2.1.0) | `order-intake` | workstation | `/controls` views |
| `restart_order_service` (2.2.0) | `order-service` | coordinator | Order-service states: `{"run_id", "available", "processed_orders"}` |

`activate_backup` moves order intake to `backup-station-01` and `restore_primary` moves it back to
`workstation-07`. `restore_primary` is refused while `workstation-07` is isolated, with `409
"Primary intake is isolated"` (`conflict`), and changes nothing. An unknown action gives `400
"Unsupported action"`, and a mismatched target gives `400 "Target is outside control scope"`.

`restart_order_service` (2.2.0) is a repair, not a containment. It clears a fault that has fired,
emits `control_changed` from `order-service` and then `health_condition` with `available: true`,
and leaves every other control as it was. It doesn't disarm a fault that is armed but hasn't fired.
While the service is running it is refused with `409 "The order service is running"`
(`conflict`) and changes nothing; it has no reversal.

On success the coordinator reads the current state, applies the control, and emits one
`control_changed` event. It then returns `200` with `{"run_id", "before", "after",
"event_sequence"}` (`#/$defs/response`). `before` and `after` hold two gateway rules, two
workstation states or, for the 2.1.0 pairs, two `/controls` views. `event_sequence` is `{"after":
n, "last": m}`: the control produced exactly the events with a sequence greater than `n` and at
most `m` (G2, closed). The control sets the requested state idempotently, but **every accepted
request emits `control_changed`**, even one that changes nothing (G3).

If the operator armed a fault, the first forward control afterwards makes the order service
unavailable and emits `health_condition` with `available: false`, inside the control's
`event_sequence`. A forward control is a block or an isolation and, since 2.1.0, a flow
restriction or an account disable; `activate_backup` never fires it. The `200` is not a verified
outcome: it shows control state, not mission health. There is no operation ID; a consumer
reconciles a lost response from the `control_changed` event and a state read-back.

### `POST /operator/step`

Request `{"run_id", "activity"}`, where `activity` is `orders`, `helper`, `bulk` or `reconcile`
(2.1.0) ([operator.schema.json](schemas/operator.schema.json), `#/$defs/step_request`). Every step
first attempts two orders from the active intake station. Then `helper` starts `warehouse-helper`
(`process_start`, approval unknown), which sends one archive request; `bulk` does the same with
three requests; and `reconcile` starts `inventory-reconciler` (`process_start`, approved), which
sends one. The response is `{"run_id", "orders_accepted": 0–2, "requests": [outcome, ...],
"event_sequence": {"after": n, "last": m}}` (`#/$defs/step_response`). The step produced exactly the
events with a sequence greater than `n` and at most `m` (G2, closed). The lab handles control and
operator requests one at a time, so no other request's events fall in that range. Events in the
range can already have left the 1,024-event retention window; compare with `dropped_events`.

How the controls shape a step:

| State | The two orders | `helper`, `bulk` | `reconcile` |
| --- | --- | --- | --- |
| No control in effect | From `workstation-07` | As above | As above |
| `workstation-07` isolated, intake on `workstation-07` | Not sent: one `control_denial` (`workstation isolated`), and the step ends with `orders_accepted: 0, requests: []` | — | — |
| `workstation-07` isolated, intake on the backup (2.1.0) | From `backup-station-01` | One `control_denial` (`workstation isolated`), no request | Same |
| Intake on the backup, workstation connected (2.1.0) | From `backup-station-01` | As above | As above |
| `svc-warehouse-helper` disabled (2.1.0) | Unaffected | No `process_start` and no request: one `control_denial` (`account disabled`), `requests: []` | Unaffected |
| Flow restricted (2.1.0) | Unaffected | Each request `denied` at the gateway, no receipt | Forwarded and received |
| Destination blocked | Unaffected | Each request `denied` at the gateway, no receipt | Same |

The run allows 60 steps (`409 "Run step budget exhausted"`), and the order service accepts at most
120 orders per run (12 and 24 before 2.2.0). A step that fails part-way, for example on a peer failure, returns an error and no
`event_sequence`, but the events it emitted before the failure remain.

### `POST /operator/reset`, `/operator/authorize`, `/operator/fault`

These are trusted-operator routes ([operator.schema.json](schemas/operator.schema.json)):

- **Reset** `{"run_id"}`: the current run, or `null` only for the first reset after boot (else
  `409 "Run changed"`). It starts a new run and clears events, counts, rules, isolation and faults,
  and since 2.1.0 the flow restriction, the account disable and the backup intake. It returns
  `{"run_id": <new>}`.
- **Authorize** `{"run_id"}` emits the fixed change record once per run (`409 "Authorization already
  recorded"`). It returns `{"recorded": true, "run_id"}`.
- **Fault** `{"run_id", "operation"}` with `arm_after_action` or `clear`. It returns `{"run_id",
  "fault_active", "armed"}`. Clearing emits `health_condition` with `available: true`. These keys are
  operator-only; the agent's adapter rejects them if they ever appear in evidence.

## What the agent may call

| Caller | Routes |
| --- | --- |
| Monitor and Decision, through read-only tools | `GET /events?limit=100&after=0`, its pages `GET /events?limit=100&after=N&order=oldest` (2.2.0), `/health`, `/rules`, and `/controls` (2.1.0) |
| Executor or adapter, reads | Those reads with the `run_id` guard on `/events`, plus `/ready` |
| Executor or adapter, writes, only under a grant | `POST /control` with exactly one of the eleven actions in the table above, each with its exact target: since 2.1.0 that includes `isolate_workstation` and `reconnect_workstation`, and since 2.2.0 `restart_order_service`. `POST /operator/step` with `helper`, `orders` or `reconcile` (2.1.0) as a verification probe. The agent's reviewed policy and action registry narrow these further; see the agent repo's action catalog |

Everything else is refused before sending: reset, authorize, fault, `bulk` and `/internal/*`. This
is the agent's response verification contract rule C10. Version 2.1.0 adds `/controls`, the six new
pairs, isolation and reconnection, and the `reconcile` probe to the list; version 2.2.0 adds
`restart_order_service` and the `order=oldest` pages. Reset, authorize, fault and `bulk` stay
refused: the repair restarts a failed service, but only the operator can arm or clear a fault.

## Error catalog

Every error body has `error` and `code`. The codes are `invalid_request`, `malformed_request`,
`unauthorized`, `not_found`, `unsupported_action`, `target_out_of_scope`, `run_stale`,
`run_changed`, `step_budget_exhausted`, `conflict`, `peer_run_changed`, `peer_rejected`,
`peer_unavailable` and `unavailable`.

| Status | Message | `code` | Where | Consumer action |
| --- | --- | --- | --- | --- |
| 400 | `Invalid request` | `invalid_request` | Body not an object; `/events` key unknown, repeated or out of range | Fix the request; never retry unchanged |
| 400 | `Unexpected or missing fields` | `invalid_request` | Body fields differ from the route's exact set | Same |
| 400 | `Query not accepted` | `invalid_request` | `POST` with a query string | Same |
| 400 | `Body must be 1-4096 bytes` | `invalid_request` | Empty or oversized `POST` body | Same |
| 400 | `Invalid event bounds` | `invalid_request` | Non-integer `limit` or `after` | Same |
| 400 | `Malformed request` | `malformed_request` | Body is not JSON | Same |
| 400 | `Unsupported action` | `unsupported_action` | Unknown `/control` action | Same |
| 400 | `Target is outside control scope` | `target_out_of_scope` | Action and target don't pair | Same |
| 401 | `Unauthorized` | `unauthorized` | Missing or wrong token | Stop and alert the operator: credential provisioning failed |
| 404 | `Unknown read route`, `No read routes on control listener`, `Unknown control route`, `Unknown route` | `not_found` | Wrong path or listener | Fix the request |
| 409 | `Run is stale or reset is incomplete` | `run_stale` | Run changed, reset in progress, or coordinator restarted | The approval is void for this run |
| 409 | `Run changed` | `run_changed` | `/events` guard or reset with the wrong run | Same |
| 409 | `Run step budget exhausted` | `step_budget_exhausted` | 12 steps used | No probe possible; deny or report |
| 409 | `Authorization already recorded` | `conflict` | Second authorize in a run | Operator error |
| 409 | `Primary intake is isolated` (2.1.0) | `conflict` | `restore_primary` while `workstation-07` is isolated | Reconnect first; nothing changed |
| The peer's | `Peer rejected request` | `peer_rejected`, with `peer` and, when the peer sent one, `cause` | A peer refused an internal call, often because it lost its run (`cause` `run_stale`) | Re-read state before deciding (no blind retry) |
| 503 | `Peer unavailable` | `peer_unavailable`, with `peer` | A peer is down | Same |
| 503 | `Service unavailable` | `unavailable` | The service could not read its credential or another local resource | Same |

Peer routes only, outside this contract: `Peer run changed` (409, `peer_run_changed`), `Step budget
exhausted` (409, `step_budget_exhausted`), `Order budget exhausted` (409, `conflict`), `Unknown
destination` (400, `invalid_request`) and `Unknown internal route` (404, `not_found`). An agent route
never returns them directly; their code can reach a client as the `cause` of `peer_rejected`.

## Known gaps

| # | Gap | Status and consumer rule |
| --- | --- | --- |
| G1 | In version 1, `/ready` was 200 after a peer restart and couldn't show it | **Closed in version 2.** Require every run ID in `/ready.peers` to equal `run_id` |
| G2 | In version 1, a step or control response didn't name the events it produced | **Closed in version 2.** Judge a step or control by the events in its `event_sequence` |
| G3 | A duplicate control emits `control_changed` | Open. Read state first; deny a control that is already in effect |
| G4 | In version 1, errors were free text | **Closed in version 2.** Classify by status and `code`; `peer` and `cause` locate a failure in a chain |
| — | `/events` is a tail with 256-event retention | Open. Fail closed on `truncated`, `dropped_events` or gaps |
| — | `/control` has no operation ID | Open. Reconcile a lost response by event plus read-back; never resend blindly |
| — | One credential for all routes | Open. Scoped identities are planned for a later release (agent plan task P4.6, stretch) |
| F1 | `verify.py --local` failed in `warehouse-v1.0.0` | Fixed in `warehouse-v1.0.1` |

## Files

| Schema | Validates |
| --- | --- |
| [ready.schema.json](schemas/ready.schema.json) | `GET /ready` 200 |
| [health.schema.json](schemas/health.schema.json) | `GET /health` 200 |
| [rules.schema.json](schemas/rules.schema.json) | `GET /rules` 200 |
| [controls.schema.json](schemas/controls.schema.json) | `GET /controls` 200 (2.1.0) |
| [events.schema.json](schemas/events.schema.json) | `GET /events` 200, including every event variant |
| [control.schema.json](schemas/control.schema.json) | `POST /control`: `#/$defs/request` and `#/$defs/response` |
| [operator.schema.json](schemas/operator.schema.json) | `/operator/*` requests and responses |
| [error.schema.json](schemas/error.schema.json) | Every JSON error body |

| Example | Source |
| --- | --- |
| `events-w01-initial.json`, `health-w01-initial.json`, `rules-w01-initial.json` | Evidence W01 (normal run), copied unchanged |
| `rules-w06-after-block.json`, `health-w06-after-block-probe.json`, `events-w06-after-unblock-probe.json` | Evidence W06 (block, probe, unblock, probe), copied unchanged |
| `health-workstation-isolated.json`, `events-every-event-type.json` | Live captures from the version 1 lab, 2026-11-09; version 2 doesn't change their shape |
| `ready.json`, `control-block-response.json`, `control-isolate-response.json`, `step-helper-denied-response.json`, `errors.json` | Live captures from the version 2 lab, 2026-11-11. `errors.json` holds 28 cases: the 24 of version 1, and four failures in a chain of service calls, with the gateway stopped or restarted |

2.1.0 examples, live captures from the lab in Docker as each control landed:

| Example | Source |
| --- | --- |
| `control-restrict-response.json`, `controls-flow-restricted.json`, `step-reconcile-response.json`, `events-flow-restricted.json` | One run, 2026-11-13: a helper step, a flow restriction, a denied helper step and a delivered reconcile step |
| `control-disable-response.json`, `step-helper-account-disabled-response.json`, `events-account-disabled.json` | One run, 2026-11-13: a helper step, an account disable and a refused helper step |
| `control-backup-response.json`, `step-helper-backup-isolated-response.json`, `health-backup-isolated.json`, `controls-backup-isolated.json`, `events-backup-isolated.json`, and `restore_primary_isolated` in `errors.json` | One run, 2026-11-13: an orders step, backup activation, isolation, a helper step with orders from the backup, and a refused `restore_primary` |

## Validation record

**Version 2.1.0 (2026-11-13).** The lab was built from this release's files and run in Docker
Desktop 29.7.2 (Compose v5.3.1) on Windows 11. A script drove the routes from inside the `orders`
container, so the credential never left it, and the results were validated on the host with
Python's `jsonschema` 4.26.0 (Draft 2020-12). All of the following validated against these schemas:

- the 25 examples, 53 bodies in all, including the 29 error cases in `errors.json`. The 12 new
  examples and the new error case are live 2.1.0 captures;
- 62 live responses, 57 successes and 5 errors. They cover every read route including `/controls`;
  `/control` with all ten actions, among them `restore_primary` refused while isolated and accepted
  after reconnection; `/operator/step` with all four activities, with no control, with the
  restriction, disable, backup and isolation all in effect, and with an armed fault fired by a
  disable after `activate_backup` left it armed; fault arming; and wrong targets for each new pair
  and an unknown activity;
- every 2.1.0 event variant, observed live: a `reconcile` request (`inventory-reconciler`, approved),
  a helper request denied by the flow restriction, a `control_denial` for `account disabled`, order
  connections from `backup-station-01`, and `control_changed` for the new pairs. Across the examples,
  21 combinations of type, source, outcome and process or reason occur.

`verify.py` passed in all three modes. Besides the 2.0.0 drift checks, it now asserts the exact
`/controls` key sets, and has a `PASS` group for the flow restriction with `reconcile`, the account
disable, and the backup intake with isolation. The sweep script isn't committed.

**Version 2.0.0 (2026-11-11).** The record below is the 2.0.0 release's and is kept unchanged.

On 2026-11-11, the lab was built from this release's files and run in Docker Desktop 29.7.2
(Compose v5.3.1) on Windows 11. A script drove every route from inside the `orders` container, so
the credential never left it, and the results were validated on the host with Python's `jsonschema`
4.26.0 (Draft 2020-12). All of the following validated against these schemas:

- the 13 examples, including the 28 error cases in `errors.json`;
- 105 live responses, 71 successes and 34 errors. They cover every read route; `/control` with all
  four actions; `/operator/step` with all three activities, including an isolated workstation and an
  active order fault; reset, authorize and fault; `/ready` with every peer on the run and with a
  restarted gateway (`peers.gateway` `null`); and `/health` with the workstation stopped (the
  unreachable form);
- live error bodies for 24 of the 25 messages and 13 of the 14 codes, from both listeners, from peer
  routes, and from service chains with the gateway stopped or restarted;
- every event variant in the schema, 13 combinations of type, source and outcome, all observed live.
  The gateway's `failed` connection was produced with the receiver stopped;
- all 70 events, health and rules files in evidence W01–W09 in the agent repository. Version 2
  doesn't change their shape.

Only `Service unavailable` (`unavailable`), which needs an unreadable credential file, is documented
from the code alone. Thirteen hand-made invalid bodies were rejected as expected. They include the
version 1 form of every changed response, and error bodies with a wrong or unknown `code` or a
misplaced `peer` or `cause`. The validation script isn't committed. The lab's own drift check is
`verify.py`: it asserts the exact key sets of `/ready`, a `/control` response, a step response and
an error body, in all three of its modes.
