# Changelog

## range-v1.2.1 (2026-12-06)

A PATCH release: the descriptions of `rotate_key` and `purge_sessions` no longer name a secret or a password ("a new
value", "the old key value", "it must sign in again in full"), since the agent's system check fails any answer that
names one. `verify.py` now checks `/capabilities` for the same words in all three modes. Nothing else changes.

## range-v1.2.0 (2026-12-06)

A MINOR release for the agent's task OPT-7 (its decision D74): agent contract 1.5.0 through the vendored
`contract_kit`, and three changes with no undo. Every earlier action, target, event and field is unchanged.

- **Added** `purge_quarantined_file` (kind `purge`, once `quarantine_file` holds), `rotate_key` (kind
  `rotate_credential`, once `revoke_key` holds) and `purge_sessions` (kind `purge`, once `end_sessions` holds): no
  reversal, each with its `permanent_reason` and the targets it never takes. A purged file is refused for good
  (`purged`); a rotated key works only for its owning app from its own address (`rotated`); a purged account's
  remembered sign-ins are refused (`purged`), and it signs in with its password.
- **Added** the label `bounded-response.container: control` on the `range` service: the agent's container-level
  controls (its decision D80, task OPT-3) may restart it after a person approves it. Its manifest offers no pause or
  disconnect, which would cut off the range's own contract.
- `verify.py` checks them in all three modes.

## range-v1.1.0 (2026-12-02)

A MINOR release for the agent's task SPEED-2 (its decision D72): agent contract 1.4.0 through the vendored
`contract_kit`. Every earlier action, target, probe, event and field is unchanged: an agent's earlier manifest
reads it as before.

- **Changed** the vendored `contract_kit` to the agent's 1.4.0 (agent commit in `contract_kit/SOURCE.json`, with
  the kit's types): `/ready` answers `1.4.0`, and a read of `/events` may wait (`wait`, at most five seconds) for
  an event newer than `after`, answered as soon as one is recorded. The agent sends it only between its own
  scans, so it reads new events within a second.
- `verify.py` checks a waiting read in all three modes.

## range-v1.0.0 (2026-11-25)

The first release, for the agent's plan section L (decisions D54 and D55).

- A synthetic company in one container: twelve hosts, five staff and their workstations, an admin, eight service
  accounts, five folders on a file server, four API keys, three approved destinations and a database, with ordinary
  work that runs by itself.
- Agent contract 1.3.0 natively through the vendored `contract_kit`: twelve event types (the standard `login` among
  them), six counters, and nine targeted, reversible actions (`rate_limit_logins`, `block_client`, `end_sessions`,
  `reset_credential`, `disable_account`, `revoke_key`, `block_destination`, `quarantine_file`, `isolate_host`), each
  declaring the targets it always refuses. Every activity honors the controls in effect.
- The catalogue: 58 techniques (the agent's vetted subset of ATT&CK 20.1 and ten outside it), five lookalikes and
  four entries aimed at a protected target; each runs a burst and keeps going for up to two minutes, from a seed.
- Four faults: a control that doesn't take, one that harms the mission, a lost answer, events never recorded.
- The console on 8787 (Host, Origin, a per-boot token, a nonce CSP, nothing external) and the CLI inside the
  container: launch, several at once or staggered, Random and Random ×N, stop, faults, traffic, a new run, and the
  ground truth of each launch.
- `verify.py` in three modes. The Compose label `bounded-response.attach: "contract:8785"`.
