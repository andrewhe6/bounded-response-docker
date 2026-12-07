# Attack range

A synthetic company in one container, built so that one Compose project exercises every part of the bounded
response agent's loop: attach, map, detect, investigate, respond, judge, act and follow up. Its console launches
simulated techniques from a catalogue of 67 entries: the 48 MITRE ATT&CK techniques of the agent's vetted subset,
ten outside it, five lookalikes and four aimed at a protected target. Launch one, several at once (together or
staggered), or a random pick, then watch the agent's dashboard.

Everything is synthetic: names, documentation addresses and `example.test` destinations. The range serves the
agent contract 1.5.0 natively through its vendored `contract_kit`, with nine actions whose target the request
names, each one reversible, and three with no undo (1.2.0: `purge_quarantined_file`, `rotate_key` and `purge_sessions`),
each only once its reversible step holds on the same target. The [contract](contract/README.md) lists the company, the events, the counters, the
actions, the faults and the console.

## Run it

With Docker Desktop running, from this folder:

```powershell
docker compose up -d --build --wait
docker compose exec -T range python range_app.py console    # prints the console's link for this boot
```

Open the link (it carries this boot's token in its fragment). Ordinary work starts by itself: sign-ins, the
public site's requests, file use, updates, reports, backups and the API's order updates.

| Port (loopback only) | What |
| --- | --- |
| `127.0.0.1:8785` | The agent contract: reads, and controls under the control identity |
| `127.0.0.1:8787` | The lab operator's console (`RANGE_CONSOLE_PORT` moves it) |

`RANGE_TRAFFIC=off` stops ordinary work at start, and `RANGE_TRAFFIC_INTERVAL` (1-60 seconds, default 4) sets its
pace.

## Attach the agent

From a clone of the agent or an installed `bounded-agent`:

```powershell
bounded-agent attach range-demo      # offers the reviewed manifest the agent ships for the range
bounded-agent attach                 # or: finds the range by its label and drafts a manifest for review
bounded-agent review range           # let it act: one confirmation
```

The agent writes the identities override, starts the project with it once you say yes, and maps the range's
flows. See the agent's `docs/guides/range.md` for a walk through every part of its loop on the range.

## The console

- **Catalogue:** filter by kind (techniques, lookalikes, protected targets), by tactic, or by a search; tick up to
  ten entries and launch them together or staggered (0-60 seconds apart). **Random** picks one technique (from the
  chosen tactic, or any) and **Random ×N** picks N different ones. **Stop everything** ends what runs.
- **What you launched:** each launch with its entry, its state, its events, how many of its steps a control
  refused, and its seed. This is the ground truth: the agent never sees it.
- **Range now:** the mission, the work done, the controls in effect, the faults.
- **Faults:** the next control doesn't take; the next control harms the mission; the next control's answer is
  lost; 25 events are never recorded. **Clear faults**, **Traffic on/off** and **New run**.
- **Events, newest first:** each labelled with the launch that made it.

Each entry runs a burst, then keeps going at a low rate for up to two minutes, honoring every control in effect,
so you see a control work in the events (`denied`, with its `reason`).

## Operator CLI

Inside the container, through the console's API:

```powershell
docker compose exec -T range python range_app.py list --tactic exfiltration
docker compose exec -T range python range_app.py launch T1110 T1567 --stagger 20
docker compose exec -T range python range_app.py random --count 3
docker compose exec -T range python range_app.py fault lose_answer
docker compose exec -T range python range_app.py status
docker compose exec -T range python range_app.py stop
docker compose exec -T range python range_app.py reset
```

## Checks

`verify.py` checks the range with no agent present, in three modes: in this process (`python verify.py
--in-process`, its clock moved by the checks), as listeners on this computer (`python verify.py --local`), and in
Docker (`docker compose exec -T range python verify.py`; the control checks run when the agent's identities are
provisioned). In process and with `--local`, every catalogue entry runs and no event names a technique or an
entry. See [CHANGELOG.md](CHANGELOG.md).
