# Changelog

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
