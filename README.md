# Docker warehouse demonstration

Independent reference environment for the Bounded Response Agent MVP. No agent,
model client, approval service, or automatic rollback runs here. Existing agent
and policy files are unchanged. Python standard library only; no pip install.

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
requests still use the internal networks. No service accepts an arbitrary URL, shell command, executable, or
destination. `archive.example.test` is a logical target mapped directly to
`http://external:8000`, never resolved or contacted outside Docker.

Only coordinator ports are published: **127.0.0.1:8765** for reads and
**127.0.0.1:8766** for authenticated mutations. Containers run as UID 10001,
with read-only root filesystems, dropped capabilities, and resource limits.
There is no Docker socket, host directory mount, or model key. The `host_access`
bridge gives the coordinator a default route, although its code only calls the
fixed demo service URLs. Building may fetch the Python base image from its registry.

Process-start telemetry is **modeled application evidence**, not kernel process
tracing: `warehouse-helper` names the simulated task executed by the workstation
service, not a separate OS executable. Network requests, receiver receipts,
order updates, and gateway denials use actual inter-service HTTP in Docker.
Isolation is a simulated application control: it stops workstation steps and
changes mission health; it does not reconfigure Docker or the laptop.

## Build, start, readiness, and verify (PowerShell)

Run these commands in PowerShell on the Windows laptop with Docker Desktop
running Linux containers. Ports 8765 and 8766 must be available.

```powershell
Set-Location 'C:\Users\raine\Projects\bounded-response-agent\environments\docker_demo'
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
run on success. It uses trusted operator access, never chooses a response on
behalf of an agent, and exits nonzero on failure.

```powershell
docker compose exec -T orders python verify.py
```

Optional checks without Docker, from the same directory with Python 3.14:

```powershell
py -B verify.py --local
py -B verify.py --in-process
```

`--local` launches the four services as child processes on temporary loopback
ports, then terminates them. `--in-process` runs the same assertions against the
real HTTP handlers using memory streams; it does **not** test sockets, process
boundaries, Docker images, networks, or Compose health checks. Both create a
temporary directory under this demo directory and remove it on exit. A socket
restriction can prevent `--local`; do not treat the in-process result as an
end-to-end deployment result.

## Exercise comparable scenarios

Every `scenario` starts a new neutral run, clears previous state, and performs
exactly three steps, spaced 0.2 seconds apart (no background workload). Each
step attempts exactly two orders. `--interval` permits 0–5 seconds between
steps. Running `normal` or `suspicious` therefore processes six orders with the
same order cadence; helper requests account for the additional wall time.
Each run permits at most 12 steps total. Reset for another demonstration when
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
unaccepted until trusted `fault clear` or `reset`. Fault clear also disarms a
pending fault, but never changes a gateway rule or reconnects a workstation.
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

## Adapter contract

Read evidence on port 8765:

| Method/path | Result |
| --- | --- |
| `GET /ready` | Infrastructure readiness; 503 if a peer cannot be reached |
| `GET /events?limit=50&after=0&run_id=<id>` | Current-run recent events; limit 1–100, exclusive numeric sequence cursor, optional run guard |
| `GET /health` | Neutral run ID, aggregate mission health, order availability/count, workstation connectivity/steps, telemetry retention/drop counts |
| `GET /rules` | Neutral run ID, exact destination, blocked boolean |

Events retain at most 256 entries. Reads return the **most recent tail**, not an
unbounded history or chronological paging API. `truncated`, `dropped_events`,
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
Fields already match the existing event envelope; the adapter preserves
`source_asset` as the producing service and `workstation_id` as the subject.
`process_start`, `network_connection`, and `change_record` use the existing
detail conventions. Additional `order_update`, `destination_received`,
`health_condition`, `control_changed`, and `control_denial` events describe the
warehouse. `observed` records a completed operation; `denied` records a control
denial; `failed` records an unsuccessful operation. Scenario names, armed-fault
state, expected conclusions, and prescribed responses are absent from read APIs.

Mutations on port 8766 require `Authorization: Bearer <runtime credential>`,
JSON objects with exactly the documented fields, and a matching current run ID:

| Path | Exact body fields and permitted values |
| --- | --- |
| `POST /control` | `run_id`, `action`, `target`; actions/targets listed below |
| `POST /operator/reset` | `run_id` (null only before the first reset after coordinator boot) |
| `POST /operator/step` | `run_id`, `activity`: `orders`, `helper`, or `bulk` |
| `POST /operator/authorize` | `run_id`; records the predefined scoped change record once |
| `POST /operator/fault` | `run_id`, `operation`: `arm_after_action` or `clear` |

Only these exact response-control pairs are accepted:

| Action | Target |
| --- | --- |
| `block_one_destination` | `archive.example.test` |
| `unblock_one_destination` | `archive.example.test` |
| `isolate_workstation` | `workstation-07` |
| `reconnect_workstation` | `workstation-07` |

For example, `/control` accepts
`{"run_id":"<current id>","action":"block_one_destination","target":"archive.example.test"}`.
It returns the run ID and observed `before`/`after` control state, not a verified
mission outcome. Controls set the requested state idempotently. Operator
mutations and response controls are serialized; peer callbacks use a separate
event-state lock. Failed/timeout requests can have partial effects: inspect
rules and health before retrying. Unknown fields/actions/targets are rejected
(400), missing/wrong credentials are rejected (401), stale runs or exhausted
budgets are rejected (409). Internal authenticated peer routes are not agent
tools and must not be exposed through the future MCP adapter.

The coordinator generates a random credential at boot in the named volume's
`/state/control-token`, readable only by the service UID. Other services mount
that volume read-only. The trusted `demo.py` commands read it internally without
printing it. It is never baked into the image, checked into source, returned by
an evidence API, or included in service request logs. Restarting the coordinator
rotates it. During future integration, provision the credential into the trusted
Executor adapter's memory through an operator-controlled channel; do not expose
it to Monitor/Decision tools, model prompts, or traces. Do not mount the Docker
socket into an agent container. The CLI's automatic current-run lookup is for
operators; an Executor must send the **approval-bound run ID**, not silently
substitute the latest one.

The future adapter will translate evidence into bounded MCP reads and let only
the existing approval-bound Executor call `/control` during integrated runs.
Trusted operators retain scenario/reset/fault access for testing; this lab
credential is not production authentication or a per-route identity system.
The environment neither verifies approvals nor issues them. Scenario setup is
outside agent evidence, and a scenario never invokes `/control` automatically.

Future Executor verification must check fresh observations, not just returned
rule state: compare run IDs; confirm a new target request is denied and logged;
confirm no new receiver receipt; confirm orders still advance and mission health
is healthy. The trusted harness must arrange a bounded probe step while agent
reads remain read-only. Reversal must verify the restored request path separately
from mission health. If an unrelated fault persists, report that condition and
leave it for trusted fault-clear/reset; do not claim rollback restored mission
health. Existing Executor behavior does not provide this integration yet.

## Verification status and limitations

At implementation time, Compose configuration validation and the complete
in-process handler suite passed. Docker engine access was denied, and the
execution sandbox also denied loopback client connections (WinError 10013).
Consequently image build, fresh Compose healthy startup, live local HTTP tests,
container networking, and full Docker end-to-end verification remain unverified.
Run the commands above on an authorized Docker Desktop session to complete them.

This is a small, single-operator lab with volatile state, modeled process
telemetry, a fixed destination, and no durable delivery/retry guarantees. It is
not a packet firewall, host isolation mechanism, kernel collector, production
HTTP server, agent adapter, or warehouse-specific reference-policy update.
