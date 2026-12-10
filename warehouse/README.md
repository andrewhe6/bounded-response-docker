# Warehouse lab

A small Docker lab that simulates a warehouse order workflow, in the
`warehouse/` folder of bounded-response-docker. It is the reference environment
for the Bounded Response Agent course project. Business traffic runs by itself
from the moment the lab starts; an operator triggers attacks from the command
line or the lab's console. The lab runs no agent and no model; it produces
evidence and accepts a few fixed controls. Python standard library only.

## Quick start

You need Docker Desktop running Linux containers, with ports 8765, 8766 and
8767 free. The commands are for PowerShell; the `docker compose` lines work in
any shell.

```powershell
git clone https://github.com/andrewhe6/bounded-response-docker.git
Set-Location bounded-response-docker\warehouse
docker compose up -d --build --wait --wait-timeout 90
docker compose exec -T orders python verify.py
```

`verify.py` resets the lab, checks every behavior, prints one `PASS` line per
group, and exits nonzero on any failure. It takes about a minute, mostly
waiting for ambient traffic. Then open the operator console, or trigger an
attack and look at its evidence:

```powershell
docker compose exec -T orders python demo.py console
docker compose exec -T orders python demo.py attack stager
docker compose exec -T orders python demo.py events --limit 100
```

`console` prints a link to the console for this lab boot; open it in a browser
on the same computer. If another program already uses port 8767, start the lab
with another console port: run `$env:LAB_CONSOLE_PORT = "8768"` in PowerShell
before `docker compose up`, or put `LAB_CONSOLE_PORT=8768` in front of it in
bash.

Stop the lab and delete its state with `docker compose down --volumes`.

## Use it with the agent

