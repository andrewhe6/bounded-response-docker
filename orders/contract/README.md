# Orders management API, version 1 (draft)

**Status: draft; `contract_version` is `0.1.0` until `orders-v1.0.0`.** The orders platform owns
this contract. This folder is its home from P1.4a on. The text is the P0.5 draft reviewed on
2026-11-09, copied unchanged from the agent repository's `docs/contracts/orders-v1/README.md` except
for this paragraph, the secrets-script link and the versioning note at the end. P3.3–P3.5 implement
it, and the app release `orders-v1.0.0` publishes it as `1.0.0` (P3.7e). The agent then vendors that
release under `integrations/orders/contract/` (P4.4b). JSON Schemas and examples are written with the
code in P3.3, with IDs `urn:bounded-response-docker:orders:v1:*`. This draft fixes the routes,
fields, cursor and retention rules, identities, limits, error codes and operation lookup that the
agent may rely on.

**Version label.** The P0.5 draft called itself `1.0.0-draft`. P1.4a settles on `0.1.0` instead.
A consumer checks only the major version (see [Versioning](#versioning)), so a `1.0.0-draft` app would
pass a v1 adapter's check before the contract is released. With MAJOR 0, a v1 adapter drops a
pre-release app to observe-only.

## Topology

The public order API (`POST /orders`, `GET /orders/{id}`) is on the internal `application` network
and isn't part of this contract. The **management listener** is a separate port on the API service,
attached to the fixed-name network `orders-mgmt`. For a host-run agent it is published on
`127.0.0.1` only; P3.5 picks the port. Every management call is authenticated, including reads;
network membership never authorizes anything.

## Identities

| Identity | Compose secret | May call |
| --- | --- | --- |
| `mgmt-read` | `orders_mgmt_read_token` | Every `GET` evidence route and `GET /v1/operations/{id}` |
| `mgmt-control` | `orders_mgmt_control_token` | `POST /v1/controls/*` and `GET /v1/operations/{id}` |
| `operator` | `orders_operator_token` | `/v1/operator/*` only |

- Each token is 32 random bytes, base64url-encoded, written by
  [`scripts/new-secrets.ps1`](../scripts/new-secrets.ps1) into
  `$ORDERS_SECRETS_DIR`, outside every repo. The app reads token files at startup and compares them in
  constant time.
- The app refuses to start if a file is missing or empty, or if two identities share a token.
- A missing or malformed `Authorization: Bearer` header gets `401 unauthenticated`. A valid token
  used on another identity's route gets `403 forbidden`.
- An observe-only agent install never mounts the control token, so it has no way to write.

## Conventions

- JSON in UTF-8 with `Content-Type: application/json`; anything else gets `415`.
- Every `2xx` body carries the current `deployment_id`.
- Times are RFC 3339 UTC with a `Z` suffix and millisecond precision.
- IDs:
  - `deployment_id`: 24 lowercase hex characters, new at every reset.
  - `order_id` (`ord-000001`) and `job_id` (`job-000001`): numbered per deployment.
  - `operation_id`: chosen by the client, `^op-[a-f0-9]{32}$`.
  - `idempotency_key`: assigned by the app at job creation and stable across attempts.
- Request bodies must be JSON objects of at most 4096 bytes (`413`) with exactly the documented
  fields. An unknown field gets `400 unknown_field`, and a missing or mistyped one `400
  invalid_request`. A `POST` with a query string gets `400`.
- An unknown query parameter gets `400 unknown_field`. Pages take `limit` 1–100 (default 100) and an
  exclusive `after` cursor.

### Errors

Every error body is `{"error": {"code": "<code>", "message": "<text>"}, "deployment_id": <id or
null>}`. Clients branch on `code`, never on `message`. A `state_conflict` adds `"reason"` inside
`error`.

| HTTP | `code` | When |
| --- | --- | --- |
| 400 | `invalid_request` | Malformed JSON, wrong type, missing field, bad query value |
| 400 | `unknown_field` | Body or query has a field the route doesn't define |
| 401 | `unauthenticated` | Missing or invalid bearer token |
| 403 | `forbidden` | Valid token, wrong identity for the route |
| 404 | `not_found` | Unknown route, job, integration or operation |
| 405 | `method_not_allowed` | Wrong method for a known route |
| 409 | `deployment_changed` | The request names a `deployment_id` that isn't current |
| 409 | `state_conflict` | The expected state doesn't hold; `reason` says which check failed |
| 409 | `operation_conflict` | `operation_id` reused with a different body |
| 409 | `maintenance` | Maintenance mode is on; controls are refused |
| 413 | `body_too_large` | Body over 4096 bytes |
| 415 | `unsupported_media_type` | Not `application/json` |
| 503 | `unavailable` | The database or another API dependency is down |

## Evidence routes (`mgmt-read`)

| Route | Returns |
| --- | --- |
| `GET /v1/ready` | `ready`, `contract_version`, `deployment_id`, and `components`: `database`, `worker`, `gateway`, each `ok` or `down`. A worker or gateway counts as `down` when its heartbeat is older than 15 s. `503 unavailable` if the database is down |
| `GET /v1/inventory` | Service names, image versions, worker count, last heartbeats, and configured integration IDs |
| `GET /v1/health` | Business health (below) |
| `GET /v1/events?after=&limit=&deployment_id=` | The event page (below) |
| `GET /v1/jobs?state=&after=&limit=` | Jobs ascending by number, optionally filtered by `state`, with `next_cursor` and `has_more` |
| `GET /v1/jobs/{job_id}` | One job (below) |
| `GET /v1/integrations` | Every configured integration (below) |
| `GET /v1/capabilities` | `contract_version`, `deployment_id`, the supported controls and their paths, `retryable_failure_categories`, and limits |

`/v1/capabilities` is information only. A control the app doesn't advertise is unavailable to the
agent. A control the agent's policy doesn't list stays forbidden, and the app's list can never raise
a tier. If the major version differs from the agent's vendored contract, the integration drops to
observe-only and shows why.

### `GET /v1/health`

| Field | Meaning |
| --- | --- |
| `observed_at` | When the API assembled this view |
| `healthy` | Database reachable, and worker and gateway heartbeats fresh. Maintenance is reported separately |
| `maintenance` | `true` while the operator has maintenance on |
| `backlog.queued`, `backlog.claimed` | Current counts |
| `backlog.oldest_queued_age_seconds` | Age of the oldest queued job, or `null` |
| `failures.open_by_category` | Count of `failed` jobs per failure category |
| `failures.failed_last_15m` | Jobs that entered `failed` in the last 15 minutes |
| `integrations` | `integration_id`, `state`, `reachable`, `last_success_at` for each |

### `GET /v1/events`

| Field | Meaning |
| --- | --- |
| `events` | Up to `limit` events with `seq > after`, **oldest first** |
| `next_cursor` | `seq` of the last returned event, or `after` if none |
| `has_more` | More events exist after `next_cursor` |
| `latest_seq` | Newest `seq` in this deployment (0 if none) |
| `oldest_retained_seq` | Oldest retained `seq`, or `null` if none |
| `gap` | `true` when `after + 1 < oldest_retained_seq`: events after the cursor were evicted |
| `retention_limit` | 10000 |

This is a forward page, unlike the warehouse's tail. A consumer reads from its cursor until
`has_more` is `false`. A `gap` means lost history, and every capture that contains one is incomplete.
`seq` restarts at 1 in every deployment, so a cursor is only meaningful with its `deployment_id`. If
the `deployment_id` parameter doesn't match, the route returns `409 deployment_changed`.

Each event has `seq`, `event_type`, `occurred_at`, `actor` (`api`, `worker`, `gateway`, `control` or
`operator`), `subject` (`{"kind", "id"}`) and a type-specific `detail`:

| `event_type` | `detail` |
| --- | --- |
| `deployment_started` | `deployment_id` |
| `order_created` | `order_id`, `job_id` |
| `job_claimed` | `job_id`, `worker_id`, `lease_expires_at` |
| `job_completed` | `job_id`, `attempt`, `receipt: confirmed` |
| `job_failed` | `job_id`, `attempt`, `failure_category`, `failure_episode` |
| `job_lease_expired` | `job_id`, `worker_id` |
| `job_requeued` | `job_id`, `cause` (`retry_control` or `operator`), `operation_id` or `null` |
| `job_reconciled` | `job_id`, `result` (`completed` or `not_delivered`) |
| `integration_state_changed` | `integration_id`, `from`, `to`, `cause` (`control` or `operator`), `operation_id` or `null` |
| `integration_reachability_changed` | `integration_id`, `reachable` |
| `maintenance_changed` | `maintenance` |
| `change_recorded` | `change_id`, `scope`, `integration_id`, `purpose`, `valid_until` |
| `control_applied`, `control_rejected` | `operation_id`, `control`, `target`; a rejection adds `code` and `reason` |

Fault injection never appears as an event; only its effects do, such as failures and reachability.
Scenario names and expected answers never appear in any management route.

### Jobs

| Field | Meaning |
| --- | --- |
| `job_id`, `order_id`, `integration_id` | Identity and the integration it sends through |
| `state` | `queued`, `claimed`, `completed` or `failed` |
| `idempotency_key` | Sent as `Idempotency-Key` on every attempt; the partner deduplicates on it |
| `attempts` | Total send attempts |
| `failure_category` | `null` unless `failed` (categories below) |
| `failure_episode` | 0 until the first failure; see episodes |
| `episode_attempts` | Retries requested by controls in the current episode |
| `failed_at`, `completed_at` | Times, or `null` |
| `claimed_by`, `lease_expires_at` | The worker's lease, or `null` |
| `receipt_status`, `receipt_checked_at` | Last receipt lookup: `confirmed`, `absent`, `unknown` or `not_checked` |
| `updated_at`, `version` | `version` increases on every change |

| `failure_category` | Meaning | Retryable by control |
| --- | --- | --- |
| `dependency_unavailable` | The gateway couldn't connect to the partner; the request was never sent | Yes |
| `dependency_rejected` | The partner answered 503 or 429 | Yes |
| `not_delivered` | Reconciliation confirmed the partner holds no receipt | Yes |
| `outcome_unknown` | The request was sent but no response arrived | **No.** The app reconciles it |
| `permanent_rejection` | The partner answered another 4xx | No |

**Episodes.** A job's first failure sets `failure_episode` to 1 and `episode_attempts` to 0.
`retry-failed-job` sets `episode_attempts` to 1. If the retried job fails again, it stays in the
**same** episode, so a second automatic retry is impossible. Only the operator's requeue route starts a
new episode.

**Reconciliation.** The worker reconciles `outcome_unknown` jobs every 15 s. The gateway asks the
partner for the job's receipt by idempotency key. A confirmed receipt completes the job
(`job_reconciled`, `completed`). A confirmed absence turns the category into `not_delivered`. An
unreachable partner leaves the job as it is. A lost response never leads to a blind resend.

### Integrations

| Field | Meaning |
| --- | --- |
| `integration_id` | `fulfillment-partner` or `reconciliation` |
| `destination` | Fixed configured destination name; never set by a request |
| `state` | `active` or `paused` |
| `reachable`, `last_success_at`, `last_failure_at` | From the gateway's probe every 5 s and from real sends. `last_success_at` is the latest successful probe or delivery |
| `sends_total`, `deliveries_total` | Monotonic counters for this deployment |
| `paused_at`, `paused_by_operation` | Set while paused |

## Controls (`mgmt-control`)

Every control body carries `operation_id` and `deployment_id`; a stale `deployment_id` gets `409
deployment_changed`. The plan's P3.4 sketch had no `deployment_id`; it is added so the app itself
refuses a control aimed at an earlier deployment. Each control runs as **one database transaction**: a conditional update, the
`operations` row and the event. Either all of it commits or none does. Rejections are recorded too,
so a lookup is always definitive.

- **Replay.** Repeating an `operation_id` with an identical body returns the stored status and body,
  with header `Idempotent-Replay: true`. A different body gets `409 operation_conflict`.
- **Deadline.** The server aborts any control transaction after 5 s. Clients use at least a 10 s
  timeout and look up an operation only after their timeout has passed. A `404` from lookup then means
  the control was never applied.
- **Maintenance.** While maintenance is on, every control gets `409 maintenance`.

### `POST /v1/controls/retry-failed-job`

Body: `{"operation_id", "deployment_id", "job_id", "failure_episode"}`. The app applies it only if all
of these hold at commit:

- the job exists in this deployment;
- `state` is `failed`;
- `failure_episode` matches the body;
- `episode_attempts` is 0;
- the category is retryable;
- the job's integration is `active` and `reachable`, with `last_success_at` later than `failed_at`.

Otherwise it returns `409 state_conflict` with the first failing `reason`: `not_failed`,
`episode_mismatch`, `already_retried`, `not_retryable`, `integration_paused`,
`dependency_not_recovered`. On success the job returns to `queued` and `episode_attempts` becomes 1.
The response is `200`:

```json
{"operation_id": "op-…", "deployment_id": "…", "status": "applied",
 "control": "retry_one_failed_job",
 "job": {"job_id": "job-000042", "state": "queued", "failure_episode": 1, "episode_attempts": 1, "version": 7}}
```

### `POST /v1/controls/pause-integration` and `/resume-integration`

Body: `{"operation_id", "deployment_id", "integration_id", "expected_state"}`, where `expected_state`
is `active` for a pause and `paused` for a resume. A mismatch gets `409 state_conflict` with reason
`state_mismatch`.

A pause stops new sends through that integration; an in-flight send finishes. Its jobs stay `queued`,
and the public API keeps accepting orders. A resume restarts sends. The response is `200` with the
operation fields and the integration's new `state`.

### `GET /v1/operations/{operation_id}` (`mgmt-read` or `mgmt-control`)

`200` returns the recorded outcome: `operation_id`, `deployment_id`, `control`, `request_sha256`,
`status` (`applied` or `rejected`), `http_status`, `response`, `recorded_at`. `404 not_found` means
no record exists. Records live as long as their deployment.

## Operator harness (`operator` identity, never the agent)

| Route | Effect |
| --- | --- |
| `POST /v1/operator/faults` | `{"fault", "duration_seconds"}`. Faults: `partner_down`, `partner_503`, `response_lost` |
| `POST /v1/operator/change-records` | Records an authorized change, emitting `change_recorded` |
| `POST /v1/operator/maintenance` | `{"maintenance": true or false}` |
| `POST /v1/operator/integrations/reconciliation/enable` | Activates the fixed lab `reconciliation` integration, which delivers to the local synthetic receiver |
| `POST /v1/operator/requeue-job` | `{"job_id"}`. Starts a new failure episode |
| `POST /v1/operator/reset` | New `deployment_id`. Clears orders, jobs, events and operations |

## Limits

| Item | Value |
| --- | --- |
| Request body | 4096 bytes |
| Page size | 1–100, default 100 |
| Event retention | Newest 10,000 per deployment |
| Operation records | For the deployment's lifetime |
| Control server deadline | 5 s; clients wait at least 10 s |
| Worker lease | 30 s |
| Partner reachability probe | Every 5 s |
| Unknown-outcome reconciliation | Every 15 s |

## Versioning

`contract_version` follows `MAJOR.MINOR.PATCH`. Added fields or routes bump MINOR, and anything a v1
consumer could misread bumps MAJOR. The agent's adapter checks the major version at startup and
drops to observe-only on a mismatch.

Until `orders-v1.0.0`, the app reports `0.1.0`; the release sets `1.0.0`.

## Left to P3

The listener port, database schema, worker count, the partner's fault mechanics, and the JSON
Schemas plus examples, which are written alongside the code.
