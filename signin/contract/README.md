# The sign-in app's contract

The app (1.3.0) serves the bounded response agent's contract 1.5.0 (`docs/contracts/agent-contract-v1/` in
the agent repository) through its vendored `contract_kit` (see `../contract_kit/SOURCE.json`), on
one listener at `127.0.0.1:8780`: reads under the read identity when one is provisioned, controls
under the control identity.

- System `signin`, event prefix `sgn`, business unit `sign_ins`, one business function `sign-in`.
- Events: `login` (the contract's standard event: `user`, `address`, `method`, and a `reason` when
  refused: `bad_credentials`, `disabled`, `limited`, and since 1.1.0 `blocked`, `held` or
  `reset_required`, and since 1.3.0 `unknown_token` for a refresh token the app doesn't hold; `method` is `password`,
  or since 1.3.0 `refresh` for `POST /refresh`), `credential_change` (1.1.0: `user`, `address`; allowed or denied) and `control_changed`.
- Counters: `logins` by `outcome`.
- Controls, each with a target the request names:
  - `rate_limit_logins` (kind `rate_limit`): target type `client`, format `ip_address`; parameter
    `per_minute` 1-30; temporary, `duration_seconds` 1-3600, lifted by the app with a
    `control_changed` event whose reason is `expired`. Reversal `lift_login_limit`. Refuses
    `127.0.0.1` and `::1` (its health checker).
  - `disable_account` (kind `disable_account`): target type `account`, format `identifier`; a demo
    account only, never `admin`. Reversal `enable_account`.
  - `block_client` (kind `block_client`, 1.1.0): target type `client`, format `ip_address`; temporary,
    1-3600 seconds, lifted by the app; every sign-in, session and password change from the client is
    refused while it holds. Reversal `unblock_client`. Refuses the health checker.
  - `end_sessions` (kind `end_sessions`, 1.1.0): target type `account`; ends the account's sessions and
    holds its sign-ins, temporary, 1-900 seconds, lifted by the app. Reversal `lift_session_hold`. Never
    `admin`.
  - `reset_credential` (kind `reset_credential`, 1.1.0): target type `account`; the account's current
    password is refused until a new one is set (`POST /password`), when the app ends the control itself
    with a `control_changed` event whose reason is `credentials_changed`. Reversal `cancel_reset`. Never
    `admin`.
  - `purge_sessions` (kind `purge`, 1.3.0, agent contract 1.5.0): target type `account`; forgets every refresh
    token of the account for good (a sign-in that works answers one beside its session; `POST /refresh` turns it
    into a new session), so it signs in again with its password. No reversal: its `permanent_reason` says why.
    It `requires` `end_sessions` in effect on the same account, and is refused (`required_step_not_in_effect`)
    until then. Never `admin`.
- No probes: a control is verified by `/controls`, which lists each target an action holds.
