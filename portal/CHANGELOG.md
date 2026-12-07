# Document portal changelog

Releases are tagged `portal-vMAJOR.MINOR.PATCH`. A change to an action, a target, a probe or an event
field an agent's reviewed manifest relies on bumps MAJOR ([contract/](contract/README.md)).

## portal-v1.3.0 (2026-12-06)

A MINOR release for the agent's area OPT (tasks OPT-2b and OPT-7, its decision D74): agent contract 1.5.0 through the
vendored `contract_kit`, two more controls with their reversals and two changes with no undo. Every earlier action,
target, probe, event and field is unchanged.

- **Added** `rate_limit_partner_sync` on `sync-worker>partner.example.test` (temporary, at most 300 seconds;
  reversal `lift_partner_sync_limit`): at most 32768 bytes a minute to the partner, past which an upload is refused
  (`rate_limited`); the portal lifts it itself.
- **Added** `suspend_share_link` on one uploaded document (reversal `restore_share_link`): reads through its share
  link are refused (`link_suspended`); staff on their workstations still open it.
- **Added** `purge_quarantined_file` (kind `purge`, once `quarantine_document` holds) and `rotate_key` (kind
  `rotate_credential` on `key-reporting`, once `revoke_reporting_key` holds): no reversal, each with its
  `permanent_reason`; the denial reasons `purged` and `key_rotated`.
- **Added** the probes `partner_burst` and `link_read`, the `link-leak` attack variant, and `verify.py`'s groups for
  them in all three modes.

## portal-v1.2.0 (2026-12-02)

A MINOR release for the agent's task SPEED-2 (its decision D72): agent contract 1.4.0 through the vendored
`contract_kit`. Every earlier action, target, probe, event and field is unchanged: an agent's earlier manifest
reads it as before.

- **Changed** the vendored `contract_kit` to the agent's 1.4.0 (agent commit in `contract_kit/SOURCE.json`, with
  the kit's types): `/ready` answers `1.4.0`, and a read of `/events` may wait (`wait`, at most five seconds) for
  an event newer than `after`, answered as soon as one is recorded. The agent sends it only between its own
  scans, so it reads new events within a second.
- `verify.py` checks a waiting read in all three modes.

## portal-v1.1.0 (2026-11-25)

A MINOR release for the agent's section T (decisions D50-D52). Every 1.0.0 action, target, probe and event
field is unchanged: an agent's 1.0.0 manifest can ignore all of it.

- **Changed** the vendored `contract_kit` to the agent's contract 1.3.0 (agent commit in
  `contract_kit/SOURCE.json`): `/ready` answers `1.3.0`.
- **Added** `quarantine_document` (kind `quarantine_file`, agent contract 1.3.0): one uploaded document, named
  in the request, refuses every read, overwrite and delete until `release_document`. A document named in an
  upload carries `document` and `document_type` in its `document_access` event.
- **Added** two attack variants: `tainted-upload` (`key-cyd`, from `198.51.100.24`, uploads
  `q4-invoice.pdf.js` to `shared`, and `key-ben` opens it twice) and `path-probe` (`203.0.113.50` asks for 24
  document paths the portal doesn't serve, each an `http_request` event: `client`, `user`, `method`, `path`,
  `status`). Neither name appears in a contract answer.
- **Added** `verify.py` groups for both variants and the quarantine, in all three modes; the examples are
  recaptured.

## portal-v1.0.0

The first release: a lean, living document portal that serves the bounded response agent's
contract 1.0.0 through a vendored `contract_kit` (agent commit in `contract_kit/SOURCE.json`).

- **Added** three services from one image: `portal-api` (documents in five folders, four API keys,
  the agent contract's reads on `127.0.0.1:8775`, the operator console on `127.0.0.1:8777`),
  `sync-worker` (the partner sync, and the egress filter every upload to the partner passes) and
  `partner` (`partner.example.test`, on an internal network with the worker only).
- **Added** four controls, each with an exact target and a reversal: `restrict_helper_flow`,
  `revoke_reporting_key`, `block_partner_destination` and `set_read_only`, and four probes that
  verify them. Each applied control records a `control_changed` event; the same operation ID never
  acts twice, and `/operations/{id}` says what an operation did.
- **Added** default identities (open reads on loopback, a control token made at boot inside
  portal-api and reached only through the fixed `contract-control` program) and provisioned ones
  (`compose.identities.yaml`: the operator's read and control tokens, controls on `127.0.0.1:8776`).
- **Added** ambient traffic from boot (`PORTAL_TRAFFIC`, `PORTAL_TRAFFIC_INTERVAL`), metered on
  `/metrics` and the business count and never logged.
- **Added** the operator CLI `demo.py` (`status`, `reset`, four attacks, `routine`, `traffic`,
  `console`) and the operator console, with a per-boot token, Host and Origin checks, a nonce CSP
  and nothing external.
- **Added** `verify.py` in Docker, `--local` (which also stops the worker and the partner) and
  `--in-process` (both identity modes), and the examples it recaptures.
