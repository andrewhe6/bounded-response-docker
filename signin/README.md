# Demo sign-in app

A small web app with synthetic accounts, for the bounded response agent's plan revision 9 (its
demo of attaching "like USB-C"). People sign in with a name and a password and get a session; every
attempt is the agent contract's standard `login` event, and a new password a `credential_change` event. The
app serves the agent contract 1.5.0 natively through its vendored `contract_kit`, with five controls and one
change with no undo whose target the request names; each declares the targets it refuses (`protected_targets` in `/capabilities`,
contract 1.2.0), so the agent's draft protects them without anyone typing them:

| Control | What it does | Reversal | The app refuses |
| --- | --- | --- | --- |
| `rate_limit_logins` | Limits one client's sign-in attempts per minute (1-30) for a while (at most an hour). The app lifts it by itself when its time is up, with or without an agent | `lift_login_limit` | its own health checker, `127.0.0.1` and `::1` |
| `disable_account` | Disables one demo account until it is enabled again | `enable_account` | the `admin` account |
| `block_client` (1.1.0) | Refuses every request from one client for a while (at most an hour), lifted by the app | `unblock_client` | the health checker |
| `end_sessions` (1.1.0) | Ends one account's sessions and holds its sign-ins for a while (at most 15 minutes) | `lift_session_hold` | the `admin` account |
| `reset_credential` (1.1.0) | The account must set a new password before it signs in again; the app ends the control itself once it does | `cancel_reset` | the `admin` account |
| `purge_sessions` (1.3.0) | Forgets every refresh token of one account for good, so it signs in again with its password; only while `end_sessions` holds on it | none: permanent | the `admin` account |

Accounts: `alice`, `bob`, `carol`, `dana` and `admin`, each with the password `<name>-pass`.
Everything is synthetic: client addresses come from the documentation range `198.51.100.0/24`,
named in an `X-Demo-Client` header that the app honors only from inside its own container.

## Run it

With Docker Desktop running, from this folder:

```powershell
docker compose up -d --build --wait
docker compose exec -T signin python verify.py
```

| Port (loopback only) | What |
| --- | --- |
| `127.0.0.1:8780` | The agent contract: reads, and controls under the control identity |
| `127.0.0.1:8782` | The web app: `POST /login` with `{"user", "password"}` (a session when it works), `POST /session` with `{"session"}`, `POST /password` with `{"user", "password", "new_password"}`, `GET /ready` |

Ambient sign-ins run every 5 seconds (`SIGNIN_TRAFFIC=off` stops them, `SIGNIN_TRAFFIC_INTERVAL`
changes the pace): mostly right, now and then one mistyped password.

## Operator CLI

From this folder, against the running app:

```powershell
docker compose exec -T signin python signin.py attack                  # 8 failed sign-ins as dana from 198.51.100.7
docker compose exec -T signin python signin.py attack --client 198.51.100.8 --user bob --count 20
docker compose exec -T signin python signin.py attack --count 3 --succeed   # three wrong passwords, then the right one
docker compose exec -T signin python signin.py spread --user carol          # one wrong password from each of 5 clients
docker compose exec -T signin python signin.py routine --user alice    # one ordinary sign-in
docker compose exec -T signin python signin.py status                  # the controls in effect
docker compose exec -T signin python signin.py reset                   # a new run: every control lifted
```

## The agent

Attach the agent with `bounded-agent attach signin-demo`: it finds the contract on 8780, makes the
agent's read and control tokens, writes `compose.identities.yaml` beside them in its private
folder, and starts the project with it once you say yes. The agent repository ships this app's
reviewed manifest, reference and policy (`manifests/signin/`). Without the identities, reads stay
open on loopback and no control can run.

## Checks

`verify.py` checks the app with no agent present, in three modes: in this process
(`python verify.py --in-process`, its clock moved by the checks), as listeners on this computer
(`python verify.py --local`), and in Docker (`docker compose exec -T signin python verify.py`; the
control checks run when the agent's identities are provisioned). See [CHANGELOG.md](CHANGELOG.md)
and the [contract](contract/README.md).