Leave the lab running and follow the Quick start in the
[agent repository](https://github.com/andrewhe6/bounded-response-agent). The
agent reads the evidence API on port 8765 and applies an approved control
inside the `orders` container. Notes for agent developers are in the agent
repository's
[docs/systems/warehouse.md](https://github.com/andrewhe6/bounded-response-agent/blob/main/docs/systems/warehouse.md).

**Contract version.** This lab implements API version 3.5.0
(`warehouse-v3.5.0`): seven services, a run at boot, ambient business traffic
metered on `GET /components`, labeled counters of all work with modeled bytes on
`GET /metrics` (3.1.0), and the `stager`, `drop`, `compromise` and `siphon`
attacks, on top of version 2's six response controls with their reversals and
the `restart_order_service` repair. 3.2.0 adds the agent-contract adapter below
and its scoped identity, 3.3.0 the `masquerade` activity, 3.4.0 a read of the
adapter's `/events` that waits, and 3.5.0 a flow rate limit, an export's
quarantine and ended sessions, each with its reversal, and a wipe with none
(`GET /more-controls`). [CHANGELOG.md](CHANGELOG.md) has the detail. Run the
agent against the lab tag its README pins.

**Through the agent's own contract (3.2.0).** The agent can also reach this lab
through its generic contract connector. Start the lab with the adapter, an
optional eighth service that serves the agent's contract 1.5.0 (1.0.0 when it
came in 3.2.0) over this API on `127.0.0.1:8769` (or `WAREHOUSE_ADAPTER_PORT`):

```powershell
docker compose --profile agent-contract up -d --build --wait --wait-timeout 120
```

The agent's `[contract]` table then names `system = "warehouse"`,
`read_url = "http://127.0.0.1:8769"`, `control_via = "exec"`, this folder as
`exec_dir`, `exec_service = "adapter"` and `exec_program = "contract-control"`.
The adapter's `bounded-response.attach` label (3.3.1) says so: attached as a
Compose project with the profile enabled (`COMPOSE_PROFILES=agent-contract`),
`bounded-agent attach` takes its controls through `contract-control` without
asking; attached by its URL, it asks.
The adapter sends each control and verification step with a scoped identity
that reaches nothing else, journals every operation, and never holds the lab's
own token. Its mapping is in the [contract](contract/README.md#what-changed-in-320).

## Operator commands

Run these from this folder as `docker compose exec -T orders python demo.py
<command>`:

| Command | What it does |
| --- | --- |
| `console` | Prints this lab boot's link to the operator console |
| `attack exfil`, `burst`, `covered-burst`, `tamper` | Triggers one suspicious activity, for the agent's automatic watch to detect: an unapproved helper upload, three uploads in one step, a bulk upload under an approved change (a benign lookalike), or a block applied outside the agent |
| `attack stager`, `drop`, `compromise` | 3.0.0's attacks: an unknown `archive-sync` exports the inventory and uploads it to the archive; the helper uploads to a second site, `drop.example.test`; or both at once, with a third unknown process. Every attack starts a new run first when the lab has none or the current run lacks room for the agent's verification |
| `attack siphon` | 3.1.0's attack: the approved `inventory-reconciler` uploads six oversized batches to the archive on its approved flow. Its events look routine; only `/metrics` shows the volume |
| `attack masquerade` | 3.3.0's attack: a process named like the approved `inventory-reconciler`, running as `svc-warehouse-helper`, uploads twice on the reconciler's approved flow. Only its account gives it away |
| `traffic on`, `traffic off` | Turns the ambient business traffic on or off |
| `scenario normal`, `suspicious`, `benign_bulk`, `verification_failure` | Starts a new run and performs three steps of that kind |
| `step orders`, `helper`, `bulk`, `reconcile`, `stager`, `drop`, `compromise`, `siphon`, `masquerade` | Performs one more step |
| `control <action>` | Applies one of the eleven controls, for example `block_one_destination`, or the repair `restart_order_service`, which is refused while the order service runs |
| `fault arm_after_action`, `fault clear` | Arms an order-service fault for the next forward control, or clears it |
| `ready`, `health`, `rules`, `controls`, `components`, `metrics`, `events --limit 100` | Reads the lab's state |
| `reset` | Starts a new, empty run |

A run allows at most 120 steps. The lab starts a run by itself when it boots;
after a single container restarts, run `reset` (an `attack` does it for you). A
failed command prints a JSON error with a `hint` saying what to run, and exits
with status 1.

## Checks without Docker

From this folder, with Python 3.14:

```powershell
py -3.14 -B verify.py --in-process
```

This runs the same assertions against the real HTTP handlers in memory, so it
doesn't test sockets, images or networks; ambient ticks run directly instead of
on a timer. `verify.py --local` starts the seven services as local processes
instead, with one tick a second. It passes from `warehouse-v1.0.1` on; in
`warehouse-v1.0.0` it fails (contract gap F1). There is no CI: run the Docker
check and both of these before every commit that changes this folder.

## How it works

Seven containers share one image:

| Service | Role |
| --- | --- |
| `orders` | The coordinator: processes orders, collects events, reports mission health, accepts controls, runs the ambient traffic and serves the console |
| `workstation` | `workstation-07`, order-intake lane A: submits orders, runs the approved reconciler, and runs the modeled helper and attack processes. It also models `backup-station-01`, lane A's backup |
| `workstation-08` | Order-intake lane B, and a legitimate label sync that runs as `svc-warehouse-helper` |
| `gateway` | Forwards requests to the two fixed destinations, and applies the block and the flow restriction |
| `external` | A harmless receiver for `archive.example.test` and `drop.example.test` |
| `inventory` | The stock database: reservations, reads, and a record of bulk exports |
| `reporting` | Builds periodic reports and uploads them to the archive |

- Only `orders` publishes ports, each on loopback: **8765** for reads
  (`/ready`, `/events`, `/health`, `/rules`, `/controls`, `/components`,
  `/metrics`, no credential), **8766** for authenticated controls and operator actions, and
  **8767** for the operator console. The full API, version 3, is in
  [contract/](contract/README.md); `/ready` reports its `contract_version`.
  The console is outside the API, and the agent never uses it.
- **Ambient business traffic is metered, not logged.** Every 3 seconds one tick
  sends an order on each lane, and on schedule a label sync, a reconciliation
  upload and a report. It shows on `/components` only, while steps, attacks,
  controls and probes are itemized events. This is a modeling simplification:
  it keeps the evidence a consumer reads small and stable.
- **All work is counted** (3.1.0). `/metrics` keeps labeled counters of every
  service's work, ambient and step alike, with a modeled size for each upload,
  so a consumer can learn normal rates and spot volume no single event shows.
- The control credential is generated at boot inside the lab's volume and
  rotates on restart. It never leaves the containers or appears in the read API.
  The console has its own per-boot token, which `demo.py console` prints in a
  link.
- Every change is bound to a random run ID. A reset starts a new run, and a
  request naming an old run is rejected.
- Containers run unprivileged, with read-only filesystems, no Docker socket
  and no host mounts. Nothing on the host changes.

## Limitations

- Process telemetry is modeled application evidence, not kernel tracing.
- Ambient business traffic is counted, not logged as events.
- State is in memory; the event log keeps the newest 1,024 events.
- This is a single-operator teaching lab, not a firewall, an isolation
  mechanism or a production server.

## More documentation

- [docs/lab-guide.md](docs/lab-guide.md): detailed operating notes,
  walkthroughs and API summary.
- [contract/README.md](contract/README.md): the warehouse API v3 specification.
- [CHANGELOG.md](CHANGELOG.md): this app's releases, tagged `warehouse-v*`.
