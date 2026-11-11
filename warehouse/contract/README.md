# Warehouse lab API, version 1 (P0.5)

**Status: draft for review, 2026-11-09; copied into this repo in P1.2, 2026-11-10.** This describes
the lab exactly as it behaves today, with no behavior change. The lab code it describes is this
repository's `warehouse/` folder. Its files come from lab commit `6ac60db`, where they sat at the
repository root: the subtree split of the agent repo's `environments/docker_demo/` at agent commit
`cb27139`, the code that produced evidence W01–W09. Agent commit `1999025` has the same files.

| File in `warehouse/` | Git blob | SHA-256 (LF) |
| --- | --- | --- |
| `service.py` | `81d1e1ddfae439590cf26239f6c62750c5587e37` | `8622f3e15bf6fad318a8581351ba0ea8abc4b972dd42632554e37866694d2b03` |
| `demo.py` | `d1ae7c69c2d08c61ab81726f1e63692311375c34` | `b0f46164c371c12891aa3e09f4b5fafd6655dd2dada516d0d4474c5842ffabad` |
| `verify.py` | `74f1aafdfe5bce7f00e9432827642ffc3c82c48a` | `e1bb635303efce21d395d537e2c5576526e057b630b994ce5d62f00929d756de` |
| `compose.yaml` | `842aa045aa07ff07a081530e2c5645cdeea3aac1` | `9b42ad6274498d3658de9099d56404be70ee325de69476b3bff2ab7b5d163ffe` |
| `Dockerfile` | `8b403d86dc98fd1773c395293369f677acf4d9e7` | `af85722c205320e1d4498a76f51a6acdacb76a845bc4fb1584880dc5b3e7c8f0` |

`warehouse-v1.0.1` changes only `verify.py`, with the `--local` fix: git blob
`6096414e63c0eff8c8d4bf4597b0428c57448feb`, SHA-256 (LF)
`66ca55009f866578caacd2f26f40a1d0cf50e9f26b2c1f56de65df1728bc8e53`. The services are
unchanged.

**Line endings.** This repo's `.gitattributes` gives every checkout LF line endings, so the SHA-256
column holds for any clone. The P0.5 draft of this table, and the W01–W09 evidence manifest, list
SHA-256 values of a Windows checkout with `core.autocrlf=true` (CRLF bytes) of the same git blobs,
for example `fe4575bb…506d` for `service.py`. Python reads both forms the same way.

This folder is the lab's own copy of the contract, released with `warehouse-v1.0.0`. The agent vendors it
under `integrations/warehouse/contract/` (P1.3).

**Version detection.** v1 reports no version. A consumer recognizes v1 by the exact key sets of
`/health`, `/rules` and `/events` (see the schemas). `warehouse-v1.1.0` (P4.6) adds `contract_version`
to `/ready` only and leaves the other key sets unchanged.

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
operator and peer routes. `warehouse-v1.1.0` (P4.6) replaces it with separate identities for the adapter,
the operator and peers.

## Rules for every request

- Every response body is one JSON object with `Content-Type: application/json`, except that an
  unsupported HTTP method (`PUT`, `DELETE`, `HEAD`, ...) gets `501` with an HTML body.
- Errors use `{"error": "<message>"}` ([error.schema.json](schemas/error.schema.json)). The message
  set is fixed; classify by status plus exact message (see the error catalog).
- Every `POST` must carry `Authorization: Bearer <token>`, compared in constant time (else `401
  "Unauthorized"`). It must have no query string (`400 "Query not accepted"`) and a body of 1–4096
  bytes (`400 "Body must be 1-4096 bytes"`). The body must parse as JSON (`400 "Malformed
  request"`) and be an object (`400 "Invalid request"`) with exactly the documented fields (`400
  "Unexpected or missing fields"`).
- **Run binding.** Every `POST` except reset must name the current `run_id` while the run is active,
  else `409 "Run is stale or reset is incomplete"`. A reset creates a new random 24-hex run ID and
  restarts event numbering.
- Services call each other with a 5-second timeout. A peer's HTTP error comes back with the peer's
  status and `"Peer rejected request"`; an unreachable peer gives `503 "Peer unavailable"`.
- State reads (`/health`, `/rules`) carry no server timestamp.
- State is in memory. After any container restart, the operator must reset before the lab is
  consistent again.

## Read routes (read listener)

### `GET /ready`

