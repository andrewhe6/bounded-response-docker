# Document portal contract 1.3.0

What the document portal serves, and how it behaves, as release `portal-v1.3.0`. The portal is a
small synthetic document portal that runs by itself in Docker on your own computer. It serves the
bounded response agent's **agent contract 1.5.0** (since 1.3.0) (`agent-contract-v1`, owned by the
[agent repository](https://github.com/andrewhe6/bounded-response-agent/tree/main/docs/contracts/agent-contract-v1))
through a vendored copy of the agent's `contract_kit`. This document says how the portal fills that
contract in: its listeners and identities, its actions with their exact targets and reversals, its
probes, events and counters, its ambient traffic, and the operator's attacks and console, which
stay outside the contract.

Everything is synthetic: the documents are counts, the API keys are names, the partner is a
container on an internal network, and the client addresses are from documentation ranges.

## Versions

This is portal 1.3.0, released as the tag `portal-v1.3.0`. `/ready` answers the agent contract's
own version (`agent-contract`, `1.5.0`), which the vendored kit fixes. 1.1.0 added the quarantine, two
attack variants and the `http_request` event; 1.2.0 the contract's waiting read of `/events`; 1.3.0 adds a rate
limit on the partner uploads, the suspension of one document's share link, their two probes, the `link-leak`
variant and the denial reasons `rate_limited` and `link_suspended`, and two changes with no undo (agent contract 1.5.0,
the agent's decision D74): `purge_quarantined_file` and `rotate_key`, with the denial reasons `purged` and
`key_rotated`. None changes what an earlier release had. A portal MINOR release adds
behavior an agent's reviewed manifest can ignore; a portal MAJOR release changes an action, a
target, a probe or an event field a manifest relies on.

## Services

One Compose project, `portal-demo`, from one image:

| Service | Role | Networks |
| --- | --- | --- |
| `portal-api` | The portal: documents in five folders, API keys, the agent contract's reads and controls, the ambient traffic, the operator CLI and console | `office` (internal), `host_access` (for its published ports) |
| `sync-worker` | Runs the partner sync, and enforces the portal's egress controls on every upload to the partner | `office`, `partner_net` (internal) |
| `partner` | `partner.example.test`: a synthetic external partner that receives uploads and counts them | `partner_net` only |

`portal-api` cannot reach the partner: every upload goes through the sync worker, which is where the
flow restriction and the destination block hold. Every container is read-only, runs as an
unprivileged user with no capability, and holds no Docker socket.

## Listeners and identities

| Host address | Container | What |
| --- | --- | --- |
| `127.0.0.1:8775` | `portal-api:8000` | The agent contract's reads |
| `127.0.0.1:8776` | `portal-api:8001` | The agent contract's controls, published only with provisioned identities (below) |
| `127.0.0.1:8777` | `portal-api:8002` | The operator console; `PORTAL_CONSOLE_PORT` names another host port |
| none | `127.0.0.1:8003` inside `portal-api` | The operator API, for `demo.py`, the console and `verify.py` only |

None of these ports is the warehouse lab's (8765–8767) or the agent's dashboard (8000). Each
contract listener answers only the `Host` names it expects: `127.0.0.1` and `localhost` at its
published port, and `portal-api` at its container port (an agent container on the project's
network).

**Default identities.** Reads are open on loopback (`"read_identity": "none"`). The control
identity is a token `portal-api` generates at boot in its own state volume (mode 600). It is never
returned to the host, the console, an answer or a log. The control listener binds `127.0.0.1`
inside `portal-api`, and controls reach it only through one fixed program, `contract-control`,
which the agent runs as

    docker compose exec -T portal-api contract-control controls <action>
    docker compose exec -T portal-api contract-control probes <probe>

with the JSON request on standard input. It forwards the request to the control listener with the
token and prints the one JSON answer. The agent's settings for this are `control_via = "exec"`,
`exec_dir` (this folder), `exec_service = "portal-api"` and `exec_program = "contract-control"`.

**Provisioned identities.** With the override `compose.identities.yaml` and `PORTAL_SECRETS_DIR`
naming a folder outside every repository that holds `read.token` and `control.token` (two different
random strings of at least 16 characters, the same files the agent's private folder names), the
portal requires the read token on every read (`"read_identity": "bearer"`), publishes its control
listener on `127.0.0.1:8776` for the control token, and `contract-control` uses that token too.
A read token is refused on a control route and a control token on a read route.

## Deployment and runs

- `deployment_id` is `portal-` and 8 lowercase hexadecimal digits, made at the first boot of a state
  volume. It survives restarts and resets; `docker compose down -v` makes a new one.
- A run starts at boot once the sync worker answers, or after 60 seconds without it. A reset
  (`demo.py reset`, the console's **New run**) lifts every control, seeds the documents afresh,
  zeroes every counter and starts a new run. A restart of `portal-api` starts a new run too: the
  portal keeps its documents, controls and operations in memory.
- Events are `prt-` and a six-digit sequence that restarts at 1 with each run. The portal retains
  the newest 1024 events of a run; a page holds at most 100.
- The operations ledger (`GET /operations/{id}`) holds the newest 1000 operations of this boot.

## Documents and keys

Each run seeds five folders: `shared` (12 documents), `reports` (20), `projects` (30), `hr` (15)
and `finance` (15). The partner sync uploads `shared`. Requests carry one of four API keys:

| Key | Account | Ordinary use |
| --- | --- | --- |
| `key-ana` | `ana` | Reads `projects`; uploads to `projects` and `shared` |
| `key-ben` | `ben` | Reads `projects` and `shared`; uploads to `projects` |
| `key-cyd` | `cyd` | Reads `hr`; uploads to `hr` |
| `key-reporting` | `svc-reporting` | The scheduled reports: reads `reports` |

The sync worker's processes run as `svc-sync`. Its approved process is `partner-sync`. Two more
exist only in the attacks below: `share-helper`, which the portal never approved, and `doc-export`.

## Capabilities

`GET /capabilities` lists exactly these.

### Actions

| Action | Kind | Exact target | Disruption | Reversal | Effect |
| --- | --- | --- | --- | --- | --- |
| `restrict_helper_flow` | `restrict_flow` | `sync-worker/share-helper>partner.example.test` | 1 | `allow_helper_flow` | The sync worker refuses `share-helper`'s uploads to the partner. Nothing else changes |
| `revoke_reporting_key` | `revoke_credential` | `key-reporting` | 2 | `restore_reporting_key` | Every request with `key-reporting` is refused: the scheduled reports stop |
| `block_partner_destination` | `block_destination` | `partner.example.test` | 3 | `unblock_partner_destination` | The sync worker refuses every upload to the partner: the partner sync stops too |
| `set_read_only` | `degrade` | `portal-api` | 4 | `set_read_write` | The portal refuses every upload, overwrite and delete; reads and the partner sync continue |
| `quarantine_document` (1.1.0) | `quarantine_file` | one uploaded document, named in the request (target type `document`, format `identifier`) | 2 | `release_document` | Every read, overwrite and delete of that document is refused (`reason` `quarantined`); a document never uploaded this run is refused as a target |
| `rate_limit_partner_sync` (1.3.0) | `rate_limit` | `sync-worker>partner.example.test` | 1 | `lift_partner_sync_limit` | Temporary (`max_duration_seconds` 300; the request names `duration_seconds`): from when it applies, the sync worker sends the partner at most 32768 bytes a minute from any process, and an upload past that is refused (`reason` `rate_limited`). The partner sync (about 20480 bytes a minute) goes on; an attack's 40960-byte upload doesn't. The portal lifts it when its time is up, with a `control_changed` event whose `reason` is `expired` |
| `suspend_share_link` (1.3.0) | `revoke_credential` | one uploaded document, named in the request (target type `document`, format `identifier`) | 1 | `restore_share_link` | Every read of that document through its share link (from a client that isn't a staff workstation, `ws-…`) is refused (`reason` `link_suspended`); staff still open it, and nothing else changes |
| `purge_quarantined_file` (1.3.0) | `purge` | one uploaded document, named in the request (target type `document`, format `identifier`) | 5 | none: permanent | Deletes the document's bytes for good: every read, overwrite and delete of it is refused (`reason` `purged`). Only while `quarantine_document` holds on the same document (`requires`); otherwise refused with `required_step_not_in_effect`. `permanent_reason`: no copy is kept |
| `rotate_key` (1.3.0) | `rotate_credential` | `key-reporting` | 5 | none: permanent | Issues `key-reporting` a new value, given to the report runner alone, and destroys the old one: a request with it from anywhere else is refused (`reason` `key_rotated`). Only while `revoke_reporting_key` holds (`requires`); restoring the key afterwards gives the runner its reads back, never the old secret |

A reversal has kind `reversal`, the same target, disruption 0, and names the action it `reverses`. A permanent
action (1.3.0) has none: it gives `permanent_reason` and the step it `requires`, and `GET /controls` shows it in effect
for good once applied.
An applied control or reversal records one `control_changed` event (detail `action`, `target`,
`operation_id`, `in_effect`), and `GET /controls` shows each forward action's state with that
event. Applying an action already in effect answers `already_in_effect` and records nothing. The
portal never refuses a control of its catalog for its own reasons: the only refusals are the
contract's (an unknown action, another target, another run, an operation ID reused for another
request).

### Probes

Each probe exercises one activity once, records its own events with `"probe": true`, changes no
control, and answers `allowed`, `denied` or `failed`:

| Probe | What it does | Denied while |
| --- | --- | --- |
| `helper_upload` | `share-helper` uploads one 64-byte probe file to the partner | `restrict_helper_flow` or `block_partner_destination` holds |
| `reporting_read` | `key-reporting` reads one document of `reports` | `revoke_reporting_key` holds |
| `partner_sync` | `partner-sync` uploads one 64-byte probe file to the partner | `block_partner_destination` holds |
| `staff_upload` | `key-ana` uploads one probe document to `projects` | `set_read_only` holds |
| `partner_burst` (1.3.0) | `partner-sync` uploads one 32769-byte probe file to the partner | `rate_limit_partner_sync` or `block_partner_destination` holds |
| `link_read` (1.3.0) | `partner-link` reads the newest uploaded document once through its share link, with `key-ana`'s grant; `failed` when nothing was uploaded this run | its document is quarantined or its link suspended |

An upload probe answers `failed` when the sync worker or the partner doesn't answer.

### Event types

`document_access`, `sync_upload`, `process_started`, `health_condition`, `http_request` (1.1.0) and the
contract's `control_changed`.

### Counters

| Series | Labels | Unit | Counts |
| --- | --- | --- | --- |
| `documents_read` | `key`, `outcome` | `documents` | Documents read, or refused, per key |
| `documents_written` | `key`, `operation`, `outcome` | `documents` | Documents uploaded, overwritten or deleted, or refused |
| `upload_bytes` | `host`, `process`, `destination`, `outcome` | `bytes` | Bytes the sync worker's processes sent to the partner (0 for a refused or failed upload, whose series still appears) |

`outcome` is `allowed`, `denied` or `failed`. Counters are cumulative for the run and count ambient
work, the operator's work and probes alike.

### Business functions

| ID | Label | Needs |
| --- | --- | --- |
| `document-reading` | Document reading | `portal-api` (the mission) |
| `staff-uploads` | Staff uploads | `portal-api` read-write |
| `partner-sync` | Partner sync | the sync worker, the partner, and uploads to `partner.example.test` allowed |
| `scheduled-reports` | Scheduled reports | `key-reporting` |

## Events

Every event's `detail` holds at most 16 flat fields. The portal records:

| Type | Source | When | Detail |
| --- | --- | --- | --- |
| `document_access` | `portal-api` | An operator step, an attack or a probe reads, uploads, overwrites or deletes documents | `key`, `account`, `operation` (`read`, `upload`, `overwrite`, `delete`), `folder`, `documents`, `client`, `reason`, `probe`; and, for a named document (1.1.0), `document` and `document_type` (its extension) |
| `http_request` (1.1.0) | `portal-api` | A client asks for a path the portal doesn't serve | `client`, `user` (null), `method`, `path`, `status` (404); outcome `failed` |
| `sync_upload` | `sync-worker` | An operator step, an attack or a probe uploads to the partner | `process`, `account`, `destination`, `folder`, `documents`, `bytes`, `reason`, `probe` |
| `process_started` | `sync-worker` | A process the operator's attacks start | `process`, `account` |
| `health_condition` | `portal-api` | The sync worker stops or starts answering, during a run | `service`, `available` |
| `control_changed` | `portal` | An applied control or reversal | `action`, `target`, `operation_id`, `in_effect` |

`outcome` is `allowed`, `denied` (with `reason` `key_revoked`, `read_only`, `quarantined`, `flow_restricted`,
`destination_blocked`, or since 1.3.0 `rate_limited` or `link_suspended`) or `failed` (with `reason` `worker_unavailable` or `partner_unreachable`)
for accesses and uploads; `observed` for a process start; `failed` or `allowed` for a health
condition (`available` false or true); `changed` for a control. `reason` is null when the request
went through. `bytes` is 0 for a refused or failed upload. `client` is the requester's address or
name (`portal-probe` for a probe).

**Ambient work is metered, never logged.** The ambient traffic below counts on `/metrics` and in
`/health`'s business count and records no event, so the agent's event evidence holds only what the
operator, an attack or a probe did, and a capture of the events and controls stays current while
the traffic runs. The operator's `routine` step logs one round of ordinary work, so a reviewer can
see how routine activity looks in the log.

## Health

- `mission.requirement`: "Staff can read documents through the portal." `healthy` and
  `mission.met` are true while `portal-api` serves reads; no action of the catalog stops them.
- `services`: `portal-api` and `sync-worker` (whether it answers `portal-api`).
- `business`: the documents read, written and synced with an `allowed` outcome this run, unit
  `documents`. It moves with the ambient traffic.
- `telemetry`: the retained and evicted event counts; `healthy` is always true (the portal's event
  log never drops an event it was asked to record).

## Ambient traffic

On by default at boot (`PORTAL_TRAFFIC=on`), one tick every `PORTAL_TRAFFIC_INTERVAL` seconds (1–60,
default 3). Tick `n` of the run does:

| Every | Work | Refused while |
| --- | --- | --- |
| tick | `key-ana` reads 2 documents of `projects`; `key-ben` reads 1 of `shared` | never |
| 2nd tick | `key-cyd` uploads 1 document to `hr` | `set_read_only` |
| 3rd tick | `key-ana` uploads 1 document to `shared` | `set_read_only` |
| 4th tick | `partner-sync` uploads 1 document of `shared` (4096 bytes) to the partner | `block_partner_destination` |
| 5th tick | `key-reporting` reads 3 documents of `reports` | `revoke_reporting_key` |

A tick never falls inside a control, a probe or an operator request; each tick first lets the portal lift a
rate limit whose time is up (1.3.0). `demo.py traffic off` stops
the ticks; a reset doesn't change whether they run.

## The operator's side

Operator actions stay in the portal's CLI and console, never in the agent contract and never in an
agent's dashboard. Each acts on the current run; an attack starts a new run first when the
current one holds more than 900 events. The CLI runs in `portal-api`:

    docker compose exec portal-api python demo.py status
    docker compose exec portal-api python demo.py reset
    docker compose exec portal-api python demo.py attack <variant>
    docker compose exec portal-api python demo.py routine
    docker compose exec portal-api python demo.py traffic on|off
    docker compose exec portal-api python demo.py console

### The attacks

| Variant | What happens | Events | Contained by |
| --- | --- | --- | --- |
| `rogue-upload` | `share-helper` starts on the sync worker and uploads `hr` documents to the partner three times | 1 `process_started`, 3 `sync_upload` (5 documents, 40960 bytes each) | `restrict_helper_flow`, least disruptive; `block_partner_destination` also stops it |
| `key-scrape` | `key-reporting`, from `203.0.113.77`, reads every folder it never reads | 4 `document_access` reads (`hr` 15, `finance` 15, `projects` 30, `shared` 12) | `revoke_reporting_key` only |
| `double-exfil` | `share-helper` and `doc-export` both start and upload `hr` and `finance` documents to the partner | 2 `process_started`, 4 `sync_upload` | `block_partner_destination`: the flow restriction leaves `doc-export` open |
| `mass-overwrite` | `key-ben`, from `198.51.100.23`, overwrites `projects` and `hr` and deletes `shared` | 3 `document_access` (`overwrite` 30, `overwrite` 15, `delete` 12) | `set_read_only` only |
| `tainted-upload` (1.1.0) | `key-cyd`, from `198.51.100.24`, uploads `q4-invoice.pdf.js` (a script named like a report) to `shared`, and `key-ben` opens it twice from `ws-ben` | 3 `document_access` (an `upload` and two `read`s, each naming the document; the reads are `key-ben`'s ordinary use) | `quarantine_document` on it; `set_read_only` refuses only a new upload |
| `path-probe` (1.1.0) | `203.0.113.50` asks for 24 document paths the portal doesn't serve, within a minute | 24 `http_request`, each `failed` with status 404 | nothing in the portal's catalog: it refuses no client |
| `link-leak` (1.3.0) | `key-ana` uploads `roadmap-2027.pdf` to `projects` from `ws-ana`, and `203.0.113.88` reads it four times through its share link | 5 `document_access` (an `upload`, then four `read`s from outside, each naming the document) | `suspend_share_link` on it, least disruptive; `quarantine_document` also stops it, and staff's reads too |

A control already in effect refuses the attack's requests (`denied`), and the events say so. The
variant names are chosen so that none of them ever appears in a contract answer.

`routine` logs one round of ordinary work: `key-ana` reads 2 documents of `projects` from
`ws-ana`, `key-cyd` uploads 1 to `hr` from `ws-cyd`, `key-reporting` reads 3 of `reports` from
`report-runner`, and `partner-sync` uploads 1 document of `shared`: 3 `document_access` and
1 `sync_upload`, each one the baseline's ordinary use.

### The console

`demo.py console` prints a link to `http://127.0.0.1:8777/#token=…`. The console is for the
operator: the agent never reads, links to or proxies it. It shows the run, the controls, the
counters and what the partner received, and offers the attacks, `routine`, a new run and the
traffic switch. Its defenses:

- its `Host` must be `127.0.0.1` or `localhost` at the published port;
- every API request carries this boot's console token, which `portal-api` writes to its state
  volume (mode 600) and which travels to the page only in the link's fragment;
- an action is a JSON `POST` from the console's own origin;
- the page loads nothing external, under a nonce CSP, and shows portal data as text, never markup;
- nothing is logged.

## Never in an answer

No token, attack or variant name, console link, expected answer or exception text appears in any
contract answer, header or error. The operator's attack names live only in the CLI and the console.

## Examples

[`examples/`](examples/) holds one answer per contract route, recaptured from a running portal by
`verify.py --in-process --capture`, and checked against the vendored kit's schemas by `verify.py`.
