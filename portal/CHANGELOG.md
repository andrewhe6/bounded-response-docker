# Document portal changelog

Releases are tagged `portal-vMAJOR.MINOR.PATCH`. A change to an action, a target, a probe or an event
field an agent's reviewed manifest relies on bumps MAJOR ([contract/](contract/README.md)).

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
