# Changelog

## signin-v1.3.1 (2026-12-06)

A PATCH release: `purge_sessions`'s description no longer names a password ("it must sign in again in full"), since
the agent's system check fails any answer that names a secret. `verify.py` now checks `/capabilities` for the same
words in all three modes. Nothing else changes.

## signin-v1.3.0 (2026-12-06)

A MINOR release for the agent's task OPT-7 (its decision D74): agent contract 1.5.0 through the vendored
`contract_kit`, and one change with no undo. Every earlier action, target, event and field is unchanged.

- **Added** refresh tokens: a sign-in that works answers a `refresh` token beside its session, and `POST /refresh`
  turns it into a new session, recorded as a standard `login` event with method `refresh`.
- **Added** `purge_sessions` (kind `purge`, on one account, once `end_sessions` holds it): every refresh token of the
  account is forgotten for good, so it signs in again with its password. No reversal; `admin` is never its target.
- `verify.py` checks it in all three modes.

## signin-v1.2.0 (2026-12-02)

A MINOR release for the agent's task SPEED-2 (its decision D72): agent contract 1.4.0 through the vendored
`contract_kit`. Every earlier action, target, probe, event and field is unchanged: an agent's earlier manifest
reads it as before.

- **Changed** the vendored `contract_kit` to the agent's 1.4.0 (agent commit in `contract_kit/SOURCE.json`, with
  the kit's types): `/ready` answers `1.4.0`, and a read of `/events` may wait (`wait`, at most five seconds) for
  an event newer than `after`, answered as soon as one is recorded. The agent sends it only between its own
  scans, so it reads new events within a second.
- `verify.py` checks a waiting read in all three modes.

## signin-v1.1.0 (2026-11-25)

A MINOR release for the agent's section T (decision D52): agent contract 1.3.0 through the vendored
`contract_kit`, and three more controls. Every 1.0.0 route, control, event and status is unchanged.

- **Added** sessions: a sign-in that works answers a `session`; `POST /session` says whether it still lets
  its account in. `POST /password` sets a new password with the current one, as a `credential_change` event.
- **Added** `block_client` (refuse every request from one client, for up to an hour, lifted by the app),
  `end_sessions` (end one account's sessions and hold its sign-ins for up to 15 minutes) and
  `reset_credential` (the account must set a new password before it signs in again; the app ends the control
  itself, with the reason `credentials_changed`, once it does). Each has a reversal (`unblock_client`,
  `lift_session_hold`, `cancel_reset`), and each refuses the health checker or `admin` and declares it.
- **Added** to the operator CLI: `attack --succeed` (the right password after the failures) and `spread`
  (one failed sign-in for one account from each of several test clients).
- **Changed** `/ready` to agent contract 1.3.0; `verify.py` checks the new controls in all three modes.

## signin-v1.0.0 (2026-11-25)

- The demo sign-in app: synthetic accounts, a web app on 8782, ambient sign-ins and an operator CLI.
- Agent contract 1.2.0 natively through the vendored `contract_kit`: standard `login` events;
  `rate_limit_logins` (a temporary control the app lifts itself) and `disable_account`, with targets the
  request names, the health checker and the `admin` account refused and declared as each action's
  `protected_targets`, so the agent's draft protects them.
- `verify.py` in three modes: `--in-process`, `--local` and in Docker.
- The Compose label `bounded-response.attach: "contract:8780"`: `bounded-agent attach` with no
  argument finds the app by it and attaches it watching only.
