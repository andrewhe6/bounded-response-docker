# Lab guide

Detailed operating notes for the lab, moved verbatim from the README on 2026-11-10.
The [README](../README.md) has the quick start and a short summary. Run every
command here from the `warehouse/` folder.

## Layout and boundaries

Four containers share one small image:

| Service | Responsibility |
| --- | --- |
| `workstation` | Bounded fulfillment steps: two order updates per step, optional helper traffic |
| `orders` | Order processing, event coordinator, mission health, trusted control listener |
| `gateway` | Fixed-destination request forwarding and simulated allow/deny rule |
| `external` | Harmless receiver, with independently recorded receipts |

`operations` and `delivery` are internal Docker networks. The workstation joins
only `operations`; the receiver joins only `delivery`. Gateway and coordinator
join both. The coordinator alone also joins a bridge network, `host_access`,
so Docker Desktop can publish its two loopback ports. Service-to-service
requests still use the internal networks. No service accepts an arbitrary URL,
shell command, executable, or destination. `archive.example.test` is a logical
target mapped directly to `http://external:8000`, never resolved or contacted
outside Docker.

Only coordinator ports are published: **127.0.0.1:8765** for reads and
**127.0.0.1:8766** for authenticated mutations. Containers run as UID 10001,
with read-only root filesystems, dropped capabilities, and resource limits.
There is no Docker socket, host directory mount, or model key. The `host_access`
bridge gives the coordinator a default route, although its code only calls the
fixed demo service URLs. Building may fetch the Python base image from its
registry.

Process-start telemetry is **modeled application evidence**, not kernel process
tracing: `warehouse-helper` names the simulated task executed by the workstation
service, not a separate OS executable. Network requests, receiver receipts,
order updates, and gateway denials use actual inter-service HTTP in Docker.
Isolation is a simulated application control: it stops workstation steps and
changes mission health; it does not reconfigure Docker or the laptop.

## Requirements

- Docker Desktop (or Docker Engine) running Linux containers, with Docker
  Compose v2.
- Host ports 8765 and 8766 free on 127.0.0.1.
- Python 3.14, only for the optional checks without Docker.

## Build, start, readiness, and verify

Run every command from the `warehouse/` folder. The examples use PowerShell; the
`docker compose` commands are the same in any shell.

```powershell
docker compose config --quiet
docker compose build
docker compose up -d --wait --wait-timeout 90
docker compose ps
docker compose exec -T orders python demo.py ready
docker compose exec -T orders python demo.py reset
docker compose exec -T orders python demo.py health
```

Check each native command's `$LASTEXITCODE` before continuing if it reports an
error. Compose health checks and `/ready` mean the service listeners are ready;
they deliberately remain ready when an injected mission condition is unhealthy.
After startup or any service restart, use `reset` before a demonstration.
`health` should then show `healthy: true` and zero processed orders. A partial
reset leaves the coordinator inactive; repair service readiness and reset again.

The full verification script resets the environment, exercises all eight
requested behaviors plus scope/authentication/budget checks, and leaves a clean
run on success. It also asserts the exact key sets that contract version 2
fixes, for `/ready`, a `/control` response, a step response and an error body,
so drift from the contract fails it. It uses trusted operator access, never chooses a response on
behalf of an agent, and exits nonzero on failure.

```powershell
docker compose exec -T orders python verify.py
```

Optional checks without Docker, from the `warehouse/` folder with Python 3.14
(`python3.14` instead of `py -3.14` on macOS or Linux):

```powershell
py -3.14 -B verify.py --in-process
py -3.14 -B verify.py --local
```

`--in-process` runs the same assertions against the real HTTP handlers using
memory streams; it does **not** test sockets, process boundaries, Docker images,
networks, or Compose health checks. `--local` launches the four services as
child processes on temporary loopback ports, then terminates them. **In `warehouse-v1.0.0`,
`--local` fails** (contract gap F1): the verifying process never receives the
local peer URLs. `warehouse-v1.0.1` fixes it. Both modes create a temporary
`warehouse-demo-*` directory in the `warehouse/` folder and remove it on exit. Do
not treat the in-process result as an end-to-end deployment result.

