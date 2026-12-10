# Document portal

A small synthetic document portal, in the `portal/` folder of bounded-response-docker: staff read
and upload documents with API keys, and a partner sync uploads the shared folder to one external
partner. Ambient traffic runs by itself from the moment the portal starts; an operator triggers
attacks from the command line or the portal's console. It runs no agent and no model.

It is the second system the bounded response agent connects to, and the first that serves the
agent's own contract (**agent contract 1.5.0**, since 1.3.0; 1.4.0 since 1.2.0; 1.3.0 since 1.1.0) natively, through a vendored copy of the agent's
`contract_kit`: the agent reaches it with its generic contract connector and a reviewed manifest,
with no code written for the portal. Python standard library only; synthetic data only.

## Quick start

You need Docker Desktop running Linux containers, with ports 8775 and 8777 free (8776 too, for
provisioned identities). The commands are for PowerShell; the `docker compose` lines work in any
shell.

```powershell
git clone https://github.com/andrewhe6/bounded-response-docker.git
Set-Location bounded-response-docker\portal
docker compose up -d --build --wait --wait-timeout 120
docker compose exec -T portal-api python verify.py
```

`verify.py` checks every behavior against [the contract](contract/README.md), prints one `PASS`
line per group and exits nonzero on any failure. It takes about a minute, mostly waiting for
ambient traffic, and leaves a fresh run behind: run it with no agent watching. Then open the
console, or trigger an attack and read its evidence:

```powershell
docker compose exec -T portal-api python demo.py console
docker compose exec -T portal-api python demo.py attack rogue-upload
docker compose exec -T portal-api python demo.py status
```

Stop it with `docker compose down`; `docker compose down -v` also forgets its deployment ID.

## Use it with the agent

In the agent's private configuration folder (`~/.bounded-response-conf/`, outside every
repository), `integrations.toml` names the contract connector and the portal's reviewed manifest:

```toml
[contract]
system = "portal"
read_url = "http://127.0.0.1:8775"
control_via = "exec"
exec_dir = "C:/path/to/bounded-response-docker/portal"
exec_service = "portal-api"
exec_program = "contract-control"
```

The agent reads the contract on `127.0.0.1:8775` and sends each control and probe through
`docker compose exec -T portal-api contract-control …`: the control token portal-api makes at boot
never leaves the container. Then `bra check` and `bra serve` in the agent's clone.

**Provisioned identities.** To use the agent's HTTP control transport instead, put two different
random tokens of 16 or more characters, `read.token` and `control.token`, in a folder outside every
repository (the agent's `~/.bounded-response-conf/secrets/portal/`, say), and start the portal with
the override that mounts them:

```powershell
$env:PORTAL_SECRETS_DIR = "$HOME\.bounded-response-conf\secrets\portal"
docker compose -f compose.yaml -f compose.identities.yaml up -d --build --wait --wait-timeout 120
```

Reads then need the read token, and the control listener is published on `127.0.0.1:8776`. The
agent's `[contract]` table names `control_url = "http://127.0.0.1:8776"`, `read_token_file` and
`control_token_file` instead of the `exec_` keys.

## Operator commands

Each runs in `portal-api` and acts on the current run. An attack or routine step starts a new run
first when the current one holds more than 900 events.

| Command | What it does |
| --- | --- |
| `demo.py status` | The run, the controls, the folders, the counters and what the partner received |
| `demo.py reset` | A new run: every control lifted, the documents seeded afresh, the counters zeroed |
| `demo.py attack rogue-upload` | `share-helper`, which the portal never approved, uploads `hr` documents to the partner |
| `demo.py attack key-scrape` | `key-reporting`, from an unfamiliar address, reads every folder it never reads |
| `demo.py attack double-exfil` | `share-helper` and `doc-export` both upload to the partner |
| `demo.py attack mass-overwrite` | `key-ben`, from an unfamiliar address, overwrites and deletes documents |
| `demo.py attack tainted-upload` | `key-cyd` uploads a script named like a report to `shared`, and `key-ben` opens it (1.1.0) |
| `demo.py attack path-probe` | One client asks for 24 paths the portal doesn't serve (1.1.0) |
| `demo.py routine` | One round of ordinary work, logged as events |
| `demo.py traffic on` / `off` | Start or stop the ambient traffic |
| `demo.py console` | Print this boot's console link (it carries the console's own token) |

Each attack is contained by a different control of the portal's catalog: restricting
`share-helper`'s flow, revoking `key-reporting`, blocking `partner.example.test`, or switching the
portal to read-only, from the least disruptive to the most. The [contract](contract/README.md) says
which control stops which attack, and what each costs.

## Checks without Docker

```powershell
py -3.14 -B verify.py --local        # the three services as local processes on loopback ports
py -3.14 -B verify.py --in-process   # every handler in one process: no sockets, both identity modes
```

`--local` also stops and restarts the sync worker and the partner, which a check inside a container
can't. `--in-process --capture` recaptures [contract/examples/](contract/examples/). From the
agent's clone, `bra verify-system --read-url http://127.0.0.1:8775` checks the running portal
against the agent contract from the outside, read-only.

## How it works

- **portal-api** holds the run's documents (five folders), API keys and controls in memory, serves
  the agent contract through `contract_kit` (reads on 8000, controls on 8001), runs the ambient
  traffic and the operator API (127.0.0.1:8003 inside the container), and serves the console.
- **sync-worker** is the only service on the partner's network. portal-api sends it one upload at a
  time with the controls in effect, and its egress filter refuses a restricted flow or a blocked
  destination before a byte leaves.
- **partner** is `partner.example.test`, on an internal network with the worker only. It counts
  what it receives per run, for the console.
- **Ambient work is metered, never logged**: it moves `/metrics` and the business count, and leaves
  the event log to what the operator, an attack or a probe did.

Every container is read-only, runs as an unprivileged user with no capability and no Docker socket,
and publishes only on `127.0.0.1`. The services carry the `bounded-response.agent: read` label,
the opt-in for the agent's read-only view of their Docker runtime.

## Limitations

- Everything is in memory: a restart of portal-api starts a new run, and the operations ledger
  answers only for this boot.
- Documents are counts, keys are names, and addresses are from documentation ranges: no real data,
  no real credential.
- Each control has one exact target, fixed by the catalog; the portal has no way to restrict another
  flow or revoke another key.

## More documentation

- [contract/README.md](contract/README.md): the portal's contract 1.3.0
- [CHANGELOG.md](CHANGELOG.md)
- The agent contract and `contract_kit`: the
  [agent repository](https://github.com/andrewhe6/bounded-response-agent)'s
  `docs/contracts/agent-contract-v1/`
