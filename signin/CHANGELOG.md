# Changelog

## signin-v1.0.0 (2026-11-25)

- The demo sign-in app: synthetic accounts, a web app on 8782, ambient sign-ins and an operator CLI.
- Agent contract 1.2.0 natively through the vendored `contract_kit`: standard `login` events;
  `rate_limit_logins` (a temporary control the app lifts itself) and `disable_account`, with targets the
  request names, the health checker and the `admin` account refused and declared as each action's
  `protected_targets`, so the agent's draft protects them.
- `verify.py` in three modes: `--in-process`, `--local` and in Docker.
- The Compose label `bounded-response.attach: "contract:8780"`: `bounded-agent attach` with no
  argument finds the app by it and attaches it watching only.