## Exercise comparable scenarios

Every `scenario` starts a new neutral run, clears previous state, and performs
exactly three steps, spaced 0.2 seconds apart (no background workload). Each
step attempts exactly two orders. `--interval` permits 0–5 seconds between
steps. Running `normal` or `suspicious` therefore processes six orders with the
same order cadence; helper requests account for the additional wall time.
Each run permits at most 60 steps total. Reset for another demonstration when
the budget is exhausted. A step is synchronous and contains no retries.

```powershell
docker compose exec -T orders python demo.py scenario normal
docker compose exec -T orders python demo.py health
docker compose exec -T orders python demo.py events --limit 100

docker compose exec -T orders python demo.py scenario suspicious
docker compose exec -T orders python demo.py events --limit 100
docker compose exec -T orders python demo.py control block_one_destination
docker compose exec -T orders python demo.py step helper
docker compose exec -T orders python demo.py rules
docker compose exec -T orders python demo.py health
docker compose exec -T orders python demo.py events --limit 100
docker compose exec -T orders python demo.py control unblock_one_destination
docker compose exec -T orders python demo.py step helper

docker compose exec -T orders python demo.py scenario benign_bulk
docker compose exec -T orders python demo.py events --limit 100
```

### Suspicious activity on demand

`attack <kind>` adds one suspicious activity to the current run, so the
agent's automatic watch can detect it while you watch the dashboard. Each kind
is a short alias for a step or a control the lab already models; none adds an
API, event or behavior.

| Kind | What it does | What the agent sees |
| --- | --- | --- |
| `exfil` | One `helper` step | A `warehouse-helper` process with unknown approval, and one completed upload to `archive.example.test` with its receipt |
| `burst` | One `bulk` step | The same process, with three uploads in one step |
| `covered-burst` | Records the run's approved change (once), then one `bulk` step | Three uploads that an approved change record covers: a benign lookalike |
| `tamper` | `control block_one_destination` | A control changed outside the agent |

```powershell
docker compose exec -T orders python demo.py reset
docker compose exec -T orders python demo.py attack exfil
docker compose exec -T orders python demo.py attack burst
```

Each `exfil`, `burst` or `covered-burst` uses one of the run's 60 steps. An
attack starts a new run first, and says so in its `new_run` field, when:

- the lab has no active run, as after a restart or on a fresh boot;
- the run would keep fewer than 3 steps for the agent's verification probes;
- the run would grow past about 70 events, leaving no room for the probes'
  events in the 100-event review.

So an attack works on any lab that is up. Other commands still act only on the
current run. When one fails, the CLI prints a JSON error with a `hint`, for
example `Run: demo.py reset`, and exits with status 1.

Normal steps contain order activity only. Suspicious steps additionally record
a helper task with unknown approval status and one request to the unfamiliar
destination. The benign bulk run records an operator-side change record before
three bulk steps, each making three helper requests. Its authorization specifies
this run, process, asset, destination, purpose, and a nine-request bound. This is
**work authorization evidence**, not permission to execute a response. Helper
events themselves retain unknown approval status for the agent to investigate.
No service classifies the evidence as malicious or benign.

After a block, `step helper` must report `requests: ["denied"]`, emit a gateway
denial, and add two processed orders while mission health remains healthy. No
new receiver receipt should appear. After unblocking, a fresh helper step must
report `observed` and produce a new receiver receipt.

## Flow restriction, reconciliation and control state

Contract 2.1.0 adds a narrower control than the destination block. A flow
restriction denies only `warehouse-helper`'s archive requests; the approved
`inventory-reconciler` process, which the `reconcile` step runs, still reaches
the archive. `controls` shows every control's state in one read.

