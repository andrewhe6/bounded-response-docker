# Orders platform

A small order platform for the Bounded Response Agent course project: a
database, an order API and, later, workers, a gateway and a synthetic partner.
It is the project's second application and is **stretch** work; the course
deliverable uses only the [warehouse lab](../warehouse/README.md).

**Status: skeleton (P1.4).** The stack runs PostgreSQL and a stub API whose only
route is a health check. Orders, workers, the partner and the management API
arrive in P3, and the first release is `orders-v1.0.0`. Like the warehouse lab,
it holds no agent and no model, and it runs only on your own machine with
synthetic data.

## Quick start

With Docker Desktop running, in Windows PowerShell, from this folder:

```powershell
# 1. Choose a secrets folder outside every repository, and create the secrets.
$env:ORDERS_SECRETS_DIR = "$HOME\.bounded-response-conf\secrets\orders"
.\scripts\new-secrets.ps1

# 2. Build, start, and wait until both services report healthy.
docker compose up -d --build --wait --wait-timeout 120

# 3. Ask the API for its health. Expect {"status":"ok","database":"ok"}.
docker compose exec -T api python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=5).read().decode())"

# 4. Stop. Add --volumes to delete the database as well.
docker compose down
```

Every `docker compose` command in this folder needs `ORDERS_SECRETS_DIR`; without
it, Compose stops with a message saying so. To stop the stack from a shell that
doesn't have it, run `docker compose -p orders-platform down` from any folder
that has no `compose.yaml`.

If PowerShell refuses to run the script because of its execution policy, run it
as `powershell -ExecutionPolicy Bypass -File .\scripts\new-secrets.ps1`.

## What runs

One image ([Dockerfile](Dockerfile)) serves every service; the `ROLE` variable
picks which one. [compose.yaml](compose.yaml) is Compose project
`orders-platform`.

| Service | Image | Role | Notes |
| --- | --- | --- | --- |
| `db` | Official `postgres`, 18.6 on Alpine 3.24, pinned by digest | Database `orders`, user `orders` | Data in volume `db-data`; no host port |
| `api` | This folder's image, Python 3.14 | `ROLE=api` | `GET /healthz` on container port 8000: `200` when `SELECT 1` succeeds, otherwise `503`; no host port |

`/healthz` exists for Docker's health check. It isn't part of the management
API in [contract/](contract/README.md), and P3.3 adds that API on a listener of
its own. Both services share the `application` network, which is internal: no
container can reach the internet or your LAN. The `api` container runs as an
unprivileged user on a read-only file system, with every Linux capability
dropped. P3.5 hardens the rest, PostgreSQL included.

**Host ports.** None yet. When P3.3a publishes the management listener, it binds
to `127.0.0.1` only, on a port P3.5 picks. It never uses 8000 (the agent's
dashboard), 8765 or 8766 (the warehouse lab), and CI enforces that.

## Secrets

[scripts/new-secrets.ps1](scripts/new-secrets.ps1) writes four files into
`$env:ORDERS_SECRETS_DIR` (or `-SecretsDir`). Each is 32 random bytes,
base64url-encoded. The project keeps each app's secrets in its own folder under
`~/.bounded-response-conf/secrets/`.

| File | Used by |
| --- | --- |
| `orders_db_password` | `db` and `api`, as a Compose secret, from P1.4 |
| `orders_mgmt_read_token`, `orders_mgmt_control_token`, `orders_operator_token` | The management identities in the contract, from P3.5b |

- The script never prints a secret, refuses a folder inside any git work tree,
  and keeps any file that already exists.
- PostgreSQL reads its password only when it first creates the `db-data` volume.
  To rotate the password, run `docker compose down --volumes`, delete the
  files, and run the script again.
- Docker Desktop shows the mounted secret file to the containers as readable by
  every user inside them. Only `db` and `api` mount it.

## Tests and lint

Lint ([ruff](https://docs.astral.sh/ruff/)) and the unit tests run in the image's
`test` stage, never in the runtime image. Run them the way CI does, with
networking off:

```powershell
docker build --target test -t orders-test .
docker run --rm --network none orders-test
```

## Dependencies

- **Base images** are pinned by version and digest: `python` in the
  [Dockerfile](Dockerfile), `postgres` in [compose.yaml](compose.yaml). Each
  digest is a multi-platform index, so the same line works on x64 and Arm. To
  update one, pick the new tag and pin the digest that
  `docker buildx imagetools inspect <image>:<tag>` prints.
- **Python packages** are pinned by version and hash. Edit
  [requirements.in](requirements.in) or
  [requirements-dev.in](requirements-dev.in), then regenerate the lock files
  with [uv](https://docs.astral.sh/uv/):

  ```powershell
  uv pip compile requirements.in --python-version 3.14 --python-platform x86_64-manylinux_2_28 --generate-hashes -o requirements.txt
  uv pip compile requirements-dev.in --python-version 3.14 --python-platform x86_64-manylinux_2_28 --generate-hashes -o requirements-dev.txt
  ```

  The lock files list the hash of every published file of each pinned version,
  so they install on Arm Linux too. Starlette and uvicorn use the same versions
  as the agent repository.

## Contract

[contract/README.md](contract/README.md) is the management API this app will
offer: the P0.5 draft, at contract version `0.1.0` until `orders-v1.0.0`
publishes `1.0.0`.

## CI

[`orders.yml`](../.github/workflows/orders.yml) runs when this folder changes,
on the repository's self-hosted runner only. The `checks` job builds the test
stage and runs ruff and the unit tests with networking off. The `stack` job
creates throwaway secrets, then runs `compose config`, checks the published
ports, and runs `build`, `up --wait` and a health check. It ends with
`down --volumes`. It uses its own Compose project, `orders-ci`, so it never
touches a stack you started by hand. See [CI_SETUP.md](../CI_SETUP.md).

## Layout

| Path | Contents |
| --- | --- |
| `orders_app/` | The Python package; `python -m orders_app` runs the service `ROLE` names |
| `tests/` | Unit tests (standard library `unittest`) |
| `contract/` | The management API contract |
| `scripts/new-secrets.ps1` | Creates the secrets outside the repository |
| `Dockerfile`, `compose.yaml` | The image (stages `base`, `test`, `runtime`) and the stack |
| `requirements*.in`, `requirements*.txt` | Direct dependencies, and their locked, hashed versions |
| `ruff.toml` | Lint and format settings |
| `CHANGELOG.md` | Changes, by release |
