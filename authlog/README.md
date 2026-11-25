# Synthetic SSH host's authentication log

The bounded response agent's second event source in its plan revision 9: a synthetic SSH host
named `bastion` that writes sshd authentication lines, as syslog would, to its standard output.

```
Nov 20 12:00:03 bastion sshd[1234]: Failed password for dana from 198.51.100.7 port 51236 ssh2
Nov 20 12:00:10 bastion sshd[1250]: Accepted publickey for alice from 198.51.100.21 port 50022 ssh2
```

It offers no control: the agent can only watch it. `bounded-agent attach authlog-demo` finds no
agent contract here and generates the agent's adapter, which reads the host's output through
Docker's GELF logging driver with the `auth` log format: each failed or accepted sign-in becomes
the contract's standard `login` event. The adapter declares no action, so the system is observed
only, and the same rule that flags repeated failed sign-ins on the demo sign-in app
([../signin/](../signin/README.md)) flags them here. Every name and address is synthetic.

## Run it

With Docker Desktop running, from this folder:

```powershell
docker compose up -d --build --wait
docker compose exec -T bastion python verify.py
docker compose exec -T bastion python bastion.py attack              # 8 failed sign-ins from 198.51.100.7
docker compose logs bastion --tail 10
```

Ambient sign-ins every 6 seconds (`BASTION_TRAFFIC=off` stops them). The `attack` command asks the
running host over loopback, because only its own output reaches the container's log.

## Checks

`verify.py` checks the lines against the shapes the agent's `auth` format reads, in three modes:
`python verify.py --in-process`, `python verify.py --local`, and in Docker.