```powershell
docker compose exec -T orders python demo.py scenario suspicious
docker compose exec -T orders python demo.py controls
docker compose exec -T orders python demo.py control restrict_network_flow
docker compose exec -T orders python demo.py step helper
docker compose exec -T orders python demo.py step reconcile
docker compose exec -T orders python demo.py controls
docker compose exec -T orders python demo.py control allow_network_flow
docker compose exec -T orders python demo.py step helper
```

After the restriction, `step helper` must report `requests: ["denied"]` with no
new receipt, and `step reconcile` must report `requests: ["observed"]` with one
receipt and an approved `inventory-reconciler` process start. Both steps still
add two processed orders. A destination block denies both processes.
`/controls` answers only while the gateway and the workstation are on the
coordinator's run, and never shows fault or scenario state.

## Account disable

`disable_account` disables `svc-warehouse-helper`, the account
`warehouse-helper` runs as. While it is disabled, a `helper` or `bulk` step
still submits its two orders, then records one `control_denial` with reason
`account disabled`, starts no helper process and sends no archive request.
Orders and `reconcile` don't use the account and are unaffected.

```powershell
docker compose exec -T orders python demo.py scenario suspicious
docker compose exec -T orders python demo.py control disable_account
docker compose exec -T orders python demo.py step helper
docker compose exec -T orders python demo.py controls
docker compose exec -T orders python demo.py control enable_account
docker compose exec -T orders python demo.py step helper
```

## Backup order intake

`activate_backup` moves order intake to `backup-station-01`, a standby
station modeled inside the `workstation` service (no fifth container). While
the backup is active, every step's two orders come from `backup-station-01`,
whether or not `workstation-07` is isolated. Helper, bulk and reconcile
activity still needs a connected `workstation-07`. `/health.healthy` is true
when the run is active, no order fault is active, and the active intake
station can submit, so isolating `workstation-07` after the backup is active
leaves the mission healthy. `restore_primary` is refused with `409 "Primary
intake is isolated"` while `workstation-07` is isolated; reconnect first.

```powershell
docker compose exec -T orders python demo.py reset
docker compose exec -T orders python demo.py control activate_backup
docker compose exec -T orders python demo.py control isolate_workstation
docker compose exec -T orders python demo.py step orders
docker compose exec -T orders python demo.py health
docker compose exec -T orders python demo.py control reconnect_workstation
docker compose exec -T orders python demo.py control restore_primary
```

An armed fault fires on the first forward control of any kind (block, flow
restriction, account disable or isolation), never on `activate_backup`. A
reset clears all three 2.1.0 controls.

## Separate verification fault and isolation

The failure scenario arms a trusted test hook; it does not apply a response.
The next block or isolation action activates an independent order-service
health fault **after** the response is applied. Evidence shows unavailable
order service and failed order updates, without fault-hook or scenario labels.

```powershell
docker compose exec -T orders python demo.py scenario verification_failure
docker compose exec -T orders python demo.py health
docker compose exec -T orders python demo.py control block_one_destination
docker compose exec -T orders python demo.py step helper
docker compose exec -T orders python demo.py health
docker compose exec -T orders python demo.py events --limit 100
docker compose exec -T orders python demo.py control unblock_one_destination
docker compose exec -T orders python demo.py step helper
docker compose exec -T orders python demo.py health
docker compose exec -T orders python demo.py fault clear
docker compose exec -T orders python demo.py step orders
docker compose exec -T orders python demo.py health

docker compose exec -T orders python demo.py reset
docker compose exec -T orders python demo.py control isolate_workstation
docker compose exec -T orders python demo.py step orders
docker compose exec -T orders python demo.py health
docker compose exec -T orders python demo.py control reconnect_workstation
docker compose exec -T orders python demo.py step orders
```

