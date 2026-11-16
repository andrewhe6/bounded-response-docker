# Orders platform changelog

Releases are tagged `orders-vMAJOR.MINOR.PATCH`. A breaking change to the API in
[contract/](contract/README.md) bumps MAJOR. The first release, `orders-v1.0.0`,
publishes contract version `1.0.0`.

## Unreleased

The skeleton (P1.4). Nothing is released yet.

- **Added** the folder: this changelog, a README, and `contract/`, the P0.5
  management API draft. The draft's version label is settled as `0.1.0` until
  `orders-v1.0.0` (P1.4a).
- **Added** one app image for every service, chosen by `ROLE`: Python 3.14,
  Starlette, uvicorn and psycopg 3, pinned by version and hash. The base image
  is pinned by digest. Its `test` stage holds ruff and the unit tests (P1.4b).
- **Added** the Compose stack, project `orders-platform`: PostgreSQL 18.6 pinned
  by digest, and the stub API with a health endpoint, on an internal network,
  with no host ports (P1.4c).
- **Added** `scripts/new-secrets.ps1`. It creates the database password and the
  three management tokens in `$ORDERS_SECRETS_DIR`, outside the repository
  (P1.4d).
- **Added CI**: `orders.yml`, on the self-hosted runner only (P1.4e).
- **Removed CI** (2026-11-15): every Actions run failed on the account's
  billing. `orders.yml` and `CI_SETUP.md` are gone; the checks in the README
  run locally, and the repository's `tests/test_host_ports.py` keeps the port
  rule.
