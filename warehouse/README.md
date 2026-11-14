# Warehouse lab

A small Docker lab that simulates a warehouse order workflow, in the
`warehouse/` folder of bounded-response-docker. It is the reference environment
for the Bounded Response Agent course project. The lab runs no agent and no
model; it produces evidence and accepts a few fixed controls. Python standard
library only.

## Quick start

You need Docker Desktop running Linux containers, with ports 8765 and 8766
free. The commands are for PowerShell; the `docker compose` lines work in any
shell.

```powershell
git clone https://github.com/andrewhe6/bounded-response-docker.git
Set-Location bounded-response-docker\warehouse
docker compose up -d --build --wait --wait-timeout 90
docker compose exec -T orders python verify.py
```

`verify.py` resets the lab, checks every behavior, prints one `PASS` line per
group, and exits nonzero on any failure. Then prepare a run and look at its
evidence:

```powershell
docker compose exec -T orders python demo.py scenario suspicious
docker compose exec -T orders python demo.py events --limit 100
```

Stop the lab and delete its state with `docker compose down --volumes`.

## Use it with the agent

Leave the lab running and follow the Quick start in the
[agent repository](https://github.com/andrewhe6/bounded-response-agent). The
agent reads the evidence API on port 8765 and applies an approved control
inside the `orders` container. Notes for agent developers are in the agent
repository's
[docs/warehouse-integration.md](https://github.com/andrewhe6/bounded-response-agent/blob/main/docs/warehouse-integration.md).

**Contract version.** This lab implements API version 2.2.0
(`warehouse-v2.2.0`): six response controls with their reversals, a
`restart_order_service` repair, a `GET /controls` read route, a `reconcile`
step and forward paging of `/events`, on top of version 2.0.0.
Run the agent against the lab tag its README pins.

## Operator commands

Run these from this folder as `docker compose exec -T orders python demo.py
<command>`:

| Command | What it does |
| --- | --- |
| `scenario normal`, `suspicious`, `benign_bulk`, `verification_failure` | Starts a new run and performs three steps of that kind |
| `step orders`, `step helper`, `step bulk` | Performs one more step |
| `attack exfil`, `burst`, `covered-burst`, `tamper` | Triggers one suspicious activity, for the agent's automatic watch to detect: an unapproved helper upload, three uploads in one step, a bulk upload under an approved change (a benign lookalike), or a block applied outside the agent. It starts a new run first when the lab has none (after a restart) or the current run lacks room for the agent's verification |
| `control block_one_destination`, `unblock_one_destination` | Blocks or unblocks the one external destination |
| `control isolate_workstation`, `reconnect_workstation` | Isolates or reconnects the workstation |
| `control restart_order_service` | Restarts a failed order service (contract 2.2.0); refused while it runs. The agent can propose the same repair for your approval |
| `fault clear` | Clears an injected order-service fault |
| `ready`, `health`, `rules`, `events --limit 100` | Reads the lab's state |
| `reset` | Starts a new, empty run |

A run allows at most 60 steps. After any container restart, run `reset` (an
`attack` does it for you). A failed command prints a JSON error with a `hint`
saying what to run, and exits with status 1.

## Checks without Docker

From this folder, with Python 3.14:

```powershell
py -3.14 -B verify.py --in-process
```

This runs the same assertions against the real HTTP handlers in memory, so it
doesn't test sockets, images or networks. `verify.py --local` starts the
services as local processes instead. It passes from `warehouse-v1.0.1` on; in
`warehouse-v1.0.0` it fails (contract gap F1). CI runs both the Docker
and the in-process checks on a self-hosted runner; see
[CI_SETUP.md](../CI_SETUP.md).

## How it works

Four containers share one image:

| Service | Role |
| --- | --- |
| `workstation` | Submits orders; optionally runs a modeled helper task that contacts `archive.example.test` |
| `orders` | Processes orders, collects events, reports mission health, and accepts controls |
| `gateway` | Forwards requests to the one fixed destination, and applies the allow/deny rule |
| `external` | A harmless receiver that records each receipt |

- Only `orders` publishes ports, both on loopback: **8765** for reads
  (`/ready`, `/events`, `/health`, `/rules`, no credential) and **8766** for
  authenticated controls and operator actions. The full API, version 2, is
  in [contract/](contract/README.md); `/ready` reports its `contract_version`.
- The control credential is generated at boot inside the lab's volume and
  rotates on restart. It never leaves the containers or appears in the read API.
- Every change is bound to a random run ID. A reset starts a new run, and a
  request naming an old run is rejected.
- Containers run unprivileged, with read-only filesystems, no Docker socket
  and no host mounts. Nothing on the host changes.

## Limitations

- Process telemetry is modeled application evidence, not kernel tracing.
- State is in memory; the event log keeps the newest 1,024 events.
- This is a single-operator teaching lab, not a firewall, an isolation
  mechanism or a production server.

## More documentation

- [docs/lab-guide.md](docs/lab-guide.md): detailed operating notes,
  walkthroughs and API summary.
- [contract/README.md](contract/README.md): the warehouse API v2 specification.
- [CI_SETUP.md](../CI_SETUP.md): setting up free, self-hosted CI.
- [CHANGELOG.md](CHANGELOG.md): this app's releases, tagged `warehouse-v*`.