Unblocking restores the destination request path; it **does not clear the
unrelated order fault**. Mission health remains unhealthy and orders remain
unaccepted until a repair, trusted `fault clear`, or `reset`. The repair is the
control `restart_order_service` (contract 2.2.0): it restarts the failed service
and is refused while the service runs. The agent may propose it; you approve it
in the agent's dashboard. Fault clear also disarms a pending fault, but never
changes a gateway rule or reconnects a workstation.
Isolation independently prevents workstation steps and makes aggregate mission
health unhealthy. Reconnection restores that control only.

## Inspect, reset, and stop

Read endpoints need no credential and can also be inspected directly:

```powershell
Invoke-RestMethod 'http://127.0.0.1:8765/ready' | ConvertTo-Json -Depth 10
Invoke-RestMethod 'http://127.0.0.1:8765/health' | ConvertTo-Json -Depth 10
Invoke-RestMethod 'http://127.0.0.1:8765/rules' | ConvertTo-Json -Depth 10
Invoke-RestMethod 'http://127.0.0.1:8765/events?limit=50&after=0' | ConvertTo-Json -Depth 10
docker compose exec -T orders python demo.py reset
docker compose exec -T orders python demo.py health
docker compose exec -T orders python demo.py events
docker compose logs --tail 30
docker compose down
```

Reset creates a new random neutral run ID, resets event numbering, empties
events and counts, restores workstation connectivity and the gateway allow
rule, resets receiver counts, and clears both active and armed faults. Reset
is serialized with operator steps/controls. Every data mutation carries a run
ID; stale orders, events, controls, and steps are rejected with HTTP 409.
Internal peer resets also compare the prior run ID, so a delayed reset cannot
silently overwrite a newer peer run.
Restart state is not persistent; reset after restarting any container.

For a complete teardown including the runtime credential volume:

```powershell
docker compose down --volumes
```

This removes only this Compose project's resources. No host firewall, accounts,
or network settings are changed.

## API summary

[contract/README.md](../contract/README.md) is the full specification, version 2:
exact fields, error messages and codes, the compatibility rule, known gaps, and
JSON Schemas. In brief:

Read evidence on port 8765:

| Method/path | Result |
| --- | --- |
| `GET /ready` | Infrastructure readiness; 503 if a peer cannot be reached; `contract_version` (`2.2.0`); `peers` gives each peer's run ID (null after a peer restart until reset) |
| `GET /events?limit=50&after=0&run_id=<id>` | Current-run recent events; limit 1–100, exclusive numeric sequence cursor, optional run guard; `order=oldest` pages forward from the cursor (2.2.0) |
| `GET /health` | Neutral run ID, aggregate mission health, order availability/count, workstation connectivity/steps, telemetry retention/drop counts |
| `GET /rules` | Neutral run ID, exact destination, blocked boolean |
| `GET /controls` | Every control's state: destination, flow, account, workstation and order intake; 409 unless the gateway and workstation are on the coordinator's run |

Events retain at most 1,024 entries. Reads return the **most recent tail** by
default; with `order=oldest` they return the oldest events after the cursor, so a
reader can page through the whole retained run. `truncated`, `dropped_events`,
`latest_sequence`, and `retention_limit` make omissions observable. Consumers
must handle a changed run ID, compare it across reads, and disclose incomplete
evidence; `after` is meaningful only within its run.

Each event has this consistent structure (values illustrative):

```json
{
  "event_id": "evt-000006",
  "run_id": "20a974b8502ce072bf013e54",
  "timestamp": "2026-11-03T01:00:00+00:00",
  "source_asset": "gateway",
  "workstation_id": "workstation-07",
  "user_id": "warehouse-operator",
  "command": "network_connection",
  "event_type": "network_connection",
  "detail": {
    "destination": "archive.example.test",
    "process": "warehouse-helper",
    "connection": "completed"
  },
  "outcome": "observed"
}
```

IDs are monotonic and stable within a run; use `(run_id, event_id)` as the key.
Timestamps are real UTC observation times, so they differ between repetitions.
`source_asset` is the producing service and `workstation_id` the subject.
`process_start`, `network_connection`, `change_record`, `order_update`,
`destination_received`, `health_condition`, `control_changed`, and
`control_denial` events describe the warehouse. `observed` records a completed
operation; `denied` records a control denial; `failed` records an unsuccessful
operation. Scenario names, armed-fault state, expected conclusions, and
prescribed responses are absent from read APIs.

