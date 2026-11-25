# The sign-in app's contract

The app serves the bounded response agent's contract 1.1.0 (`docs/contracts/agent-contract-v1/` in
the agent repository) through its vendored `contract_kit` (see `../contract_kit/SOURCE.json`), on
one listener at `127.0.0.1:8780`: reads under the read identity when one is provisioned, controls
under the control identity.

- System `signin`, event prefix `sgn`, business unit `sign_ins`, one business function `sign-in`.
- Events: `login` (the contract's standard event: `user`, `address`, `method`, and a `reason` when
  refused: `bad_credentials`, `disabled` or `limited`) and `control_changed`.
- Counters: `logins` by `outcome`.
- Controls, each with a target the request names:
  - `rate_limit_logins` (kind `rate_limit`): target type `client`, format `ip_address`; parameter
    `per_minute` 1-30; temporary, `duration_seconds` 1-3600, lifted by the app with a
    `control_changed` event whose reason is `expired`. Reversal `lift_login_limit`. Refuses
    `127.0.0.1` and `::1` (its health checker).
  - `disable_account` (kind `disable_account`): target type `account`, format `identifier`; a demo
    account only, never `admin`. Reversal `enable_account`.
- No probes: a control is verified by `/controls`, which lists each target an action holds.