`200` body: `{"ready": true, "service": "orders", "run_id": <run ID or null>}`
([ready.schema.json](schemas/ready.schema.json)). The coordinator first calls `/ready` on the
workstation, gateway and external services; if one fails, `/ready` returns that failure instead
(`503 "Peer unavailable"` or the peer's status). `run_id` is `null` until the first reset after
coordinator boot.

**Limit (G1):** a peer that restarted answers `200` even though it has lost its run. `/ready` does not
show peer run IDs, so it cannot prove the peers share the coordinator's run.

### `GET /health`

`200` body ([health.schema.json](schemas/health.schema.json)):

| Field | Meaning |
| --- | --- |
| `run_id` | Coordinator run, or `null` before the first reset |
| `healthy` | `true` only when the run is active, no order fault is active, and the workstation is healthy on the same run |
| `order_service.available` | `true` when the run is active and no order fault is active |
| `order_service.processed_orders` | Accepted orders this run, 0–24 |
| `workstation` | The workstation's own state: `run_id`, `source_asset` (`workstation-07`), `healthy`, `connected`, `completed_steps` (0–12). If the coordinator can't reach it, exactly `{"healthy": false, "connected": false, "run_id": null}` |
| `telemetry.healthy` | Whether the run is active |
| `telemetry.retained_events` | Events currently retained, 0–256 |
| `telemetry.dropped_events` | Events evicted by retention this run |

### `GET /rules`

`200` body: `{"run_id", "destination": "archive.example.test", "blocked": <bool>}`
([rules.schema.json](schemas/rules.schema.json)). The coordinator relays the gateway's answer, so
`run_id` is the **gateway's** run: it is `null` after a gateway restart, even while the coordinator
still has a run (RC-08 in the agent repo's
[response verification contract](https://github.com/andrewhe6/bounded-response-agent/blob/2e5776fd6371f8c655f93b905e9becc4f111f241/tests/warehouse_evaluation/response_verification_contract.md)).

### `GET /events`

| Query parameter | Rule | Default |
| --- | --- | --- |
| `limit` | Integer 1–100 | 50 |
| `after` | Integer ≥ 0, an exclusive sequence cursor | 0 |
| `run_id` | Optional guard: if it is not the current run, `409 "Run changed"` | none |

Each parameter may appear once. An unknown or repeated parameter gives `400 "Invalid request"`, a
non-integer `limit` or `after` gives `400 "Invalid event bounds"`, and an out-of-range value gives
`400 "Invalid request"`.

`200` body ([events.schema.json](schemas/events.schema.json)):

| Field | Meaning |
| --- | --- |
| `run_id` | Coordinator run, or `null` before the first reset |
| `events` | Up to `limit` events, ascending by sequence |
| `latest_sequence` | Sequence of the newest event emitted this run (0 if none) |
| `dropped_events` | Events evicted by retention this run |
| `truncated` | `true` when more than `limit` retained events matched `after` |
| `retention_limit` | Always 256 |

**Selection is a tail, not a page.** The lab keeps the newest 256 events. It selects the retained
events with sequence greater than `after` and returns the **newest** `limit` of them. When
`truncated` is `true`, the events between `after` and the returned tail are omitted, and no query
can retrieve them. `after` works as a cursor only when fewer than `limit` new events exist.
A read is a complete run history only when `after=0`, `truncated` is `false`, `dropped_events` is 0,
and the events run gaplessly from `evt-000001` to `latest_sequence`.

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
| `network_connection` | `workstation-07` | `observed` | `destination: order-service`, `process: fulfillment-client`, `connection: completed` |
| `network_connection` | `gateway` | `observed`, `denied`, `failed` | `destination: archive.example.test`, `process: warehouse-helper`, `connection`: `completed` when observed, otherwise equal to the outcome |
| `process_start` | `workstation-07` | `observed` | `process: warehouse-helper`, `approved_status: unknown`, `modeled: true` |
| `destination_received` | `external` | `observed` | `request_number`, counting receipts this run |
| `control_denial` | `workstation-07` | `denied` | `reason: workstation isolated` |
| `change_record` | `change-register` | `observed` | The fixed record `CHG-WH-001`: `status`, `scope`, `process`, `destination`, `max_requests: 9`, `purpose`, `run_id` |
| `health_condition` | `order-service` | `observed` | `available` |
| `control_changed` | `gateway` or `workstation` | `observed` | `action`, `target`: one of the four control pairs below |

Process events are modeled application evidence, not kernel telemetry. Scenario names, armed-fault
state and expected answers never appear in read routes.

## Control routes (control listener)

### `POST /control`

Request: `{"run_id", "action", "target"}` with exactly one of these pairs
([control.schema.json](schemas/control.schema.json), `#/$defs/request`):

| `action` | `target` | Applied by |
| --- | --- | --- |
| `block_one_destination` | `archive.example.test` | gateway |
| `unblock_one_destination` | `archive.example.test` | gateway |
| `isolate_workstation` | `workstation-07` | workstation |
| `reconnect_workstation` | `workstation-07` | workstation |

An unknown action gives `400 "Unsupported action"`, and a mismatched target gives `400 "Target is outside
control scope"`.

On success the coordinator reads the peer's state (`/rules` or the workstation's health), applies the
control, and emits one `control_changed` event. It then returns `200` with `{"run_id", "before",
"after"}`, holding two gateway rules or two workstation states (`#/$defs/response`). The control
sets the requested state idempotently, but **every accepted request emits `control_changed`**, even
one that changes nothing (G3).

If the operator armed a fault, the first block or isolation afterwards makes the order service
unavailable and emits `health_condition` with `available: false`. The `200` is not a verified
outcome: it shows rule or connection state, not mission health. There is no operation ID; a consumer
reconciles a lost response from the `control_changed` event and a state read-back.

### `POST /operator/step`

Request `{"run_id", "activity"}`, where `activity` is `orders`, `helper` or `bulk`
([operator.schema.json](schemas/operator.schema.json), `#/$defs/step_request`). The workstation
attempts two orders. `helper` adds one archive request and `bulk` adds three, each with a
`process_start`. The response is `{"run_id", "orders_accepted": 0–2, "requests": [outcome, ...]}`
(`#/$defs/step_response`).

An isolated workstation emits `control_denial` and returns `orders_accepted: 0, requests: []`. The
run allows 12 steps (`409 "Run step budget exhausted"`), and the order service accepts at most 24
orders per run.

### `POST /operator/reset`, `/operator/authorize`, `/operator/fault`

These are trusted-operator routes ([operator.schema.json](schemas/operator.schema.json)):

- **Reset** `{"run_id"}`: the current run, or `null` only for the first reset after boot (else
  `409 "Run changed"`). It starts a new run and clears events, counts, rules, isolation and faults.
  It returns `{"run_id": <new>}`.
- **Authorize** `{"run_id"}` emits the fixed change record once per run (`409 "Authorization already
  recorded"`). It returns `{"recorded": true, "run_id"}`.
- **Fault** `{"run_id", "operation"}` with `arm_after_action` or `clear`. It returns `{"run_id",
  "fault_active", "armed"}`. Clearing emits `health_condition` with `available: true`. These keys are
  operator-only; the agent's adapter rejects them if they ever appear in evidence.

## What the agent may call

| Caller | Routes |
| --- | --- |
| Monitor and Decision, through read-only tools | `GET /events?limit=100&after=0`, `/health`, `/rules` |
| Executor or adapter, reads | Those reads with the `run_id` guard on `/events`, plus `/ready` |
| Executor or adapter, writes, only under a grant | `POST /control` with `block_one_destination` or `unblock_one_destination` → `archive.example.test`; `POST /operator/step` with `helper` or `orders` as a verification probe (agent repo [action catalog](https://github.com/andrewhe6/bounded-response-agent/blob/2e5776fd6371f8c655f93b905e9becc4f111f241/docs/action-catalog.md)) |

Everything else is refused before sending: reset, authorize, fault, `bulk`, isolation, reconnection
and `/internal/*`. This is the agent's response verification contract rule C10, narrowed by the
agent's reviewed policy `POL-WH-RESPONSE`.

## Error catalog

| Status | Message | Where | Consumer action |
| --- | --- | --- | --- |
| 400 | `Invalid request` | Body not an object; `/events` key unknown, repeated or out of range | Fix the request; never retry unchanged |
| 400 | `Unexpected or missing fields` | Body fields differ from the route's exact set | Same |
| 400 | `Malformed request` | Body is not JSON | Same |
| 400 | `Query not accepted` | `POST` with a query string | Same |
| 400 | `Body must be 1-4096 bytes` | Empty or oversized `POST` body | Same |
| 400 | `Invalid event bounds` | Non-integer `limit` or `after` | Same |
| 400 | `Unsupported action` | Unknown `/control` action | Same |
| 400 | `Target is outside control scope` | Action and target don't pair | Same |
| 401 | `Unauthorized` | Missing or wrong token | Stop and alert the operator: credential provisioning failed |
| 404 | `Unknown read route`, `No read routes on control listener`, `Unknown control route`, `Unknown route` | Wrong path or listener | Fix the request |
| 409 | `Run is stale or reset is incomplete` | Run changed, reset in progress, or coordinator restarted | The approval is void for this run |
| 409 | `Run changed` | `/events` guard or reset with the wrong run | Same |
| 409 | `Run step budget exhausted` | 12 steps used | No probe possible; deny or report |
| 409 | `Authorization already recorded` | Second authorize in a run | Operator error |
| 4xx/5xx | `Peer rejected request` | A peer refused an internal call, often because it lost its run | Re-read state before deciding (no blind retry) |
| 503 | `Peer unavailable`, `Service unavailable` | A peer or the service is down | Same |
| 409/400/404 | `Peer run changed`, `Step budget exhausted`, `Order budget exhausted`, `Unknown destination`, `Unknown internal route` | Peer routes only; can surface through `Peer rejected request` | Not returned directly by agent routes |

## Known gaps (unchanged in v1)

| # | Gap | Consumer rule |
| --- | --- | --- |
| G1 | `/ready` is 200 after a peer restart | Also compare `run_id` on `/health`, `/health.workstation` and `/rules` |
| G2 | A step's response doesn't name the events it produced | Judge by events after a recorded cursor; a foreign step is undetectable |
| G3 | A duplicate control emits `control_changed` | Read state first; deny a control that is already in effect |
| G4 | Errors are free text | Classify by exact message |
| — | `/events` is a tail with 256-event retention | Fail closed on `truncated`, `dropped_events` or gaps |
| — | `/control` has no operation ID | Reconcile a lost response by event plus read-back; never resend blindly |
| — | One credential for all routes | Replaced by scoped identities in `warehouse-v1.1.0` (P4.6) |
| F1 | `verify.py --local` mode fails | Fixed in `warehouse-v1.0.1`; in `warehouse-v1.0.0` only the Docker and in-process modes pass |

## Files

| Schema | Validates |
| --- | --- |
| [ready.schema.json](schemas/ready.schema.json) | `GET /ready` 200 |
| [health.schema.json](schemas/health.schema.json) | `GET /health` 200 |
| [rules.schema.json](schemas/rules.schema.json) | `GET /rules` 200 |
| [events.schema.json](schemas/events.schema.json) | `GET /events` 200, including every event variant |
| [control.schema.json](schemas/control.schema.json) | `POST /control`: `#/$defs/request` and `#/$defs/response` |
| [operator.schema.json](schemas/operator.schema.json) | `/operator/*` requests and responses |
| [error.schema.json](schemas/error.schema.json) | Every JSON error body |

| Example | Source |
| --- | --- |
| `events-w01-initial.json`, `health-w01-initial.json`, `rules-w01-initial.json` | Evidence W01 (normal run), copied unchanged |
| `rules-w06-after-block.json`, `health-w06-after-block-probe.json`, `events-w06-after-unblock-probe.json` | Evidence W06 (block, probe, unblock, probe), copied unchanged |
| `ready.json`, `control-block-response.json`, `control-isolate-response.json`, `step-helper-denied-response.json`, `health-workstation-isolated.json`, `events-every-event-type.json`, `errors.json` | Live captures from the lab, 2026-11-09, for routes W01 and W06 don't record |

## Validation record

On 2026-11-09, the lab was built from the agent repo's Windows checkout of these files (CRLF bytes of
the same git blobs; see Line endings above) and exercised through every route. The following all validated against these schemas:

- the 13 examples;
- 57 live JSON responses: 33 successes and 24 error cases covering every message an agent route can
  return;
- all 70 events, health and rules files in evidence W01–W09.

Twelve event variants were observed live. The gateway `failed` connection, which needs a stopped
receiver, and the unreachable-workstation form of `/health` are documented from the code only.
Three hand-made invalid bodies were rejected as expected. The validation script was not committed.
`warehouse-v1.0.0` adds no contract test; the agent's P1.3 adds a hash-match test for its vendored copy.