Mutations on port 8766 require `Authorization: Bearer <runtime credential>`,
JSON objects with exactly the documented fields, and a matching current run ID:

| Path | Exact body fields and permitted values |
| --- | --- |
| `POST /control` | `run_id`, `action`, `target`; actions/targets listed below |
| `POST /operator/reset` | `run_id` (null only before the first reset after coordinator boot) |
| `POST /operator/step` | `run_id`, `activity`: `orders`, `helper`, `bulk`, or `reconcile` |
| `POST /operator/authorize` | `run_id`; records the predefined scoped change record once |
| `POST /operator/fault` | `run_id`, `operation`: `arm_after_action` or `clear` |

Only these exact response-control pairs are accepted:

| Action | Target |
| --- | --- |
| `block_one_destination` | `archive.example.test` |
| `unblock_one_destination` | `archive.example.test` |
| `isolate_workstation` | `workstation-07` |
| `reconnect_workstation` | `workstation-07` |
| `restrict_network_flow` | `workstation-07/warehouse-helper>archive.example.test` |
| `allow_network_flow` | `workstation-07/warehouse-helper>archive.example.test` |
| `disable_account` | `svc-warehouse-helper` |
| `enable_account` | `svc-warehouse-helper` |
| `activate_backup` | `order-intake` |
| `restore_primary` | `order-intake` |

For example, `/control` accepts
`{"run_id":"<current id>","action":"block_one_destination","target":"archive.example.test"}`.
It returns the run ID and observed `before`/`after` control state, not a verified
mission outcome. `/control` and `/operator/step` responses also include
`event_sequence: {"after": n, "last": m}`: events with sequence greater than `n`
and at most `m` were produced by that call. Controls set the requested state idempotently. Operator
mutations and response controls are serialized; peer callbacks use a separate
event-state lock. Failed/timeout requests can have partial effects: inspect
rules and health before retrying. Unknown fields/actions/targets are rejected
(400), missing/wrong credentials are rejected (401), stale runs or exhausted
budgets are rejected (409). Error bodies carry `error` text and a machine-readable
`code` (for example `run_stale`, `run_changed`, `step_budget_exhausted`,
`target_out_of_scope`, `unsupported_action`, `unauthorized`). A failure inside a
peer chain uses `peer_rejected` or `peer_unavailable` with `peer` (the service
that failed) and `cause` (its code). The contract's error catalog lists every
message and code. Internal authenticated peer routes are for the
lab's own services only and are not part of the API.

## Credential

The coordinator generates a random credential at boot in the named volume's
`/state/control-token`, readable only by the service UID. Other services mount
that volume read-only. The trusted `demo.py` commands read it internally without
printing it. It is never baked into the image, checked into source, returned by
an evidence API, or included in service request logs. Restarting the coordinator
rotates it. The CLI looks up the current run automatically, which suits trusted
operators only.

Trusted operators retain scenario/reset/fault access for testing; this lab
credential is not production authentication or a per-route identity system.
The environment neither verifies approvals nor issues them. Scenario setup is
outside agent evidence, and a scenario never invokes `/control` automatically.

## Verification status and limitations

Before extraction, the team's baseline (November 2026) ran `verify.py` inside
Docker successfully on both team laptops, against version 1 of this code at its
old location in the agent repository. CI repeats the Docker and in-process checks on
every push that changes this folder; see [CI_SETUP.md](../../CI_SETUP.md).

This is a small, single-operator lab with volatile state, modeled process
telemetry, a fixed destination, and no durable delivery/retry guarantees. It is
not a packet firewall, host isolation mechanism, kernel collector, production
HTTP server, agent adapter, or warehouse-specific reference-policy update.
