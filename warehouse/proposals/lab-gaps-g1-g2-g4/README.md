# Proposal: close lab gaps G1, G2 and G4

**Status: adopted as contract version 2 in `warehouse-v2.0.0` (2026-11-11).**
Lab pull request #4 merged this proposal's code into `main`. The agent
repository's plan then adopted it (decision D7), and its task C1 gave it a
contract: [contract/README.md](../../contract/README.md), version 2. Version 2
also adds `contract_version` to `/ready`. This folder stays as the record of
the proposal and its validation.

It came from the agent repository's
`tests/warehouse_evaluation/lab_patch/proposed_lab_changes.patch`, written
against the same lab code (agent commit `cb27139`, lab commit `6ac60db`). On
this branch the patch is applied at root paths, its README hunks are folded into
the API summary in `docs/lab-guide.md`, and its validator is adapted to this
repository.

## What it changes

| Gap | Contract v1 | With this proposal (contract v2) |
| --- | --- | --- |
| G1 | `/ready` is 200 after a peer restart, so it can't show that a peer lost its run | `/ready` adds `peers`: each peer's run ID, `null` for a restarted peer until reset |
| G2 | A step or control response doesn't name the events it produced | `/control` and `/operator/step` responses add `event_sequence: {"after": n, "last": m}` |
| G4 | Errors are free text; a failure deep in a peer chain is anonymous | Error bodies add a machine-readable `code`, plus `peer` and `cause` for a peer-chain failure |

Files changed: `service.py`, `verify.py` (new assertions), and the API summary
in `docs/lab-guide.md`.

## Contract impact: breaking for v1 consumers

Every change adds a key to a response whose v1 JSON Schema sets
`additionalProperties: false`: `ready.schema.json`, `error.schema.json`,
`control.schema.json#/$defs/response` and
`operator.schema.json#/$defs/step_response`. The agent's current transport also
checks exact key sets on `/control` and `/operator/step` responses, so it would
treat every control and probe response as unavailable.

Adopting it therefore needed a new contract version, the matching schema
updates in `contract/`, and an agent change released in step. Contract version 2
and `warehouse-v2.0.0` are the first two; the agent's plan task C2 is the third.
Until it lands, the agent works only with `warehouse-v1.0.1`.

## Validate it

From the `warehouse/` folder, with Python 3.14:

```powershell
py -3.14 -B proposals\lab-gaps-g1-g2-g4\validate.py
```

The script copies this branch's lab files to a temporary directory, adds the
`verify.py --local` fix there if the branch lacks it (this branch already has
it; it shipped in `warehouse-v1.0.1`), and runs `verify.py --in-process` and
`--local`. It then
starts the services as loopback child processes and checks each gap's new
observation. It uses no Docker and changes no host network setting. The
throwaway credential stays in the temporary directory and is never printed. The
result is written to [validation_output.txt](validation_output.txt), which
records the run from before adoption (lab #4). Contract version 2 has its own
validation record in [contract/README.md](../../contract/README.md#validation-record).
